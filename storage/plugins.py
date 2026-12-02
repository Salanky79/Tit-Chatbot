"""MongoDB ownership, preferences and lifecycle for account-scoped plugins."""
from datetime import datetime, timezone
from bson import ObjectId

from storage.mongo_client import get_collection

PLUGIN = "notion"


def now():
    return datetime.now(timezone.utc)


def user_key(user_id):
    return {"user_id": ObjectId(user_id), "plugin_id": PLUGIN}


def connection(user_id):
    return get_collection("plugin_connections").find_one(user_key(user_id))


def setting(user_id, thread_id):
    return get_collection("chat_plugin_settings").find_one({**user_key(user_id), "thread_id": thread_id})


def is_enabled(user_id, thread_id, conn):
    if not conn or conn["status"] != "connected":
        return False
    pref = setting(user_id, thread_id)
    return bool(pref and pref["enabled"]
                and pref["connection_id"] == conn["_id"] and pref["connection_version"] == conn["connection_version"])


def set_enabled(user_id, conv, conn, enabled):
    query = {**user_key(user_id), "thread_id": conv["thread_id"]}
    if not enabled:
        get_collection("chat_plugin_settings").delete_one(query)
        get_collection("plugin_actions").update_many({**query, "status": "pending"}, {"$set": {"status": "cancelled"}})
        return
    fields = {"enabled": True, "connection_id": conn["_id"], "connection_version": conn["connection_version"], "updated_at": now()}
    if conv.get("expires_at"):
        fields["expires_at"] = conv["expires_at"]
    get_collection("chat_plugin_settings").update_one(query, {"$set": fields}, upsert=True)


def clear_thread(thread_id):
    for name in ("chat_plugin_settings", "plugin_actions"):
        get_collection(name).delete_many({"thread_id": thread_id})


def ensure_indexes():
    for name in ("plugin_oauth_states", "plugin_actions", "chat_plugin_settings"):
        get_collection(name).create_index("expires_at", expireAfterSeconds=0)
    get_collection("plugin_connections").create_index([("user_id", 1), ("plugin_id", 1)], unique=True)
    get_collection("chat_plugin_settings").create_index([("user_id", 1), ("thread_id", 1), ("plugin_id", 1)], unique=True)
    get_collection("plugin_actions").create_index([("user_id", 1), ("thread_id", 1), ("created_at", -1)])
    get_collection("plugin_oauth_clients").create_index([("issuer", 1), ("redirect_uri", 1)], unique=True)
