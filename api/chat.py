from __future__ import annotations

from config import N_
from services.localization.i18n import gettext

import config as cfg
import contextvars
import json
import logging
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from agent_tools.context import set_current_attachment_source, set_current_attachments
from services.documents.rag import resolve_chat_attachments
from services.llm.token_limit_handler import is_authentication_error, is_account_access_error, provider_error_code
from starlette.concurrency import run_in_threadpool
from services.integrations import plugin_actions
from storage import plugins as plugin_store
from plugins.errors import PluginError

from api.compat import AppValueProxy, app_callable, app_value
from storage.projects import get_membership, get_project
from services.chat.project_context import build_project_context
from api.dependencies import (
    FOLLOWUPS_ENABLED,
    _can_access_conversation,
    create_or_update_conversation,
    generate_followup_questions,
    get_agent,
    get_conversation,
    get_current_user,
    handle_partial_stream,
    is_daily_token_limit,
    is_rate_limit,
    normalize_model_name,
    resolve_request_language,
    save_chat_message,
    set_current_language,
    set_current_model_name,
    set_current_personalization,
    set_current_project,
    set_project_prompt_context,
    set_current_thread_id,
    set_current_user_id,
)

router = APIRouter()

set_current_thread_id = app_callable('set_current_thread_id', set_current_thread_id)
set_current_user_id = app_callable('set_current_user_id', set_current_user_id)
set_current_model_name = app_callable('set_current_model_name', set_current_model_name)
set_current_personalization = app_callable('set_current_personalization', set_current_personalization)
set_current_language = app_callable('set_current_language', set_current_language)
save_chat_message = app_callable('save_chat_message', save_chat_message)
is_daily_token_limit = app_callable('is_daily_token_limit', is_daily_token_limit)
handle_partial_stream = app_callable('handle_partial_stream', handle_partial_stream)
is_rate_limit = app_callable('is_rate_limit', is_rate_limit)
normalize_model_name = app_callable('normalize_model_name', normalize_model_name)
get_current_user = app_callable('get_current_user', get_current_user)
get_conversation = app_callable('get_conversation', get_conversation)
_can_access_conversation = app_callable('_can_access_conversation', _can_access_conversation)
get_agent = app_callable('get_agent', get_agent)
create_or_update_conversation = app_callable('create_or_update_conversation', create_or_update_conversation)
resolve_request_language = app_callable('resolve_request_language', resolve_request_language)
generate_followup_questions = app_callable('generate_followup_questions', generate_followup_questions)
logger = AppValueProxy("logger", logging.getLogger("app"))
FOLLOWUPS_ENABLED = AppValueProxy("FOLLOWUPS_ENABLED", FOLLOWUPS_ENABLED)


# =============================================================================
# 01. Nhận diện dữ liệu đầu vào và định dạng SSE
# =============================================================================

def _looks_like_image(contents: bytes, suffix: str) -> bool:
    if suffix in {".jpg", ".jpeg"}:
        return contents.startswith(b"\xff\xd8\xff")
    if suffix == ".png":
        return contents.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix == ".webp":
        return len(contents) >= 12 and contents[:4] == b"RIFF" and contents[8:12] == b"WEBP"
    return False


def sse_data(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"



# =============================================================================
# 02. Lọc nội dung và tách reasoning khỏi câu trả lời
# =============================================================================

def should_stream_chunk(chunk: Any, metadata: dict[str, Any] | None) -> bool:
    """
    This prevents raw tool/search/RAG JSON from appearing in the frontend.

    We only stream normal AI text chunks.
    We do NOT stream:
    - ToolMessage
    - messages from tool nodes
    - tool call chunks
    - raw tool outputs
    """

    metadata = metadata or {}

    node_name = str(metadata.get("langgraph_node", "")).lower()

    if "tool" in node_name:
        return False

    if isinstance(chunk, ToolMessage):
        return False

    if not isinstance(chunk, (AIMessage, AIMessageChunk)):
        return False

    if getattr(chunk, "tool_calls", None):
        return False

    if getattr(chunk, "invalid_tool_calls", None):
        return False

    additional_kwargs = getattr(chunk, "additional_kwargs", {}) or {}

    if additional_kwargs.get("tool_calls"):
        return False

    return True

# lấy reasoning từ chunk stream của LLM nếu model trả riêng, hoặc từ thẻ <think>...</think> trong chunk.content
def extract_reasoning_from_chunk(chunk: Any) -> str:
    """Trích xuất chuỗi suy luận (reasoning) từ chunk stream của LLM nếu model trả riêng."""
    additional_kwargs = getattr(chunk, "additional_kwargs", None) or {}
    reasoning = additional_kwargs.get("reasoning_content") or additional_kwargs.get("reasoning")
    if isinstance(reasoning, str) and reasoning:
        return reasoning

    content = getattr(chunk, "content", None)
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in {"thinking", "reasoning"}:
                text = item.get("thinking") or item.get("reasoning") or item.get("text")
                if isinstance(text, str) and text:
                    parts.append(text)
        return "".join(parts)
    return ""


class _ReasoningTagSplitter:
    """Tách thẻ <think>...</think> khi model trả reasoning thô lẫn vào chunk.content."""

    _OPEN_TAG = "<think>"
    _CLOSE_TAG = "</think>"

    def __init__(self) -> None:
        self._in_think = False
        self._buffer = ""

    @staticmethod
    def _hold_partial_suffix(text: str, tag: str) -> tuple[str, str]:
        """Giữ lại phần đuôi nếu khớp tiền tố của tag mở/đóng để đợi chunk kế tiếp."""
        max_len = min(len(text), len(tag) - 1)
        for length in range(max_len, 0, -1):
            if tag.startswith(text[-length:]):
                return text[:-length], text[-length:]
        return text, ""

    def feed(self, text: str) -> tuple[str, str]:
        """Nhận một đoạn text stream và tách thành cặp (reasoning_part, answer_part)."""
        if not text:
            return "", ""
        self._buffer += text
        reasoning_parts: list[str] = []
        answer_parts: list[str] = []

        while self._buffer:
            if not self._in_think:
                idx = self._buffer.find(self._OPEN_TAG)
                if idx != -1:
                    if idx > 0:
                        answer_parts.append(self._buffer[:idx])
                    self._buffer = self._buffer[idx + len(self._OPEN_TAG):]
                    self._in_think = True
                    continue
                emit, rest = self._hold_partial_suffix(self._buffer, self._OPEN_TAG)
                if emit:
                    answer_parts.append(emit)
                self._buffer = rest
                break
            else:
                idx = self._buffer.find(self._CLOSE_TAG)
                if idx != -1:
                    if idx > 0:
                        reasoning_parts.append(self._buffer[:idx])
                    self._buffer = self._buffer[idx + len(self._CLOSE_TAG):]
                    self._in_think = False
                    continue
                emit, rest = self._hold_partial_suffix(self._buffer, self._CLOSE_TAG)
                if emit:
                    reasoning_parts.append(emit)
                self._buffer = rest
                break

        return "".join(reasoning_parts), "".join(answer_parts)

    def flush(self) -> tuple[str, str]:
        """Đẩy nốt phần buffer còn lại khi luồng stream kết thúc."""
        if not self._buffer:
            return "", ""
        leftover = self._buffer
        self._buffer = ""
        if self._in_think:
            self._in_think = False
            return leftover, ""
        return "", leftover


def extract_text_from_chunk(chunk: Any) -> str:
    content = getattr(chunk, "content", "")

    if not content:
        return ""

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        text_parts = []

        for item in content:
            if isinstance(item, str):
                text_parts.append(item)

            elif isinstance(item, dict):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    text_parts.append(item["text"])
                elif isinstance(item.get("text"), str):
                    text_parts.append(item["text"])
                elif isinstance(item.get("content"), str):
                    text_parts.append(item["content"])

        return "".join(text_parts)

    return ""



# =============================================================================
# 03. Thiết lập context theo request
# =============================================================================

def _apply_chat_context(
    *,
    thread_id: str,
    user_id: str | None,
    selected_model: str,
    user_lang: str,
    project_id: str | None,
    project_instructions: str,
    project_context: str,
    personalization: dict[str, Any] | None,
    attachment_source: str = "",
    attachment_document_id: str = "",
    attachments: list[dict[str, str]] | None = None,
) -> None:
    """Thiết lập toàn bộ ContextVar cho request chat hiện tại."""
    set_current_thread_id(thread_id)
    set_current_attachment_source(attachment_source, attachment_document_id)
    if attachments is not None:
        set_current_attachments(attachments)
    set_current_user_id(user_id or "")
    set_current_model_name(selected_model)
    set_current_language(user_lang)
    set_current_project(project_id)
    set_project_prompt_context(project_instructions, project_context)
    pers = personalization or {}
    set_current_personalization(pers.get("base_style"), pers.get("custom_instructions"))



# =============================================================================
# 04. Phát stream và lưu kết quả
# =============================================================================

def _chat_event_generator(
    agent: Any,
    thread_id: str,
    user_id: str | None,
    user_message: str,
    selected_model: str,
    config: dict[str, Any],
    user_lang: str = cfg.DEFAULT_LANGUAGE,
    project_id: str | None = None,
    project_instructions: str = "",
    project_context: str = "",
    personalization: dict[str, Any] | None = None,
    attachment_source: str = "",
    attachment_document_id: str = "",
    plugin_runtimes: dict[str, plugin_actions.Runtime] | None = None,
    input_messages: list | None = None,
    attachments: list[dict[str, str]] | None = None,
) -> Iterator[str]:
    """Stream câu trả lời và giữ ContextVar xuyên suốt mọi lần yield qua threadpool."""

    # sao chép context hiện tại để chạy trong threadpool, tránh mất context khi yield ra StreamingResponse
    stream_ctx = contextvars.copy_context()
    stream_ctx.run(plugin_actions.current_runtimes.set, plugin_runtimes or {})
    stream_ctx.run(
        _apply_chat_context, # gọi các hàm thiết lập ContextVar trong context của threadpool
        thread_id=thread_id,
        user_id=user_id,
        selected_model=selected_model,
        user_lang=user_lang,
        project_id=project_id,
        project_instructions=project_instructions,
        project_context=project_context,
        personalization=personalization,
        attachment_source=attachment_source,
        attachment_document_id=attachment_document_id,
        attachments=attachments,
    )

    final_answer = "" #tích lũy câu trả lời cuối cùng để lưu vào DB, reasoning sẽ không lưu vào DB
    image_results = []
    reasoning_splitter = _ReasoningTagSplitter() # tách thẻ <think>...</think> nếu model trả reasoning lẫn vào chunk.content
    stream_sentinel = object() # Một object đánh dấu "hết iterator" dùng làm giá trị fallback cho hàm next(stream_iter, stream_sentinel)

    try:
        inputs = {
            "messages": input_messages if input_messages is not None else [
                HumanMessage(content=user_message) #Khi chạy, LangGraph tự nạp lịch sử cũ của thread_id từ MongoDB rồi dùng add_messages nối HumanMessage mới này vào cuối.
            ]
        }

        # Khởi tạo iterator stream
        stream_iter = stream_ctx.run(
            # từng phần output LLM + sự kiện tiến trình do tool phát bằng write_stream_event()
            lambda: iter(agent.stream(inputs, config=config, stream_mode=["messages", "custom"]))
        )
        while True:
            item = stream_ctx.run(next, stream_iter, stream_sentinel) #trả về stream_sentinel nếu iterator hết, tránh StopIteration exception
            if item is stream_sentinel:
                break
            # loại sự kiện VD: ("custom", {"image_progress": {...}}) hoặc ("messages", (chunk, metadata))
            mode, payload = item
            if mode == "custom":
                if isinstance(payload, dict):
                    for event in ("image_progress", "image_complete", "image_error"):
                        if event in payload:
                            if event == "image_complete":
                                image_results.append(payload[event])
                            yield sse_data({event: payload[event]})
                continue
            # Keep compatibility with message-only iterators used by integrations.
            chunk, metadata = payload if mode == "messages" else item

            if plugin_runtimes and isinstance(chunk, ToolMessage) and isinstance(chunk.artifact, dict):
                action_id = chunk.artifact.get("plugin_action")
                if action_id:
                    plugin_actions.bind_continuation(action_id, user_id, thread_id, chunk, selected_model)
                    yield sse_data({"plugin_event": {"plugin": chunk.artifact["plugin"],
                                                    "status": "pending", "action_id": action_id}})
            if not should_stream_chunk(chunk, metadata):
                continue

            # bắn reasoning và token ra frontend theo từng chunk, reasoning sẽ không lưu vào DB
            parsed_reasoning = extract_reasoning_from_chunk(chunk)
            raw_text = extract_text_from_chunk(chunk)
            tag_reasoning, token = reasoning_splitter.feed(raw_text) if raw_text else ("", "")

            reasoning_token = parsed_reasoning + tag_reasoning
            if reasoning_token:
                # Chỉ stream reasoning live ra frontend; không lưu vào final_answer hay DB.
                yield sse_data({"reasoning": reasoning_token})

            if token:
                final_answer += token
                yield sse_data({"token": token})

        rem_reasoning, rem_token = reasoning_splitter.flush()
        if rem_reasoning:
            yield sse_data({"reasoning": rem_reasoning})
        if rem_token:
            final_answer += rem_token
            yield sse_data({"token": rem_token})

        # LLM streams in mixed tool batches may omit an image. Preserve its trusted
        # links both live and in chat history, without streaming the image twice.
        for result in image_results:
            if result.get("url") and result["url"] not in final_answer:
                suffix = "\n\n" + result["content"]
                final_answer += suffix
                yield sse_data({"token": suffix})
        if final_answer.strip():
            save_chat_message(thread_id, "assistant", final_answer, user_id=user_id)
    except Exception as e:
        err_str = str(e)

        # =========================================================================
        # XỬ LÝ CHẠM TRẦN TOKEN NGÀY (TPD): KHÔNG VỨT LỖI ĐỎ RA MÀN HÌNH
        # In kết quả đang làm dở + gắn thông báo nhẹ nhàng + lưu vào DB
        # =========================================================================
        if is_daily_token_limit(e):
            logger.warning(
                f"[DailyTokenLimit] Model '{selected_model}' hit daily limit during stream. "
                f"Recovering partial answer (length: {len(final_answer)} chars)."
            )
            full_message = stream_ctx.run(handle_partial_stream, final_answer, selected_model)

            # Nếu trước đó đã stream một phần ra màn hình -> chỉ cần stream phần thông báo đuôi
            if final_answer.strip():
                notice_suffix = full_message[len(final_answer):]
                if notice_suffix:
                    yield sse_data({"token": notice_suffix})
            else:
                # Nếu chưa sinh được chữ nào -> stream toàn bộ câu thông báo lịch sự
                yield sse_data({"token": full_message})

            # Lưu toàn bộ tin nhắn đã cứu hộ vào DB để người dùng không bị mất nội dung
            try:
                save_chat_message(thread_id, "assistant", full_message, user_id=user_id)
            except Exception as save_err:
                logger.error(f"Failed to save partial message: {save_err}")

        else:
            is_model_unavailable = (
                provider_error_code(e) == "model_not_found"
                or "model_not_found" in err_str
                or "does not exist or you do not have access to it" in err_str
            )

            if is_authentication_error(e):
                logger.error("[OpenAIAuthentication] The configured API key was rejected.")
                err_msg = gettext("OpenAI authentication failed. Ask the administrator to check the server API key.")
            elif is_account_access_error(e):
                logger.error("[OpenAIAccess] The account cannot access the requested API resource.")
                err_msg = gettext("OpenAI access was denied. Ask the administrator to check the account permissions.")
            elif is_rate_limit(e):
                logger.error(f"[RateLimit] Model '{selected_model}' hit an OpenAI rate limit: {e}")
                err_msg = gettext(
                    "⚠️ Model '%(model)s' has temporarily reached an OpenAI rate limit. Please try again later."
                ) % {"model": selected_model}
            elif is_model_unavailable:
                logger.error(f"[ModelUnavailable] OpenAI model '{selected_model}' is inaccessible: {e}")
                err_msg = gettext(
                    "⚠️ OpenAI model '%(model)s' is unavailable or inaccessible to the server API key."
                ) % {"model": selected_model}
            else:
                logger.error(f"[ChatError] Error during chat streaming: {e}")
                err_msg = gettext("The chat response could not be completed.")
            if final_answer.strip():
                suffix = "\n\n---\n" + err_msg
                yield sse_data({"token": suffix})
                try:
                    save_chat_message(thread_id, "assistant", final_answer + suffix, user_id=user_id)
                except Exception:
                    logger.exception("Failed to save interrupted response.")
            else:
                yield sse_data({"error": err_msg})

    # Kết thúc stream ngay lập tức khi chatbot trả lời xong (0ms delay cho người dùng)
    yield sse_data({"done": True})



# =============================================================================
# 05. Endpoint chat: xác thực, nạp context và gọi agent
# =============================================================================

@router.post("/chat/stream")
async def chat_stream(request: Request):
    """Xác thực scope Project, lưu user turn và bắt đầu stream chat."""
    try:
        data = await request.json()
    except Exception:
        return JSONResponse(
            {"error": gettext("Invalid JSON body.")},
            status_code=400
        )

    user_message = data.get("message", "")
    attachment_source = data.get("attachment_source") or ""
    attachment_document_id = data.get("attachment_document_id") or ""
    if not isinstance(attachment_source, str) or not isinstance(attachment_document_id, str):
        return JSONResponse({"error": gettext("Invalid attachment source.")}, status_code=400)
    attachments = data.get("attachments")
    if attachments is not None and (
        not isinstance(attachments, list) or any(
            not isinstance(item, dict)
            or not isinstance(item.get("document_id"), str) or not item["document_id"].strip()
            or not isinstance(item.get("source", ""), str)
            for item in attachments
        )
    ):
        return JSONResponse({"error": gettext("Invalid attachment source.")}, status_code=400)
    thread_id = data.get("thread_id", cfg.DEFAULT_THREAD_ID)
    selected_model = normalize_model_name(data.get("model", cfg.CHAT_MODEL))

    if not user_message.strip():
        return JSONResponse(
            {"error": gettext("Message is required.")},
            status_code=400
        )

    # Kiểm tra quyền truy cập user và project
    user = get_current_user(request)
    user_id = user["id"] if user else None
    project_id = (data.get("project_id") or "").strip() or None

    # Kiểm tra quyền sở hữu cuộc trò chuyện nếu thread_id đã tồn tại
    conv = get_conversation(thread_id)
    if not _can_access_conversation(conv, user):
        return JSONResponse(
            {"error": gettext("You do not have permission to send messages in this conversation.")},
            status_code=403
        )

    if conv and conv.get("project_id"):
        existing_project_id = str(conv.get("project_id"))
        if project_id and project_id != existing_project_id:
            return JSONResponse({"error": gettext("Conversation is linked to another project.")}, status_code=403)
        project_id = existing_project_id

    project_instructions = ""
    project_context = ""
    if project_id:
        if not user:
            return JSONResponse({"error": gettext("Sign in to use project chats.")}, status_code=401)
        membership = get_membership(project_id, user_id)
        project = get_project(project_id)
        if not membership or not project:
            return JSONResponse({"error": gettext("Project not found or access denied.")}, status_code=404)
        if conv and not conv.get("project_id"):
            return JSONResponse({"error": gettext("This conversation is not part of that project.")}, status_code=403)
        project_instructions = project.get("instructions", "")
        project_context = build_project_context(project_id, thread_id, user_message)

    if attachments is not None:
        try:
            attachments = await run_in_threadpool(
                resolve_chat_attachments, attachments, thread_id, user_id, project_id,
            )
        except ValueError:
            return JSONResponse({"error": gettext("An attachment is unavailable or not ready in this conversation.")}, status_code=400)

    is_temporary = bool(data.get("is_temporary", False)) #temporary chat
    if project_id and is_temporary:
        return JSONResponse({"error": gettext("Temporary chat is unavailable inside a project.")}, status_code=400)
    if not is_temporary and conv and conv.get("is_temporary"):
        is_temporary = True

    create_or_update_conversation(
        thread_id, user_message, user_id=user_id,
        is_temporary=is_temporary, project_id=project_id,
    )
    runtimes = await run_in_threadpool(plugin_actions.load_runtimes, user_id, thread_id, project_id or "")
    agent = get_agent(selected_model, tuple(runtimes))
    save_chat_message(thread_id, "user", user_message, user_id=user_id)

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    user_lang = resolve_request_language(request.headers)
    personalization = user.get("personalization") if user else None
    _apply_chat_context(
        thread_id=thread_id,
        user_id=user_id,
        selected_model=selected_model,
        user_lang=user_lang,
        project_id=project_id,
        project_instructions=project_instructions,
        project_context=project_context,
        personalization=personalization,
        attachment_source=attachment_source,
        attachment_document_id=attachment_document_id,
        attachments=attachments,
    )

    return StreamingResponse(
        _chat_event_generator(
            plugin_runtimes=runtimes,
            agent=agent,
            thread_id=thread_id,
            user_id=user_id,
            user_message=user_message,
            selected_model=selected_model,
            config=config,
            user_lang=user_lang,
            project_id=project_id,
            project_instructions=project_instructions,
            project_context=project_context,
            personalization=personalization,
            attachment_source=attachment_source,
            attachment_document_id=attachment_document_id,
            attachments=attachments,
        ), # trả lại từng phần token và reasoning cho frontend qua SSE
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )
# _chat_event_generator(...) chỉ đóng gói tất cả tham số (agent, thread_id, user_message...) thành một generator object chưa chạy, rồi đưa cho StreamingResponse.
# Sau khi chat_stream return xong, Starlette/FastAPI mới bắt đầu bấm Play bằng cách gọi next(generator) lặp đi lặp lại

# =============================================================================
# 06. Schema và endpoint câu hỏi gợi ý
# =============================================================================

@router.post("/chat/plugin-actions/{action_id}/resume")
async def resume_plugin_action(action_id: str, request: Request):
    from bson import ObjectId
    from api.plugins import actor

    user_id = actor(request)
    user = get_current_user(request)
    if not ObjectId.is_valid(action_id):
        raise PluginError(N_("This approved result is no longer available."))
    collection = plugin_store.get_collection("plugin_actions")
    key = {"_id": ObjectId(action_id), "user_id": ObjectId(user_id), "status": "completed",
           "kind": "read", "expires_at": {"$gt": plugin_store.now()}}
    row = collection.find_one(key)
    if not row or not row.get("tool_result") or not row.get("continuation"):
        raise PluginError(N_("This approved result is no longer available."))
    project_id = str(row["project_id"] or "")
    ctx = plugin_actions.Runtime(user_id, row["thread_id"], project_id, row["connection_version"], row["plugin_id"])
    plugin_actions.checked_connection(ctx)
    continuation = row["continuation"]
    selected_model = normalize_model_name(continuation["model"])
    runtimes = await run_in_threadpool(plugin_actions.load_runtimes, user_id, ctx.thread_id, project_id)
    agent = get_agent(selected_model, tuple(runtimes))
    config = {"configurable": {"thread_id": ctx.thread_id}}
    state = await run_in_threadpool(agent.get_state, config)
    messages = state.values.get("messages", [])
    latest_user = max((i for i, message in enumerate(messages) if isinstance(message, HumanMessage)), default=-1)
    pending = next((message for message in messages[latest_user + 1:]
                    if isinstance(message, ToolMessage) and message.id == continuation["message_id"]
                    and message.tool_call_id == continuation["tool_call_id"]), None)
    if not pending:
        raise PluginError(N_("The conversation has moved on. Ask again using the approved result."))
    claimed = collection.update_one({**key, "continuation.resumed": False}, {"$set": {"continuation.resumed": True}})
    if not claimed.modified_count:
        raise PluginError(N_("This approved result was already continued."))
    replacement = pending.model_copy(update={"content": row["tool_result"], "artifact": {}})
    return StreamingResponse(_chat_event_generator(
        agent, ctx.thread_id, user_id, "", selected_model, config,
        project_id=project_id or None, plugin_runtimes=runtimes, input_messages=[replacement],
        project_instructions=(get_project(project_id) or {}).get("instructions", "") if project_id else "",
        personalization=user.get("personalization"), user_lang=resolve_request_language(request.headers),
    ), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


class FollowupRequest(BaseModel):
    user_message: str = ""
    assistant_answer: str = ""
    model: str = cfg.CHAT_MODEL

# Native Async follow-up generation endpoint: không chặn luồng chính, trả về gợi ý tiếp theo (Follow-up Suggestions) cho người dùng.
@router.post("/chat/followups")
async def chat_followups(payload: FollowupRequest):
    """Sinh câu hỏi gợi ý tiếp theo (Follow-up Suggestions).

    - Gọi service Native Async để chờ API LLM mà không chiếm worker thread.
    - Không chặn luồng trả lời chính (/chat/stream), giúp giảm thời gian chờ của người dùng về 0ms.
    """
    if not FOLLOWUPS_ENABLED:
        return {"success": True, "suggestions": []}

    # Kiểm tra dữ liệu đầu vào dùng cho sinh gợi ý: nếu thiếu câu hỏi hoặc câu trả lời thì không sinh gợi ý
    # payload là một đối tượng FollowupRequest được FastAPI tự động parse từ JSON body của request.
    user_message = (payload.user_message or "").strip()
    assistant_answer = (payload.assistant_answer or "").strip()
    selected_model = cfg.FOLLOWUP_MODEL

    # Kiểm tra ngữ cảnh: nếu thiếu câu hỏi hoặc câu trả lời thì không sinh gợi ý
    if not user_message or not assistant_answer:
        return {"success": True, "suggestions": []}

    try: # Gọi service Native Async để sinh câu hỏi gợi ý tiếp theo (Follow-up Suggestions) mà không chặn luồng chính.
        questions = await generate_followup_questions(
            user_message=user_message,
            assistant_answer=assistant_answer,
            model_name=selected_model,
        )
        return {
            "success": True,
            "suggestions": questions if len(questions) == cfg.FOLLOWUP_COUNT else []
        }
    except Exception as exc:
        logger.warning(f"Parallel follow-up generation failed: {exc}")
        return {"success": False, "suggestions": []}
