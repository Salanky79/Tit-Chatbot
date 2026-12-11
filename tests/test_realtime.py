"""Socket identity, session lifecycle, and real Socket.IO protocol delivery."""

import asyncio
import json
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import socketio
from fastapi import FastAPI
from fastapi.testclient import TestClient

import config as cfg
from services.notifications import project_events, realtime


class RealtimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hub = realtime.RealtimeHub()
        self.sessions = {
            "a": {"user_id": "a", "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "b": {"user_id": "b", "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "b-other": {"user_id": "b", "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)},
        }
        self.session_lookup = self.enterContext(patch.object(realtime, "get_session", side_effect=self.sessions.get))
        self.enterContext(patch.object(realtime, "get_user_by_id", side_effect=lambda uid: {"id": uid, "is_active": True}))
        self.hub.sio.enter_room = AsyncMock()
        self.hub.sio.emit = AsyncMock()
        self.hub.sio.disconnect = AsyncMock()

    async def asyncTearDown(self):
        await self.hub.shutdown()

    async def connect(self, sid, token, auth=None):
        return await self.hub.connect(sid, {"HTTP_COOKIE": f"{cfg.SESSION_COOKIE}={token}"}, auth)

    async def test_cookie_identity_ignores_client_user_and_room_claims(self):
        self.assertFalse(await self.hub.connect("anonymous", {}, {"user_id": "b", "room": "user:b"}))
        self.assertFalse(await self.connect("bad", "missing"))
        self.assertTrue(await self.connect("sid-a", "a", {"user_id": "b", "room": "user:b"}))
        self.hub.sio.enter_room.assert_awaited_once_with("sid-a", "user:a")
        self.assertEqual(self.hub.connections["sid-a"].user_id, "a")

    async def test_expired_and_disabled_accounts_are_rejected(self):
        self.sessions["b"]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertFalse(await self.connect("expired", "b"))
        with patch.object(realtime, "get_user_by_id", return_value={"id": "a", "is_active": False}):
            self.assertFalse(await self.connect("disabled", "a"))

    async def test_room_delivery_covers_tabs_and_removes_revoked_sessions_first(self):
        await self.connect("a-tab", "a")
        await self.connect("b-tab", "b")
        await self.connect("b-phone", "b-other")
        del self.sessions["b"]
        await self.hub.emit_to_users("project_invitation_changed", {"project_id": "p"}, ["b", "b"])
        self.assertNotIn("b-tab", self.hub.connections)
        self.assertIn("a-tab", self.hub.connections)
        self.assertIn("b-phone", self.hub.connections)
        self.hub.sio.emit.assert_any_await("session_expired", {}, to="b-tab")
        self.hub.sio.emit.assert_any_await("project_invitation_changed", {"project_id": "p"}, to="user:b")
        self.assertEqual(self.hub.sio.emit.await_count, 2)

    async def test_logout_revokes_only_one_session_and_lock_revokes_all_user_sessions(self):
        await self.connect("b-tab-1", "b")
        await self.connect("b-tab-2", "b")
        await self.connect("b-phone", "b-other")
        await self.hub.revoke_session("b")
        self.assertEqual(set(self.hub.connections), {"b-phone"})
        await self.hub.revoke_user("b")
        self.assertEqual(self.hub.connections, {})

    async def test_expiry_deadline_disconnects_without_database_polling(self):
        self.sessions["a"]["expires_at"] = datetime.now(timezone.utc) + timedelta(milliseconds=50)
        await self.connect("a-tab", "a")
        await asyncio.sleep(.1)
        self.assertNotIn("a-tab", self.hub.connections)
        self.hub.sio.emit.assert_awaited_once_with("session_expired", {}, to="a-tab")
        self.assertEqual(self.session_lookup.call_count, 1)

    async def test_revoke_cleans_identity_even_when_transport_fails(self):
        await self.connect("a-tab", "a")
        await self.hub.sio.manager.enter_room("a-tab", "/", "user:a", eio_sid="engine-a")
        self.hub.sio.emit.side_effect = RuntimeError("closed")
        self.hub.sio.disconnect.side_effect = RuntimeError("closed")
        with patch.object(realtime.logger, "warning"):
            await self.hub.revoke_session("a")
        self.assertEqual(self.hub.connections, {})
        self.assertNotIn("user:a", self.hub.sio.manager.rooms.get("/", {}))


class SocketProtocolTests(unittest.TestCase):
    """Test actual Engine.IO/WebSocket and Socket.IO frames through ASGI."""

    def setUp(self):
        from api import projects as api
        from tests.test_projects import ProjectInvitationTests

        self.api = api
        self.fixture = ProjectInvitationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.hub = realtime.RealtimeHub()
        self.sessions = {
            "owner": {"user_id": str(self.fixture.owner), "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "recipient": {"user_id": str(self.fixture.recipient), "expires_at": datetime.now(timezone.utc) + timedelta(minutes=5)},
        }
        self.stack = self.enterContext(ExitStack())
        self.lookup = self.stack.enter_context(patch.object(realtime, "get_session", side_effect=self.sessions.get))
        self.stack.enter_context(patch.object(realtime, "get_user_by_id", side_effect=lambda uid: {"id": uid, "is_active": True}))
        self.stack.enter_context(patch.object(project_events, "hub", self.hub))
        self.stack.enter_context(patch.object(api, "get_current_user", side_effect=lambda request: self.user(request.cookies.get(cfg.SESSION_COOKIE))))
        self.stack.enter_context(patch.object(api, "send_project_invitation"))
        app = FastAPI()
        app.mount(cfg.SOCKET_IO_PATH, socketio.ASGIApp(self.hub.sio, socketio_path=None))
        app.include_router(api.router, prefix="/api")
        app.router.add_event_handler("shutdown", self.hub.shutdown)
        self.client = self.stack.enter_context(TestClient(app))

    def user(self, token):
        session = self.sessions.get(token)
        return {"id": session["user_id"]} if session else None

    def open_socket(self, token):
        ws = self.stack.enter_context(self.client.websocket_connect(
            "/socket.io/?EIO=4&transport=websocket", headers={"Cookie": f"{cfg.SESSION_COOKIE}={token}", "Upgrade": "websocket"}
        ))
        self.assertTrue(ws.receive_text().startswith("0"))
        ws.send_text("40")
        self.assertTrue(ws.receive_text().startswith("40"))
        return ws

    def event(self, ws):
        packet = ws.receive_text()
        self.assertTrue(packet.startswith("42"), packet)
        return json.loads(packet[2:])

    def test_invite_and_accept_reach_owner_and_two_recipient_tabs(self):
        owner = self.open_socket("owner")
        tab1 = self.open_socket("recipient")
        tab2 = self.open_socket("recipient")
        response = self.client.post(f"/api/projects/{self.fixture.project}/members",
            json={"identifier": "recipient", "role": "editor"},
            headers={"Cookie": f"{cfg.SESSION_COOKIE}=owner"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.event(owner)[0], "projects_changed")
        for tab in (tab1, tab2):
            name, data = self.event(tab)
            self.assertEqual(name, "project_invitation_changed")
            self.assertEqual(data["project_id"], str(self.fixture.project))
            self.assertNotIn("token", json.dumps(data))
        invitation_id = response.json()["invitation"]["_id"]
        response = self.client.post(f"/api/projects/invitations/{invitation_id}/accept",
            headers={"Cookie": f"{cfg.SESSION_COOKIE}=recipient"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.event(owner)[0], "projects_changed")
        for tab in (tab1, tab2):
            self.assertEqual({self.event(tab)[0], self.event(tab)[0]}, {"projects_changed", "project_invitation_changed"})
        self.assertEqual(self.fixture.db["project_members"].rows[0]["status"], "accepted")

    def test_reconnect_can_fetch_invitation_created_while_offline(self):
        self.fixture.invite()
        self.open_socket("recipient")
        response = self.client.get("/api/projects/invitations", headers={"Cookie": f"{cfg.SESSION_COOKIE}=recipient"})
        self.assertEqual(len(response.json()["invitations"]), 1)
        before = self.lookup.call_count
        time.sleep(2.1)
        self.assertEqual(self.lookup.call_count, before, "Idle socket must not poll session or Project state")

    def test_unauthenticated_namespace_and_wrong_origin_are_rejected(self):
        ws = self.stack.enter_context(self.client.websocket_connect("/socket.io/?EIO=4&transport=websocket", headers={"Upgrade": "websocket"}))
        self.assertTrue(ws.receive_text().startswith("0"))
        ws.send_text('40{"user_id":"recipient","room":"user:recipient"}')
        self.assertTrue(ws.receive_text().startswith("44"))
        self.assertEqual(self.hub.connections, {})
        response = self.client.get("/socket.io/?EIO=4&transport=polling", headers={"Origin": "https://other.example"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
