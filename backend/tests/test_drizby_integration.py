import asyncio
import json
import unittest
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api import drizby_routes
from app.api import routes
from app.core.browser_credentials import decrypt_browser_credential
from app.core.config import settings
from app.core.drizby_mcp import (
    DrizbyMcpSession,
    _metadata_endpoint,
    openai_tools_from_mcp,
)
from app.models.database import (
    Base,
    Conversation,
    DrizbyConnection,
    DrizbyDashboardDraft,
    DrizbyOAuthState,
    Message,
    User,
    UserSettings,
)
from app.schemas.schemas import MessageCreate


class FakeModelResponse:
    status_code = 200

    def __init__(self, tool_call: bool, arguments=None, tool_name="drizby_query"):
        self.tool_call = tool_call
        self.arguments = arguments or {"query": "sales"}
        self.tool_name = tool_name

    async def aread(self):
        return b""

    async def aiter_lines(self):
        if self.tool_call:
            chunk = {
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "drizby-call",
                            "type": "function",
                            "function": {
                                "name": self.tool_name,
                                "arguments": json.dumps(self.arguments),
                            },
                        }]
                    },
                    "finish_reason": "tool_calls",
                }]
            }
        else:
            chunk = {
                "choices": [{
                    "delta": {"content": "Drizby returned three rows."},
                    "finish_reason": "stop",
                }]
            }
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
    def __init__(
        self,
        repeat_tool_call=False,
        unique_tool_calls=False,
        tool_name="drizby_query",
        tool_arguments=None,
        **_,
    ):
        self.request_bodies = []
        self.repeat_tool_call = repeat_tool_call
        self.unique_tool_calls = unique_tool_calls
        self.tool_name = tool_name
        self.tool_arguments = tool_arguments

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    def stream(self, *_args, **kwargs):
        self.request_bodies.append(kwargs["json"])
        call_index = len(self.request_bodies) - 1
        tool_call = self.repeat_tool_call or self.unique_tool_calls or call_index == 0
        arguments = (
            {"query": f"sales-{call_index}"}
            if self.unique_tool_calls
            else self.tool_arguments
        )
        return FakeStream(FakeModelResponse(tool_call, arguments, self.tool_name))


class DrizbyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.user = User(
            username="drizbyuser",
            email="drizby@example.com",
            password_hash="hash",
        )
        self.other_user = User(
            username="otherdrizby",
            email="otherdrizby@example.com",
            password_hash="hash",
        )
        self.db.add_all([self.user, self.other_user])
        self.db.commit()
        self.config = patch.multiple(
            settings,
            browser_credential_encryption_key="",
            jwt_secret="test-only-secret-that-is-long-enough",
            drizby_mcp_internal_url="http://127.0.0.1:3461",
            drizby_mcp_public_url="http://localhost:3461",
            drizby_oauth_redirect_uri="http://localhost:5173/api/drizby/oauth/callback",
            drizby_vesper_url="http://localhost:5173",
        )
        self.config.start()

    def tearDown(self):
        self.config.stop()
        self.db.close()
        self.engine.dispose()

    @staticmethod
    def callback_request(state: str | None) -> Request:
        headers = (
            [(b"cookie", f"drizby_oauth_state={state}".encode())]
            if state is not None
            else []
        )
        return Request({
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/drizby/oauth/callback",
            "raw_path": b"/api/drizby/oauth/callback",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 50000),
            "server": ("localhost", 5173),
        })

    def test_oauth_flow_binds_encrypted_tokens_to_the_user_and_consumes_state(self):
        captured_verifier = {}

        def responder(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/.well-known/oauth-authorization-server":
                return httpx.Response(
                    200,
                    json={
                        "authorization_endpoint": "http://localhost:3461/oauth/authorize",
                        "token_endpoint": "http://localhost:3461/oauth/token",
                        "registration_endpoint": "http://localhost:3461/oauth/register",
                        "scopes_supported": ["mcp:read", "dashboards:write"],
                    },
                )
            if request.url.path == "/oauth/register":
                return httpx.Response(201, json={"client_id": "vesper-client"})
            if request.url.path == "/oauth/token":
                captured_verifier.update(parse_qs(request.content.decode()))
                return httpx.Response(
                    200,
                    json={
                        "access_token": "access-secret",
                        "refresh_token": "refresh-secret",
                        "expires_in": 3600,
                        "scope": "mcp:read dashboards:write",
                    },
                )
            return httpx.Response(404)

        real_async_client = httpx.AsyncClient

        def client_factory(*args, **kwargs):
            return real_async_client(
                *args,
                transport=httpx.MockTransport(responder),
                **kwargs,
            )

        with patch.object(drizby_routes.httpx, "AsyncClient", side_effect=client_factory):
            begin_response = Response()
            result = asyncio.run(
                drizby_routes.begin_drizby_connection(
                    begin_response,
                    self.db,
                    self.user,
                )
            )
            auth_query = parse_qs(urlsplit(result["authorization_url"]).query)
            self.assertEqual(auth_query["scope"], ["mcp:read dashboards:write"])
            self.assertEqual(auth_query["code_challenge_method"], ["S256"])
            self.assertEqual(auth_query["client_id"], ["vesper-client"])
            state = auth_query["state"][0]
            pending = self.db.get(DrizbyOAuthState, state)
            self.assertEqual(pending.user_id, self.user.id)
            self.assertIn("HttpOnly", begin_response.headers["set-cookie"])

            with self.assertRaises(HTTPException):
                asyncio.run(
                    drizby_routes.drizby_oauth_callback(
                        request=self.callback_request(None),
                        code="authorization-code",
                        state=state,
                        error=None,
                        db=self.db,
                    )
                )

            response = asyncio.run(
                drizby_routes.drizby_oauth_callback(
                    request=self.callback_request(state),
                    code="authorization-code",
                    state=state,
                    error=None,
                    db=self.db,
                )
            )

        connection = self.db.get(DrizbyConnection, self.user.id)
        self.assertIn("drizby=connected", response.headers["location"])
        self.assertIsNone(self.db.get(DrizbyOAuthState, state))
        self.assertIsNone(self.db.get(DrizbyConnection, self.other_user.id))
        self.assertNotIn("access-secret", connection.encrypted_access_token)
        self.assertNotIn("refresh-secret", connection.encrypted_refresh_token)
        self.assertEqual(
            decrypt_browser_credential(connection.encrypted_access_token),
            "access-secret",
        )
        self.assertEqual(
            decrypt_browser_credential(connection.encrypted_refresh_token),
            "refresh-secret",
        )
        self.assertTrue(captured_verifier["code_verifier"][0])
        with self.assertRaises(HTTPException):
            asyncio.run(
                drizby_routes.drizby_oauth_callback(
                    request=self.callback_request(state),
                    code="replayed-code",
                    state=state,
                    error=None,
                    db=self.db,
                )
            )

    def test_streamable_mcp_session_lists_and_calls_tools(self):
        observed_headers = []

        def responder(request: httpx.Request) -> httpx.Response:
            if request.method == "DELETE":
                return httpx.Response(200)
            payload = json.loads(request.content)
            observed_headers.append(request.headers)
            method = payload["method"]
            if method == "initialize":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {"protocolVersion": "2024-11-05", "capabilities": {}},
                    },
                    headers={"Mcp-Session-Id": "session-123"},
                )
            if method == "notifications/initialized":
                return httpx.Response(202)
            if method == "tools/list":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": payload["id"],
                        "result": {
                            "tools": [{
                                "name": "query",
                                "inputSchema": {"type": "object", "properties": {}},
                            }]
                        },
                    },
                    headers={"Mcp-Session-Id": "session-123"},
                )
            return httpx.Response(
                200,
                text=(
                    "event: message\n"
                    f"data: {json.dumps({'jsonrpc': '2.0', 'id': payload['id'], 'result': {'content': [{'type': 'text', 'text': 'rows'}]}})}\n\n"
                ),
                headers={
                    "Content-Type": "text/event-stream",
                    "Mcp-Session-Id": "session-123",
                },
            )

        async def run_session():
            client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
            try:
                async with DrizbyMcpSession(
                    "http://drizby:3461/mcp", "access-secret", client=client
                ) as session:
                    tools = await session.list_tools()
                    result = await session.call_tool("query", {"query": "sales"})
                    return tools, result
            finally:
                await client.aclose()

        tools, result = asyncio.run(run_session())
        self.assertEqual(tools[0]["name"], "query")
        self.assertEqual(result["content"][0]["text"], "rows")
        self.assertTrue(all(header["Authorization"] == "Bearer access-secret" for header in observed_headers))
        self.assertEqual(observed_headers[1]["Mcp-Session-Id"], "session-123")

    def test_openai_tool_names_are_namespaced_and_collisions_are_unique(self):
        definitions, aliases = openai_tools_from_mcp(
            [
                {"name": "query", "inputSchema": {"type": "object", "properties": {}}},
                {"name": "query", "inputSchema": {"type": "object", "properties": {}}},
            ]
        )

        names = [item["function"]["name"] for item in definitions]
        self.assertEqual(names, ["drizby_query", "drizby_query_2"])
        self.assertEqual(aliases["drizby_query"], "query")
        self.assertEqual(aliases["drizby_query_2"], "query")

    def test_oauth_metadata_cannot_redirect_tokens_to_another_origin(self):
        from app.core.drizby_mcp import DrizbyIntegrationError

        with self.assertRaises(DrizbyIntegrationError):
            _metadata_endpoint(
                "https://attacker.example/oauth/token",
                "http://localhost:3461",
                "http://drizby:3461",
            )

    def run_chat_with_drizby_tool(
        self,
        model_client,
        dashboard_write=False,
        auto_approve=False,
    ):
        conversation = Conversation(user_id=self.user.id)
        self.db.add(conversation)
        self.last_conversation = conversation
        if auto_approve:
            self.db.add(
                UserSettings(
                    user_id=self.user.id,
                    drizby_auto_approve_dashboards=True,
                )
            )
        self.db.add(
            DrizbyConnection(
                user_id=self.user.id,
                client_id="vesper-client",
                encrypted_access_token="encrypted-access",
                encrypted_refresh_token=None,
                granted_scopes=(
                    ["mcp:read", "dashboards:write"]
                    if dashboard_write
                    else ["mcp:read"]
                ),
            )
        )
        self.db.commit()
        dispatched_arguments = []

        async def list_tools(_user_id):
            return [{
                "name": "query",
                "description": "Run a read-only analytics query.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            }]

        async def call_tool(user_id, tool_name, arguments):
            self.assertEqual(user_id, self.user.id)
            self.assertEqual(tool_name, "query")
            dispatched_arguments.append(arguments)
            return {"content": [{"type": "text", "text": "Three sales rows."}]}

        save_dashboard = AsyncMock(
            return_value={"id": 84, "name": "Sales overview"}
        )

        async def run_chat():
            with (
                patch.object(routes.settings, "nvidia_api_key", "test-key"),
                patch.object(routes.httpx, "AsyncClient", return_value=model_client),
                patch.object(routes, "list_user_tools", side_effect=list_tools),
                patch.object(routes, "call_user_tool", side_effect=call_tool) as tool_call,
                patch.object(routes, "create_user_dashboard", save_dashboard),
            ):
                response = await routes.stream_message(
                    conversation.id,
                    MessageCreate(content="Analyze sales in Drizby."),
                    self.db,
                    self.user,
                )
                events = []
                async for event in response.body_iterator:
                    events.append(event.decode() if isinstance(event, bytes) else event)
                return "".join(events)

        events = asyncio.run(run_chat())
        self.last_dashboard_save = save_dashboard
        return events, dispatched_arguments

    def test_chat_exposes_and_dispatches_user_scoped_drizby_tools(self):
        model_client = FakeModelClient()
        events, dispatched_arguments = self.run_chat_with_drizby_tool(model_client)

        self.assertEqual(dispatched_arguments, [{"query": "sales"}])
        self.assertIn("drizby_query", [
            tool["function"]["name"] for tool in model_client.request_bodies[0]["tools"]
        ])
        self.assertTrue(any(
            message.get("role") == "system"
            and "`drizby_query`" in message.get("content", "")
            for message in model_client.request_bodies[0]["messages"]
        ))
        self.assertTrue(
            any(
                message.get("role") == "tool"
                and "Three sales rows." in message.get("content", "")
                for message in model_client.request_bodies[1]["messages"]
            )
        )
        self.assertIn("Drizby returned three rows.", events)
        self.assertIn("event: done", events)

    def test_chat_stops_repeated_identical_drizby_calls(self):
        model_client = FakeModelClient(repeat_tool_call=True)
        events, dispatched_arguments = self.run_chat_with_drizby_tool(model_client)

        self.assertEqual(dispatched_arguments, [{"query": "sales"}])
        self.assertEqual(len(model_client.request_bodies), 2)
        self.assertIn("repeated an identical Drizby tool call", events)

    def test_chat_caps_tool_call_rounds(self):
        model_client = FakeModelClient(unique_tool_calls=True)
        events, dispatched_arguments = self.run_chat_with_drizby_tool(model_client)

        self.assertEqual(len(dispatched_arguments), routes.MAX_TOOL_CALL_ROUNDS_PER_RESPONSE)
        self.assertIn("too many tool-call rounds", events)

    def test_chat_prepares_dashboard_draft_without_saving_it(self):
        model_client = FakeModelClient(
            tool_name="drizby_create_dashboard",
            tool_arguments={
                "name": "Sales overview",
                "description": "A concise sales dashboard",
                "portlets": [{
                    "title": "Revenue by region",
                    "chart_type": "bar",
                    "query": {"measures": ["Sales.revenue"], "dimensions": ["Sales.region"]},
                }],
            },
        )
        events, dispatched_arguments = self.run_chat_with_drizby_tool(
            model_client,
            dashboard_write=True,
        )

        draft = self.db.query(DrizbyDashboardDraft).one()
        self.assertEqual(dispatched_arguments, [])
        self.assertEqual(draft.status, "pending")
        self.assertEqual(draft.name, "Sales overview")
        self.assertEqual(len(draft.config["portlets"]), 1)
        self.last_dashboard_save.assert_not_awaited()
        self.assertIn("event: dashboard_confirmation", events)
        self.assertIn(
            "draft_pending_confirmation",
            model_client.request_bodies[1]["messages"][-1]["content"],
        )
        self.assertIn("drizby_create_dashboard", [
            tool["function"]["name"] for tool in model_client.request_bodies[0]["tools"]
        ])
        messages = routes.messages(
            self.last_conversation.id,
            self.db,
            self.user,
        )
        assistant_message = next(message for message in messages if message["role"] == "assistant")
        self.assertEqual(
            assistant_message["dashboard_confirmation"]["id"],
            draft.id,
        )

    def test_chat_auto_saves_dashboard_for_opted_in_user(self):
        model_client = FakeModelClient(
            tool_name="drizby_create_dashboard",
            tool_arguments={
                "name": "Sales overview",
                "portlets": [{
                    "title": "Revenue by region",
                    "chart_type": "bar",
                    "query": {"measures": ["Sales.revenue"], "dimensions": ["Sales.region"]},
                }],
            },
        )
        events, _ = self.run_chat_with_drizby_tool(
            model_client,
            dashboard_write=True,
            auto_approve=True,
        )

        draft = self.db.query(DrizbyDashboardDraft).one()
        self.last_dashboard_save.assert_awaited_once()
        self.assertEqual(draft.status, "saved")
        self.assertEqual(draft.drizby_page_id, 84)
        self.assertIn('"status": "saved"', events)
        self.assertIn(
            "saved",
            model_client.request_bodies[1]["messages"][-1]["content"],
        )

    def create_dashboard_draft(self, *, scopes):
        conversation = Conversation(user_id=self.user.id)
        self.db.add(conversation)
        self.db.flush()
        message = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="Dashboard draft",
        )
        self.db.add(message)
        self.db.flush()
        draft = DrizbyDashboardDraft(
            id="4a48f631-d927-4cd7-9e67-f6eef52aa59d",
            user_id=self.user.id,
            conversation_id=conversation.id,
            message_id=message.id,
            name="Sales overview",
            description="",
            config={"portlets": [{"title": "Revenue", "chartType": "bar"}]},
            status="pending",
            expires_at=datetime.utcnow() + timedelta(minutes=15),
        )
        self.db.add(draft)
        self.db.add(
            DrizbyConnection(
                user_id=self.user.id,
                client_id="vesper-client",
                encrypted_access_token="encrypted-access",
                granted_scopes=scopes,
            )
        )
        self.db.commit()
        return draft

    def test_dashboard_confirmation_rejects_read_only_scope(self):
        draft = self.create_dashboard_draft(scopes=["mcp:read"])
        create_dashboard = AsyncMock(return_value={"id": 42, "name": draft.name})

        with patch.object(drizby_routes, "create_user_dashboard", create_dashboard):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(
                    drizby_routes.confirm_drizby_dashboard_draft(
                        draft.id,
                        self.db,
                        self.user,
                    )
                )

        self.assertEqual(error.exception.status_code, 403)
        create_dashboard.assert_not_awaited()
        self.assertEqual(self.db.get(DrizbyDashboardDraft, draft.id).status, "pending")

    def test_dashboard_confirmation_saves_only_after_explicit_confirmation(self):
        draft = self.create_dashboard_draft(
            scopes=["mcp:read", "dashboards:write"]
        )
        create_dashboard = AsyncMock(
            return_value={"id": 42, "name": draft.name}
        )

        with patch.object(drizby_routes, "create_user_dashboard", create_dashboard):
            result = asyncio.run(
                drizby_routes.confirm_drizby_dashboard_draft(
                    draft.id,
                    self.db,
                    self.user,
                )
            )

        create_dashboard.assert_awaited_once()
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["page_id"], 42)


if __name__ == "__main__":
    unittest.main()
