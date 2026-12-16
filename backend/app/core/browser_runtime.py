import hashlib
from typing import Any

import httpx

from .config import settings


class BrowserRuntimeUnavailable(RuntimeError):
    pass


class BrowserManager:
    def execute(
        self,
        user_id: int,
        conversation_id: int,
        action: str,
        url: str = "",
        selector: str = "",
        text: str = "",
    ) -> dict[str, Any]:
        if (
            len(settings.browser_worker_token) < 32
            or settings.browser_worker_token == "replace-with-a-long-random-secret"
        ):
            raise BrowserRuntimeUnavailable(
                "Browser automation is not configured. Set BROWSER_WORKER_TOKEN in backend/.env."
            )
        if action not in {"navigate", "click", "fill", "screenshot", "pdf", "close"}:
            raise ValueError("Unsupported browser action.")
        if len(url) > 2048 or len(selector) > 1000 or len(text) > 5000:
            raise ValueError("Browser action arguments exceed the allowed size.")
        if action == "navigate" and not url:
            raise ValueError("A URL is required to navigate.")
        if action in {"click", "fill"} and not selector:
            raise ValueError("A selector is required for this browser action.")
        session_id = hashlib.sha256(
            f"{user_id}:{conversation_id}".encode("utf-8")
        ).hexdigest()[:32]
        try:
            response = httpx.post(
                f"{settings.browser_worker_url.rstrip('/')}/action",
                headers={"Authorization": f"Bearer {settings.browser_worker_token}"},
                json={
                    "session_id": session_id,
                    "action": action,
                    "url": url,
                    "selector": selector,
                    "text": text,
                },
                timeout=httpx.Timeout(5.0 if action == "close" else 45.0),
            )
            response.raise_for_status()
            result = response.json()
        except httpx.HTTPStatusError as error:
            try:
                message = error.response.json().get("detail", "Browser action failed.")
            except (ValueError, AttributeError):
                message = "Browser action failed."
            raise BrowserRuntimeUnavailable(str(message)) from error
        except (httpx.HTTPError, ValueError) as error:
            raise BrowserRuntimeUnavailable(
                f"Browser worker request failed ({type(error).__name__})."
            ) from error
        if not isinstance(result, dict):
            raise BrowserRuntimeUnavailable("Browser worker returned an invalid response.")
        return result

    def cleanup_idle(self) -> None:
        if (
            len(settings.browser_worker_token) < 32
            or settings.browser_worker_token == "replace-with-a-long-random-secret"
        ):
            return
        try:
            httpx.post(
                f"{settings.browser_worker_url.rstrip('/')}/cleanup",
                headers={"Authorization": f"Bearer {settings.browser_worker_token}"},
                timeout=httpx.Timeout(5.0),
            ).raise_for_status()
        except httpx.HTTPError as error:
            raise BrowserRuntimeUnavailable(
                f"Browser session cleanup failed ({type(error).__name__})."
            ) from error


browser_manager = BrowserManager()
