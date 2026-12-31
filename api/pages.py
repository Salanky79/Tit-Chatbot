from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
import config as cfg
from api.compat import AppValueProxy, app_callable
from api.dependencies import get_current_user
from services.localization.i18n import browser_messages, get_ui_locale, gettext, ngettext

router = APIRouter()


def static_url(path: str) -> str:
    """Đổi URL tài nguyên khi file được cập nhật để tránh dùng script cũ từ cache."""
    asset = cfg.PROJECT_DIR / cfg.STATIC_DIR / path
    return f"/static/{path}?v={asset.stat().st_mtime_ns}"


_default_templates = Jinja2Templates(directory=cfg.TEMPLATES_DIR)
_default_templates.env.add_extension("jinja2.ext.i18n")
_default_templates.env.install_gettext_callables(gettext, ngettext, newstyle=True)
_default_templates.env.globals["static_url"] = static_url
templates = AppValueProxy("templates", _default_templates)
get_current_user = app_callable("get_current_user", get_current_user)


# =============================================================================
# 01. Locale và trang chat công khai
# =============================================================================

def _locale_context(request: Request) -> dict:
    return {
        "locale": get_ui_locale(),
        "locale_choice": request.cookies.get(cfg.UI_LOCALE_COOKIE) or cfg.DEFAULT_UI_LOCALE,
        "ui_locales": cfg.UI_LOCALES,
        "browser_messages": browser_messages(),
    }


@router.post("/api/ui-language")
async def set_ui_language(request: Request, locale: str = Form(...)):
    if locale not in cfg.UI_LOCALES and locale != "auto":
        return JSONResponse({"error": gettext("Unsupported interface language.")}, status_code=400)
    response = Response(status_code=204)
    response.set_cookie(
        cfg.UI_LOCALE_COOKIE, locale, max_age=cfg.UI_LOCALE_COOKIE_SECONDS,
        httponly=True, secure=request.url.scheme == "https", samesite="lax", path="/",
    )
    return response


@router.get("/")
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        headers={"Cache-Control": "private, no-store", "Content-Language": get_ui_locale()}, # ko cache
        context={
            **_locale_context(request),
            "socket_io_path": cfg.SOCKET_IO_PATH,
            "project_name_chars": cfg.PROJECT_NAME_CHARS,
            "conversation_title_chars": cfg.MAX_TITLE_CHARS,
            "model_options": cfg.MODEL_OPTIONS,
            "default_model": cfg.DEFAULT_MODEL,
            "project_description_chars": cfg.PROJECT_DESCRIPTION_CHARS,
            "project_instruction_chars": cfg.PROJECT_INSTRUCTION_CHARS,
            "upload_progress_settings": {
                "intervalMs": cfg.UPLOAD_PROGRESS_INTERVAL_MS,
                "timeSeconds": cfg.UPLOAD_PROGRESS_TIME_SECONDS,
                "stagePercent": cfg.RAG_UPLOAD_STAGE_PERCENT,
            },
            "image_tool_settings": {
                "intervalMs": cfg.IMAGE_PROGRESS_INTERVAL_MS,
                "timeSeconds": cfg.IMAGE_PROGRESS_TIME_SECONDS,
                "processing": cfg.IMAGE_PROGRESS_PROCESSING,
                "waitMax": cfg.IMAGE_PROGRESS_WAIT_MAX,
            },
        } # gán các biến config, hằng số để JS frontend dùng
    )



# =============================================================================
# 02. Trang quản trị có xác thực
# =============================================================================

@router.get("/admin")
async def admin_page(request: Request):
    """Render trang quản trị sau khi xác nhận session và role Admin."""
    user = get_current_user(request)
    if not user or user.get("role", "user") != "admin":
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context=_locale_context(request),
        headers={"Cache-Control": "private, no-store", "Content-Language": get_ui_locale()},
    )
