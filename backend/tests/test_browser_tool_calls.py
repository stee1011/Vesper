import asyncio
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import routes
from app.models.database import Base, Conversation, User
from app.schemas.schemas import MessageCreate


class FakeModelResponse:
    status_code = 200

    def __init__(self, tool_call=False):
        self.tool_call = tool_call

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
                                "name": "browser_action",
                                "arguments": json.dumps({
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
    def __init__(self, **_):
        self.requests = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def stream(self, *_args, **kwargs):
        self.requests.append(kwargs["json"])
        return FakeStream(FakeModelResponse(tool_call=len(self.requests) == 1))


class BrowserToolCallTests(unittest.TestCase):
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
        self.assertIn("workspace has no internet access", tools_by_name["execute_python"]["description"])
        self.assertNotIn("/uploads/", tools_by_name["execute_python"]["description"])
        self.assertIn("Do not ask for confirmation before doing a clearly requested file task", client.requests[0]["messages"][0]["content"])
        self.assertIn("document_id shown in the attached-document context", tools_by_name["qgis_geospatial"]["description"])
        self.assertIn(
            "Files attached through Files & maps are not automatically available inside the Python kernel.",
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

    def test_browser_intent_detection_is_specific_and_button_can_force_the_tool(self):
        self.assertTrue(routes._should_force_browser_tool(
            "Open https://example.com and take a screenshot.", browser_mode=False
        ))
        self.assertFalse(routes._should_force_browser_tool(
            "What does a browser screenshot usually contain?", browser_mode=False
        ))
        self.assertTrue(routes._should_force_browser_tool(
            "Summarize this page.", browser_mode=True
        ))


if __name__ == "__main__":
    unittest.main()
