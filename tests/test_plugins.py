"""Exercise the Notion grant, chat scope and write lifecycle without external credentials."""
import asyncio
import base64
import hashlib
import json
import os
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import mongomock
import httpx2
from bson import ObjectId
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import CallToolResult, TextContent

from api import plugins as api
from app import app
from plugins import mcp_client, notion
from plugins.errors import PluginError
from services.integrations import plugin_auth as oauth, plugin_actions as actions
from services.integrations.providers import get_provider
from storage import plugins as store


class NotionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mongomock.MongoClient(tz_aware=True).plugin_test
        for module in (store, actions):
            self.enterContext(patch.object(module, "get_collection", side_effect=self.db.__getitem__))
        store.ensure_indexes()
        self.provider = get_provider("notion")
        self.alice, self.bob, self.project = (str(ObjectId()) for _ in range(3))
        self.conv = {"thread_id": "shared", "project_id": self.project, "user_id": self.alice}
        self.page = str(uuid4())
        self.members = {self.alice, self.bob}
        self.enterContext(patch.object(actions, "get_conversation", return_value=self.conv))
        self.enterContext(patch.object(api, "get_conversation", return_value=self.conv))
        self.enterContext(patch.object(actions, "get_user_by_id", return_value={"is_active": True}))
        self.enterContext(patch.object(actions, "get_membership", side_effect=lambda _, uid: uid in self.members))
        self.enterContext(patch.dict(os.environ, {
            "PLUGIN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "NOTION_MCP_REDIRECT_URI": "http://localhost:8080/api/plugins/notion/callback",
        }))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.current = self.alice
        self.enterContext(patch.object(api, "get_current_user", side_effect=lambda _: {"id": self.current}))
        self.client_record = {"client_id": "test-client", "redirect_uri": oauth.configuration(self.provider)["redirect_uri"],
                              "issuer": notion.ORIGIN, "authorize": notion.ORIGIN + "/authorize",
                              "token": notion.ORIGIN + "/token", "revoke": notion.ORIGIN + "/revoke"}
        self.db.plugin_oauth_clients.insert_one(self.client_record)
        self.tokens = {"access_token": "access-A", "refresh_token": "refresh-A", "expires_in": 3600,
                       "workspace_name": "Workspace A"}

    def connect(self):
        params = parse_qs(urlsplit(oauth.begin(self.provider, self.alice)).query)
        with patch.object(oauth, "request", return_value=self.tokens):
            oauth.finish(self.provider, self.alice, params["state"][0], "code", notion.ORIGIN)
        return store.connection(self.alice)

    def test_callback_is_bound_to_account_pkce_and_one_use_state(self):
        params = parse_qs(urlsplit(oauth.begin(self.provider, self.alice)).query)
        state = params["state"][0]
        with patch.object(oauth, "request", return_value=self.tokens) as remote:
            with self.assertRaises(notion.PluginError):
                oauth.finish(self.provider, self.bob, state, "code", notion.ORIGIN)
            oauth.finish(self.provider, self.alice, state, "code", notion.ORIGIN)
            with self.assertRaises(notion.PluginError):
                oauth.finish(self.provider, self.alice, state, "code", notion.ORIGIN)
        self.assertEqual(remote.call_count, 1)
        verifier = remote.call_args.kwargs["data"]["code_verifier"].encode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [challenge])
        conn = store.connection(self.alice)
        self.assertNotIn("access-A", repr(conn))
        self.assertEqual(oauth.access_token(self.provider, conn), "access-A")
        self.assertIsNone(store.connection(self.bob))
        self.assertEqual(len(store.connected(self.alice)), 1)

    def test_refresh_rotation_and_revocation(self):
        self.tokens["expires_in"] = 0
        old = self.connect()
        with patch.object(oauth, "request", return_value={"access_token": "new", "refresh_token": "rotated",
                                                            "expires_in": 3600}) as remote:
            self.assertEqual(oauth.access_token(self.provider, old), "new")
            self.assertEqual(remote.call_args.kwargs["data"]["refresh_token"], "refresh-A")
            with self.assertRaises(notion.PluginError):
                oauth.access_token(self.provider, old)
            self.assertEqual(remote.call_count, 1)
            self.assertTrue(oauth.disconnect(self.provider, self.alice))
            self.assertEqual(remote.call_args.kwargs["data"]["token"], "rotated")
        self.assertIsNone(store.connection(self.alice))

    def test_discovery_and_registration_are_reused_across_users(self):
        self.db.plugin_oauth_clients.delete_many({})
        metadata = {"issuer": notion.ORIGIN, "registration_endpoint": notion.ORIGIN + "/register",
                    "code_challenge_methods_supported": ["S256"], "authorization_endpoint": notion.ORIGIN + "/authorize",
                    "token_endpoint": notion.ORIGIN + "/token"}
        responses = [{"resource": notion.SERVER, "authorization_servers": [notion.ORIGIN]}, metadata, {"client_id": "new"}]
        with patch.object(oauth, "request", side_effect=responses) as remote:
            first = oauth.begin(self.provider, self.alice)
            second = oauth.begin(self.provider, self.bob)
        self.assertNotEqual(first, second)
        self.assertEqual(remote.call_count, 3)
        self.assertEqual(remote.call_args.kwargs["json"]["token_endpoint_auth_method"], "none")
        self.assertEqual(self.db.plugin_oauth_clients.count_documents({}), 1)

    def test_api_rejects_guest_cross_site_and_query_session(self):
        with patch.object(api, "get_current_user", return_value=None):
            self.assertEqual(self.client.get("/api/plugins").status_code, 401)
        self.assertEqual(self.client.get("/api/plugins?session_id=test").status_code, 400)
        self.assertEqual(self.client.post("/api/plugins/notion/connect", headers={"origin": "https://other.example"}).status_code, 403)

    def test_child_page_and_destination_validation(self):
        target = notion.page_id("https://www.notion.so/A-" + self.page.replace("-", "") + "?source=copy_link")
        self.assertEqual(target, self.page)
        data = notion.write_arguments(notion.CREATE, {"properties": {"data": {"type": "object"}}}, target, "Body", "Title")
        self.assertEqual(data["data"]["pages"], [{"properties": {"title": "Title"}, "content": "Body"}])
        with self.assertRaises(notion.PluginError):
            notion.page_id("https://notion.so.example.com/" + target)
        with self.assertRaises(notion.PluginError):
            notion.write_arguments(notion.APPEND, {"required": ["arbitrary_update"]}, target, "Body")

    def test_read_arguments_validate_search_page_and_discovered_schema(self):
        search = {"type": "object", "properties": {"query": {"type": "string"},
                  "page_size": {"type": "integer"}}, "required": ["query"], "additionalProperties": False}
        self.assertEqual(notion.read_arguments(notion.SEARCH, search, "  chatbot  "),
                         {"query": "chatbot", "page_size": 10})
        fetch = {"type": "object", "properties": {"id": {"type": "string"}},
                 "required": ["id"], "additionalProperties": False}
        wrapped = {"type": "object", "properties": {"data": fetch}, "required": ["data"]}
        self.assertEqual(notion.read_arguments(notion.FETCH, wrapped, "https://www.notion.so/Plan-" + self.page.replace("-", "")),
                         {"data": {"id": self.page}})
        for name, schema, value in ((notion.SEARCH, search, " "),
                                    (notion.FETCH, fetch, "https://example.com/" + self.page),
                                    (notion.SEARCH, {"required": ["new_field"]}, "chatbot"),
                                    (notion.APPEND, {}, "text")):
            with self.subTest(name=name, value=value), self.assertRaises(notion.PluginError):
                notion.read_arguments(name, schema, value)

    def runtime(self):
        conn = self.connect()
        return actions.Runtime(self.alice, "shared", self.project, conn["connection_version"], "notion")

    def mock_remote(self, result=None):
        remote = SimpleNamespace(call_tool=AsyncMock(return_value=result or CallToolResult(content=[])))
        self.tokens_used = []

        @asynccontextmanager
        async def session(provider, token):
            self.assertEqual(provider.id, "notion")
            self.tokens_used.append(token)
            yield remote

        self.enterContext(patch.object(mcp_client, "session", session))
        self.schemas = self.enterContext(patch.object(mcp_client, "schemas", new_callable=AsyncMock,
            return_value={name: {"type": "object"} for name in notion.SUPPORTED}))
        return remote

    async def preview(self, ctx):
        reset = actions.current_runtimes.set({"notion": ctx})
        try:
            _, artifact = await actions.draft("notion", notion.APPEND, {"page": self.page, "content": "Approved text"})
            return artifact["plugin_action"]
        finally:
            actions.current_runtimes.reset(reset)

    async def test_draft_never_writes_and_concurrent_approval_writes_once(self):
        ctx = self.runtime()
        remote = self.mock_remote()
        draft_id = await self.preview(ctx)
        remote.call_tool.assert_not_called()
        results = await asyncio.gather(actions.decide(self.alice, "notion", draft_id, True),
                                       actions.decide(self.alice, "notion", draft_id, True))
        self.assertEqual({row["status"] for row in results}, {"completed"})
        self.assertEqual(results[0]["result"], "https://www.notion.so/" + self.page.replace("-", ""))
        remote.call_tool.assert_awaited_once()

    async def test_approval_blocks_other_user_changed_scope_connection_and_expiry(self):
        ctx = self.runtime()
        self.mock_remote()
        action_id = await self.preview(ctx)
        with self.assertRaises(PluginError):
            await actions.decide(self.bob, "notion", action_id, True)
        self.members.remove(self.alice)
        with self.assertRaises(PluginError):
            await actions.decide(self.alice, "notion", action_id, True)
        self.members.add(self.alice)
        self.conv["project_id"] = ""
        with self.assertRaises(PluginError):
            await actions.decide(self.alice, "notion", action_id, True)
        self.conv["project_id"] = self.project
        self.connect()
        with self.assertRaises(PluginError):
            await actions.decide(self.alice, "notion", action_id, True)
        self.db.plugin_actions.update_one({"_id": ObjectId(action_id)}, {"$set": {"expires_at": store.now() - timedelta(seconds=1)}})
        with self.assertRaises(PluginError):
            await actions.decide(self.alice, "notion", action_id, True)

    async def test_cancel_schema_change_and_unknown_result_do_not_send_again(self):
        ctx = self.runtime()
        remote = self.mock_remote()
        action_id = await self.preview(ctx)
        self.schemas.return_value[notion.APPEND] = {"required": ["new_field"]}
        with self.assertRaises(PluginError):
            await actions.decide(self.alice, "notion", action_id, True)
        remote.call_tool.assert_not_called()
        self.schemas.return_value[notion.APPEND] = {"type": "object"}
        remote.call_tool.side_effect = TimeoutError()
        first = await actions.decide(self.alice, "notion", action_id, True)
        self.assertEqual(first["status"], "needs_review")
        await actions.decide(self.alice, "notion", action_id, True)
        remote.call_tool.assert_awaited_once()
        other = await self.preview(ctx)
        self.assertEqual((await actions.decide(self.alice, "notion", other, False))["status"], "cancelled")
        self.assertEqual(remote.call_tool.await_count, 1)

    async def test_legacy_notion_draft_and_encrypted_connection_still_work(self):
        ctx = self.runtime()
        remote = self.mock_remote()
        action_id = await self.preview(ctx)
        self.db.plugin_actions.update_one({"_id": ObjectId(action_id)}, {"$unset": {"kind": ""}, "$set": {
            "preview": {"title": "Notes", "target": self.page, "content": "Approved text"}}})
        public = actions.public_action(self.db.plugin_actions.find_one({"_id": ObjectId(action_id)}))
        self.assertEqual(public["kind"], "write")
        self.assertEqual(public["preview"]["fields"][1]["value"], "Approved text")
        self.assertEqual((await actions.decide(self.alice, "notion", action_id, True))["status"], "completed")
        remote.call_tool.assert_awaited_once()

    async def test_read_uses_sender_and_rechecks_access_after_call(self):
        ctx = self.runtime()
        remote = self.mock_remote(CallToolResult(content=[TextContent(type="text", text="Page body")]))
        reset = actions.current_runtimes.set({"notion": ctx})
        try:
            content, artifact = await actions.read("notion", notion.FETCH, [{"page": self.page}])
            self.assertIn("Page body", content)
            self.assertEqual(artifact, {})
            self.assertEqual(self.tokens_used, ["access-A"])

            async def revoke(*_, **kwargs):
                self.members.remove(self.alice)
                return CallToolResult(content=[TextContent(type="text", text="must not escape")])

            remote.call_tool.side_effect = revoke
            with self.assertRaises(PluginError):
                await actions.read("notion", notion.FETCH, [{"page": self.page}])
        finally:
            actions.current_runtimes.reset(reset)

    def test_connected_tools_are_loaded_without_enable_or_network_for_every_chat(self):
        from api import chat
        from langchain_core.messages import AIMessageChunk
        self.runtime()
        self.enterContext(patch.object(chat, "get_current_user", side_effect=lambda _: {"id": self.current}))
        for name, value in (("get_conversation", self.conv), ("_can_access_conversation", True),
                            ("get_project", {"instructions": ""}), ("get_membership", {"role": "editor"}),
                            ("build_project_context", ""), ("create_or_update_conversation", None), ("save_chat_message", None)):
            self.enterContext(patch.object(chat, name, return_value=value))
        seen = []

        def stream(*args, **kwargs):
            seen.append(actions.current_runtimes.get())
            yield "messages", (AIMessageChunk(content="Hello"), {"langgraph_node": "chatbot"})

        graph = Mock()
        graph.stream.side_effect = stream
        with patch.object(chat, "get_agent", return_value=graph) as factory, patch.object(oauth, "access_token") as tokens:
            body = {"thread_id": "shared", "message": "Hello", "project_id": self.project}
            self.assertEqual(self.client.post("/api/chat/stream", json=body).status_code, 200)
            self.assertEqual(factory.call_args.args[1], ("notion",))
            self.current = self.bob
            self.assertEqual(self.client.post("/api/chat/stream", json=body).status_code, 200)
            self.assertEqual(factory.call_args.args[1], ())
            tokens.assert_not_called()
        self.assertEqual(seen[0]["notion"].user_id, self.alice)
        self.assertEqual(seen[1], {})
        self.assertEqual(self.db.chat_plugin_settings.count_documents({}), 0)

    async def test_child_page_over_actual_streamable_http_transport(self):
        ctx = self.runtime()
        server = MCPServer("Notion HTTP fixture")
        child = uuid4().hex
        writes = []

        @server.tool(name=notion.CREATE)
        def create_pages(parent: dict, pages: list[dict]) -> dict:
            writes.append((parent, pages))
            return {"pages": [{"url": "https://www.notion.so/" + child}]}

        asgi = server.streamable_http_app(stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(allowed_hosts=["mcp.notion.com"]))
        transport = httpx2.ASGITransport(app=asgi)
        real_client = httpx2.AsyncClient

        def local_client(**options):
            self.assertEqual(options["headers"]["Authorization"], "Bearer access-A")
            return real_client(transport=transport, **options)

        async with asgi.router.lifespan_context(asgi):
            self.enterContext(patch.object(mcp_client.httpx2, "AsyncClient", side_effect=local_client))
            reset = actions.current_runtimes.set({"notion": ctx})
            try:
                _, artifact = await actions.draft("notion", notion.CREATE, {"page": self.page, "title": "Weekly", "content": "Notes"})
            finally:
                actions.current_runtimes.reset(reset)
            self.assertEqual(writes, [])
            result = await actions.decide(self.alice, "notion", artifact["plugin_action"], True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"], "https://www.notion.so/" + child)
        self.assertEqual(len(writes), 1)
