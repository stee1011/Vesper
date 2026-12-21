import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy.orm import Session

from .browser_credentials import decrypt_browser_credential, encrypt_browser_credential
from .config import settings
from ..models.database import DrizbyConnection, engine


logger = logging.getLogger(__name__)
MCP_PROTOCOL_VERSION = "2024-11-05"
DASHBOARDS_WRITE_SCOPE = "dashboards:write"
MAX_DRIZBY_TOOLS = 24
MAX_DRIZBY_SCHEMA_BYTES = 16_000
MAX_DRIZBY_RESULT_CHARS = 100_000
DASHBOARD_CHART_TYPES = {"bar", "line", "area", "pie", "table"}


class DrizbyIntegrationError(RuntimeError):
    pass


def _validated_base_url(value: str, *, public: bool = False) -> str:
    try:
        parsed = urlsplit(value.strip())
        port = parsed.port
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby URL configuration is invalid.") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise DrizbyIntegrationError("Drizby URL configuration must be an HTTP(S) origin.")
    if public and parsed.scheme != "https" and parsed.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise DrizbyIntegrationError("Public Drizby URLs must use HTTPS.")
    authority = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    if port is not None:
        authority = f"{authority}:{port}"
    return urlunsplit((parsed.scheme, authority, "", "", ""))


def _same_origin(left: str, right: str) -> bool:
    try:
        first = urlsplit(left)
        second = urlsplit(right)
        first_port = first.port or (443 if first.scheme == "https" else 80)
        second_port = second.port or (443 if second.scheme == "https" else 80)
    except ValueError:
        return False
    return (
        first.scheme == second.scheme
        and (first.hostname or "").casefold() == (second.hostname or "").casefold()
        and first_port == second_port
    )


def _metadata_endpoint(
    endpoint: Any,
    public_url: str,
    internal_url: str,
    *,
    browser: bool = False,
) -> str:
    if not isinstance(endpoint, str):
        raise DrizbyIntegrationError("Drizby OAuth metadata is incomplete.")
    try:
        parsed = urlsplit(endpoint)
        parsed.port
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby OAuth metadata contains an invalid endpoint.") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.query
        or not _same_origin(endpoint, public_url)
    ):
        raise DrizbyIntegrationError("Drizby OAuth metadata contains an unsafe endpoint.")
    if browser:
        return endpoint
    internal = urlsplit(internal_url)
    authority = internal.netloc
    return urlunsplit((internal.scheme, authority, parsed.path, "", ""))


async def get_oauth_metadata(
    client: httpx.AsyncClient,
    *,
    internal_url: str | None = None,
    public_url: str | None = None,
) -> dict[str, Any]:
    internal_url = _validated_base_url(internal_url or settings.drizby_mcp_internal_url)
    public_url = _validated_base_url(
        public_url or settings.drizby_mcp_public_url, public=True
    )
    try:
        response = await client.get(f"{internal_url}/.well-known/oauth-authorization-server")
    except httpx.HTTPError as error:
        raise DrizbyIntegrationError(
            "Cannot reach Drizby. Confirm that the Drizby service is running."
        ) from error
    if response.status_code >= 400:
        if response.status_code == 404:
            raise DrizbyIntegrationError(
                "Enable MCP in Drizby under Settings → Server Features, then try connecting again."
            )
        raise DrizbyIntegrationError(
            f"Drizby OAuth discovery failed (HTTP {response.status_code})."
        )
    try:
        metadata = response.json()
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby returned invalid OAuth metadata.") from error
    if not isinstance(metadata, dict):
        raise DrizbyIntegrationError("Drizby returned invalid OAuth metadata.")
    supported_scopes = metadata.get("scopes_supported", [])
    if not isinstance(supported_scopes, list) or any(
        not isinstance(scope, str) for scope in supported_scopes
    ):
        raise DrizbyIntegrationError("Drizby returned invalid OAuth scope metadata.")

    return {
        "authorization_endpoint": _metadata_endpoint(
            metadata.get("authorization_endpoint"),
            public_url,
            internal_url,
            browser=True,
        ),
        "token_endpoint": _metadata_endpoint(
            metadata.get("token_endpoint"), public_url, internal_url
        ),
        "registration_endpoint": _metadata_endpoint(
            metadata.get("registration_endpoint"), public_url, internal_url
        ),
        "revocation_endpoint": _metadata_endpoint(
            metadata.get("revocation_endpoint"), public_url, internal_url
        ) if metadata.get("revocation_endpoint") else "",
        "mcp_url": f"{internal_url}/mcp",
        "scopes_supported": supported_scopes,
    }


async def register_oauth_client(
    client: httpx.AsyncClient,
    metadata: dict[str, str],
    redirect_uri: str,
) -> str:
    try:
        response = await client.post(
            metadata["registration_endpoint"],
            json={
                "client_name": "Vesper",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
    except httpx.HTTPError as error:
        raise DrizbyIntegrationError("Could not register Vesper with Drizby.") from error
    if response.status_code == 404:
        raise DrizbyIntegrationError(
            "Enable MCP in Drizby under Settings → Server Features, then try connecting again."
        )
    if response.status_code >= 400:
        raise DrizbyIntegrationError(
            f"Drizby client registration failed (HTTP {response.status_code})."
        )
    try:
        client_id = response.json().get("client_id")
    except (ValueError, AttributeError) as error:
        raise DrizbyIntegrationError("Drizby returned an invalid client registration.") from error
    if not isinstance(client_id, str) or not client_id.strip():
        raise DrizbyIntegrationError("Drizby returned an invalid client registration.")
    return client_id


def build_authorization_url(
    metadata: dict[str, Any],
    client_id: str,
    redirect_uri: str,
    state: str,
    code_challenge: str,
) -> str:
    from urllib.parse import urlencode

    parameters = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": f"mcp:read {DASHBOARDS_WRITE_SCOPE}",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    separator = "&" if "?" in metadata["authorization_endpoint"] else "?"
    return f"{metadata['authorization_endpoint']}{separator}{parameters}"


async def exchange_authorization_code(
    client: httpx.AsyncClient,
    metadata: dict[str, str],
    *,
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, Any]:
    try:
        response = await client.post(
            metadata["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            },
        )
    except httpx.HTTPError as error:
        raise DrizbyIntegrationError("Could not exchange the Drizby authorization code.") from error
    if response.status_code >= 400:
        raise DrizbyIntegrationError(
            f"Drizby token exchange failed (HTTP {response.status_code})."
        )
    try:
        token_data = response.json()
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby returned an invalid token response.") from error
    if (
        not isinstance(token_data, dict)
        or not isinstance(token_data.get("access_token"), str)
        or not token_data["access_token"]
    ):
        raise DrizbyIntegrationError("Drizby returned an invalid token response.")
    return token_data


async def _refresh_access_token(
    user_id: int,
    client_id: str,
    encrypted_refresh_token: str,
) -> str:
    try:
        refresh_token = decrypt_browser_credential(encrypted_refresh_token)
    except RuntimeError as error:
        raise DrizbyIntegrationError(
            "Could not decrypt the Drizby refresh token. Disconnect and reconnect Drizby."
        ) from error
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
        metadata = await get_oauth_metadata(client)
        try:
            response = await client.post(
                metadata["token_endpoint"],
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client_id,
                },
            )
        except httpx.HTTPError as error:
            raise DrizbyIntegrationError("Could not refresh the Drizby access token.") from error
    if response.status_code >= 400:
        raise DrizbyIntegrationError(
            "Drizby authorization expired. Disconnect and reconnect Drizby."
        )
    try:
        token_data = response.json()
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby returned an invalid refresh response.") from error
    if (
        not isinstance(token_data, dict)
        or not isinstance(token_data.get("access_token"), str)
        or not token_data["access_token"]
    ):
        raise DrizbyIntegrationError("Drizby returned an invalid refresh response.")
    try:
        encrypted_access = encrypt_browser_credential(token_data["access_token"])
        refreshed_token = token_data.get("refresh_token")
        encrypted_refresh = (
            encrypt_browser_credential(refreshed_token)
            if isinstance(refreshed_token, str) and refreshed_token
            else encrypted_refresh_token
        )
    except RuntimeError as error:
        raise DrizbyIntegrationError(
            "Token encryption is not configured. Set a strong JWT_SECRET or BROWSER_CREDENTIAL_ENCRYPTION_KEY."
        ) from error
    expires_in = token_data.get("expires_in")
    expires_at = (
        datetime.utcnow() + timedelta(seconds=expires_in)
        if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
        else None
    )
    with Session(engine) as db:
        connection = db.get(DrizbyConnection, user_id)
        if connection is None:
            raise DrizbyIntegrationError("Drizby is no longer connected.")
        connection.encrypted_access_token = encrypted_access
        connection.encrypted_refresh_token = encrypted_refresh
        connection.token_expires_at = expires_at
        db.commit()
    return token_data["access_token"]


async def get_user_access_token(user_id: int) -> str | None:
    with Session(engine) as db:
        connection = db.get(DrizbyConnection, user_id)
        if connection is None:
            return None
        client_id = connection.client_id
        encrypted_access = connection.encrypted_access_token
        encrypted_refresh = connection.encrypted_refresh_token
        expires_at = connection.token_expires_at
    if expires_at is not None and expires_at <= datetime.utcnow() + timedelta(seconds=30):
        if not encrypted_refresh:
            raise DrizbyIntegrationError(
                "Drizby authorization expired. Disconnect and reconnect Drizby."
            )
        return await _refresh_access_token(user_id, client_id, encrypted_refresh)
    try:
        return decrypt_browser_credential(encrypted_access)
    except RuntimeError as error:
        raise DrizbyIntegrationError(
            "Could not decrypt the Drizby access token. Disconnect and reconnect Drizby."
        ) from error


class DrizbyMcpSession:
    def __init__(
        self,
        mcp_url: str,
        access_token: str,
        *,
        client: httpx.AsyncClient | None = None,
    ):
        self.mcp_url = mcp_url
        self.access_token = access_token
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(45.0))
        self.owns_client = client is None
        self.session_id = ""
        self.protocol_version = MCP_PROTOCOL_VERSION
        self.next_request_id = 1

    async def __aenter__(self) -> "DrizbyMcpSession":
        await self.initialize()
        return self

    async def __aexit__(self, *_: object) -> None:
        if self.session_id:
            try:
                await self.client.delete(
                    self.mcp_url,
                    headers=self._headers(include_protocol=True),
                )
            except httpx.HTTPError:
                logger.warning("Could not close the Drizby MCP session.")
        if self.owns_client:
            await self.client.aclose()

    def _headers(self, *, include_protocol: bool) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if include_protocol:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    async def _post(self, payload: dict[str, Any], *, notification: bool = False) -> Any:
        try:
            response = await self.client.post(
                self.mcp_url,
                headers=self._headers(include_protocol=payload.get("method") != "initialize"),
                json=payload,
            )
        except httpx.HTTPError as error:
            raise DrizbyIntegrationError("Could not reach Drizby MCP.") from error
        if response.status_code >= 400:
            if response.status_code in {401, 403}:
                raise DrizbyIntegrationError(
                    "Drizby rejected the connection. Reconnect Drizby and confirm MCP is enabled."
                )
            raise DrizbyIntegrationError(
                f"Drizby MCP request failed (HTTP {response.status_code})."
            )
        self.session_id = response.headers.get("Mcp-Session-Id", self.session_id)
        if notification or response.status_code == 202 or not response.content:
            return None
        content_type = response.headers.get("content-type", "").casefold()
        if "text/event-stream" in content_type:
            messages = []
            for line in response.text.splitlines():
                if line.startswith("data:"):
                    try:
                        messages.append(json.loads(line[5:].strip()))
                    except json.JSONDecodeError:
                        continue
            response_data = next(
                (
                    item
                    for item in messages
                    if (
                        isinstance(item, dict)
                        and (
                            not isinstance(payload.get("id"), int)
                            or item.get("id") == payload["id"]
                        )
                    )
                ),
                None,
            )
        else:
            try:
                response_data = response.json()
            except ValueError as error:
                raise DrizbyIntegrationError("Drizby MCP returned an invalid response.") from error
        if not isinstance(response_data, dict):
            raise DrizbyIntegrationError("Drizby MCP returned an empty response.")
        if response_data.get("error"):
            error = response_data["error"]
            message = error.get("message") if isinstance(error, dict) else None
            raise DrizbyIntegrationError(
                f"Drizby MCP error: {message[:500] if isinstance(message, str) else 'request failed'}"
            )
        return response_data.get("result")

    async def initialize(self) -> None:
        result = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self.next_request_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "Vesper", "version": "1.0.0"},
                },
            }
        )
        self.next_request_id += 1
        if not isinstance(result, dict):
            raise DrizbyIntegrationError("Drizby MCP initialization failed.")
        negotiated_version = result.get("protocolVersion")
        if isinstance(negotiated_version, str):
            self.protocol_version = negotiated_version
        await self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            notification=True,
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self.next_request_id,
                "method": "tools/list",
                "params": {},
            }
        )
        self.next_request_id += 1
        tools = result.get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            raise DrizbyIntegrationError("Drizby MCP returned an invalid tool catalog.")
        return [tool for tool in tools if isinstance(tool, dict)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        result = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self.next_request_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        self.next_request_id += 1
        if not isinstance(result, dict):
            raise DrizbyIntegrationError("Drizby MCP returned an invalid tool result.")
        serialized = json.dumps(result, ensure_ascii=False)
        if len(serialized) > MAX_DRIZBY_RESULT_CHARS:
            return {
                "isError": True,
                "content": [{"type": "text", "text": "Drizby result exceeded the allowed size."}],
            }
        return result


def openai_tools_from_mcp(
    remote_tools: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    definitions = []
    aliases: dict[str, str] = {}
    for tool in remote_tools[:MAX_DRIZBY_TOOLS]:
        remote_name = tool.get("name")
        schema = tool.get("inputSchema")
        if (
            not isinstance(remote_name, str)
            or not remote_name
            or not isinstance(schema, dict)
        ):
            continue
        if len(json.dumps(schema, ensure_ascii=False).encode("utf-8")) > MAX_DRIZBY_SCHEMA_BYTES:
            continue
        safe_suffix = re.sub(r"[^A-Za-z0-9_-]", "_", remote_name).strip("_")
        if not safe_suffix:
            continue
        alias_base = f"drizby_{safe_suffix}"[:64]
        alias = alias_base
        counter = 2
        while alias in aliases:
            suffix = f"_{counter}"
            alias = f"{alias_base[:64 - len(suffix)]}{suffix}"
            counter += 1
        aliases[alias] = remote_name
        description = tool.get("description")
        if not isinstance(description, str):
            description = "Use this read-only Drizby analytics tool."
        description = f"Drizby analytics: {description}"[:1024]
        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": alias,
                    "description": description,
                    "parameters": schema,
                },
            }
        )
    return definitions, aliases


async def list_user_tools(user_id: int) -> list[dict[str, Any]]:
    access_token = await get_user_access_token(user_id)
    if access_token is None:
        return []
    internal_url = _validated_base_url(settings.drizby_mcp_internal_url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(45.0)) as client:
        async with DrizbyMcpSession(f"{internal_url}/mcp", access_token, client=client) as session:
            return await session.list_tools()


async def call_user_tool(user_id: int, remote_name: str, arguments: dict[str, Any]) -> Any:
    access_token = await get_user_access_token(user_id)
    if access_token is None:
        raise DrizbyIntegrationError("Connect Drizby in Vesper Settings before using its tools.")
    internal_url = _validated_base_url(settings.drizby_mcp_internal_url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(45.0)) as client:
        async with DrizbyMcpSession(f"{internal_url}/mcp", access_token, client=client) as session:
            return await session.call_tool(remote_name, arguments)


def build_dashboard_draft(arguments: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    name = arguments.get("name")
    description = arguments.get("description", "")
    raw_portlets = arguments.get("portlets")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
        raise ValueError("Dashboard name must contain 1-120 characters.")
    if not isinstance(description, str) or len(description) > 300:
        raise ValueError("Dashboard description must be no more than 300 characters.")
    if not isinstance(raw_portlets, list) or not 1 <= len(raw_portlets) <= 12:
        raise ValueError("A dashboard must contain between 1 and 12 charts.")

    portlets = []
    for index, raw_portlet in enumerate(raw_portlets):
        if not isinstance(raw_portlet, dict):
            raise ValueError(f"Chart {index + 1} must be an object.")
        title = raw_portlet.get("title")
        query = raw_portlet.get("query")
        chart_type = raw_portlet.get("chart_type")
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 120:
            raise ValueError(f"Chart {index + 1} needs a title of 1-120 characters.")
        if not isinstance(query, dict) or not query:
            raise ValueError(f"Chart {index + 1} needs a non-empty Drizby query.")
        if not isinstance(chart_type, str) or chart_type not in DASHBOARD_CHART_TYPES:
            raise ValueError(f"Chart {index + 1} uses an unsupported chart type.")

        measures = query.get("measures", [])
        dimensions = query.get("dimensions", [])
        time_dimensions = query.get("timeDimensions", [])
        if not isinstance(measures, list) or not all(isinstance(item, str) for item in measures):
            raise ValueError(f"Chart {index + 1} has invalid measures.")
        if not isinstance(dimensions, list) or not all(isinstance(item, str) for item in dimensions):
            raise ValueError(f"Chart {index + 1} has invalid dimensions.")
        if not isinstance(time_dimensions, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("dimension"), str)
            for item in time_dimensions
        ):
            raise ValueError(f"Chart {index + 1} has invalid time dimensions.")
        if len(json.dumps(query, ensure_ascii=False).encode("utf-8")) > 10_000:
            raise ValueError(f"Chart {index + 1} query exceeds the allowed size.")

        x_axis = dimensions + [item["dimension"] for item in time_dimensions]
        y_axis = measures
        portlets.append(
            {
                "id": f"vesper-chart-{index + 1}",
                "title": title.strip(),
                "query": json.dumps(query, ensure_ascii=False, indent=2),
                "chartType": chart_type,
                "chartConfig": (
                    {}
                    if chart_type == "table"
                    else {"xAxis": x_axis, "yAxis": y_axis, "series": []}
                ),
                "displayConfig": {"showLegend": len(measures) > 1},
                "w": 6,
                "h": 5 if chart_type == "table" else 4,
                "x": (index % 2) * 6,
                "y": (index // 2) * 5,
            }
        )

    return name.strip(), description.strip(), {"portlets": portlets}


async def create_user_dashboard(
    user_id: int,
    *,
    name: str,
    description: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    access_token = await get_user_access_token(user_id)
    if access_token is None:
        raise DrizbyIntegrationError("Connect Drizby in Vesper Settings before saving a dashboard.")
    internal_url = _validated_base_url(settings.drizby_mcp_internal_url)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(45.0)) as client:
            response = await client.post(
                f"{internal_url}/api/analytics-pages",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"name": name, "description": description, "config": config},
            )
    except httpx.HTTPError as error:
        raise DrizbyIntegrationError("Could not reach Drizby to save the dashboard.") from error
    if response.status_code == 403:
        raise DrizbyIntegrationError(
            "Drizby denied dashboard creation. Reconnect and approve dashboard-write access."
        )
    if response.status_code >= 400:
        raise DrizbyIntegrationError(
            f"Drizby dashboard creation failed (HTTP {response.status_code})."
        )
    try:
        result = response.json()
    except ValueError as error:
        raise DrizbyIntegrationError("Drizby returned an invalid dashboard response.") from error
    page = result.get("data") if isinstance(result, dict) else None
    if not isinstance(page, dict) or not isinstance(page.get("id"), int):
        raise DrizbyIntegrationError("Drizby returned an invalid dashboard response.")
    return {"id": page["id"], "name": page.get("name", name)}
