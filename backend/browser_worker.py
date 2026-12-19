import asyncio
import base64
import hmac
import ipaddress
import mimetypes
import os
import re
import shutil
import socket
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

WORKER_TOKEN = os.environ.get("BROWSER_WORKER_TOKEN", "")
MAX_SESSIONS = max(1, int(os.environ.get("BROWSER_MAX_SESSIONS", "4")))
SESSION_IDLE_SECONDS = max(60, int(os.environ.get("BROWSER_SESSION_IDLE_MINUTES", "60"))) * 60
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_BROWSER_DOWNLOAD_BYTES = 128 * 1024 * 1024
MAX_WORKSPACE_PREVIEW_BYTES = 8 * 1024 * 1024
MAX_WORKSPACE_PREVIEW_BASE64_LENGTH = ((MAX_WORKSPACE_PREVIEW_BYTES + 2) // 3) * 4
MAX_PAGE_TEXT = 6000
ALLOWED_ACTIONS = {
    "navigate", "click", "fill", "fill_saved_credential", "download",
    "screenshot", "pdf", "close", "open_workspace_file",
}
WORKSPACE_PREVIEW_EXTENSIONS = {".html", ".htm", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home", ".lan")
ROLE_SELECTOR = re.compile(
    r'^role=(button|link|textbox|checkbox|radio|combobox|option|heading|tab|'
    r'menuitem|searchbox|switch)(?:\[name="([^"\n]{1,200})"\])?$'
)


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: str = Field(
        pattern=r"^(navigate|click|fill|fill_saved_credential|download|screenshot|pdf|close|open_workspace_file)$"
    )
    url: str = Field(default="", max_length=2048)
    selector: str = Field(default="", max_length=1000)
    text: str = Field(default="", max_length=5000)
    allowed_local_origins: list[str] = Field(default_factory=list, max_length=20)
    credential_origin: str = Field(default="", max_length=500)
    credential_field: str = Field(default="", pattern=r"^(|username|password)$")
    credential_value: str = Field(default="", max_length=2048)
    workspace_file_name: str = Field(default="", max_length=255)
    workspace_file_content: str = Field(
        default="", max_length=MAX_WORKSPACE_PREVIEW_BASE64_LENGTH
    )


@dataclass
class BrowserSession:
    context: Any
    page: Any
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_used: float = field(default_factory=time.monotonic)
    allowed_local_origins: set[str] = field(default_factory=set)
    secret_values: set[str] = field(default_factory=set)
    workspace_preview_dir: str = ""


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


def _normalize_local_origin(url: str) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise ValueError("Enter a valid local website origin.") from error
    host = (parsed.hostname or "").rstrip(".").lower()
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host == "localhost"
    if (
        parsed.scheme != "http"
        or parsed.username is not None
        or parsed.password is not None
        or (not is_loopback and host != "host.docker.internal")
    ):
        raise ValueError("Only approved localhost HTTP origins are supported.")
    port_suffix = f":{port}" if port is not None and port != 80 else ""
    return f"http://localhost{port_suffix}"


def _validate_browser_url(url: str, allowed_local_origins: set[str]) -> None:
    try:
        validate_public_url(url)
        return
    except ValueError:
        origin = _normalize_local_origin(url)
        if origin not in allowed_local_origins:
            raise ValueError("This localhost origin has not been approved in Settings.")


def _rewrite_local_url(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host == "localhost"
    if not is_loopback:
        return url
    authority = (
        f"host.docker.internal:{parsed.port}"
        if parsed.port is not None
        else "host.docker.internal"
    )
    return urlunsplit((
        parsed.scheme, authority, parsed.path, parsed.query, parsed.fragment
    ))


def _display_url(url: str) -> str:
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() != "host.docker.internal":
        return url
    authority = f"localhost:{parsed.port}" if parsed.port is not None else "localhost"
    return urlunsplit((
        parsed.scheme, authority, parsed.path, parsed.query, parsed.fragment
    ))


def _page_origin(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").rstrip(".").lower()
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = host == "localhost"
    if is_loopback or host == "host.docker.internal":
        return _normalize_local_origin(url)
    port = parsed.port
    default_port = 443 if parsed.scheme == "https" else 80
    port_suffix = f":{port}" if port is not None and port != default_port else ""
    authority_host = f"[{host}]" if ":" in host else host
    return f"{parsed.scheme}://{authority_host}{port_suffix}"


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
            try:
                await session.context.close()
            finally:
                session.secret_values.clear()
                _clear_workspace_preview(session)


def _clear_workspace_preview(session: BrowserSession) -> None:
    directory = session.workspace_preview_dir
    session.workspace_preview_dir = ""
    if directory:
        shutil.rmtree(directory)


def _is_workspace_preview_url(url: str, directory: str) -> bool:
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
            return False
        path = Path(unquote(parsed.path)).resolve()
        root = Path(directory).resolve()
        return path == root or root in path.parents
    except (OSError, ValueError):
        return False


async def _get_session(
    session_id: str, allowed_local_origins: set[str]
) -> BrowserSession:
    async with sessions_lock:
        existing = sessions.get(session_id)
        if existing is not None:
            existing.last_used = time.monotonic()
            existing.allowed_local_origins = allowed_local_origins
            return existing
        if len(sessions) >= MAX_SESSIONS:
            raise HTTPException(
                status_code=429,
                detail=f"All {MAX_SESSIONS} browser session slots are in use. Try again later.",
            )
        browser = await _get_browser()
        context = await browser.new_context(
            viewport={"width": 1440, "height": 1000},
            accept_downloads=True,
            service_workers="block",
        )

        session = BrowserSession(
            context=context,
            page=None,
            allowed_local_origins=allowed_local_origins,
        )

        async def filter_request(route: Any) -> None:
            if session.workspace_preview_dir:
                if _is_workspace_preview_url(
                    route.request.url, session.workspace_preview_dir
                ):
                    await route.continue_()
                else:
                    await route.abort("blockedbyclient")
                return
            try:
                await asyncio.to_thread(
                    _validate_browser_url,
                    route.request.url,
                    session.allowed_local_origins,
                )
            except ValueError:
                await route.abort("blockedbyclient")
                return
            await route.continue_(url=_rewrite_local_url(route.request.url))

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
        session.page = page
        sessions[session_id] = session
        return session


async def _page_text(page: Any, secret_values: set[str] | tuple[str, ...] = ()) -> str:
    try:
        text = await page.locator("body").inner_text(timeout=3000)
        return _redact_secrets(text, secret_values)[:MAX_PAGE_TEXT]
    except Exception:
        return ""


def _decode_workspace_file(filename: str, encoded_content: str) -> tuple[str, bytes]:
    basename = Path(filename.replace("\\", "/")).name
    suffix = Path(basename).suffix.lower()
    if (
        not basename
        or basename in {".", ".."}
        or basename != filename
        or suffix not in WORKSPACE_PREVIEW_EXTENSIONS
    ):
        raise ValueError("Choose an HTML or image file from /workspace to preview.")
    try:
        content = base64.b64decode(encoded_content, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("The workspace preview file was not encoded correctly.") from error
    if not content or len(content) > MAX_WORKSPACE_PREVIEW_BYTES:
        raise ValueError("Workspace preview files must be between 1 byte and 8 MB.")
    if suffix in {".html", ".htm"}:
        try:
            document = content.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("HTML workspace files must use UTF-8 encoding.") from error
        csp = (
            '<meta http-equiv="Content-Security-Policy" content="'
            "default-src 'none'; img-src data: blob:; style-src 'unsafe-inline' data:; "
            "script-src 'unsafe-inline'; connect-src 'none'; frame-src 'none'; "
            "object-src 'none'; base-uri 'none'; form-action 'none'"
            '">'
        )
        head = re.search(r"<head\b[^>]*>", document, flags=re.IGNORECASE)
        if head:
            document = f"{document[:head.end()]}{csp}{document[head.end():]}"
        else:
            document = f"<!doctype html><html><head><meta charset=\"utf-8\">{csp}</head><body>{document}</body></html>"
        content = document.encode("utf-8")
    elif suffix == ".png" and not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("File content does not match the PNG extension.")
    elif suffix in {".jpg", ".jpeg"} and not content.startswith(b"\xff\xd8\xff"):
        raise ValueError("File content does not match the JPEG extension.")
    elif suffix == ".gif" and not content.startswith((b"GIF87a", b"GIF89a")):
        raise ValueError("File content does not match the GIF extension.")
    elif suffix == ".webp" and not (
        content.startswith(b"RIFF") and content[8:12] == b"WEBP"
    ):
        raise ValueError("File content does not match the WebP extension.")
    return basename, content


def _redact_secrets(value: str, secret_values: set[str] | tuple[str, ...]) -> str:
    for secret in secret_values:
        if secret:
            value = value.replace(secret, "[redacted]")
    return value


async def _safe_page_title(page: Any, secret_values: set[str]) -> str:
    return _redact_secrets(await page.title(), secret_values)


def _safe_page_url(url: str, secret_values: set[str]) -> str:
    return _redact_secrets(_display_url(url), secret_values)


def _encoded(data: bytes, limit: int, kind: str) -> str:
    if len(data) > limit:
        raise HTTPException(
            status_code=413,
            detail=f"The {kind} exceeded the {limit // (1024 * 1024)} MB output limit.",
        )
    return base64.b64encode(data).decode("ascii")


async def _download_payload(download: Any) -> dict[str, Any]:
    if await download.failure():
        raise ValueError("The website could not complete its download.")
    path = await download.path()
    if not path:
        raise ValueError("The browser could not access the downloaded file.")
    try:
        with open(path, "rb") as file:
            data = file.read(MAX_BROWSER_DOWNLOAD_BYTES + 1)
    except OSError as error:
        raise ValueError("The browser could not read the downloaded file.") from error
    if len(data) > MAX_BROWSER_DOWNLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Browser downloads are limited to 128 MB.",
        )
    if not data:
        raise ValueError("The downloaded file is empty.")
    filename = download.suggested_filename.replace("\\", "/").rsplit("/", 1)[-1]
    if not filename:
        filename = "browser-download"
    media_type = {
        ".csv": "text/csv",
        ".json": "application/json",
        ".tsv": "text/tab-separated-values",
        ".txt": "text/plain",
    }.get(os.path.splitext(filename)[1].lower())
    return {
        "filename": filename,
        "media_type": media_type or mimetypes.guess_type(filename)[0] or "application/octet-stream",
        "size": len(data),
        "data": _encoded(data, MAX_BROWSER_DOWNLOAD_BYTES, "browser download"),
    }


async def _download_url_payload(page: Any, url: str) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    download_future = loop.create_future()

    def capture_download(download: Any) -> None:
        if not download_future.done():
            download_future.set_result(download)

    page.on("download", capture_download)
    try:
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=25000)
        except Exception:
            if not download_future.done():
                raise
        try:
            download = await asyncio.wait_for(
                asyncio.shield(download_future), timeout=0.25
            )
        except asyncio.TimeoutError:
            download = None
        if download is not None:
            return await _download_payload(download)

        inline = await page.evaluate(
            """async (maxBytes) => {
                const response = await fetch(location.href, {
                    cache: 'no-store',
                    credentials: 'omit',
                });
                if (!response.ok) return {error: `Download request returned HTTP ${response.status}.`};
                const reader = response.body?.getReader();
                if (!reader) return {error: 'The response has no downloadable body.'};
                const chunks = [];
                let size = 0;
                while (true) {
                    const {done, value} = await reader.read();
                    if (done) break;
                    size += value.byteLength;
                    if (size > maxBytes) {
                        await reader.cancel();
                        return {too_large: true};
                    }
                    chunks.push(value);
                }
                if (!size) return {error: 'The downloaded file is empty.'};
                const bytes = new Uint8Array(size);
                let offset = 0;
                for (const chunk of chunks) {
                    bytes.set(chunk, offset);
                    offset += chunk.byteLength;
                }
                let binary = '';
                for (let start = 0; start < bytes.length; start += 32768) {
                    binary += String.fromCharCode(...bytes.subarray(start, start + 32768));
                }
                return {
                    data: btoa(binary),
                    media_type: response.headers.get('content-type') || 'application/octet-stream',
                    size,
                };
            }""",
            MAX_BROWSER_DOWNLOAD_BYTES,
        )
        if inline.get("too_large"):
            raise HTTPException(
                status_code=413,
                detail="Browser downloads are limited to 128 MB.",
            )
        if inline.get("error"):
            raise ValueError(inline["error"])
        filename = unquote(urlsplit(page.url).path.rsplit("/", 1)[-1]) or "browser-download"
        media_type = str(inline.get("media_type", "application/octet-stream")).split(";", 1)[0]
        return {
            "filename": filename,
            "media_type": media_type[:120] or "application/octet-stream",
            "size": inline["size"],
            "data": inline["data"],
        }
    finally:
        page.remove_listener("download", capture_download)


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
    try:
        allowed_local_origins = {
            _normalize_local_origin(origin) for origin in request.allowed_local_origins
        }
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if request.action in {"navigate", "download"} and request.url:
        try:
            _validate_browser_url(request.url, allowed_local_origins)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    if request.action in {"click", "fill", "fill_saved_credential"} and not request.selector.strip():
        raise HTTPException(status_code=400, detail="A selector is required for this action.")
    credential_origin = ""
    if request.action == "fill_saved_credential":
        try:
            credential_origin = _page_origin(request.credential_origin)
        except ValueError as error:
            raise HTTPException(
                status_code=400,
                detail="The saved credential origin is invalid.",
            ) from error
        if (
            not request.credential_value
            or request.credential_field not in {"username", "password"}
            or (
                credential_origin.startswith("http://")
                and credential_origin not in allowed_local_origins
            )
        ):
            raise HTTPException(
                status_code=400,
                detail="The saved credential is not authorized for this origin.",
            )
    if request.action == "download" and not request.url and not request.selector.strip():
        raise HTTPException(
            status_code=400,
            detail="Provide a public download URL or a selector for a download link.",
        )
    workspace_file: tuple[str, bytes] | None = None
    if request.action == "open_workspace_file":
        try:
            workspace_file = _decode_workspace_file(
                request.workspace_file_name, request.workspace_file_content
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    if request.action == "close":
        await _close_session(request.session_id)
        return {"action": "close", "status": "complete", "text": "Browser session closed."}

    session = await _get_session(request.session_id, allowed_local_origins)
    async with session.lock:
        page = session.page
        try:
            is_workspace_preview = bool(
                session.workspace_preview_dir
                and _is_workspace_preview_url(page.url, session.workspace_preview_dir)
            )
            if request.action == "navigate":
                _clear_workspace_preview(session)
            elif request.action == "open_workspace_file":
                pass
            elif is_workspace_preview and request.action in {"click", "fill", "screenshot"}:
                pass
            elif session.workspace_preview_dir:
                raise HTTPException(
                    status_code=400,
                    detail="Navigate to a website before using this browser action.",
                )
            else:
                try:
                    _validate_browser_url(page.url, session.allowed_local_origins)
                except ValueError as error:
                    raise HTTPException(
                        status_code=403,
                        detail="The current page origin is not approved.",
                    ) from error
            if request.action in {"screenshot", "pdf", "open_workspace_file"} and session.secret_values:
                raise HTTPException(
                    status_code=403,
                    detail="Screenshots, PDFs, and workspace previews are disabled after saved credentials are used in this browser session.",
                )
            if request.action == "navigate":
                await page.goto(
                    _rewrite_local_url(request.url),
                    wait_until="domcontentloaded",
                    timeout=25000,
                )
            elif request.action == "open_workspace_file" and workspace_file:
                filename, content = workspace_file
                _clear_workspace_preview(session)
                preview_dir = Path(tempfile.mkdtemp(prefix="vesper-workspace-preview-"))
                session.workspace_preview_dir = str(preview_dir.resolve())
                target = preview_dir / f"artifact{Path(filename).suffix.lower()}"
                target.write_bytes(content)
                await page.goto(target.as_uri(), wait_until="domcontentloaded", timeout=25000)
                image = await page.screenshot(full_page=True, animations="disabled")
                session.last_used = time.monotonic()
                return {
                    "action": request.action,
                    "status": "complete",
                    "url": "",
                    "title": f"Workspace file: {filename}",
                    "text": await _page_text(page, session.secret_values),
                    "screenshot": _encoded(image, MAX_SCREENSHOT_BYTES, "screenshot"),
                }
            elif request.action in {"click", "fill", "fill_saved_credential"}:
                role_match = ROLE_SELECTOR.fullmatch(request.selector)
                if role_match:
                    locator = page.get_by_role(role_match.group(1), name=role_match.group(2)) if role_match.group(2) else page.get_by_role(role_match.group(1))
                else:
                    locator = page.locator(request.selector)
                if request.action == "click":
                    await locator.first.click(timeout=10000)
                elif request.action == "fill_saved_credential":
                    if _page_origin(page.url) != credential_origin:
                        raise ValueError("The page origin does not match the saved credential.")
                    session.secret_values.add(request.credential_value)
                    await locator.first.fill(request.credential_value, timeout=10000)
                    session.last_used = time.monotonic()
                    return {
                        "action": request.action,
                        "status": "complete",
                        "url": _safe_page_url(page.url, session.secret_values),
                        "title": "Saved login field filled",
                        "text": "",
                    }
                else:
                    await locator.first.fill(request.text, timeout=10000)
            elif request.action == "download":
                if request.url:
                    payload = await _download_url_payload(
                        page, _rewrite_local_url(request.url)
                    )
                else:
                    async with page.expect_download(timeout=25000) as download_info:
                        role_match = ROLE_SELECTOR.fullmatch(request.selector)
                        if role_match:
                            locator = (
                                page.get_by_role(role_match.group(1), name=role_match.group(2))
                                if role_match.group(2)
                                else page.get_by_role(role_match.group(1))
                            )
                        else:
                            locator = page.locator(request.selector)
                        await locator.first.click(timeout=10000)
                    payload = await _download_payload(await download_info.value)
                payload["filename"] = _redact_secrets(
                    payload["filename"], session.secret_values
                )
                return {
                    "action": "download",
                    "status": "complete",
                    "url": _safe_page_url(request.url or page.url, session.secret_values),
                    "title": await _safe_page_title(page, session.secret_values),
                    "text": await _page_text(page, session.secret_values),
                    "download": payload,
                }
            elif request.action == "screenshot":
                image = await page.screenshot(full_page=True, animations="disabled")
                return {
                    "action": "screenshot",
                    "status": "complete",
                    "url": _safe_page_url(page.url, session.secret_values),
                    "title": await _safe_page_title(page, session.secret_values),
                    "text": await _page_text(page, session.secret_values),
                    "screenshot": _encoded(image, MAX_SCREENSHOT_BYTES, "screenshot"),
                }
            elif request.action == "pdf":
                document = await page.pdf(format="A4", print_background=True)
                return {
                    "action": "pdf",
                    "status": "complete",
                    "url": _safe_page_url(page.url, session.secret_values),
                    "title": await _safe_page_title(page, session.secret_values),
                    "text": await _page_text(page, session.secret_values),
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
            "url": _safe_page_url(page.url, session.secret_values),
            "title": await _safe_page_title(page, session.secret_values),
            "text": await _page_text(page, session.secret_values),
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
