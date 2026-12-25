"""Cloudflare image requests and persistence, shared by generation and editing."""

import base64
import binascii
import logging
import os
from fractions import Fraction
from io import BytesIO
from math import ceil
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx
from PIL import Image, ImageOps

import config as cfg
from services.localization.i18n import gettext
from services.images.image_analysis import read_image_file
from services.documents.rag_client import add_image_to_rag, discard_document_records
from storage.conversations import get_conversation
from storage.projects import can_edit_project, delete_project_file_record, register_project_file

logger = logging.getLogger(__name__)


def check_image_permissions(thread_id: str, user_id: str, project_id: str = "") -> None:
    """Require an owned personal chat or editing permission in its project."""
    if not user_id:
        raise PermissionError(gettext("Sign in to create or edit images."))
    conversation = get_conversation(thread_id)
    if not conversation or str(conversation.get("project_id") or "") != project_id:
        raise PermissionError(gettext("This conversation is no longer available."))
    if project_id:
        allowed = can_edit_project(project_id, user_id)
    else:
        allowed = str(conversation.get("user_id") or "") == user_id
    if not allowed:
        raise PermissionError(gettext("You do not have permission to create or edit images here."))


def _prepare_reference_image(image_path: str) -> bytes:
    """Resize a copy for Cloudflare; never modify the original upload."""
    contents, _ = read_image_file(image_path)
    with Image.open(BytesIO(contents)) as original:
        image = ImageOps.exif_transpose(original).convert("RGBA")
        image.thumbnail((cfg.IMAGE_REFERENCE_MAX_EDGE, cfg.IMAGE_REFERENCE_MAX_EDGE))
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()


def resolve_image_dimensions(width: int | None = None, height: int | None = None,
                             aspect_ratio: str = "") -> tuple[int, int]:
    """Prefer explicit pixels, otherwise resolve a ratio or use configured defaults."""
    if width is None and height is None and not aspect_ratio:
        width, height = cfg.IMAGE_DEFAULT_WIDTH, cfg.IMAGE_DEFAULT_HEIGHT
    if width is None and height is None:
        try:
            if not isinstance(aspect_ratio, str) or len(aspect_ratio) > cfg.IMAGE_RATIO_MAX_CHARS:
                raise ValueError("Invalid ratio string")
            parts = "".join(aspect_ratio.split()).replace(":", "/").split("/")
            if len(parts) != 2 or not all(part.isdecimal() for part in parts):
                raise ValueError("Use two positive integers")
            ratio = Fraction(int(parts[0]), int(parts[1]))
            if ratio <= 0:
                raise ValueError("Ratio must be positive")
            # Preserve the exact ratio while choosing both edges on a small pixel grid.
            base_width = ratio.numerator * cfg.IMAGE_RATIO_PIXEL_STEP
            base_height = ratio.denominator * cfg.IMAGE_RATIO_PIXEL_STEP
            minimum = max(ceil(cfg.IMAGE_MIN_EDGE / base_width), ceil(cfg.IMAGE_MIN_EDGE / base_height))
            maximum = min(cfg.IMAGE_MAX_EDGE // base_width, cfg.IMAGE_MAX_EDGE // base_height)
            if minimum > maximum:
                raise ValueError("Ratio cannot fit")
            target = max(cfg.IMAGE_DEFAULT_WIDTH, cfg.IMAGE_DEFAULT_HEIGHT)
            scale = max(minimum, min(maximum, round(target / max(base_width, base_height))))
            width, height = base_width * scale, base_height * scale
        except (ValueError, ZeroDivisionError, TypeError):
            raise ValueError(gettext("This aspect ratio is invalid or cannot fit the supported image dimensions. Use a ratio such as 16:9 or 9:16, or specify width and height.")) from None
    if any(type(edge) is not int or not cfg.IMAGE_MIN_EDGE <= edge <= cfg.IMAGE_MAX_EDGE
           for edge in (width, height)):
        raise ValueError(gettext("Specify both width and height between %(min)s and %(max)s pixels.") % {
            "min": cfg.IMAGE_MIN_EDGE, "max": cfg.IMAGE_MAX_EDGE,
        })
    return width, height


def generate_or_edit_image(prompt: str, image_path: str | None = None, *,
                           width: int | None = None, height: int | None = None,
                           aspect_ratio: str = "") -> bytes:
    """Submit exactly one multipart request; both operations return image bytes."""
    prompt = prompt.strip()
    if not prompt or len(prompt) > cfg.IMAGE_MAX_PROMPT_CHARS:
        raise ValueError(gettext("Provide a non-empty image description within the configured length limit."))
    width, height = resolve_image_dimensions(width, height, aspect_ratio)
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account or not token:
        raise RuntimeError(gettext("Cloudflare image generation is not configured on the server."))
    if len(account) != 32 or any(char not in "0123456789abcdefABCDEF" for char in account):
        raise RuntimeError(gettext("The Cloudflare Account ID is invalid."))

    # Text-only calls must also be multipart, not JSON or URL-encoded forms.
    fields = {"prompt": (None, prompt), "width": (None, str(width)), "height": (None, str(height))}
    if image_path: # gửi cả ảnh gốc để chỉnh sửa, nếu không thì chỉ tạo mới
        fields["input_image_0"] = ("reference.png", _prepare_reference_image(image_path), "image/png")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{cfg.IMAGE_MODEL}"
    try: # gửi một HTTP POST multipart duy nhất đến Cloudflare, nhận về ảnh base64 trong JSON
        with httpx.Client(timeout=cfg.IMAGE_TIMEOUT_SECONDS) as client:
            response = client.post(url, headers={"Authorization": f"Bearer {token}"}, files=fields)
    except httpx.TimeoutException:
        raise RuntimeError(gettext("The image request timed out. It was not submitted again automatically.")) from None
    except httpx.RequestError:
        raise RuntimeError(gettext("Could not connect to the image service. The request was not retried.")) from None

    # Do not expose upstream bodies/headers, which may include private request data.
    if response.status_code in (401, 403):
        raise RuntimeError(gettext("Cloudflare rejected the API token or its Workers AI permissions."))
    if response.status_code == 429:
        raise RuntimeError(gettext("Cloudflare's image rate limit or free allowance has been reached. Try again later."))
    if response.is_error:
        raise RuntimeError(gettext("Cloudflare could not process this image request. It was not retried."))
    try:
        payload = response.json()
        encoded = payload.get("result", {}).get("image")
        if payload.get("success") is False or not isinstance(encoded, str):
            raise ValueError("Missing image")
        if len(encoded) > (cfg.MAX_IMAGE_BYTES + 2) // 3 * 4:
            raise ValueError("Image too large")
        contents = base64.b64decode(encoded, validate=True)
        if not contents or len(contents) > cfg.MAX_IMAGE_BYTES:
            raise ValueError("Invalid image size")
        with Image.open(BytesIO(contents)) as image:
            if max(image.size) > cfg.IMAGE_MAX_EDGE:
                raise ValueError("Invalid image dimensions")
            image.verify()
    except (ValueError, TypeError, AttributeError, binascii.Error, OSError, Image.DecompressionBombError):
        raise RuntimeError(gettext("The image service returned an invalid or oversized image.")) from None
    logger.info("Cloudflare image request completed: operation=%s model=%s bytes=%d",
                "edit" if image_path else "generate", cfg.IMAGE_MODEL, len(contents))
    return contents


def save_generated_image(contents: bytes, thread_id: str, user_id: str,
                         project_id: str = "", *, edited: bool = False) -> dict:
    """Persist one PNG using existing Chroma/project records; undo partial writes."""
    check_image_permissions(thread_id, user_id, project_id)
    document_id = str(uuid4())
    filename = f"{document_id}_{'edited' if edited else 'generated'}.png"
    root = Path(cfg.UPLOAD_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / filename
    try:
        with Image.open(BytesIO(contents)) as image:
            image.convert("RGBA").save(path, format="PNG")
        if path.stat().st_size > cfg.MAX_IMAGE_BYTES:
            raise ValueError(gettext("The generated image exceeds the upload size limit."))
        add_image_to_rag(str(path), thread_id, filename, user_id,
                         document_id=document_id, project_id=project_id or None)
        if project_id:
            register_project_file(project_id, document_id, thread_id, filename, str(path), "image", user_id)
        check_image_permissions(thread_id, user_id, project_id)
    except Exception:
        # Keep the file if metadata cleanup fails, so existing admin cleanup can find it.
        discard_document_records(document_id)
        if project_id:
            delete_project_file_record(project_id, document_id)
        path.unlink(missing_ok=True)
        raise
    url = f"/api/threads/{quote(thread_id, safe='')}/images/{document_id}"
    return {"document_id": document_id, "thread_id": thread_id, "filename": filename,
            "url": url, "download_url": f"{url}?download=true"}
