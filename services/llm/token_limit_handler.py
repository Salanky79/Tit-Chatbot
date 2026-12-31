"""Provider error classification and partial-result formatting.

Request retries, retry delays and backoff are handled by the OpenAI SDK.
Legacy quota helper names remain for summary checkpoint compatibility.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Sequence

from services.localization.language import is_vietnamese



# Error details


def _exception_chain(error: BaseException) -> Iterator[BaseException]:
    """Walk wrapped exceptions safely, including unusual cyclic cause/context links."""
    pending = [error]
    seen_ids: set[int] = set()
    while pending:
        current = pending.pop()
        current_id = id(current)
        if current_id in seen_ids: # tránh lặp vô hạn nếu có vòng lặp trong __cause__ hoặc __context__
            continue
        seen_ids.add(current_id)
        yield current
        # Prefer explicit cause while still checking context for provider details.
        if current.__context__ is not None:
            pending.append(current.__context__)
        if current.__cause__ is not None:
            pending.append(current.__cause__)


def _exception_text(error: BaseException | str) -> str:
    if isinstance(error, BaseException):
        return " ".join(str(item) for item in _exception_chain(error)).lower()
    return str(error).lower()


# Error classification after SDK retries


def _has_daily_limit_marker(error: BaseException | str) -> bool:
    text = _exception_text(error)
    return any(marker in text for marker in (
        "tokens per day", "tpd", "daily", "per day", "quota_exceeded", "insufficient_quota",
        "credit_balance_exhausted", "spend_limit_exceeded", "organization_usage_limit_exceeded",
    )) or provider_error_code(error) in {
        "insufficient_quota", "quota_exceeded", "credit_balance_exhausted",
        "organization_spend_limit_exceeded", "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded", "organization_usage_limit_exceeded",
    }


def provider_error_code(error: BaseException | str) -> str:
    """Read the SDK's structured error body, including wrapped provider errors."""
    if not isinstance(error, BaseException):
        return ""
    for item in _exception_chain(error):
        body = getattr(item, "body", None)
        if isinstance(body, dict):
            details = body.get("error", body)
            if isinstance(details, dict):
                code = details.get("code") or details.get("type")
                if code:
                    return str(code)
        code = getattr(item, "code", None)
        if code:
            return str(code)
    return ""


def _has_status(error: BaseException, statuses: set[int]) -> bool:
    return any(
        getattr(item, "status_code", None) in statuses
        or getattr(getattr(item, "response", None), "status_code", None) in statuses
        for item in _exception_chain(error)
    )


def is_authentication_error(error: BaseException) -> bool:
    return _has_status(error, {401}) or provider_error_code(error) == "invalid_api_key"


def is_account_access_error(error: BaseException) -> bool:
    """Key, account permissions and billing errors cannot be fixed by another model."""
    return is_authentication_error(error) or _has_status(error, {403}) or _has_daily_limit_marker(error)


def can_fallback_model(error: BaseException) -> bool:
    """Only transient provider failures or an unavailable model allow a downgrade."""
    if is_account_access_error(error):
        return False
    from openai import APIConnectionError
    text = _exception_text(error)
    return (
        _is_rate_limit_exception(error)
        or isinstance(error, APIConnectionError)
        or _has_status(error, {404, 408, 500, 502, 503, 504})
        or provider_error_code(error) == "model_not_found"
        or "model_not_found" in text
    )


def _is_rate_limit_exception(error: BaseException | str) -> bool:
    text = _exception_text(error)
    if any(marker in text for marker in (
        "429", "rate_limit_exceeded", "tokens per minute", "tokens per day",
        "tpm", "tpd", "rate limit", "ratelimit",
    )):
        return True
    return isinstance(error, BaseException) and any(
        getattr(item, "status_code", None) == 429
        or getattr(getattr(item, "response", None), "status_code", None) == 429
        for item in _exception_chain(error)
    )


def is_daily_token_limit(exc: Exception | str) -> bool:
    """Recognize explicit quota, credit and spend limits; never infer them from delay."""
    return _has_daily_limit_marker(exc)


def is_rate_limit(exc: Exception | str) -> bool:
    """Check provider rate limits independently of the SDK exception class."""
    return _is_rate_limit_exception(exc)


# User-facing notices and partial results


def format_tool_display_name(tool_name: str) -> str:
    """Format technical tool identifiers (snake_case) into a clean, human-readable display string.

    Tự động chuẩn hóa mọi tên tool (ví dụ 'analyze_uploaded_image' -> 'Analyze Uploaded Image'),
    không cần duy trì bất kỳ từ điển hardcode nào, hỗ trợ không giới hạn số lượng công cụ.
    """
    clean = (tool_name or "").strip().replace("_", " ").strip()
    return clean.title() if clean else "Tool"


class DailyTokenLimitInterrupted(Exception):
    """Exception mang theo kết quả của các nhóm đã hoàn thành trước khi chạm trần token ngày."""

    def __init__(
        self,
        completed_groups: list[tuple[int, str]],
        total_groups: int,
        original_error: Exception | None = None,
    ) -> None:
        super().__init__(str(original_error or "Daily token limit reached"))
        self.completed_groups = completed_groups
        self.total_groups = total_groups
        self.original_error = original_error


def handle_partial_stream(
    accumulated_text: str,
    model_name: str,
    language: str | None = None,
) -> str:
    """Xử lý câu trả lời Stream chat đang làm dở khi chạm trần token ngày.

    - Tự động lấy ngôn ngữ từ ContextVar của request nếu không truyền tham số language.
    - Nếu đã có accumulated_text -> giữ nguyên và gắn thông báo đuôi.
    - Nếu accumulated_text rỗng -> hướng dẫn quản trị viên kiểm tra hạn mức/thanh toán.
    """
    is_vi = is_vietnamese(language)
    clean_accumulated = (accumulated_text or "").strip()

    if clean_accumulated:
        if is_vi:
            notice = (
                f"\n\n---\n"
                f"*⚠️ **Thông báo gián đoạn:** Câu trả lời tạm dừng do mô hình `{model_name}` "
                f"đã chạm hạn mức hoặc số dư của OpenAI API. "
                f"Phần nội dung phía trên là kết quả đã được xử lý thành công. "
                f"Quản trị viên cần kiểm tra hạn mức và thanh toán OpenAI trước khi thử lại.*"
            )
        else:
            notice = (
                f"\n\n---\n"
                f"*⚠️ **Notice:** The response was interrupted because model `{model_name}` "
                f"reached an OpenAI API quota or billing limit. "
                f"The content above is what was successfully generated. "
                f"The administrator should check OpenAI limits and billing before retrying.*"
            )
        return f"{clean_accumulated}{notice}"

    # Trường hợp chưa sinh được chữ nào
    if is_vi:
        return (
            f"*⚠️ **Thông báo:** Mô hình `{model_name}` không thể tiếp tục do hạn mức hoặc số dư OpenAI API. "
            f"Quản trị viên cần kiểm tra hạn mức và thanh toán OpenAI trước khi thử lại.*"
        )
    return (
        f"*⚠️ **Notice:** Model `{model_name}` cannot continue due to an OpenAI API quota or billing limit. "
        f"The administrator should check OpenAI limits and billing before retrying.*"
    )


def assemble_partial_summary(
    completed_groups: Sequence[tuple[int, str]], total_groups: int, filename: str = "",
    language: str | None = None, *, stage: str = "map", map_count: int = 0,
) -> str:
    """Describe source coverage separately from the pending synthesis."""
    vi = language == "Vietnamese" or is_vietnamese(None if language == "auto" else language)
    if stage.startswith("reduce:") or stage == "final":
        progress = (f"Đã đọc {map_count}/{map_count} nhóm, còn bước tổng hợp"
                    if vi else f"Read {map_count}/{map_count} groups, synthesis pending")
    else:
        done = len(completed_groups)
        progress = f"Đã xử lý {done}/{total_groups} nhóm" if vi else f"Processed {done}/{total_groups} groups"
    title = "Bản tóm tắt của" if vi else "Summary of"
    parts = [f'{title} "{filename}" ({progress})']
    section = "Phần" if vi else "Section"
    parts.extend(f"### {section} {i}/{total_groups}\n{text}" for i, text in sorted(completed_groups))
    parts.append("Đã chạm hạn mức hoặc số dư OpenAI API. Sau khi khắc phục hạn mức/thanh toán, bạn có thể yêu cầu tiếp tục."
                 if vi else "OpenAI quota or billing limit reached. Resume after the administrator resolves the limit or billing issue.")
    return "\n\n".join(parts)


def format_tool_limit_notice(
    tool_name: str,
    partial_info: str = "",
    language: str | None = None,
) -> str:
    """Tạo câu trả lời cứu trợ thân thiện khi các tool (Vision, RAG Search) gặp giới hạn ngày."""
    is_vi = is_vietnamese(language)
    clean_partial = partial_info.strip()
    display_tool = format_tool_display_name(tool_name)

    if is_vi:
        msg = (
            f"⚠️ Tính năng `{display_tool}` tạm thời không thể hoàn thành do mô hình "
            f"đã chạm hạn mức hoặc số dư OpenAI API. "
        )
        if clean_partial:
            msg += f"\n\nDưới đây là thông tin thu thập được trước khi gián đoạn:\n{clean_partial}"
        else:
            msg += "\n\nVui lòng nhờ quản trị viên kiểm tra hạn mức và thanh toán OpenAI trước khi thử lại."
        return msg

    msg = (
        f"⚠️ Feature `{display_tool}` could not complete because the model "
        f"reached an OpenAI API quota or billing limit. "
    )
    if clean_partial:
        msg += f"\n\nHere is the information gathered before interruption:\n{clean_partial}"
    else:
        msg += "\n\nAsk the administrator to check OpenAI limits and billing before retrying."
    return msg
