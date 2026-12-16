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

    def __init__(self, tool_index=None):
        self.tool_index = tool_index

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if self.tool_index is None:
            chunks = [{
                "choices": [{
                    "delta": {"content": "Completed all Python steps."},
                    "finish_reason": "stop",
                }],
            }]
        else:
            call_id = f"python-{self.tool_index}"
            chunks = [{
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": "execute_python",
                                "arguments": json.dumps({"code": f"print({self.tool_index})"}),
                            },
                        }],
                    },
                    "finish_reason": "tool_calls",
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
        self.request_count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def stream(self, *_args, **_kwargs):
        self.request_count += 1
        tool_index = self.request_count - 1
        return FakeStream(FakeModelResponse(tool_index if tool_index < 7 else None))


class PythonToolCallLimitTests(unittest.TestCase):
    def test_assistant_can_make_more_than_five_python_tool_calls(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="tooltester", email="tooltester@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(
                        routes,
                        "execute_tool_code",
                        return_value={"status": "complete", "error": "", "outputs": []},
                    ) as execute_tool,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Run several Python steps."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), execute_tool

            events, execute_tool = asyncio.run(consume_response())

        self.assertEqual(execute_tool.call_count, 7)
        self.assertEqual(client.request_count, 8)
        self.assertIn("Completed all Python steps.", events)
        self.assertIn("event: done", events)
        self.assertNotIn("Python tool call limit reached", events)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
