"""Two image tools sharing Cloudflare calls, authorization and progress events."""

import logging
from typing import Annotated
from uuid import uuid4

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.config import get_stream_writer
from langgraph.prebuilt import InjectedState

import config as cfg
from agent_tools.context import (
    get_attachment_document_id, get_current_attachment_source, get_current_project_id,
    get_current_thread_id, get_current_user_id,
    get_current_attachments,
)
from agent_tools.documents import _prefer_attached_uploads, _select_uploaded_name
from services.localization.i18n import gettext
from services.images.image_generation import check_image_permissions, generate_or_edit_image, save_generated_image
from services.documents.rag_client import get_image_record, list_uploaded_images

logger = logging.getLogger(__name__)


def _resolve_image(filename: str, state: dict) -> dict:
    """Prefer an explicit file, then this attachment, then the latest image result."""
    thread_id, user_id = get_current_thread_id(), get_current_user_id()
    scope = {"user_id": user_id, "project_id": get_current_project_id() or None}
    requested = filename.strip().strip('"\'')
    attachments = get_current_attachments("image")
    if not requested:
        document_id = get_attachment_document_id()
        if len(attachments) > 1:
            raise ValueError(gettext("Specify which image to edit, or attach the intended image."))
        if attachments:
            document_id = attachments[0]["document_id"]
        if not document_id:
            for message in reversed(state.get("messages", [])):
                artifact = getattr(message, "artifact", None)
                if isinstance(message, ToolMessage) and isinstance(artifact, dict) and (
                    artifact.get("kind") == "image_result" and artifact.get("status") == "completed"
                ):
                    document_id = artifact.get("document_id", "")
                    break
        if document_id:
            image = get_image_record(document_id, thread_id, **scope)
            if not image:
                raise ValueError(gettext("The selected image is no longer available in this scope."))
            return image
    images = list_uploaded_images(thread_id, **scope)
    images = _prefer_attached_uploads(images, requested, attachments)
    names = [image["source"] for image in images]
    selected, _ = _select_uploaded_name(
        names, requested, attached_source=get_current_attachment_source(),
        attached_sources=[item["source"] for item in attachments] if attachments else None,
    )
    candidates = [image for image in images if image["source"] == selected] if selected else []
    if len(candidates) != 1:
        raise ValueError(gettext("Specify which image to edit, or attach the intended image."))
    image = get_image_record(candidates[0]["document_id"], thread_id, **scope)
    if not image:
        raise ValueError(gettext("The selected image is no longer available in this scope."))
    return image


def _run_image_tool(prompt: str, state: dict, *, filename: str | None = None,
                    width: int | None = None, height: int | None = None,
                    aspect_ratio: str = "") -> tuple[str, dict]:
    """One terminal result per invocation, including safe failures and clarification."""
    operation_id = str(uuid4())
    operation = "edit" if filename is not None else "generate"
    writer = get_stream_writer() # hàm phát sự kiện của langgraph, dùng để gửi sự kiện tiến trình về cho client
    event = {"operation_id": operation_id, "operation": operation}
    artifact = {"kind": "image_result", "status": "error"}
    try:
        thread_id, user_id = get_current_thread_id(), get_current_user_id()
        project_id = get_current_project_id()
        check_image_permissions(thread_id, user_id, project_id)
        for message in reversed(state.get("messages", [])): # tránh gửi nhiều lần trong cùng một lượt chat, chỉ cho phép một lần gọi tool ảnh
            if isinstance(message, HumanMessage):
                break
            if isinstance(message, ToolMessage) and message.name in cfg.IMAGE_TOOL_NAMES:
                raise RuntimeError(gettext("An image request was already processed in this turn. Send a new message to request another."))
        writer({"image_progress": {**event, "stage": "preparing", "percent": cfg.IMAGE_PROGRESS_PREPARING}})
        image = _resolve_image(filename, state) if filename is not None else None
        writer({"image_progress": {**event, "stage": "processing", "percent": cfg.IMAGE_PROGRESS_PROCESSING}})
        contents = generate_or_edit_image(prompt, image["file_path"] if image else None,
                                          width=width, height=height, aspect_ratio=aspect_ratio)
        writer({"image_progress": {**event, "stage": "saving", "percent": cfg.IMAGE_PROGRESS_SAVING}})
        result = save_generated_image(contents, thread_id, user_id, project_id, edited=image is not None)
        artifact = {**artifact, **result, "status": "completed"}
        label = gettext("Edited image") if image else gettext("Generated image")
        content = f"![{label}]({result['url']})\n\n[{gettext('Download image')}]({result['download_url']})"
        writer({"image_complete": {**event, "percent": 100, "url": result["url"], "content": content}})
        return content, artifact
    except ValueError as exc:
        artifact["status"] = "clarification"
        notice = str(exc)
    except (PermissionError, RuntimeError) as exc:
        notice = str(exc)
    except Exception:
        logger.exception("Image tool failed: operation=%s", operation)
        notice = gettext("The image could not be saved or processed. The request was not retried.")
    writer({"image_error": {**event, "message": notice}})
    return notice, artifact


@tool(response_format="content_and_artifact")
def generate_image(prompt: str, state: Annotated[dict, InjectedState],
                   width: int | None = None, height: int | None = None,
                   aspect_ratio: str = "") -> tuple[str, dict]:
    """Create one new image from a description. Use only when asked to create/draw an image.

    Do not use to analyze an existing image or change an uploaded/generated image.
    Describe the requested visual fully, including relevant details from the conversation.
    If the user specifies pixel dimensions, pass both width and height exactly.
    If only a ratio is requested, pass aspect_ratio (e.g. '16:9', '9:16', '4:3')
    and leave width and height unset. For landscape/portrait without numbers use
    '3:2'/'2:3'; for square use '1:1'. If no size or shape is requested, omit all
    size arguments to use the configured defaults. Explicit pixels take precedence.
    Do not automatically retry this tool after an error or interruption.
    """
    return _run_image_tool(prompt, state, width=width, height=height, aspect_ratio=aspect_ratio)


@tool(response_format="content_and_artifact")
def edit_uploaded_image(instruction: str, state: Annotated[dict, InjectedState],
                        filename: str = "", width: int | None = None, height: int | None = None,
                        aspect_ratio: str = "") -> tuple[str, dict]:
    """Edit one uploaded or previously generated image, saving a new version.

    Use when asked to change an image, replace its background, or remove/add objects.
    Pass an exact filename if specified. Leave it empty for the current attachment
    or the latest generated/edited image in this chat. Describe all requested changes.
    Honor requested pixel dimensions via width and height, or a requested ratio via
    aspect_ratio (e.g. '16:9', '9:16'). For landscape/portrait without numbers use
    '3:2'/'2:3'; for square use '1:1'. Leave size arguments unset if not requested:
    editing uses the configured default size, not the original image dimensions.
    Explicit pixels take precedence over aspect_ratio. Do not silently replace an
    unsupported requested size with defaults; let the server report the limit.
    Do not automatically retry this tool after an error or interruption.
    """
    return _run_image_tool(instruction, state, filename=filename, width=width, height=height,
                           aspect_ratio=aspect_ratio)
