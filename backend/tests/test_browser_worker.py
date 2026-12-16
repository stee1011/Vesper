import unittest
from unittest.mock import patch

from fastapi import HTTPException

from browser_worker import _authorize, validate_public_url


class BrowserWorkerPolicyTests(unittest.TestCase):
    worker_token = "worker-secret-that-is-at-least-thirty-two-characters"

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

    def test_requires_the_shared_worker_token(self):
        with patch("browser_worker.WORKER_TOKEN", self.worker_token):
            _authorize(f"Bearer {self.worker_token}")
            with self.assertRaises(HTTPException) as raised:
                _authorize("Bearer wrong")
        self.assertEqual(raised.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
