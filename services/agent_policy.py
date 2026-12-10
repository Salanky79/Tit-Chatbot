"""Request-local tool capabilities and authorization at the execution boundary."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from agent_tools.context import (
    get_current_agent_runtime, get_current_project_id, get_current_thread_id, get_current_user_id,
)
from services import plugin_actions
from plugins.notion import CREATE, APPEND
from storage.conversations import get_conversation
from storage.projects import get_membership
from storage.users import get_user_by_id


PERSONAL_MEMORY_TOOLS = frozenset({
    "remember_this", "get_user_memories", "update_memory_entry", "forget_memory_entry",
})
PROJECT_WRITE_TOOLS = frozenset({
    "remember_project_fact", "update_project_fact", "forget_project_fact",
})
IMAGE_WRITE_TOOLS = frozenset({"generate_image", "edit_uploaded_image"})
NOTION_TOOLS = frozenset({"prepare_notion_page", "prepare_notion_append"})
NOTION_REMOTE_NAMES = {"prepare_notion_page": CREATE, "prepare_notion_append": APPEND}
DEPENDENCIES = {
    "update_memory_entry": "get_user_memories", "forget_memory_entry": "get_user_memories",
    "update_project_fact": "search_project_facts", "forget_project_fact": "search_project_facts",
}


@dataclass(frozen=True)
class ToolPolicy:
    allowed_names: frozenset[str]


@dataclass
class TurnRuntime:
    """One holder per HTTP request, shared through copied ContextVars, never checkpointed."""
    user_id: str
    thread_id: str
    project_id: str
    user_message: str
    policy: ToolPolicy | None = None


def eligible_tools(tools: Sequence[BaseTool], turn: TurnRuntime) -> list[BaseTool]:
    """Read current server-side identity/membership. Missing or stale scope fails closed."""
    conversation = get_conversation(turn.thread_id)
    if not conversation or str(conversation.get("project_id") or "") != turn.project_id:
        return []
    if turn.user_id:
        user = get_user_by_id(turn.user_id)
        if not user or not user.get("is_active", True):
            return []
    elif conversation.get("user_id"):
        return []
    role = ""
    if turn.project_id:
        membership = get_membership(turn.project_id, turn.user_id)
        if not membership:
            return []
        role = membership.get("role", "")
    elif str(conversation.get("user_id") or "") != turn.user_id:
        return []

    blocked = set()
    if turn.project_id or not turn.user_id:
        blocked.update(PERSONAL_MEMORY_TOOLS)
    if not turn.project_id:
        blocked.update(PROJECT_WRITE_TOOLS | {"search_project_facts"})
    if turn.project_id and role not in {"owner", "editor"}:
        blocked.update(PROJECT_WRITE_TOOLS | IMAGE_WRITE_TOOLS)
    if not turn.user_id:
        blocked.update(IMAGE_WRITE_TOOLS)

    connection = plugin_actions.current_runtime.get()
    if not connection or (connection.user_id, connection.thread_id, connection.project_id) != (
        turn.user_id, turn.thread_id, turn.project_id,
    ):
        blocked.update(NOTION_TOOLS)
    elif any(tool.name in NOTION_TOOLS for tool in tools):
        try:
            plugin_actions.checked_connection(turn.user_id, turn.thread_id, turn.project_id,
                                              connection.connection_version)
        except Exception:
            blocked.update(NOTION_TOOLS)
        else:
            blocked.update(name for name, remote in NOTION_REMOTE_NAMES.items()
                           if remote not in connection.schemas)
    return [tool for tool in tools if tool.name not in blocked]


def with_dependencies(selected: set[str], eligible: set[str]) -> frozenset[str]:
    """Add mandatory reads, without turning dependencies into privilege escalation."""
    if not selected <= eligible:
        raise ValueError("Tool selection included an unavailable tool")
    required = {DEPENDENCIES[name] for name in selected if name in DEPENDENCIES}
    if not required <= eligible:
        raise ValueError("A required memory retrieval tool is unavailable")
    return frozenset(selected | required)


def guard_tool_call(request: Any, execute: Any) -> ToolMessage:
    """ToolNode hook: called for each item in a batch, before executing any tool body."""
    turn = get_current_agent_runtime()
    name = request.tool_call["name"]
    permitted = bool(
        turn and turn.policy and name in turn.policy.allowed_names and request.tool
        and (turn.user_id, turn.thread_id, turn.project_id) == (
            get_current_user_id(), get_current_thread_id(), get_current_project_id(),
        )
    )
    if permitted:
        try:
            permitted = bool(eligible_tools([request.tool], turn))
        except Exception:
            permitted = False
    if not permitted:
        return ToolMessage(
            content="This tool is not authorized for the current request. Do not retry or bypass this restriction.",
            name=name, tool_call_id=request.tool_call["id"], status="error",
            artifact={"kind": "tool_policy_denial"},
        )
    return execute(request)
