"""Notion-specific OAuth discovery, client registration and workspace metadata."""
from urllib.parse import urlsplit

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from config import N_
from plugins.errors import PluginError
from plugins.notion import ORIGIN, SERVER
from services.integrations import plugin_auth as oauth
from storage import plugins as store

ENV = {"redirect_uri": "NOTION_MCP_REDIRECT_URI"}
ISSUERS = {ORIGIN}
AUTHORIZE_PARAMS = {"scope": "default", "resource": SERVER, "prompt": "consent"}
TOKEN_PARAMS = {"resource": SERVER}
CONFIGURATION_ERROR = N_("Configure NOTION_MCP_REDIRECT_URI on the Tit server.")
REQUEST_ERROR = N_("Notion could not complete OAuth. Try connecting again.")
RECONNECT_ERROR = N_("Reconnect your Notion account.")


def trusted(url):
    """Chỉ cho phép gọi HTTPS tới đúng máy chủ mcp.notion.com để tránh bị lừa sang web lạ.

    Được gọi ở: plugin_auth.request() và client() trong file này.
    """
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "mcp.notion.com":
        raise PluginError(N_("Unexpected Notion OAuth endpoint."))
    return url


def client(provider, values):
    """Lấy thông tin đăng ký OAuth client từ DB; nếu chưa có thì hỏi Notion và đăng ký mới.

    Được gọi bởi luồng begin() dùng chung trong plugin_auth.py.
    """
    redirect = values["redirect_uri"]
    query = {"issuer": ORIGIN, "redirect_uri": redirect}
    clients = store.get_collection("plugin_oauth_clients")

    # Bước 1: Đã từng đăng ký với Notion trước đó thì lấy ra dùng lại luôn
    cached = clients.find_one(query)
    if cached:
        return cached

    # Bước 2: Hỏi Notion 2 file cấu hình OAuth công khai (.well-known)

    # dịch vụ MCP này dùng sever nào để cấp quyền
    resource = oauth.request(provider, "GET", ORIGIN + "/.well-known/oauth-protected-resource/mcp")
    # Sever cấp quyền hỗ trợ gì, và các API OAuth nằm ở đâu
    metadata = oauth.request(provider, "GET", ORIGIN + "/.well-known/oauth-authorization-server")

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
    registration = oauth.request(provider, "POST", metadata["registration_endpoint"], json={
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
        "authorize": trusted(metadata["authorization_endpoint"]),
        "token": trusted(metadata["token_endpoint"]),
        "revoke": metadata.get("revocation_endpoint"),
    }
    try:
        return clients.find_one_and_update(
            query, {"$setOnInsert": fields}, upsert=True, return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError:
        return clients.find_one(query)

# lấy tên workspace, lưu địa chỉ MCP server và tham chiếu OAuth client
def account_fields(provider, client, tokens, previous):
    if not tokens.get("access_token"):
        raise PluginError(N_("Notion did not return an access token."))
    return {"server_url": SERVER, "client": client["_id"],
            "account_label": tokens.get("workspace_name") or tokens.get("workspace_id") or "Notion"}, None


def revoke(provider, conn, secret):
    client = store.get_collection("plugin_oauth_clients").find_one({"_id": conn["client"]})
    if not client or not client.get("revoke"):
        return False
    oauth.request(provider, "POST", client["revoke"], data={
        "client_id": client["client_id"], "token": secret.get("refresh_token") or secret["access_token"],
    })
    return True
