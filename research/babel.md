# Babel trong Tit Chatbot

Tài liệu này đi từ một câu đơn giản như **Sign in** đến toàn bộ luồng đổi ngôn ngữ trên trang chat và admin. Các đoạn **trước** trích hoặc rút gọn từ cách triển khai trước Babel. Các đoạn **sau** bám theo code hiện tại. Đoạn nào dùng để minh họa cách mở rộng đều được ghi rõ.

## 1. Babel giải quyết việc gì?

Giả sử người dùng chọn **Tiếng Việt**, bấm mở một lời mời và thấy lời mời đã hết hạn. Có ba việc riêng cần làm:

1. **Chọn ngôn ngữ.** Ứng dụng đọc cookie và quyết định giao diện của request này dùng `vi`.
2. **Tra bản dịch.** Backend tra câu hệ thống trong danh mục tiếng Việt rồi trả thông báo đã dịch.
3. **Hiển thị.** Frontend đưa nội dung lỗi vào hộp thoại. Nếu cần hiện một ngày, frontend định dạng ngày theo locale đang chọn.

Babel hỗ trợ bước 2 và cung cấp công cụ định dạng ngày giờ cho Python. Bước 1 là quy tắc của Tit Chatbot. Ở bước 3, trình duyệt dùng JavaScript của dự án để tra các nhãn động và dùng API định dạng có sẵn của trình duyệt. **Người phát triển vẫn viết bản dịch trong file `.po`.** [Danh mục bản dịch của Babel](https://babel.pocoo.org/en/stable/messages.html)

### Ba loại ngôn ngữ trong dự án

| Loại | Ví dụ | Chỗ quyết định |
| --- | --- | --- |
| **Ngôn ngữ giao diện** | Nút, thông báo API, lỗi SSE, email OTP | Cookie `tit_locale`, `LocaleMiddleware` và danh mục Babel |
| **Ngữ cảnh ngôn ngữ của luồng chat** | Header `X-Language: vi-VN` được rút về `vi` | `services/language.py` và context của luồng chat. Câu trả lời của AI theo yêu cầu ngôn ngữ trong prompt hoặc ngôn ngữ tin nhắn mới nhất. |
| **Ngôn ngữ tóm tắt tài liệu** | `target_language="auto"` hoặc `"English"` | Tool tóm tắt, prompt map–reduce và ngôn ngữ nguồn. Giá trị đã chuẩn hóa tham gia khóa tra cứu summary job. |

Ví dụ, bạn chọn giao diện **English**, nhắn **“Tóm tắt PDF này”** bằng tiếng Việt và đính kèm một PDF tiếng Anh. Nút trên trang dùng tiếng Anh, AI có thể trao đổi bằng tiếng Việt, còn bản tóm tắt trực tiếp từ tool mặc định theo tài liệu tiếng Anh. Đổi cookie giữa hai lượt giữ nguyên cách xác định `target_language` và khóa summary job. [Chọn ngôn ngữ luồng chat](../services/language.py) · [Prompt của agent](../prompts/agent.py) · [Tool tài liệu](../agent_tools/documents.py) · [Summary job](../services/summary_jobs.py)

## 2. Từ vựng cần biết

| Khái niệm | Ý nghĩa trong Tit Chatbot |
| --- | --- |
| **i18n** | Viết tắt của *internationalization*. Chuẩn bị code để có thể dùng nhiều ngôn ngữ, chẳng hạn viết `gettext("Sign in")` thay cho một nhãn cố định. |
| **l10n** | Viết tắt của *localization*. Điền bản dịch và định dạng cho một ngôn ngữ cụ thể, chẳng hạn `Sign in` thành `Đăng nhập` và áp dụng quy ước ngày giờ tiếng Việt. |
| **Locale** | Mã dùng để chọn biến thể ngôn ngữ và quy tắc trình bày. `vi` là tiếng Việt, `vi-VN` chỉ rõ biến thể theo Việt Nam. Giao diện hiện gom các biến thể về `vi` hoặc `en`. |
| **Catalog** | Danh mục chứa các câu gốc và bản dịch cho một locale. Dự án dùng danh mục `messages`. |
| **`gettext()`** | Nhận câu gốc rồi tra bản dịch theo locale. Nếu thiếu bản dịch, câu gốc là giá trị dự phòng. |
| **`ngettext()`** | Chọn dạng số ít hoặc số nhiều theo số lượng và quy tắc ngôn ngữ. Backend và Jinja đã có hàm này. Hàm JS hiện tra các câu dạng đơn và hỗ trợ chèn tham số có tên. |
| **`msgid` / `msgstr`** | `msgid` là câu gốc để tra cứu, hiện viết bằng tiếng Anh. `msgstr` là bản dịch trong file của locale đích. |
| **`.pot` / `.po` / `.mo`** | `.pot` là danh sách câu trích xuất. `.po` là file văn bản người phát triển chỉnh sửa. `.mo` là phiên bản nhị phân để bộ dịch đọc. Ứng dụng hiện tạo dữ liệu MO trong bộ nhớ khi cần. |
| **Placeholder** | Chỗ dành cho dữ liệu động, ví dụ `%(name)s`. Bản dịch có thể đổi vị trí placeholder trong câu và cần giữ đúng tên. |
| **`fuzzy`** | Cờ đánh dấu bản dịch cần kiểm tra lại, thường xuất hiện sau khi câu gốc thay đổi. Kiểm tra lại câu dịch rồi gỡ cờ để bản dịch được dùng khi biên dịch. |

Một mục trong danh mục của dự án:

```po
#: static/js/chat.js:1110
#, python-format
msgid "Updated the role for %(name)s."
msgstr "Đã cập nhật quyền của %(name)s."
```

Số dòng sau `#:` do Babel sinh khi trích xuất và thay đổi khi file được chỉnh sửa. Cờ `python-format` chỉ ra cú pháp placeholder kiểu `%(name)s`. Dòng tham chiếu còn giúp backend biết câu này được dùng trong JavaScript và cần đưa vào JSON cho trình duyệt. [Danh mục tiếng Việt](../locales/vi/LC_MESSAGES/messages.po) · [Định dạng catalog](https://babel.pocoo.org/en/stable/messages.html)

## 3. Sơ đồ hệ thống

```mermaid
flowchart TD
    subgraph Dev["Khi phát triển"]
        A["Python · Jinja · JavaScript"] --> B["pybabel extract và babel.cfg"]
        B --> C["messages.pot"]
        C --> D["pybabel update"]
        D --> E["vi/LC_MESSAGES/messages.po"]
        F["Người phát triển điền bản dịch"] --> E
    end
    subgraph Runtime["Khi ứng dụng chạy"]
        R["HTTP request có cookie · Accept-Language"] --> M["LocaleMiddleware"]
        M --> L["ContextVar ui_locale"]
        L --> T["gettext / ngettext theo request"]
        E --> K["read_po → write_mo trong BytesIO"]
        K --> T
        T --> P["Jinja · API · SSE · email OTP"]
        K --> J["Lọc câu được tham chiếu trong static/js"]
        J --> H["JSON nhúng trong HTML"]
        H --> W["gettext trong trình duyệt"]
    end
```

| File | Trách nhiệm |
| --- | --- |
| [requirements.txt](../requirements.txt) | Khai báo `Babel==2.17.0`. |
| [config.py](../config.py) | Locale mặc định, locale nguồn, danh sách lựa chọn, tên và tuổi thọ cookie, đường dẫn danh mục. |
| [babel.cfg](../babel.cfg) | Chỉ định bộ trích xuất và đường dẫn cho từng loại mã nguồn. |
| [services/i18n.py](../services/i18n.py) | Chọn locale, giữ context theo request, tải danh mục và cung cấp hàm dịch. |
| [app.py](../app.py) · [api/pages.py](../api/pages.py) | Đăng ký middleware, kết nối Jinja, render trang và xử lý request đổi ngôn ngữ. |
| [Bộ chọn](../templates/_language_selector.html) · [Dữ liệu dịch](../templates/_i18n.html) · [JS dùng chung](../static/js/i18n.js) | Hiển thị lựa chọn, chuyển dữ liệu dịch sang trình duyệt, xử lý đổi locale và tra câu động. |
| [chat.js](../static/js/chat.js) · [admin.js](../static/js/admin.js) | Dùng `gettext()` cho các nhãn tạo lúc chạy. Dùng `uiLocale` khi định dạng ngày giờ và số. |
| [services/email_service.py](../services/email_service.py) | Dịch email và định dạng hạn lời mời. |
| [test_i18n.py](../tests/test_i18n.py) | Kiểm thử lựa chọn locale, trang chat và admin, lỗi API/SSE, email OTP và hai request song song. |

## 4. Từ lúc người dùng chọn ngôn ngữ đến lúc thấy trang mới

### 4.1. Trước và sau

Trước đây, cả hai trang khai báo cố định:

```html
<html lang="vi">
```

`X-Language` từ JavaScript chủ yếu phục vụ luồng chat. Trang HTML vẫn được render với chữ viết cố định trong template. Bây giờ template nhận `locale` từ backend:

```jinja
<html lang="{{ locale }}">
```

Menu chọn ngôn ngữ dùng `locale_choice` để đánh dấu lựa chọn qua `aria-checked`. Hai biến khác nhau khi dùng **Theo trình duyệt**. `locale_choice="auto"` chỉ ra mục đang chọn, còn `locale="en"` chỉ ngôn ngữ thực tế của trang. Nút mở menu hiển thị tên ngôn ngữ, hoặc mã ngắn trên mobile. [Trang chat](../templates/index.html) · [Trang admin](../templates/admin.html) · [Bộ chọn](../templates/_language_selector.html)

### 4.2. JavaScript gửi lựa chọn về server

Đây là phần cốt lõi của handler trong `i18n.js`:

```javascript
const response = await fetch("/api/ui-language", {
    method: "POST",
    body: new URLSearchParams({locale: choice.dataset.languageValue})
});

if (!response.ok) {
    throw new Error(gettext("Could not change the interface language."));
}
window.location.reload();
```

`URLSearchParams` tạo body dạng form, ví dụ `locale=en`. FastAPI nhận trường này bằng `Form(...)`. Khi request thành công, trang được tải lại để cả HTML do Jinja render lẫn JS trên trang nhận cùng một locale. Trong lúc gửi, code vô hiệu hóa các lựa chọn trong menu. Nếu lỗi, menu hiện thông báo tại chỗ và cho người dùng thử lại. Popover hỗ trợ đóng bằng Escape, bấm ra ngoài và dùng phím mũi tên để chuyển giữa các lựa chọn. [static/js/i18n.js](../static/js/i18n.js)

### 4.3. API ghi cookie

```python
@router.post("/api/ui-language")
async def set_ui_language(request: Request, locale: str = Form(...)):
    if locale not in cfg.UI_LOCALES and locale != "auto":
        return JSONResponse(
            {"error": gettext("Unsupported interface language.")},
            status_code=400,
        )

    response = Response(status_code=204)
    response.set_cookie(
        cfg.UI_LOCALE_COOKIE, locale,
        max_age=cfg.UI_LOCALE_COOKIE_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    return response
```

- **`204`** báo lưu thành công và response có body rỗng. Header `Set-Cookie` vẫn được gửi.
- **`HttpOnly`** để trình duyệt quản lý cookie và tự gửi cookie ở request sau. JS đọc locale thực tế từ thuộc tính `lang` của trang.
- **`Secure`** được bật khi request dùng HTTPS. **`SameSite=Lax`** hạn chế việc gửi cookie trong các request từ website khác. **`path="/"`** áp dụng cho cả trang chat, admin và API.
- Tuổi thọ mặc định là **365 ngày**. Lựa chọn thuộc về trình duyệt hiện tại và được lưu bằng cookie, nên luồng này dùng được cho khách. [Route đổi ngôn ngữ](../api/pages.py) · [Cấu hình](../config.py)

### 4.4. Middleware chọn locale cho request tiếp theo

`LocaleMiddleware` là lớp bọc quanh ứng dụng FastAPI. Với request HTTP, lớp này đọc cookie và header, rồi dùng `resolve_ui_locale()`:

| Cookie `tit_locale` | Header `Accept-Language` | Kết quả |
| --- | --- | --- |
| Chưa có | `en-US` | `vi` theo mặc định của dự án |
| `vi` | `en-US` | `vi` theo lựa chọn đã lưu |
| `en` | `vi-VN` | `en` theo lựa chọn đã lưu |
| `auto` | `fr, vi-VN;q=0.3, en-US;q=0.8` | `en`, vì `fr` chưa được hỗ trợ và `en` có `q` cao hơn `vi` |
| `auto` | `fr, en;q=0` | `vi` theo mặc định |

`q` là mức ưu tiên do trình duyệt gửi. Mục thiếu `q` mặc định có trọng số `1`. Code bỏ mục có trọng số sai hoặc bằng `0`, rút mã vùng về mã chính, rồi chọn ứng viên được hỗ trợ có trọng số cao nhất. [services/i18n.py](../services/i18n.py)

### 4.5. Vì sao dùng `ContextVar`?

Hai người có thể mở trang đồng thời. `ContextVar` cho phép `gettext()` đọc locale của ngữ cảnh đang xử lý. Middleware luôn khôi phục giá trị trước đó trong `finally`:

```python
token = _ui_locale.set(locale)
try:
    await self.app(scope, receive, send)
finally:
    _ui_locale.reset(token)
```

`token` ở đây là giá trị dùng để khôi phục context, khác với token phiên đăng nhập hay token lời mời. Khi ứng dụng có nhiều request đang chờ I/O, mỗi request vẫn tra bản dịch bằng locale của mình. `app.add_middleware(LocaleMiddleware)` là chỗ gắn logic đó vào ứng dụng. [Middleware](../services/i18n.py) · [Khởi tạo app](../app.py)

## 5. Backend tải danh mục và dịch câu như thế nào?

Trích đoạn rút gọn của `_load_catalog()`:

```python
@lru_cache(maxsize=len(cfg.UI_LOCALES))
def _load_catalog(locale):
    if locale == cfg.SOURCE_UI_LOCALE:
        return NullTranslations(), {}

    path = cfg.LOCALES_DIR / locale / "LC_MESSAGES" / "messages.po"
    with path.open("rb") as file:
        catalog = read_po(file, locale=locale, abort_invalid=True)

    compiled = BytesIO()
    write_mo(compiled, catalog)
    compiled.seek(0)
    translations = Translations(compiled)
    browser_messages = {
        message.id: translations.gettext(message.id)
        for message in catalog
        if isinstance(message.id, str)
        and message.id
        and any(
            filename.replace("\\", "/").startswith("static/js/")
            for filename, _ in message.locations
        )
    }
    return translations, browser_messages
```

1. **Tiếng Anh.** `NullTranslations()` trả lại `msgid` tiếng Anh. Bảng JS là `{}` vì trình duyệt cũng dùng câu gốc làm giá trị dự phòng.
2. **Tiếng Việt.** `read_po()` đọc danh mục văn bản. `write_mo()` biên dịch vào `BytesIO`, một luồng byte trong RAM. `seek(0)` đưa con trỏ về đầu để `Translations` đọc dữ liệu vừa ghi.
3. **Cache.** `lru_cache` lưu kết quả theo tham số `locale` trong từng process. Vì vậy các lần gọi sau không phải đọc đĩa và biên dịch lại. Sau khi sửa `.po`, khởi động lại ứng dụng để nạp bản dịch mới.
4. **Dữ liệu JS.** Code lấy các mục có `message.id` là chuỗi và được tham chiếu dưới `static/js/`. Tên file Windows được đổi dấu `\` thành `/` khi kiểm tra. Nếu cùng một câu xuất hiện trong Python và JS, cả hai có thể dùng chung một mục. [services/i18n.py](../services/i18n.py)

Hàm dịch gọi bộ dịch theo locale hiện tại. Tham số `locale=` cho phép nơi gọi chọn riêng, ví dụ email được gửi cho người khác:

```python
def gettext(message: str, *, locale: str | None = None) -> str:
    translations, _ = _load_catalog(locale or get_ui_locale())
    return translations.gettext(message)
```

## 6. Áp dụng trước và sau ở từng tầng

### 6.1. Jinja render chữ có sẵn trong HTML

**Trước**

```html
<label for="projectSettingsMemoryMode">Chế độ ngữ cảnh</label>
```

**Sau**

```jinja
<label for="projectSettingsMemoryMode">{{ gettext("Context mode") }}</label>
```

Trong `api/pages.py`, `jinja2.ext.i18n` thêm hỗ trợ dịch cho Jinja. `install_gettext_callables(gettext, ngettext, newstyle=True)` nối hàm dịch của ứng dụng vào template. Hàm thực thi lúc render nên locale lấy từ request đang mở trang. `newstyle=True` cho phép truyền tham số theo tên ngay trong template, ví dụ sau đây để minh họa cách dùng:

```jinja
{{ gettext("Welcome, %(name)s!", name=user_name) }}
```

Trang chat nạp tên ba mode từ `PROJECT_MEMORY_OPTIONS`. `N_()` đánh dấu câu cho Babel và trả lại nguyên câu gốc lúc import `config.py`. Jinja sau đó mới dịch `label` và `description` theo request. Giá trị gửi về API vẫn là mã mode, ví dụ `project_only`:

```python
# config.py, trích một lựa chọn
DEFAULT_MEMORY_MODE: (
    N_("Project only"),
    N_("Use recent chats, documents, and memory from this project."),
),
```

```jinja
<option value="{{ mode }}" data-description="{{ gettext(description) }}">
    {{ gettext(label) }}
</option>
```

Các trang trả `Content-Language` bằng locale thực tế. `Cache-Control: private, no-store` hướng dẫn trình duyệt và trung gian về việc lưu response phụ thuộc vào người dùng. [api/pages.py](../api/pages.py) · [config.py](../config.py) · [Jinja i18n](https://jinja.palletsprojects.com/en/stable/extensions/#i18n-extension)

### 6.2. JavaScript dịch chữ được tạo sau khi trang đã tải

**Trước**

```javascript
save.textContent = "Lưu quyền";
```

**Sau**

```javascript
save.textContent = gettext("Save role");
```

Trang nhúng bảng tra từ Jinja trước khi chạy `chat.js` hoặc `admin.js`. Thẻ `application/json` chứa dữ liệu, còn `tojson` tuần tự hóa dữ liệu an toàn khi nhúng vào HTML:

```jinja
<script type="application/json" id="i18n-messages">{{ browser_messages | tojson }}</script>
<script src="/static/js/i18n.js"></script>
```

`i18n.js` gọi `JSON.parse()` để đọc object JSON. `Object.hasOwn(uiMessages, message)` kiểm tra xem bảng có bản dịch cho chính câu đó hay không. Khi có bản dịch, hàm lấy bản dịch. Khi thiếu, hàm dùng câu gốc. Biểu thức `/%\((\w+)\)s/g` tìm mọi placeholder như `%(name)s` rồi thay bằng giá trị có cùng khóa trong `values`. Nếu thiếu khóa, hàm để lại nguyên placeholder để có thể phát hiện khi kiểm tra giao diện.

Đoạn sau dùng đúng cú pháp đang có trong luồng đổi quyền thành viên:

```javascript
const message = gettext("Updated the role for %(name)s.", {name: "Linh"});
// vi → "Đã cập nhật quyền của Linh."
// en → "Updated the role for Linh."
```

Dùng `textContent` để trình duyệt hiển thị chuỗi dưới dạng văn bản. Khi cần dựng `innerHTML`, code dùng `escapeHtml()` với cả câu dịch có chèn dữ liệu động. Ngày giờ lời mời dùng `new Date(expiresAt).toLocaleString(uiLocale)`. Nhập giọng nói mặc định `vi-VN` hoặc `en-US` theo trang. [Template nhúng JSON](../templates/_i18n.html) · [Hàm dịch JS](../static/js/i18n.js) · [chat.js](../static/js/chat.js) · [admin.js](../static/js/admin.js)

### 6.3. API dịch trước khi trả lỗi

Trước đây, API gửi câu gốc và `projectMemberError()` bên frontend tra nguyên câu lỗi để tìm câu tiếng Việt:

```python
return _error("Sign-in required.", 401)
```

Bây giờ route dịch trực tiếp:

```python
return _error(gettext("Sign-in required."), 401)
```

Với một số lỗi Project xuất phát từ storage, `N_()` giữ câu gốc để lớp API tra bản dịch lúc trả response:

```python
# storage/projects.py
raise ValueError(N_("Invitation has expired. Ask the owner to send a new invitation."))

# api/projects.py, nhánh bắt lỗi preview/respond
except ValueError as exc:
    return _error(gettext(str(exc)), 410, code="INVITATION_EXPIRED")
```

Frontend có thể hiển thị `data.error`. Nếu sau này cần rẽ nhánh theo loại lỗi, `data.code` là chỗ phù hợp cho lời mời hết hạn. HTTP status `410` vẫn mô tả trạng thái lỗi ở mức giao thức. Các API auth, upload, hội thoại, admin và cá nhân hóa cũng dùng `gettext()` cho nhiều thông báo hiển thị. [API Projects](../api/projects.py) · [Storage Projects](../storage/projects.py) · [Auth](../api/auth.py) · [Upload](../api/documents.py) · [Cá nhân hóa](../api/personalization.py)

### 6.4. SSE dịch thông báo hệ thống trong luồng chat

Trước đây `api/chat.py` dùng `is_vietnamese(user_lang)` để chọn giữa hai câu viết trực tiếp cho lỗi rate limit và lỗi model. Bây giờ route tra câu qua danh mục rồi chèn tên model:

```python
err_msg = gettext(
    "⚠️ Model '%(model)s' requires accepting terms of use at console.groq.com."
) % {"model": selected_model}

yield sse_data({"error": err_msg})
```

`_chat_event_generator()` đã có `contextvars.copy_context()` cho LangGraph. Locale giao diện nằm trong context của request, còn `_apply_chat_context()` đặt riêng ngôn ngữ của luồng chat. Ví dụ, cookie `en` và `X-Language: vi` có thể cùng xuất hiện. Điều đó cho phép lỗi hệ thống hiện tiếng Anh trong khi tin nhắn tiếng Việt đi nguyên vẹn vào agent. [api/chat.py](../api/chat.py) · [Kiểm thử SSE](../tests/test_i18n.py)

### 6.5. Email dịch tiêu đề, nội dung và hạn lời mời

**Trước**, tiêu đề OTP viết cố định:

```python
message["Subject"] = "Mã xác minh email | Tit Chatbot"
```

**Sau**, email OTP tra dịch bằng locale của request:

```python
locale = get_ui_locale()
message["Subject"] = gettext("Verification code | Tit Chatbot")
body = gettext("Your Tit Chatbot verification code is: %(code)s") % {"code": code}
```

Email có phần text và HTML. HTML đặt `lang` theo locale và dùng `escape()` khi chèn nội dung. Số phút được tính từ `cfg.OTP_TTL`. Mã OTP là dữ liệu truyền vào placeholder. Bản dịch chỉ thay câu bao quanh mã.

Email mời Project có tham số `locale` mặc định là `cfg.DEFAULT_UI_LOCALE`. Route mời hiện dùng giá trị mặc định **tiếng Việt** cho email người nhận. Trong hàm gửi, `partial(gettext, locale=locale)` tạo hàm `translate()` đã gắn sẵn locale để dùng cho toàn bộ email.

Trước đây hạn lời mời hiển thị theo một mẫu cố định:

```python
deadline = datetime.fromisoformat(expires_at).strftime("%d/%m/%Y %H:%M UTC")
```

Bây giờ code dùng Babel và một mẫu hiển thị theo locale, với múi giờ UTC:

```python
deadline = format_datetime(
    datetime.fromisoformat(expires_at),
    date_pattern,
    tzinfo=timezone.utc,
    locale=locale,
)
```

**Locale** quyết định cách viết ngày giờ. **Timezone** quyết định giờ được biểu diễn ở múi giờ nào. Ví dụ cùng một thời điểm UTC có thể hiện theo thứ tự ngày/tháng ở tiếng Việt và tháng/ngày ở tiếng Anh. [Email service](../services/email_service.py) · [Định dạng ngày giờ Babel](https://babel.pocoo.org/en/stable/api/dates.html)

## 7. Hướng dẫn thêm một câu dịch mới

Giả sử cần hiển thị thông báo **Saved the project settings for Linh.** sau khi lưu. Đây là ví dụ mở rộng để thực hành.

### Bước 1. Đặt câu gốc trong code

Nếu thông báo do backend trả:

```python
from services.i18n import gettext

message = gettext("Saved the project settings for %(name)s.") % {
    "name": display_name,
}
```

Nếu thông báo do JS tạo:

```javascript
notice.textContent = gettext("Saved the project settings for %(name)s.", {
    name: displayName
});
```

Nếu nhãn cố định trong template:

```jinja
<button type="submit">{{ gettext("Save settings") }}</button>
```

Gọi `gettext()` với câu gốc **cố định** giúp Babel nhìn thấy câu khi quét source. Chèn giá trị như tên người sau khi đã chọn câu. Với chuỗi cấu hình hoặc lỗi được truyền qua biến, đánh dấu câu gốc tại nơi khai báo bằng `N_()` để Babel cũng nhận diện được.

Khi một câu tiếng Anh cần hai dạng theo số lượng, có thể dùng `ngettext()` ở Python. Đây là ví dụ minh họa để thêm một câu mới:

```python
from services.i18n import ngettext

label = ngettext(
    "%(count)d file",
    "%(count)d files",
    count,
) % {"count": count}
```

Với tiếng Anh, `count=1` chọn dạng `1 file` và `count=2` chọn `2 files`. Danh mục tiếng Việt có một dạng số nhiều, nên có thể dịch cả hai thành một mẫu như `%(count)d tệp`. Bên JS hiện có thể dùng nhãn trung tính như `Files: %(count)s` để dùng cùng một câu cho mọi số lượng. [Các dạng số nhiều trong catalog](https://babel.pocoo.org/en/stable/messages.html)

### Bước 2. Trích xuất và hợp nhất danh mục

Chạy từ thư mục gốc của repo, trong môi trường Python đã cài dependencies của dự án:

```powershell
python -m pip install -r requirements.txt
pybabel extract -F babel.cfg -k translate -o locales/messages.pot .
pybabel update -i locales/messages.pot -d locales -l vi
```

- `extract` đọc `babel.cfg` và tạo `messages.pot`. Config chỉ định Python, Jinja2 và JS. Tùy chọn `parse_template_string = true` hỗ trợ tìm lời gọi dịch bên trong template literal của JS. Nếu một câu trong biểu thức lồng nhau không có tham chiếu `static/js/` sau khi trích xuất, đưa lời gọi `gettext()` ra biến ở ngoài rồi trích xuất lại.
- `-k translate` đánh dấu thêm tên hàm `translate`, là alias dùng trong email mời Project để gắn locale người nhận.
- `update` hợp nhất mẫu vào danh mục tiếng Việt đang có. Lần tạo danh mục mới dùng `init`. Locale tiếng Việt của dự án đã có file `.po` nên dùng `update` cho thay đổi thường ngày.
- Nếu Windows chưa nhận lệnh `pybabel`, thay `pybabel` bằng `python -m babel.messages.frontend` trong các lệnh trên. [Cấu hình trích xuất](../babel.cfg) · [Lệnh Babel CLI](https://babel.pocoo.org/en/stable/cmdline.html)

### Bước 3. Điền bản dịch và kiểm tra placeholder

Mở `locales/vi/LC_MESSAGES/messages.po` rồi điền:

```po
msgid "Saved the project settings for %(name)s."
msgstr "Đã lưu cài đặt Project cho %(name)s."
```

Kiểm tra tên tham số `name` ở cả hai dòng, xem lại và gỡ `fuzzy` nếu mục đã được xác nhận. Giữ các dòng `#:` được tạo khi trích xuất. Các file `.pot` và `.mo` là sản phẩm sinh từ mã nguồn và danh mục. File `.po` là nơi lưu bản dịch cần quản lý trong Git.

### Bước 4. Kiểm tra trên trang và API

```powershell
pybabel compile -d locales -l vi
python -m unittest discover -s tests -p test_i18n.py
node --check static/js/i18n.js
node --check static/js/chat.js
node --check static/js/admin.js
```

`compile` có thể dùng để thử biên dịch danh mục ra đĩa. Ứng dụng hiện tải `.po` và biên dịch trong RAM. Sau khi sửa file, khởi động lại server, đổi qua lại giữa **Tiếng Việt** và **English**, rồi thao tác đúng màn hình có câu mới.

Nếu một câu vẫn hiện tiếng Anh khi đang chọn tiếng Việt, kiểm tra theo thứ tự:

1. Mở DevTools và kiểm tra `<html lang="vi">`. Với API, kiểm tra request có gửi cookie `tit_locale` tương ứng.
2. Đối chiếu câu gốc trong code với `msgid`, gồm cả dấu chấm, dấu ba chấm, khoảng trắng và dấu câu.
3. Tìm `msgstr` và kiểm tra `fuzzy` trong `.po`.
4. Riêng JS, kiểm tra `#: static/js/...` và tìm câu trong JSON của `#i18n-messages`. Nếu thiếu, chạy lại `extract` và `update` sau khi điều chỉnh lời gọi `gettext()`.
5. Khởi động lại server để loại bỏ danh mục đang được cache. [Danh mục tiếng Việt](../locales/vi/LC_MESSAGES/messages.po) · [Bộ kiểm thử](../tests/test_i18n.py)

## 8. Thử theo dõi một request từ đầu đến cuối

```powershell
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
Invoke-WebRequest -Uri http://127.0.0.1:8080/api/ui-language -Method Post -Body @{ locale = "en" } -WebSession $session
$page = Invoke-WebRequest -Uri http://127.0.0.1:8080/ -WebSession $session
$page.Headers["Content-Language"]
```

Ví dụ giả sử server đang chạy cổng mặc định `8080`. Request đầu nhận `204` và ghi cookie vào `$session`. Request sau gửi lại cookie, middleware chọn `en`, Jinja render trang tiếng Anh, và giá trị cuối cùng in ra `en`. Đổi `locale = "vi"` rồi chạy lại sẽ cho `vi`. [Routes trang và chọn ngôn ngữ](../api/pages.py) · [Cổng mặc định](../config.py)
