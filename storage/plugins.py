"""MongoDB ownership, preferences and lifecycle for account-scoped plugins."""
from datetime import datetime, timezone
from bson import ObjectId

from storage.mongo_client import get_collection

def now():
    return datetime.now(timezone.utc)


def user_key(user_id, plugin_id="notion"):
    return {"user_id": ObjectId(user_id), "plugin_id": plugin_id}


def connection(user_id, plugin_id="notion"):
    return get_collection("plugin_connections").find_one(user_key(user_id, plugin_id))


def connected(user_id):
    if not ObjectId.is_valid(user_id):
        return []
    return list(get_collection("plugin_connections").find({"user_id": ObjectId(user_id), "status": "connected"}))


def clear_thread(thread_id):
    for name in ("chat_plugin_settings", "plugin_actions"):
        get_collection(name).delete_many({"thread_id": thread_id})


def ensure_indexes():
    for name in ("plugin_oauth_states", "plugin_actions"):
        get_collection(name).create_index("expires_at", expireAfterSeconds=0)
    get_collection("plugin_connections").create_index([("user_id", 1), ("plugin_id", 1)], unique=True)
    get_collection("plugin_actions").create_index([("user_id", 1), ("thread_id", 1), ("created_at", -1)])
    get_collection("plugin_oauth_clients").create_index([("issuer", 1), ("redirect_uri", 1)], unique=True)
