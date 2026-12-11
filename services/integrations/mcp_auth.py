"""Xác thực OAuth 2.0 + PKCE cho Notion MCP.

Đăng ký app dùng chung 1 lần cho cả server; token đăng nhập lưu riêng và mã hóa cho từng user.
"""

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


class GrantExpired(PluginError):
    """Lỗi báo token đã hết hạn hẳn hoặc bị Notion thu hồi, cần kết nối lại."""


# =============================================================================
# 1. Đọc cấu hình & Mã hóa / Giải mã token
# =============================================================================

def configuration():
    """Đọc và kiểm tra NOTION_MCP_REDIRECT_URI cùng khóa mã hóa PLUGIN_ENCRYPTION_KEY (Fernet).

    Trả về: (redirect_uri, fernet_key)
    Được gọi ở: _seal(), _open(), begin() trong file này và api/plugins.py:catalog().
    """
    redirect = os.getenv("NOTION_MCP_REDIRECT_URI", "")
    parts = urlsplit(redirect)

    is_local_http = parts.hostname in {"localhost", "127.0.0.1"} and parts.scheme == "http"
    is_valid_scheme = is_local_http or parts.scheme == "https"
    is_valid_path = parts.path == "/api/plugins/notion/callback"
    has_extra_parts = bool(parts.query or parts.fragment or parts.username)

    if not parts.hostname or not is_valid_scheme or not is_valid_path or has_extra_parts:
        raise PluginError(N_("Configure NOTION_MCP_REDIRECT_URI on the Tit server."))

    raw_key = os.environ.get("PLUGIN_ENCRYPTION_KEY", "")
    try:
        fernet = Fernet(raw_key.encode())
    except ValueError:
        raise PluginError(N_("Configure a valid PLUGIN_ENCRYPTION_KEY on the Tit server.")) from None

    return redirect, fernet


def _seal(data):
    """Chuyển dữ liệu thành chuỗi JSON rồi mã hóa bằng Fernet để lưu an toàn vào MongoDB.

    Được gọi ở: begin() (mã hóa PKCE verifier) và _credentials() (mã hóa token).
    """
    _, fernet = configuration()
    json_bytes = json.dumps(data).encode()
    encrypted_bytes = fernet.encrypt(json_bytes)
    return encrypted_bytes.decode()


def _open(value):
    """Giải mã chuỗi Fernet lấy từ MongoDB về lại dữ liệu Python gốc.

    Được gọi ở: finish(), access_token(), disconnect() trong file này.
    """
    _, fernet = configuration()
    try:
        decrypted_bytes = fernet.decrypt(value.encode())
        return json.loads(decrypted_bytes)
    except InvalidToken:
        raise PluginError(N_("Cannot unlock this Notion connection. Check the encryption key.")) from None


# =============================================================================
# 2. Gọi HTTP an toàn sang Notion OAuth
# =============================================================================

def _trusted(url):
    """Chỉ cho phép gọi HTTPS tới đúng máy chủ mcp.notion.com để tránh bị lừa sang web lạ.

    Được gọi ở: _request() và _client() trong file này.
    """
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "mcp.notion.com":
        raise PluginError(N_("Unexpected Notion OAuth endpoint."))
    return url


# hàm giao tiếp HTTP với Notion OAuth, bọc chung cho GET / POST và trả về dict JSON
def _request(method, url, **kwargs):
    """Hàm bọc chung để gửi HTTP (GET / POST) sang Notion OAuth và trả về dict JSON.

    Được gọi ở: _client(), finish(), access_token(), disconnect() trong file này.
    """
    safe_url = _trusted(url)
    try: # httpx: thư viện Python để gửi request và nhận response qua mạng. Nó có cả cách gọi đồng bộ và bất đồng bộ.
        response = httpx.request(method, safe_url, timeout=15, **kwargs)

        # Nếu Notion báo invalid_grant -> token hết hạn hẳn hoặc đã bị thu hồi
        if response.status_code == 400 and response.json().get("error") == "invalid_grant":
            raise GrantExpired(N_("Reconnect your Notion account."))

        response.raise_for_status()
        return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        raise PluginError(N_("Notion could not complete OAuth. Try connecting again.")) from None


# =============================================================================
# 3. Đăng ký App (1 lần dùng chung) & Bắt đầu / Kết thúc kết nối OAuth
# =============================================================================

def _client(redirect):
    """Lấy thông tin đăng ký OAuth client từ DB; nếu chưa có thì hỏi Notion và đăng ký mới.

    Được gọi ở: begin() trong file này.
    """
    query = {"issuer": ORIGIN, "redirect_uri": redirect}
    clients = get_collection("plugin_oauth_clients")

    # Bước 1: Đã từng đăng ký với Notion trước đó thì lấy ra dùng lại luôn
    cached = clients.find_one(query)
    if cached:
        return cached

    # Bước 2: Hỏi Notion 2 file cấu hình OAuth công khai (.well-known)

    # dịch vụ MCP này dùng sever nào để cấp quyền
    resource = _request("GET", ORIGIN + "/.well-known/oauth-protected-resource/mcp")
    # Sever cấp quyền hỗ trợ gì, và các API OAuth nằm ở đâu
    metadata = _request("GET", ORIGIN + "/.well-known/oauth-authorization-server")

    # Bước 3: Kiểm tra metadata trả về có đúng của Notion và có hỗ trợ PKCE (S256) không
    valid_resource = resource.get("resource") == SERVER and ORIGIN in resource.get("authorization_servers", [])
    valid_issuer = metadata.get("issuer") == ORIGIN
    supports_pkce = "S256" in metadata.get("code_challenge_methods_supported", [])
    has_endpoints = all(
        metadata.get(name) for name in ("registration_endpoint", "authorization_endpoint", "token_endpoint")
    )
    if not (valid_resource and valid_issuer and supports_pkce and has_endpoints):
        raise PluginError(N_("Cannot verify Notion OAuth metadata."))

    # Bước 4: Tự động đăng ký app tên "Tit Chatbot" với Notion để lấy client_id
    registration = _request("POST", metadata["registration_endpoint"], json={
        "client_name": "Tit Chatbot",
        "redirect_uris": [redirect],
        "response_types": ["code"], # trả authorization code để đổi access_token + refresh_token
        "grant_types": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_method": "none",
    })
    if not registration.get("client_id"):
        raise PluginError(N_("Notion could not complete OAuth. Try connecting again."))

    # Bước 5: Lưu lại vào MongoDB để các lần kết nối sau dùng chung
    fields = {
        "client_id": registration["client_id"],
        "authorize": _trusted(metadata["authorization_endpoint"]),
        "token": _trusted(metadata["token_endpoint"]),
        "revoke": metadata.get("revocation_endpoint"),
    }
    try:
        return clients.find_one_and_update(
            query, {"$setOnInsert": fields}, upsert=True, return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        return clients.find_one(query)


def begin(user_id):
    """Tạo phiếu chờ (state + PKCE verifier) lưu 10 phút và trả về link trang đăng nhập Notion.

    Được gọi ở: api/plugins.py:connect() (POST /api/plugins/notion/connect).
    """
    redirect, _ = configuration()
    client = _client(redirect)

    # Tạo 2 chuỗi bí mật ngẫu nhiên: state (số phiếu hẹn) và verifier (mật mã PKCE)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)

    # Lưu tạm vào MongoDB (10 phút) để đối chiếu khi Notion chuyển người dùng quay về
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    get_collection("plugin_oauth_states").insert_one({
        "_id": state_hash,
        **store.user_key(user_id),
        "client": client["_id"],
        "verifier": _seal(verifier),
        "expires_at": store.now() + timedelta(minutes=10),
    })

    # Băm 1 chiều verifier thành code_challenge để gửi trước sang Notion
    verifier_sha256 = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(verifier_sha256).decode().rstrip("=")

    # verifier ngẫu nhiên → SHA256 → Base64URL → code_challenge

    # Ghép thành URL trang cấp quyền Notion hoàn chỉnh
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": "default",
        "resource": SERVER,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "consent",
    }
    return client["authorize"] + "?" + urlencode(params)
# VD: https://mcp.notion.com/oauth/authorize?client_id=...&redirect_uri=...&response_type=code&scope=default&resource=https%3A%2F%2Fmcp.notion.com&state=...&code_challenge=...&code_challenge_method=S256&prompt=consent


def _credentials(tokens, previous_refresh=None):
    """Mã hóa cặp access_token/refresh_token và tính thời điểm hết hạn để lưu DB.

    Được gọi ở: finish() và access_token() trong file này.
    """
    access = tokens.get("access_token")
    if not access:
        raise PluginError(N_("Notion did not return an access token."))

    refresh = tokens.get("refresh_token") or previous_refresh
    lifetime = tokens.get("expires_in")
    expires_at = store.now() + timedelta(seconds=int(lifetime)) if lifetime is not None else None

    return {
        "encrypted_credentials": _seal({"access_token": access, "refresh_token": refresh}),
        "token_expires_at": expires_at,
    }

"""
Lúc Notion trả user về /api/plugins/notion/callback?state=...&code=..., 
hàm finish() tìm và xóa ngay bản ghi khớp cả sha256(state) lẫn user_id đang đăng nhập.
Nhờ đó: kẻ xấu không thể tự tạo link callback của họ rồi lừa bạn bấm vào để gắn nhầm tài khoản Notion của kẻ xấu vào nick Tit của bạn; 
và link callback không thể dùng lại lần thứ 2.
"""

def finish(user_id, state, code, issuer):
    """Đón user từ Notion quay về: kiểm tra state, đổi code lấy token thật và lưu vào DB.

    Được gọi ở: api/plugins.py:callback() (GET /api/plugins/notion/callback).
    """
    # Tìm và xóa ngay phiếu chờ (mỗi link callback chỉ dùng được đúng 1 lần)
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    challenge = get_collection("plugin_oauth_states").find_one_and_delete({
        "_id": state_hash, # check đúg state
        **store.user_key(user_id), # check đúng user_id đang đăng nhập
        "expires_at": {"$gt": store.now()}, # check chưa hết hạn 10 phút
    })
    if not challenge or not code or issuer != ORIGIN:
        raise PluginError(N_("Connection cancelled, invalid or expired."))

    # Đưa code + verifier gốc lên Notion để đổi lấy access_token và refresh_token
    client = get_collection("plugin_oauth_clients").find_one({"_id": challenge["client"]})
    tokens = _request("POST", client["token"], data={
        "resource": SERVER,
        "client_id": client["client_id"],
        "code": code,
        "grant_type": "authorization_code",
        "code_verifier": _open(challenge["verifier"]),
        "redirect_uri": client["redirect_uri"],
    })

    # Lưu kết nối đã mã hóa vào plugin_connections cho tài khoản user này
    workspace_name = tokens.get("workspace_name") or tokens.get("workspace_id") or "Notion"
    fields = {
        **_credentials(tokens),
        "status": "connected",
        "server_url": SERVER,
        "client": client["_id"],
        "connection_version": uuid4().hex,
        "updated_at": store.now(),
        "account_label": workspace_name,
    }
    get_collection("plugin_connections").update_one(
        store.user_key(user_id),
        {"$set": fields, "$unset": {"refresh_lease": ""}, "$setOnInsert": {"created_at": store.now()}},
        upsert=True,   # chưa thấy thì tạo mới             # xóa trường refresh cũ nếu nó tồn tại
    )


# =============================================================================
# 4. Lấy token hợp lệ (tự refresh nếu sắp hết hạn) & Ngắt kết nối
# =============================================================================

def access_token(conn):
    """Lấy access_token còn hạn; nếu còn <= 30 giây thì khóa tạm trên DB để đi xin token mới.

    Được gọi ở: services/integrations/plugin_actions.py trong load_runtime() và decide().
    """
    secret = _open(conn["encrypted_credentials"])
    expiry = conn.get("token_expires_at")

    # Nếu còn hạn hơn 30 giây (hoặc không có hạn) -> lấy dùng luôn
    if expiry is None or expiry.replace(tzinfo=timezone.utc) > store.now() + timedelta(seconds=30):
        return secret["access_token"]

    # Xin khóa tạm 45 giây trên MongoDB để tránh 2 request chạy song song cùng refresh làm hỏng token

    # 1. chọn collection và mô tả đúng bản ghi cần cập nhật
    coll = get_collection("plugin_connections")
    query = {
        "_id": conn["_id"],
        "connection_version": conn["connection_version"],
        "status": "connected",
        "encrypted_credentials": conn["encrypted_credentials"],
        # một request khác có thể đã refresh và lưu bộ token mới. 
        # Khi đó, request đang giữ bộ token cũ không nên tiếp tục refresh bằng dữ liệu cũ.
        # => tránh race condition 
    }

    # 2. tạo mã nhận diện cho lần giữ khóa này
    lease = uuid4().hex

    # 3. Chỉ cho lấy khóa nếu chưa có người giữ, hoặc khóa cũ đã hết hạn.
    no_active_lease = [{"refresh_lease": {"$exists": False}}, {"lease_until": {"$lt": store.now()}}]
    locked = coll.update_one(
        # nếu bản ghi khớp query và không có refresh_lease hoặc lease_until đã hết hạn
        {**query, "$or": no_active_lease},
        {"$set": {"refresh_lease": lease, "lease_until": store.now() + timedelta(seconds=45)}},
    )
    if not locked.modified_count:
        raise PluginError(N_("Notion connection changed or is refreshing. Try again."))

    owner = {**query, "refresh_lease": lease}
    try:
        if not secret["refresh_token"]:
            raise GrantExpired(N_("Reconnect your Notion account."))

        client = get_collection("plugin_oauth_clients").find_one({"_id": conn["client"]})
        
        # URL TOKEN ENDPOINT của Notion MCP, ví dụ: https://mcp.notion.com/oauth/token
        tokens = _request("POST", client["token"], data={
            "grant_type": "refresh_token",
            "resource": SERVER,
            "client_id": client["client_id"],
            "refresh_token": secret["refresh_token"],
        })

        new_data = _credentials(tokens, secret["refresh_token"])
        result = coll.update_one(
            owner,
            {"$set": new_data, "$unset": {"refresh_lease": "", "lease_until": ""}},
        )
        if not result.matched_count:
            raise PluginError(N_("Notion connection changed. Reopen the plugin."))
        return tokens["access_token"]
    except GrantExpired:
        # Token chết hẳn -> đánh dấu trạng thái reconnect để báo user đăng nhập lại Notion
        coll.update_one(owner, {"$set": {"status": "reconnect"}})
        raise
    finally:
        # Luôn nhả khóa tạm dù thành công hay gặp lỗi
        coll.update_one(
            {"_id": conn["_id"], "refresh_lease": lease},
            {"$unset": {"refresh_lease": "", "lease_until": ""}},
        )


def disconnect(user_id):
    """Xóa kết nối Notion, tắt cài đặt trong các chat, hủy các draft pending và thu hồi token.

    Được gọi ở: api/plugins.py:disconnect() (DELETE /api/plugins/notion/connection).
    """
    user_filter = store.user_key(user_id)
    get_collection("plugin_oauth_states").delete_many(user_filter)

    row = get_collection("plugin_connections").find_one_and_delete(user_filter)
    if row is None:
        return True

    # Tắt Notion trong các cuộc chat và hủy mọi bản nháp đang chờ duyệt của kết nối này
    get_collection("chat_plugin_settings").delete_many({**user_filter, "connection_id": row["_id"]})
    get_collection("plugin_actions").update_many(
        {**user_filter, "connection_id": row["_id"], "status": "pending"},
        {"$set": {"status": "cancelled"}},
    )

    # Báo sang Notion hủy hiệu lực token (nếu provider hỗ trợ endpoint revoke)
    client = get_collection("plugin_oauth_clients").find_one({"_id": row["client"]})
    if client and client.get("revoke"):
        try:
            tokens = _open(row["encrypted_credentials"])
            token_to_revoke = tokens["refresh_token"] or tokens["access_token"]
            _request("POST", client["revoke"], data={
                "client_id": client["client_id"],
                "token": token_to_revoke,
            })
            return True
        except PluginError:
            pass
    return False
