"""Shared OAuth flow; provider adapters supply client and account details."""
import os
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx

from config import N_
from plugins.errors import GrantExpired, PluginError
from services.integrations import plugin_credentials as credentials
from storage import plugins as store


def configuration(provider):
    values = {key: os.getenv(variable, "") for key, variable in provider.auth.ENV.items()}
    redirect = urlsplit(values["redirect_uri"])
    local = redirect.hostname in {"localhost", "127.0.0.1"} and redirect.scheme == "http"
    if (not all(values.values()) or not redirect.hostname or (redirect.scheme != "https" and not local)
            or redirect.path != f"/api/plugins/{provider.id}/callback"
            or redirect.query or redirect.fragment or redirect.username):
        raise PluginError(provider.auth.CONFIGURATION_ERROR)
    credentials.cipher()
    return values


def request(provider, method, url, **kwargs):
    provider.auth.trusted(url)
    try:
        response = httpx.request(method, url, timeout=15, **kwargs)
        if response.status_code == 400 and response.json().get("error") == "invalid_grant":
            raise GrantExpired(provider.auth.RECONNECT_ERROR)
        response.raise_for_status()
        return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        raise PluginError(provider.auth.REQUEST_ERROR) from None


def _client(provider, reference=None, values=None):
    if reference is not None:
        client = store.get_collection("plugin_oauth_clients").find_one({"_id": reference})
        if not client:
            raise PluginError(N_("The connection changed. Reopen the plugin."))
        return client
    return provider.auth.client(provider, values if values is not None else configuration(provider))


def _token_data(provider, client, **grant):
    data = {"client_id": client["client_id"], **provider.auth.TOKEN_PARAMS, **grant}
    if client.get("client_secret"):
        data["client_secret"] = client["client_secret"]
    return data


def begin(provider, user_id):
    client = _client(provider)
    state, challenge = credentials.oauth_state(user_id, provider.id, client.get("_id"))
    return client["authorize"] + "?" + urlencode({
        "client_id": client["client_id"], "redirect_uri": client["redirect_uri"], "response_type": "code",
        **provider.auth.AUTHORIZE_PARAMS, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    })


def finish(provider, user_id, state, code, issuer=""):
    # Registered web clients need env credentials; DCR callbacks use the saved client.
    values = configuration(provider) if "client_id" in provider.auth.ENV else None
    pending = credentials.consume_state(user_id, provider.id, state)
    if not code or issuer not in provider.auth.ISSUERS:
        raise PluginError(N_("Connection cancelled, invalid or expired."))
    client = _client(provider, pending.get("client"), values)
    tokens = request(provider, "POST", client["token"], data=_token_data(
        provider, client, grant_type="authorization_code", code=code,
        code_verifier=pending["verifier"], redirect_uri=client["redirect_uri"],
    ))
    previous = store.connection(user_id, provider.id)
    fields, previous_refresh = provider.auth.account_fields(provider, client, tokens, previous)

    # connection_version đc tạo ra ngẫu nhiên mỗi lần hoàn tất connect => tránh dùng bản cũ / tài khoản cũ 
    fields = {**credentials.token_fields(tokens, previous_refresh), **fields, "status": "connected",
              "connection_version": uuid4().hex, "updated_at": store.now()}
    store.get_collection("plugin_connections").update_one(store.user_key(user_id, provider.id), {
        "$set": fields, "$unset": {"refresh_lease": "", "lease_until": ""},
        "$setOnInsert": {"created_at": store.now()},
    }, upsert=True)


def access_token(provider, conn):
    values = configuration(provider) if "client_id" in provider.auth.ENV else None

    def exchange(refresh):
        client = _client(provider, conn.get("client"), values)
        return request(provider, "POST", client["token"], data=_token_data(
            provider, client, grant_type="refresh_token", refresh_token=refresh,
        ))

    return credentials.access_token(conn, exchange)


def disconnect(provider, user_id):
    key = store.user_key(user_id, provider.id)
    store.get_collection("plugin_oauth_states").delete_many(key)
    conn = store.get_collection("plugin_connections").find_one_and_delete(key)
    if conn is None:
        return True
    connection_key = {**key, "connection_id": conn["_id"]}
    store.get_collection("chat_plugin_settings").delete_many(connection_key)
    store.get_collection("plugin_actions").update_many({
        **connection_key, "status": {"$in": ["pending", "awaiting_google"]},
    }, {"$set": {"status": "cancelled"}})
    try:
        secret = credentials.open_secret(conn["encrypted_credentials"])
        return provider.auth.revoke(provider, conn, secret)
    except PluginError:
        return False
