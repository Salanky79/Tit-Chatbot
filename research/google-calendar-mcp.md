# Google Calendar MCP

Triển khai ngày 21/12/2026. Agent có đúng hai tool: đọc lịch trong một khoảng thời gian và chuẩn bị một sự kiện để người dùng duyệt. Notion và Google Calendar có thể kết nối đồng thời; không còn bật plugin riêng cho từng chat.

## Sử dụng

1. Đăng nhập Tit → **Plugins → Google Calendar → Connect**.
2. Cấp quyền Google, quay lại Tit → **Choose calendars**.
3. Chọn các lịch để đọc, lịch mặc định để tạo sự kiện và múi giờ IANA, ví dụ `Asia/Ho_Chi_Minh`; lưu cấu hình.
4. Hỏi “Tuần tới tôi có những việc gì?”. Agent chuyển thành khoảng ngày cụ thể, dùng thời điểm hiện tại và múi giờ của tài khoản.
5. Yêu cầu “Đặt lịch học tiếng Anh ngày mai 8–10h”. Agent tạo bản xem trước; sự kiện chỉ được ghi sau khi bạn xác nhận trong Plugins. Thiếu tên hoặc thời gian chưa rõ thì agent cần hỏi lại.

Thông báo dùng mặc định của lịch Google. Nếu yêu cầu “nhắc trước 15 phút”, bản nháp gửi `useDefaultReminders=false` và một reminder `popup` hoặc `email`. Google thực hiện nhắc; Tit không tạo scheduler. Việc nhận thông báo còn phụ thuộc cài đặt Google và thiết bị.

Bản này chưa cung cấp tìm giờ trống, khách mời, lịch lặp, sự kiện cả ngày, sửa/xóa sự kiện hoặc tự đồng bộ nền.

## Cấu hình server

Google cần OAuth client đăng ký sẵn, khác Notion DCR. Theo [hướng dẫn Google](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server): bật Google Calendar API và Calendar MCP API; tạo OAuth client loại Web application, chọn **Use this client for an AI-powered agent**, đăng ký callback của Tit. Nếu ứng dụng đang Testing, thêm tài khoản thử vào consent screen.

Đặt trên server, không gửi client secret xuống trình duyệt:

```dotenv
PLUGIN_ENCRYPTION_KEY=<giữ nguyên khóa Fernet của hệ thống>
GOOGLE_CALENDAR_CLIENT_ID=<OAuth client ID>
GOOGLE_CALENDAR_CLIENT_SECRET=<OAuth client secret>
GOOGLE_CALENDAR_REDIRECT_URI=https://your-tit.example/api/plugins/google_calendar/callback
```

Local được dùng `http://localhost:8080/api/plugins/google_calendar/callback`. Callback phải khớp chính xác Google Cloud. Chạy lại cài đặt `requirements.txt` để có `tzdata` cho Windows, rồi khởi động lại ứng dụng.

Các scope code yêu cầu tại [gg_calendar_auth.py](../services/integrations/gg_calendar_auth.py): `openid`, `email`, `calendar.calendarlist.readonly`, `calendar.events` (hai scope cuối có tiền tố `https://www.googleapis.com/auth/`). `calendar.events` phục vụ đọc và tạo; wrapper chỉ cho phép thao tác trong phạm vi đã duyệt. Client ID/secret là cấu hình chung của ứng dụng; access/refresh token và lịch được chọn thuộc từng user.

Luồng OAuth từ 23/12/2026 dùng [plugin_auth.py](../services/integrations/plugin_auth.py) chung với Notion: `configuration(provider)` kiểm tra env/callback, `begin(provider, user_id)` tạo state một lần + PKCE S256 và URL xin quyền; `finish()` kiểm tra state/user/provider/expiry, đổi code bằng secret + verifier rồi lưu token mã hóa. Adapter Google cung cấp client đăng ký sẵn, scope/issuer, kiểm tra endpoint và `account_fields()` để kiểm tra quyền, lấy danh tính Google. Không giữ code hoặc token trong graph cache. Refresh dùng khóa cập nhật theo connection/version, giữ refresh token cũ nếu Google không trả token mới. `invalid_grant` chuyển trạng thái sang `reconnect`. Kết nối lại tài khoản Google khác xóa lựa chọn lịch cũ.

`plugin_auth.disconnect()` xóa state/kết nối cục bộ, hủy action `pending` và `awaiting_google` khớp cả user, plugin và connection ID vừa ngắt rồi gọi request revoke riêng của adapter. Action thuộc user/provider/kết nối khác giữ nguyên; các action đang chạy hoặc đã hoàn tất không đổi trạng thái. Revoke lỗi trả `revoked=false`, kết nối cục bộ vẫn được xóa. Notion và Google áp dụng cùng quy tắc này.

## Code và trách nhiệm

| File | Trách nhiệm |
| --- | --- |
| [agent_tools/google_calendar.py](../agent_tools/google_calendar.py) | Hai tool có schema rõ kiểu dữ liệu; helper nội bộ lấy cài đặt người gửi, áp dụng lịch/múi giờ mặc định và dựng dữ liệu sự kiện/reminder trước khi gọi read/draft chung |
| [mcp_client.py](../plugins/mcp_client.py) | Ba hàm chung `session()`, `schemas()`, `call_tool()` dùng MCP SDK cho cả Calendar và Notion |
| [google_calendar.py](../plugins/google_calendar.py) | Endpoint/tool names, validate payload, preview, phân trang sự kiện, kết quả và context lịch |
| [plugin_auth.py](../services/integrations/plugin_auth.py) | Configuration, HTTP OAuth, begin/finish, lấy token và disconnect dùng chung |
| [gg_calendar_auth.py](../services/integrations/gg_calendar_auth.py) | Client/env Google, scopes/issuer/endpoint, metadata tài khoản và request revoke |
| [plugin_credentials.py](../services/integrations/plugin_credentials.py) | Mã hóa, OAuth state, refresh dùng chung |
| [providers.py](../services/integrations/providers.py), [registry.py](../agent_tools/registry.py) | Đăng ký provider và danh sách local tool |
| [plugin_actions.py](../services/integrations/plugin_actions.py) | Runtime từng request, kiểm tra quyền, draft/decision, xử lý approval |
| [api/plugins.py](../api/plugins.py) | Connect/disconnect, chọn lịch, duyệt yêu cầu |
| [api/chat.py](../api/chat.py) | Gắn runtime vào stream và tiếp tục kết quả đọc đã duyệt |
| [plugins.js](../static/js/plugins.js), [_plugins.html](../templates/_plugins.html) | Giao diện kết nối chung, chọn lịch và các thẻ duyệt |

Không ghép prompt riêng cho từng nhà cung cấp vào system prompt. `google_calendar_context` chỉ chứa dữ liệu tham khảo: thời điểm hiện tại, múi giờ, lịch mặc định và danh sách lịch của tài khoản. Tool descriptions và schema mô tả khả năng; model quyết định phối hợp tool trong vòng lặp agent hiện có.

Phần chuẩn bị request nằm cùng file tool, tương tự Notion: `_settings()`, `_zone_name()`, `_list_events()`, `_prepare_event()` là helper nội bộ. Hai tên tool/schema bên ngoài giữ nguyên; kiểm tra quyền, duyệt bản nháp, OAuth và dữ liệu DB tiếp tục qua các module dùng chung. Cấu hình Babel bao gồm `agent_tools` để thông báo lỗi trong helper được trích xuất tại vị trí mới.

Kiểm tra lần gộp này: 50 test plugin/i18n đạt; so sánh AST xác nhận các helper và hai tool chỉ đổi vị trí/binding, giữ nguyên logic và schema. Babel vẫn trích xuất và dịch được thông báo lỗi múi giờ từ file mới.

## Hai tool agent

| Tool | Đầu vào | Hành vi |
| --- | --- | --- |
| `list_google_calendar_events` | `start_time`, `end_time`; tùy chọn `calendar_ids`, `time_zone` | Đọc các lịch đã chọn, theo `nextPageToken` đến hết kết quả trong khoảng yêu cầu |
| `prepare_google_calendar_event` | `title`, `start_time`, `end_time`; tùy chọn lịch, mô tả, múi giờ, phút/phương thức nhắc | Kiểm tra schema từ server rồi lưu draft; chưa gọi `create_event` |

Thời gian là ISO 8601 có giờ, ví dụ `2026-12-22T08:00:00`; giờ kết thúc phải sau giờ bắt đầu. Khi dùng múi giờ được chọn, gửi giờ địa phương và `timeZone`. Múi giờ chưa có hoặc không hợp lệ thì tool báo cần cấu hình. Nếu đã biết múi giờ nhưng chưa chọn lịch, adapter dùng `primary`.

`list_calendars` chỉ phục vụ UI/backend. Agent không được bind tool này hay toàn bộ tool Google. Các tham số `user_id`, token và connection version luôn do server cung cấp.

## Google yêu cầu xác nhận thêm

Endpoint là [Calendar MCP `/mcp/v1`](https://developers.google.com/workspace/calendar/api/v3/reference/mcp). Calendar và Notion dùng chung `mcp==2.4.0`, chọn giao thức stateless `2026-07-28`. SDK tạo metadata/header và xử lý JSON/SSE; không còn `_request()` tự đóng gói JSON-RPC trong adapter Calendar. `httpx2` phục vụ transport SDK, còn `httpx` của OAuth giữ nguyên. Khi cập nhật code, cài lại `python -m pip install -r requirements.txt` trong môi trường chạy Tit.

Client chung chỉ quản lý kết nối, schema và lời gọi MCP. `plugin_actions.py` vẫn kiểm tra quyền, lấy token, quản lý draft và thực hiện quyết định người dùng. Mỗi thao tác có client riêng, tắt cache SDK; token/schema không dùng chung giữa An và Bình. HTTP và mỗi lời gọi SDK có timeout 20 giây; Calendar không thêm deadline cho toàn chuỗi đọc nhiều trang. `tools/list` tối đa 20 trang và chặn cursor lặp; giới hạn này không áp vào phân trang sự kiện qua `nextPageToken`.

Để giữ bước xác nhận trên giao diện, wrapper gọi `client.session.call_tool(..., allow_input_required=True)`. SDK trả `input_required` về service thay vì tự chạy vòng trả lời/gọi lại. Callback `_manual_elicitation()` khai báo khả năng form và từ chối yêu cầu nhập trực tiếp ngoài luồng duyệt. `requestState`/`inputResponses` chỉ được gửi lại khi người dùng quyết định ở Plugins; các tên trường JSON hiện có được giữ tại ranh giới SDK.

Google có thể trả `resultType=input_required`, kể cả khi đọc lịch dùng chung. Tit hiển thị thông điệp, câu hỏi và các lựa chọn do Google trả về. Lựa chọn được validate bằng `requestedSchema`, rồi gọi lại đúng tên tool và arguments với `requestState` cùng `inputResponses`; không tự chọn hộ người dùng. Cơ chế theo [tài liệu form elicitation](https://developers.google.com/workspace/guides/mcp-elicitation).

- **Đọc:** giữ các trang đã lấy cùng những request còn lại. Sau approval, đọc tiếp rồi thay đúng `ToolMessage` đang chờ trong checkpoint, tiếp tục graph; không thêm một tin nhắn người dùng giả.
- **Ghi:** cần duyệt bản nháp Tit trước. Nếu Google yêu cầu thêm thì tiếp tục hiển thị thẻ Google. Bấm duyệt trùng cùng action chỉ một request được claim để chạy.
- **Timeout/lỗi sau khi đã bắt đầu thực thi:** chuyển `needs_review`, không tự gửi lại thao tác ghi vì chưa biết Google đã tạo hay chưa. Kiểm tra đích trước khi tạo yêu cầu mới.
- **Chat đã có tin người dùng mới:** không tự chèn kết quả cũ vào lượt mới. Endpoint resume báo cần hỏi lại.

## Quyền và tài khoản

An và Bình có thể cùng mở một chat Project. An nối Google A, chọn lịch Công việc và `Asia/Ho_Chi_Minh`; Bình nối Google B, chọn lịch Cá nhân và `Europe/Paris`. Mỗi lượt lấy runtime theo user đang gửi: An dùng token/cài đặt A, Bình dùng B. Bình chưa connect không có tool Calendar, dù An đã connect. Cả hai có thể dùng Notion cùng Calendar nếu chính họ đã nối cả hai.

Draft, form approval và resume được kiểm tra user, quyền chat/membership, connection ID/version và hạn dùng. Bình không thể duyệt action của An. Quyền trên lịch Google do tài khoản Google và chính sách Google quyết định. Các lịch trong UI được lấy bằng token hiện tại; API lưu settings từ chối ID không có trong danh sách đó.

Nội dung agent đã trả lời vào chat Project vẫn được chia sẻ cho thành viên Project theo hành vi sẵn có. Không chia sẻ token, cấu hình riêng hay thẻ duyệt giữa các user.

## DB và tương thích

Không thêm collection mới. MongoDB không có khóa ngoại thực thi; API/service kiểm tra các tham chiếu.

Đợt gom OAuth ngày 23/12/2026 giữ nguyên field, kiểu dữ liệu, khóa/index và token/state đang có; không cần migration hoặc backfill. URL callback, biến môi trường và `PLUGIN_ENCRYPTION_KEY` giữ nguyên. Các state Notion có thêm tham chiếu `client` từ trước; state Google không có trường này. Cả hai được đọc bằng cùng hàm consume, không chuyển đổi hàng loạt.

| Collection | Trường / kiểu và ràng buộc |
| --- | --- |
| `plugin_connections` | Giữ `_id:ObjectId`, `user_id:ObjectId`, `plugin_id:string`, `status:string`, `connection_version:string`, `encrypted_credentials:string`, `token_expires_at:datetime|null`, mốc thời gian và khóa refresh cũ. Unique `(user_id, plugin_id)` |
| `plugin_connections` – Google | Thêm `account_id:string`, `account_label:string`, `scopes:list[string]`, `settings:object` |
| `settings` | `calendar_ids:list[string]`, `write_calendar_id:string`, `time_zone:string`, `calendars:list[object]` là metadata lấy từ Google; không có token |
| `plugin_oauth_states` | `_id` là hash state, user/provider, `verifier:string` mã hóa, `expires_at:datetime`; TTL 10 phút. Notion giữ thêm `client:ObjectId` tham chiếu DCR; Google không ghi trường này |
| `plugin_actions` | Giữ user/provider/thread/project, connection ID/version, tên tool, arguments/hash/schema hash, preview, status, timestamps; TTL tối đa 24h, không vượt hạn chat tạm |
| Action mở rộng | `kind:string` (`read`/`write`); `read_context:object` (request còn lại/trang đã đọc); `approval:object` (message/schema); `encrypted_request_state:string`; `tool_result:string` JSON khi đọc xong; `continuation:object` (message ID, tool call ID, model, resumed:boolean) |
| `plugin_oauth_clients` | Giữ metadata DCR của Notion; Google client nằm trong biến môi trường |
| `chat_plugin_settings` cũ | Không đọc để quyết định tool, không tạo index hay ghi setting mới; không backfill/drop dữ liệu tự động |

`plugin_actions.status` có `pending`, `awaiting_google`, `running`, `completed`, `cancelled`, `error`, `needs_review`. Index TTL và index user/thread/created_at dùng lại từ [storage/plugins.py](../storage/plugins.py). Trường mới được ghi khi phát sinh OAuth, lưu cài đặt hoặc tạo action. Không cần migration cập nhật hàng loạt. Kết nối/token Notion và draft cũ tiếp tục đọc được; thiếu `kind` được hiểu là `write`, preview cũ được chuyển khi trả API. Giữ nguyên `PLUGIN_ENCRYPTION_KEY`.

## API

| API | Mục đích |
| --- | --- |
| `GET /api/plugins` | Catalog và trạng thái kết nối của tài khoản |
| `POST /api/plugins/{provider}/connect` | Tạo URL OAuth |
| `GET /api/plugins/{provider}/callback` | Callback của đúng provider |
| `DELETE /api/plugins/{provider}/connection` | Ngắt cục bộ, hủy action chờ và thử revoke |
| `GET /api/plugins/google_calendar/calendars` | Danh sách lịch; có thể trả action cần Google approval |
| `GET /api/plugins/google_calendar/calendars?approval_id=...` | Dùng kết quả danh sách lịch vừa duyệt của cùng user/connection |
| `PUT /api/plugins/google_calendar/settings` | Lưu lịch đọc, lịch ghi và múi giờ |
| `GET /api/plugins/actions?thread_id=...` | Các action riêng của user trong chat cùng approval cấp tài khoản |
| `POST /api/plugins/{provider}/actions/{id}/decision` | Duyệt/hủy draft hoặc gửi lựa chọn Google |
| `POST /api/chat/plugin-actions/{id}/resume` | Tiếp tục ToolMessage đọc đã hoàn tất |

API mutation yêu cầu signed-in session, kiểm tra origin; không nhận session ID trên query. Không còn API enable theo chat.

## Kiểm tra

[tests/test_google_calendar.py](../tests/test_google_calendar.py) dùng MongoDB giả, HTTP transport giả và graph/checkpointer thật trong RAM. Có kiểm tra OAuth state/PKCE/refresh, phân trang nhiều lịch, reminder, duyệt trùng, Google approval, phân quyền hai user, cấu hình lịch và API SSE → approval → tiếp tục graph mà không thêm HumanMessage.

[tests/test_plugins.py](../tests/test_plugins.py) kiểm tra Notion giữ hoạt động qua transport SDK; [tests/test_summary_flow.py](../tests/test_summary_flow.py) kiểm tra summary và kết quả Calendar cùng một batch được trả về model. [tests/test_plugins_ui.js](../tests/test_plugins_ui.js) kiểm tra hành vi panel và phản hồi cũ khi đổi user.

[tests/test_mcp_client.py](../tests/test_mcp_client.py) chạy cùng SDK qua HTTP fixture cho cả hai endpoint: JSON/SSE, schema allowlist/hash, cursor lặp/giới hạn 20 trang tool, approval thủ công, lỗi giao thức, deadline và token riêng khi chạy đồng thời. Fixture phản hồi theo schema giao thức 2026, gồm `resultType`, `cacheScope` và `ttlMs` cho `tools/list`. Có kiểm tra mất phản hồi sau thao tác ghi chuyển `needs_review` và không gửi lại.

[tests/test_plugin_auth.py](../tests/test_plugin_auth.py) dùng HTTP/DB giả để kiểm tra luồng OAuth chung, cấu hình callback, state user/provider, tương thích state cũ, giữ refresh/settings đúng tài khoản, endpoint/HTTP lỗi, API Connect/Callback/Disconnect và phạm vi hủy action khi ngắt kết nối.

Chạy với dependency ứng dụng và `mongomock` cho môi trường test:

```powershell
$env:TESTING='1'
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -m unittest discover -s tests -q
node --test tests/test_upload_stream.js tests/test_plugins_ui.js
node --check static/js/plugins.js
node --check static/js/chat.js
```

Đợt refactor này kiểm chứng OAuth/MCP bằng fixture; không dùng token tài khoản thật, không tạo sự kiện thật và không đánh giá model thật hiểu ngày tự nhiên. Client mới vẫn cần được kiểm tra với hai yêu cầu mẫu đầu tài liệu trên môi trường đã cấu hình Google Cloud.

Kết quả kiểm tra OAuth ngày 23/12/2026 với SDK `2.4.0` trong `.cache/mcp-sdk-test-venv`:

- **43 test OAuth/client/Notion/Calendar đạt**, gồm 10 test OAuth chung mới; **25 test Node đạt**.
- Toàn repo: **290 test Python, 283 đạt, 6 skip MongoDB thật, 1 lỗi** tại `test_stage_and_heartbeat_arrive_while_summary_is_still_running` trong [test_upload_progress.py](../tests/test_upload_progress.py). Test giả định bốn frame tiến độ liên tiếp là JSON, nhưng có thể nhận heartbeat SSE xen giữa với timeout 10 ms. Đối chiếu trong process riêng bằng các module OAuth trước refactor, không nạp `plugin_auth`, vẫn tái hiện cùng lỗi. Phần upload/test này không được sửa trong đợt gom OAuth.
- Kiểm tra cú pháp Python, `git diff --check`, catalog tiếng Việt và các link tương đối trong năm tài liệu được cập nhật đều đạt. `api/plugins.py` chỉ bốn hàm catalog/connect/callback/disconnect đổi điểm gọi OAuth; ba hàm đọc/draft/decide trong `plugin_actions.py` dùng hàm lấy token chung. Các comment đang được bổ sung trong file được giữ lại.
- Không thêm dependency cho đợt gom OAuth. Các kiểm tra dùng HTTP/DB/model fixture; chưa xác minh luồng OAuth mới với tài khoản Notion/Google thật.
