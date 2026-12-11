"""Exercise the Notion grant, chat scope and write lifecycle without external credentials."""
import asyncio
import base64
import hashlib
import os
import unittest
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import mongomock
import httpx
from bson import ObjectId
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.memory import create_connected_server_and_client_session

from api import plugins as api
from app import app
from plugins import notion
from services.integrations import mcp_auth, plugin_actions as actions
from storage import plugins as store


class NotionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mongomock.MongoClient(tz_aware=True).plugin_test
        for module in (store, actions, mcp_auth):
            self.enterContext(patch.object(module, "get_collection", side_effect=self.db.__getitem__))
        store.ensure_indexes()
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
        self.client_record = {"client_id": "test-client", "redirect_uri": mcp_auth.configuration()[0],
                              "issuer": notion.ORIGIN, "authorize": notion.ORIGIN + "/authorize",
                              "token": notion.ORIGIN + "/token", "revoke": notion.ORIGIN + "/revoke"}
        self.db.plugin_oauth_clients.insert_one(self.client_record)
        self.tokens = {"access_token": "access-A", "refresh_token": "refresh-A", "expires_in": 3600,
                       "workspace_name": "Workspace A"}

    def connect(self):
        params = parse_qs(urlsplit(mcp_auth.begin(self.alice)).query)
        with patch.object(mcp_auth, "_request", return_value=self.tokens):
            mcp_auth.finish(self.alice, params["state"][0], "code", notion.ORIGIN)
        return store.connection(self.alice)

    def runtime(self):
        conn = self.connect()
        store.set_enabled(self.alice, self.conv, conn, True)
        return actions.Runtime(self.alice, "shared", self.project, conn["connection_version"],
                               {notion.APPEND: {"type": "object"}})

    def preview(self, runtime):
        token = actions.current_runtime.set(runtime)
        try:
            return actions.draft(notion.APPEND, self.page, "Approved text")
        finally:
            actions.current_runtime.reset(token)

    def test_callback_is_bound_to_account_pkce_and_one_use_state(self):
        params = parse_qs(urlsplit(mcp_auth.begin(self.alice)).query)
        state = params["state"][0]
        with patch.object(mcp_auth, "_request", return_value=self.tokens) as remote:
            with self.assertRaises(notion.PluginError):
                mcp_auth.finish(self.bob, state, "code", notion.ORIGIN)
            mcp_auth.finish(self.alice, state, "code", notion.ORIGIN)
            with self.assertRaises(notion.PluginError):
                mcp_auth.finish(self.alice, state, "code", notion.ORIGIN)
        self.assertEqual(remote.call_count, 1)
        verifier = remote.call_args.kwargs["data"]["code_verifier"].encode()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [challenge])
        conn = store.connection(self.alice)
        self.assertNotIn("access-A", repr(conn))
        self.assertEqual(mcp_auth.access_token(conn), "access-A")
        self.assertIsNone(store.connection(self.bob))
        self.assertFalse(store.is_enabled(self.alice, "shared", conn))

    def test_refresh_rotation_and_revocation(self):
        self.tokens["expires_in"] = 0
        old = self.connect()
        with patch.object(mcp_auth, "_request", return_value={"access_token": "new", "refresh_token": "rotated",
                                                            "expires_in": 3600}) as remote:
            self.assertEqual(mcp_auth.access_token(old), "new")
            self.assertEqual(remote.call_args.kwargs["data"]["refresh_token"], "refresh-A")
            with self.assertRaises(notion.PluginError):
                mcp_auth.access_token(old)
            self.assertEqual(remote.call_count, 1)
            self.assertTrue(mcp_auth.disconnect(self.alice))
            self.assertEqual(remote.call_args.kwargs["data"]["token"], "rotated")
        self.assertIsNone(store.connection(self.alice))

    def test_discovery_and_registration_are_reused_across_users(self):
        self.db.plugin_oauth_clients.delete_many({})
        metadata = {"issuer": notion.ORIGIN, "registration_endpoint": notion.ORIGIN + "/register",
                    "code_challenge_methods_supported": ["S256"], "authorization_endpoint": notion.ORIGIN + "/authorize",
                    "token_endpoint": notion.ORIGIN + "/token"}
        responses = [{"resource": notion.SERVER, "authorization_servers": [notion.ORIGIN]}, metadata, {"client_id": "new"}]
        with patch.object(mcp_auth, "_request", side_effect=responses) as remote:
            first = mcp_auth.begin(self.alice)
            second = mcp_auth.begin(self.bob)
        self.assertNotEqual(first, second)
        self.assertEqual(remote.call_count, 3)
        self.assertEqual(remote.call_args.kwargs["json"]["token_endpoint_auth_method"], "none")
        self.assertEqual(self.db.plugin_oauth_clients.count_documents({}), 1)

    def test_api_two_members_same_chat_and_cancel(self):
        ctx = self.runtime()
        draft_id = self.preview(ctx)
        path = "/api/plugins/notion/chats/shared"
        decision = f"/api/plugins/notion/actions/{draft_id}/decision"
        self.assertEqual(self.client.get(path).json()["actions"][0]["id"], draft_id)
        self.current = self.bob
        self.assertFalse(self.client.get(path).json()["enabled"])
        self.assertEqual(self.client.get(path).json()["actions"], [])
        self.assertEqual(self.client.put(path, json={"enabled": True, "version": ctx.connection_version}).status_code, 400)
        self.assertEqual(self.client.post(decision, json={"approve": True}).status_code, 400)
        self.current = self.alice
        self.assertEqual(self.client.post(decision, json={"approve": False}).json()["status"], "cancelled")
        self.assertEqual(self.client.post(decision, json={"approve": True}).json()["status"], "cancelled")
        self.members.clear()
        self.assertEqual(self.client.get(path).status_code, 403)

    def test_api_rejects_guest_cross_site_and_query_session(self):
        with patch.object(api, "get_current_user", return_value=None):
            self.assertEqual(self.client.get("/api/plugins").status_code, 401)
        self.assertEqual(self.client.get("/api/plugins?session_id=test").status_code, 400)
        self.assertEqual(self.client.post("/api/plugins/notion/connect", headers={"origin": "https://other.example"}).status_code, 403)

    def test_stream_binds_tools_to_sender_and_emits_private_draft_event(self):
        from api import chat
        from agent_tools.notion import prepare_notion_append

        ctx = self.runtime()
        self.enterContext(patch.object(chat, "get_current_user", side_effect=lambda _: {"id": self.current}))
        for name, value in (("get_conversation", self.conv), ("_can_access_conversation", True),
                            ("get_project", {"instructions": ""}), ("get_membership", {"role": "editor"}),
                            ("build_project_context", ""), ("create_or_update_conversation", None),
                            ("save_chat_message", None)):
            self.enterContext(patch.object(chat, name, return_value=value))

        def stream(*args, **kwargs):
            runtime = actions.current_runtime.get()
            if runtime:
                self.assertEqual(runtime.user_id, self.alice)
                message = prepare_notion_append.invoke({
                    "type": "tool_call", "id": "call-1", "name": "prepare_notion_append",
                    "args": {"page": self.page, "content": "private preview"},
                })
                yield message, {"langgraph_node": "tools"}

        graph = Mock()
        graph.stream.side_effect = stream
        factory = self.enterContext(patch.object(chat, "get_agent", return_value=graph))
        discover = self.enterContext(patch.object(actions, "load_runtime", new_callable=AsyncMock, return_value=ctx))
        payload = {"thread_id": "shared", "message": "Save notes", "project_id": self.project}
        alice = self.client.post("/api/chat/stream", json={**payload, "notion_version": ctx.connection_version})
        self.assertIn('"plugin_event"', alice.text)
        self.assertNotIn("private preview", alice.text)
        self.assertEqual(factory.call_args.args[1], (notion.APPEND,))
        self.current = self.bob
        bob = self.client.post("/api/chat/stream", json=payload)
        self.assertEqual(bob.status_code, 200)
        self.assertNotIn('"plugin_event"', bob.text)
        self.assertEqual(len(factory.call_args.args), 1)
        self.assertEqual(discover.await_count, 1)

    async def test_approval_after_membership_change_move_reconnect_or_expiry(self):
        ctx = self.runtime()
        draft_id = self.preview(ctx)
        self.members.remove(self.alice)
        with self.assertRaises(notion.AccessDenied):
            await actions.decide(self.alice, draft_id, True)
        self.members.add(self.alice)
        self.conv["project_id"] = ""
        with self.assertRaises(notion.AccessDenied):
            await actions.decide(self.alice, draft_id, True)
        self.conv["project_id"] = self.project
        self.connect()
        with self.assertRaises(notion.PluginError):
            await actions.decide(self.alice, draft_id, True)
        self.db.plugin_actions.update_one({"_id": ObjectId(draft_id)}, {"$set": {"expires_at": store.now() - timedelta(seconds=1)}})
        with self.assertRaisesRegex(notion.PluginError, "expired"):
            await actions.decide(self.alice, draft_id, True)

    async def test_schema_change_or_transport_failure_never_resends(self):
        ctx = self.runtime()
        draft_id = self.preview(ctx)
        remote = SimpleNamespace(call_tool=AsyncMock(side_effect=TimeoutError()))

        @asynccontextmanager
        async def session(_token):
            yield remote

        with patch.object(notion, "session", session), patch.object(notion, "schemas", new_callable=AsyncMock) as schemas:
            schemas.return_value = {notion.APPEND: {"type": "object", "required": ["new_field"]}}
            with self.assertRaisesRegex(notion.PluginError, "changed"):
                await actions.decide(self.alice, draft_id, True)
            remote.call_tool.assert_not_called()
            schemas.return_value = ctx.schemas
            self.assertEqual((await actions.decide(self.alice, draft_id, True))["status"], "needs_review")
            self.assertEqual((await actions.decide(self.alice, draft_id, True))["status"], "needs_review")
            remote.call_tool.assert_awaited_once()

    async def test_mcp_protocol_discovery_preview_and_concurrent_approval(self):
        ctx = self.runtime()
        server = FastMCP("Notion protocol fixture")
        writes = []

        @server.tool(name=notion.APPEND)
        async def update_page(page_id: str, command: str, content: str, position: dict):
            writes.append((page_id, command, content, position))
            return {"ok": True}

        @server.tool(name="notion-search")
        def search(query: str):
            return query

        def session(token):
            self.assertEqual(token, "access-A")
            return create_connected_server_and_client_session(server)

        with patch.object(notion, "session", session):
            active = await actions.load_runtime(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
            self.assertEqual(set(active.schemas), {notion.APPEND})
            draft_id = self.preview(active)
            self.assertEqual(writes, [])
            await asyncio.gather(actions.decide(self.alice, draft_id, True), actions.decide(self.alice, draft_id, True),
                                 return_exceptions=True)
            state = await actions.decide(self.alice, draft_id, True)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(writes, [(self.page, "insert_content", "Approved text", {"type": "end"})])

    async def test_child_page_over_streamable_http(self):
        ctx = self.runtime()
        server = FastMCP("Notion HTTP fixture", stateless_http=True, json_response=True,
                         transport_security=TransportSecuritySettings(allowed_hosts=["mcp.notion.com"]))
        child = uuid4().hex
        writes = []

        @server.tool(name=notion.CREATE)
        def create_pages(parent: dict, pages: list[dict]) -> dict:
            writes.append((parent, pages))
            return {"pages": [{"url": "https://www.notion.so/" + child}]}

        transport = httpx.ASGITransport(app=server.streamable_http_app())
        real_client = httpx.AsyncClient

        def local_client(**options):
            self.assertEqual(options["headers"]["Authorization"], "Bearer access-A")
            return real_client(transport=transport, **options)

        async with server.session_manager.run():
            with patch.object(notion.httpx, "AsyncClient", side_effect=local_client):
                active = await actions.load_runtime(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
                token = actions.current_runtime.set(active)
                try:
                    draft_id = actions.draft(notion.CREATE, self.page, "Notes", "Weekly")
                finally:
                    actions.current_runtime.reset(token)
                self.assertEqual(writes, [])
                result = await actions.decide(self.alice, draft_id, True)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"], "https://www.notion.so/" + child)
        self.assertEqual(writes, [({"page_id": self.page}, [{"properties": {"title": "Weekly"}, "content": "Notes"}])])

    def test_new_chat_disablement_and_indexes(self):
        ctx = self.runtime()
        draft_id = self.preview(ctx)
        with patch.object(api, "get_conversation", return_value=None):
            data = self.client.put("/api/plugins/notion/chats/new", json={"enabled": True, "version": ctx.connection_version}).json()
        self.assertTrue(data["new_chat"])
        self.assertIsNone(store.setting(self.alice, "new"))
        store.set_enabled(self.alice, self.conv, store.connection(self.alice), False)
        self.assertIsNone(store.setting(self.alice, "shared"))
        self.assertEqual(self.db.plugin_actions.find_one({"_id": ObjectId(draft_id)})["status"], "cancelled")
        self.assertEqual(self.db.plugin_actions.index_information()["expires_at_1"]["expireAfterSeconds"], 0)
        store.clear_thread("shared")
        self.assertEqual(self.db.plugin_actions.count_documents({}), 0)

    def test_child_page_and_destination_validation(self):
        target = notion.page_id("https://www.notion.so/A-" + self.page.replace("-", "") + "?source=copy_link")
        self.assertEqual(target, self.page)
        data = notion.write_arguments(notion.CREATE, {"properties": {"data": {"type": "object"}}}, target, "Body", "Title")
        self.assertEqual(data["data"]["pages"], [{"properties": {"title": "Title"}, "content": "Body"}])
        with self.assertRaises(notion.PluginError):
            notion.page_id("https://notion.so.example.com/" + target)
        with self.assertRaises(notion.PluginError):
            notion.write_arguments(notion.APPEND, {"required": ["arbitrary_update"]}, target, "Body")
