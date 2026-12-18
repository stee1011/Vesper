import asyncio
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect

from app.api import python_routes
from app.api.python_routes import _accessible_conversation, _owned_conversation
from app.api.routes import (
    accessible_conversation,
    conversations,
    delete_message,
    owned_conversation,
    update_message,
)
from app.core.config import expand_cors_origins, settings
from app.core.security import create_access_token
from app.models.database import Base, Conversation, Message, User
from app.schemas.schemas import ConversationResponse, MessageUpdate


class SharedConversationAccessTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.owner = User(username="owner", email="owner@example.com", password_hash="hash")
        self.visitor = User(username="visitor", email="visitor@example.com", password_hash="hash")
        self.db.add_all([self.owner, self.visitor])
        self.db.flush()
        self.conversation = Conversation(user_id=self.owner.id, title="Owner chat")
        self.visitor_conversation = Conversation(user_id=self.visitor.id, title="Visitor chat")
        self.db.add_all([self.conversation, self.visitor_conversation])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_shared_users_can_list_and_read_conversations(self):
        with patch.object(settings, "share_conversations_across_users", True):
            listed = conversations(self.db, self.visitor)
            self.assertEqual({item.id for item in listed}, {
                self.conversation.id,
                self.visitor_conversation.id,
            })
            self.assertEqual(
                accessible_conversation(self.db, self.conversation.id, self.visitor).id,
                self.conversation.id,
            )
            self.assertEqual(
                _accessible_conversation(self.db, self.conversation.id, self.visitor).id,
                self.conversation.id,
            )
            self.assertEqual(
                ConversationResponse.model_validate(self.conversation).user_id,
                self.owner.id,
            )

    def test_private_mode_keeps_conversations_owner_scoped(self):
        with patch.object(settings, "share_conversations_across_users", False):
            listed = conversations(self.db, self.visitor)
            self.assertEqual([item.id for item in listed], [self.visitor_conversation.id])
            with self.assertRaises(HTTPException):
                accessible_conversation(self.db, self.conversation.id, self.visitor)
            with self.assertRaises(HTTPException):
                _accessible_conversation(self.db, self.conversation.id, self.visitor)

    def test_cors_expands_only_loopback_aliases_on_the_configured_port(self):
        origins = expand_cors_origins(
            "http://localhost:5173,https://vesper.example.com"
        )
        self.assertIn("http://127.0.0.1:5173", origins)
        self.assertIn("http://[::1]:5173", origins)
        self.assertIn("https://vesper.example.com", origins)
        self.assertNotIn("http://192.168.1.25:5173", origins)
        self.assertNotIn("http://127.0.0.1:8001", origins)

    def test_shared_access_does_not_grant_owner_controls(self):
        with patch.object(settings, "share_conversations_across_users", True):
            with self.assertRaises(HTTPException):
                owned_conversation(self.db, self.conversation.id, self.visitor)
            with self.assertRaises(HTTPException):
                _owned_conversation(self.db, self.conversation.id, self.visitor)

    def test_shared_users_cannot_download_workspace_files(self):
        manager = python_routes.python_kernel_manager
        with (
            patch.object(settings, "share_conversations_across_users", True),
            patch.object(manager, "read_workspace_file") as read_workspace_file,
            self.assertRaises(HTTPException),
        ):
            asyncio.run(python_routes.download_python_file(
                self.conversation.id,
                "/workspace/report.csv",
                self.db,
                self.visitor,
            ))

        read_workspace_file.assert_not_called()

    def test_owner_downloads_workspace_file_as_attachment(self):
        manager = python_routes.python_kernel_manager
        with patch.object(manager, "read_workspace_file", return_value=("report.csv", b"a,b\n1,2\n")):
            response = asyncio.run(python_routes.download_python_file(
                self.conversation.id,
                "/workspace/report.csv",
                self.db,
                self.owner,
            ))

        self.assertEqual(response.body, b"a,b\n1,2\n")
        self.assertEqual(response.headers["content-disposition"], "attachment; filename*=UTF-8''report.csv")

    def test_shared_users_cannot_edit_or_delete_messages(self):
        message = Message(
            conversation_id=self.conversation.id,
            role="user",
            content="Shared message",
        )
        self.db.add(message)
        self.db.commit()

        with patch.object(settings, "share_conversations_across_users", True):
            with self.assertRaises(HTTPException):
                update_message(message.id, MessageUpdate(content="Changed"), self.db, self.visitor)
            with self.assertRaises(HTTPException):
                delete_message(message.id, self.db, self.visitor)

    def test_shared_websocket_subscribes_to_owner_session_and_rejects_lifecycle_actions(self):
        token = create_access_token(str(self.visitor.id))

        class FakeWebSocket:
            headers = {"origin": "http://127.0.0.1:5173"}

            def __init__(self):
                self.messages = [
                    {"action": "authenticate", "token": token},
                    {"action": "restart"},
                    {"action": "terminal", "request_id": "terminal-id", "command": "whoami"},
                ]
                self.sent = []

            async def accept(self):
                pass

            async def receive_json(self):
                if self.messages:
                    return self.messages.pop(0)
                raise WebSocketDisconnect(code=1000)

            async def send_json(self, message):
                self.sent.append(message)

            async def close(self, code):
                self.close_code = code

        websocket = FakeWebSocket()
        kernel_manager = python_routes.python_kernel_manager
        with (
            patch.object(settings, "share_conversations_across_users", True),
            patch.object(python_routes, "engine", self.engine),
            patch.object(kernel_manager, "subscribe") as subscribe,
            patch.object(kernel_manager, "unsubscribe") as unsubscribe,
            patch.object(kernel_manager, "restart") as restart,
            patch.object(kernel_manager, "execute_terminal_command") as terminal,
        ):
            asyncio.run(python_routes.python_websocket(websocket, self.conversation.id))

        subscribe.assert_called_once()
        self.assertEqual(subscribe.call_args.args[:2], (self.owner.id, self.conversation.id))
        unsubscribe.assert_called_once()
        self.assertEqual(unsubscribe.call_args.args[:2], (self.owner.id, self.conversation.id))
        restart.assert_not_called()
        terminal.assert_not_called()
        self.assertIn(
            "Only the conversation owner can manage its Python session.",
            [message.get("message") for message in websocket.sent],
        )


if __name__ == "__main__":
    unittest.main()
