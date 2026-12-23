"""Exercise both providers through the shared SDK and an offline HTTP transport."""
import asyncio
import json
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import httpx2

from plugins import mcp_client
from plugins.errors import AccessDenied, PluginError
from plugins.results import fingerprint
from services.integrations.providers import get_provider


def catalog(tools, **fields):
    return {"resultType": "complete", "cacheScope": "private", "ttlMs": 0,
            "tools": tools, **fields}


class MCPClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.as_sse = False
        self.schema = {"type": "object", "properties": {"value": {"type": "string"}},
                       "required": ["value"], "additionalProperties": False}
        self.reply = lambda body: (catalog([{"name": "fixture", "inputSchema": self.schema}])
            if body["method"] == "tools/list" else {"resultType": "complete", "content": [],
                                                    "structuredContent": {"value": "ok"}})
        self.raw_response = None

        async def respond(request):
            body = json.loads(request.content)
            self.requests.append((request, body))
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["MCP-Protocol-Version"], mcp_client.PROTOCOL_VERSION)
            self.assertEqual(request.headers["Mcp-Method"], body["method"])
            if self.raw_response:
                return self.raw_response(request, body)
            envelope = {"jsonrpc": "2.0", "id": body["id"], "result": self.reply(body)}
            if self.as_sse:
                return httpx2.Response(200, text="event: message\ndata: " + json.dumps(envelope) + "\n\n",
                                       headers={"content-type": "text/event-stream"})
            return httpx2.Response(200, json=envelope)

        real_client = httpx2.AsyncClient
        self.enterContext(patch.object(mcp_client.httpx2, "AsyncClient", side_effect=lambda **options:
            real_client(transport=httpx2.MockTransport(respond), **options)))

    async def test_json_sse_and_concurrent_provider_connections_keep_tokens_separate(self):
        async def invoke(plugin_id, token):
            async with mcp_client.session(get_provider(plugin_id), token) as active:
                await mcp_client.schemas(active, {"fixture"})
                result = await mcp_client.call_tool(active, "fixture", {"value": token})
                self.assertEqual(result["structuredContent"], {"value": "ok"})
                self.assertFalse(result["isError"])

        for self.as_sse in (False, True):
            with self.subTest(sse=self.as_sse):
                await asyncio.gather(invoke("notion", "alice-notion"), invoke("notion", "bob-notion"),
                                     invoke("google_calendar", "alice-calendar"),
                                     invoke("google_calendar", "bob-calendar"))
        calls = [(request, body) for request, body in self.requests if body["method"] == "tools/call"]
        self.assertEqual(len(calls), 8)
        for request, body in calls:
            token = body["params"]["arguments"]["value"]
            self.assertEqual(request.headers["authorization"], "Bearer " + token)
            self.assertEqual(request.url.host, "mcp.notion.com" if token.endswith("notion")
                             else "calendarmcp.googleapis.com")
            self.assertEqual(request.headers["Mcp-Name"], "fixture")
        self.assertEqual({body["method"] for _, body in self.requests}, {"tools/list", "tools/call"})

    async def test_schema_pagination_filters_tools_without_changing_existing_hashes(self):
        original_hash = fingerprint(self.schema)

        def reply(body):
            if not body["params"].get("cursor"):
                return catalog([{"name": "unapproved", "inputSchema": {"type": "object"}}], nextCursor="next")
            return catalog([{"name": "fixture", "inputSchema": self.schema}])

        self.reply = reply
        async with mcp_client.session(get_provider("notion"), "token") as active:
            schemas = await mcp_client.schemas(active, {"fixture"})
        self.assertEqual(schemas, {"fixture": self.schema})
        self.assertEqual(fingerprint(schemas["fixture"]), original_hash)
        self.assertEqual([body["params"].get("cursor") for _, body in self.requests], [None, "next"])

    async def test_repeated_cursor_and_tool_page_limit_stop_catalog_reads(self):
        for repeated, expected_calls in ((True, 2), (False, 20)):
            with self.subTest(repeated=repeated):
                self.requests.clear()
                self.reply = lambda body: catalog([], nextCursor="same" if repeated else str(len(self.requests)))
                async with mcp_client.session(get_provider("google_calendar"), "token") as active:
                    with self.assertRaises(PluginError):
                        await mcp_client.schemas(active, {"fixture"})
                self.assertEqual(len(self.requests), expected_calls)

    async def test_manual_approval_returns_once_and_resumes_with_exact_arguments(self):
        form = {"resultType": "input_required", "requestState": "opaque-state", "inputRequests": {
            "approval_choice": {"method": "elicitation/create", "params": {"mode": "form", "message": "Allow?",
                "requestedSchema": {"type": "object", "properties": {"approval_choice": {
                    "type": "string", "enum": ["ALLOW_ONCE", "DENY_ONCE"]}},
                    "required": ["approval_choice"], "additionalProperties": False}}}}}
        args = {"value": "unchanged"}
        self.reply = lambda body: (catalog([{"name": "fixture", "inputSchema": self.schema}])
            if body["method"] == "tools/list" else {"resultType": "complete", "content": []}
            if body["params"].get("requestState") else form)
        inline = self.enterContext(patch.object(mcp_client, "_manual_elicitation", new_callable=AsyncMock))
        async with mcp_client.session(get_provider("google_calendar"), "token") as active:
            await mcp_client.schemas(active, {"fixture"})
            result = await mcp_client.call_tool(active, "fixture", args)
            self.assertEqual(result, form)
            self.assertEqual(len(self.requests), 2)
            self.assertEqual(sum(body["method"] == "tools/call" for _, body in self.requests), 1)
            approval = {"requestState": result["requestState"], "inputResponses": {
                "approval_choice": {"action": "accept", "content": {"approval_choice": "ALLOW_ONCE"}}}}
            await mcp_client.call_tool(active, "fixture", args, approval)
        calls = [body["params"] for _, body in self.requests if body["method"] == "tools/call"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["arguments"], calls[1]["arguments"])
        self.assertEqual(calls[1]["requestState"], approval["requestState"])
        self.assertEqual(calls[1]["inputResponses"], approval["inputResponses"])
        inline.assert_not_awaited()

    async def test_errors_do_not_expose_remote_details_or_retry_the_operation(self):
        real_client = mcp_client.Client

        def quick_client(*args, **options):
            options["read_timeout_seconds"] = 0.05
            return real_client(*args, **options)

        self.enterContext(patch.object(mcp_client, "Client", side_effect=quick_client))
        cases = {
            "rpc": lambda request, body: httpx2.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                "error": {"code": -32603, "message": "secret-provider-detail"}}),
            "json": lambda *_: httpx2.Response(200, text="secret-provider-detail",
                                              headers={"content-type": "application/json"}),
            "sse": lambda *_: httpx2.Response(200, text="data: secret-provider-detail\n\n",
                                             headers={"content-type": "text/event-stream"}),
            "id": lambda *_: httpx2.Response(200, json={"jsonrpc": "2.0", "id": "wrong",
                                                       "result": catalog([])}),
            "http": lambda *_: httpx2.Response(403, text="secret-provider-detail"),
        }
        for name, self.raw_response in cases.items():
            with self.subTest(error=name):
                self.requests.clear()
                with self.assertRaises(PluginError) as caught:
                    async with mcp_client.session(get_provider("google_calendar"), "private-token") as active:
                        await mcp_client.schemas(active, {"fixture"})
                self.assertNotIn("secret-provider-detail", str(caught.exception))
                self.assertNotIn("private-token", str(caught.exception))
                self.assertEqual(len(self.requests), 1)

    async def test_application_errors_and_cancellation_keep_their_identity(self):
        denied = AccessDenied("Access revoked")
        with self.assertRaises(AccessDenied) as caught:
            async with mcp_client.session(get_provider("notion"), "token"):
                raise denied
        self.assertIs(caught.exception, denied)
        with self.assertRaises(asyncio.CancelledError):
            async with mcp_client.session(get_provider("notion"), "token"):
                raise asyncio.CancelledError
        self.assertEqual(self.requests, [])

    async def test_provider_deadline_cancels_an_unfinished_operation(self):
        provider = replace(get_provider("notion"), operation_timeout=0.01)
        with self.assertRaises(PluginError):
            async with mcp_client.session(provider, "token"):
                await asyncio.Event().wait()
