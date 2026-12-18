import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes import (
    delete_browser_credential,
    list_browser_credentials,
    save_browser_credential,
)
from app.core.browser_credentials import decrypt_browser_credential
from app.core.config import settings
from app.models.database import Base, BrowserCredential, User
from app.schemas.schemas import BrowserCredentialCreate, SettingsUpdate


class BrowserCredentialTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = User(
            username="credentialuser",
            email="credential@example.com",
            password_hash="hash",
        )
        self.other_user = User(
            username="otheruser",
            email="other@example.com",
            password_hash="hash",
        )
        self.db.add_all([self.user, self.other_user])
        self.db.commit()
        self.config = patch.multiple(
            settings,
            browser_credential_encryption_key="",
            jwt_secret="test-only-secret-that-is-long-enough",
        )
        self.config.start()

    def tearDown(self):
        self.config.stop()
        self.db.close()
        self.engine.dispose()

    def payload(self, label="School portal", password="do-not-expose-this"):
        return BrowserCredentialCreate(
            origin="http://127.0.0.1:5000/",
            label=label,
            username="student@example.com",
            password=password,
        )

    def test_saves_encrypted_credentials_and_lists_metadata_only(self):
        response = save_browser_credential(self.payload(), self.db, self.user)
        stored = self.db.get(BrowserCredential, response["id"])
        listed = list_browser_credentials(self.db, self.user)

        self.assertEqual(stored.origin, "http://localhost:5000")
        self.assertNotIn("do-not-expose-this", stored.encrypted_password)
        self.assertNotIn("student@example.com", stored.encrypted_username)
        self.assertEqual(
            decrypt_browser_credential(stored.encrypted_password),
            "do-not-expose-this",
        )
        self.assertEqual(listed[0]["label"], "School portal")
        self.assertNotIn("password", listed[0])
        self.assertNotIn("username", listed[0])

    def test_replaces_existing_origin_and_label_credential(self):
        first = save_browser_credential(self.payload(), self.db, self.user)
        replacement = BrowserCredentialCreate(
            origin="http://localhost:5000",
            label="School portal",
            username="new-user",
            password="replacement-secret",
        )

        second = save_browser_credential(replacement, self.db, self.user)

        self.assertEqual(second["id"], first["id"])
        self.assertEqual(
            decrypt_browser_credential(
                self.db.get(BrowserCredential, second["id"]).encrypted_password
            ),
            "replacement-secret",
        )

    def test_credentials_cannot_be_deleted_by_another_user(self):
        saved = save_browser_credential(self.payload(), self.db, self.user)

        with self.assertRaises(HTTPException) as raised:
            delete_browser_credential(saved["id"], self.db, self.other_user)

        self.assertEqual(raised.exception.status_code, 404)

    def test_local_allowlist_normalizes_loopback_aliases_and_rejects_lan_hosts(self):
        settings_update = SettingsUpdate(
            local_browser_origins=[
                "http://localhost:5000",
                "http://127.0.0.1:5000/",
            ]
        )

        self.assertEqual(
            settings_update.local_browser_origins,
            ["http://localhost:5000"],
        )
        with self.assertRaises(ValueError):
            SettingsUpdate(local_browser_origins=["http://192.168.1.10:5000"])

    def test_rejects_credentials_for_insecure_public_origins(self):
        with self.assertRaises(ValueError):
            BrowserCredentialCreate(
                origin="http://school.example.com",
                label="School",
                username="student",
                password="secret",
            )

    def test_refuses_to_store_credentials_with_a_placeholder_encryption_secret(self):
        with patch.object(settings, "jwt_secret", "change-me-to-a-long-random-secret"):
            with self.assertRaises(HTTPException) as raised:
                save_browser_credential(self.payload(), self.db, self.user)
        self.assertEqual(raised.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
