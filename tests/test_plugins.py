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
import httpx
from bson import ObjectId
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, TextContent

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

    def runtime(self, schemas=None):
        conn = self.connect()
        store.set_enabled(self.alice, self.conv, conn, True)
        return actions.Runtime(self.alice, "shared", self.project, conn["connection_version"],
                               {notion.APPEND: {"type": "object"}} if schemas is None else schemas)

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
            self.assertEqual(set(active.schemas), {notion.APPEND, notion.SEARCH})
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

    async def test_discovery_allows_read_only_connections_and_filters_other_tools(self):
        ctx = self.runtime()
        server = FastMCP("Notion reads")

        @server.tool(name=notion.SEARCH)
        def search(query: str, page_size: int = 10):
            return {"results": []}

        @server.tool(name=notion.FETCH)
        def fetch(id: str):
            return "Page content"

        @server.tool(name="notion-delete-pages")
        def delete_pages():
            self.fail("Unapproved tool was called")

        with patch.object(notion, "session", side_effect=lambda _: create_connected_server_and_client_session(server)):
            active = await actions.load_runtime(ctx.user_id, ctx.thread_id, ctx.project_id, ctx.connection_version)
        self.assertEqual(set(active.schemas), notion.READ_TOOLS)

    def test_stream_searches_then_reads_one_page_and_returns_summary(self):
        from api import chat
        from agent_tools.notion import read_notion_page, search_notion
        from langchain_core.messages import AIMessage
        from langgraph.graph import END, START, MessagesState, StateGraph
        from langgraph.prebuilt import ToolNode, tools_condition

        ctx = self.runtime({notion.SEARCH: {}, notion.FETCH: {}})
        calls = []
        server = FastMCP("Notion search and read")

        @server.tool(name=notion.SEARCH)
        def search(query: str):
            calls.append(("search", query))
            return {"results": [{"title": "Chatbot plan", "url": "https://www.notion.so/" + self.page},
                                {"title": "Other notes", "url": "https://www.notion.so/" + uuid4().hex}]}

        @server.tool(name=notion.FETCH)
        def fetch(id: str):
            calls.append(("fetch", id))
            return {"content": "Ship search, then page reading.", "truncated": False}

        def model(state):
            last = state["messages"][-1]
            if last.type == "human":
                call = {"name": "search_notion", "args": {"query": "Chatbot plan"}, "id": "search-1"}
            elif last.name == "search_notion":
                result = json.loads(json.loads(last.content)["content"])
                self.assertEqual(len(result["results"]), 2)
                call = {"name": "read_notion_page", "args": {"page": result["results"][0]["url"]}, "id": "read-1"}
            else:
                self.assertIn("Ship search, then page reading.", last.content)
                return {"messages": [AIMessage(content="Summary: ship search, then page reading.")]}
            return {"messages": [AIMessage(content="", tool_calls=[call])]}

        graph = StateGraph(MessagesState)
        graph.add_node("chatbot", model)
        graph.add_node("tools", ToolNode([search_notion, read_notion_page]))
        graph.add_edge(START, "chatbot")
        graph.add_conditional_edges("chatbot", tools_condition, {"tools": "tools", END: END})
        graph.add_edge("tools", "chatbot")
        self.enterContext(patch.object(chat, "get_current_user", return_value={"id": self.alice}))
        for name, value in (("get_conversation", self.conv), ("_can_access_conversation", True),
                            ("get_project", {"instructions": ""}), ("get_membership", {"role": "editor"}),
                            ("build_project_context", ""), ("create_or_update_conversation", None),
                            ("save_chat_message", None)):
            self.enterContext(patch.object(chat, name, return_value=value))
        self.enterContext(patch.object(chat, "get_agent", return_value=graph.compile()))
        self.enterContext(patch.object(actions, "load_runtime", new_callable=AsyncMock, return_value=ctx))
        with patch.object(notion, "session", side_effect=lambda _: create_connected_server_and_client_session(server)):
            response = self.client.post("/api/chat/stream", json={"thread_id": "shared", "project_id": self.project,
                                        "message": "Find and summarize Chatbot plan", "notion_version": ctx.connection_version})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Summary: ship search, then page reading.", response.text)
        self.assertNotIn('"plugin_event"', response.text)
        self.assertEqual(calls, [("search", "Chatbot plan"), ("fetch", self.page)])
        self.assertEqual(self.db.plugin_actions.count_documents({}), 0)

    async def test_reads_use_each_members_connection_in_same_chat(self):
        alice = self.runtime({notion.FETCH: {}})
        bob = actions.Runtime(self.bob, "shared", self.project, alice.connection_version, alice.schemas)
        result = CallToolResult(content=[TextContent(type="text", text="private content")])
        remote = SimpleNamespace(call_tool=AsyncMock(return_value=result))
        tokens = []

        @asynccontextmanager
        async def session(token):
            tokens.append(token)
            yield remote

        reset = actions.current_runtime.set(bob)
        with patch.object(notion, "session", session):
            try:
                with self.assertRaises(notion.PluginError):
                    await actions.read(notion.FETCH, self.page)
                self.assertEqual(tokens, [])
                self.tokens["access_token"] = "access-B"
                self.tokens["refresh_token"] = "refresh-B"
                params = parse_qs(urlsplit(mcp_auth.begin(self.bob)).query)
                with patch.object(mcp_auth, "_request", return_value=self.tokens):
                    mcp_auth.finish(self.bob, params["state"][0], "code", notion.ORIGIN)
                conn = store.connection(self.bob)
                store.set_enabled(self.bob, self.conv, conn, True)
                bob = actions.Runtime(self.bob, "shared", self.project, conn["connection_version"], alice.schemas)
                for ctx in (alice, bob):
                    actions.current_runtime.set(ctx)
                    self.assertIn("private content", await actions.read(notion.FETCH, self.page))
            finally:
                actions.current_runtime.reset(reset)
        self.assertEqual(tokens, ["access-A", "access-B"])

    async def test_reads_recheck_permissions_after_remote_call(self):
        ctx = self.runtime({notion.FETCH: {}})

        @asynccontextmanager
        async def session(_token):
            yield remote

        for change in (lambda: self.members.discard(self.alice),
                       lambda: self.db.plugin_connections.update_one(store.user_key(self.alice), {"$set": {"connection_version": "changed"}}),
                       lambda: store.set_enabled(self.alice, self.conv, store.connection(self.alice), False)):
            with self.subTest(change=change):
                self.members.add(self.alice)
                self.db.plugin_connections.update_one(store.user_key(self.alice), {"$set": {"connection_version": ctx.connection_version}})
                store.set_enabled(self.alice, self.conv, store.connection(self.alice), True)

                async def fetch(*_):
                    change()
                    return CallToolResult(content=[TextContent(type="text", text="must not be returned")])

                remote = SimpleNamespace(call_tool=AsyncMock(side_effect=fetch))
                reset = actions.current_runtime.set(ctx)
                try:
                    with patch.object(notion, "session", session), self.assertRaises(notion.PluginError):
                        await actions.read(notion.FETCH, self.page)
                finally:
                    actions.current_runtime.reset(reset)

    async def test_read_results_preserve_metadata_and_report_partial_or_empty_content(self):
        ctx = self.runtime({notion.FETCH: {}})
        remote = SimpleNamespace(call_tool=AsyncMock())

        @asynccontextmanager
        async def session(_token):
            yield remote

        reset = actions.current_runtime.set(ctx)
        try:
            with patch.object(notion, "session", session):
                payload = {"content": "x" * 7000, "truncated": True, "unknown_block_count": 2}
                remote.call_tool.return_value = CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, indent=2))],
                                                               structuredContent=payload)
                result = json.loads(await actions.read(notion.FETCH, self.page))
                self.assertEqual(result["notice"], "")
                self.assertEqual(json.loads(result["content"]), payload)
                self.assertEqual(result["source"], "https://www.notion.so/" + self.page.replace("-", ""))
                remote.call_tool.return_value = CallToolResult(content=[], structuredContent={"content": "x" * 15000})
                result = json.loads(await actions.read(notion.FETCH, self.page))
                self.assertEqual(len(result["content"]), 12000)
                self.assertTrue(result["notice"])
                remote.call_tool.return_value = CallToolResult(content=[])
                self.assertEqual(json.loads(await actions.read(notion.FETCH, self.page))["content"],
                                 actions.gettext("Notion returned no content or matching pages."))
        finally:
            actions.current_runtime.reset(reset)

    async def test_read_errors_hide_remote_details_and_do_not_retry(self):
        from agent_tools.notion import read_notion_page
        ctx = self.runtime({notion.FETCH: {}})
        server = FastMCP("Notion read failures")
        calls = []

        @server.tool(name=notion.FETCH)
        def fetch(id: str):
            calls.append(id)
            raise ValueError("provider-only-secret")

        reset = actions.current_runtime.set(ctx)
        try:
            with patch.object(notion, "session", side_effect=lambda _: create_connected_server_and_client_session(server)):
                message = await asyncio.to_thread(read_notion_page.invoke, {"page": self.page})
            self.assertEqual(message, actions.gettext("Notion could not read the requested content. Check your access and try again."))
            self.assertNotIn("provider-only-secret", message)
            self.assertEqual(calls, [self.page])
            with patch.object(notion.httpx, "AsyncClient", side_effect=TimeoutError("access-A")):
                message = await asyncio.to_thread(read_notion_page.invoke, {"page": self.page})
            self.assertEqual(message, actions.gettext("Notion could not confirm the request. Check your connection and destination page."))
            self.assertNotIn("access-A", message)
        finally:
            actions.current_runtime.reset(reset)

    async def test_read_tools_cannot_execute_writes_or_enter_approval_flow(self):
        ctx = self.runtime({notion.FETCH: {}, notion.APPEND: {}})
        reset = actions.current_runtime.set(ctx)
        try:
            with self.assertRaisesRegex(notion.PluginError, "read tool"):
                await actions.read(notion.APPEND, self.page)
            with self.assertRaisesRegex(notion.PluginError, "write tool"):
                actions.draft(notion.FETCH, self.page, "body")
        finally:
            actions.current_runtime.reset(reset)
        draft_id = self.preview(ctx)
        self.db.plugin_actions.update_one({"_id": ObjectId(draft_id)}, {"$set": {"tool_name": notion.FETCH}})
        with patch.object(notion, "session") as session, self.assertRaisesRegex(notion.PluginError, "write tool"):
            await actions.decide(self.alice, draft_id, True)
        session.assert_not_called()
