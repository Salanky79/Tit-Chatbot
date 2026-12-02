"""Notion hosted MCP OAuth. The public client registration is shared; grants are personal."""
import base64
import hashlib
import json
import os
import secrets
from datetime import timedelta, timezone
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config import N_
from plugins.notion import ORIGIN, SERVER, PluginError
from storage import plugins as store
from storage.mongo_client import get_collection


def configuration():
    """Đọc và kiểm tra NOTION_MCP_REDIRECT_URI cùng khóa mã hóa PLUGIN_ENCRYPTION_KEY (Fernet).
    Được gọi ở: _seal(), _open(), begin() trong file này và api/plugins.py:catalog()."""
    redirect = os.getenv("NOTION_MCP_REDIRECT_URI", "")
    parts = urlsplit(redirect)
    local = parts.hostname in {"localhost", "127.0.0.1"} and parts.scheme == "http"
    if (not parts.hostname or not (local or parts.scheme == "https")
            or parts.path != "/api/plugins/notion/callback" or parts.query or parts.fragment or parts.username):
        raise PluginError(N_("Configure NOTION_MCP_REDIRECT_URI on the Tit server."))
    try:
        key = Fernet(os.environ["PLUGIN_ENCRYPTION_KEY"].encode())
    except (KeyError, ValueError):
        raise PluginError(N_("Configure a valid PLUGIN_ENCRYPTION_KEY on the Tit server.")) from None
    return redirect, key


def _seal(data):
    """Chuyển dữ liệu thành JSON và mã hóa bằng Fernet trước khi lưu MongoDB.
    Được gọi ở: begin() (mã hóa PKCE verifier) và _credentials() (mã hóa token) trong file này."""
    return configuration()[1].encrypt(json.dumps(data).encode()).decode()


def _open(value):
    """Giải mã chuỗi Fernet từ MongoDB thành object Python; báo PluginError nếu sai khóa.
    Được gọi ở: finish(), access_token(), disconnect() trong file này."""
    try:
        return json.loads(configuration()[1].decrypt(value.encode()))
    except InvalidToken:
        raise PluginError(N_("Cannot unlock this Notion connection. Check the encryption key.")) from None


def _trusted(url):
    """Chỉ cho phép gọi HTTPS tới đúng host mcp.notion.com để tránh SSRF/redirect lạ.
    Được gọi ở: _request() và _client() trong file này."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "mcp.notion.com":
        raise PluginError(N_("Unexpected Notion OAuth endpoint."))
    return url


class GrantExpired(PluginError):
    pass


def _request(method, url, **kwargs):
    """Gửi HTTP request đồng bộ tới Notion OAuth; ném GrantExpired nếu lỗi invalid_grant.
    Được gọi ở: _client(), finish(), access_token(), disconnect() trong file này."""
    try:
        response = httpx.request(method, _trusted(url), timeout=15, **kwargs)
        if response.status_code == 400 and response.json().get("error") == "invalid_grant":
            raise GrantExpired(N_("Reconnect your Notion account."))
        response.raise_for_status()
        return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        raise PluginError(N_("Notion could not complete OAuth. Try connecting again.")) from None


def _client(redirect):
    """Lấy OAuth client đã lưu trong plugin_oauth_clients, hoặc discovery & đăng ký mới qua DCR.
    Được gọi ở: begin() trong file này."""
    query = {"issuer": ORIGIN, "redirect_uri": redirect}
    clients = get_collection("plugin_oauth_clients")
    cached = clients.find_one(query)
    if cached:
        return cached
    resource = _request("GET", ORIGIN + "/.well-known/oauth-protected-resource/mcp")
    metadata = _request("GET", ORIGIN + "/.well-known/oauth-authorization-server")
    if (resource.get("resource") != SERVER or ORIGIN not in resource.get("authorization_servers", [])
            or metadata.get("issuer") != ORIGIN or "S256" not in metadata.get("code_challenge_methods_supported", [])):
        raise PluginError(N_("Cannot verify Notion OAuth metadata."))
    if not all(metadata.get(field) for field in ("registration_endpoint", "authorization_endpoint", "token_endpoint")):
        raise PluginError(N_("Cannot verify Notion OAuth metadata."))
    registration = _request("POST", metadata["registration_endpoint"], json={
        "client_name": "Tit Chatbot", "redirect_uris": [redirect], "response_types": ["code"],
        "grant_types": ["authorization_code", "refresh_token"], "token_endpoint_auth_method": "none",
    })
    if not registration.get("client_id"):
        raise PluginError(N_("Notion could not complete OAuth. Try connecting again."))
    fields = {
        "client_id": registration["client_id"],
        "authorize": _trusted(metadata["authorization_endpoint"]),
        "token": _trusted(metadata["token_endpoint"]),
        "revoke": metadata.get("revocation_endpoint"),
    }
    try:
        return clients.find_one_and_update(query, {"$setOnInsert": fields}, upsert=True, return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        return clients.find_one(query)


def begin(user_id):
    """Tạo state + PKCE verifier (lưu 10 phút vào plugin_oauth_states) và trả về URL cấp quyền Notion.
    Được gọi ở: api/plugins.py:connect() (POST /api/plugins/notion/connect)."""
    redirect, _ = configuration()
    client = _client(redirect)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    get_collection("plugin_oauth_states").insert_one({
        "_id": hashlib.sha256(state.encode()).hexdigest(), **store.user_key(user_id),
        "client": client["_id"], "verifier": _seal(verifier), "expires_at": store.now() + timedelta(minutes=10),
    })
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return client["authorize"] + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": "default", "resource": SERVER, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "prompt": "consent",
    })


def _credentials(tokens, previous_refresh=None):
    """Đóng gói access_token/refresh_token đã mã hóa (_seal) và thời điểm hết hạn token_expires_at.
    Được gọi ở: finish() và access_token() trong file này."""
    if not tokens.get("access_token"):
        raise PluginError(N_("Notion did not return an access token."))
    lifetime = tokens.get("expires_in")
    return {
        "encrypted_credentials": _seal({"access_token": tokens["access_token"],
                                       "refresh_token": tokens.get("refresh_token") or previous_refresh}),
        "token_expires_at": store.now() + timedelta(seconds=int(lifetime)) if lifetime is not None else None,
    }


def finish(user_id, state, code, issuer):
    """Xác thực state/issuer, đổi code + verifier lấy token từ Notion và lưu vào plugin_connections.
    Được gọi ở: api/plugins.py:callback() (GET /api/plugins/notion/callback)."""
    challenge = get_collection("plugin_oauth_states").find_one_and_delete({
        "_id": hashlib.sha256(state.encode()).hexdigest(), **store.user_key(user_id),
        "expires_at": {"$gt": store.now()},
    })
    if not challenge or not code or issuer != ORIGIN:
        raise PluginError(N_("Connection cancelled, invalid or expired."))
    client = get_collection("plugin_oauth_clients").find_one({"_id": challenge["client"]})
    tokens = _request("POST", client["token"], data={
        "resource": SERVER, "client_id": client["client_id"], "code": code,
        "grant_type": "authorization_code", "code_verifier": _open(challenge["verifier"]),
        "redirect_uri": client["redirect_uri"],
    })
    fields = {**_credentials(tokens), "status": "connected", "server_url": SERVER,
              "client": client["_id"], "connection_version": uuid4().hex, "updated_at": store.now(),
              "account_label": tokens.get("workspace_name") or tokens.get("workspace_id") or "Notion"}
    get_collection("plugin_connections").update_one(store.user_key(user_id), {
        "$set": fields, "$unset": {"refresh_lease": ""}, "$setOnInsert": {"created_at": store.now()},
    }, upsert=True)


def access_token(conn):
    """Trả về access_token còn hạn; nếu sắp hết hạn (<= 30s) thì khóa refresh_lease trên DB để refresh.
    Được gọi ở: services/plugin_actions.py trong load_runtime() và decide() (qua run_in_threadpool)."""
    secret = _open(conn["encrypted_credentials"])
    expiry = conn.get("token_expires_at")
    if expiry is None or expiry.replace(tzinfo=timezone.utc) > store.now() + timedelta(seconds=30):
        return secret["access_token"]
    coll = get_collection("plugin_connections")
    query = {"_id": conn["_id"], "connection_version": conn["connection_version"], "status": "connected",
             "encrypted_credentials": conn["encrypted_credentials"]}
    lease = uuid4().hex
    locked = coll.update_one({**query, "$or": [{"refresh_lease": {"$exists": False}},
                                               {"lease_until": {"$lt": store.now()}}]},
                             {"$set": {"refresh_lease": lease, "lease_until": store.now() + timedelta(seconds=45)}})
    if not locked.modified_count:
        raise PluginError(N_("Notion connection changed or is refreshing. Try again."))
    owner = {**query, "refresh_lease": lease}
    try:
        if not secret["refresh_token"]:
            raise GrantExpired(N_("Reconnect your Notion account."))
        client = get_collection("plugin_oauth_clients").find_one({"_id": conn["client"]})
        tokens = _request("POST", client["token"], data={
            "grant_type": "refresh_token", "resource": SERVER, "client_id": client["client_id"],
            "refresh_token": secret["refresh_token"],
        })
        result = coll.update_one(owner, {"$set": _credentials(tokens, secret["refresh_token"]),
                                         "$unset": {"refresh_lease": "", "lease_until": ""}})
        if not result.matched_count:
            raise PluginError(N_("Notion connection changed. Reopen the plugin."))
        return tokens["access_token"]
    except GrantExpired:
        coll.update_one(owner, {"$set": {"status": "reconnect"}})
        raise
    finally:
        coll.update_one({"_id": conn["_id"], "refresh_lease": lease}, {"$unset": {"refresh_lease": "", "lease_until": ""}})


def disconnect(user_id):
    """Xóa kết nối Notion, settings theo chat, hủy các draft pending và gọi revoke token nếu có.
    Được gọi ở: api/plugins.py:disconnect() (DELETE /api/plugins/notion/connection)."""
    get_collection("plugin_oauth_states").delete_many(store.user_key(user_id))
    row = get_collection("plugin_connections").find_one_and_delete(store.user_key(user_id))
    if row is None:
        return True
    get_collection("chat_plugin_settings").delete_many({**store.user_key(user_id), "connection_id": row["_id"]})
    get_collection("plugin_actions").update_many(
        {**store.user_key(user_id), "connection_id": row["_id"], "status": "pending"},
        {"$set": {"status": "cancelled"}},
    )
    client = get_collection("plugin_oauth_clients").find_one({"_id": row["client"]})
    if client and client.get("revoke"):
        try:
            tokens = _open(row["encrypted_credentials"])
            _request("POST", client["revoke"], data={"client_id": client["client_id"],
                     "token": tokens["refresh_token"] or tokens["access_token"]})
            return True
        except PluginError:
            pass
    return False
