import base64
import hashlib
import logging
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..core.browser_credentials import decrypt_browser_credential, encrypt_browser_credential
from ..core.config import settings
from ..core.dependencies import get_current_user
from ..core.drizby_mcp import (
    DASHBOARDS_WRITE_SCOPE,
    DrizbyIntegrationError,
    build_authorization_url,
    create_user_dashboard,
    exchange_authorization_code,
    get_oauth_metadata,
    register_oauth_client,
)
from ..models.database import (
    Conversation,
    DrizbyConnection,
    DrizbyDashboardDraft,
    DrizbyOAuthState,
    User,
    get_db,
)


router = APIRouter()
logger = logging.getLogger(__name__)
STATE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
OAUTH_STATE_COOKIE = "drizby_oauth_state"


def _validate_redirect_uri(value: str) -> str:
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError as error:
        raise HTTPException(status_code=503, detail="Drizby OAuth redirect configuration is invalid.") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(
            status_code=503,
            detail="Drizby OAuth redirect configuration must be an HTTP(S) URL without credentials, query, or fragment.",
        )
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(
            status_code=503,
            detail="Drizby OAuth redirects outside localhost must use HTTPS.",
        )
    return value


def _frontend_redirect(result: str, *, clear_state_cookie: bool = False) -> RedirectResponse:
    try:
        parsed = urlsplit(settings.drizby_vesper_url)
        parsed.port
    except ValueError as error:
        raise HTTPException(status_code=503, detail="Vesper callback URL configuration is invalid.") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"})
    ):
        raise HTTPException(status_code=503, detail="Vesper callback URL configuration is invalid.")
    target = f"{settings.drizby_vesper_url.rstrip('/')}/?drizby={result}"
    response = RedirectResponse(target, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    if clear_state_cookie:
        response.delete_cookie(
            OAUTH_STATE_COOKIE,
            path="/api/drizby/oauth/callback",
            secure=parsed.scheme == "https",
            httponly=True,
            samesite="lax",
        )
    return response


@router.get("/drizby/status")
def drizby_status(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    connection = db.get(DrizbyConnection, user.id)
    return {
        "connected": connection is not None,
        "connected_at": connection.connected_at if connection else None,
        "can_write_dashboards": bool(
            connection and DASHBOARDS_WRITE_SCOPE in connection.granted_scopes
        ),
    }


def _dashboard_draft_response(draft: DrizbyDashboardDraft) -> dict[str, object]:
    portlets = draft.config.get("portlets", []) if isinstance(draft.config, dict) else []
    charts = [
        {
            "title": str(portlet.get("title", "Chart")),
            "chart_type": str(portlet.get("chartType", "table")),
        }
        for portlet in portlets
        if isinstance(portlet, dict)
    ] if isinstance(portlets, list) else []
    return {
        "id": draft.id,
        "name": draft.name,
        "description": draft.description,
        "portlet_count": len(charts),
        "charts": charts,
        "status": draft.status,
        "expires_at": draft.expires_at,
        "page_id": draft.drizby_page_id,
    }


@router.get("/conversations/{conversation_id}/drizby-dashboard-drafts")
def list_drizby_dashboard_drafts(
    conversation_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    conversation = db.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    drafts = db.scalars(
        select(DrizbyDashboardDraft)
        .where(
            DrizbyDashboardDraft.conversation_id == conversation_id,
            DrizbyDashboardDraft.user_id == user.id,
        )
        .order_by(DrizbyDashboardDraft.created_at.asc())
    ).all()
    now = datetime.utcnow()
    for draft in drafts:
        if draft.status == "pending" and draft.expires_at <= now:
            draft.status = "expired"
    if drafts:
        db.commit()
    return [_dashboard_draft_response(draft) for draft in drafts]


@router.post("/drizby/dashboard-drafts/{draft_id}/confirm")
async def confirm_drizby_dashboard_draft(
    draft_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    draft = db.get(DrizbyDashboardDraft, draft_id)
    if draft is None or draft.user_id != user.id:
        raise HTTPException(status_code=404, detail="Dashboard draft not found.")
    if draft.status != "pending":
        raise HTTPException(status_code=409, detail="This dashboard draft is no longer pending.")
    if draft.expires_at <= datetime.utcnow():
        draft.status = "expired"
        db.commit()
        raise HTTPException(status_code=410, detail="This dashboard draft has expired.")
    connection = db.get(DrizbyConnection, user.id)
    if connection is None or DASHBOARDS_WRITE_SCOPE not in connection.granted_scopes:
        raise HTTPException(
            status_code=403,
            detail="Reconnect Drizby and approve dashboard-write access before saving.",
        )
    transition = db.execute(
        update(DrizbyDashboardDraft)
        .where(
            DrizbyDashboardDraft.id == draft.id,
            DrizbyDashboardDraft.user_id == user.id,
            DrizbyDashboardDraft.status == "pending",
        )
        .values(status="processing")
    )
    if transition.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="This dashboard draft is already being handled.")
    db.commit()
    try:
        result = await create_user_dashboard(
            user.id,
            name=draft.name,
            description=draft.description,
            config=draft.config,
        )
    except DrizbyIntegrationError as error:
        draft.status = "failed"
        db.commit()
        raise HTTPException(status_code=502, detail=str(error)) from error
    draft.status = "saved"
    draft.drizby_page_id = result["id"]
    db.commit()
    return _dashboard_draft_response(draft)


@router.post("/drizby/dashboard-drafts/{draft_id}/cancel")
def cancel_drizby_dashboard_draft(
    draft_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    draft = db.get(DrizbyDashboardDraft, draft_id)
    if draft is None or draft.user_id != user.id:
        raise HTTPException(status_code=404, detail="Dashboard draft not found.")
    if draft.status != "pending":
        raise HTTPException(status_code=409, detail="This dashboard draft is no longer pending.")
    draft.status = "cancelled"
    db.commit()
    return _dashboard_draft_response(draft)


@router.post("/drizby/connect")
async def begin_drizby_connection(
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    redirect_uri = _validate_redirect_uri(settings.drizby_oauth_redirect_uri)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            metadata = await get_oauth_metadata(client)
            required_scopes = {"mcp:read", DASHBOARDS_WRITE_SCOPE}
            if not required_scopes.issubset(set(metadata["scopes_supported"])):
                raise DrizbyIntegrationError(
                    "This Drizby server does not support dashboard-write authorization. "
                    "Update Drizby, then reconnect."
                )
            existing = db.get(DrizbyConnection, user.id)
            client_id = (
                existing.client_id
                if (
                    existing is not None
                    and required_scopes.issubset(set(existing.granted_scopes or []))
                    and existing.redirect_uri == redirect_uri
                    and existing.public_url.rstrip("/")
                    == settings.drizby_mcp_public_url.rstrip("/")
                )
                else await register_oauth_client(client, metadata, redirect_uri)
            )
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        try:
            encrypted_verifier = encrypt_browser_credential(verifier)
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        db.execute(
            delete(DrizbyOAuthState).where(DrizbyOAuthState.expires_at < datetime.utcnow())
        )
        db.add(
            DrizbyOAuthState(
                state=state,
                user_id=user.id,
                client_id=client_id,
                redirect_uri=redirect_uri,
                internal_url=settings.drizby_mcp_internal_url,
                public_url=settings.drizby_mcp_public_url,
                encrypted_code_verifier=encrypted_verifier,
                expires_at=datetime.utcnow() + timedelta(minutes=10),
            )
        )
        db.commit()
        response.set_cookie(
            OAUTH_STATE_COOKIE,
            state,
            max_age=600,
            path="/api/drizby/oauth/callback",
            secure=urlsplit(redirect_uri).scheme == "https",
            httponly=True,
            samesite="lax",
        )
        return {
            "authorization_url": build_authorization_url(
                metadata, client_id, redirect_uri, state, challenge
            )
        }
    except DrizbyIntegrationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("/drizby/oauth/callback")
async def drizby_oauth_callback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    state: str | None = Query(default=None, max_length=64),
    error: str | None = Query(default=None, max_length=120),
    db: Session = Depends(get_db),
):
    if not state or not STATE_PATTERN.fullmatch(state):
        raise HTTPException(status_code=400, detail="Invalid Drizby authorization state.")
    state_cookie = request.cookies.get(OAUTH_STATE_COOKIE, "")
    if not secrets.compare_digest(state_cookie, state):
        raise HTTPException(status_code=400, detail="Drizby authorization state did not match this browser.")
    pending = db.get(DrizbyOAuthState, state)
    if pending is None:
        raise HTTPException(status_code=400, detail="Drizby authorization state has expired.")
    pending_data = {
        "user_id": pending.user_id,
        "client_id": pending.client_id,
        "redirect_uri": pending.redirect_uri,
        "internal_url": pending.internal_url,
        "public_url": pending.public_url,
        "encrypted_verifier": pending.encrypted_code_verifier,
        "expires_at": pending.expires_at,
    }
    db.delete(pending)
    db.commit()
    if pending_data["expires_at"] < datetime.utcnow():
        return _frontend_redirect("expired", clear_state_cookie=True)
    if error or not code:
        return _frontend_redirect("denied", clear_state_cookie=True)
    try:
        verifier = decrypt_browser_credential(pending_data["encrypted_verifier"])
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
            metadata = await get_oauth_metadata(
                client,
                internal_url=pending_data["internal_url"],
                public_url=pending_data["public_url"],
            )
            token_data = await exchange_authorization_code(
                client,
                metadata,
                code=code,
                client_id=pending_data["client_id"],
                redirect_uri=pending_data["redirect_uri"],
                code_verifier=verifier,
            )
        access_token = token_data["access_token"]
        refresh_token = token_data.get("refresh_token")
        raw_scope = token_data.get("scope")
        granted_scopes = (
            raw_scope.split()
            if isinstance(raw_scope, str)
            else ["mcp:read", DASHBOARDS_WRITE_SCOPE]
        )
        if not {"mcp:read", DASHBOARDS_WRITE_SCOPE}.issubset(set(granted_scopes)):
            raise DrizbyIntegrationError(
                "Drizby did not grant the dashboard-write permission. Reconnect and approve it."
            )
        try:
            encrypted_access_token = encrypt_browser_credential(access_token)
            encrypted_refresh_token = (
                encrypt_browser_credential(refresh_token)
                if isinstance(refresh_token, str) and refresh_token
                else None
            )
        except RuntimeError as encryption_error:
            raise DrizbyIntegrationError(
                "Token encryption is not configured. Set a strong JWT_SECRET or BROWSER_CREDENTIAL_ENCRYPTION_KEY."
            ) from encryption_error
        expires_in = token_data.get("expires_in")
        expires_at = (
            datetime.utcnow() + timedelta(seconds=expires_in)
            if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
            else None
        )
        connection = db.get(DrizbyConnection, pending_data["user_id"])
        if connection is None:
            connection = DrizbyConnection(
                user_id=pending_data["user_id"],
                client_id=pending_data["client_id"],
                redirect_uri=pending_data["redirect_uri"],
                public_url=pending_data["public_url"],
                encrypted_access_token=encrypted_access_token,
                encrypted_refresh_token=encrypted_refresh_token,
                token_expires_at=expires_at,
                granted_scopes=granted_scopes,
            )
            db.add(connection)
        else:
            connection.client_id = pending_data["client_id"]
            connection.redirect_uri = pending_data["redirect_uri"]
            connection.public_url = pending_data["public_url"]
            connection.encrypted_access_token = encrypted_access_token
            connection.granted_scopes = granted_scopes
            if encrypted_refresh_token is not None:
                connection.encrypted_refresh_token = encrypted_refresh_token
            connection.token_expires_at = expires_at
            connection.connected_at = datetime.utcnow()
        db.commit()
        return _frontend_redirect("connected", clear_state_cookie=True)
    except (DrizbyIntegrationError, RuntimeError) as callback_error:
        logger.warning("Drizby OAuth callback failed: %s", callback_error)
        return _frontend_redirect("failed", clear_state_cookie=True)


@router.delete("/drizby/connection")
async def disconnect_drizby(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    connection = db.get(DrizbyConnection, user.id)
    if connection is None:
        return {"connected": False}
    encrypted_refresh_token = connection.encrypted_refresh_token
    encrypted_access_token = connection.encrypted_access_token
    client_id = connection.client_id
    db.delete(connection)
    db.commit()
    revoked = False
    try:
        token = (
            decrypt_browser_credential(encrypted_refresh_token)
            if encrypted_refresh_token
            else decrypt_browser_credential(encrypted_access_token)
        )
        async with httpx.AsyncClient(timeout=httpx.Timeout(10.0)) as client:
            metadata = await get_oauth_metadata(client)
            if metadata["revocation_endpoint"]:
                response = await client.post(
                    metadata["revocation_endpoint"],
                    data={"token": token, "client_id": client_id},
                )
                if response.status_code >= 400:
                    logger.warning(
                        "Drizby token revocation returned HTTP %s.", response.status_code
                    )
                else:
                    revoked = True
            else:
                logger.warning("Drizby does not advertise an OAuth token revocation endpoint.")
    except (DrizbyIntegrationError, RuntimeError, httpx.HTTPError):
        logger.warning("Could not revoke the Drizby token during disconnect.")
    return {"connected": False, "revoked": revoked}
