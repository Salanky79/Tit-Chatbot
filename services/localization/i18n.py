"""Chọn ngôn ngữ giao diện và tra bộ bản dịch theo từng request."""

from contextvars import ContextVar
from contextlib import contextmanager
from functools import lru_cache
from gettext import NullTranslations
from io import BytesIO

from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.support import Translations
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

import config as cfg


# ContextVar lưu mã ngôn ngữ giao diện (vd: "vi", "en") tách biệt theo từng request async.
_ui_locale: ContextVar[str] = ContextVar("ui_locale", default=cfg.DEFAULT_UI_LOCALE)


def get_ui_locale() -> str:
    """Lấy mã ngôn ngữ giao diện hiện tại của request (hoặc mặc định nếu ngoài request)."""
    return _ui_locale.get()


@contextmanager
def use_ui_locale(locale: str | None):
    """Carry the submitting request's locale into a background task."""
    token = _ui_locale.set(resolve_ui_locale(locale))
    try:
        yield
    finally:
        _ui_locale.reset(token)


def resolve_ui_locale(choice: str | None, accept_language: str = "") -> str:
    """Xác định locale giao diện cuối cùng từ lựa chọn cookie và header Accept-Language."""
    # 1. Nếu người dùng chọn cứng một ngôn ngữ hợp lệ trong UI_LOCALES -> ưu tiên dùng luôn.
    if choice in cfg.UI_LOCALES:
        return choice
    # 2. Nếu không phải "auto" (vd: None hoặc giá trị không hợp lệ) -> dùng mặc định hệ thống.
    if choice != "auto":
        return cfg.DEFAULT_UI_LOCALE

    # 3. Khi choice == "auto": phân tích chuỗi Accept-Language (vd: "en-US,en;q=0.9,vi;q=0.8").
    candidates = []
    for item in accept_language.split(","):
        tag, _, weight = item.partition(";")
        # Chuẩn hóa tag: "en-US" / "en_US" -> "en" để đối chiếu với UI_LOCALES.
        locale = tag.strip().lower().replace("_", "-").split("-", 1)[0]
        if locale not in cfg.UI_LOCALES:
            continue
        try:
            # Mặc định độ ưu tiên q = 1.0 nếu trình duyệt không ghi ";q=...".
            quality = float(weight.strip().removeprefix("q=")) if weight else 1.0
        except ValueError:
            continue
        if 0 < quality <= 1:
            candidates.append((quality, locale))
    # Chọn ngôn ngữ được hỗ trợ có trọng số q cao nhất; nếu không khớp thì về mặc định.
    return max(candidates, default=(0, cfg.DEFAULT_UI_LOCALE), key=lambda item: item[0])[1]


class LocaleMiddleware:
    """
    Trình duyệt gửi request
    → LocaleMiddleware chọn locale
    → Route xử lý và gọi gettext()
    → Trả response
    → LocaleMiddleware khôi phục context
    """

    def __init__(self, app: ASGIApp):
        # self.app là phần FastAPI/router nằm bên trong lớp middleware này.
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # scope: metadata request (path, method, headers...); receive: đọc body; send: gửi response.
        # Bỏ qua các scope không phải HTTP (ví dụ lifespan hoặc websocket).
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        locale = resolve_ui_locale(
            request.cookies.get(cfg.UI_LOCALE_COOKIE),
            request.headers.get("Accept-Language", ""),
        )
        # 1. Trước khi vào route: gắn locale vào ContextVar cho riêng request hiện tại.
        token = _ui_locale.set(locale)
        try:
            # 2. Chuyển tiếp request vào phần FastAPI bên trong để route chạy và chờ trả response xong.
            await self.app(scope, receive, send)
        finally:
            # 3. Sau khi route chạy xong: reset RAM 
            _ui_locale.reset(token)


@lru_cache(maxsize=len(cfg.UI_LOCALES))
def _load_catalog(locale: str) -> tuple[NullTranslations, dict[str, str]]:
    """Nạp, biên dịch và cache bộ bản dịch (.po -> .mo trong RAM) theo từng locale."""
    # Nếu là ngôn ngữ gốc viết sẵn trong code -> dùng NullTranslations (giữ nguyên chuỗi gốc).
    if locale == cfg.SOURCE_UI_LOCALE:
        return NullTranslations(), {}

    path = cfg.LOCALES_DIR / locale / "LC_MESSAGES" / "messages.po"
    with path.open("rb") as file:
        catalog = read_po(file, locale=locale, abort_invalid=True)

    # Biên dịch một lần trong bộ nhớ để chạy được ngay cả khi chưa tạo file .mo.
    compiled = BytesIO()
    write_mo(compiled, catalog)
    compiled.seek(0)
    translations = Translations(compiled)
    # Tách riêng các chuỗi dùng trong static/js/ để trả xuống trình duyệt (JSON i18n cho frontend).
    browser_messages = {
        message.id: translations.gettext(message.id)
        for message in catalog
        if isinstance(message.id, str)
        and message.id
        and any(filename.replace("\\", "/").startswith("static/js/") for filename, _ in message.locations)
    }
    return translations, browser_messages


def gettext(message: str, *, locale: str | None = None) -> str:
    """Dịch một chuỗi văn bản đơn theo locale chỉ định hoặc locale của request hiện tại."""
    translations, _ = _load_catalog(locale or get_ui_locale())
    return translations.gettext(message)


def ngettext(singular: str, plural: str, count: int) -> str:
    """Dịch chuỗi có phân biệt số ít / số nhiều dựa trên giá trị count."""
    translations, _ = _load_catalog(get_ui_locale())
    return translations.ngettext(singular, plural, count)


def browser_messages() -> dict[str, str]:
    """Trả về dict bản dịch dành riêng cho các file JS ở frontend theo locale hiện tại."""
    return _load_catalog(get_ui_locale())[1]
