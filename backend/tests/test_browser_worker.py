import asyncio
import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from browser_worker import (
    ActionRequest,
    _authorize,
    BrowserSession,
    MAX_BROWSER_DOWNLOAD_BYTES,
    _clear_workspace_preview,
    _decode_workspace_file,
    _download_payload,
    _download_url_payload,
    _is_workspace_preview_url,
    _page_origin,
    _page_text,
    _rewrite_local_url,
    _validate_browser_url,
    browser_action,
    validate_public_url,
)


class BrowserWorkerPolicyTests(unittest.TestCase):
    worker_token = "worker-secret-that-is-at-least-thirty-two-characters"

    def test_browser_download_limit_is_128_mib(self):
        self.assertEqual(MAX_BROWSER_DOWNLOAD_BYTES, 128 * 1024 * 1024)

    def test_allows_public_http_and_https_addresses(self):
        validate_public_url("https://1.1.1.1/")
        validate_public_url("http://8.8.8.8:8080/status")

    def test_blocks_local_private_and_non_http_destinations(self):
        for url in (
            "http://localhost/",
            "http://127.0.0.1/",
            "http://10.1.2.3/",
            "http://[::1]/",
            "http://service.local/",
            "file:///etc/passwd",
            "https://user:password@example.com/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_public_url(url)

    def test_localhost_access_requires_an_exact_approved_origin(self):
        with self.assertRaisesRegex(ValueError, "approved in Settings"):
            _validate_browser_url("http://localhost:5000/login", set())

        _validate_browser_url(
            "http://127.0.0.1:5000/login",
            {"http://localhost:5000"},
        )
        self.assertEqual(
            _rewrite_local_url("http://127.0.0.1:5000/login?next=%2F"),
            "http://host.docker.internal:5000/login?next=%2F",
        )
        self.assertEqual(
            _page_origin("http://host.docker.internal:5000/login"),
            "http://localhost:5000",
        )

    def test_localhost_allowlist_does_not_grant_other_private_hosts(self):
        with self.assertRaises(ValueError):
            _validate_browser_url(
                "http://192.168.1.10:5000/",
                {"http://localhost:5000"},
            )

    def test_blocks_public_hostnames_that_resolve_to_private_addresses(self):
        private_record = (
            2,
            1,
            6,
            "",
            ("192.168.1.25", 443),
        )
        with patch("browser_worker.socket.getaddrinfo", return_value=[private_record]):
            with self.assertRaisesRegex(ValueError, "Private and local"):
                validate_public_url("https://public-looking.example")

    def test_blocks_dns_answers_with_any_non_public_address(self):
        public_record = (2, 1, 6, "", ("1.1.1.1", 443))
        private_record = (2, 1, 6, "", ("169.254.169.254", 443))
        with patch(
            "browser_worker.socket.getaddrinfo",
            return_value=[public_record, private_record],
        ):
            with self.assertRaisesRegex(ValueError, "Private and local"):
                validate_public_url("https://mixed.example")

    def test_workspace_html_preview_is_csp_restricted_and_paths_are_confined(self):
        encoded = base64.b64encode(
                b"<html><head></head><body><script>window.ok = true</script></body></html>"
        ).decode("ascii")
        filename, content = _decode_workspace_file("chart.html", encoded)

        self.assertEqual(filename, "chart.html")
        self.assertIn(b"connect-src 'none'", content)
        self.assertIn(b"window.ok = true", content)
        with self.assertRaisesRegex(ValueError, "Choose an HTML or image"):
                _decode_workspace_file("../outside.html", encoded)
        with self.assertRaisesRegex(ValueError, "Choose an HTML or image"):
                _decode_workspace_file("data.csv", encoded)

        with tempfile.TemporaryDirectory() as directory:
                file_path = os.path.join(directory, "artifact.html")
                with open(file_path, "w", encoding="utf-8") as file:
                    file.write("<h1>Preview</h1>")
                self.assertTrue(_is_workspace_preview_url(
                    Path(file_path).as_uri(), directory
                ))
                self.assertFalse(_is_workspace_preview_url(
                    "https://example.com/", directory
                ))
                self.assertFalse(_is_workspace_preview_url(
                    Path(os.path.dirname(directory), "outside.html").as_uri(), directory
                ))

    def test_browser_worker_opens_selected_workspace_file_in_isolated_preview(self):
        class FakeLocator:
                async def inner_text(self, **_kwargs):
                    return "Rendered chart"

        class FakePage:
                url = "about:blank"

                def __init__(self):
                    self.goto_url = ""

                async def goto(self, url, **_kwargs):
                    self.goto_url = url
                    self.url = url

                async def screenshot(self, **_kwargs):
                    return b"rendered-image"

                def locator(self, _selector):
                    return FakeLocator()

        page = FakePage()
        session = BrowserSession(context=None, page=page)
        content = b"\x89PNG\r\n\x1a\npreview"
        request = ActionRequest(
                session_id="d" * 32,
                action="open_workspace_file",
                workspace_file_name="plot.png",
                workspace_file_content=base64.b64encode(content).decode("ascii"),
        )

        async def get_session(*_args):
                return session

        with (
                patch("browser_worker._authorize"),
                patch("browser_worker._get_session", new=AsyncMock(side_effect=get_session)),
        ):
                result = asyncio.run(browser_action(request, authorization="Bearer worker-token"))

        try:
                self.assertEqual(result["action"], "open_workspace_file")
                self.assertEqual(result["text"], "Rendered chart")
                self.assertEqual(result["title"], "Workspace file: plot.png")
                self.assertTrue(_is_workspace_preview_url(
                    page.goto_url, session.workspace_preview_dir
                ))
        finally:
                _clear_workspace_preview(session)

    def test_requires_the_shared_worker_token(self):
        with patch("browser_worker.WORKER_TOKEN", self.worker_token):
            _authorize(f"Bearer {self.worker_token}")
            with self.assertRaises(HTTPException) as raised:
                _authorize("Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)

    def test_accepts_download_action(self):
        request = ActionRequest(
            session_id="a" * 32,
            action="download",
            selector="a.download",
        )

        self.assertEqual(request.action, "download")

    def test_validates_saved_credential_action_payload(self):
        request = ActionRequest(
            session_id="a" * 32,
            action="fill_saved_credential",
            selector="#password",
            credential_origin="http://localhost:5000",
            credential_field="password",
            credential_value="private-value",
            allowed_local_origins=["http://localhost:5000"],
        )

        self.assertEqual(request.credential_value, "private-value")

    def test_saved_credential_fill_never_returns_page_text(self):
        class FakeLocator:
            first = None

            def __init__(self):
                self.first = self
                self.value = ""

            async def fill(self, value, **_kwargs):
                self.value = value

        class FakePage:
            url = "http://localhost:5000/login"

            def __init__(self):
                self.input = FakeLocator()

            def locator(self, _selector):
                return self.input

        page = FakePage()
        session = BrowserSession(
            context=None,
            page=page,
            allowed_local_origins={"http://localhost:5000"},
        )
        request = ActionRequest(
            session_id="b" * 32,
            action="fill_saved_credential",
            selector="#password",
            allowed_local_origins=["http://localhost:5000"],
            credential_origin="http://localhost:5000",
            credential_field="password",
            credential_value="private-password",
        )

        async def get_session(*_args):
            return session

        with (
            patch("browser_worker._authorize"),
            patch("browser_worker._get_session", new=AsyncMock(side_effect=get_session)),
        ):
            result = asyncio.run(browser_action(request, authorization="Bearer worker-token"))

        self.assertEqual(page.input.value, "private-password")
        self.assertEqual(result["text"], "")
        self.assertNotIn("private-password", str(result))

    def test_saved_login_redacts_page_text_and_blocks_screenshots(self):
        class FakeLocator:
            async def inner_text(self, **_kwargs):
                return "Password was private-password"

        class FakePage:
            url = "http://localhost:5000/account"

            def locator(self, _selector):
                return FakeLocator()

        page = FakePage()
        session = BrowserSession(
            context=None,
            page=page,
            allowed_local_origins={"http://localhost:5000"},
            secret_values={"private-password"},
        )
        request = ActionRequest(
            session_id="c" * 32,
            action="screenshot",
            allowed_local_origins=["http://localhost:5000"],
        )

        self.assertEqual(
            asyncio.run(_page_text(page, session.secret_values)),
            "Password was [redacted]",
        )

        async def get_session(*_args):
            return session

        with (
            patch("browser_worker._authorize"),
            patch("browser_worker._get_session", new=AsyncMock(side_effect=get_session)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(browser_action(request, authorization="Bearer worker-token"))

        self.assertEqual(raised.exception.status_code, 403)
        self.assertNotIn("private-password", raised.exception.detail)

    def test_download_payload_is_encoded_and_limited(self):
        class FakeDownload:
            suggested_filename = "dataset.csv"

            def __init__(self, path):
                self._path = path

            async def failure(self):
                return None

            async def path(self):
                return self._path

        with tempfile.NamedTemporaryFile(delete=False) as file:
            file.write(b"name,value\none,1\n")
            path = file.name
        try:
            result = asyncio.run(_download_payload(FakeDownload(path)))
        finally:
            os.unlink(path)

        self.assertEqual(result["filename"], "dataset.csv")
        self.assertEqual(result["media_type"], "text/csv")
        self.assertEqual(base64.b64decode(result["data"]), b"name,value\none,1\n")
        self.assertEqual(result["size"], 17)

    def test_direct_inline_dataset_url_can_be_downloaded(self):
        class FakePage:
            url = "https://example.com/dataset.csv"

            def on(self, event, callback):
                self.callback = callback

            def remove_listener(self, event, callback):
                if callback is not self.callback:
                    raise AssertionError("The download listener was not removed.")

            async def goto(self, url, **_kwargs):
                self.url = url

            async def evaluate(self, _script, _limit):
                content = b"a,b\n1,2\n"
                return {
                    "data": base64.b64encode(content).decode("ascii"),
                    "media_type": "text/csv; charset=utf-8",
                    "size": len(content),
                }

        result = asyncio.run(
            _download_url_payload(FakePage(), "https://example.com/dataset.csv")
        )

        self.assertEqual(result["filename"], "dataset.csv")
        self.assertEqual(result["media_type"], "text/csv")
        self.assertEqual(base64.b64decode(result["data"]), b"a,b\n1,2\n")

    def test_rejects_downloads_over_the_configured_limit(self):
        class FakeDownload:
            suggested_filename = "large.bin"

            def __init__(self, path):
                self._path = path

            async def failure(self):
                return None

            async def path(self):
                return self._path

        with tempfile.NamedTemporaryFile(delete=False) as file:
            file.write(b"12345")
            path = file.name
        try:
            with (
                patch("browser_worker.MAX_BROWSER_DOWNLOAD_BYTES", 4),
                self.assertRaises(HTTPException) as raised,
            ):
                asyncio.run(_download_payload(FakeDownload(path)))
        finally:
            os.unlink(path)

        self.assertEqual(raised.exception.status_code, 413)


if __name__ == "__main__":
    unittest.main()
