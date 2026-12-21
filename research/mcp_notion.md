# Notion MCP — Hướng dẫn pipeline từ API đến backend

Cập nhật theo code trong repo ngày **2026-12-21**, bổ sung tìm và đọc trang. Tài liệu tổng hợp các câu hỏi đã thảo luận, giải thích theo thứ tự chạy thay vì chép lại hội thoại. Các đoạn code rút gọn giữ nguyên ý nghĩa của luồng thực tế.

**Luồng chính: kết nối tài khoản → bật trong chat → nạp công cụ MCP → agent tạo draft → người dùng duyệt → backend ghi sang Notion.**

**Luồng đọc: kết nối tài khoản → bật trong chat → tìm trang → đọc trang đã chọn → agent trả lời/tóm tắt.** Tìm và đọc không tạo draft, không cần bước duyệt ghi. Với yêu cầu tóm tắt một trang, các kết quả tìm kiếm là ứng viên; agent đọc trang phù hợp, hỏi lại khi chưa rõ trang nào, không tự đọc mọi kết quả. Nếu nội dung đọc bị cắt, câu trả lời phải nêu rõ chỉ dựa trên phần đã đọc.

Các ký hiệu `S`, `V`, `K`, `AT1`, `RT1`, `APP1`, `CONN_AN`, `V1` là dữ liệu minh họa, không phải thông tin bí mật thực tế. `APP1` và `CONN_AN` đại diện cho ObjectId; `V1` đại diện cho chuỗi UUID version.

## Mục lục

1. [Hai backend và các khái niệm](#1-hai-backend-và-các-khái-niệm)
2. [Bản đồ code và API](#2-bản-đồ-code-và-api)
3. [Xác thực Tit và lý do chặn session trong URL](#3-xác-thực-tit-và-lý-do-chặn-session-trong-url)
4. [Connect, đăng ký ứng dụng, cấp quyền và callback](#4-connect-đăng-ký-ứng-dụng-cấp-quyền-và-callback)
5. [Access token, refresh token và khóa refresh](#5-access-token-refresh-token-và-khóa-refresh)
6. [Bật Notion trong từng chat](#6-bật-notion-trong-từng-chat)
7. [Nhánh Notion trong chat_stream](#7-nhánh-notion-trong-chat_stream)
8. [load_runtime, MCP session và schemas](#8-load_runtime-mcp-session-và-schemas)
9. [Agent chạy local tool và tạo draft](#9-agent-chạy-local-tool-và-tạo-draft)
10. [Duyệt draft và ghi thật sang Notion](#10-duyệt-draft-và-ghi-thật-sang-notion)
11. [Năm collection MongoDB](#11-năm-collection-mongodb)
12. [Phân quyền, vòng đời và giới hạn](#12-phân-quyền-vòng-đời-và-giới-hạn)
13. [Các cú pháp và giá trị trả về dễ nhầm](#13-các-cú-pháp-và-giá-trị-trả-về-dễ-nhầm)
14. [Kiểm tra và nguồn đối chiếu](#14-kiểm-tra-và-nguồn-đối-chiếu)
15. [Sơ đồ quan hệ collection](#15-sơ-đồ-quan-hệ-collection)

## 1. Hai backend và các khái niệm

```text
Trình duyệt
    │ session đăng nhập Tit; gửi tin nhắn, chọn plugin, duyệt draft
    ▼
Backend Tit — code trong repo này
    │ access token Notion; gửi yêu cầu MCP
    ▼
Notion MCP — https://mcp.notion.com/mcp
    │ phía Notion thực thi thao tác
    ▼
Trang và dữ liệu trong Notion
```

Đây là hai hệ thống backend theo vai trò, không khẳng định mỗi bên chỉ chạy trên một máy. Đăng nhập/cấp quyền OAuth do hệ thống Notion xử lý; Tit nhận kết quả qua callback.

| Khái niệm | Nghĩa trong pipeline |
|---|---|
| HTTPX / `httpx` | Thư viện Python gửi và nhận HTTP; repo dùng `httpx.request` cho OAuth và `httpx.AsyncClient` cho transport MCP. |
| HTTPS / `https://` | HTTP được bảo vệ bằng TLS. Đây là giao thức kết nối, không phải tên thư viện. |
| Endpoint | Địa chỉ API nhận một loại yêu cầu, như token endpoint hoặc `/mcp`. |
| Metadata | Thông tin mô tả server: issuer, các endpoint, phương thức PKCE được hỗ trợ. |
| `.well-known` | Đường dẫn quy ước để phần mềm khám phá cấu hình. Các URL này trả JSON, không nhất thiết là file vật lý. |
| OAuth | Luồng user cấp quyền cho Tit và backend nhận token để truy cập Notion. |
| MCP | Giao thức Tit dùng để hỏi danh sách tool và yêu cầu Notion thực thi tool. |
| Schema / `inputSchema` | Mô tả cấu trúc tham số mà một remote tool nhận. |
| Callback / redirect URI | API Tit nhận kết quả sau khi trình duyệt rời trang cấp quyền Notion để quay về Tit. |
| `client_id` | Định danh **ứng dụng Tit** được Notion cấp khi đăng ký OAuth client; không phải user ID. |
| `connection_version` | Mã nhận diện lần kết nối hiện tại; không phải token. |

Phân biệt ba loại “session”:

| Loại | Dùng làm gì? |
|---|---|
| Phiên đăng nhập Tit | Xác định user nào đang gọi API Tit. |
| Phiên đăng nhập phía Notion | Notion nhận diện tài khoản để hiển thị workspace và màn hình cấp quyền. Cơ chế nội bộ này không có trong repo Tit. |
| `ClientSession` MCP | Đối tượng giao tiếp được Tit tạo khi mở transport MCP bằng access token. |

## 2. Bản đồ code và API

| File | Hàm/class chính và trách nhiệm |
|---|---|
| [app.py](../app.py) | Gắn router với tiền tố `/api`; `plugin_error()` xử lý `PluginError` thành JSON. |
| [api/dependencies.py](../api/dependencies.py) | `_session_id_from_request()`, `get_current_user()`, `_can_access_conversation()`. |
| [api/plugins.py](../api/plugins.py) | `actor()`, `catalog()`, `connect()`, `callback()`, `select()`, `chat_settings()`, API `decide()`, `disconnect()`. |
| [services/integrations/mcp_auth.py](../services/integrations/mcp_auth.py) | `configuration()`, `_client()`, `begin()`, `finish()`, `_credentials()`, `access_token()`, `disconnect()`; OAuth và token. |
| [storage/plugins.py](../storage/plugins.py) | `user_key()`, `connection()`, `setting()`, `is_enabled()`, `set_enabled()`, `clear_thread()`, `ensure_indexes()`. |
| [api/chat.py](../api/chat.py) | `chat_stream()`, `_chat_event_generator()`; nhận tin nhắn, nạp runtime, chạy agent và phát SSE. |
| [services/integrations/plugin_actions.py](../services/integrations/plugin_actions.py) | `Runtime`, `check_chat()`, `checked_connection()`, `load_runtime()`, `read()`, `draft()`, service `decide()`, `recent()`, `public_action()`, `result_url()`. |
| [plugins/notion.py](../plugins/notion.py) | `session()`, `schemas()`, `page_id()`, `read_arguments()`, `write_arguments()`, `fingerprint()`, `PluginError`, `AccessDenied`. |
| [agent.py](../agent.py) | `get_agent()`, `build_agent()`; chọn/cache graph và gắn local tool cho LLM. |
| [agent_tools/notion.py](../agent_tools/notion.py) | `search_notion()`, `read_notion_page()`, `_read()` để tìm/đọc; `prepare_notion_page()`, `prepare_notion_append()`, `_prepare()` để tạo draft. |
| [static/js/plugins.js](../static/js/plugins.js), [static/js/chat.js](../static/js/chat.js) | Chỉ cần đọc điểm nối FE: gửi API Connect/chọn plugin/duyệt, `location.assign()` và `notion_version`. |
| [tests/test_plugins.py](../tests/test_plugins.py) | `NotionTests` kiểm tra OAuth, phân quyền, draft, MCP và xử lý đồng thời bằng môi trường giả lập. |

| API đầy đủ | Xử lý |
|---|---|
| `GET /api/plugins` | Trạng thái cấu hình/kết nối, nhãn workspace, version của user. |
| `POST /api/plugins/notion/connect` | Gọi `begin()`, trả JSON chứa URL cấp quyền. |
| `GET /api/plugins/notion/callback` | Nhận `state/code/iss`, gọi `finish()`, redirect về Tit. |
| `DELETE /api/plugins/notion/connection` | Ngắt kết nối của user. |
| `GET /api/plugins/notion/chats/{thread_id}` | Setting và tối đa 20 action chưa hết hạn gần nhất của user trong chat/project đó. |
| `PUT /api/plugins/notion/chats/{thread_id}` | Bật/tắt lựa chọn dùng Notion theo user và chat. |
| `POST /api/chat/stream` | Gửi tin nhắn, nạp Notion nếu request có `notion_version` khác `None`. |
| `POST /api/plugins/notion/actions/{action_id}/decision` | Duyệt hoặc hủy một draft của user. |

## 3. Xác thực Tit và lý do chặn session trong URL

### 3.1. actor lấy user từ đâu?

Các API quản lý plugin dùng `Depends(actor)` trong [api/plugins.py](../api/plugins.py). FastAPI gọi `actor(request)` để lấy `user_id` trước khi vào thân endpoint:

```text
actor(request)
    → get_current_user(request)
        → _session_id_from_request(request)
        → get_session(session_id)
        → get_user_by_id(session.user_id), kiểm tra active
    → trả str(user["id"])
```

Hàm chung ưu tiên cookie `tit_session`, sau đó `Authorization: Bearer <Tit session>`; `get_current_user()` còn bật hỗ trợ query. Riêng `actor()` chặn request có `session_id` trong query, kể cả khi request đó đồng thời có cookie hợp lệ.

Guest bị chặn với HTTP 401. Với request khác GET/HEAD, `actor()` kiểm tra `Origin` và `Sec-Fetch-Site` theo code. Đây không phải bước kiểm tra access token Notion.

### 3.2. Tại sao cookie thấy được trong F12 nhưng vẫn chặn query?

Hai cách gửi đều mang thông tin xác thực, nhưng có đường rò rỉ khác nhau:

```http
GET /api/plugins
Cookie: tit_session=<phiên Tit>
```

```text
/api/plugins?session_id=<phiên Tit>
```

Session trong URL có thể đi vào link được chia sẻ, lịch sử/bookmark khi mở URL, access log ghi đường dẫn và Referer tùy referrer policy/đích đến. Cookie không được đưa vào URL khi copy link. HTTPS bảo vệ dữ liệu trên đường truyền nhưng không ngăn endpoint hoặc phần mềm ghi log dữ liệu đã nhận.

Ví dụ An gửi Bình URL chứa session của An: nếu hệ thống chấp nhận cách đó, Bình có thể dùng session còn hiệu lực của An. An gửi link không chứa session thì trình duyệt Bình dùng cookie riêng của Bình.

Cookie vẫn là bí mật: ai lấy được cookie còn hiệu lực có thể chiếm phiên. `HttpOnly` hạn chế JavaScript đọc cookie, không che cookie khỏi chủ trình duyệt trong DevTools. [api/auth.py](../api/auth.py), `auth_verify()`, đặt cookie HttpOnly, SameSite=Lax và Secure khi request dùng HTTPS; response đăng nhập còn có trường `token` chứa session Tit. Vì vậy không suy diễn rằng toàn bộ session Tit chỉ tồn tại dưới dạng cookie hoặc không bao giờ được FE nhìn thấy.

### 3.3. Session Tit không được refresh token Notion gia hạn

[config.py](../config.py) hiện có `SESSION_DAYS = 7`. [storage/sessions.py](../storage/sessions.py), `create_session()`, lưu hạn cố định; `get_session()` trả `None` và xóa session nếu hết hạn. Luồng này không tự gia hạn theo mỗi request và không dùng refresh token Notion.

`auth_signout()` trong [api/auth.py](../api/auth.py) xóa session/cookie Tit, không gọi `mcp_auth.disconnect()`. Đăng nhập Tit lại bằng cùng user có thể tiếp tục dùng kết nối Notion đã lưu nếu nó vẫn hợp lệ. Không có bảo đảm “login rồi không bao giờ bị thoát”.

## 4. Connect, đăng ký ứng dụng, cấp quyền và callback

### 4.1. Từ nút Connect đến begin

Trong [static/js/plugins.js](../static/js/plugins.js), handler `connect.onclick` gọi:

```javascript
const data = await api("/notion/connect", "POST");
const url = new URL(data.url);
if (url.origin !== "https://mcp.notion.com") {
    throw new Error(gettext("Invalid Notion address."));
}
location.assign(url.href);
```

Hàm FE `api()` thêm tiền tố `/api/plugins`, dùng `fetch()`, đọc `response.json()` rồi trả object. Backend `connect()`:

```python
@router.post("/notion/connect")
def connect(user_id: str = Depends(actor)):
    return {"url": mcp_auth.begin(user_id)}
```

FE không chạy Python trực tiếp. HTTP request làm backend gọi `begin()`; kết quả chuỗi được bọc trong JSON rồi FE mới mở URL.

### 4.2. configuration đọc cấu hình callback và khóa

`configuration()` trong [services/integrations/mcp_auth.py](../services/integrations/mcp_auth.py) đọc:

| Cấu hình | Mục đích |
|---|---|
| `NOTION_MCP_REDIRECT_URI` | Địa chỉ callback đầy đủ, path phải là `/api/plugins/notion/callback`. |
| `PLUGIN_ENCRYPTION_KEY` | Khóa Fernet hợp lệ để mã hóa/giải mã verifier và bộ token. |

HTTPS được chấp nhận; HTTP chỉ được phép với `localhost` hoặc `127.0.0.1`. Code còn kiểm tra host, path và các thành phần phụ như query/fragment/username. Không ghi giá trị khóa thật vào tài liệu.

Ví dụ callback local:

```text
http://localhost:8080/api/plugins/notion/callback
```

Địa chỉ này được gửi sang Notion qua `redirect_uri` và đăng ký trong `redirect_uris`. Việc nó xuất hiện trên màn hình cấp quyền chỉ báo **nơi sẽ quay về**, không có nghĩa callback đã chạy.

### 4.3. _client: đọc cache hoặc khám phá và đăng ký ứng dụng

`client = _client(redirect)` nhận một **dict đăng ký OAuth**, không phải user và không phải `httpx.Client`.

Năm bước trong `_client()`:

1. Tìm `plugin_oauth_clients` theo `(issuer, redirect_uri)`. Có bản ghi thì `return cached` ngay; không đăng ký lại.
2. Gọi GET hai metadata endpoint.
3. Kiểm tra metadata.
4. Gửi đăng ký ứng dụng để nhận `client_id`.
5. Lưu/tái sử dụng bản ghi MongoDB và trả dict cho `begin()`.

Hai URL bước 2:

```text
https://mcp.notion.com/.well-known/oauth-protected-resource/mcp
https://mcp.notion.com/.well-known/oauth-authorization-server
```

Ví dụ dữ liệu rút gọn, không phải phản hồi live đã xác minh:

```json
{
  "resource": "https://mcp.notion.com/mcp",
  "authorization_servers": ["https://mcp.notion.com"]
}
```

```json
{
  "issuer": "https://mcp.notion.com",
  "registration_endpoint": "https://mcp.notion.com/register",
  "authorization_endpoint": "https://mcp.notion.com/authorize",
  "token_endpoint": "https://mcp.notion.com/token",
  "revocation_endpoint": "https://mcp.notion.com/revoke",
  "code_challenge_methods_supported": ["S256"]
}
```

Các path endpoint ở ví dụ là minh họa; code lấy endpoint thực tế từ metadata.

Bước 3 kiểm tra bốn điều kiện:

| Biến | Điều kiện |
|---|---|
| `valid_resource` | `resource == SERVER` và `authorization_servers` chứa `ORIGIN`. |
| `valid_issuer` | Metadata khai báo `issuer == ORIGIN`. |
| `supports_pkce` | Danh sách phương thức challenge có `S256`. |
| `has_endpoints` | `registration_endpoint`, `authorization_endpoint`, `token_endpoint` đều có giá trị truthy. |

`all(...)` yêu cầu tất cả giá trị được đánh giá là đúng. `has_endpoints` không tự chứng minh URL hoạt động hoặc xác thực đầy đủ kiểu dữ liệu của metadata. `_trusted()` kiểm tra URL dùng HTTPS và netloc đúng `mcp.notion.com` khi gọi OAuth; các URL authorize/token cũng được kiểm tra khi lưu.

Bước 4 gửi:

```python
registration = _request("POST", metadata["registration_endpoint"], json={
    "client_name": "Tit Chatbot",
    "redirect_uris": [redirect],
    "response_types": ["code"],
    "grant_types": ["authorization_code", "refresh_token"],
    "token_endpoint_auth_method": "none",
})
```

| Trường | Tit đang đăng ký điều gì? |
|---|---|
| `client_name` | Tên ứng dụng hiển thị là Tit Chatbot. |
| `redirect_uris` | Các callback của ứng dụng. |
| `response_types: ["code"]` | Sau cấp quyền, muốn nhận authorization code. Trong từng lượt authorize, `begin()` dùng tham số số ít `response_type=code`. |
| `grant_types` | Dùng code để xin bộ token ban đầu; dùng refresh token để xin bộ token tiếp theo. Đây chưa phải thao tác đổi token. |
| `token_endpoint_auth_method: "none"` | Không dùng client secret để xác thực ứng dụng tại token endpoint. Luồng vẫn cần code + verifier, hoặc refresh token hợp lệ. |

`client_id` không phải user ID và không phải mật khẩu. An và Bình dùng chung đăng ký ứng dụng nhưng có bộ token/kết nối riêng.

Bước 5 lấy `registration["client_id"]` và các endpoint, lưu bằng `find_one_and_update(..., upsert=True, return_document=ReturnDocument.AFTER)`. `$setOnInsert` chỉ ghi fields khi tạo mới. Nếu đụng unique index trong quá trình tạo đồng thời, `DuplicateKeyError` được xử lý bằng đọc lại bản ghi.

Ba nhánh trả về của `_client()` là `return cached`, `return clients.find_one_and_update(...)` và `return clients.find_one(query)` trong nhánh lỗi trùng. Vì vậy `client = _client(redirect)` nhận được dict khi thành công.

### 4.4. begin tạo phiếu chờ và chuỗi URL

`begin()` tạo hai chuỗi ngẫu nhiên độc lập:

```text
state = S
verifier = V
challenge = Base64URL(SHA256(V)), bỏ dấu = cuối
```

Lưu phiếu trong `plugin_oauth_states`:

```text
_id = SHA256(S)
user_id + plugin_id
client = _id bản ghi OAuth client
verifier = Fernet(V)
expires_at = hiện tại + 10 phút
```

Sau đó dựng các tham số:

```python
params = {
    "client_id": client["client_id"],
    "redirect_uri": redirect,
    "response_type": "code",
    "scope": "default",
    "resource": SERVER,
    "state": state,
    "code_challenge": challenge,
    "code_challenge_method": "S256",
    "prompt": "consent",
}
return client["authorize"] + "?" + urlencode(params)
```

`client["authorize"]` là URL cấp quyền. `?` bắt đầu query string. `urlencode(params)` chuyển dict thành `key=value&key=value` và mã hóa ký tự đặc biệt. Ví dụ `http://...` trong tham số có thể thành `http%3A%2F%2F...`.

Phân biệt kết quả và tác dụng:

```text
_client() → dict thông tin đăng ký ứng dụng
begin()   → str URL đi sang Notion, chưa tự mở trang
connect() → JSON {"url": URL}
FE        → location.assign(URL), trình duyệt mới mở trang Notion
```

### 4.5. Vì sao trang cấp quyền hiện workspace của người dùng?

Đây là giao diện phía Notion. Notion nhận diện tài khoản đang đăng nhập của trình duyệt để hiển thị workspace có thể chọn; Tit không dùng `client_id` để suy ra workspace và không vẽ dropdown này.

Tên “Tit Chatbot” đến từ đăng ký ứng dụng mà `client_id` nhận diện. Callback hiển thị đến từ `redirect_uri`. Danh sách quyền là nội dung phía Notion trình bày; phạm vi tool mà repo Tit sử dụng còn bị giới hạn bởi `SUPPORTED` và local tools.

An có thể đang đăng nhập tài khoản Tit của An nhưng phiên Notion trong trình duyệt lại thuộc tài khoản Notion khác. Mối liên hệ được thiết lập khi An thực hiện cấp quyền; tên tài khoản/workspace không tự được suy ra từ user Tit.

### 4.6. Bấm Tiếp tục, callback và issuer

Sau khi hoàn tất các bước cấp quyền phía Notion, Notion chuyển trình duyệt về callback, ví dụ:

```text
http://localhost:8080/api/plugins/notion/callback
    ?state=S
    &code=K
    &iss=https%3A%2F%2Fmcp.notion.com
```

Đây là request GET mới vào Tit. `begin()` đã chạy xong, không “chạy tiếp” sau khi user nhấn nút. Trình duyệt gửi cookie Tit phù hợp khi quay lại Tit.

```python
def callback(state: str, code: str = "", iss: str = "",
             user_id: str = Depends(actor)):
    try:
        mcp_auth.finish(user_id, state, code, iss)
        status = "connected"
    except PluginError:
        status = "failed"
    return RedirectResponse("/?notion=" + status, status_code=303)
```

Đoạn trên rút gọn headers. Code thực tế đặt `Referrer-Policy: no-referrer` và `Cache-Control: no-store`. `actor()` phải xác thực thành công trước khi chạy thân callback; lỗi 401 ở dependency không được khối `try` này chuyển thành `/?notion=failed`.

`iss` do server cấp quyền đưa vào phản hồi, là định danh issuer, ở đây mong đợi `https://mcp.notion.com`. FastAPI đọc query rồi truyền vào tham số `iss`. Khi gọi `finish(user_id, state, code, iss)` theo vị trí, đối số thứ tư đi vào tham số tên `issuer` của `finish()`. Đây không phải ID ngẫu nhiên theo user hay một token.

### 4.7. finish kiểm tra phiếu, đổi code và lưu kết nối

Thứ tự thực tế:

1. Băm state nhận được; `find_one_and_delete()` tìm và xóa phiếu khớp hash, user, plugin và còn hạn.
2. Kiểm tra có phiếu, có code, `issuer == ORIGIN`. State bị tiêu thụ trước các bước sau; lỗi sau đây cần bắt đầu lượt kết nối mới.
3. Đọc OAuth client theo `challenge["client"]`; giải mã verifier bằng `_open()`.
4. `_request("POST", client["token"], data=...)` gửi code + verifier + client_id + redirect_uri + resource sang Notion.
5. Nhận dict `tokens`; gọi `_credentials()` mã hóa token và tính hạn.
6. Upsert `plugin_connections` theo `(user_id, plugin_id)`, đặt `status="connected"` và version mới.
7. `finish()` kết thúc, trả `None` nếu thành công; `callback()` mới trả redirect về trang chính.

`_request()` gọi `_trusted()`, rồi `httpx.request(..., timeout=15)`; `response.json()` chuyển phản hồi JSON thành dữ liệu Python. Nó nhận diện HTTP 400 kèm `error="invalid_grant"` thành `GrantExpired`, còn lỗi HTTP/JSON thông thường thành `PluginError`.

`tokens` là dict, không phải tuple hai chuỗi. Ví dụ minh họa:

```json
{
  "access_token": "AT1",
  "refresh_token": "RT1",
  "expires_in": 3600,
  "workspace_name": "Workspace ví dụ",
  "workspace_id": "workspace-example"
}
```

3600 chỉ là ví dụ tính toán, không cố định thời hạn thật của Notion. Code bắt buộc access token nhưng chấp nhận thiếu refresh token, expires_in hoặc tên workspace.

```python
workspace_name = tokens.get("workspace_name") or tokens.get("workspace_id") or "Notion"
```

Dòng này chọn nhãn hiển thị đầu tiên có giá trị truthy. Nhãn không quyết định user Tit sở hữu kết nối.

`**_credentials(tokens)` đưa các key `encrypted_credentials` và `token_expires_at` vào dict `fields` cùng `status`, `server_url`, `client`, `connection_version`, `updated_at` và `account_label`. `client` ở đây lưu `client["_id"]` của MongoDB, không phải `client["client_id"]` do Notion cấp.

`update_one(store.user_key(user_id), ..., upsert=True)` cập nhật kết nối của đúng user; nếu chưa có thì tạo. `$setOnInsert` giữ `created_at` cũ khi cập nhật. `$unset` trong `finish()` xóa `refresh_lease`; code này không đồng thời unset `lease_until` như nhánh refresh.

### 4.8. F12 thấy gì, và vì sao tham số URL chưa đủ lấy token?

| Thấy trong trình duyệt | Không được API kết nối trả về trình duyệt |
|---|---|
| URL authorize có client_id, redirect_uri, state, challenge; callback có code/state/iss | Verifier gốc, khóa Fernet, bộ token Notion; request đổi token chạy server-to-server. |

Authorization code không phải OTP, không phải challenge và chưa phải access token. `_open(challenge["verifier"])` giải mã verifier trong DB, không giải mã authorization code. Decode Base64URL của challenge chỉ ra hash; không đảo SHA-256 để lấy verifier ngẫu nhiên đủ dài trong thực tế.

An bắt đầu OAuth, Bình copy callback của An và mở bằng phiên Tit của Bình: user không khớp phiếu nên không lấy được verifier của An. Điều này vẫn đúng nếu cùng một chat.

Giới hạn: URL/state/code vẫn là dữ liệu cần giữ riêng. Có cả phiên Tit của An hoặc quyền kiểm soát trình duyệt/backend thì lập luận “chỉ có URL” không còn áp dụng. URL authorize chưa dùng bị lộ có thể bị lợi dụng để lừa user hoàn tất cấp quyền với tài khoản Notion khác; không coi state lộ là vô hại. Các kiểm tra issuer/state không phải chữ ký bảo đảm mọi tham số URL không thể bị sửa.

## 5. Access token, refresh token và khóa refresh

### 5.1. Ai cấp, ai giữ và dùng để làm gì?

| Giá trị | Nguồn | Nơi dùng |
|---|---|---|
| Session Tit | Tit cấp qua luồng đăng nhập | Trình duyệt/consumer gửi cho API Tit để nhận diện user. |
| Access token Notion | OAuth token endpoint Notion | Backend Tit gửi `Authorization: Bearer ...` cho MCP. |
| Refresh token Notion | OAuth token endpoint Notion | Backend Tit gửi token endpoint để xin bộ token mới. |

Hai token là các chuỗi mà backend dùng theo giao thức; repo không giải mã nội dung token để tìm user hoặc hạn. Việc mã hóa để lưu DB là lớp bảo vệ riêng của Tit.

`_credentials()` tạo:

```python
{
    "encrypted_credentials": _seal({
        "access_token": access,
        "refresh_token": refresh,
    }),
    "token_expires_at": expires_at,
}
```

Hai token được gom vào JSON rồi mã hóa Fernet thành **một chuỗi**. `_open()` dùng cùng khóa `PLUGIN_ENCRYPTION_KEY` để lấy lại dữ liệu gốc. Đây là mã hóa có thể giải mã, khác SHA-256 dùng để băm state/schema/arguments. Token rõ tồn tại trong bộ nhớ backend khi sử dụng.

### 5.2. Thời hạn và chính sách phía Notion

Phân biệt thông tin từ code với chính sách dịch vụ:

- Code dùng `expires_in` nếu có để tính `token_expires_at`. Thiếu trường này thì lưu `None`; không có nghĩa Notion cam kết token sống mãi.
- Code không lưu hạn riêng của refresh token.
- Theo [tài liệu Notion về token lifecycle](https://developers.notion.com/guides/mcp/build-mcp-client.md#token-lifecycle), đối chiếu ngày 2026-12-10: access token hiện khoảng 8 giờ nhưng phải dùng `expires_in`; refresh token có hạn tối đa 180 ngày từ lúc cấp quyền và grant có thể kết thúc sớm hơn.
- [Tài liệu rotation](https://developers.notion.com/guides/mcp/build-mcp-client.md#refresh-token-rotation) mô tả việc cấp refresh token mới khi refresh. Thay chuỗi không làm mốc 180 ngày từ lần cấp quyền ban đầu bắt đầu lại.

Không hard-code các giá trị chính sách vào cách hiểu code. Hết hiệu lực/thu hồi vẫn có thể yêu cầu user kết nối lại; refresh token không gia hạn session Tit 7 ngày.

### 5.3. access_token chỉ kiểm tra khi có yêu cầu sử dụng

`load_runtime()` và service `decide()` gọi `mcp_auth.access_token(conn)`:

```python
secret = _open(conn["encrypted_credentials"])
expiry = conn.get("token_expires_at")

if expiry is None or expiry.replace(tzinfo=timezone.utc) > store.now() + timedelta(seconds=30):
    return secret["access_token"]
```

Còn hơn 30 giây thì dùng token hiện tại; còn tối đa 30 giây hoặc đã hết hạn thì thử refresh. Không có scheduler chạy nền mỗi 30 giây. User quay lại sau thời gian không sử dụng thì backend mới kiểm tra/refresh khi cần token.

`tzinfo=timezone.utc` gắn thông tin UTC+0. `replace(tzinfo=...)` giữ nguyên con số giờ, không chuyển giờ như `astimezone()`. Code coi expiry từ DB là giờ UTC và gắn nhãn UTC để so sánh với `store.now()`, vốn dùng `datetime.now(timezone.utc)`. Ví dụ 10:00 UTC tương ứng 17:00 ở Việt Nam; gắn múi giờ không gia hạn token.

### 5.4. run_in_threadpool và await

```python
token = await run_in_threadpool(mcp_auth.access_token, conn)
```

1. Đưa **hàm** `mcp_auth.access_token` và đối số `conn` cho thread pool.
2. Worker gọi `mcp_auth.access_token(conn)`, có thể chờ MongoDB/HTTP đồng bộ.
3. `await` đợi kết quả; event loop có thể xử lý công việc khác, nhưng `load_runtime()` chưa đi xuống dòng sau.
4. Chuỗi access token trả về được gán vào `token`.

Không viết dấu ngoặc sau tên hàm ở đối số đầu vì đang nhờ thread pool gọi hàm. `run_in_threadpool(mcp_auth.access_token(conn))` sẽ gọi hàm trước khi giao việc, khác ý nghĩa hiện tại.

### 5.5. Vì sao cần khóa refresh 45 giây?

Hai request của **cùng user, cùng kết nối** có thể cùng đọc AT1 sắp hết hạn và RT1. Ví dụ An gửi từ hai tab. Refresh đồng thời có thể xung đột với rotation.

```text
A tạo chuỗi LOCK_A
B tạo chuỗi LOCK_B
    ↓
Chỉ request cập nhật điều kiện khóa thành công mới được refresh.
Tạo chuỗi UUID chưa có nghĩa đã sở hữu khóa.
```

An và Bình có bản ghi kết nối khác nhau nên có thể refresh độc lập, kể cả cùng chat. Đây là khóa theo connection, không theo chat.

### 5.6. Lấy khóa trong MongoDB

```python
coll = get_collection("plugin_connections")
query = {
    "_id": conn["_id"],
    "connection_version": conn["connection_version"],
    "status": "connected",
    "encrypted_credentials": conn["encrypted_credentials"],
}
lease = uuid4().hex
no_active_lease = [
    {"refresh_lease": {"$exists": False}},
    {"lease_until": {"$lt": store.now()}},
]
locked = coll.update_one(
    {**query, "$or": no_active_lease},
    {"$set": {
        "refresh_lease": lease,
        "lease_until": store.now() + timedelta(seconds=45),
    }},
)
```

`coll` là đối tượng collection đã chọn, không phải toàn bộ dữ liệu bảng. `query` yêu cầu đúng bản ghi, version, trạng thái và ciphertext đang giữ. So sánh ciphertext giúp chặn request dùng snapshot token cũ sau khi request khác refresh xong.

`$or` cho lấy khóa nếu chưa có `refresh_lease` hoặc `lease_until` đã qua. MongoDB kiểm tra điều kiện và cập nhật một document nguyên tử. `locked.modified_count == 1` nghĩa là lấy được khóa; không sửa được thì báo `PluginError`. Request thua không tự chờ 45 giây rồi retry.

45 giây là hạn giữ khóa theo quy ước ứng dụng: **không sleep 45 giây, không TTL index, không xóa connection và không tự gia hạn lease**. Nếu process chết, request sau có thể lấy lại khi mốc đã qua; không coi đây là bảo đảm khóa vô hạn cho mọi độ trễ.

### 5.7. Xin token mới, lưu và nhả khóa

```python
owner = {**query, "refresh_lease": lease}
```

`owner` chứng minh bản ghi vẫn như cũ và mã khóa vẫn của request này. Sau đó trong `try`:

1. Thiếu refresh token → ném `GrantExpired`.
2. Đọc OAuth client từ `plugin_oauth_clients` bằng `conn["client"]`.
3. POST token endpoint với `grant_type="refresh_token"`, `resource`, `client_id` và refresh token.
4. `new_data = _credentials(tokens, secret["refresh_token"])` mã hóa bộ mới và tính hạn. Có refresh token mới thì dùng; không có thì giữ token cũ theo logic fallback của code.
5. Cập nhật dưới điều kiện `owner` và xóa hai trường khóa.

```python
result = coll.update_one(
    owner,
    {"$set": new_data, "$unset": {"refresh_lease": "", "lease_until": ""}},
)
if not result.matched_count:
    raise PluginError(...)
return tokens["access_token"]
```

`coll` đã xác định collection; `owner` là điều kiện tìm document; `$set` ghi bộ token mới; `$unset` xóa trường chứ không gán chuỗi rỗng. Lệnh này không có `upsert=True`, nên không khớp thì không tự tạo bản ghi. `result` là kết quả thao tác, không phải document token.

`except GrantExpired` cập nhật `status="reconnect"` dưới điều kiện owner rồi `raise` lại. HTTP 400 `invalid_grant` được `_request()` chuyển thành lỗi này. Lỗi mạng thông thường không tự đi vào nhánh đánh dấu reconnect.

`finally` chạy khi rời `try` cả lúc lỗi lẫn khi chuẩn bị `return`:

```python
coll.update_one(
    {"_id": conn["_id"], "refresh_lease": lease},
    {"$unset": {"refresh_lease": "", "lease_until": ""}},
)
```

Chỉ xóa khóa còn đúng mã của mình; không xóa lease của request khác. Thành công đã unset khóa thì lần dọn này không khớp và không cần thay đổi. Cập nhật refresh không đổi `connection_version`; kết nối lại qua OAuth mới đổi version.


## 6. Bật Notion trong từng chat

### 6.1. Đã kết nối không có nghĩa mọi chat tự dùng Notion

[api/plugins.py](../api/plugins.py), `select()`, nhận:

```http
PUT /api/plugins/notion/chats/chat-A
Content-Type: application/json

{"enabled": true, "version": "<connection_version hiện tại>"}
```

`Selection.enabled` là `StrictBool`; `version` là chuỗi tối đa 64 ký tự hoặc `None`. Muốn bật phải có version khớp, dù model cho phép bỏ trường. `actor()` lấy user từ phiên Tit, không lấy user_id tùy ý trong body.

```python
conv = authorized_chat(user_id, thread_id)
conn = store.connection(user_id)
if body.enabled and (
    not conn
    or conn["status"] != "connected"
    or conn["connection_version"] != body.version
):
    raise PluginError(...)
if conv:
    store.set_enabled(user_id, conv, conn, body.enabled)
return {"enabled": body.enabled, "new_chat": conv is None}
```

`authorized_chat()` trả chat đã được `check_chat()` kiểm tra quyền; chat tồn tại nhưng không có quyền sẽ báo lỗi. Chỉ khi chưa có chat mới trả `None`. `check_chat()` yêu cầu user active, chat đúng project; chat cá nhân phải đúng owner, chat project cần membership.

Khi bật, `set_enabled()` upsert setting theo `(user_id, thread_id, plugin_id)`, gắn connection ID/version. Khi tắt, xóa setting và hủy action pending của chính user trong chat đó. Tắt không cần connection còn hợp lệ; điều kiện kiểm tra kết nối chỉ chạy khi `body.enabled` là true.

### 6.2. Chat mới và chat cũ

| Tình huống | API select làm gì? |
|---|---|
| Chat đã tồn tại, có quyền | Lưu bật/tắt ngay vào `chat_plugin_settings`. |
| Chat chưa tồn tại | Trả lựa chọn và `new_chat=true`; chưa lưu setting, đợi `chat_stream()` tạo chat và xác định quyền. |
| Chat tồn tại nhưng không có quyền | Báo lỗi, không xử lý như chat mới. |

`enabled=true, new_chat=true` không chứng minh setting đã tồn tại trong DB. FE giữ lựa chọn tạm theo ngữ cảnh; khi gửi tin nhắn có notion_version, backend mới hoàn tất lưu.

Chat cũ vẫn dùng Notion bình thường: setting đã được lưu lúc bật công tắc; `load_runtime()` sẽ kiểm tra setting đó. Khối `if not conv` trong chat chỉ dành cho bước lưu lựa chọn của chat mới.

## 7. Nhánh Notion trong chat_stream

Code chính: [api/chat.py](../api/chat.py), `chat_stream()`. Ví dụ request rút gọn:

```json
{
  "thread_id": "chat-A",
  "message": "Tạo trang ghi chú trong trang Notion này: ...",
  "notion_version": "<version đã chọn>"
}
```

### 7.1. Đọc request và kiểm tra phạm vi

`data = await request.json()` đọc body; `user_message` lấy message, `thread_id` chọn chat và `selected_model` chọn model. Backend xác định user, đọc `conv = get_conversation(thread_id)`, kiểm tra quyền chat và project. Các kiểm tra này chạy trước phần Notion.

`notion_version = data.get("notion_version")` là tín hiệu sử dụng Notion cho **lượt chat này**. Nếu khác `None`, code yêu cầu chuỗi, user đăng nhập, kết nối connected và version khớp. Nếu thiếu hoặc JSON null, nhánh nạp Notion bị bỏ qua dù trong DB còn setting.

### 7.2. Tại sao tạo chat rồi mà conv vẫn có thể None?

Thứ tự rút gọn:

```python
conv = get_conversation(thread_id)  # Đọc ban đầu; chat mới thì None.

# Kiểm tra quyền, kết nối và các điều kiện khác...

create_or_update_conversation(
    thread_id, user_message, user_id=user_id,
    is_temporary=is_temporary, project_id=project_id,
)
```

Cập nhật DB không tự cập nhật biến `conv` đã đọc. Nếu ban đầu chưa có chat, sau khi tạo document thì DB có chat nhưng `conv` vẫn là `None`.

### 7.3. Chuẩn bị runtime

```python
runtime = None
if notion_version is not None:
    if not conv:
        new_chat = plugin_actions.check_chat(user_id, thread_id, project_id or "")
        plugin_store.set_enabled(user_id, new_chat, conn, True)
    runtime = await plugin_actions.load_runtime(
        user_id, thread_id, project_id or "", notion_version
    )
```

- `runtime=None`: chưa có gói thông tin Notion cho lượt này.
- `if not conv`: chat vừa được tạo trong request. `check_chat()` đọc lại DB và kiểm tra quyền; không tạo chat. `set_enabled(..., True)` lưu lựa chọn tạm trước đó.
- `project_id or ""`: có ID thì truyền ID, không có thì truyền chuỗi rỗng theo quy ước chat cá nhân.
- Dòng `load_runtime()` nằm **ngoài** khối `if not conv` nhưng **trong** khối `if notion_version is not None`. Vì vậy cả chat mới lẫn chat cũ yêu cầu Notion đều chạy.
- Chat cũ không được tự bật lại; setting phải vượt qua kiểm tra trong `load_runtime()`.

### 7.4. Lấy agent, lưu tin nhắn và truyền sang stream

```python
agent = get_agent(selected_model, tuple(runtime.schemas)) if runtime else get_agent(selected_model)
save_chat_message(thread_id, "user", user_message, user_id=user_id)
```

Cách đọc tương đương:

```python
if runtime:
    agent = get_agent(selected_model, tuple(runtime.schemas))
else:
    agent = get_agent(selected_model)
```

`tuple(runtime.schemas)` lấy các **key tên remote tool**, không lấy nội dung schema. `get_agent()` chưa chạy LLM; nó lấy hoặc xây dựng graph phù hợp.

`save_chat_message()` trong [storage/conversations.py](../storage/conversations.py) lưu message vào `chat_messages` của Tit, kèm user/sender và scope liên quan. Đây không phải ghi trang Notion. Nếu nạp runtime lỗi ở phía trước, chưa chạy tới dòng lưu message này, dù conversation có thể đã được tạo/cập nhật.

`config["configurable"]["thread_id"]` chỉ định thread cho graph/checkpoint. `_apply_chat_context()` thiết lập user, model, project, ngôn ngữ và các ngữ cảnh tool chung. Phần Notion runtime được đưa riêng sang generator:

```python
return StreamingResponse(
    _chat_event_generator(
        plugin_runtime=runtime,
        agent=agent,
        # Đã lược các tham số thread, user, message, config, project...
    ),
    media_type="text/event-stream",
    # Đã lược headers.
)
```

Đây là đoạn minh họa đã lược tham số, không phải bản sao để chạy độc lập. `StreamingResponse` tiêu thụ generator sau khi endpoint trả về. Truyền `plugin_runtime` cho hàm nội bộ không có nghĩa serialize toàn bộ Runtime hoặc token xuống FE.

## 8. load_runtime, MCP session và schemas

### 8.1. load_runtime trả gói thông tin gì?

[services/integrations/plugin_actions.py](../services/integrations/plugin_actions.py), `load_runtime()`:

```python
async def load_runtime(user_id, thread_id, project_id, version):
    conn = checked_connection(user_id, thread_id, project_id, version)
    token = await run_in_threadpool(mcp_auth.access_token, conn)
    async with notion.session(token) as active:
        schemas = await notion.schemas(active)
    if not schemas:
        raise notion.PluginError(...)
    return Runtime(user_id, thread_id, project_id, version, schemas)
```

| Bước | Nhận gì? | Làm gì, trả gì? |
|---|---|---|
| `checked_connection()` | User/chat/project/version | Kiểm tra quyền chat, connection, setting enabled, ID/version khớp; trả document connection. |
| `access_token()` qua thread pool | Document connection | Giải mã/refresh nếu cần; trả chuỗi token. |
| `notion.session(token)` | Chuỗi access token | Mở phiên MCP; cung cấp đối tượng `active` trong khối with. |
| `notion.schemas(active)` | Đối tượng MCP | Hỏi danh sách tool, giữ schema của tool hỗ trợ; trả dict. |
| `Runtime(...)` | Identity/scope/version/schemas | Gói năm trường cho lượt xử lý. |

`Runtime` là `@dataclass(frozen=True)` chứa `user_id`, `thread_id`, `project_id`, `connection_version`, `schemas`. Frozen hạn chế gán lại thuộc tính thông thường, không biến dict schemas bên trong thành một cấu trúc bất biến sâu. Nó không chứa access token hay session còn mở.

### 8.2. active được tạo từ đâu?

[plugins/notion.py](../plugins/notion.py), `session()`, dùng `@asynccontextmanager`:

```python
async with httpx.AsyncClient(
    headers={"Authorization": "Bearer " + token}, timeout=20
) as client:
    async with streamable_http_client(SERVER, http_client=client) as (reader, writer, _):
        async with ClientSession(reader, writer) as active:
            await active.initialize()
            yield active
```

Đoạn trên lược phần timeout tổng và xử lý lỗi:

- `httpx.AsyncClient` giữ cấu hình HTTP và Bearer token.
- `streamable_http_client` mở transport MCP tới `https://mcp.notion.com/mcp`, cung cấp luồng đọc/ghi.
- `ClientSession` cung cấp phương thức `initialize()`, `list_tools()`, `call_tool()`.
- `initialize()` khởi tạo phiên giao thức theo code SDK repo hiện tại. Đây không phải đăng ký lại OAuth client.
- `yield active` cho thân `async with notion.session(token) as active` dùng đối tượng phiên; ra khỏi khối sẽ đóng các lớp context manager.
- Code có timeout tổng 35 giây cho phạm vi session và cấu hình timeout HTTP 20 giây. Lỗi SDK/transport được đổi thành thông báo `PluginError` chung; `PluginError` nội bộ được giữ lại để không mất thông báo nghiệp vụ khi task group đóng.

Có thể gọi `notion.session()` nhiều lần bằng token còn hiệu lực, không cần mỗi lần lại mở màn hình cấp quyền. Các biến cùng tên `active` ở hai lời gọi không phải một session sống mãi.

### 8.3. schemas lấy danh sách theo trang và lọc tool

```python
async def schemas(active):
    result = {}
    cursor = None
    for _ in range(20):
        page = await active.list_tools(cursor=cursor)
        result.update({
            tool.name: tool.inputSchema
            for tool in page.tools
            if tool.name in SUPPORTED
        })
        cursor = page.nextCursor
        if not cursor:
            return result
    raise PluginError(N_("The Notion tool list is too large."))
```

Giải thích từng biến và dòng:

| Code | Ý nghĩa |
|---|---|
| `result = {}` | Dict tích lũy `{tên tool: inputSchema}` qua các trang. |
| `cursor = None` | Lấy trang đầu; chưa có dấu chỉ trang tiếp theo. |
| `for _ in range(20)` | Tối đa 20 lượt lấy trang. `_` là biến lặp không cần dùng. |
| `await active.list_tools(cursor=cursor)` | Gửi yêu cầu MCP lấy một trang catalog tool; không đọc trang ghi chú. |
| `page.tools` | Các đối tượng tool trong trang vừa nhận. |
| `tool.name` / `tool.inputSchema` | Tên remote tool / JSON Schema mô tả tham số đầu vào. |
| `result.update(...)` | Thêm/cập nhật entry cho các tên thuộc allowlist. |
| `page.nextCursor` | Dấu chỉ opaque để lấy trang sau; không nhất thiết là số trang. |
| `if not cursor: return result` | Danh sách đã hết, trả kết quả. |
| `raise` cuối | Đã đọc 20 trang mà vẫn chưa kết thúc thì báo lỗi, không trả kết quả một phần. |

Dòng comprehension tương đương:

```python
for tool in page.tools:
    if tool.name in SUPPORTED:
        result[tool.name] = tool.inputSchema
```

`WRITE_TOOLS` gồm `notion-create-pages`, `notion-update-page`; `READ_TOOLS` gồm `notion-search`, `notion-fetch`. `SUPPORTED` là hợp của hai nhóm. Notion có thể trả thêm tool khác; code bỏ qua. Kết nối chỉ cung cấp tool đọc vẫn dùng được.

**Mỗi trang có bao nhiêu tool?** Repo không truyền page size khi lấy catalog, nên không cố định con số đó; số thực tế là `len(page.tools)`. `20` là số trang catalog tối đa. Dict kết quả có tối đa bốn tên tool theo allowlist hiện tại. `recent()` lấy tối đa 20 action là giới hạn khác, không liên quan phân trang catalog hoặc số kết quả tìm trang.

Ví dụ:

```text
Trang 1: create-pages, search; nextCursor=C2
    → giữ schema create-pages và search
Trang 2: update-page; nextCursor=None
    → giữ thêm schema update-page, trả dict
```

Schema ví dụ rút gọn chỉ để giải thích:

```json
{
  "type": "object",
  "properties": {
    "page_id": {"type": "string"},
    "content": {"type": "string"}
  },
  "required": ["page_id", "content"]
}
```

Schema này nói đầu vào cần page_id/content dạng chuỗi; không phải toàn bộ schema Notion live. Trong `load_runtime()`, session đã đóng sau khi lấy schema; dữ liệu dict vẫn còn. Không tìm được tool hỗ trợ thì `load_runtime()` báo lỗi, không tự bỏ qua Notion để trả thành công.

## 9. Agent chạy local tool và tạo draft

### 9.1. get_agent dùng tên remote tool để chọn local tool

[agent.py](../agent.py), `get_agent()`, cache graph theo `(model, danh sách tên tool đã sắp xếp và loại trùng)`. Graph có thể được dùng lại; không cache token của user vào agent.

`build_agent()` thực hiện:

```python
active_tools = list(tools)
if plugin_names:
    from agent_tools.notion import TOOLS
    active_tools.extend(TOOLS[name] for name in plugin_names)
llm_with_tools = llm.bind_tools(active_tools)
```

Ánh xạ trong [agent_tools/notion.py](../agent_tools/notion.py):

| Remote tool name từ Notion | Local tool được bind cho LLM |
|---|---|
| `notion-create-pages` | `prepare_notion_page(parent_page, title, content)` |
| `notion-update-page` | `prepare_notion_append(page, content)` |
| `notion-search` | `search_notion(query)` |
| `notion-fetch` | `read_notion_page(page)` |

LLM thấy mô tả/signature của **local tools**. Remote schema được backend giữ để dựng/validate payload; code không trực tiếp bind nguyên bộ tool từ server cho LLM. Prompt hướng dẫn tìm và đọc trang trước khi tóm tắt; hỏi lại nếu trang đích chưa rõ. Các thao tác ghi vẫn báo draft đang chờ duyệt.

Nội dung hướng dẫn Notion nằm trong `NOTION_PROMPT` tại [prompts/notion.py](../prompts/notion.py). [agent.py](../agent.py) import hằng số này và nối vào `dynamic_system_prompt` khi `plugin_names` có tool. Việc tách file giữ nguyên nội dung prompt và điều kiện áp dụng; không đổi DB hoặc cần migration.

### 9.2. Runtime đến local tool bằng ContextVar

Trong [api/chat.py](../api/chat.py), `_chat_event_generator()`:

```python
stream_ctx = contextvars.copy_context()
stream_ctx.run(plugin_actions.current_runtime.set, plugin_runtime)
```

Sau đó khởi tạo và duyệt `agent.stream(...)` trong chính context đó bằng `stream_ctx.run(...)`. Việc copy/run giữ ngữ cảnh xuyên các lần generator yield qua thread pool của response.

Local tool không nhận user_id/connection_version từ LLM. `read()` và `draft()` đọc:

```python
ctx = current_runtime.get()
```

để biết user, chat, project, version và remote schema do backend đã chuẩn bị. Runtime của An và Bình độc lập theo lượt xử lý dù có thể dùng chung graph và cùng chat project.

Luồng graph khi gọi tool Notion:

```text
HumanMessage
    → chatbot node gọi LLM
    → LLM trả yêu cầu gọi local tool
    → ToolNode chạy tool tìm/đọc hoặc tool chuẩn bị draft
    → ToolMessage trả về graph
    → chatbot có thể đọc kết quả và trả lời
```

### 9.3. draft kiểm tra và lưu payload

`prepare_notion_page()` và `prepare_notion_append()` đều gọi `_prepare()`, rồi `draft()` trong [services/integrations/plugin_actions.py](../services/integrations/plugin_actions.py).

`draft()` thực hiện:

1. Tên tool phải thuộc `WRITE_TOOLS`, có runtime và tên remote tool phải nằm trong schemas.
2. Kiểm tra lại quyền chat, setting, connection/version bằng `checked_connection()`.
3. `page_id()` chuẩn hóa URL hoặc UUID trang đích.
4. `write_arguments()` dựng payload giới hạn theo nghiệp vụ và validate bằng `Draft202012Validator`.
5. Tính SHA-256 fingerprint cho schema và arguments.
6. Lưu `plugin_actions` với preview, payload, user/chat/project/connection và `status="pending"`; hạn 24 giờ.
7. Trả action ID dạng chuỗi.

`page_id()` chấp nhận UUID hoặc URL HTTPS thuộc host Notion được phép (`notion.so`, `notion.site`, `notion.com` hoặc subdomain), rồi trích UUID từ path. Kiểm tra URL không chứng minh user có quyền ghi trang; Notion vẫn thực thi kiểm tra quyền khi nhận tool call.

Giới hạn `write_arguments()`:

- Content phải có ký tự không trắng và độ dài tối đa 12.000 ký tự.
- Tạo trang cần tiêu đề có nội dung sau trim và tối đa 200 ký tự theo kiểm tra của code.
- Chỉ tạo **một trang con** dưới page ID, hoặc chèn nội dung **cuối trang**.
- Không nhận raw arguments tùy ý từ LLM để đổi command sang xóa/thay nội dung.
- Thử biến thể parent có/không có `type="page_id"` khi tạo trang; nếu schema có property `data` thì bọc payload trong `{"data": payload}`.
- Nếu các biến thể không hợp schema thì báo tool format thay đổi.

Hai payload minh họa khi schema không yêu cầu bọc `data`:

```json
{
  "parent": {"page_id": "00000000-0000-4000-8000-000000000001"},
  "pages": [{
    "properties": {"title": "Ghi chú"},
    "content": "Nội dung Markdown"
  }]
}
```

```json
{
  "page_id": "00000000-0000-4000-8000-000000000001",
  "command": "insert_content",
  "content": "Nội dung thêm",
  "position": {"type": "end"}
}
```

UUID ở đây là giá trị mẫu, không phải trang thực tế. Hash schema/arguments là dấu vân tay để đối chiếu thay đổi, không mã hóa nội dung hay thay thế kiểm tra quyền.

### 9.4. Artifact và sự kiện SSE

`_prepare()` trả hai phần nhờ `@tool(response_format="content_and_artifact")`:

```python
(
    "Draft ready. ... Nothing has been written yet.",
    {"notion_draft": action_id},
)
```

Nếu có `PluginError`, nó trả thông báo lỗi và artifact rỗng. Khi thành công, generator thấy `ToolMessage.artifact["notion_draft"]` thì phát:

```json
{
  "plugin_event": {
    "plugin": "notion",
    "status": "pending",
    "action_id": "<ID draft>"
  }
}
```

Raw ToolMessage không được stream như câu trả lời thông thường vì `should_stream_chunk()` lọc nó. FE nhận action ID rồi mở panel để đọc preview qua API setting/actions. API `chat_settings()` gọi `recent()` theo đúng user/chat/project; `public_action()` chỉ trả id, tool, status, preview, result, không trả payload/hash nội bộ.

Đến đây mới lưu draft trong MongoDB của Tit; chưa có `call_tool()` ghi nội dung Notion.

### 9.5. Tìm trang, đọc và tóm tắt trong cùng một lượt

Ví dụ người dùng gửi: “Tìm trang Kế hoạch chatbot rồi tóm tắt cho tôi”.

```text
search_notion("Kế hoạch chatbot")
    → danh sách trang phù hợp (tên/link/thông tin tìm kiếm)
read_notion_page(link trang được xác định phù hợp)
    → nội dung trang
model → bản tóm tắt kèm link nguồn
```

Nhiều kết quả tìm kiếm không đồng nghĩa đọc nhiều trang. Nếu có nhiều ứng viên không phân biệt được theo yêu cầu, model được hướng dẫn hỏi người dùng chọn. Việc chọn tool/trang và viết tóm tắt do model thực hiện; backend không có bộ xếp hạng hoặc bộ tóm tắt Notion riêng.

`search_notion()` và `read_notion_page()` gọi `_read()` đồng bộ; `_read()` dùng `asyncio.run(read(...))` trong worker đang chạy tool của `agent.stream()`. Mỗi lần gọi mở/đóng phiên MCP bằng token hiện tại của người gửi. Không lưu token vào graph cache.

`read()` kiểm tra tool thuộc `READ_TOOLS` và có schema trong runtime; dùng lại `checked_connection()` và `access_token()`. `read_arguments()` dựng `{query, page_size: 10}` cho search nếu schema có trường `page_size`, hoặc `{id: UUID}` cho fetch. Khi schema yêu cầu `data`, payload được bọc tương ứng. Từ khóa rỗng, URL ngoài Notion, tool không hỗ trợ hoặc payload không hợp schema bị chặn trước remote call. Nếu schema không có `page_size`, dùng số kết quả mặc định của server. Không tự phân trang kết quả tìm kiếm.

Quyền chat/setting/version được kiểm tra lại trước remote call và trước khi trả nội dung. Không tạo `plugin_actions` cho đọc. `draft()` và `decide()` chỉ nhận `WRITE_TOOLS`; không thể chuyển tool đọc thành draft để chạy qua đường duyệt ghi.

Kết quả đọc là JSON văn bản gồm `source`, `notice`, `content`. Nội dung text và metadata có cấu trúc của MCP được giữ, không lặp lại hai bản nếu chúng biểu diễn cùng một JSON. Link nguồn của fetch được chuẩn hóa từ ID trang; search giữ thông tin nguồn trong kết quả MCP. Kết quả trống có thông báo riêng. Remote tool error không được đưa nguyên thông tin lỗi của provider cho model; timeout dùng xử lý transport hiện có và không tự retry.

Giới hạn lớp đọc là **12.000 ký tự nội dung mỗi lần gọi**, chưa kể thông tin nguồn/thông báo. Vượt mức thì cắt phần sau và đặt `notice` báo chỉ đọc một phần; không được khẳng định đã tóm tắt toàn bộ trang. Dấu hiệu server trả thiếu nội dung (`truncated`, `unknown_block_count`...) được giữ trong kết quả nếu có. Không tự đọc thêm trang/phần bị thiếu, không chạy OCR, embedding hoặc pipeline RAG cho Notion. Một trang dài vì vậy có thể chỉ nhận được tóm tắt phần đã đọc.

An và Bình cùng chat project: An tìm/đọc bằng kết nối An; Bình dùng kết nối Bình. Bình chưa bật/kết nối Notion thì bị chặn, không dùng token của An. Nội dung đã đưa vào câu trả lời/checkpoint của chat vẫn thuộc cơ chế chia sẻ chat hiện có; Bình có thể thấy phần nội dung trang riêng mà An đã đưa vào chat chung. Thông báo chia sẻ trong hộp plugin vẫn áp dụng. Không thêm cache nội dung Notion giữa các tài khoản.

## 10. Duyệt draft và ghi thật sang Notion

### 10.1. decide được gọi từ đâu?

Người dùng bấm Confirm write hoặc Cancel trên draft trong Tit; đây không phải nút Tiếp tục của màn hình OAuth Notion.

[static/js/plugins.js](../static/js/plugins.js) gửi POST `/api/plugins/notion/actions/{action_id}/decision` với `{"approve": true}` hoặc false. API `decide()` trong [api/plugins.py](../api/plugins.py) gọi:

```python
return await plugin_actions.decide(user_id, action_id, body.approve)
```

Hai hàm cùng tên có vai trò khác: một hàm nhận HTTP request, một hàm service xử lý nghiệp vụ. `Decision.approve` là `StrictBool`.

### 10.2. Tìm đúng draft và kiểm tra quyền

Service `decide()` trong [services/integrations/plugin_actions.py](../services/integrations/plugin_actions.py):

1. Kiểm tra action ID có dạng ObjectId hợp lệ.
2. Tìm action theo `_id + user_id + plugin_id + expires_at > now`.
3. Kiểm tra user còn quyền với chat/project gốc; project bị thay đổi cũng không khớp.
4. Nếu status không còn pending thì trả trạng thái hiện tại, không gọi tool lần nữa.
5. Nếu approve=false, chuyển pending thành cancelled bằng cập nhật có điều kiện rồi trả.
6. Nếu approve=true, kiểm tra lại enabled/version và connection ID phải đúng action ban đầu.
7. Lấy access token hợp lệ qua `run_in_threadpool(mcp_auth.access_token, conn)`.

An tạo draft trong chat project chung: Bình không duyệt được bằng cách biết action_id, vì điều kiện tìm luôn gắn user_id Bình. Quyền thành viên chat không cấp quyền dùng connection/draft của An.

### 10.3. Tại sao lại mở notion.session lần nữa?

| Lần mở | Thời điểm | Mục đích |
|---|---|---|
| Trong `load_runtime()` | Đầu lượt chat | Lấy schema để chuẩn bị local tools và payload draft, rồi đóng. |
| Trong `read()` | Mỗi lần tìm/đọc | Gọi đúng một tool đọc bằng token người gửi, rồi đóng. |
| Trong `decide()` | Sau khi user duyệt | Lấy lại schema để đối chiếu và thực thi ghi, rồi đóng. |

Hai lần có thể cách nhau vài phút hoặc lâu hơn; không giữ phiên đầu mở để chờ người dùng. Lần duyệt lấy lại token vì token cũng có thể đã hết hạn. Không cần làm lại OAuth nếu token/refresh vẫn hợp lệ. Nhánh hủy trả trước khi mở phiên.

### 10.4. Kiểm tra schema, claim action rồi call_tool

```python
claimed = False
try:
    async with notion.session(token) as active:
        schema = (await notion.schemas(active)).get(row["tool_name"])
        if (
            not schema
            or notion.fingerprint(schema) != row["schema_hash"]
            or notion.fingerprint(row["arguments"]) != row["arguments_hash"]
        ):
            raise notion.PluginError(...)

        checked_connection(user_id, row["thread_id"], project_id, row["connection_version"])
        pending = {**key, "status": "pending", "expires_at": {"$gt": store.now()}}
        claimed = coll.update_one(pending, {"$set": {"status": "running"}}).modified_count == 1
        if not claimed:
            raise notion.PluginError(...)

        result = await active.call_tool(row["tool_name"], row["arguments"])
        if result.isError:
            raise notion.PluginError(...)
        outcome = {"status": "completed", "result": result_url(result, row)}
except Exception:
    if not claimed:
        raise
    outcome = {"status": "needs_review", "result": None}
```

Đây là đoạn rút gọn thông báo lỗi từ code thực tế. Hash khác thì yêu cầu tạo preview mới. Claim `pending → running` là cập nhật có điều kiện trong MongoDB, giúp hai request duyệt đồng thời không cùng gọi một action. `claimed` chỉ là cờ trong request; trạng thái document mới là điều kiện phối hợp giữa các request.

### 10.5. call_tool ghi sang Notion bằng cách nào?

`row` là document action đã lưu, không phải nội dung LLM vừa gửi trực tiếp. Ví dụ `tool_name="notion-update-page"` và arguments là payload append ở phần 9:

```python
result = await active.call_tool(
    row["tool_name"],
    row["arguments"],
)
```

`active` là `ClientSession` của thư viện MCP có transport HTTP đã xác thực. Thư viện đóng gói và gửi yêu cầu thực thi tool sang Notion. Server Notion thực hiện thao tác rồi trả kết quả; cách ghi DB nội bộ của Notion không nằm trong repo này.

```text
Bản nháp trong MongoDB Tit
    → decide() đọc tool_name và arguments đã duyệt
    → MCP SDK gửi lệnh qua transport HTTP + access token
    → Notion MCP thực thi tạo trang hoặc thêm nội dung
    → result trả về Tit
    → cập nhật trạng thái action trong MongoDB
```

Phân biệt ba thao tác:

| Code | Ghi/đọc ở đâu? |
|---|---|
| `draft() → insert_one(record)` | Ghi bản nháp vào MongoDB Tit. |
| `active.list_tools()` | Hỏi catalog/schema phía Notion, không ghi trang. |
| `active.call_tool(...)` trong decide | Gửi thao tác ghi thật sang Notion. |

### 10.6. Kết quả và trạng thái không chắc chắn

`result_url()` tạo link trang đích cho append. Với create, nó đọc metadata trang từ `structuredContent` hoặc JSON text block, không lấy link tùy ý trong Markdown; không xác định được link thì có thể trả `None` dù action completed.

Sau khối trên, code cập nhật document còn `status="running"` bằng outcome rồi trả `public_action()`.

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> cancelled: Hủy hoặc tắt/ngắt kết nối
    pending --> running: Claim khi duyệt
    running --> completed: Notion báo thành công
    running --> needs_review: Lỗi sau khi đã claim
```

- Lỗi trước khi claim: báo lỗi; action thường vẫn pending nếu không có thao tác khác đổi nó.
- Sau claim, lỗi transport/tool hoặc lỗi khác được bắt trong khối xử lý sẽ dẫn đến needs_review. Không tự gửi lại vì Notion có thể đã ghi trước khi mất phản hồi.
- Gọi lại decision cho action không còn pending chỉ trả trạng thái, không retry write.
- Code không có cơ chế tự phục hồi action bị kẹt running nếu process dừng đột ngột; action vẫn chịu expires_at/TTL.
- Check/claim giảm thao tác trùng nhưng không phải transaction chung giữa MongoDB và server Notion; không tuyên bố bảo đảm “exactly once” trong mọi lỗi hạ tầng.

## 11. Năm collection MongoDB

### 11.1. Collection là gì, coll chọn ở đâu?

MongoDB dùng collection gần với “bảng”, document gần với “dòng dữ liệu”, nhưng document có thể chứa object/lists và tham chiếu không tự trở thành khóa ngoại SQL.

[storage/mongo_client.py](../storage/mongo_client.py), `get_collection(name)`, lấy collection từ database mà `get_db()` chọn theo `MONGODB_DB_NAME` (fallback cấu hình repo). Ví dụ:

```python
coll = get_collection("plugin_connections")
result = coll.update_one(owner, {"$set": new_data})
```

Đọc là: “Trong collection plugin_connections, cập nhật tối đa một document khớp owner bằng các trường new_data.”

| Phần | Vai trò |
|---|---|
| `coll` | Đối tượng PyMongo đại diện collection; không phải toàn bộ danh sách document đã tải về. |
| `owner` / `query` | Điều kiện chọn document. |
| `$set` | Ghi/cập nhật các trường chỉ định. |
| `$unset` | Xóa trường; giá trị `""` trong toán tử không có nghĩa gán chuỗi rỗng. |
| `upsert=True` | Chưa khớp thì tạo mới. Không bật thì không tự insert. |
| `$setOnInsert` | Chỉ áp dụng lúc insert mới do upsert. |
| `result.matched_count` | Số document khớp điều kiện. |
| `result.modified_count` | Số document thực sự thay đổi. |
| `find_one_and_update(..., ReturnDocument.AFTER)` | Trả document sau cập nhật; khác UpdateResult của update_one. |

`user_key(user_id)` trong [storage/plugins.py](../storage/plugins.py) trả `{"user_id": ObjectId(user_id), "plugin_id": "notion"}`. Việc đưa helper này vào truy vấn là cách nhiều hàm ràng buộc theo tài khoản.

### 11.2. Tổng quan và vòng đời

| Collection | Lưu gì? | Phạm vi | Ai ghi/đọc chính? |
|---|---|---|---|
| `plugin_oauth_clients` | Đăng ký ứng dụng Tit và endpoint OAuth | Dùng chung theo issuer/callback | `_client()` tạo/tái sử dụng; finish/refresh/disconnect đọc. |
| `plugin_oauth_states` | Phiếu OAuth chờ callback | Một lượt kết nối của một user | `begin()` insert; `finish()` lấy và xóa. |
| `plugin_connections` | Kết nối và credentials hiện tại | Một user và plugin | `finish()` upsert; `access_token()` refresh; `disconnect()` xóa. |
| `chat_plugin_settings` | Lựa chọn bật Notion | User + chat + plugin | `set_enabled()` ghi/xóa; `is_enabled()` đọc. |
| `plugin_actions` | Draft, payload và trạng thái thực thi | User + chat/project + connection | `draft()` insert; `recent()` đọc; `decide()` cập nhật. |

`_id` mặc định do MongoDB cấp thường là ObjectId. Riêng `plugin_oauth_states._id` được code tự gán chuỗi SHA-256 hex. `user_id` và các tham chiếu ID MongoDB dùng ObjectId; `thread_id` dùng chuỗi. Mô tả sau phản ánh các trường code ghi, không có nghĩa repo đã khai báo JSON Schema validator bắt buộc cho toàn bộ collection.

### 11.3. plugin_oauth_clients

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `_id` | ObjectId | ID nội bộ của đăng ký, được trường `client` ở collection khác tham chiếu. |
| `issuer` | string | Định danh server cấp quyền. |
| `redirect_uri` | string | Callback dùng để đăng ký. |
| `client_id` | string | ID ứng dụng do Notion cấp, không phải user ID hoặc khóa bí mật. |
| `authorize` | string URL | Authorization endpoint. |
| `token` | string URL | Token endpoint; **không phải access token**. |
| `revoke` | string URL hoặc null | Revocation endpoint nếu có. |

Unique index `(issuer, redirect_uri)`. Không có TTL được khai báo cho collection này. An và Bình có thể dùng chung một document APP1; không lưu token riêng của hai người tại đây.

### 11.4. plugin_oauth_states

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `_id` | string | `SHA256(state)`; không lưu state gốc trong field này. |
| `user_id` | ObjectId | User Tit bắt đầu Connect. |
| `plugin_id` | string | notion. |
| `client` | ObjectId | Tham chiếu `plugin_oauth_clients._id`. |
| `verifier` | string | JSON verifier đã mã hóa Fernet. |
| `expires_at` | datetime UTC | Hiện tại + 10 phút. |

Mỗi lần Connect tạo phiếu mới. State được dùng một lần qua find_one_and_delete. TTL index phục vụ dọn phiếu hết hạn; callback tự kiểm tra `expires_at > now` nên không phụ thuộc việc TTL đã dọn xong.

### 11.5. plugin_connections

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `_id` | ObjectId | ID kết nối. |
| `user_id`, `plugin_id` | ObjectId, string | User sở hữu kết nối và plugin notion. |
| `client` | ObjectId | Tham chiếu đăng ký OAuth client APP1. |
| `server_url` | string URL | MCP endpoint. Session hiện dùng hằng `SERVER` trong transport. |
| `connection_version` | string UUID hex | Sinh mới mỗi lần finish OAuth thành công; refresh bình thường không đổi. |
| `account_label` | string | Nhãn workspace hoặc fallback. |
| `status` | string | connected hoặc reconnect. |
| `encrypted_credentials` | string | Fernet của JSON chứa access_token và refresh_token (refresh có thể null). |
| `token_expires_at` | datetime hoặc null | Hạn access token theo expires_in. |
| `created_at`, `updated_at` | datetime UTC | Tạo/cập nhật kết nối; nhánh refresh hiện không set lại updated_at. |
| `refresh_lease` | string, tùy chọn | Mã request giữ quyền refresh. |
| `lease_until` | datetime, tùy chọn | Hạn giữ quyền 45 giây; không phải TTL xóa document. |

Unique index `(user_id, plugin_id)`: hiện mỗi user có tối đa một bản ghi Notion. Kết nối lại có thể đổi workspace và credentials trên cùng document, kèm version mới. Không tự xóa token hết hạn bằng TTL trên `token_expires_at`; access_token cần đọc chúng để thử refresh.

Ví dụ:

```text
An   → CONN_AN   → APP1 + bộ token riêng của An
Bình → CONN_BINH → APP1 + bộ token riêng của Bình
```

### 11.6. chat_plugin_settings

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `_id` | ObjectId | ID setting. |
| `user_id`, `plugin_id` | ObjectId, string | Chủ lựa chọn và plugin. |
| `thread_id` | string | Tham chiếu logic đến conversations.thread_id. |
| `enabled` | bool | Code lưu true khi bật; tắt thì xóa document. |
| `connection_id` | ObjectId | Connection mà user đã chọn. |
| `connection_version` | string | Version tại thời điểm bật. |
| `updated_at` | datetime | Thời điểm lưu. |
| `expires_at` | datetime, tùy chọn | Kế thừa conv.expires_at khi có. |

Unique index `(user_id, thread_id, plugin_id)`. TTL trên expires_at chỉ áp dụng khi field có giá trị ngày giờ; setting chat thường không tự có hạn 24 giờ hay 10 phút.

`is_enabled()` yêu cầu setting có enabled và khớp connection ID/version đang connected. Kết nối lại không tự cập nhật setting cũ sang version mới. Setting không chứa bản sao token.

### 11.7. plugin_actions

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `_id` | ObjectId | Action/draft ID mà API dùng. |
| `user_id`, `plugin_id` | ObjectId, string | Chủ draft và plugin. |
| `thread_id` | string | Chat phát sinh. |
| `project_id` | ObjectId hoặc null | Scope project lúc tạo draft. |
| `connection_id` | ObjectId | Connection dùng để thực thi. |
| `connection_version` | string | Chặn action của lần kết nối cũ. |
| `tool_name` | string | notion-create-pages hoặc notion-update-page. |
| `schema_hash` | string SHA-256 hex | Fingerprint schema lúc tạo. |
| `arguments` | object | Payload đã validate để truyền call_tool. |
| `arguments_hash` | string SHA-256 hex | Fingerprint payload. |
| `preview` | object | workspace, target, title, content cho người dùng xem. |
| `status` | string | pending, cancelled, running, completed, needs_review. |
| `result` | string URL hoặc null, có thể chưa tồn tại | Chưa set lúc tạo; thêm khi xử lý outcome. |
| `created_at`, `expires_at` | datetime UTC | Hạn bằng lúc tạo + 24 giờ. |

Index phục vụ tra cứu `(user_id, thread_id, created_at giảm dần)`, cùng TTL expires_at. TTL áp dụng cả action completed/cancelled: đây không phải lịch sử audit lưu vĩnh viễn.

`arguments` và `preview` được lưu trực tiếp dưới dạng object; chỉ credentials/verifier được lớp này mã hóa Fernet. Hash không che nội dung và không phải chữ ký chống bên có quyền sửa DB tùy ý.

### 11.8. Index, tham chiếu và dữ liệu cũ

[storage/plugins.py](../storage/plugins.py), `ensure_indexes()`, khai báo:

| Collection | Index |
|---|---|
| plugin_oauth_clients | Unique (issuer, redirect_uri). |
| plugin_oauth_states | _id mặc định; TTL expires_at với expireAfterSeconds=0. |
| plugin_connections | Unique (user_id, plugin_id). |
| chat_plugin_settings | Unique (user_id, thread_id, plugin_id); TTL expires_at. |
| plugin_actions | (user_id, thread_id, created_at -1); TTL expires_at. |

[storage/mongo_client.py](../storage/mongo_client.py), `ensure_indexes()`, gọi helper trên trong luồng khởi tạo index. Tài liệu mô tả khai báo code, không xác nhận index thực tế trên một DB triển khai. MongoDB dọn TTL bất đồng bộ, không bảo đảm xóa đúng giây hết hạn; state/action được code kiểm tra hạn khi sử dụng.

Các field `client` và `connection_id` là tham chiếu do code kiểm tra; MongoDB không tự áp ràng buộc khóa ngoại như SQL. Sơ đồ cuối tài liệu dùng FK để chỉ quan hệ logic.

Bổ sung tìm/đọc không đổi collection, field, kiểu dữ liệu, index hay tạo migration; không sửa dữ liệu cũ. Kết quả tool và câu trả lời đi qua checkpoint/lịch sử chat hiện có. Repo hiện tạo index bằng helper nêu trên. Dữ liệu setting/action cũ được kiểm tra connection/version/hạn trước khi dùng, không tự nâng version theo lần reconnect.

## 12. Phân quyền, vòng đời và giới hạn

### 12.1. Hai user cùng chat project

| Tình huống | Hành vi theo code |
|---|---|
| An và Bình cùng có membership project, chung thread | Cả hai có thể truy cập chat theo quyền project. |
| Chỉ An kết nối và bật Notion | Setting và token của An; Bình không tự được bật. |
| Bình dùng version của An khi không có connection phù hợp | Không vượt kiểm tra kết nối/version của Bình. |
| An tạo draft D1; Bình biết action ID | Tìm action theo user Bình không khớp D1 của An. |
| Bình kết nối Notion riêng và bật trong cùng thread | Dùng connection/runtime của Bình. |
| An bị gỡ membership trước lúc duyệt | check_chat chặn thực thi. |
| An reconnect sau khi có draft | Version cũ không khớp; không thực thi draft bằng connection mới. |

Draft/action được truy vấn riêng theo user. Nội dung hội thoại project và checkpoint có thể là dữ liệu dùng chung của thread; không suy diễn rằng mọi text LLM hoặc ToolMessage trong trạng thái chat đều được giữ riêng chỉ vì API action có ownership.

### 12.2. Tắt, ngắt kết nối và dọn dữ liệu

| Thao tác | Thay đổi |
|---|---|
| Tắt trong một chat | `set_enabled(..., False)` xóa setting và cancelled action pending của user/chat đó; giữ account connection. |
| Ngắt kết nối toàn tài khoản | `mcp_auth.disconnect()` xóa OAuth states và connection; nếu có connection thì xóa setting và hủy pending action gắn connection đó. |
| Thu hồi phía Notion | disconnect đọc client, thử revoke refresh token hoặc access token nếu không có refresh; lỗi/không có endpoint thì trả revoked=false dù kết nối local đã xóa. |
| Kết nối lại | finish cập nhật credentials và version; setting/action cũ không tự chuyển sang version mới. |
| Xóa chat | `delete_conversation()` trong [storage/conversations.py](../storage/conversations.py) gọi `clear_thread()` xóa setting/action theo thread. |
| Xóa user | `delete_user()` trong [storage/users.py](../storage/users.py) xóa các bản ghi plugin theo user, giữ đăng ký ứng dụng dùng chung. Luồng xóa user không gọi OAuth revoke trong code này. |
| Hết hạn state/action | TTL dọn document; code từ chối state/action hết hạn khi truy vấn. |

Không nhầm “tắt Notion trong chat” với “đăng xuất Tit” hoặc “ngắt kết nối Notion”.

### 12.3. Lỗi cần hiểu đúng

| Tình huống | Kết quả |
|---|---|
| Callback sai user, state thiếu/hết hạn/đã dùng, issuer sai hoặc thiếu code | Không hoàn tất OAuth. Lỗi trong finish dạng PluginError được callback đưa về notion=failed. |
| Key Fernet không đúng | Không giải mã được credentials/verifier; thông báo kiểm tra khóa. |
| Còn tối đa 30 giây hạn access token | Thử refresh khi có nhu cầu sử dụng, không nhất thiết bắt user OAuth lại. |
| Refresh không có token hoặc HTTP 400 invalid_grant | Đánh dấu reconnect nếu còn khớp owner, yêu cầu kết nối lại. |
| Lỗi mạng OAuth | PluginError, nhả lease nếu đã vào try; không mặc định đánh dấu reconnect. |
| Hai request refresh cùng connection | Một request có thể lấy lease; request kia nhận lỗi thử lại, không có vòng chờ tự động. |
| MCP trả lỗi xác thực dù token chưa tới hạn lưu | session đổi lỗi thành PluginError; hiện không có nhánh tự refresh rồi retry MCP ngay trong session. |
| Remote schema thay đổi | Tạo draft có thể không dựng được payload; duyệt draft cũ bị chặn nếu hash schema khác. |
| Draft không thuộc user hoặc hết hạn | Báo unknown/expired; không gọi tool. |
| Action đã rời pending | Trả trạng thái hiện tại sau kiểm tra scope; không gửi lại call_tool. |
| Lỗi sau claim running | needs_review, user cần kiểm tra đích trước khi tạo thao tác khác. |

`PluginError.status_code` mặc định 400; `AccessDenied` là 403. [app.py](../app.py), `plugin_error()`, trả thông báo lỗi JSON trước khi response bắt đầu. Lỗi trong quá trình streaming được generator xử lý bằng SSE error theo code chat, không thể hiểu mọi lỗi đều có HTTP status mới.

Phạm vi xác minh: nội dung dựa trên code và các nguồn công khai được dẫn. Không xác minh cấu hình .env thật, secret, token response live, DB triển khai, log/proxy hoặc quá trình ghi vào một workspace thật. Không sao chép token/cookie/HAR thực vào tài liệu.

## 13. Các cú pháp và giá trị trả về dễ nhầm

### 13.1. Return của hàm khác chuyển hướng trình duyệt

| Hàm/thao tác | Kết quả khi thành công |
|---|---|
| `_client(redirect)` | Dict document đăng ký ứng dụng. |
| `begin(user_id)` | Chuỗi URL authorize. |
| API `connect()` | JSON chứa trường url; không redirect trực tiếp. |
| FE `location.assign(url.href)` | Điều hướng trình duyệt sang URL Notion. |
| `finish(...)` | Không có return tường minh; trả None sau khi lưu kết nối. |
| API `callback()` | RedirectResponse 303 về notion=connected/failed. |
| `access_token(conn)` | Chuỗi access token rõ để backend dùng. |
| `session(token)` | Async context manager, cung cấp ClientSession qua yield trong with. |
| `schemas(active)` | Dict tên remote tool → inputSchema. |
| `load_runtime(...)` | Đối tượng Runtime. |
| `get_agent(...)` | Graph agent đã có/cached hoặc vừa build, chưa chạy tin nhắn. |
| `draft(...)` | Chuỗi action ID. |
| Service `decide(...)` | Dict public_action. |
| `coll.update_one(...)` | UpdateResult với matched_count/modified_count; không phải document. |

### 13.2. Đọc cú pháp Python/MongoDB trong pipeline

| Cú pháp | Cách đọc |
|---|---|
| `client = _client(redirect)` | Chạy hàm và gán giá trị return. Dấu _ đầu tên chỉ là quy ước nội bộ. |
| `tokens.get("workspace_name")` | Đọc field; thiếu thì None thay vì KeyError. |
| `a or b or "Notion"` | Chọn giá trị đầu được đánh giá là đúng; không chỉ kiểm tra None. |
| `{**a, "x": 1}` | Mở các key/value của dict a vào dict mới rồi thêm/ghi đè x; không tạo field con tên a. |
| `tuple(schemas)` | Lấy các key của dict thành tuple. |
| `x if condition else y` | Chọn x nếu condition đúng, ngược lại y. |
| `if not conv` | Kiểm tra giá trị biến đã đọc; không tự truy vấn DB lần nữa. |
| `await f()` | Chờ thao tác bất đồng bộ hoàn tất trước dòng sau của coroutine này. |
| `async with ... as active` | Mở tài nguyên, dùng qua active rồi đóng khi rời khối. |
| `yield active` trong async context manager | Cung cấp tài nguyên cho thân with của nơi gọi; không serialize session xuống trình duyệt. |
| `$exists` / `$lt` / `$gt` / `$or` | Tồn tại field / nhỏ hơn / lớn hơn / ít nhất một điều kiện đúng. |
| `N_("...")` | Hàm đánh dấu chuỗi dịch trong [config.py](../config.py); trả chuỗi, không gọi Notion hoặc quyết định nghiệp vụ. |

## 14. Kiểm tra và nguồn đối chiếu

### 14.1. Test hiện có

Tất cả test dưới đây ở [tests/test_plugins.py](../tests/test_plugins.py), class `NotionTests`:

| Test | Nội dung đối chiếu |
|---|---|
| `test_callback_is_bound_to_account_pkce_and_one_use_state` | User binding, PKCE, state dùng một lần, credentials mã hóa. |
| `test_refresh_rotation_and_revocation` | Token mới, refresh rotation, từ chối snapshot cũ, revoke. |
| `test_discovery_and_registration_are_reused_across_users` | Khám phá/đăng ký client và dùng lại giữa hai user. |
| `test_api_two_members_same_chat_and_cancel` | Hai thành viên chung chat, setting/action riêng và hủy draft. |
| `test_api_rejects_guest_cross_site_and_query_session` | Chặn guest, origin sai và session trong query ở API plugin. |
| `test_stream_binds_tools_to_sender_and_emits_private_draft_event` | Runtime/tool theo người gửi, sự kiện draft của lượt xử lý, user khác không được tự bật. |
| `test_approval_after_membership_change_move_reconnect_or_expiry` | Chặn duyệt sau đổi membership/scope/connection hoặc hết hạn. |
| `test_schema_change_or_transport_failure_never_resends` | Schema đổi thì không call; lỗi sau claim chuyển needs_review và không tự gửi lại. |
| `test_mcp_protocol_discovery_preview_and_concurrent_approval` | MCP server giả, lọc tool, preview chưa ghi, hai approval đồng thời chỉ ghi một lần trong fixture. |
| `test_child_page_over_streamable_http` | HTTP transport giả lập, Bearer token, tạo trang và URL kết quả. |
| `test_new_chat_disablement_and_indexes` | Chat mới chưa lưu setting, tắt hủy draft, TTL/index và clear_thread. |
| `test_child_page_and_destination_validation` | Chuẩn hóa trang đích, data wrapper, từ chối host/payload không phù hợp. |
| `test_read_arguments_validate_search_page_and_discovered_schema` | Từ khóa, số kết quả, URL/ID, data wrapper và schema không tương thích. |
| `test_discovery_allows_read_only_connections_and_filters_other_tools` | Chỉ nạp hai tool đọc khi server chỉ cung cấp chúng; bỏ qua tool ngoài phạm vi. |
| `test_stream_searches_then_reads_one_page_and_returns_summary` | MCP và ToolNode thật trong fixture: tìm hai ứng viên, đọc một trang, trả bản tóm tắt qua SSE, không tạo draft. Model lập kế hoạch được giả lập. |
| `test_reads_use_each_members_connection_in_same_chat` | Hai tài khoản, hai token và chặn người chưa kết nối trong cùng chat. |
| `test_reads_recheck_permissions_after_remote_call` | Không trả nội dung khi mất membership, đổi version hoặc tắt plugin trong lúc đọc. |
| `test_read_results_preserve_metadata_and_report_partial_or_empty_content` | Giữ metadata, không lặp JSON, báo cắt nội dung và kết quả trống. |
| `test_read_errors_hide_remote_details_and_do_not_retry` | Lỗi tool/timeout không lộ chi tiết kết nối và không tự retry. |
| `test_read_tools_cannot_execute_writes_or_enter_approval_flow` | Chặn tool ghi trên nhánh đọc và tool đọc trên nhánh draft/approval. |

Các test dùng mongomock, mocks và MCP/HTTP server fixture, không cần credentials Notion thật. Phụ thuộc test bổ sung có trong [tests/requirements.txt](../tests/requirements.txt); thư viện backend nằm ở [requirements.txt](../requirements.txt).

Lệnh tham khảo khi môi trường đã cài đủ phụ thuộc:

```powershell
python -m unittest discover -s tests -p test_plugins.py -v
```

Lệnh trong tài liệu là hướng dẫn chạy; việc liệt kê test không đồng nghĩa chúng đã được chạy hoặc đã pass trong lần cập nhật tài liệu này.

### 14.2. Kiểm tra thủ công theo pipeline

1. Dùng môi trường thử nghiệm, đăng nhập Tit, bấm Connect. API trả JSON URL rồi trình duyệt mở Notion; callback chưa chạy khi còn ở màn hình cấp quyền.
2. Hoàn tất cấp quyền. Callback nhận state/code/iss, backend đổi token và redirect về Tit. Kiểm tra kết nối có credentials mã hóa; không xuất token thật.
3. Bật Notion trong chat cũ và chat mới. Chat cũ lưu setting ngay; chat mới chỉ lưu sau khi được tạo qua lượt gửi đầu.
4. Gửi message có version hợp lệ: backend lấy schema, agent có local tool. Yêu cầu tìm rồi tóm tắt một trang; kiểm tra chỉ đọc trang phù hợp, hỏi chọn khi chưa rõ, dẫn link nguồn và báo thiếu nội dung nếu bị cắt.
5. Tạo draft: xuất hiện pending/action_id; xác nhận chưa ghi nội dung Notion ở bước preview.
6. Duyệt hoặc hủy. Duyệt gọi remote tool; hủy không mở session thực thi. Không retry mù action needs_review.
7. Dùng An và Bình cùng project/thread: mỗi người có setting/token/action riêng; kiểm tra sai user, mất membership, reconnect và hết hạn bị chặn.
8. Kiểm tra refresh bằng fixture hoặc dữ liệu thử nghiệm, không sửa hạn/token production chỉ để thử. Không chia sẻ URL, cookie, token, HAR hay ảnh chứa bí mật.

### 14.3. Nguồn và giới hạn cập nhật

- Source code liên kết tương đối trong từng mục là căn cứ cho hành vi repo; các ví dụ endpoint/payload rút gọn không thay thế schema server thật.
- [Notion — Build an MCP client](https://developers.notion.com/guides/mcp/build-mcp-client.md): dùng đối chiếu chính sách vòng đời token ngày 2026-12-10; ví dụ SDK/protocol mới trong tài liệu dịch vụ không được coi là code đã triển khai trong repo.
- [RFC 9207 — Issuer identification](https://www.rfc-editor.org/rfc/rfc9207.html): ý nghĩa tham số iss.
- [HTTPX](https://www.python-httpx.org/): thư viện HTTP Python.
- [MDN — HTTPS](https://developer.mozilla.org/en-US/docs/Glossary/HTTPS): khái niệm HTTPS/TLS.
- Bổ sung hai tool tìm/đọc; không đổi schema/index/migration/dữ liệu cũ. Các kiểm tra tự động dùng server/model giả lập, không xác nhận đã OAuth, tìm/đọc/ghi bằng tài khoản Tit trên Notion thật hoặc chất lượng chọn trang/tóm tắt của LLM thật.

### 14.4. Kết quả xác minh bổ sung tìm/đọc ngày 2026-12-21

- Python 3.14.7, MCP SDK 1.30.0: **25 test Notion/giao diện đạt**. Luồng SSE dùng MCP fixture và ToolNode thật, model lập kế hoạch giả lập: tìm hai ứng viên, chỉ fetch một trang, trả bản tóm tắt trong cùng lượt và không tạo draft.
- Bộ test Python toàn repo: **266 test, 260 đạt, 6 skip** vì chưa cấu hình MongoDB thật; không có failure/error. Dùng môi trường test, MongoDB/model giả lập và Chroma trong bộ test hiện có.
- Compile năm file Python thay đổi thành công; catalog tiếng Việt biên dịch được, bản dịch và browser messages hợp lệ; các link tương đối trong README và hai tài liệu Notion/agent tools trỏ tới file tồn tại; `git diff --check` hợp lệ.
- Chưa xác minh OAuth/read với tài khoản Notion kết nối trong Tit, trình duyệt thật hoặc LLM thật tự chọn trang và tóm tắt. Cần nạp lại process ứng dụng đang chạy để dùng code/prompt mới.

## 15. Sơ đồ quan hệ collection

Sơ đồ giữ các collection đang có trong code. PK/UK biểu diễn khóa/index tương ứng; FK là tham chiếu logic do backend quản lý, không phải ràng buộc khóa ngoại tự động của MongoDB. Quan hệ user → connection là tối đa một kết nối cho plugin Notion hiện tại.

```mermaid
erDiagram
    users {
        ObjectId _id PK "Collection hiện có"
    }

    conversations {
        ObjectId _id PK "Collection hiện có"
        string thread_id UK
        datetime expires_at "TTL nếu là temporary chat"
    }

    projects {
        ObjectId _id PK "Collection hiện có"
    }

    plugin_oauth_clients {
        ObjectId _id PK
        string issuer "UK (issuer, redirect_uri) - https://mcp.notion.com"
        string redirect_uri "NOTION_MCP_REDIRECT_URI"
        string client_id "Dynamic Client Registration"
        string authorize "authorization_endpoint"
        string token "token_endpoint"
        string revoke "nullable - revocation_endpoint"
    }

    plugin_oauth_states {
        string _id PK "SHA-256 hex của state"
        ObjectId user_id FK "ref users._id"
        string plugin_id "notion"
        ObjectId client FK "ref plugin_oauth_clients._id"
        string verifier "PKCE verifier mã hóa Fernet"
        datetime expires_at "TTL expireAfterSeconds=0 (10 phút)"
    }

    plugin_connections {
        ObjectId _id PK
        ObjectId user_id FK "UK (user_id, plugin_id)"
        string plugin_id "notion"
        ObjectId client FK "ref plugin_oauth_clients._id"
        string server_url "https://mcp.notion.com/mcp"
        string connection_version "uuid4 hex"
        string account_label "Tên hoặc ID workspace Notion"
        string status "connected | reconnect"
        string encrypted_credentials "Fernet(access_token, refresh_token)"
        datetime token_expires_at "nullable"
        datetime created_at
        datetime updated_at
        string refresh_lease "optional - khóa chống refresh trùng"
        datetime lease_until "optional - hạn giữ khóa 45 giây, không TTL"
    }

    chat_plugin_settings {
        ObjectId _id PK
        ObjectId user_id FK "UK (user_id, thread_id, plugin_id)"
        string thread_id FK "ref conversations.thread_id"
        string plugin_id "notion"
        bool enabled "true (tắt thì xóa bản ghi)"
        ObjectId connection_id FK "ref plugin_connections._id"
        string connection_version
        datetime updated_at
        datetime expires_at "optional - TTL kế thừa temporary chat"
    }

    plugin_actions {
        ObjectId _id PK "action_id"
        ObjectId user_id FK "Index (user_id, thread_id, created_at desc)"
        string plugin_id "notion"
        string thread_id FK "ref conversations.thread_id"
        ObjectId project_id FK "nullable - ref projects._id"
        ObjectId connection_id FK "ref plugin_connections._id"
        string connection_version
        string tool_name "notion-create-pages | notion-update-page"
        string schema_hash "SHA-256 fingerprint inputSchema"
        object arguments "Payload đã validate cho call_tool"
        string arguments_hash "SHA-256 fingerprint arguments"
        object preview "workspace, target, title, content"
        string status "pending | cancelled | running | completed | needs_review"
        string result "nullable - URL trang Notion kết quả"
        datetime created_at
        datetime expires_at "TTL expireAfterSeconds=0 (24 giờ)"
    }

    users ||--o{ plugin_oauth_states : "tạo PKCE state"
    users ||--o| plugin_connections : "kết nối Notion"
    users ||--o{ chat_plugin_settings : "bật theo chat"
    users ||--o{ plugin_actions : "tạo draft"

    plugin_oauth_clients ||--o{ plugin_oauth_states : "dùng cho flow"
    plugin_oauth_clients ||--o{ plugin_connections : "cấp token qua"

    plugin_connections ||--o{ chat_plugin_settings : "gắn version"
    plugin_connections ||--o{ plugin_actions : "ủy quyền thực thi"

    conversations ||--o{ chat_plugin_settings : "cấu hình trong"
    conversations ||--o{ plugin_actions : "phát sinh draft"
    projects ||--o{ plugin_actions : "phạm vi Project (nếu có)"
```

