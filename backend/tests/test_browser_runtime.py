import base64
import unittest
from unittest.mock import patch

from app.core.browser_runtime import BrowserManager, BrowserRuntimeUnavailable

WORKER_TOKEN = "worker-secret-that-is-at-least-thirty-two-characters"


class FakeResponse:
    def raise_for_status(self):
        return None

    @staticmethod
    def json():
        return {"action": "navigate", "status": "complete", "url": "https://example.com"}


class BrowserRuntimeTests(unittest.TestCase):
    def test_requires_worker_authentication_configuration(self):
        manager = BrowserManager()
        with patch("app.core.browser_runtime.settings.browser_worker_token", ""):
            with self.assertRaisesRegex(BrowserRuntimeUnavailable, "BROWSER_WORKER_TOKEN"):
                manager.execute(1, 2, "navigate", url="https://example.com")

    def test_rejects_missing_action_arguments_before_contacting_worker(self):
        manager = BrowserManager()
        with patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN):
            with self.assertRaisesRegex(ValueError, "URL is required"):
                manager.execute(1, 2, "navigate")
            with self.assertRaisesRegex(ValueError, "selector is required"):
                manager.execute(1, 2, "click")
            with self.assertRaisesRegex(ValueError, "selector is required"):
                manager.execute(1, 2, "fill", text="")

    def test_posts_conversation_scoped_action_with_worker_bearer_token(self):
        manager = BrowserManager()
        with (
            patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN),
            patch("app.core.browser_runtime.httpx.post", return_value=FakeResponse()) as post,
        ):
            result = manager.execute(7, 42, "navigate", url="https://example.com")

        self.assertEqual(result["status"], "complete")
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], f"Bearer {WORKER_TOKEN}")
        self.assertEqual(post.call_args.kwargs["json"]["action"], "navigate")
        self.assertEqual(len(post.call_args.kwargs["json"]["session_id"]), 32)

    def test_posts_download_action_to_the_isolated_worker(self):
        manager = BrowserManager()
        with (
            patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN),
            patch("app.core.browser_runtime.httpx.post", return_value=FakeResponse()) as post,
        ):
            manager.execute(7, 42, "download", selector="a.dataset")

        self.assertEqual(post.call_args.kwargs["json"]["action"], "download")
        self.assertEqual(post.call_args.kwargs["json"]["selector"], "a.dataset")

    def test_posts_only_selected_workspace_file_bytes_for_preview(self):
        manager = BrowserManager()
        content = b"<html><body>preview</body></html>"
        with (
            patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN),
            patch("app.core.browser_runtime.httpx.post", return_value=FakeResponse()) as post,
        ):
            manager.execute(
                7,
                42,
                "open_workspace_file",
                workspace_file_name="report.html",
                workspace_file_content=content,
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["workspace_file_name"], "report.html")
        self.assertEqual(
            base64.b64decode(payload["workspace_file_content"]),
            content,
        )
        with patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN):
            with self.assertRaisesRegex(ValueError, "HTML or image"):
                manager.execute(
                    7,
                    42,
                    "open_workspace_file",
                    workspace_file_name="secrets.csv",
                    workspace_file_content=b"secret",
                )

    def test_posts_approved_local_origin_and_secret_to_worker_without_returning_it(self):
        manager = BrowserManager()
        with (
            patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN),
            patch(
                "app.core.browser_runtime.httpx.post",
                return_value=FakeResponse(),
            ) as post,
        ):
            result = manager.execute(
                7,
                42,
                "fill_saved_credential",
                selector="#password",
                allowed_local_origins=["http://localhost:5000"],
                credential_origin="http://localhost:5000",
                credential_field="password",
                credential_value="private-password",
            )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["allowed_local_origins"], ["http://localhost:5000"])
        self.assertEqual(payload["credential_value"], "private-password")
        self.assertNotIn("private-password", result.values())

    def test_rejects_oversized_action_arguments(self):
        manager = BrowserManager()
        with patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN):
            with self.assertRaisesRegex(ValueError, "exceed the allowed size"):
                manager.execute(1, 2, "navigate", url="https://example.com", text="x" * 5001)
            with self.assertRaisesRegex(ValueError, "download URL or selector"):
                manager.execute(1, 2, "download")


if __name__ == "__main__":
    unittest.main()
