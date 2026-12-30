"""Exercise Google OAuth, stateless MCP, approvals and actual graph continuation offline."""
import asyncio
import json
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import mongomock
from bson import ObjectId
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

import agent
from agent_tools import google_calendar as calendar_tools
from api import chat, plugins as api
from app import app
from plugins import google_calendar as remote, mcp_client
from plugins.errors import PluginError
from services.integrations import gg_calendar_auth as auth, plugin_actions as actions
from services.integrations import plugin_auth as oauth, plugin_credentials as credentials
from services.integrations.providers import get_provider
from storage import plugins as store


def result(data):
    return {"resultType": "complete", "content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data}


def approval():
    return {"resultType": "input_required", "requestState": "opaque-provider-state", "inputRequests": {
        "approval_choice": {"method": "elicitation/create", "params": {
            "mode": "form", "message": "Allow access to the selected calendar?", "requestedSchema": {
                "type": "object", "properties": {"approval_choice": {
                    "type": "string", "enum": ["ALLOW_ONCE", "DENY_ONCE"], "enumNames": ["Allow once", "Do not allow"]}},
                "required": ["approval_choice"], "additionalProperties": False}}}}}


class CalendarTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = mongomock.MongoClient(tz_aware=True).calendar_test
        for module in (store, actions):
            self.enterContext(patch.object(module, "get_collection", side_effect=self.db.__getitem__))
        self.enterContext(patch.dict(os.environ, {
            "PLUGIN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "GOOGLE_CALENDAR_CLIENT_ID": "client-id", "GOOGLE_CALENDAR_CLIENT_SECRET": "client-secret",
            "GOOGLE_CALENDAR_REDIRECT_URI": "http://localhost:8080/api/plugins/google_calendar/callback",
        }))
        self.user, self.other = str(ObjectId()), str(ObjectId())
        self.conv = {"thread_id": "chat", "user_id": self.user}
        self.enterContext(patch.object(actions, "get_user_by_id", return_value={"is_active": True}))
        self.enterContext(patch.object(actions, "get_conversation", side_effect=lambda thread: self.conv if thread else None))
        self.db.plugin_connections.insert_one({**store.user_key(self.user, "google_calendar"), "status": "connected",
            "connection_version": "v1", "account_label": "alice@example.test",
            **credentials.token_fields({"access_token": "access-A", "refresh_token": "refresh-A", "expires_in": 3600}),
            "settings": {"calendar_ids": ["work", "personal"], "write_calendar_id": "work", "time_zone": "Asia/Ho_Chi_Minh"}})
        self.provider = get_provider("google_calendar")
        self.ctx = actions.Runtime(self.user, "chat", "", "v1", "google_calendar")
        reset = actions.current_runtimes.set({"google_calendar": self.ctx})
        self.addCleanup(actions.current_runtimes.reset, reset)
        self.calls = []
        self.tokens_seen = []
        self.reply = lambda name, args: result({"calendars": []} if name == "list_calendars" else {"events": []})
        self.as_sse = False
        properties = {key: {} for key in ("calendarId", "startTime", "endTime", "summary", "timeZone", "orderBy",
                      "pageToken", "pageSize", "description", "useDefaultReminders", "overrideReminders")}
        self.schema = {"type": "object", "properties": properties, "additionalProperties": False}

        def transport(request):
            self.assertEqual(request.url.host, "calendarmcp.googleapis.com")
            self.assertIn(request.headers["authorization"], {"Bearer access-A", "Bearer access-B"})
            body = json.loads(request.content)
            meta = body["params"]["_meta"]
            self.assertEqual(meta["io.modelcontextprotocol/protocolVersion"], mcp_client.PROTOCOL_VERSION)
            self.assertEqual(meta["io.modelcontextprotocol/clientInfo"], {"name": "Tit Chatbot", "version": "1.0"})
            self.assertEqual(meta["io.modelcontextprotocol/clientCapabilities"]["elicitation"], {"form": {}})
            self.assertEqual(request.headers["MCP-Protocol-Version"], mcp_client.PROTOCOL_VERSION)
            self.assertEqual(request.headers["Mcp-Method"], body["method"])
            if body["method"] == "tools/list":
                response = {"tools": [{"name": name, "inputSchema": self.schema} for name in remote.SUPPORTED],
                            "resultType": "complete", "cacheScope": "private", "ttlMs": 0}
            else:
                params = body["params"]
                self.assertEqual(request.headers["Mcp-Name"], params["name"])
                self.tokens_seen.append(request.headers["authorization"])
                self.calls.append(params)
                response = self.reply(params["name"], params["arguments"])
            data = {"jsonrpc": "2.0", "id": body["id"], "result": response}
            if self.as_sse:
                return httpx2.Response(200, text="event: message\ndata: " + json.dumps(data) + "\n\n",
                                      headers={"content-type": "text/event-stream"})
            return httpx2.Response(200, json=data)

        client = httpx2.AsyncClient
        self.enterContext(patch.object(mcp_client.httpx2, "AsyncClient", side_effect=lambda **kwargs:
            client(transport=httpx2.MockTransport(transport), **kwargs)))

    async def test_week_read_aggregates_selected_calendars_and_all_pages(self):
        self.as_sse = True

        def reply(name, args):
            data = {"events": [{"summary": args["calendarId"], "start": {"dateTime": "2027-01-05T08:00:00+07:00"}}]}
            if args["calendarId"] == "work" and not args.get("pageToken"):
                data["nextPageToken"] = "page-two"
            response = result(data)
            response["content"].append({"type": "text", "text": "Calendar notice"})
            return response

        self.reply = reply
        content, artifact = await calendar_tools._list_events("2027-01-04T00:00:00", "2027-01-11T00:00:00")
        self.assertEqual(artifact, {})
        pages = json.loads(content)["data"]["pages"]
        self.assertEqual(len(pages), 3)
        self.assertEqual([call["arguments"]["calendarId"] for call in self.calls], ["work", "work", "personal"])
        self.assertEqual(self.calls[1]["arguments"]["pageToken"], "page-two")
        self.assertEqual(self.calls[0]["arguments"]["timeZone"], "Asia/Ho_Chi_Minh")

    async def test_event_preview_reminders_and_single_approved_write(self):
        self.reply = lambda *args: result({"event": {"htmlLink": "https://calendar.google.com/calendar/event?eid=fixture"}})
        _, artifact = await calendar_tools._prepare_event("English", "2027-01-05T08:00:00", "2027-01-05T10:00:00",
                                                          reminder_minutes=15)
        self.assertEqual(self.calls, [])
        row = self.db.plugin_actions.find_one({"_id": ObjectId(artifact["plugin_action"])})
        self.assertEqual(row["arguments"]["overrideReminders"], [{"method": "popup", "minutes": 15}])
        self.assertFalse(row["arguments"]["useDefaultReminders"])
        self.assertEqual(row["arguments"]["calendarId"], "work")
        self.assertEqual(row["schema_hash"], actions.fingerprint(self.schema))
        one, two = await asyncio.gather(actions.decide(self.user, "google_calendar", artifact["plugin_action"], True),
                                       actions.decide(self.user, "google_calendar", artifact["plugin_action"], True))
        self.assertEqual(one["status"], "completed")
        self.assertIn(two["status"], {"running", "completed"})
        self.assertEqual(len(self.calls), 1)
        self.assertIn("calendar.google.com", one["result"])
        _, default = await calendar_tools._prepare_event("English", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        default_row = self.db.plugin_actions.find_one({"_id": ObjectId(default["plugin_action"])})
        self.assertTrue(default_row["arguments"]["useDefaultReminders"])
        self.assertNotIn("overrideReminders", default_row["arguments"])

    async def test_google_approval_preserves_arguments_and_never_exposes_request_state(self):
        self.reply = lambda *args: approval() if len(self.calls) == 1 else result({"htmlLink": "https://calendar.google.com/event?eid=ok"})
        _, artifact = await calendar_tools._prepare_event("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        action_id = artifact["plugin_action"]
        first = await actions.decide(self.user, "google_calendar", action_id, True)
        self.assertEqual(first["status"], "awaiting_google")
        self.assertNotIn("opaque-provider-state", repr(first))
        row = self.db.plugin_actions.find_one({"_id": ObjectId(action_id)})
        self.assertNotIn("opaque-provider-state", repr(row))
        with self.assertRaises(PluginError):
            await actions.decide(self.user, "google_calendar", action_id, choice="ALLOW_EVERYTHING")
        second = await actions.decide(self.user, "google_calendar", action_id, choice="ALLOW_ONCE")
        self.assertEqual(second["status"], "completed")
        self.assertEqual(self.calls[0]["arguments"], self.calls[1]["arguments"])
        self.assertEqual(self.calls[1]["requestState"], "opaque-provider-state")
        self.assertEqual(self.calls[1]["inputResponses"]["approval_choice"]["content"], {"approval_choice": "ALLOW_ONCE"})

    async def test_transport_failure_after_write_requires_review_without_retry(self):
        def fail(*args):
            raise httpx2.ReadTimeout("provider-private-detail")

        self.reply = fail
        _, artifact = await calendar_tools._prepare_event("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        action_id = artifact["plugin_action"]
        first = await actions.decide(self.user, "google_calendar", action_id, True)
        self.assertEqual(first["status"], "needs_review")
        self.assertNotIn("provider-private-detail", repr(first))
        second = await actions.decide(self.user, "google_calendar", action_id, True)
        self.assertEqual(second["status"], "needs_review")
        self.assertEqual(len(self.calls), 1)

    async def test_invalid_time_reminders_other_account_and_disconnect_are_blocked(self):
        for title, start, end, minutes in (("", "2027-01-05T08:00:00", "2027-01-05T10:00:00", None),
                                         ("Meeting", "2027-01-05T10:00:00", "2027-01-05T08:00:00", None),
                                         ("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00", -1)):
            with self.assertRaises(PluginError):
                await calendar_tools._prepare_event(title, start, end, reminder_minutes=minutes)
        self.assertEqual(self.calls, [])
        _, artifact = await calendar_tools._prepare_event("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        with self.assertRaises(PluginError):
            await actions.decide(self.other, "google_calendar", artifact["plugin_action"], True)
        self.db.plugin_connections.delete_many({})
        with self.assertRaises(PluginError):
            await actions.decide(self.user, "google_calendar", artifact["plugin_action"], True)

    async def test_read_approval_keeps_previous_pages_and_continues_remaining_calendars(self):
        def reply(name, args):
            if len(self.calls) == 2:
                return approval()
            data = {"events": [{"summary": args["calendarId"]}]}
            if args["calendarId"] == "work" and not args.get("pageToken"):
                data["nextPageToken"] = "page-two"
            return result(data)

        self.reply = reply
        _, artifact = await calendar_tools._list_events("2027-01-04T00:00:00", "2027-01-11T00:00:00")
        completed = await actions.decide(self.user, "google_calendar", artifact["plugin_action"], choice="ALLOW_ONCE")
        self.assertEqual(completed["status"], "completed")
        row = self.db.plugin_actions.find_one({"_id": ObjectId(artifact["plugin_action"])})
        data = json.loads(row["tool_result"])["data"]
        self.assertEqual([page["request"]["calendarId"] for page in data["pages"]], ["work", "work", "personal"])
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[1]["arguments"], self.calls[2]["arguments"])

    async def test_two_users_in_shared_chat_use_their_own_tokens_and_settings(self):
        project = str(ObjectId())
        self.conv["project_id"] = project
        self.enterContext(patch.object(actions, "get_membership", return_value={"role": "viewer"}))
        other = store.connection(self.user, "google_calendar")
        other.pop("_id")
        other.update(user_id=ObjectId(self.other), connection_version="v2", settings={
            "calendar_ids": ["bob-calendar"], "time_zone": "Europe/Paris"},
            **credentials.token_fields({"access_token": "access-B", "expires_in": 3600}))
        self.db.plugin_connections.insert_one(other)

        async def read_as(user_id):
            reset = actions.current_runtimes.set(actions.load_runtimes(user_id, "chat", project))
            try:
                await calendar_tools._list_events("2027-01-04T00:00:00", "2027-01-11T00:00:00")
            finally:
                actions.current_runtimes.reset(reset)

        await asyncio.gather(read_as(self.user), read_as(self.other))
        requests = {(token, call["arguments"]["calendarId"], call["arguments"]["timeZone"])
                    for token, call in zip(self.tokens_seen, self.calls)}
        self.assertEqual(requests, {("Bearer access-A", "work", "Asia/Ho_Chi_Minh"),
                                    ("Bearer access-A", "personal", "Asia/Ho_Chi_Minh"),
                                    ("Bearer access-B", "bob-calendar", "Europe/Paris")})

    async def test_deny_expired_and_changed_connection_never_create_event(self):
        self.reply = lambda *args: approval() if len(self.calls) == 1 else {
            "resultType": "complete", "content": [], "isError": True}
        _, artifact = await calendar_tools._prepare_event("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        action_id = artifact["plugin_action"]
        await actions.decide(self.user, "google_calendar", action_id, True)
        denied = await actions.decide(self.user, "google_calendar", action_id, choice="DENY_ONCE")
        self.assertEqual(denied["status"], "cancelled")
        self.assertEqual(len(self.calls), 2)
        _, artifact = await calendar_tools._prepare_event("Meeting", "2027-01-05T08:00:00", "2027-01-05T10:00:00")
        self.db.plugin_actions.update_one({"_id": ObjectId(artifact["plugin_action"])},
            {"$set": {"expires_at": store.now() - timedelta(seconds=1)}})
        with self.assertRaises(PluginError):
            await actions.decide(self.user, "google_calendar", artifact["plugin_action"], True)
        self.db.plugin_connections.update_one({}, {"$set": {"connection_version": "reconnected"}})
        with self.assertRaises(PluginError):
            await actions.decide(self.user, "google_calendar", action_id, True)
        self.assertEqual(len(self.calls), 2)

    def test_calendar_settings_are_checked_against_current_account_and_time_zone(self):
        self.enterContext(patch.object(api, "get_current_user", return_value={"id": self.user}))
        def calendars(*args):
            response = result({"calendars": [{"id": "work", "summary": "Work"}]})
            response["content"].append({"type": "text", "text": "Calendar notice"})
            return response

        self.reply = calendars
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/plugins/google_calendar/calendars").json()["calendars"][0]["id"], "work")
            body = {"calendar_ids": ["work"], "write_calendar_id": "work", "time_zone": "Asia/Ho_Chi_Minh"}
            self.assertEqual(client.put("/api/plugins/google_calendar/settings", json=body).status_code, 200)
            self.assertEqual(client.put("/api/plugins/google_calendar/settings", json={**body, "calendar_ids": ["unknown"]}).status_code, 400)
            self.assertEqual(client.put("/api/plugins/google_calendar/settings", json={**body, "time_zone": "invalid/zone"}).status_code, 400)
            with patch.object(api, "get_current_user", return_value={"id": self.other}):
                self.assertEqual(client.put("/api/plugins/google_calendar/settings", json=body).status_code, 400)
        self.assertIsNone(store.connection(self.other, "google_calendar"))

    def test_two_local_tools_only_and_both_plugins_can_be_registered_without_prompt_recipe(self):
        from agent_tools.registry import get_plugin_tools
        tools = get_plugin_tools(["google_calendar", "notion"])
        names = [tool.name for tool in tools]
        self.assertEqual(len(names), 6)
        self.assertIn("list_google_calendar_events", names)
        self.assertIn("prepare_google_calendar_event", names)
        self.assertNotIn("create_event", names)
        self.assertNotIn("find_google_calendar_free_time", names)
        self.assertNotIn("user_id", repr(tools[-1].args))

    def test_oauth_state_account_binding_scope_and_refresh(self):
        tokens = {"access_token": "initial", "refresh_token": "initial-refresh", "expires_in": 0,
                  "scope": " ".join(auth.SCOPES)}
        params = parse_qs(urlsplit(oauth.begin(self.provider, self.user)).query)
        self.assertEqual(params["access_type"], ["offline"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        with patch.object(oauth, "request", side_effect=[tokens, {"sub": "google-user", "email": "alice@example.test"}]) as exchange:
            with self.assertRaises(PluginError):
                oauth.finish(self.provider, self.other, params["state"][0], "code")
            oauth.finish(self.provider, self.user, params["state"][0], "code")
            self.assertIn("code_verifier", exchange.call_args_list[0].kwargs["data"])
            self.assertEqual(exchange.call_args_list[0].kwargs["data"]["client_secret"], "client-secret")
            with self.assertRaises(PluginError):
                oauth.finish(self.provider, self.user, params["state"][0], "code")
        conn = store.connection(self.user, "google_calendar")
        self.assertNotIn("initial-refresh", repr(conn))
        with patch.object(oauth, "request", return_value={"access_token": "renewed", "expires_in": 3600}):
            self.assertEqual(oauth.access_token(self.provider, conn), "renewed")
        fresh = store.connection(self.user, "google_calendar")
        self.assertEqual(credentials.open_secret(fresh["encrypted_credentials"])["refresh_token"], "initial-refresh")

    def test_google_oauth_rejects_missing_permissions_and_resets_settings_for_another_account(self):
        params = parse_qs(urlsplit(oauth.begin(self.provider, self.user)).query)
        with patch.object(oauth, "request", return_value={"access_token": "limited", "scope": "openid email"}) as exchange:
            with self.assertRaises(PluginError):
                oauth.finish(self.provider, self.user, params["state"][0], "code")
            self.assertEqual(exchange.call_count, 1)
        self.assertEqual(store.connection(self.user, "google_calendar")["connection_version"], "v1")
        params = parse_qs(urlsplit(oauth.begin(self.provider, self.user)).query)
        tokens = {"access_token": "different", "refresh_token": "different-refresh", "scope": " ".join(auth.SCOPES)}
        with patch.object(oauth, "request", side_effect=[tokens, {"sub": "another-google-account", "email": "new@example.test"}]):
            oauth.finish(self.provider, self.user, params["state"][0], "code")
        self.assertEqual(store.connection(self.user, "google_calendar")["settings"], {})

    def test_actual_graph_continues_approved_read_without_faking_user_message(self):
        self.reply = lambda *args: approval() if len(self.calls) == 1 else result({"events": [{"summary": "English class"}]})
        test = self

        class Planner:
            calls = 0

            def bind_tools(self, tools):
                return self

            def invoke(self, messages, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return AIMessage(content="", tool_calls=[{"id": "calendar-read", "name": "list_google_calendar_events", "args": {
                        "start_time": "2027-01-04T00:00:00", "end_time": "2027-01-11T00:00:00", "calendar_ids": ["work"]}}])
                if self.calls == 2:
                    return AIMessage(content="Please approve access in Plugins.")
                test.assertIn("English class", str(messages))
                return AIMessage(content="Next week: English class.")

        with patch.object(agent, "create_openai_model", return_value=Planner()), patch.object(agent, "get_client", return_value=None), \
                patch.object(agent, "MongoDBSaver", side_effect=lambda **kwargs: InMemorySaver()):
            graph = agent.build_agent("gpt-6-luna", ("google_calendar",))
        for name, value in (("get_conversation", self.conv), ("_can_access_conversation", True),
                            ("create_or_update_conversation", None), ("save_chat_message", None)):
            self.enterContext(patch.object(chat, name, return_value=value))
        self.enterContext(patch.object(chat, "get_current_user", return_value={"id": self.user}))
        self.enterContext(patch.object(chat, "get_agent", return_value=graph))
        self.enterContext(patch.object(api, "get_current_user", return_value={"id": self.user}))
        with TestClient(app) as client:
            response = client.post("/api/chat/stream", json={"thread_id": "chat", "message": "What is on next week?"})
            self.assertIn('"plugin_event"', response.text)
            row = self.db.plugin_actions.find_one({})
            self.assertIsNotNone(row.get("continuation"))
            approved = client.post(f'/api/plugins/google_calendar/actions/{row["_id"]}/decision', json={"choice": "ALLOW_ONCE"})
            self.assertEqual(approved.json()["status"], "completed")
            continued = client.post(f'/api/chat/plugin-actions/{row["_id"]}/resume')
            self.assertIn("Next week: English class.", continued.text)
            self.assertEqual(client.post(f'/api/chat/plugin-actions/{row["_id"]}/resume').status_code, 400)
        messages = graph.get_state({"configurable": {"thread_id": "chat"}}).values["messages"]
        self.assertEqual(sum(isinstance(message, HumanMessage) for message in messages), 1)
        self.assertEqual(len(self.calls), 2)
