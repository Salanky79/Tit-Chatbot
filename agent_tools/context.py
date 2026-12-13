"""Request-scoped context shared by all agent tools."""

import config as cfg
from config import SUMMARY_RESULT_PREFIX, SUMMARY_RESULT_PREFIX_VI, SUMMARY_ERROR_PREFIX

from contextvars import ContextVar

_current_thread_id: ContextVar[str] = ContextVar("current_thread_id", default=cfg.DEFAULT_THREAD_ID)
_current_user_id: ContextVar[str] = ContextVar("current_user_id", default="")
_current_model_name: ContextVar[str] = ContextVar("current_model_name", default="")
_attachment_document_id: ContextVar[str] = ContextVar("attachment_document_id", default="")
_current_attachment_source: ContextVar[str] = ContextVar("current_attachment_source", default="")
_current_attachments: ContextVar[tuple[dict[str, str], ...]] = ContextVar("current_attachments", default=())
_current_project_id: ContextVar[str] = ContextVar("current_project_id", default="")
_current_project_chat_enabled: ContextVar[bool] = ContextVar("current_project_chat_enabled", default=False)
_current_project_instructions: ContextVar[str] = ContextVar("current_project_instructions", default="")
_current_project_context: ContextVar[str] = ContextVar("current_project_context", default="")
_current_personalization_style: ContextVar[str] = ContextVar("current_personalization_style", default=cfg.DEFAULT_BASE_STYLE)
_current_personalization_instructions: ContextVar[str] = ContextVar("current_personalization_instructions", default="")

# =============================================================================
# 01. Thiết lập user, thread, model và file đính kèm
# =============================================================================

def set_current_thread_id(thread_id: str) -> None:
    _current_thread_id.set(thread_id)


def set_current_user_id(user_id: str | None) -> None:
    _current_user_id.set(user_id or "")


def set_current_model_name(model_name: str | None) -> None:
    _current_model_name.set(model_name or "")


def set_current_attachment_source(source: str | None, document_id: str | None = None) -> None:
    """Identify the upload attached to this request, without changing access scope."""
    _current_attachment_source.set(source or "")
    _attachment_document_id.set(document_id or "")
    _current_attachments.set(())


def set_current_attachments(attachments: list[dict[str, str]]) -> None:
    """Keep this turn's verified uploads; retain the legacy single-upload getters."""
    _current_attachments.set(tuple(dict(item) for item in attachments))
    single = attachments[0] if len(attachments) == 1 else {}
    _current_attachment_source.set(single.get("source", ""))
    _attachment_document_id.set(single.get("document_id", ""))


def get_current_attachments(kind: str | None = None) -> list[dict[str, str]]:
    """Return copies so tools cannot mutate another consumer's request context."""
    return [dict(item) for item in _current_attachments.get() if kind is None or item["kind"] == kind]


def get_attachment_document_id() -> str:
    return _attachment_document_id.get()


def get_current_attachment_source() -> str:
    return _current_attachment_source.get()



# =============================================================================
# 02. Thiết lập phạm vi và prompt Project
# =============================================================================

def set_current_project(project_id: str | None) -> None:
    """Đặt phạm vi Project cho request agent hiện tại."""
    _current_project_id.set(project_id or "")
    _current_project_chat_enabled.set(bool(project_id))


def set_project_prompt_context(instructions: str | None, project_context: str | None) -> None:
    """Đặt Project Instructions và context dùng trong prompt."""
    _current_project_instructions.set(instructions or "")
    _current_project_context.set(project_context or "")



# =============================================================================
# 03. Đọc context của request
# =============================================================================

def get_current_thread_id() -> str:
    return _current_thread_id.get()


def get_current_user_id() -> str:
    return _current_user_id.get()


def get_current_model_name() -> str:
    return _current_model_name.get()


def get_current_project_id() -> str:
    """Lấy Project ID của request agent hiện tại."""
    return _current_project_id.get()


def is_project_chat() -> bool:
    """Cho biết request hiện tại có thuộc một Project hay không."""
    return _current_project_chat_enabled.get()


def get_current_project_instructions() -> str:
    """Lấy Project Instructions đã nạp cho request hiện tại."""
    return _current_project_instructions.get()


def get_current_project_context() -> str:
    """Lấy ngữ cảnh Project đã nạp cho request hiện tại."""
    return _current_project_context.get()



# =============================================================================
# 04. Thiết lập và đọc cá nhân hóa
# =============================================================================

def set_current_personalization(base_style: str | None = None, custom_instructions: str | None = None) -> None:
    """Đặt phong cách và hướng dẫn cá nhân cho request chat hiện tại."""
    _current_personalization_style.set((base_style or cfg.DEFAULT_BASE_STYLE).strip().lower() or "default")
    _current_personalization_instructions.set((custom_instructions or "").strip())


def get_current_personalization() -> dict[str, str]:
    """Lấy cấu hình cá nhân hóa (base_style, custom_instructions) của request hiện tại."""
    return {
        "base_style": _current_personalization_style.get(),
        "custom_instructions": _current_personalization_instructions.get(),
    }
