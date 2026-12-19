import base64
import asyncio
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import routes
from app.core.browser_credentials import encrypt_browser_credential
from app.core.config import settings
from app.models.database import Base, BrowserCredential, Conversation, User, UserSettings
from app.schemas.schemas import MessageCreate


class FakeModelResponse:
    status_code = 200

    def __init__(self, tool_call=False, tool_arguments=None, tool_name="browser_action"):
        self.tool_call = tool_call
        self.tool_arguments = tool_arguments
        self.tool_name = tool_name

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if self.tool_call:
            chunks = [{
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "browser-1",
                            "type": "function",
                            "function": {
                                "name": self.tool_name,
                                "arguments": json.dumps(self.tool_arguments or {
                                    "action": "navigate",
                                    "url": "https://example.com",
                                }),
                            },
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
            }]
        else:
            chunks = [{
                "choices": [{
                    "delta": {"content": "I opened the requested page."},
                    "finish_reason": "stop",
                }],
            }]
        for chunk in chunks:
            yield f"data: {json.dumps(chunk)}"
        yield "data: [DONE]"


class FakeStream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *_):
        return False


class FakeModelClient:
    def __init__(self, tool_arguments=None, tool_name="browser_action", **_):
        self.requests = []
        self.tool_arguments = tool_arguments
        self.tool_name = tool_name

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def stream(self, *_args, **kwargs):
        self.requests.append(kwargs["json"])
        return FakeStream(FakeModelResponse(
            tool_call=len(self.requests) == 1,
            tool_arguments=self.tool_arguments,
            tool_name=self.tool_name,
        ))


class BrowserToolCallTests(unittest.TestCase):
    def test_r_tool_is_dispatched_and_results_are_returned_to_the_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="ruser", email="r@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            user_id = user.id
            conversation_id = conversation.id
            client = FakeModelClient(
                tool_name="execute_r",
                tool_arguments={"code": "answer <- 42; print(answer)"},
            )
            execution_result = {
                "status": "complete",
                "error": "",
                "outputs": [{
                    "output_type": "stream",
                    "name": "stdout",
                    "text": "[1] 42\n",
                }],
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(
                        routes, "execute_tool_r_code", return_value=execution_result
                    ) as execute_r,
                ):
                    response = await routes.stream_message(
                        conversation_id,
                        MessageCreate(content="Use R to calculate 42."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), execute_r

            events, execute_r = asyncio.run(consume_response())

        execute_r.assert_called_once_with(
            user_id, conversation_id, "answer <- 42; print(answer)"
        )
        self.assertIn("event: done", events)
        self.assertIn("[1] 42", client.requests[1]["messages"][-1]["content"])
        self.assertIn(
            "persistent, isolated R kernel",
            next(
                tool["function"]["description"]
                for tool in client.requests[0]["tools"]
                if tool["function"]["name"] == "execute_r"
            ),
        )
        engine.dispose()

    def test_browser_tool_is_executed_streamed_and_returned_to_the_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="browseruser", email="browser@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()
            browser_result = {
                "action": "navigate",
                "status": "complete",
                "url": "https://example.com",
                "title": "Example Domain",
                "text": "Example Domain",
                "screenshot": "c2NyZWVuc2hvdA==",
            }
            record = {
                "id": "browser-record-1",
                "message_id": 1,
                **browser_result,
                "pdf": "",
                "error": "",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes.browser_manager, "execute", return_value=browser_result) as execute,
                    patch.object(routes, "record_browser_action", return_value=record),
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Summarize this page.", browser_mode=True),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), execute

            events, execute = asyncio.run(consume_response())

        self.assertEqual(execute.call_args.args[2:], ("navigate", "https://example.com", "", ""))
        self.assertEqual(
            {tool["function"]["name"] for tool in client.requests[0]["tools"]},
            {
                "execute_python",
                "execute_r",
                "browser_action",
                "generate_document",
                "convert_document",
                "qgis_geospatial",
            },
        )
        tools_by_name = {
            tool["function"]["name"]: tool["function"]
            for tool in client.requests[0]["tools"]
        }
        self.assertIn("Python panel's Upload data", tools_by_name["execute_python"]["description"])
        self.assertIn("creating files under /workspace", tools_by_name["execute_python"]["description"])
        self.assertIn("Browser downloads and Python uploads", tools_by_name["execute_python"]["description"])
        self.assertIn("download", tools_by_name["browser_action"]["parameters"]["properties"]["action"]["enum"])
        self.assertIn("workspace has no internet access", tools_by_name["execute_python"]["description"])
        self.assertIn("limited to 128 MB", tools_by_name["browser_action"]["description"])
        self.assertIn("persistent, isolated R kernel", tools_by_name["execute_r"]["description"])
        self.assertNotIn("/uploads/", tools_by_name["execute_python"]["description"])
        self.assertIn("Do not ask for confirmation before doing a clearly requested file task", client.requests[0]["messages"][0]["content"])
        self.assertIn(
            "Before claiming the Python kernel or terminal has no internet access",
            client.requests[0]["messages"][0]["content"],
        )
        self.assertIn("document_id shown in the attached-document context", tools_by_name["qgis_geospatial"]["description"])
        self.assertIn(
            "Files attached through Files & maps are not automatically available inside either kernel.",
            client.requests[0]["messages"][0]["content"],
        )
        self.assertEqual(
            client.requests[0]["tool_choice"],
            {"type": "function", "function": {"name": "browser_action"}},
        )
        self.assertIn("Screenshot captured and attached to the chat.", client.requests[1]["messages"][-1]["content"])
        self.assertIn("event: browser_action", events)
        self.assertIn("Example Domain", events)
        self.assertIn("event: done", events)
        engine.dispose()

    def test_browser_can_preview_one_owner_workspace_image(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="previewuser", email="preview@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            user_id = user.id
            conversation_id = conversation.id
            client = FakeModelClient(tool_arguments={
                "action": "open_workspace_file",
                "path": "/workspace/chart.png",
            })
            browser_result = {
                "action": "open_workspace_file",
                "status": "complete",
                "url": "",
                "title": "Workspace file: chart.png",
                "text": "Chart preview",
                "screenshot": "c2NyZWVuc2hvdA==",
            }
            record = {
                "id": "workspace-preview",
                "message_id": 1,
                **browser_result,
                "pdf": "",
                "error": "",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(
                        routes.python_kernel_manager,
                        "read_workspace_file",
                        return_value=("chart.png", b"\x89PNG\r\n\x1a\nimage"),
                    ) as read_file,
                    patch.object(
                        routes.browser_manager, "execute", return_value=browser_result
                    ) as execute,
                    patch.object(routes, "record_browser_action", return_value=record),
                ):
                    response = await routes.stream_message(
                        conversation_id,
                        MessageCreate(content="Open my chart in the browser.", browser_mode=True),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), read_file, execute

            events, read_file, execute = asyncio.run(consume_response())

        read_file.assert_called_once_with(
            user_id,
            conversation_id,
            "/workspace/chart.png",
            8 * 1024 * 1024,
        )
        self.assertEqual(execute.call_args.args[2:], ("open_workspace_file", "", "", ""))
        self.assertEqual(execute.call_args.kwargs["workspace_file_name"], "chart.png")
        self.assertEqual(
            execute.call_args.kwargs["workspace_file_content"],
            b"\x89PNG\r\n\x1a\nimage",
        )
        browser_tool = next(
            tool["function"]
            for tool in client.requests[0]["tools"]
            if tool["function"]["name"] == "browser_action"
        )
        self.assertIn(
            "open_workspace_file",
            browser_tool["parameters"]["properties"]["action"]["enum"],
        )
        self.assertIn("event: browser_action", events)
        self.assertIn("Chart preview", events)
        self.assertIn("event: done", events)
        engine.dispose()

    def test_shared_non_owner_cannot_preview_kernel_workspace_file(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            owner = User(username="fileowner", email="owner@example.com", password_hash="hash")
            other = User(username="fileviewer", email="viewer@example.com", password_hash="hash")
            db.add_all([owner, other])
            db.flush()
            conversation = Conversation(user_id=owner.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient(tool_arguments={
                "action": "open_workspace_file",
                "path": "/workspace/private.html",
            })

            async def consume_response():
                with (
                    patch.object(routes.settings, "share_conversations_across_users", True),
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes.python_kernel_manager, "read_workspace_file") as read_file,
                    patch.object(routes.browser_manager, "execute") as execute,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Open the private workspace output.", browser_mode=True),
                        db,
                        other,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), read_file, execute

            events, read_file, execute = asyncio.run(consume_response())

        read_file.assert_not_called()
        execute.assert_not_called()
        self.assertIn("Only the conversation owner", client.requests[1]["messages"][-1]["content"])
        self.assertIn("event: done", events)
        engine.dispose()

    def test_browser_download_is_saved_to_python_storage_without_saving_payload_to_history(self):
        result = {
            "action": "download",
            "status": "complete",
            "download": {
                "filename": "dataset.csv",
                "media_type": "text/csv",
                "size": 8,
                "data": base64.b64encode(b"a,b\n1,2\n").decode("ascii"),
            },
        }
        with patch.object(
            routes.python_kernel_manager,
            "upload_file",
            return_value="/uploads/ab12-dataset.csv",
        ) as upload:
            routes._persist_browser_download(result, 7, 42)

        upload.assert_called_once_with(7, 42, "dataset.csv", b"a,b\n1,2\n")
        self.assertNotIn("download", result)
        self.assertEqual(result["download_path"], "/uploads/ab12-dataset.csv")
        self.assertEqual(result["download_filename"], "ab12-dataset.csv")
        self.assertEqual(result["download_size"], 8)

    def test_browser_download_tool_saves_file_and_returns_only_its_workspace_path_to_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="downloaduser", email="download@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            user_id = user.id
            conversation_id = conversation.id
            encoded = base64.b64encode(b"a,b\n1,2\n").decode("ascii")
            browser_result = {
                "action": "download",
                "status": "complete",
                "url": "https://example.com/data.csv",
                "title": "Dataset",
                "text": "",
                "download": {
                    "filename": "data.csv",
                    "media_type": "text/csv",
                    "size": 8,
                    "data": encoded,
                },
            }
            client = FakeModelClient(tool_arguments={
                "action": "download",
                "url": "https://example.com/data.csv",
            })

            def save_browser_record(conversation_id, message_id, action, result):
                return {
                    "id": "download-record",
                    "message_id": message_id,
                    "action": action,
                    "status": result["status"],
                    "url": result["url"],
                    "title": result["title"],
                    "text": result["text"],
                    "error": result.get("error", ""),
                    "screenshot": "",
                    "pdf": "",
                    "download_filename": result["download_filename"],
                    "download_path": result["download_path"],
                    "download_size": result["download_size"],
                    "download_media_type": result["download_media_type"],
                    "created_at": "2026-01-01T00:00:00",
                }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes.browser_manager, "execute", return_value=browser_result) as execute,
                    patch.object(
                        routes.python_kernel_manager,
                        "upload_file",
                        return_value="/uploads/ab12-data.csv",
                    ) as upload_file,
                    patch.object(routes, "record_browser_action", side_effect=save_browser_record),
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Download this dataset.", browser_mode=True),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), execute, upload_file

            events, execute, upload_file = asyncio.run(consume_response())

        self.assertEqual(execute.call_args.args[2:], (
            "download",
            "https://example.com/data.csv",
            "",
            "",
        ))
        upload_file.assert_called_once_with(user_id, conversation_id, "data.csv", b"a,b\n1,2\n")
        self.assertIn("/uploads/ab12-data.csv", client.requests[1]["messages"][-1]["content"])
        self.assertNotIn(encoded, client.requests[1]["messages"][-1]["content"])
        self.assertIn("/uploads/ab12-data.csv", events)
        self.assertNotIn(encoded, events)
        engine.dispose()

    def test_browser_intent_detection_is_specific_and_button_can_force_the_tool(self):
        self.assertTrue(routes._should_force_browser_tool(
            "Open https://example.com and take a screenshot.", browser_mode=False
        ))
        self.assertTrue(routes._should_force_browser_tool(
            "Download https://example.com/data.csv", browser_mode=False
        ))
        self.assertFalse(routes._should_force_browser_tool(
            "What does a browser screenshot usually contain?", browser_mode=False
        ))
        self.assertTrue(routes._should_force_browser_tool(
            "Summarize this page.", browser_mode=True
        ))
        self.assertTrue(routes._should_force_browser_tool(
            "Log in to http://localhost:5000/login.", browser_mode=False
        ))

    def test_saved_credential_fill_is_explicit_origin_scoped_and_hidden_from_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(
                username="loginuser",
                email="login@example.com",
                password_hash="hash",
            )
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.add(UserSettings(
                user_id=user.id,
                local_browser_origins=["http://localhost:5000"],
            ))
            db.flush()
            conversation_id = conversation.id
            with patch.object(
                settings,
                "jwt_secret",
                "test-only-browser-credential-secret",
            ):
                credential = BrowserCredential(
                    user_id=user.id,
                    origin="http://localhost:5000",
                    label="School portal",
                    encrypted_username=encrypt_browser_credential("student@example.com"),
                    encrypted_password=encrypt_browser_credential("private-password"),
                )
            db.add(credential)
            db.commit()
            client = FakeModelClient(tool_arguments={
                "action": "fill_saved_credential",
                "selector": "#password",
                "credential_id": credential.id,
                "credential_field": "password",
            })
            browser_result = {
                "action": "fill_saved_credential",
                "status": "complete",
                "url": "http://localhost:5000/login",
                "title": "School portal",
                "text": "Password",
            }
            browser_record = {
                "id": "credential-fill",
                "message_id": 1,
                **browser_result,
                "pdf": "",
                "error": "",
                "screenshot": "",
                "download_filename": "",
                "download_path": "",
                "download_size": 0,
                "download_media_type": "",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(
                        settings,
                        "jwt_secret",
                        "test-only-browser-credential-secret",
                    ),
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(
                        routes.browser_manager,
                        "execute",
                        return_value=browser_result,
                    ) as execute,
                    patch.object(
                        routes,
                        "record_browser_action",
                        return_value=browser_record,
                    ),
                ):
                    response = await routes.stream_message(
                        conversation_id,
                        MessageCreate(
                            content="Log in to http://localhost:5000/login.",
                            browser_mode=True,
                            use_saved_credentials=True,
                        ),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), execute

            events, execute = asyncio.run(consume_response())

        tool = next(
            tool for tool in client.requests[0]["tools"]
            if tool["function"]["name"] == "browser_action"
        )
        self.assertIn(
            "fill_saved_credential",
            tool["function"]["parameters"]["properties"]["action"]["enum"],
        )
        self.assertEqual(execute.call_args.kwargs["credential_value"], "private-password")
        self.assertEqual(
            execute.call_args.kwargs["credential_origin"],
            "http://localhost:5000",
        )
        self.assertEqual(
            execute.call_args.kwargs["allowed_local_origins"],
            ["http://localhost:5000"],
        )
        serialized_requests = json.dumps(client.requests)
        self.assertNotIn("private-password", serialized_requests)
        self.assertNotIn("student@example.com", serialized_requests)
        self.assertNotIn("private-password", events)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
