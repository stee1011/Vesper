import asyncio
import base64
import hmac
import ipaddress
import os
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

WORKER_TOKEN = os.environ.get("BROWSER_WORKER_TOKEN", "")
MAX_SESSIONS = max(1, int(os.environ.get("BROWSER_MAX_SESSIONS", "4")))
SESSION_IDLE_SECONDS = max(60, int(os.environ.get("BROWSER_SESSION_IDLE_MINUTES", "60"))) * 60
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PAGE_TEXT = 6000
ALLOWED_ACTIONS = {"navigate", "click", "fill", "screenshot", "pdf", "close"}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan")
ROLE_SELECTOR = re.compile(
    r'^role=(button|link|textbox|checkbox|radio|combobox|option|heading|tab|'
    r'menuitem|searchbox|switch)(?:\[name="([^"\n]{1,200})"\])?$'
)


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: str = Field(pattern=r"^(navigate|click|fill|screenshot|pdf|close)$")
    url: str = Field(default="", max_length=2048)
    selector: str = Field(default="", max_length=1000)
    text: str = Field(default="", max_length=5000)


@dataclass
class BrowserSession:
    context: Any
    page: Any
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)


app = FastAPI(title="Vesper Browser Worker")
sessions: dict[str, BrowserSession] = {}
sessions_lock = asyncio.Lock()
playwright_instance: Any = None
browser_instance: Any = None


def _authorize(authorization: str | None) -> None:
    if len(WORKER_TOKEN) < 32 or WORKER_TOKEN == "replace-with-a-long-random-secret":
        raise HTTPException(status_code=503, detail="Browser worker token is not configured.")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    supplied = authorization[7:]
    if not hmac.compare_digest(supplied, WORKER_TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _resolve_public_host(hostname: str, port: int) -> None:
    host = hostname.rstrip(".").lower()
    if (
        not host
        or host == "localhost"
        or host.endswith(BLOCKED_HOST_SUFFIXES)
        or host in {"metadata.google.internal", "metadata"}
    ):
        raise ValueError("Private and local network destinations are blocked.")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as error:
            raise ValueError("Could not resolve the website host.") from error
        addresses = {ipaddress.ip_address(record[4][0].split("%", 1)[0]) for record in records}
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Private and local network destinations are blocked.")


def validate_public_url(url: str) -> None:
    try:
        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError("Enter a valid website URL.") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Only public HTTP or HTTPS website URLs are supported.")
    _resolve_public_host(parsed.hostname, port)


async def _check_request_url(url: str) -> None:
    try:
        await asyncio.to_thread(validate_public_url, url)
    except ValueError:
        raise


async def _get_browser() -> Any:
    global playwright_instance, browser_instance
    if browser_instance is None or not browser_instance.is_connected():
        from playwright.async_api import async_playwright

        if playwright_instance is not None:
            await playwright_instance.stop()
        playwright_instance = await async_playwright().start()
        browser_instance = await playwright_instance.chromium.launch(headless=True)
    return browser_instance


async def _close_session(session_id: str) -> None:
    async with sessions_lock:
        session = sessions.pop(session_id, None)
    if session is not None:
        async with session.lock:
            await session.context.close()


async def _get_session(session_id: str) -> BrowserSession:
    async with sessions_lock:
        existing = sessions.get(session_id)
        if existing is not None:
            existing.last_used = time.monotonic()
            return existing
        if len(sessions) >= MAX_SESSIONS:
            raise HTTPException(
                status_code=429,
                detail=f"All {MAX_SESSIONS} browser session slots are in use. Try again later.",
            )
        browser = await _get_browser()
        context = await browser.new_context(
            viewport={"width": 1440, "height": 1000},
            accept_downloads=False,
            service_workers="block",
        )

        async def filter_request(route: Any) -> None:
            try:
                await _check_request_url(route.request.url)
            except ValueError:
                await route.abort("blockedbyclient")
                return
            await route.continue_()

        await context.route("**/*", filter_request)
        page = await context.new_page()
        await page.route_web_socket(
            "**/*",
            lambda websocket_route: websocket_route.close(
                code=1008,
                reason="WebSocket connections are disabled in the isolated browser.",
            ),
        )
        page.on("dialog", lambda dialog: asyncio.create_task(dialog.dismiss()))
        session = BrowserSession(context=context, page=page)
        sessions[session_id] = session
        return session


async def _page_text(page: Any) -> str:
    try:
        return (await page.locator("body").inner_text(timeout=3000))[:MAX_PAGE_TEXT]
    except Exception:
        return ""


def _encoded(data: bytes, limit: int, kind: str) -> str:
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"The {kind} exceeded the {limit // (1024 * 1024)} MB output limit.",
        )
    return base64.b64encode(data).decode("ascii")


@app.get("/health")
async def health():
    if not WORKER_TOKEN:
        raise HTTPException(status_code=503, detail="Browser worker token is not configured.")
    return {"status": "ok"}


@app.post("/action")
async def browser_action(
    request: ActionRequest,
    authorization: str | None = Header(default=None),
):
    _authorize(authorization)
    if request.action == "navigate":
        try:
            validate_public_url(request.url)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    if request.action in {"click", "fill"} and not request.selector.strip():
        raise HTTPException(status_code=400, detail="A selector is required for this action.")
    if request.action == "close":
        await _close_session(request.session_id)
        return {"action": "close", "status": "complete", "text": "Browser session closed."}

    session = await _get_session(request.session_id)
    async with session.lock:
        page = session.page
        try:
            if request.action == "navigate":
                await page.goto(
                    request.url,
                    wait_until="domcontentloaded",
                    timeout=25000,
                )
            elif request.action in {"click", "fill"}:
                role_match = ROLE_SELECTOR.fullmatch(request.selector)
                if role_match:
                    locator = page.get_by_role(role_match.group(1), name=role_match.group(2)) if role_match.group(2) else page.get_by_role(role_match.group(1))
                else:
                    locator = page.locator(request.selector)
                if request.action == "click":
                    await locator.first.click(timeout=10000)
                else:
                    await locator.first.fill(request.text, timeout=10000)
            elif request.action == "screenshot":
                image = await page.screenshot(full_page=True, animations="disabled")
                return {
                    "action": "screenshot",
                    "status": "complete",
                    "url": page.url,
                    "title": await page.title(),
                    "text": await _page_text(page),
                    "screenshot": _encoded(image, MAX_SCREENSHOT_BYTES, "screenshot"),
                }
            elif request.action == "pdf":
                document = await page.pdf(format="A4", print_background=True)
                return {
                    "action": "pdf",
                    "status": "complete",
                    "url": page.url,
                    "title": await page.title(),
                    "text": await _page_text(page),
                    "pdf": _encoded(document, MAX_PDF_BYTES, "PDF"),
                }
        except HTTPException:
            raise
        except Exception as error:
            raise HTTPException(
                status_code=400,
                detail=f"Browser {request.action} failed ({type(error).__name__}).",
            ) from error
        session.last_used = time.monotonic()
        return {
            "action": request.action,
            "status": "complete",
            "url": page.url,
            "title": await page.title(),
            "text": await _page_text(page),
        }


@app.post("/cleanup")
async def cleanup(authorization: str | None = Header(default=None)):
    _authorize(authorization)
    cutoff = time.monotonic() - SESSION_IDLE_SECONDS
    async with sessions_lock:
        expired = [
            session_id
            for session_id, session in sessions.items()
            if session.last_used < cutoff and not session.lock.locked()
        ]
    for session_id in expired:
        await _close_session(session_id)
    return {"closed": len(expired)}


@app.on_event("shutdown")
async def stop_browser():
    for session_id in list(sessions):
        await _close_session(session_id)
    if browser_instance is not None:
        await browser_instance.close()
    if playwright_instance is not None:
        await playwright_instance.stop()
