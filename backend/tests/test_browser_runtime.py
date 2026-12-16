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

    def test_rejects_oversized_action_arguments(self):
        manager = BrowserManager()
        with patch("app.core.browser_runtime.settings.browser_worker_token", WORKER_TOKEN):
            with self.assertRaisesRegex(ValueError, "exceed the allowed size"):
                manager.execute(1, 2, "navigate", url="https://example.com", text="x" * 5001)


if __name__ == "__main__":
    unittest.main()
