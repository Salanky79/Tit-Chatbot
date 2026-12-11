"""User account persistence operations."""

from __future__ import annotations

from services.localization.i18n import gettext

import config as cfg
from typing import Any

from bson import ObjectId

from services.documents.summary_jobs import delete_summary_jobs
from storage.mongo_client import get_collection as _mongo_get_collection
from storage._helpers import (
    MAX_CUSTOM_INSTRUCTIONS_LEN,
    VALID_BASE_STYLES,
    _conv_to_obj as _conv_to_obj_impl,
    _now as _now_impl,
    _public_user as _public_user_impl,
    _to_object_id as _to_object_id_impl,
    database_callable,
    hash_password as _hash_password_impl,
    normalize_personalization,
    verify_password as _verify_password_impl,
)

get_collection = database_callable("get_collection", _mongo_get_collection)
_now = database_callable("_now", _now_impl)
_to_object_id = database_callable("_to_object_id", _to_object_id_impl)
_public_user = database_callable("_public_user", _public_user_impl)
hash_password = database_callable("hash_password", _hash_password_impl)
verify_password = database_callable("verify_password", _verify_password_impl)


# =============================================================================
# 01. Tạo tài khoản và xác thực mật khẩu
# =============================================================================

def create_user(
    username: str,
    email: str,
    password: str,
    full_name: str = ""
) -> dict:
    """Đăng ký tài khoản người dùng mới.

    Args:
        username: Tên tài khoản (tối thiểu 3 ký tự, không dấu cách).
        email: Email hợp lệ.
        password: Mật khẩu (tối thiểu 6 ký tự).
        full_name: Tên hiển thị người dùng.

    Returns:
        dict thông tin user (đã loại bỏ hashed_password).
    """
    username = (username or "").strip().lower()
    email = (email or "").strip().lower()
    full_name = (full_name or "").strip()

    if not username or len(username) < cfg.MIN_USERNAME_CHARS:
        raise ValueError(gettext("The username must be at least %(count)s characters long.") % {"count": cfg.MIN_USERNAME_CHARS})
    if not all(char in cfg.ALLOWED_USERNAME_CHARS for char in username):
        raise ValueError(gettext("Usernames can contain only letters, numbers, underscores, hyphens, and periods."))
    if not email or "@" not in email or "." not in email:
        raise ValueError(gettext("Invalid email format."))
    if not password or len(password) < cfg.MIN_PASSWORD_CHARS:
        raise ValueError(gettext("The password must be at least %(count)s characters long.") % {"count": cfg.MIN_PASSWORD_CHARS})

    users = get_collection("users")
    if users.find_one({"username": username}):
        raise ValueError(gettext("This username is already taken."))
    if users.find_one({"email": email}):
        raise ValueError(gettext("This email address is already registered."))

    now = _now()
    hashed_pw = hash_password(password)
    user_doc = {
        "username": username,
        "email": email,
        "hashed_password": hashed_pw,
        "full_name": full_name or username,
        "avatar_url": "",
        # Không nhận role từ signup request để người dùng không tự cấp quyền Admin.
        "role": "user",
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }

    result = users.insert_one(user_doc)
    user_id = str(result.inserted_id)

    return _public_user(user_doc, user_id)


def authenticate_user(username_or_email: str, password: str) -> dict | None:
    """Xác thực người dùng khi đăng nhập bằng username hoặc email.

    Returns:
        dict thông tin user (đã loại bỏ hashed_password) nếu đúng, ngược lại None.
    """
    identifier = (username_or_email or "").strip().lower()
    if not identifier or not password:
        return None

    users = get_collection("users")
    user = users.find_one({
        "$or": [
            {"username": identifier},
            {"email": identifier},
        ]
    })
    if not user:
        return None

    if not verify_password(password, user.get("hashed_password", "")):
        return None

    # Tài khoản bị khóa không thể tạo session đăng nhập mới.
    if not user.get("is_active", True):
        return None

    return _public_user(user)



# =============================================================================
# 02. Tra cứu tài khoản
# =============================================================================

def get_user_by_id(user_id: str | ObjectId) -> dict | None:
    """Lấy thông tin user theo ID."""
    if not user_id:
        return None
    users = get_collection("users")
    try:
        query_id = _to_object_id(user_id) or user_id
        user = users.find_one({"_id": query_id})
    except Exception:
        return None

    if not user:
        return None

    return _public_user(user)


def get_user_by_username(username: str) -> dict | None:
    """Lấy thông tin user theo username."""
    username = (username or "").strip().lower()
    if not username:
        return None
    users = get_collection("users")
    user = users.find_one({"username": username})
    if not user:
        return None

    return _public_user(user)



# =============================================================================
# 03. Danh sách và thao tác quản trị
# =============================================================================

def list_users(*, page: int = cfg.FIRST_PAGE, page_size: int = cfg.ADMIN_PAGE_SIZE, search: str = "") -> dict[str, Any]:
    """Tìm và phân trang danh sách user; giới hạn page size để tránh truy vấn lớn."""
    page = max(cfg.FIRST_PAGE, page)
    page_size = min(max(1, page_size), cfg.MAX_PAGE_SIZE)
    users = get_collection("users")
    clean_search = (search or "").strip()[:cfg.ADMIN_SEARCH_CHARS]
    cursor = users.find({}, {"hashed_password": 0}).sort("created_at", -1)
    all_users = [_public_user(user) for user in cursor]
    if clean_search:
        term = clean_search.casefold()
        all_users = [
            u for u in all_users
            if term in u.get("username", "").casefold()
            or term in u.get("email", "").casefold()
            or term in u.get("full_name", "").casefold()
        ]
    total = len(all_users)
    items = all_users[(page - 1) * page_size : page * page_size]
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
    }


def set_user_active(user_id: str | ObjectId, is_active: bool) -> dict:
    """Khóa/mở khóa tài khoản và giữ lại ít nhất một Admin đang hoạt động."""
    query_id = _to_object_id(user_id)
    if query_id is None:
        raise ValueError(gettext("Invalid user ID."))

    users = get_collection("users")
    user = users.find_one({"_id": query_id})
    if not user:
        raise ValueError(gettext("User not found."))

    if not is_active and user.get("role", "user") == "admin" and user.get("is_active", True):
        # Không cho thao tác làm hệ thống mất toàn bộ tài khoản quản trị.
        active_admins = users.count_documents({"role": "admin", "is_active": {"$ne": False}})
        if active_admins <= 1:
            raise ValueError(gettext("The last active admin cannot be locked."))

    users.update_one(
        {"_id": query_id},
        {"$set": {"is_active": bool(is_active), "updated_at": _now()}},
    )
    if not is_active:
        # Thu hồi token cũ để chúng không hoạt động lại nếu tài khoản được mở khóa sau này.
        get_collection("sessions").delete_many({
            "user_id": {"$in": [query_id, str(query_id)]}
        })
    updated_user = users.find_one({"_id": query_id})
    return _public_user(updated_user)


def delete_user(user_id: str | ObjectId) -> dict:
    """Xóa user và dữ liệu MongoDB của họ, xóa bản ghi user sau cùng."""
    query_id = _to_object_id(user_id)
    if query_id is None:
        raise ValueError(gettext("Invalid user ID."))

    users = get_collection("users")
    user = users.find_one({"_id": query_id})
    if not user:
        raise ValueError(gettext("User not found."))

    if user.get("role", "user") == "admin":
        active_admins = users.count_documents(
            {"role": "admin", "is_active": {"$ne": False}}
        )
        minimum_remaining = 1 if user.get("is_active", True) else 0
        if active_admins <= minimum_remaining:
            raise ValueError(
                "Không thể xóa tài khoản khiến hệ thống không còn Admin hoạt động."
            )

    # Tài khoản có thể dùng ObjectId hoặc chuỗi ID trong dữ liệu cũ.
    owner_filter = {"user_id": {"$in": [query_id, str(query_id)]}}
    # Projects owned by a permanently deleted account and all of their shared data
    # are removed. Memberships in projects owned by other users are just revoked.
    from storage.projects import delete_project as _delete_project
    owned_projects = list(get_collection("projects").find({"owner_id": query_id}, {"_id": 1}))
    for project in owned_projects:
        _delete_project(str(project["_id"]), str(query_id))
    project_members = get_collection("project_members")
    project_members.delete_many({"user_id": query_id})
    # Keep memberships that belong to other users if this user originally sent
    # the invitation; invited_by is audit metadata, not an ownership relation.
    project_members.update_many({"invited_by": query_id}, {"$unset": {"invited_by": ""}})
    delete_summary_jobs({"context.user_id": str(query_id)})

    for collection_name in ("sessions", "long_term_memory", "plugin_connections", "plugin_oauth_states",
                            "chat_plugin_settings", "plugin_actions"):
        get_collection(collection_name).delete_many(owner_filter)
    # A chat created by this user inside another owner's Project remains shared
    # project data. Remove only the user's private conversations here.
    private_conversation_filter = {
        **owner_filter,
        "$or": [{"project_id": {"$exists": False}}, {"project_id": None}],
    }
    get_collection("conversations").delete_many(private_conversation_filter)
    get_collection("chat_messages").delete_many({
        **owner_filter,
        "$or": [{"project_id": {"$exists": False}}, {"project_id": None}],
    })

    users.delete_one({"_id": query_id})
    return _public_user(user)



# =============================================================================
# 04. Tra cứu thread của tài khoản
# =============================================================================

def list_user_thread_ids(user_id: str | ObjectId) -> list[str]:
    """Lấy danh sách thread ID thuộc về một user hợp lệ."""
    query_id = _to_object_id(user_id)
    if query_id is None:
        raise ValueError(gettext("Invalid user ID."))

    conversations = get_collection("conversations")
    cursor = conversations.find(
        {
            "user_id": {"$in": [query_id, str(query_id)]},
            "$or": [{"project_id": {"$exists": False}}, {"project_id": None}],
        },
        {"_id": 0, "thread_id": 1},
    )
    return list(dict.fromkeys(
        str(conversation["thread_id"])
        for conversation in cursor
        if conversation.get("thread_id")
    ))



# =============================================================================
# 05. Cập nhật hồ sơ và cấu hình cá nhân
# =============================================================================

def update_user_profile(
    user_id: str | ObjectId,
    *,
    full_name: str | None = None,
    avatar_url: str | None = None,
    email: str | None = None,
    new_password: str | None = None,
    current_password: str | None = None,
) -> dict:
    """Cập nhật thông tin cá nhân của người dùng (tên hiển thị, avatar, email, mật khẩu)."""
    if not user_id:
        raise ValueError(gettext("Invalid user ID."))

    users = get_collection("users")
    query_id = _to_object_id(user_id) or user_id
    user = users.find_one({"_id": query_id})
    if not user:
        raise ValueError(gettext("User information not found."))

    set_fields = {}
    now = _now()

    if full_name is not None:
        clean_name = full_name.strip()
        if clean_name:
            set_fields["full_name"] = clean_name

    if avatar_url is not None:
        set_fields["avatar_url"] = avatar_url.strip()

    if email is not None:
        clean_email = email.strip().lower()
        if not clean_email or "@" not in clean_email or "." not in clean_email:
            raise ValueError(gettext("Invalid email format."))
        existing = users.find_one({"email": clean_email})
        if existing and str(existing.get("_id")) != str(user.get("_id")):
            raise ValueError(gettext("This email address is used by another account."))
        set_fields["email"] = clean_email

    if new_password:
        if not current_password:
            raise ValueError(gettext("Enter your current password to set a new one."))
        if not verify_password(current_password, user.get("hashed_password", "")):
            raise ValueError(gettext("Incorrect current password."))
        if len(new_password) < cfg.MIN_PASSWORD_CHARS:
            raise ValueError(gettext("The new password must be at least %(count)s characters long.") % {"count": cfg.MIN_PASSWORD_CHARS})
        set_fields["hashed_password"] = hash_password(new_password)

    if set_fields:
        set_fields["updated_at"] = now
        users.update_one({"_id": query_id}, {"$set": set_fields})
        user = users.find_one({"_id": query_id})

    return _public_user(user)


def update_user_personalization(
    user_id: str | ObjectId,
    *,
    base_style: str | None = None,
    custom_instructions: str | None = None,
) -> dict:
    """Cập nhật cài đặt cá nhân hóa (base_style, custom_instructions) của người dùng."""
    if not user_id:
        raise ValueError(gettext("Invalid user ID."))

    users = get_collection("users")
    query_id = _to_object_id(user_id) or user_id
    user = users.find_one({"_id": query_id})
    if not user:
        raise ValueError(gettext("User information not found."))

    current = normalize_personalization(user.get("personalization"))
    if base_style is not None:
        clean_style = str(base_style).strip().lower()
        if clean_style not in VALID_BASE_STYLES:
            raise ValueError(
                f"Phong cách trả lời không hợp lệ. Chọn một trong: {', '.join(VALID_BASE_STYLES)}."
            )
        current["base_style"] = clean_style

    if custom_instructions is not None:
        current["custom_instructions"] = str(custom_instructions).strip()[:MAX_CUSTOM_INSTRUCTIONS_LEN]

    users.update_one(
        {"_id": query_id},
        {"$set": {"personalization": current, "updated_at": _now()}},
    )
    updated_user = users.find_one({"_id": query_id})
    return _public_user(updated_user)
