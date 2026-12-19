import asyncio
import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api import routes
from app.models.database import Base, Conversation, SharedSkill, User
from app.schemas.schemas import MessageCreate


class FakeModelResponse:
    status_code = 200

    def __init__(self, tool_name: str | None = None, arguments: dict | None = None):
        self.tool_name = tool_name
        self.arguments = arguments or {}

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if self.tool_name:
            chunks = [{
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "document-1",
                            "type": "function",
                            "function": {
                                "name": self.tool_name,
                                "arguments": json.dumps(self.arguments),
                            },
                        }],
                    },
                    "finish_reason": "tool_calls",
                }],
            }]
        else:
            chunks = [{
                "choices": [{
                    "delta": {"content": "The document is ready."},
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
        response = FakeModelResponse(
            "generate_document",
            {"format": "docx", "title": "Quarterly report", "content": "# Summary\nResults"},
        ) if len(self.requests) == 1 else FakeModelResponse()
        return FakeStream(response)


class DocumentToolCallTests(unittest.TestCase):
    def test_presentation_tool_creates_a_powerpoint_artifact(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="pptxuser", email="pptx@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()
            slides = [
                {
                    "title": "Build a balanced plate",
                    "bullets": ["Add vegetables", "Choose whole grains"],
                    "chart": {
                        "title": "Daily balance",
                        "kind": "bar",
                        "categories": ["Plants", "Grains"],
                        "series": [{"name": "Target", "values": [5, 3]}],
                    },
                },
                {"title": "Make it practical", "bullets": ["Plan meals", "Drink water"]},
            ]

            def stream(*_args, **kwargs):
                client.requests.append(kwargs["json"])
                response = FakeModelResponse(
                    "generate_document",
                    {
                        "format": "pptx",
                        "title": "Healthy eating",
                        "theme": "forest",
                        "slides": slides,
                    },
                ) if len(client.requests) == 1 else FakeModelResponse()
                return FakeStream(response)

            client.stream = stream
            asset = {
                "id": "healthy-eating-presentation",
                "conversation_id": conversation.id,
                "message_id": 1,
                "filename": "Healthy-eating.pptx",
                "media_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "size": 3072,
                "kind": "generated",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes, "generate_document_assets", return_value=[asset]) as generate,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Create a PowerPoint about healthy eating."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), generate

            events, generate = asyncio.run(consume_response())

        self.assertEqual(generate.call_args.args[2]["format"], "pptx")
        self.assertEqual(generate.call_args.args[2]["theme"], "forest")
        self.assertEqual(generate.call_args.args[2]["slides"], slides)
        chart_schema = client.requests[0]["tools"]
        document_tool = next(
            tool["function"]
            for tool in chart_schema
            if tool["function"]["name"] == "generate_document"
        )
        self.assertIn("theme", document_tool["parameters"]["properties"])
        self.assertIn(
            "chart",
            document_tool["parameters"]["properties"]["slides"]["items"]["properties"],
        )
        self.assertIn("Healthy-eating.pptx", events)
        self.assertIn("event: done", events)
        engine.dispose()

    def test_shared_skill_tool_returns_enabled_instructions_to_the_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="skilluser", email="skill@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            instructions = (
                "Check missing values and types.\n"
                + "- Validate each row and field.\n" * 900
                + "Complete-instructions-marker."
            )
            skill = SharedSkill(
                name="CSV review",
                description="Review tabular data.",
                content=instructions,
                enabled=True,
            )
            db.add_all([conversation, skill])
            db.commit()
            client = FakeModelClient()

            def stream(*_args, **kwargs):
                client.requests.append(kwargs["json"])
                response = FakeModelResponse(
                    "read_skill",
                    {"skill_id": skill.id},
                ) if len(client.requests) == 1 else FakeModelResponse()
                return FakeStream(response)

            client.stream = stream

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Review this dataset using a relevant shared skill."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events)

            events = asyncio.run(consume_response())

        tool_names = {tool["function"]["name"] for tool in client.requests[0]["tools"]}
        self.assertIn("read_skill", tool_names)
        tool_result = client.requests[1]["messages"][-1]
        self.assertEqual(tool_result["role"], "tool")
        self.assertIn("Check missing values", tool_result["content"])
        self.assertIn("Complete-instructions-marker", tool_result["content"])
        self.assertIn("Reading skill: CSV review", events)
        self.assertIn("event: done", events)
        engine.dispose()

    def test_disabled_shared_skill_cannot_be_loaded_by_tool_call(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="disabledskilluser", email="disabled@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            skill = SharedSkill(
                name="Private instructions",
                description="Not enabled.",
                content="This must not be sent to a model.",
                enabled=False,
            )
            db.add_all([conversation, skill])
            db.commit()
            client = FakeModelClient()

            def stream(*_args, **kwargs):
                client.requests.append(kwargs["json"])
                response = FakeModelResponse(
                    "read_skill",
                    {"skill_id": skill.id},
                ) if len(client.requests) == 1 else FakeModelResponse()
                return FakeStream(response)

            client.stream = stream

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Read the unavailable skill."),
                        db,
                        user,
                    )
                    async for _ in response.body_iterator:
                        pass

            asyncio.run(consume_response())

        self.assertNotIn(
            "read_skill",
            {tool["function"]["name"] for tool in client.requests[0]["tools"]},
        )
        tool_result = client.requests[1]["messages"][-1]
        self.assertIn('"status": "error"', tool_result["content"])
        self.assertNotIn("This must not be sent", tool_result["content"])
        engine.dispose()

    def test_generation_tool_streams_artifact_and_returns_result_to_model(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="documentuser", email="document@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()
            asset = {
                "id": "document-record-1",
                "conversation_id": conversation.id,
                "message_id": 1,
                "filename": "Quarterly-report.docx",
                "media_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "size": 2048,
                "kind": "generated",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes, "generate_document_assets", return_value=[asset]) as generate,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Create a quarterly report."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), generate

            events, generate = asyncio.run(consume_response())

        self.assertEqual(generate.call_args.args[2]["format"], "docx")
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
        self.assertIn("event: document_status", events)
        self.assertIn("event: document_output", events)
        self.assertIn("Quarterly-report.docx", events)
        self.assertIn("document-record-1", client.requests[1]["messages"][-1]["content"])
        self.assertIn("event: done", events)
        engine.dispose()

    def test_conversion_tool_passes_document_id_and_target_format(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="convertuser", email="convert@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()
            client.stream = lambda *_args, **kwargs: (
                client.requests.append(kwargs["json"])
                or FakeStream(
                    FakeModelResponse(
                        "convert_document",
                        {"document_id": "upload-1", "output_format": "pdf"},
                    ) if len(client.requests) == 1 else FakeModelResponse()
                )
            )
            asset = {
                "id": "converted-1",
                "conversation_id": conversation.id,
                "message_id": 1,
                "filename": "brief.pdf",
                "media_type": "application/pdf",
                "size": 1024,
                "kind": "converted",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes, "convert_document_asset", return_value=asset) as convert,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Convert the attached report."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), convert

            events, convert = asyncio.run(consume_response())

        self.assertEqual(convert.call_args.args[2:], ("upload-1", "pdf"))
        self.assertIn("event: document_output", events)
        self.assertIn("brief.pdf", events)
        self.assertIn("event: done", events)
        engine.dispose()

    def test_qgis_tool_inspects_then_renders_a_downloadable_map(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            user = User(username="gisuser", email="gis@example.com", password_hash="hash")
            db.add(user)
            db.flush()
            conversation = Conversation(user_id=user.id)
            db.add(conversation)
            db.commit()
            client = FakeModelClient()
            tool_responses = [
                FakeModelResponse(
                    "qgis_geospatial",
                    {"action": "inspect", "document_id": "geo-upload"},
                ),
                FakeModelResponse(
                    "qgis_geospatial",
                    {
                        "action": "render",
                        "document_id": "geo-upload",
                        "title": "Population by district",
                        "field_name": "population",
                        "style": "choropleth",
                    },
                ),
                FakeModelResponse(),
            ]

            def stream(*_args, **kwargs):
                client.requests.append(kwargs["json"])
                response = tool_responses[len(client.requests) - 1]
                return FakeStream(response)

            client.stream = stream
            metadata = {
                "name": "districts",
                "layer_type": "vector",
                "geometry_type": "Polygon",
                "crs": "EPSG:4326",
                "fields": [{"name": "population", "type": "Integer"}],
            }
            asset = {
                "id": "map-record-1",
                "conversation_id": conversation.id,
                "message_id": 1,
                "filename": "Population-by-district.png",
                "media_type": "image/png",
                "size": 4096,
                "kind": "map",
                "created_at": "2026-01-01T00:00:00",
            }

            async def consume_response():
                with (
                    patch.object(routes.settings, "nvidia_api_key", "test-key"),
                    patch.object(routes.httpx, "AsyncClient", return_value=client),
                    patch.object(routes, "inspect_geospatial_asset", return_value=metadata) as inspect,
                    patch.object(routes, "render_geospatial_asset", return_value=({"crs": "EPSG:4326"}, asset)) as render,
                ):
                    response = await routes.stream_message(
                        conversation.id,
                        MessageCreate(content="Inspect and map population by district."),
                        db,
                        user,
                    )
                    events = []
                    async for event in response.body_iterator:
                        events.append(event.decode() if isinstance(event, bytes) else event)
                    return "".join(events), inspect, render

            events, inspect, render = asyncio.run(consume_response())

        self.assertEqual(inspect.call_args.args[1], "geo-upload")
        self.assertEqual(render.call_args.args[2], "geo-upload")
        self.assertEqual(render.call_args.args[3]["field_name"], "population")
        self.assertIn("event: document_status", events)
        self.assertIn("event: document_output", events)
        self.assertIn("Population-by-district.png", events)
        self.assertIn("event: done", events)
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
