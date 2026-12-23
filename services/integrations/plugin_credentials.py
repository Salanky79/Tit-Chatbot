"""Credential storage independent of any provider's OAuth configuration."""
import json
import os
import base64
import hashlib
import secrets
from datetime import timedelta, timezone
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from config import N_
from plugins.errors import GrantExpired, PluginError
from storage import plugins as store


def cipher():
    try:
        return Fernet(os.getenv("PLUGIN_ENCRYPTION_KEY", "").encode())
    except ValueError:
        raise PluginError(N_("Configure a valid PLUGIN_ENCRYPTION_KEY on the Tit server.")) from None


def seal(value):
    return cipher().encrypt(json.dumps(value).encode()).decode()


def open_secret(value):
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError):
        raise PluginError(N_("Cannot unlock this connection. Check the encryption key.")) from None


# mã hóa 2 token bằng Fernet
def token_fields(tokens, previous_refresh=None):
    if not tokens.get("access_token"):
        raise PluginError(N_("The provider did not return an access token."))
    lifetime = tokens.get("expires_in")
    return {
        "encrypted_credentials": seal({"access_token": tokens["access_token"],
                                       "refresh_token": tokens.get("refresh_token") or previous_refresh}),
        "token_expires_at": store.now() + timedelta(seconds=int(lifetime)) if lifetime is not None else None,
    }

# tạo và lưu state ( được gọi ở begin() -> )
def oauth_state(user_id, plugin_id, client_reference=None):
    """Store PKCE state, retaining the existing DCR client reference when present."""
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    store.get_collection("plugin_oauth_states").insert_one({
        "_id": hashlib.sha256(state.encode()).hexdigest(), **store.user_key(user_id, plugin_id),
        "verifier": seal(verifier), "expires_at": store.now() + timedelta(minutes=10),
        **({"client": client_reference} if client_reference is not None else {}),
    })
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return state, challenge

# kiểm tra và lấy state đã lưu ( được gọi ở finish() -> )
def consume_state(user_id, plugin_id, state):
    """Consume one user/provider state and return its context plus decrypted verifier."""
    row = store.get_collection("plugin_oauth_states").find_one_and_delete({
        "_id": hashlib.sha256(state.encode()).hexdigest(), **store.user_key(user_id, plugin_id),
        "expires_at": {"$gt": store.now()},
    })
    if row is None:
        raise PluginError(N_("Connection cancelled, invalid or expired."))
    row["verifier"] = open_secret(row["verifier"])
    return row


def access_token(conn, exchange):
    """Refresh under the same account/version lock used by Notion."""
    secret = open_secret(conn["encrypted_credentials"])
    expiry = conn.get("token_expires_at")
    if expiry is None or expiry.replace(tzinfo=timezone.utc) > store.now() + timedelta(seconds=30):
        return secret["access_token"]
    collection = store.get_collection("plugin_connections")
    query = {"_id": conn["_id"], "connection_version": conn["connection_version"],
             "status": "connected", "encrypted_credentials": conn["encrypted_credentials"]}
    lease = uuid4().hex
    locked = collection.update_one({**query, "$or": [
        {"refresh_lease": {"$exists": False}}, {"lease_until": {"$lt": store.now()}},
    ]}, {"$set": {"refresh_lease": lease, "lease_until": store.now() + timedelta(seconds=45)}})
    if not locked.modified_count:
        raise PluginError(N_("The connection changed or is refreshing. Try again."))
    owner = {**query, "refresh_lease": lease}
    try:
        if not secret.get("refresh_token"):
            raise GrantExpired(N_("Reconnect your account."))
        tokens = exchange(secret["refresh_token"])
        updated = collection.update_one(owner, {"$set": token_fields(tokens, secret["refresh_token"]),
                                               "$unset": {"refresh_lease": "", "lease_until": ""}})
        if not updated.matched_count:
            raise PluginError(N_("The connection changed. Reopen the plugin."))
        return tokens["access_token"]
    except GrantExpired:
        collection.update_one(owner, {"$set": {"status": "reconnect"}})
        raise
    finally:
        collection.update_one({"_id": conn["_id"], "refresh_lease": lease},
                              {"$unset": {"refresh_lease": "", "lease_until": ""}})
