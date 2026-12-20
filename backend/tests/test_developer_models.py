import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.developer_routes import (
    create_registered_model,
    delete_registered_model,
    list_registered_models,
    update_registered_model,
)
from app.api import routes
from app.api.routes import models, validate_model_access
from app.core.config import settings
from app.core.model_registry import decrypt_api_key
from app.models.database import Base, Conversation, SystemModel, User, UserSettings
from app.schemas.schemas import SystemModelCreate, SystemModelUpdate


class DeveloperModelRegistryTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.admin = User(
            username="developer",
            email="developer@example.com",
            password_hash="hash",
        )
        self.other_user = User(
            username="visitor",
            email="visitor@example.com",
            password_hash="hash",
        )
        self.db.add_all([self.admin, self.other_user])
        self.db.commit()
        self.config = patch.multiple(
            settings,
            developer_email="developer@example.com",
            model_key_encryption_key="",
            jwt_secret="test-only-secret-that-is-long-enough",
        )
        self.config.start()

    def tearDown(self):
        self.config.stop()
        self.db.close()
        self.engine.dispose()

    def create_model(self, tier="standard"):
        return create_registered_model(
            SystemModelCreate(
                model_id="provider/example-chat",
                name="Example Chat",
                description="Test model",
                api_url="https://api.example.com/v1/chat/completions",
                api_key="test-provider-secret",
                supports_images=True,
                tier=tier,
            ),
            self.db,
            self.admin,
        )

    def test_registered_key_is_encrypted_and_never_returned(self):
        created = self.create_model()
        stored = self.db.get(SystemModel, created["id"])

        self.assertNotIn("api_key", created)
        self.assertNotIn("test-provider-secret", stored.encrypted_api_key)
        self.assertEqual(decrypt_api_key(stored), "test-provider-secret")
        catalog = models(self.db, self.admin)
        registered = next(item for item in catalog["models"] if item["id"] == stored.model_id)
        self.assertTrue(registered["supports_images"])
        self.assertNotIn("api_key", registered)

    def test_only_configured_developer_can_manage_models(self):
        with self.assertRaises(HTTPException) as error:
            list_registered_models(self.db, self.other_user)

        self.assertEqual(error.exception.status_code, 403)

    def test_model_key_can_be_replaced_without_exposing_existing_value(self):
        created = self.create_model()

        updated = update_registered_model(
            created["id"],
            SystemModelUpdate(api_key="replacement-secret", name="Updated Chat"),
            self.db,
            self.admin,
        )
        stored = self.db.get(SystemModel, created["id"])

        self.assertEqual(updated["name"], "Updated Chat")
        self.assertNotIn("api_key", updated)
        self.assertEqual(decrypt_api_key(stored), "replacement-secret")

    def test_delete_is_rejected_when_a_conversation_uses_the_model(self):
        created = self.create_model()
        conversation = Conversation(user_id=self.admin.id, model=created["model_id"])
        self.db.add(conversation)
        self.db.commit()

        with self.assertRaises(HTTPException) as error:
            delete_registered_model(created["id"], self.db, self.admin)

        self.assertEqual(error.exception.status_code, 409)

    def test_delete_is_rejected_when_a_user_has_it_as_default(self):
        created = self.create_model()
        self.db.add(UserSettings(user_id=self.admin.id, preferred_model=created["model_id"]))
        self.db.commit()

        with self.assertRaises(HTTPException) as error:
            delete_registered_model(created["id"], self.db, self.admin)

        self.assertEqual(error.exception.status_code, 409)

    def test_chat_requests_use_the_registered_url_and_decrypted_key(self):
        from app.schemas.schemas import MessageCreate

        created = self.create_model()
        conversation = Conversation(user_id=self.admin.id, model=created["model_id"])
        self.db.add(conversation)
        self.db.commit()
        request_record = {}

        class FakeResponse:
            status_code = 200

            async def aread(self):
                return b""

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"Registered model response"},"finish_reason":"stop"}]}'
                yield "data: [DONE]"

        class FakeStream:
            async def __aenter__(self):
                return FakeResponse()

            async def __aexit__(self, *_):
                return False

        class FakeClient:
            def __init__(self, **_):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            def stream(self, method, url, headers, json):
                request_record.update(method=method, url=url, headers=headers, body=json)
                return FakeStream()

        async def consume():
            with (
                patch.object(routes.settings, "nvidia_api_key", ""),
                patch.object(routes.settings, "nvidia_api_url", "https://unused.example/v1/chat/completions"),
                patch.object(routes.httpx, "AsyncClient", FakeClient),
            ):
                response = await routes.stream_message(
                    conversation.id,
                    MessageCreate(content="Test the registered provider"),
                    self.db,
                    self.admin,
                )
                return "".join([
                    item.decode() if isinstance(item, bytes) else item
                    async for item in response.body_iterator
                ])

        import asyncio

        events = asyncio.run(consume())

        self.assertEqual(request_record["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(request_record["headers"]["Authorization"], "Bearer test-provider-secret")
        self.assertEqual(request_record["body"]["model"], created["model_id"])
        self.assertNotIn("reasoning_effort", request_record["body"])
        self.assertIn("Registered model response", events)

    def test_premium_registry_models_require_an_entitlement(self):
        created = self.create_model(tier="premium")
        model_id = created["model_id"]

        with self.assertRaises(HTTPException) as error:
            validate_model_access(model_id, self.db, self.other_user)

        self.assertEqual(error.exception.status_code, 403)

    def test_builtin_nemotron_can_be_registered_with_a_managed_key(self):
        created = create_registered_model(
            SystemModelCreate(
                model_id=settings.nemotron_model,
                name="Managed Nemotron",
                api_url="https://integrate.api.nvidia.com/v1/chat/completions",
                api_key="managed-nemotron-secret",
                supports_images=True,
                tier="premium",
            ),
            self.db,
            self.admin,
        )

        catalog = models(self.db, self.admin)
        options = [item for item in catalog["models"] if item["id"] == settings.nemotron_model]

        self.assertEqual(created["model_id"], settings.nemotron_model)
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0]["name"], "Managed Nemotron")
        self.assertNotIn("api_key", options[0])

    def test_builtin_google_models_cannot_be_registered_as_duplicates(self):
        for model_id in (
            "gemini-4-hydrogen",
            "gemma-4-31b-it",
            "openai/gpt-oss-120b",
        ):
            with self.subTest(model_id=model_id):
                with self.assertRaises(HTTPException) as error:
                    create_registered_model(
                        SystemModelCreate(
                            model_id=model_id,
                            name=f"Duplicate {model_id}",
                            api_url="https://example.com/v1/chat/completions",
                            api_key="duplicate-secret",
                            tier="premium",
                        ),
                        self.db,
                        self.admin,
                    )

                self.assertEqual(error.exception.status_code, 409)

    def test_gemma_model_uses_shared_credentials_and_compatible_tools(self):
        from app.schemas.schemas import MessageCreate

        model_id = "gemma-4-31b-it"
        conversation = Conversation(user_id=self.admin.id, model=model_id)
        self.db.add(conversation)
        self.db.commit()
        request_record = {}

        class FakeResponse:
            status_code = 200

            async def aread(self):
                return b""

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"Gemma response"},"finish_reason":"stop"}]}'
                yield "data: [DONE]"

        class FakeStream:
            async def __aenter__(self):
                return FakeResponse()

            async def __aexit__(self, *_):
                return False

        class FakeClient:
            def __init__(self, **_):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            def stream(self, method, url, headers, json):
                request_record.update(method=method, url=url, headers=headers, body=json)
                return FakeStream()

        async def consume():
            with (
                patch.object(routes.settings, "gemini_api_key", "test-google-key"),
                patch.object(
                    routes.settings,
                    "gemini_api_url",
                    "https://google.example/v1/chat/completions",
                ),
                patch.object(routes, "premium_enabled", return_value=True),
                patch.object(routes.httpx, "AsyncClient", FakeClient),
            ):
                response = await routes.stream_message(
                    conversation.id,
                    MessageCreate(content="Check the configured Gemini variant"),
                    self.db,
                    self.admin,
                )
                return "".join([
                    item.decode() if isinstance(item, bytes) else item
                    async for item in response.body_iterator
                ])

        import asyncio

        events = asyncio.run(consume())
        generate_tool = next(
            tool
            for tool in request_record["body"]["tools"]
            if tool["function"]["name"] == "generate_document"
        )
        cell_schema = (
            generate_tool["function"]["parameters"]["properties"]["sheets"]["items"]
            ["properties"]["rows"]["items"]["items"]
        )

        self.assertEqual(request_record["url"], "https://google.example/v1/chat/completions")
        self.assertEqual(request_record["headers"]["Authorization"], "Bearer test-google-key")
        self.assertEqual(request_record["body"]["model"], model_id)
        self.assertEqual(
            cell_schema["anyOf"],
            [
                {"type": "string"},
                {"type": "number"},
                {"type": "boolean"},
                {"type": "null"},
            ],
        )
        self.assertNotIn("reasoning_effort", request_record["body"])
        self.assertIn("Gemma response", events)

    def test_groq_model_uses_shared_credentials_and_openai_tools(self):
        from app.schemas.schemas import MessageCreate

        model_id = settings.groq_model
        conversation = Conversation(user_id=self.admin.id, model=model_id)
        self.db.add(conversation)
        self.db.commit()
        request_record = {}

        class FakeResponse:
            status_code = 200

            async def aread(self):
                return b""

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"Groq response"},"finish_reason":"stop"}]}'
                yield "data: [DONE]"

        class FakeStream:
            async def __aenter__(self):
                return FakeResponse()

            async def __aexit__(self, *_):
                return False

        class FakeClient:
            def __init__(self, **_):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return False

            def stream(self, method, url, headers, json):
                request_record.update(method=method, url=url, headers=headers, body=json)
                return FakeStream()

        async def consume():
            with (
                patch.object(routes.settings, "groq_api_key", "test-groq-key"),
                patch.object(
                    routes.settings,
                    "groq_api_url",
                    "https://groq.example/v1/chat/completions",
                ),
                patch.object(routes, "premium_enabled", return_value=True),
                patch.object(routes.httpx, "AsyncClient", FakeClient),
            ):
                response = await routes.stream_message(
                    conversation.id,
                    MessageCreate(content="Check the configured Groq model"),
                    self.db,
                    self.admin,
                )
                return "".join([
                    item.decode() if isinstance(item, bytes) else item
                    async for item in response.body_iterator
                ])

        import asyncio

        events = asyncio.run(consume())
        generate_tool = next(
            tool
            for tool in request_record["body"]["tools"]
            if tool["function"]["name"] == "generate_document"
        )
        cell_schema = (
            generate_tool["function"]["parameters"]["properties"]["sheets"]["items"]
            ["properties"]["rows"]["items"]["items"]
        )

        self.assertEqual(request_record["url"], "https://groq.example/v1/chat/completions")
        self.assertEqual(request_record["headers"]["Authorization"], "Bearer test-groq-key")
        self.assertEqual(request_record["body"]["model"], model_id)
        self.assertEqual(cell_schema["type"], ["string", "number", "boolean", "null"])
        self.assertEqual(request_record["body"]["reasoning_effort"], "medium")
        self.assertIn("Groq response", events)


if __name__ == "__main__":
    unittest.main()
