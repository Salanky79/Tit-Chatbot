"""Shared OAuth with offline HTTP, legacy state records and scoped disconnects."""
import hashlib
import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import mongomock
from bson import ObjectId
from cryptography.fernet import Fernet

from plugins.errors import GrantExpired, PluginError
from services.integrations import plugin_auth as oauth, plugin_credentials as credentials
from services.integrations.providers import get_provider
from storage import plugins as store


class PluginAuthTests(unittest.TestCase):
    def setUp(self):
        self.db = mongomock.MongoClient(tz_aware=True).plugin_auth
        self.enterContext(patch.object(store, "get_collection", side_effect=self.db.__getitem__))
        store.ensure_indexes()
        self.alice, self.bob = str(ObjectId()), str(ObjectId())
        self.enterContext(patch.dict(os.environ, {
            "PLUGIN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            "NOTION_MCP_REDIRECT_URI": "http://localhost:8080/api/plugins/notion/callback",
            "GOOGLE_CALENDAR_CLIENT_ID": "google-client", "GOOGLE_CALENDAR_CLIENT_SECRET": "google-secret",
            "GOOGLE_CALENDAR_REDIRECT_URI": "http://localhost:8080/api/plugins/google_calendar/callback",
        }))
        self.tokens = {"access_token": "fixture-access", "refresh_token": "fixture-refresh", "expires_in": 3600,
                       "workspace_name": "Fixture workspace", "scope": " ".join(get_provider("google_calendar").auth.SCOPES)}
        self.identity = {"sub": "google-account", "email": "fixture@example.test"}
        self.requests = []
        self.overrides = {}
        self.transport = self.enterContext(patch.object(oauth.httpx, "request", side_effect=self.respond))

    def respond(self, method, url, **options):
        self.requests.append((method, url, options))
        self.assertEqual(options["timeout"], 15)
        if url in self.overrides:
            status, data = self.overrides[url]
        elif url.endswith("/.well-known/oauth-protected-resource/mcp"):
            status, data = 200, {"resource": "https://mcp.notion.com/mcp", "authorization_servers": ["https://mcp.notion.com"]}
        elif url.endswith("/.well-known/oauth-authorization-server"):
            status, data = 200, {"issuer": "https://mcp.notion.com", "code_challenge_methods_supported": ["S256"],
                "registration_endpoint": "https://mcp.notion.com/register", "authorization_endpoint": "https://mcp.notion.com/authorize",
                "token_endpoint": "https://mcp.notion.com/token", "revocation_endpoint": "https://mcp.notion.com/revoke"}
        elif url == "https://mcp.notion.com/register":
            status, data = 200, {"client_id": "notion-client"}
        elif url in {"https://mcp.notion.com/token", "https://oauth2.googleapis.com/token"}:
            status, data = 200, self.tokens
        elif url == "https://openidconnect.googleapis.com/v1/userinfo":
            self.assertEqual(options["headers"]["Authorization"], "Bearer " + self.tokens["access_token"])
            status, data = 200, self.identity
        elif url in {"https://mcp.notion.com/revoke", "https://oauth2.googleapis.com/revoke"}:
            status, data = 200, None
        else:
            raise AssertionError((method, url))
        request = httpx.Request(method, url)
        return httpx.Response(status, request=request, **({"json": data} if data is not None else {}))

    def connect(self, plugin_id, user_id=None):
        provider = get_provider(plugin_id)
        user_id = user_id or self.alice
        params = parse_qs(urlsplit(oauth.begin(provider, user_id)).query)
        issuer = "https://mcp.notion.com" if plugin_id == "notion" else ""
        oauth.finish(provider, user_id, params["state"][0], "fixture-code", issuer)
        return store.connection(user_id, plugin_id)

    def test_configuration_validates_both_callback_paths_and_required_credentials(self):
        for plugin_id in ("notion", "google_calendar"):
            provider = get_provider(plugin_id)
            variable = provider.auth.ENV["redirect_uri"]
            path = f"/api/plugins/{plugin_id}/callback"
            for base in ("http://localhost:8080", "http://127.0.0.1:8080", "https://tit.example"):
                with self.subTest(plugin=plugin_id, base=base), patch.dict(os.environ, {variable: base + path}):
                    self.assertEqual(oauth.configuration(provider)["redirect_uri"], base + path)
            for url in ("http://tit.example" + path, "https://tit.example/wrong", "https://tit.example" + path + "?x=1",
                        "https://tit.example" + path + "#x", "https://user@tit.example" + path, ""):
                with self.subTest(plugin=plugin_id, url=url), patch.dict(os.environ, {variable: url}), self.assertRaises(PluginError):
                    oauth.configuration(provider)
        with patch.dict(os.environ, {"GOOGLE_CALENDAR_CLIENT_SECRET": ""}), self.assertRaises(PluginError):
            oauth.configuration(get_provider("google_calendar"))
        self.assertEqual(self.requests, [])

    def test_states_are_bound_to_each_user_and_provider_and_only_consumed_once(self):
        states = {}
        for plugin_id in ("notion", "google_calendar"):
            for user_id in (self.alice, self.bob):
                params = parse_qs(urlsplit(oauth.begin(get_provider(plugin_id), user_id)).query)
                states[plugin_id, user_id] = params["state"][0]
        for plugin_id, other_plugin in (("notion", "google_calendar"), ("google_calendar", "notion")):
            state = states[plugin_id, self.alice]
            for provider, user in ((get_provider(plugin_id), self.bob), (get_provider(other_plugin), self.alice)):
                with self.assertRaises(PluginError):
                    oauth.finish(provider, user, state, "code", "https://mcp.notion.com")
        self.assertEqual(self.db.plugin_oauth_states.count_documents({}), 4)
        for (plugin_id, user_id), state in states.items():
            issuer = "https://mcp.notion.com" if plugin_id == "notion" else ""
            oauth.finish(get_provider(plugin_id), user_id, state, "code", issuer)
            with self.assertRaises(PluginError):
                oauth.finish(get_provider(plugin_id), user_id, state, "code", issuer)
        self.assertEqual(self.db.plugin_connections.count_documents({}), 4)
        self.assertEqual(self.db.plugin_oauth_clients.count_documents({}), 1)
        self.assertEqual(self.db.plugin_oauth_states.count_documents({}), 0)

    def test_legacy_pending_states_complete_without_migration(self):
        for plugin_id in ("notion", "google_calendar"):
            provider = get_provider(plugin_id)
            self.connect(plugin_id)
            state = "legacy-state-" + plugin_id
            pending = {"_id": hashlib.sha256(state.encode()).hexdigest(), **store.user_key(self.alice, plugin_id),
                       "verifier": credentials.seal("legacy-verifier"), "expires_at": store.now() + timedelta(minutes=10)}
            if plugin_id == "notion":
                pending["client"] = self.db.plugin_oauth_clients.find_one({})["_id"]
            self.db.plugin_oauth_states.insert_one(pending)
            oauth.finish(provider, self.alice, state, "legacy-code", "https://mcp.notion.com" if plugin_id == "notion" else "")
            token_call = next(options for _, url, options in reversed(self.requests) if url.endswith("/token"))
            self.assertEqual(token_call["data"]["code_verifier"], "legacy-verifier")
            self.assertEqual(token_call["data"].get("client_secret"), "google-secret" if plugin_id == "google_calendar" else None)

    def test_expired_states_and_wrong_issuers_never_exchange_code(self):
        for plugin_id in ("notion", "google_calendar"):
            provider = get_provider(plugin_id)
            for expired in (True, False):
                state = parse_qs(urlsplit(oauth.begin(provider, self.alice)).query)["state"][0]
                if expired:
                    self.db.plugin_oauth_states.update_one({"_id": hashlib.sha256(state.encode()).hexdigest()},
                        {"$set": {"expires_at": store.now() - timedelta(seconds=1)}})
                before = len(self.requests)
                with self.assertRaises(PluginError):
                    oauth.finish(provider, self.alice, state, "code", "https://other.example")
                self.assertEqual(len(self.requests), before)

    def test_google_reconnect_preserves_refresh_and_settings_only_for_same_account(self):
        provider = get_provider("google_calendar")
        first = self.connect(provider.id)
        self.db.plugin_connections.update_one({"_id": first["_id"]}, {"$set": {"settings": {"calendar_ids": ["work"]}}})
        self.tokens.pop("refresh_token")
        second = self.connect(provider.id)
        self.assertEqual(second["settings"], {"calendar_ids": ["work"]})
        self.assertEqual(credentials.open_secret(second["encrypted_credentials"])["refresh_token"], "fixture-refresh")
        self.assertNotEqual(first["connection_version"], second["connection_version"])
        self.identity = {"sub": "another-account", "email": "another@example.test"}
        third = self.connect(provider.id)
        self.assertEqual(third["settings"], {})
        self.assertIsNone(credentials.open_secret(third["encrypted_credentials"])["refresh_token"])

    def test_stored_notion_client_and_tokens_work_without_re_registering(self):
        conn = self.connect("notion")
        self.db.plugin_connections.update_one({"_id": conn["_id"]}, {"$set": {"token_expires_at": store.now()}})
        conn = store.connection(self.alice, "notion")
        self.tokens = {"access_token": "refreshed", "expires_in": 3600}
        self.requests.clear()
        with patch.dict(os.environ, {"NOTION_MCP_REDIRECT_URI": ""}):
            self.assertEqual(oauth.access_token(get_provider("notion"), conn), "refreshed")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0][2]["data"]["resource"], "https://mcp.notion.com/mcp")
        fresh = store.connection(self.alice, "notion")
        self.assertEqual(credentials.open_secret(fresh["encrypted_credentials"])["refresh_token"], "fixture-refresh")

    def test_disconnect_cancels_both_waiting_states_for_only_the_removed_connection(self):
        for plugin_id, other_plugin in (("notion", "google_calendar"), ("google_calendar", "notion")):
            with self.subTest(plugin=plugin_id):
                conn = self.connect(plugin_id)
                bob = self.connect(plugin_id, self.bob)
                other = self.connect(other_plugin)
                rows = []
                for user_id, plugin, connection_id, status in (
                    (self.alice, plugin_id, conn["_id"], "pending"),
                    (self.alice, plugin_id, conn["_id"], "awaiting_google"),
                    (self.alice, plugin_id, conn["_id"], "running"),
                    (self.alice, plugin_id, conn["_id"], "completed"),
                    (self.alice, plugin_id, ObjectId(), "pending"),
                    (self.bob, plugin_id, bob["_id"], "awaiting_google"),
                    (self.alice, other_plugin, other["_id"], "pending"),
                ):
                    row = {**store.user_key(user_id, plugin), "connection_id": connection_id, "status": status}
                    row["_id"] = self.db.plugin_actions.insert_one(row).inserted_id
                    rows.append(row)
                self.assertTrue(oauth.disconnect(get_provider(plugin_id), self.alice))
                for index, row in enumerate(rows):
                    self.assertEqual(self.db.plugin_actions.find_one({"_id": row["_id"]})["status"],
                                     "cancelled" if index < 2 else row["status"])
                self.assertIsNone(store.connection(self.alice, plugin_id))
                self.assertIsNotNone(store.connection(self.bob, plugin_id))
                self.assertIsNotNone(store.connection(self.alice, other_plugin))

    def test_revoke_failure_keeps_local_disconnect_and_does_not_retry(self):
        for plugin_id, endpoint in (("notion", "https://mcp.notion.com/revoke"),
                                    ("google_calendar", "https://oauth2.googleapis.com/revoke")):
            conn = self.connect(plugin_id)
            self.db.plugin_actions.insert_one({**store.user_key(self.alice, plugin_id),
                "connection_id": conn["_id"], "status": "awaiting_google"})
            self.overrides[endpoint] = (503, {"error": "provider detail"})
            before = len(self.requests)
            self.assertFalse(oauth.disconnect(get_provider(plugin_id), self.alice))
            self.assertEqual(len(self.requests) - before, 1)
            self.assertIsNone(store.connection(self.alice, plugin_id))
            self.assertEqual(self.db.plugin_actions.find_one({"connection_id": conn["_id"]})["status"], "cancelled")
            self.assertTrue(oauth.disconnect(get_provider(plugin_id), self.alice))
            self.assertEqual(len(self.requests) - before, 1)

    def test_http_endpoint_checks_and_failures_remain_provider_scoped(self):
        for plugin_id, good, wrong in (("notion", "https://mcp.notion.com/token", "https://oauth2.googleapis.com/token"),
                                       ("google_calendar", "https://oauth2.googleapis.com/token", "https://mcp.notion.com/token")):
            provider = get_provider(plugin_id)
            before = len(self.requests)
            with self.assertRaises(PluginError):
                oauth.request(provider, "POST", wrong)
            self.assertEqual(len(self.requests), before)
            self.overrides[good] = (400, {"error": "invalid_grant"})
            with self.assertRaises(GrantExpired):
                oauth.request(provider, "POST", good)
            with patch.object(oauth.httpx, "request", side_effect=httpx.ReadTimeout("private-token")) as remote:
                with self.assertRaises(PluginError) as caught:
                    oauth.request(provider, "POST", good)
                self.assertNotIn("private-token", str(caught.exception))
                remote.assert_called_once()

    def test_api_connect_callback_catalog_and_disconnect_use_the_shared_flow(self):
        from fastapi.testclient import TestClient
        from api import plugins as api
        from app import app

        with patch.object(api, "get_current_user", return_value={"id": self.alice}), TestClient(app) as client:
            for plugin_id in ("notion", "google_calendar"):
                connected = client.post(f"/api/plugins/{plugin_id}/connect")
                self.assertEqual(connected.status_code, 200)
                state = parse_qs(urlsplit(connected.json()["url"]).query)["state"][0]
                params = {"state": state, "code": "api-code"}
                if plugin_id == "notion":
                    params["iss"] = "https://mcp.notion.com"
                callback = client.get(f"/api/plugins/{plugin_id}/callback", params=params, follow_redirects=False)
                self.assertEqual(callback.status_code, 303)
                self.assertEqual(callback.headers["location"], f"/?plugin={plugin_id}&connection=connected")
            catalog = client.get("/api/plugins").json()
            self.assertEqual({item["status"] for item in catalog["plugins"]}, {"connected"})
            self.assertNotIn("fixture-access", repr(catalog))
            self.assertNotIn("encrypted_credentials", repr(catalog))
            for plugin_id in ("notion", "google_calendar"):
                response = client.delete(f"/api/plugins/{plugin_id}/connection")
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["revoked"])
        self.assertEqual(self.db.plugin_connections.count_documents({}), 0)
