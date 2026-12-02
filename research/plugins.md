# Đọc hiểu tính năng Plugin Notion từ code cũ

Tài liệu có **15 bước đọc và 3 phụ lục**. Phần cấu hình nằm ở bước 15, phần **Demo Pipeline Backend từ đầu đến cuối** nằm ở [Phụ lục C](#phụ-lục-c-demo-pipeline-backend-tạo-trang-notion--ghi-nội-dung). Bạn có thể dùng mục lục dưới đây để mở từng phần trong Markdown Preview.

Các liên kết code dùng đường dẫn tương đối kèm `#L<số dòng>` và ghi rõ dòng trong nhãn. Số dòng được đối chiếu với source tại lần cập nhật tài liệu này.

## Mục lục đọc code

1. [Nối tính năng mới vào luồng chat đã biết](#bước-1-nối-tính-năng-mới-vào-luồng-chat-đã-biết)
2. [Hiểu các thư viện mới](#bước-2-hiểu-các-thư-viện-mới)
3. [Đọc nơi lưu dữ liệu trước](#bước-3-đọc-nơi-lưu-dữ-liệu-trước)
4. [Đọc vòng đời kết nối tài khoản](#bước-4-đọc-vòng-đời-kết-nối-tài-khoản)
5. [Đọc cách backend giao tiếp MCP Notion](#bước-5-đọc-cách-backend-giao-tiếp-mcp-notion)
6. [Đọc nghiệp vụ bản nháp và xác nhận](#bước-6-đọc-nghiệp-vụ-bản-nháp-và-xác-nhận)
7. [Đọc hai tool mà model nhìn thấy](#bước-7-đọc-hai-tool-mà-model-nhìn-thấy)
8. [Quay lại agent.py và đọc phần thay đổi](#bước-8-quay-lại-agentpy-và-đọc-phần-thay-đổi)
9. [Quay lại api/chat.py và theo một lượt gửi](#bước-9-quay-lại-apichatpy-và-theo-một-lượt-gửi)
10. [Đọc API quản lý plugin và đăng ký router](#bước-10-đọc-api-quản-lý-plugin-và-đăng-ký-router)
11. [Đọc giao diện từ HTML tới lời gọi API](#bước-11-đọc-giao-diện-từ-html-tới-lời-gọi-api)
12. [Đọc phần dọn dữ liệu và tình huống hai tài khoản](#bước-12-đọc-phần-dọn-dữ-liệu-và-tình-huống-hai-tài-khoản)
13. [Đọc các thay đổi bản dịch](#bước-13-đọc-các-thay-đổi-bản-dịch)
14. [Đọc test để kiểm tra lại cách hiểu](#bước-14-đọc-test-để-kiểm-tra-lại-cách-hiểu)
15. [Cấu hình và chạy thử](#bước-15-cấu-hình-và-chạy-thử-sau-khi-đã-hiểu-luồng)

Tài liệu đi theo thứ tự triển khai từ tầng dữ liệu lên luồng chat và giao diện. Mỗi bước cho biết file cần mở, kiến thức từ code cũ có thể dùng tiếp và phần mới cần hiểu. Bắt đầu ở bước 1, sau đó đọc lần lượt. Khi cần đối chiếu vùng thay đổi trong IDE, dùng bảng toàn bộ file ở cuối tài liệu.

| Thứ tự | File cần mở | Câu hỏi cần trả lời trước khi đọc tiếp |
| --- | --- | --- |
| 1 | [api/chat.py:438](../api/chat.py#L438), [agent.py:190](../agent.py#L190) | Một tin nhắn trước đây đi qua những tầng nào? |
| 2 | [requirements.txt:31](../requirements.txt#L31) | Bốn thư viện mới tham gia ở đâu? |
| 3 | [storage/plugins.py:1](../storage/plugins.py#L1), [storage/mongo_client.py:164](../storage/mongo_client.py#L164) | Kết nối và lựa chọn của từng user được lưu thế nào? |
| 4 | [services/mcp_auth.py:1](../services/mcp_auth.py#L1) | User cấp quyền Notion và backend giữ token bằng cách nào? |
| 5 | [plugins/notion.py:1](../plugins/notion.py#L1) | Backend mở MCP và dựng lệnh Notion thế nào? |
| 6 | [services/plugin_actions.py:1](../services/plugin_actions.py#L1) | Vì sao cần bản nháp và ai được xác nhận? |
| 7 | [agent_tools/notion.py:1](../agent_tools/notion.py#L1), [services/plugin_actions.py:1](../services/plugin_actions.py#L1) | Tool mà model gọi làm việc gì? |
| 8 | [agent.py:190](../agent.py#L190) | Danh sách tool và cache agent thay đổi ra sao? |
| 9 | [api/chat.py:438](../api/chat.py#L438) | Runtime của người gửi được gắn vào lượt chat thế nào? |
| 10 | [api/plugins.py:1](../api/plugins.py#L1), [app.py:144](../app.py#L144) | Giao diện gọi endpoint nào để kết nối, bật và duyệt? |
| 11 | [templates/index.html:58](../templates/index.html#L58), [templates/_plugins.html:1](../templates/_plugins.html#L1), [static/css/components.css:115](../static/css/components.css#L115), [static/js/plugins.js:1](../static/js/plugins.js#L1), [static/js/chat.js:2123](../static/js/chat.js#L2123) | Từ thao tác trên màn hình đến API diễn ra thế nào? |
| 12 | [storage/conversations.py:316](../storage/conversations.py#L316), [storage/projects.py:240](../storage/projects.py#L240), [storage/users.py:258](../storage/users.py#L258) | Dữ liệu plugin được dọn ở đâu và hai user cùng chat xử lý ra sao? |
| 13 | [babel.cfg:7](../babel.cfg#L7), [locales/vi/LC_MESSAGES/messages.po:2421](../locales/vi/LC_MESSAGES/messages.po#L2421) | Thông báo mới được dịch thế nào? |
| 14 | [tests/test_plugins.py:1](../tests/test_plugins.py#L1), [tests/test_frontend_assets.py:1](../tests/test_frontend_assets.py#L1), [tests/requirements.txt:1](../tests/requirements.txt#L1) | Những hành vi nào đã có kiểm tra? |
| 15 | [requirements.txt:31](../requirements.txt#L31), [services/mcp_auth.py:1](../services/mcp_auth.py#L1), [app.py:144](../app.py#L144) | Làm thế nào bật tính năng trên môi trường của mình? |

## Bước 1. Nối tính năng mới vào luồng chat đã biết

Mở code theo thứ tự [api/chat.py:438](../api/chat.py#L438) → [agent.py:190](../agent.py#L190).

Trong code cũ, giao diện gửi tin nhắn tới `api/chat.py`. Backend kiểm tra user và quyền chat, lấy agent theo model, chuẩn bị ngữ cảnh rồi stream LangGraph. Model gọi tool qua ToolNode, đọc kết quả và trả lời. Mongo lưu dữ liệu chat và checkpoint theo cơ chế hiện có.

Với Notion, luồng ấy có thêm ba thời điểm cần theo dõi. Đầu lượt gửi, backend xác định các tool Notion được phép dùng cho người gửi. Trong lượt, tool cục bộ tạo bản nháp. Sau lượt, nút xác nhận gọi API thực thi lệnh ghi đã lưu. Đọc các tầng dưới đây sẽ giải thích dữ liệu và kiểm tra cần có ở từng thời điểm.

| Câu hỏi | Ai quyết định | Hệ thống ghi nhận ở đâu |
| --- | --- | --- |
| Tit có thể truy cập workspace nào? | Người dùng đăng nhập Tit và cấp quyền trên trang Notion qua OAuth. | Một kết nối cho mỗi cặp tài khoản Tit và plugin trong `plugin_connections`. |
| Agent được dùng công cụ nào ở lượt này? | Người gửi bật **Dùng trong cuộc chat này**. Backend kiểm tra định danh, quyền chat, kết nối hiện tại và danh sách công cụ do Notion công bố. | `chat_plugin_settings` lưu lựa chọn theo user và thread. Trình duyệt gửi `notion_version` khi sử dụng kết nối đó. |
| Có thực sự ghi nội dung này vào Notion? | Chính người tạo bản nháp bấm xác nhận. | `plugin_actions` lưu trang đích, nội dung đã xem trước, tham số MCP và trạng thái xử lý. |

**MCP** là giao thức giữa backend Tit và máy chủ công cụ của Notion. **OAuth** là luồng cấp quyền cho kết nối ấy. Cookie `session_id` xác định người dùng đang đăng nhập vào Tit. Notion cấp `access_token` cho backend gọi MCP và có thể cấp `refresh_token` để gia hạn. Người dùng nhập mật khẩu Notion trên trang đăng nhập của Notion. Agent chỉ nhận mô tả hai công cụ soạn bản nháp.

### Theo dõi một yêu cầu từ kết nối đến ghi

1. **Kết nối một lần cho tài khoản.** Trong thanh bên, mở **Plugin → Notion → Kết nối Notion**. Backend kiểm tra issuer và địa chỉ máy chủ. Lần đầu với một callback URI, backend đăng ký một OAuth client và lưu `client_id` để dùng chung cho các lần kết nối sau. Mỗi lần một người bắt đầu kết nối, backend tạo `state` cùng bộ PKCE riêng. Callback chỉ đổi code lấy token khi user, issuer, thời hạn và state khớp. State dùng một lần.
2. **Bật riêng cho cuộc chat.** Với thread đã tồn tại, API lưu ngay lựa chọn theo người đang thao tác. Với chat mới, lựa chọn tạm nằm trong bộ nhớ của tab cho đến khi tin nhắn đầu tiên hoặc upload tạo thread. Do đó thao tác mở hộp thoại hay gạt công tắc không tạo chat rỗng trong lịch sử. Chat mở lại sẽ đọc lựa chọn từ backend.
3. **Chọn tool ở đầu lượt gửi.** Khi lượt chat có `notion_version`, backend kiểm tra kết nối và quyền truy cập, làm mới token nếu sắp hết hạn, rồi gọi MCP `tools/list`. Hai tên được hỗ trợ là `notion-create-pages` và `notion-update-page`. Đối với update, adapter chỉ tạo lệnh `insert_content` ở cuối trang. Khi người dùng tắt plugin, luồng chat dùng agent cơ bản và bỏ qua bước khám phá MCP.
4. **Model soạn bản nháp.** Model có thể gọi `prepare_notion_page` hoặc `prepare_notion_append`. Runtime của lượt gửi giữ user, thread, Project, phiên bản kết nối và schema. Tool chuẩn hóa ID trang, kiểm tra nội dung 1–12.000 ký tự và tiêu đề trang mới 1–200 ký tự, sau đó lưu bản nháp. Sự kiện SSE `plugin_event` chứa ID để giao diện tải bản xem trước bằng phiên của người gửi. Đích, tiêu đề và nội dung hiển thị lấy từ bản ghi trên server.
5. **Người dùng xác nhận hoặc hủy.** Nút xác nhận chỉ gửi ID bản nháp và quyết định. Backend kiểm tra lại chủ bản nháp, quyền trong chat, phiên bản kết nối, lựa chọn và schema hiện tại. Một cập nhật Mongo có điều kiện chuyển `pending` sang `running`. Chỉ request giành được bản ghi mới gửi `tools/call` với bộ tham số đã lưu. Hủy bản nháp kết thúc tại Mongo. Sau khi ghi thành công, giao diện có thể mở trang Notion khi kết quả có liên kết xác định được.

```mermaid
sequenceDiagram
    actor A as Người gửi
    participant T as Backend Tit
    participant D as MongoDB
    participant N as Notion MCP
    A->>T: Gửi tin nhắn trong chat đã bật Notion
    T->>D: Kiểm tra user, chat, kết nối và lựa chọn
    T->>N: tools/list
    T->>D: Tool cục bộ lưu bản nháp pending
    T-->>A: SSE báo có bản xem trước
    A->>T: Xác nhận bản nháp
    T->>N: tools/list để kiểm tra lại schema
    T->>D: Kiểm tra quyền và giành bản ghi pending
    T->>N: tools/call với tham số đã duyệt
    T->>D: Lưu kết quả
    T-->>A: Hiển thị trạng thái
```

## Bước 2. Hiểu các thư viện mới

Mở code theo thứ tự [requirements.txt:31](../requirements.txt#L31).

Mở [requirements.txt:31](../requirements.txt#L31). Bốn dòng mới cung cấp giao thức MCP, HTTP, mã hóa và kiểm tra cấu trúc tham số. Bảng dưới dẫn tới nơi sử dụng thực tế. Đọc xong, chuyển sang storage để hiểu dữ liệu mà các thư viện này phục vụ.

| Dependency | Nơi dùng | Mục đích |
| --- | --- | --- |
| `mcp==1.30.0` | `plugins/notion.py`, `services/plugin_actions.py` thông qua session, `tests/test_plugins.py`. | ClientSession, Streamable HTTP, initialize, tools/list và tools/call. Test dùng FastMCP, transport bộ nhớ và server HTTP qua ASGI. |
| `httpx>=0.28,<1` | `services/mcp_auth.py`, `plugins/notion.py`, test plugin. | HTTP OAuth đồng bộ, HTTP client bất đồng bộ cho MCP và ASGITransport trong test. |
| `cryptography>=44` | `services/mcp_auth.py`, test plugin. | Fernet mã hóa credential và verifier, phát hiện khóa giải mã không phù hợp. |
| `jsonschema>=4.20,<5` | `plugins/notion.py`. | Draft202012Validator kiểm tra tham số chuẩn bị ghi theo schema hiện tại. |
| `mongomock==4.3.0` | `tests/requirements.txt`, `tests/test_plugins.py`. | Mongo trong bộ nhớ cho bộ test plugin. |

`==` ghim đúng phiên bản. `>=` đặt giới hạn dưới, `<` đặt giới hạn trên. Vì vậy httpx và jsonschema có cả khoảng phiên bản, cryptography hiện chỉ có giới hạn dưới.

## Bước 3. Đọc nơi lưu dữ liệu trước

Mở code theo thứ tự [storage/plugins.py:1](../storage/plugins.py#L1) → [storage/mongo_client.py:164](../storage/mongo_client.py#L164).

Mở [storage/plugins.py:1](../storage/plugins.py#L1), sau đó xem lời gọi mới trong [storage/mongo_client.py:164](../storage/mongo_client.py#L164). Code cũ đã có users, conversations và project_members. Các collection mới lưu kết nối Notion, lựa chọn theo user–chat và các bản nháp dựa trên những định danh đó.

Đọc lần lượt [user_key() · dòng 14](../storage/plugins.py#L14) → [connection() · dòng 18](../storage/plugins.py#L18) / [setting() · dòng 22](../storage/plugins.py#L22) → [is_enabled() · dòng 26](../storage/plugins.py#L26) → [set_enabled() · dòng 34](../storage/plugins.py#L34) → [clear_thread() · dòng 46](../storage/plugins.py#L46) → [ensure_indexes() · dòng 51](../storage/plugins.py#L51). Cần hiểu một user có kết nối vẫn phải bật riêng trong chat. Connection version gắn lựa chọn với đúng lần kết nối.

MongoDB cấp `_id: ObjectId` cho mỗi document, riêng `plugin_oauth_states._id` là chuỗi SHA-256 của state. `user_id` tham chiếu logic đến `users._id`, `thread_id` là khóa nghiệp vụ dạng chuỗi của `conversations`. Backend kiểm tra các quan hệ này khi thao tác. Index duy nhất bảo vệ một tổ hợp giá trị, còn TTL dọn document sau mốc thời gian bằng tác vụ nền của MongoDB.

| Collection | Trường chính | Index và vòng đời |
| --- | --- | --- |
| `plugin_oauth_clients` | `issuer`, `redirect_uri`, `client_id`, `authorize`, `token`, `revoke` là các chuỗi. Hai trường cuối là URL endpoint. | Unique `(issuer, redirect_uri)`. Dùng chung cho các tài khoản trên cùng triển khai. |
| `plugin_oauth_states` | `_id` là hash, `user_id` ObjectId, `plugin_id` chuỗi, `client` tham chiếu OAuth client, `verifier` đã mã hóa, `expires_at` Date. | TTL `expires_at`, 10 phút. Callback lấy và xóa nguyên tử theo user, hash và thời hạn. |
| `plugin_connections` | `user_id`, `plugin_id`, `client`, `server_url`, `connection_version`, `account_label`, `status`, `encrypted_credentials`, `token_expires_at`, `created_at`, `updated_at`. `refresh_lease` và `lease_until` bảo vệ lần làm mới đang chạy. | Unique `(user_id, plugin_id)`. Access và refresh token cùng nằm trong ciphertext Fernet. Kết nối lại tạo phiên bản mới. |
| `chat_plugin_settings` | `user_id`, `thread_id`, `plugin_id`, `connection_id` ObjectId, `connection_version` chuỗi, `enabled` bool, `updated_at`, `expires_at` nếu là chat có TTL. | Unique `(user_id, thread_id, plugin_id)`, TTL `expires_at`. Tắt plugin xóa document lựa chọn và hủy các bản nháp còn chờ của user trong thread. |
| `plugin_actions` | `user_id`, `thread_id`, `project_id` ObjectId hoặc null, `plugin_id`, `connection_id`, `connection_version`, `tool_name`, `schema_hash`, `arguments`, `arguments_hash`, `preview`, `status`, `result`, `created_at`, `expires_at`. | Index `(user_id, thread_id, created_at giảm dần)` và TTL `expires_at`. Hộp thoại lấy tối đa 20 bản gần nhất trong 24 giờ. |

Khi khởi động, [storage/mongo_client.py:164](../storage/mongo_client.py#L164) tạo index. Tài khoản và cuộc chat cũ mặc định tắt Notion do chưa có lựa chọn. Không cần backfill. Khi xác nhận, API tự so giờ hết hạn để xử lý cả lúc Mongo chưa kịp dọn TTL. Xóa chat hoặc Project sẽ dọn lựa chọn và hành động theo thread. Xóa user dọn kết nối, OAuth state, hành động và lựa chọn của user đó.

### Các hàm truy cập và ràng buộc

Trong storage, [user_key() · dòng 14](../storage/plugins.py#L14) tạo bộ lọc `user_id=ObjectId(...)` và `plugin_id=notion`. [connection() · dòng 18](../storage/plugins.py#L18) và [setting() · dòng 22](../storage/plugins.py#L22) dùng bộ lọc này. [is_enabled() · dòng 26](../storage/plugins.py#L26) yêu cầu status connected, lựa chọn enabled và cả connection ID/version khớp. [set_enabled() · dòng 34](../storage/plugins.py#L34) upsert khi bật, kế thừa `expires_at` của chat nếu có. Khi tắt, hàm xóa lựa chọn và hủy các bản pending cùng user/thread. [clear_thread() · dòng 46](../storage/plugins.py#L46) dọn cả hai collection theo thread. Các unique index, TTL và index truy vấn được liệt kê ở bước 3.

## Bước 4. Đọc vòng đời kết nối tài khoản

Mở code theo thứ tự [services/mcp_auth.py:1](../services/mcp_auth.py#L1).

Mở [services/mcp_auth.py:1](../services/mcp_auth.py#L1). Phiên đăng nhập Tit hiện có cung cấp user_id. Module này dùng user_id để tạo và lưu grant Notion riêng cho tài khoản đó.

Đọc [configuration() · dòng 22](../services/mcp_auth.py#L22) và hai hàm mã hóa trước. Sau đó theo [_client() · dòng 69](../services/mcp_auth.py#L69) → [begin() · dòng 100](../services/mcp_auth.py#L100) → [finish() · dòng 127](../services/mcp_auth.py#L127) để hiểu lần kết nối đầu. Cuối cùng đọc [access_token() · dòng 148](../services/mcp_auth.py#L148) và [disconnect() · dòng 183](../services/mcp_auth.py#L183) để hiểu kết nối được sử dụng, gia hạn và ngắt thế nào. Dữ liệu ở bước 3 sẽ xuất hiện trong các truy vấn tại đây.

| Hàm hoặc lớp | Hành vi hiện tại |
| --- | --- |
| [configuration() · dòng 22](../services/mcp_auth.py#L22) | Đọc callback và khóa Fernet. Callback có hostname, đúng đường dẫn `/api/plugins/notion/callback`, dùng HTTPS hoặc HTTP tại localhost/127.0.0.1, không có query, fragment hay username. |
| [_seal() · dòng 36](../services/mcp_auth.py#L36), [_open() · dòng 40](../services/mcp_auth.py#L40) | Chuyển dữ liệu thành JSON rồi mã hóa/giải mã Fernet. Khóa sai dẫn tới thông báo không giải mã được kết nối. |
| [_trusted() · dòng 47](../services/mcp_auth.py#L47), [_request() · dòng 58](../services/mcp_auth.py#L58) | URL OAuth phải dùng HTTPS và netloc đúng `mcp.notion.com`. Request có timeout 15 giây. HTTP 400 với `invalid_grant` thành [GrantExpired · dòng 54](../services/mcp_auth.py#L54), lỗi HTTP/JSON khác thành thông báo OAuth công khai. |
| [_client() · dòng 69](../services/mcp_auth.py#L69) | Đọc đăng ký theo issuer/callback. Khi thiếu, lấy hai metadata, kiểm tra resource, issuer, S256 và các endpoint bắt buộc, rồi đăng ký public client với `token_endpoint_auth_method=none`. Dùng `$setOnInsert` và xử lý `DuplicateKeyError` khi lưu cạnh tranh. |
| [begin() · dòng 100](../services/mcp_auth.py#L100) | Tạo state và verifier ngẫu nhiên. DB lưu hash SHA-256 của state, verifier mã hóa và hạn 10 phút. URL authorize có client ID, callback, scope `default`, resource, S256 và `prompt=consent`. |
| [_credentials() · dòng 116](../services/mcp_auth.py#L116) | Yêu cầu access token, mã hóa access/refresh token cùng nhau, tính hạn từ `expires_in`. Nếu lần refresh thiếu refresh token mới, giữ giá trị trước đó. |
| [finish() · dòng 127](../services/mcp_auth.py#L127) | Lấy/xóa state theo hash, user, plugin và hạn. Kiểm tra code và issuer rồi đổi code bằng verifier. Upsert kết nối, lưu nhãn workspace theo tên/ID hoặc `Notion`, tạo `connection_version` mới và bỏ lease refresh cũ. |
| [access_token() · dòng 148](../services/mcp_auth.py#L148) | Dùng token nếu chưa tới ngưỡng hết hạn 30 giây hoặc provider không công bố hạn. Nếu cần refresh, giành lease 45 giây qua cập nhật có điều kiện trên ID, version, credential và trạng thái. Ghi token mới khi vẫn giữ lease. Request cạnh tranh nhận thông báo thử lại. `invalid_grant` hoặc thiếu refresh token chuyển trạng thái sang `reconnect`. Khối `finally` dọn lease của chính request. |
| [disconnect() · dòng 183](../services/mcp_auth.py#L183) | Xóa OAuth state của user, lấy/xóa kết nối, xóa lựa chọn gắn với kết nối đó và hủy hành động pending. Nếu có revocation endpoint, thử thu hồi refresh token hoặc access token. Giá trị `revoked=false` khiến UI hướng dẫn kiểm tra quyền tại Notion. |

## Bước 5. Đọc cách backend giao tiếp MCP Notion

Mở code theo thứ tự [plugins/notion.py:1](../plugins/notion.py#L1).

Mở [plugins/notion.py:1](../plugins/notion.py#L1). Bước 4 cung cấp token cho module này. Bắt đầu với hằng số endpoint và hai loại lỗi, rồi đọc [page_id() · dòng 37](../plugins/notion.py#L37) và [write_arguments() · dòng 54](../plugins/notion.py#L54) để biết phạm vi lệnh được phép dựng. Đọc [session() · dòng 76](../plugins/notion.py#L76) và [schemas() · dòng 101](../plugins/notion.py#L101) sau cùng để thấy cách SDK nhận schema từ Notion.

Package [plugins/__init__.py:1](../plugins/__init__.py#L1) được thêm để tổ chức các adapter giao tiếp dịch vụ bên ngoài.

- `ORIGIN`, `SERVER`, `CREATE`, `APPEND`, `SUPPORTED` tập trung endpoint và tên tool. `PluginError.status_code=400`, `AccessDenied.status_code=403`.
- [fingerprint() · dòng 32](../plugins/notion.py#L32) sắp xếp khóa JSON và hash SHA-256 để phát hiện thay đổi schema hoặc arguments đã lưu.
- [page_id() · dòng 37](../plugins/notion.py#L37) nhận UUID hoặc URL HTTPS thuộc Notion cùng subdomain. Tách UUID cuối đường dẫn, bỏ query URL và chuẩn hóa về UUID có gạch nối.
- [write_arguments() · dòng 54](../plugins/notion.py#L54) dựng một trang con với `parent.page_id`, một phần tử `pages` có `properties.title` và `content`. Hàm hỗ trợ thêm biến thể parent có `type=page_id` và schema bọc payload trong `data`. Thêm nội dung dùng `command=insert_content`, `position={"type":"end"}`. Mọi biến thể phải qua validator của schema đang được công bố.
- [session() · dòng 76](../plugins/notion.py#L76) tạo HTTP client với Bearer token, HTTP timeout 20 giây và giới hạn 35 giây bao quanh phiên. SDK mở transport, khởi tạo `ClientSession`, rồi đóng tài nguyên khi rời context. Lỗi [PluginError · dòng 22](../plugins/notion.py#L22) phát sinh trong thân phiên được giữ lại sau khi SDK đóng task group. Lỗi transport khác trở thành thông báo công khai.
- [schemas() · dòng 101](../plugins/notion.py#L101) gọi `list_tools(cursor=...)` tối đa 20 trang, giữ input schema của hai tên được hỗ trợ và báo lỗi nếu danh sách tiếp tục vượt giới hạn.

## Bước 6. Đọc nghiệp vụ bản nháp và xác nhận

Mở code theo thứ tự [services/plugin_actions.py:1](../services/plugin_actions.py#L1).

Mở [services/plugin_actions.py:1](../services/plugin_actions.py#L1). Module này ghép storage ở bước 3, token ở bước 4 và adapter ở bước 5 thành nghiệp vụ hoàn chỉnh.

Đọc [Runtime · dòng 22](../services/plugin_actions.py#L22) → [check_chat() · dòng 33](../services/plugin_actions.py#L33) → [checked_connection() · dòng 46](../services/plugin_actions.py#L46) → [load_runtime() · dòng 54](../services/plugin_actions.py#L54). Tiếp theo đọc [draft() · dòng 64](../services/plugin_actions.py#L64) và [recent() · dòng 91](../services/plugin_actions.py#L91) để hiểu dữ liệu người dùng xem. Cuối cùng đọc [decide() · dòng 129](../services/plugin_actions.py#L129) cùng [result_url() · dòng 99](../services/plugin_actions.py#L99) để hiểu thời điểm lệnh thực sự được gửi và kết quả được hiển thị.

[Runtime · dòng 22](../services/plugin_actions.py#L22) là dataclass frozen chứa user, thread, Project, version và schema. `current_runtime` là ContextVar mặc định null. [check_chat() · dòng 33](../services/plugin_actions.py#L33) yêu cầu tài khoản còn hoạt động, thread tồn tại và Project khớp. Chat cá nhân yêu cầu chủ chat, chat Project yêu cầu membership hiện tại. [checked_connection() · dòng 46](../services/plugin_actions.py#L46) kiểm tra thêm kết nối và lựa chọn còn hiệu lực.

[load_runtime() · dòng 54](../services/plugin_actions.py#L54) lấy token qua threadpool, mở phiên khám phá schema và từ chối khi thiếu tool ghi được hỗ trợ. [draft() · dòng 64](../services/plugin_actions.py#L64) kiểm tra lại quyền, chuẩn hóa tham số rồi lưu connection ID/version, hai hash, preview và hạn 24 giờ. [public_action() · dòng 86](../services/plugin_actions.py#L86) chỉ trả ID, tool, trạng thái, preview và kết quả. [recent() · dòng 91](../services/plugin_actions.py#L91) lọc đúng user, plugin, thread, Project và thời hạn rồi lấy 20 bản mới nhất.

[decide() · dòng 129](../services/plugin_actions.py#L129) xử lý theo thứ tự sau.

1. Xác thực ObjectId, chủ bản nháp, thời hạn và quyền trong phạm vi chat đã lưu.
2. Trả trạng thái hiện có nếu bản nháp đã qua pending. Khi hủy, cập nhật có điều kiện sang cancelled.
3. Khi duyệt, kiểm tra connection ID/version, lựa chọn và token.
4. Mở MCP, lấy lại schema và so hash schema/arguments.
5. Kiểm tra quyền/kết nối thêm một lần, rồi giành bản ghi với điều kiện còn pending và còn hạn.
6. Gửi arguments đã lưu vào `call_tool()`. Lỗi trước lúc giành bản ghi được trả ra. Lỗi sau lúc giành bản ghi đưa hành động sang needs_review. Kết quả có `isError` cũng được xử lý theo nhánh này.
7. Cập nhật bản ghi đang running thành completed hoặc needs_review và trả dữ liệu công khai.

[result_url() · dòng 99](../services/plugin_actions.py#L99) dùng trang đích làm URL kết quả của thao tác append. Với trang con mới, hàm đọc metadata từ `structuredContent` và JSON trong text block, tìm phần tử đầu của `pages` hoặc metadata ở gốc, lấy `url`/ `id`, chuẩn hóa và yêu cầu khác trang cha. Nếu chưa có metadata phù hợp, hành động hoàn thành có thể không có nút mở trang.

### Theo dõi trạng thái một bản nháp

| Trạng thái | Diễn giải |
| --- | --- |
| `pending` | Có bản xem trước. Người dùng có thể duyệt hoặc hủy. |
| `cancelled` | Người dùng hủy, tắt công cụ trong chat hoặc ngắt kết nối trước khi xử lý. |
| `running` | Một request đã giành quyền gửi. Nếu tiến trình dừng giữa chừng, trạng thái có thể giữ nguyên. Hãy kiểm tra trang đích trước khi tạo bản nháp khác. |
| `completed` | Notion trả về kết quả thành công. |
| `needs_review` | Sau khi đã nhận xử lý, backend gặp lỗi hoặc thiếu xác nhận từ Notion. Người dùng kiểm tra trang đích để tránh ghi lặp. |

Backend không tự gửi lại một lệnh đã chuyển sang `running`. Nếu Notion đã nhận yêu cầu thì hủy kết nối hoặc rời Project sau thời điểm đó không thể thu hồi nội dung đã ghi.

### Giới hạn khi quyền thay đổi hoặc tiến trình gặp lỗi

Việc xác nhận bảo vệ từng bản nháp bằng cập nhật nguyên tử của một document. Request mạng đến Notion và cập nhật Mongo là hai bước khác nhau. Nếu tiến trình dừng sau khi gửi, running có thể tồn tại đến khi document hết hạn. Kết quả lỗi sau khi đã nhận xử lý cần người dùng đối chiếu trang đích.

Kiểm tra quyền được thực hiện ngay trước khi giành bản ghi và gửi. Một thay đổi quyền sau thời điểm gửi không thu hồi lệnh đã đến provider. Khi xóa user, code dọn dữ liệu kết nối cục bộ theo owner_filter. Thao tác thu hồi grant phía Notion nằm trong luồng ngắt kết nối.

Nội dung người gửi, đối số tool và kết quả trả lời có thể đi qua model và lịch sử/checkpoint chat hiện có. Artifact chứa ID giúp UI tải bản xem trước theo tài khoản. Phân quyền bản nháp qua API và phân quyền nội dung cuộc chat là hai lớp cần hiểu cùng nhau khi chia sẻ Project.

## Bước 7. Đọc hai tool mà model nhìn thấy

Mở code theo thứ tự [agent_tools/notion.py:1](../agent_tools/notion.py#L1) → [services/plugin_actions.py:1](../services/plugin_actions.py#L1).

Mở [agent_tools/notion.py:1](../agent_tools/notion.py#L1). Bạn đã biết [draft() · dòng 64](../services/plugin_actions.py#L64) ở bước 6, nên lúc này chỉ cần theo hai wrapper xuống [_prepare() · dòng 8](../agent_tools/notion.py#L8) và xem giá trị trả về.

Hai file cùng tên notion.py thuộc hai tầng khác nhau. File trong agent_tools định nghĩa tool để model gọi. File trong plugins ở bước 5 dựng tham số và mở kết nối đến Notion. Mapping TOOLS nối hai tầng bằng tên công cụ MCP.

`prepare_notion_page(parent_page, title, content)` và `prepare_notion_append(page, content)` cùng gọi [_prepare() · dòng 8](../agent_tools/notion.py#L8). `response_format="content_and_artifact"` cho phép lời nhắc chờ duyệt nằm trong nội dung tool, còn ID bản nháp nằm trong artifact `{"notion_draft": "..."}`. Lỗi chuẩn bị trả lời cho model cùng artifact rỗng. Mapping `TOOLS` dùng tên tool MCP làm khóa.

## Bước 8. Quay lại agent.py và đọc phần thay đổi

Mở code theo thứ tự [agent.py:190](../agent.py#L190).

Mở [agent.py:190](../agent.py#L190), so sánh [build_agent() · dòng 190](../agent.py#L190) với danh sách tool chung bạn đã biết. Đi theo thứ tự thêm tham số `plugin_names` → tạo `active_tools` → bind vào model → thêm chỉ dẫn về bản nháp → truyền vào bộ tính ngữ cảnh và ToolNode → đổi khóa `_AGENT_CACHE` trong [get_agent() · dòng 335](../agent.py#L335).

Tham số mặc định là tuple rỗng, nên các caller hiện có có thể tiếp tục gọi `get_agent(model_name)`. Caller của lượt bật Notion truyền thêm tập tên tool đã khám phá. Danh sách tên được sắp xếp và loại trùng trước khi làm khóa cache.

Trước đây, agent dùng một danh sách tool chung và cache graph theo model. Nay graph được cache theo **model và tập tên tool**. Model, `ToolNode` thực thi và bộ tính ngân sách ngữ cảnh cùng nhận một danh sách. Hai người có cùng tập tool có thể dùng lại graph đã biên dịch. Mỗi lần stream, `ContextVar` trong `stream_ctx` giữ danh tính và cấu hình riêng cho lượt đó. Token được giải mã ở tầng kết nối. Xem thêm [cách repo giữ ContextVar qua SSE:1](../research/streaming_contextvar_bug.md#L1).

## Bước 9. Quay lại api/chat.py và theo một lượt gửi

Mở code theo thứ tự [api/chat.py:438](../api/chat.py#L438).

Mở [api/chat.py:438](../api/chat.py#L438), bắt đầu tại [chat_stream() · dòng 438](../api/chat.py#L438) ngay sau phần kiểm tra quyền chat và Project đã có trước đây.

1. Đọc `notion_version` trong JSON. Nếu có giá trị, yêu cầu đăng nhập, đúng kiểu chuỗi và kết nối connected có version trùng.
2. Tạo/cập nhật metadata conversation theo luồng có sẵn. Với thread mới có chọn Notion, kiểm tra chat vừa tạo và lưu lựa chọn của người gửi.
3. Gọi `load_runtime()` ở bước 6 rồi lấy agent với `tuple(runtime.schemas)`. Lượt không có version dùng lời gọi agent cơ bản.
4. Lưu tin nhắn người gửi sau khi chuẩn bị runtime và agent. Truyền runtime vào [_chat_event_generator() · dòng 289](../api/chat.py#L289).
5. Trong generator, đặt runtime vào `stream_ctx` trước khi chạy iterator. Khi tool trả artifact chứa notion_draft, phát plugin_event trước bước lọc các chunk hiển thị thông thường.

`N_` đánh dấu các thông báo lỗi mới để hệ thống dịch thu thập. Runtime mang định danh người gửi theo từng lượt, còn graph có thể được tái sử dụng qua cache ở bước 8.

Request chat có thêm `notion_version`. Khi null hoặc vắng, backend chọn agent cơ bản. Khi có giá trị, backend dùng phiên bản ấy cùng tài khoản đang đăng nhập để kiểm tra cấu hình và khám phá tool. Trong stream, sự kiện có dạng sau.

```json
{"plugin_event":{"plugin":"notion","status":"pending","action_id":"<ObjectId bản nháp>"}}
```

## Bước 10. Đọc API quản lý plugin và đăng ký router

Mở code theo thứ tự [api/plugins.py:1](../api/plugins.py#L1) → [app.py:144](../app.py#L144).

Mở [api/plugins.py:1](../api/plugins.py#L1). Đọc [actor() · dòng 17](../api/plugins.py#L17) trước để hiểu tài khoản nào được thao tác, tiếp theo [authorized_chat() · dòng 67](../api/plugins.py#L67), rồi các endpoint theo bảng. Mỗi endpoint dẫn xuống module nghiệp vụ đã đọc ở bước 3–6.

Sau đó mở [app.py:144](../app.py#L144). Router mới được mount dưới /api. Handler PluginError trả JSON có trường error, dịch bằng gettext và lấy status_code từ lớp lỗi. PluginError dùng 400, AccessDenied dùng 403. Lỗi HTTPException từ dependency xác thực dùng cấu trúc detail của FastAPI.

Mọi endpoint dưới đây đi qua [actor() · dòng 17](../api/plugins.py#L17), dùng `get_current_user()` hiện có. Guest nhận 401. Query chứa `session_id` nhận 400. Với phương thức có thay đổi dữ liệu, request cross-site hoặc Origin khác origin ứng dụng nhận 403. `Selection.enabled` và `Decision.approve` dùng StrictBool, `Selection.version` tối đa 64 ký tự.

| Method và URL | Request và kết quả |
| --- | --- |
| GET `/api/plugins` | Trả danh sách gồm Notion với `configured`, `status`, `account`, `version`. Lỗi cấu hình được biểu diễn bằng configured false. |
| POST `/api/plugins/notion/connect` | Trả `{"url": "..."}` để trình duyệt chuyển sang authorize. |
| GET `/api/plugins/notion/callback` | Nhận `state`, `code`, `iss`. Chuyển về `/?notion=connected` hoặc `/?notion=failed` bằng HTTP 303, có header no-referrer và no-store. |
| DELETE `/api/plugins/notion/connection` | Ngắt kết nối và trả boolean `revoked`. |
| GET `/api/plugins/notion/chats/{thread_id}` | Chat có sẵn trả `enabled`, version và actions của user. Chat chưa tồn tại trả enabled false, new_chat true và mảng actions rỗng. |
| PUT `/api/plugins/notion/chats/{thread_id}` | Nhận `{"enabled": true/false, "version": "..."}`. Xác thực chat và kết nối khi bật. Chat có sẵn lưu lựa chọn, chat mới trả `new_chat=true` để frontend giữ tạm. |
| POST `/api/plugins/notion/actions/{action_id}/decision` | Nhận `{"approve": true/false}`, trả bản nháp sau xử lý. |

## Bước 11. Đọc giao diện từ HTML tới lời gọi API

Mở code theo thứ tự [templates/index.html:58](../templates/index.html#L58) → [templates/_plugins.html:1](../templates/_plugins.html#L1) → [static/css/components.css:115](../static/css/components.css#L115) → [static/js/plugins.js:1](../static/js/plugins.js#L1) → [static/js/chat.js:2123](../static/js/chat.js#L2123).

Mở [templates/index.html:58](../templates/index.html#L58) và [templates/_plugins.html:1](../templates/_plugins.html#L1) trước. Sidebar có nút Plugin, ô nhập có chip Notion ẩn mặc định. Dialog chứa trạng thái workspace, nút kết nối/ngắt kết nối, công tắc theo chat, thông báo chia sẻ và vùng bản nháp.

Thứ tự tải là i18n → markup dialog → plugins.js → chat.js. Module plugin có thể lấy DOM ngay khi khởi tạo và dùng gettext. Các biến user, thread và Project của chat được đọc khi người dùng thao tác hoặc khi ứng dụng đã khôi phục trạng thái.

Mở [static/css/components.css:115](../static/css/components.css#L115) để xem 7 quy tắc mới cho khoảng cách dialog, nhóm điều khiển, card preview, dòng đích và vùng nội dung cuộn/ngắt dòng. Hộp thoại chuyển chat vào Project cũng có thông báo mới rằng thành viên có thể đọc các tin nhắn đã chia sẻ.

### Đọc module static/js/plugins.js

`notionPanel` là module IIFE giữ các tham chiếu DOM cùng bốn biến state. `selection` lưu scope và version đang chọn, `workspaceVersion` lưu version lấy từ catalog, `provisional` ghi nhận chat mới chưa lưu lựa chọn và `generation` đánh dấu các lần tải để bỏ kết quả cũ.

- `scope()` kết hợp user hiện tại, Project và thread. `version()` chỉ trả version khi scope còn khớp.
- `api()` gọi cùng origin với `cache=no-store`, gửi JSON khi có body và đọc trường error/detail của API.
- `select()` đồng bộ lựa chọn, checkbox và chip. `reset()` tăng generation, xóa lựa chọn/workspace/bản nháp và đóng dialog.
- `restore()` reset rồi đọc lựa chọn theo chat. Chỉ áp dụng kết quả khi scope và generation còn khớp. Lỗi tải được bỏ qua ở bước khôi phục này.
- `open()` yêu cầu đăng nhập, mở dialog, khóa điều khiển trong lúc tải catalog cùng chat settings song song. Sau khi kiểm tra scope/generation, hiển thị workspace, trạng thái cấu hình, các nút phù hợp, lựa chọn và actions. Lựa chọn tạm chỉ được giữ nếu chat vẫn mới và version trùng.
- `render()` dùng `textContent` để hiển thị workspace, ID đích, title, nội dung và trạng thái. Bản pending có nút xác nhận/hủy. Khi gửi quyết định, hai nút bị khóa, kết quả thay thế card nếu scope còn khớp. Khi lỗi, dialog tải lại trạng thái. Link mở trang dùng HTTPS trên www.notion.so, mở tab mới với noopener/noreferrer.
- Công tắc gọi PUT settings. Nút kết nối kiểm tra URL trả về thuộc origin MCP Notion trước khi chuyển trang. Nút ngắt kết nối tải lại catalog và thông báo nếu thu hồi phía provider chưa thành công.
- `afterUpload()` lưu lựa chọn tạm sau khi upload đã tạo chat và scope còn khớp. `chatSaved()` kết thúc trạng thái tạm sau khi request chat trả thành công. `callback()` đọc kết quả OAuth từ URL, xóa tham số đó bằng History API rồi mở lại dialog.

### Đọc các điểm nối trong static/js/chat.js

| Điểm nối | Tác động |
| --- | --- |
| Xóa chat đang mở thành công | Gọi reset trước khi cấp thread ID mới. |
| `loadConversation()` đã chọn thread | Gọi restore để đọc lựa chọn của đúng user/chat. Nếu tải lịch sử thất bại và phải tạo thread mới, gọi reset. |
| Đầu `sendMessage()` | Chụp `targetThreadId`, `targetProjectId` và `notionVersion` dùng cho lượt gửi. |
| Upload thành công | Gọi `afterUpload()` trước khi tiếp tục để xử lý chat được tạo bởi upload. |
| Nhận SSE pending | Chỉ mở bảng plugin khi thread, Project và version hiện tại khớp lượt gửi. |
| JSON gửi `/api/chat/stream` | Dùng targetProjectId đã chụp và thêm notion_version. |
| Response chat thành công | Gọi chatSaved để kết thúc lựa chọn tạm của chat mới. |
| `newChat()` | Reset plugin khi tạo chat mới. |
| Đăng xuất đã được xác nhận | Reset state trước request signout. |
| Hoàn thành khôi phục đăng nhập/chat lúc tải trang | Gọi callback để xử lý kết quả OAuth rồi tiếp tục hiển thị lời mời Project. |

Dialog dùng nhãn aria, vùng status và `aria-live=polite` cho bản nháp. Các chuỗi dùng gettext hoặc `N_` ở backend để trích xuất và dịch theo request. Ngôn ngữ gốc tiếng Anh và catalog tiếng Việt cùng áp dụng cho điều khiển mới.

## Bước 12. Đọc phần dọn dữ liệu và tình huống hai tài khoản

Mở code theo thứ tự [storage/conversations.py:316](../storage/conversations.py#L316) → [storage/projects.py:240](../storage/projects.py#L240) → [storage/users.py:258](../storage/users.py#L258).

Mở ba file storage đã có trong code cũ để thấy plugin tham gia vòng đời dữ liệu hiện tại.

- Trong [storage/conversations.py:316](../storage/conversations.py#L316), delete_conversation gọi clear_thread sau khi xóa chat thành công.
- Trong [storage/projects.py:240](../storage/projects.py#L240), delete_project gọi clear_thread với từng thread trước khi dọn tin nhắn và metadata.
- Trong [storage/users.py:258](../storage/users.py#L258), vòng xóa dữ liệu riêng có thêm bốn collection plugin. owner_filter hỗ trợ ObjectId và chuỗi ID cũ. Đăng ký OAuth client thuộc triển khai được dùng chung.

Sau khi hiểu các bộ lọc theo user và thread, dùng các tình huống sau để tự đối chiếu quyền.

Giả sử An tạo chat `T` trong Project, Bình là thành viên đã được chấp nhận. Backend luôn dùng tài khoản gửi request hiện tại. `conversations.user_id` vẫn là người tạo chat.

| Tình huống | Kết quả |
| --- | --- |
| An nối workspace A, bật Notion trong T. Bình chưa kết nối. | Lượt của An có thể tạo bản nháp. Lượt của Bình dùng bộ tool cơ bản. Bình mở Plugin thấy nút kết nối. |
| Bình nối workspace B và cũng bật trong T. | Cùng thread T có hai lựa chọn riêng. Hành động do Bình tạo sẽ dùng grant của Bình. Bình không xem hay duyệt được bản nháp của An qua API. |
| An bị gỡ khỏi Project trước khi duyệt. | Backend kiểm tra lại membership và từ chối lệnh ghi. Quyền sở hữu trang Notion được Notion kiểm tra thêm khi nhận lệnh. |
| An chuyển chat cá nhân vào Project sau khi tạo bản nháp. | Bản nháp gắn với phạm vi cá nhân cũ. An cần tạo bản nháp mới trong Project. Lựa chọn theo user–thread vẫn thuộc về An. |
| An ngắt kết nối hoặc kết nối sang workspace khác. | Kết nối cũ hết hiệu lực. Bản nháp gắn với phiên bản cũ không thể dùng grant mới để thực thi. Bình tiếp tục dùng kết nối B. |

Tin nhắn, URL hoặc nội dung mà người dùng chủ động đưa vào chat Project thuộc lịch sử chung. Bảng bản nháp và trạng thái kết nối được tải riêng theo tài khoản. Nội dung nháp và tham số thực thi được lưu trong Mongo cho đến khi dọn dẹp. Chỉ trường credential và PKCE verifier được mã hóa bằng khóa plugin.

## Bước 13. Đọc các thay đổi bản dịch

Mở code theo thứ tự [babel.cfg:7](../babel.cfg#L7) → [locales/vi/LC_MESSAGES/messages.po:2421](../locales/vi/LC_MESSAGES/messages.po#L2421).

Mở [babel.cfg:7](../babel.cfg#L7). Mục Python cho plugins/**.py giúp Babel trích xuất chuỗi trong adapter. Các lỗi backend mới dùng N_ để đánh dấu câu gốc, app handler dịch theo locale. Template và JavaScript dùng gettext cho nhãn giao diện.

Mở [locales/vi/LC_MESSAGES/messages.po:2421](../locales/vi/LC_MESSAGES/messages.po#L2421). Diff thêm 52 mục dịch, tổng cộng 208 dòng, bao phủ nhãn kết nối, lựa chọn chat, preview, trạng thái, chia sẻ Project và lỗi quyền/OAuth/schema/mã hóa. Các tham chiếu nguồn JS giúp catalog trình duyệt nhận chuỗi cần dịch.

## Bước 14. Đọc test để kiểm tra lại cách hiểu

Mở code theo thứ tự [tests/test_plugins.py:1](../tests/test_plugins.py#L1) → [tests/test_frontend_assets.py:1](../tests/test_frontend_assets.py#L1) → [tests/requirements.txt:1](../tests/requirements.txt#L1).

Mở [tests/test_plugins.py:1](../tests/test_plugins.py#L1). Đọc setUp để thấy hai user dùng chung chat được dựng thế nào, sau đó chọn test tương ứng với bước vừa đọc. Test dùng Mongo trong bộ nhớ và provider giả lập. [tests/requirements.txt:1](../tests/requirements.txt#L1) khai báo mongomock phục vụ việc này.

Mở [tests/test_frontend_assets.py:1](../tests/test_frontend_assets.py#L1) để thấy kiểm tra mới cho dialog và thứ tự plugins.js trước chat.js. Số URL static của trang chat tăng lên 5, trang admin là 4. Kiểm tra version URL, MIME và khả năng phục vụ asset vẫn được thực hiện.

| Test | Điều được kiểm chứng |
| --- | --- |
| [test_callback_is_bound_to_account_pkce_and_one_use_state · dòng 78](../tests/test_plugins.py#L78) | User khác không lấy được state, đúng user dùng một lần, challenge S256 khớp verifier, token được mã hóa và kết nối chưa tự bật trong chat. |
| [test_refresh_rotation_and_revocation · dòng 97](../tests/test_plugins.py#L97) | Refresh token rotation, chặn dùng bản credential cũ để refresh tiếp và thu hồi bằng token mới nhất. |
| [test_discovery_and_registration_are_reused_across_users · dòng 111](../tests/test_plugins.py#L111) | Hai user có state khác nhau và dùng lại cùng đăng ký public client đã lưu. |
| [test_api_two_members_same_chat_and_cancel · dòng 125](../tests/test_plugins.py#L125) | Hai thành viên có lựa chọn/bản nháp riêng, user khác không duyệt được, bản hủy không ghi và mất membership bị từ chối. |
| [test_api_rejects_guest_cross_site_and_query_session · dòng 142](../tests/test_plugins.py#L142) | HTTP status cho guest, session ở query và Origin khác. |
| [test_stream_binds_tools_to_sender_and_emits_private_draft_event · dòng 148](../tests/test_plugins.py#L148) | Runtime thuộc người gửi, tool cục bộ sinh artifact/SSE, preview không nằm trong event và lượt của user chưa bật dùng agent cơ bản. |
| [test_approval_after_membership_change_move_reconnect_or_expiry · dòng 186](../tests/test_plugins.py#L186) | Từ chối duyệt sau khi mất quyền, đổi Project scope, kết nối lại hoặc hết hạn. |
| [test_schema_change_or_transport_failure_never_resends · dòng 204](../tests/test_plugins.py#L204) | Schema đổi bị chặn trước call, timeout sau khi giành bản ghi thành needs_review và duyệt lại không gửi lại. |
| [test_mcp_protocol_discovery_preview_and_concurrent_approval · dòng 223](../tests/test_plugins.py#L223) | SDK khám phá tool allowlist, tạo preview chưa ghi, hai duyệt cạnh tranh chỉ tạo một lệnh append cuối trang. |
| [test_child_page_over_streamable_http · dòng 252](../tests/test_plugins.py#L252) | Transport HTTP thực qua ASGI, Bearer header, chuẩn bị/duyệt tạo trang con và URL kết quả. |
| [test_new_chat_disablement_and_indexes · dòng 285](../tests/test_plugins.py#L285) | Chat mới giữ lựa chọn tạm, tắt hủy pending, có TTL index và dọn dữ liệu theo thread. |
| [test_child_page_and_destination_validation · dòng 299](../tests/test_plugins.py#L299) | Parse URL có tiêu đề/query, payload bọc data, từ chối hostname giả và schema không khớp. |

Tại lần kiểm tra triển khai trước khi bổ sung bản đối chiếu này, unittest discovery chạy 81 test với 77 đạt và 4 bỏ qua do chưa cấu hình executable MongoDB cục bộ qua SUMMARY_TEST_MONGOD. Kiểm tra Chrome cục bộ đã đi qua bật plugin, gửi chat, nhận preview, xác nhận và tải lại bằng tài khoản B. Kiểm tra đó giả lập API/provider. Kết nối OAuth và ghi vào workspace Notion thật cần được nghiệm thu với tài khoản được cấp quyền.

## Bước 15. Cấu hình và chạy thử sau khi đã hiểu luồng

Mở code theo thứ tự [requirements.txt:31](../requirements.txt#L31) → [services/mcp_auth.py:1](../services/mcp_auth.py#L1) → [app.py:144](../app.py#L144).

1. Cài dependency trong môi trường Python của ứng dụng bằng `python -m pip install -r requirements.txt`. Repo chỉ định phiên bản Python trong [.python-version:1](../.python-version#L1).
2. Tạo khóa Fernet một lần trên máy triển khai bằng `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Đặt giá trị vào biến môi trường hoặc kho bí mật. Tất cả worker dùng cùng một khóa bền vững để đọc được kết nối cũ sau khi khởi động lại.
3. Đặt hai biến sau. Thay callback bằng HTTPS của ứng dụng khi triển khai. Đăng nhập Tit và bắt đầu OAuth từ cùng origin với callback để cookie phiên quay về đúng máy chủ. Khi dùng reverse proxy, cấu hình đúng host và scheme bên ngoài.
4. Khởi động ứng dụng với `python app.py`. Đăng nhập, mở **Plugin → Kết nối Notion**, chọn workspace, rồi bật **Dùng trong cuộc chat này**. Gửi thử “Thêm dòng kiểm tra vào cuối trang <liên kết trang thử nghiệm>”. So sánh workspace, ID đích và nội dung trong bản nháp trước khi bấm xác nhận.

```dotenv
NOTION_MCP_REDIRECT_URI=http://localhost:8080/api/plugins/notion/callback
PLUGIN_ENCRYPTION_KEY=<khóa Fernet của triển khai>
```

**Kiểm thử tự động**

```sh
python -m pip install -r tests/requirements.txt
python -m unittest discover -s tests -p test_plugins.py -v
python -m unittest discover -s tests
```

Các test plugin dùng Mongo trong bộ nhớ và một server MCP cục bộ qua SDK để kiểm tra `tools/list`, `tools/call` và duyệt đồng thời. Provider OAuth được giả lập trong test. Để nghiệm thu với một workspace thật, thử riêng cả tạo trang con và thêm nội dung vào cuối trang, sau đó đăng nhập bằng tài khoản Tit thứ hai trong cùng Project để kiểm tra phạm vi.

Nếu báo **máy chủ chưa cấu hình Notion**, kiểm tra hai biến môi trường. Nếu callback hết hạn, bắt đầu kết nối lại từ tài khoản Tit ban đầu. Nếu schema đã thay đổi, cần tạo bản xem trước mới. Nếu provider đổi sang định dạng chưa được hỗ trợ, cập nhật adapter và test cho định dạng đó trước khi sử dụng.

Giao thức, metadata OAuth và các công cụ do nhà cung cấp công bố được mô tả trong [hướng dẫn xây MCP client của Notion](https://developers.notion.com/guides/mcp/build-mcp-client) và [danh sách tool Notion MCP](https://developers.notion.com/guides/mcp/mcp-supported-tools).

## Phụ lục A. Đối chiếu tất cả file thay đổi trong IDE

Phần này đối chiếu các file đã sửa và file mới trong working tree với bản HEAD của Git tại lần cập nhật tài liệu này. Danh sách gồm 14 file đã sửa và 12 file mới, tính cả tài liệu này. Các file trong thư mục cache phục vụ kiểm tra cục bộ nằm ngoài danh sách source được Git theo dõi.

### A.1. Các file đã sửa

| File | Luồng trước thay đổi | Thay đổi cụ thể và lý do |
| --- | --- | --- |
| [agent.py:190](../agent.py#L190) | `build_agent(model_name)` dùng `tools` chung. Cache khóa theo model. | Thêm tham số mặc định `plugin_names=()` cho `build_agent()` và `get_agent()`. Sao chép tool nền vào `active_tools`, nối tool Notion từ `TOOLS`, rồi truyền cùng danh sách vào `bind_tools()`, `prepare_context_for_llm()` và `ToolNode()`. Bổ sung system prompt yêu cầu hỏi trang đích nếu thiếu và báo bản nháp chờ duyệt. Khóa cache đổi thành `(model, tuple(sorted(set(plugin_names))))`. Cập nhật kiểu dữ liệu và docstring cache để phản ánh cấu hình mới. |
| [api/chat.py:438](../api/chat.py#L438) | Kiểm tra quyền, lấy agent theo model, tạo/cập nhật chat, lưu tin nhắn và stream. | Import service/storage plugin, `PluginError` và `N_`. Đọc `notion_version`, kiểm tra kiểu, user và phiên bản kết nối. Sau khi tạo metadata thread, chat mới lưu lựa chọn đã xác thực. Nạp runtime và chọn agent theo tên tool khả dụng trước khi lưu tin nhắn người dùng. Truyền runtime vào generator, gắn vào `stream_ctx`, phát sự kiện khi `ToolMessage.artifact` chứa `notion_draft`. |
| [app.py:144](../app.py#L144) | Mount các router hiện có. | Import và mount router plugin dưới `/api`. Thêm handler `PluginError` trả JSON `{"error": ...}`, dịch thông báo bằng `gettext()` và dùng HTTP status của loại lỗi. |
| [storage/mongo_client.py:164](../storage/mongo_client.py#L164) | `ensure_indexes()` tạo index hệ thống và summary. | Gọi thêm `storage.plugins.ensure_indexes()` trong luồng khởi tạo hiện có để các collection plugin có unique index và TTL. |
| [storage/conversations.py:316](../storage/conversations.py#L316) | Xóa hội thoại cùng tin nhắn và tài nguyên liên quan. | Import `clear_thread()`, gọi sau khi xóa conversation thành công để xóa lựa chọn và hành động của mọi user trong thread ấy. |
| [storage/projects.py:240](../storage/projects.py#L240) | `delete_project()` duyệt các thread của Project để dọn dữ liệu. | Import `clear_thread()`, gọi với từng thread trước khi xóa tin nhắn và conversation. |
| [storage/users.py:258](../storage/users.py#L258) | Vòng dọn dữ liệu riêng theo user gồm session và bộ nhớ. | Thêm `plugin_connections`, `plugin_oauth_states`, `chat_plugin_settings`, `plugin_actions` vào vòng xóa dùng `owner_filter` hỗ trợ ObjectId và chuỗi ID cũ. OAuth client đăng ký ở cấp triển khai tiếp tục được dùng chung. |
| [templates/index.html:58](../templates/index.html#L58) | Thanh bên và ô nhập chưa có điều khiển plugin. | Thêm nút Plugin ở sidebar, chip Notion ẩn mặc định trong ô nhập, include `_plugins.html`, nạp `plugins.js` sau i18n và trước `chat.js`. Thêm thông báo thành viên có thể đọc tin nhắn trong hộp thoại chuyển chat vào Project. Thứ tự script cho phép plugin dùng `gettext()` khi khởi tạo. |
| [static/js/chat.js:2123](../static/js/chat.js#L2123) | Gửi tin nhắn và cập nhật chat theo trạng thái giao diện hiện tại. | Tích hợp các lời gọi `notionPanel` ở tải/xóa/tạo chat, upload, gửi tin nhắn, nhận SSE, đăng xuất và xử lý callback. Chi tiết từng điểm nối ở bước 11. |
| [static/css/components.css:115](../static/css/components.css#L115) | Có style dialog dùng chung. | Bổ sung 7 quy tắc cho dialog Notion, khoảng cách trạng thái, nhóm nút flex có xuống dòng, đường phân cách bản nháp, dòng workspace/trang đích, nội dung `pre` có cuộn và ngắt dòng, khoảng cách nút xác nhận/hủy. |
| [babel.cfg:7](../babel.cfg#L7) | Bộ trích xuất Python bao phủ config, API, service và storage. | Thêm `[python: plugins/**.py]` để công cụ Babel thu thập thông báo trong adapter MCP. |
| [locales/vi/LC_MESSAGES/messages.po:2421](../locales/vi/LC_MESSAGES/messages.po#L2421) | Catalog chưa có các thông báo mới của tính năng. | Thêm 52 mục dịch, tổng cộng 208 dòng diff. Bao phủ nhãn kết nối và lựa chọn, bản xem trước và trạng thái, thông báo chia sẻ Project, lỗi quyền/chat, trang đích, schema, OAuth, mã hóa và refresh. Các mục có tham chiếu nguồn để bộ dịch trình duyệt lấy đúng chuỗi từ JS. |
| [requirements.txt:31](../requirements.txt#L31) | Chưa khai báo trực tiếp bốn dependency của tích hợp này. | Thêm `mcp==1.30.0`, `httpx>=0.28,<1`, `cryptography>=44`, `jsonschema>=4.20,<5`. Vai trò và nơi sử dụng ở bước 2. |
| [tests/test_frontend_assets.py:1](../tests/test_frontend_assets.py#L1) | Kiểm tra asset cũ với 4 URL static mỗi trang. | Thêm kiểm tra dialog plugin có trong HTML và `plugins.js` được nạp trước `chat.js`. Trang chat có 5 asset static, trang admin có 4. Các kiểm tra URL có phiên bản cache và MIME tiếp tục áp dụng. |

### A.2. Các file mới

| File | Nội dung được thêm |
| --- | --- |
| [plugins/__init__.py:1](../plugins/__init__.py#L1) | Khai báo package adapter công cụ ngoài qua kết nối MCP đã xác thực. |
| [plugins/notion.py:1](../plugins/notion.py#L1) | Hằng số endpoint và tên tool, loại lỗi, hash, chuẩn hóa trang, dựng tham số theo schema, transport và khám phá tool. |
| [services/mcp_auth.py:1](../services/mcp_auth.py#L1) | Toàn bộ vòng đời OAuth và credential theo tài khoản. |
| [services/plugin_actions.py:1](../services/plugin_actions.py#L1) | Runtime, kiểm tra quyền, tạo/đọc bản nháp, quyết định ghi và chuẩn hóa URL kết quả. |
| [storage/plugins.py:1](../storage/plugins.py#L1) | Truy vấn theo user, lựa chọn theo thread, dọn thread và 7 index plugin ngoài index `_id` mặc định. |
| [agent_tools/notion.py:1](../agent_tools/notion.py#L1) | Hai tool LangChain chuẩn bị bản nháp và mapping sang tên tool MCP. |
| [api/plugins.py:1](../api/plugins.py#L1) | Bảy endpoint quản lý kết nối, lựa chọn và xác nhận, cùng dependency xác thực và hai model request. |
| [templates/_plugins.html:1](../templates/_plugins.html#L1) | Dialog có trạng thái, kết nối/ngắt kết nối, công tắc theo chat, thông báo Project và vùng bản nháp. |
| [static/js/plugins.js:1](../static/js/plugins.js#L1) | Module `notionPanel` quản lý API, state theo phạm vi, dialog, quyết định và callback. |
| [tests/requirements.txt:1](../tests/requirements.txt#L1) | `mongomock==4.3.0` cho kiểm tra Mongo trong bộ nhớ. |
| [tests/test_plugins.py:1](../tests/test_plugins.py#L1) | 12 test bảo vệ vòng đời OAuth, lựa chọn, quyền, SSE và thực thi MCP. |
| [research/plugins.md:1](plugins.md#L1) | Tài liệu kiến thức, luồng vận hành, DB, cấu hình, kiểm tra và đối chiếu thay đổi. |

## Phụ lục B. Bản đồ module để tra cứu

| Module | Trách nhiệm |
| --- | --- |
| [storage/plugins.py:1](../storage/plugins.py#L1) | Khóa theo user, lưu lựa chọn, tạo index và dọn dữ liệu theo thread. |
| [services/mcp_auth.py:1](../services/mcp_auth.py#L1) | Kiểm tra metadata máy chủ, đăng ký OAuth client, tạo PKCE, xử lý callback, mã hóa, làm mới và thu hồi token. |
| [plugins/notion.py:1](../plugins/notion.py#L1) | Phiên MCP Streamable HTTP, lọc tên tool, chuẩn hóa trang đích và kiểm tra tham số theo JSON Schema của chính phiên. |
| [services/plugin_actions.py:1](../services/plugin_actions.py#L1) | Kiểm tra quyền chat, tạo bản nháp, lấy lịch sử của người gửi và thực thi quyết định. |
| [agent_tools/notion.py:1](../agent_tools/notion.py#L1), [agent.py:190](../agent.py#L190) | Hai tool cục bộ và đồ thị LangGraph tương ứng với tập tool được bật. |
| [api/chat.py:438](../api/chat.py#L438), [api/plugins.py:1](../api/plugins.py#L1) | Xác thực người gửi, gắn ngữ cảnh vào stream, phát sự kiện bản nháp và cung cấp API quản lý plugin. |
| [templates/_plugins.html:1](../templates/_plugins.html#L1), [static/js/plugins.js:1](../static/js/plugins.js#L1), [static/js/chat.js:2123](../static/js/chat.js#L2123) | Kết nối tài khoản, bật theo chat, nhận sự kiện và hiển thị nội dung chờ duyệt. |
| [tests/test_plugins.py:1](../tests/test_plugins.py#L1) | Kiểm tra OAuth, API, quyền hai tài khoản, SSE, biến động quyền và lệnh ghi qua MCP SDK. |

## Phụ lục C. Demo Pipeline Backend: Tạo trang Notion & ghi nội dung

Phần này mô phỏng trọn vẹn một luồng xử lý **chỉ tính Backend** (bỏ qua FE), đi từ lúc nhận request chat *"Hãy tạo trang Notion tên 'Kế hoạch Q4' dưới trang `https://www.notion.so/Workspace-12345678123456781234567812345678` và ghi nội dung 'Mục tiêu 1: Ra mắt API'"* cho tới khi trang thực sự được tạo trên Notion.

**Giả định đầu vào:** User đã đăng nhập Tit (`user_id`), đã kết nối OAuth Notion trước đó (có bản ghi trong `plugin_connections` với `status="connected"` và `connection_version="v1"`), và client gửi request kèm `notion_version="v1"`.

```mermaid
flowchart LR
    A["1. POST /api/chat/stream<br/>api/chat.py:chat_stream"] --> B["2. Nạp Runtime & Schema<br/>plugin_actions.load_runtime"]
    B --> C["3. Chạy LangGraph<br/>agent.py:get_agent / chatbot_node"]
    C --> D["4. Tạo Draft (pending)<br/>agent_tools/notion.py -> plugin_actions.draft"]
    D --> E["5. POST .../decision<br/>plugin_actions.decide -> Notion MCP call_tool"]
```

---

### Chặng 1. Tiếp nhận request chat & kiểm tra quyền/kết nối (`api/chat.py`)

Điểm vào: [`chat_stream()` · dòng 438](../api/chat.py#L438)

1. **Xác thực user, conversation & project** ([dòng 462–496](../api/chat.py#L462-L496)): lấy `user_id` từ session cookie, kiểm tra quyền gửi vào `thread_id` (và `project_id` nếu là chat Project).
2. **Kiểm tra `notion_version`** ([dòng 503–509](../api/chat.py#L503-L509)):
   - Đọc `notion_version = data.get("notion_version")` (`"v1"`).
   - Yêu cầu đã đăng nhập; gọi `plugin_store.connection(user_id)` đọc bản ghi trong `plugin_connections`.
   - Kiểm tra `conn["status"] == "connected"` và `conn["connection_version"] == notion_version`. Nếu lệch -> ném `PluginError`.
3. **Tạo/cập nhật conversation & bật plugin nếu là chat mới** ([dòng 510–518](../api/chat.py#L510-L518)):
   - Gọi `create_or_update_conversation(...)`.
   - Nếu là chat mới (`not conv`), gọi [`plugin_actions.check_chat()`](../services/plugin_actions.py#L33) và `plugin_store.set_enabled(user_id, new_chat, conn, True)` để lưu trạng thái bật Notion vào `chat_plugin_settings`.

---

### Chặng 2. Nạp `Runtime` và lấy Schema từ Notion MCP (`services/plugin_actions.py` -> `services/mcp_auth.py` -> `plugins/notion.py`)

Từ [`api/chat.py:519`](../api/chat.py#L519), backend gọi `await plugin_actions.load_runtime(user_id, thread_id, project_id or "", notion_version)`:

1. **Kiểm tra lại phạm vi chat & kết nối**: [`load_runtime()` · dòng 58](../services/plugin_actions.py#L58) gọi [`checked_connection()` · dòng 48](../services/plugin_actions.py#L48) -> [`check_chat()` · dòng 33](../services/plugin_actions.py#L33) để đảm bảo user còn active, đúng quyền chat/project, plugin đang bật cho thread và khớp `connection_version`.
2. **Giải mã / làm mới OAuth token**: Gọi `await run_in_threadpool(mcp_auth.access_token, conn)` ([`access_token()` · dòng 166](../services/mcp_auth.py#L166)):
   - Gọi [`_open()` · dòng 44](../services/mcp_auth.py#L44) dùng khóa Fernet giải mã `encrypted_credentials`.
   - Nếu `token_expires_at` còn > 30 giây -> trả luôn `access_token`.
   - Nếu sắp hết hạn (<= 30 giây) -> ghi khóa tạm `refresh_lease` (45 giây) trên MongoDB để tránh 2 request refresh trùng nhau, gọi [`_request("POST", client["token"], ...)` · dòng 66](../services/mcp_auth.py#L66) đổi `refresh_token`, mã hóa cặp token mới bằng [`_credentials()` · dòng 130](../services/mcp_auth.py#L130), lưu DB rồi nhả lease.
3. **Mở phiên MCP & lấy schema allowlist**:
   - Vào `async with notion.session(token) as active:` ([`session()` · dòng 75](../plugins/notion.py#L75)): mở `httpx.AsyncClient` gắn `Authorization: Bearer <token>`, mở `streamable_http_client("https://mcp.notion.com/mcp")`, khởi tạo `ClientSession` và chạy `await active.initialize()`, rồi `yield active`.
   - Gọi `await notion.schemas(active)` ([`schemas()` · dòng 101](../plugins/notion.py#L101)): phân trang `active.list_tools(cursor=...)`, chỉ giữ lại `inputSchema` của 2 tool trong `SUPPORTED` (`"notion-create-pages"`, `"notion-update-page"`).
   - Trả về object `Runtime(user_id, thread_id, project_id, version, schemas)`.

---

### Chặng 3. Chọn Agent, gắn `ContextVar` & để LLM gọi tool tạo Draft (`api/chat.py` -> `agent.py` -> `agent_tools/notion.py`)

1. **Lấy/biên dịch đồ thị agent** ([`api/chat.py:520`](../api/chat.py#L520)):
   - Gọi [`get_agent(selected_model, tuple(runtime.schemas))` · dòng 335](../agent.py#L335).
   - Nếu key `(selected_model, ("notion-create-pages", "notion-update-page"))` chưa có trong `_AGENT_CACHE`, gọi [`build_agent()` · dòng 190](../agent.py#L190):
     - Nạp thêm `TOOLS["notion-create-pages"]` (`prepare_notion_page`) và `TOOLS["notion-update-page"]` (`prepare_notion_append`) từ [agent_tools/notion.py:28](../agent_tools/notion.py#L28) vào `active_tools`.
     - Bind `active_tools` vào `ChatGroq`, thêm chỉ dẫn system prompt rằng tool Notion chỉ chuẩn bị draft chờ xác nhận, rồi compile `StateGraph` với `MongoDBSaver`.
2. **Lưu tin nhắn user & khởi chạy stream** ([`api/chat.py:521–546`](../api/chat.py#L521-L546)):
   - Lưu turn của user vào DB, rồi trả `StreamingResponse(_chat_event_generator(..., plugin_runtime=runtime))`.
   - Trong [`_chat_event_generator()` · dòng 289](../api/chat.py#L289), copy context vào `stream_ctx` và gán `plugin_runtime` vào `ContextVar` `plugin_actions.current_runtime` ([dòng 309–310](../api/chat.py#L309-L310)), sau đó chạy `agent.stream(inputs, config=config, stream_mode="messages")`.
3. **LLM quyết định gọi tool cục bộ** ([`agent.py:223–306`](../agent.py#L223-L306)):
   - `chatbot_node` gọi LLM kèm `active_tools`. Model thấy yêu cầu tạo trang + nội dung nên phát sinh `tool_call` tới **`prepare_notion_page`** với:
     - `parent_page = "https://www.notion.so/Workspace-12345678123456781234567812345678"`
     - `title = "Kế hoạch Q4"`
     - `content = "Mục tiêu 1: Ra mắt API"`
   - `tools_condition` định tuyến sang node `tools` (`ToolNode`).

---

### Chặng 4. Chuẩn bị & lưu bản nháp `pending` — chưa ghi lên Notion (`agent_tools/notion.py` -> `services/plugin_actions.py` -> `plugins/notion.py`)

`ToolNode` thực thi [`prepare_notion_page()` · dòng 17](../agent_tools/notion.py#L17) -> [`_prepare()` · dòng 8](../agent_tools/notion.py#L8) -> [`plugin_actions.draft("notion-create-pages", page, content, title)` · dòng 70](../services/plugin_actions.py#L70):

1. **Lấy ngữ cảnh lượt chạy**: `ctx = current_runtime.get()` để biết `user_id`, `thread_id`, `project_id`, `connection_version` và `schemas`.
2. **Kiểm tra lại kết nối**: Gọi [`checked_connection()`](../services/plugin_actions.py#L48).
3. **Chuẩn hóa trang đích**: Gọi [`notion.page_id(page)` · dòng 37](../plugins/notion.py#L37) kiểm tra URL `https` thuộc `notion.so`/`notion.site`/`notion.com`, tách chuỗi 32 hex cuối path và chuẩn hóa thành UUID `"12345678-1234-5678-1234-567812345678"`.
4. **Dựng & validate tham số MCP**: Gọi [`notion.write_arguments("notion-create-pages", schema, target, content, title)` · dòng 54](../plugins/notion.py#L54):
   - Ràng buộc `content` dài `1..12000`, `title` dài `1..200`.
   - Dựng payload chuẩn (`{"parent": {"page_id": target}, "pages": [{"properties": {"title": title}, "content": content}]}` cùng biến thể `type: "page_id"` / bọc `"data"` nếu schema yêu cầu) và kiểm tra qua `Draft202012Validator(schema)`.
5. **Khóa toàn vẹn & lưu MongoDB**:
   - Tính `schema_hash = notion.fingerprint(schema)` và `arguments_hash = notion.fingerprint(args)` bằng [`fingerprint()` · dòng 32](../plugins/notion.py#L32) (canonical JSON + SHA-256).
   - Insert vào collection `plugin_actions` với `status="pending"`, `expires_at = now + 24h`, `preview={workspace, target, title, content}`, `arguments`, `schema_hash`, `arguments_hash`. Trả về `action_id`.
6. **Phản hồi lại cho chat & stream**:
   - `_prepare()` trả `content` (*"Draft ready..."*) cho `chatbot_node` để LLM viết câu trả lời nhắc user kiểm tra & xác nhận, đồng thời gắn `artifact={"notion_draft": action_id}`.
   - Trong [`_chat_event_generator()` · dòng 346–349](../api/chat.py#L346-L349), backend bắt `ToolMessage.artifact["notion_draft"]` và phát SSE event `{"plugin_event": {"plugin": "notion", "status": "pending", "action_id": "..."}}`.
   - *(Nếu phía client cần đọc lại danh sách bản nháp sau đó, gọi `GET /api/plugins/notion/chats/{thread_id}` -> [`chat_settings()` · dòng 75](../api/plugins.py#L75) -> [`recent()` · dòng 101](../services/plugin_actions.py#L101) -> [`public_action()` · dòng 94](../services/plugin_actions.py#L94) chỉ trả các field preview, giấu `arguments` và hash.)*

---

### Chặng 5. Xác nhận (`approve=true`) & ghi thật lên Notion (`api/plugins.py` -> `services/plugin_actions.py` -> `plugins/notion.py`)

Khi gửi request `POST /api/plugins/notion/actions/{action_id}/decision` với `{"approve": true}`:

1. **Xác thực API**: Dependency [`actor()` · dòng 17](../api/plugins.py#L17) kiểm tra user đăng nhập, chặn cross-site/Origin lạ; [`decide()` · dòng 107](../api/plugins.py#L107) chuyển tiếp xuống [`plugin_actions.decide(user_id, action_id, True)` · dòng 143](../services/plugin_actions.py#L143).
2. **Kiểm tra bản nháp & quyền**:
   - Kiểm tra `ObjectId` hợp lệ, tìm bản ghi trong `plugin_actions` khớp `user_id` và `expires_at > now`, gọi [`check_chat()`](../services/plugin_actions.py#L33).
   - Nếu `status != "pending"` -> trả luôn [`public_action(row)`](../services/plugin_actions.py#L94) (idempotent). *(Nếu `approve=False` thì cập nhật `pending -> cancelled` rồi dừng ở đây.)*
3. **Kiểm tra kết nối & lấy token**:
   - Gọi [`checked_connection()`](../services/plugin_actions.py#L48) và kiểm tra `conn["_id"] == row["connection_id"]`.
   - Lấy token hợp lệ qua `await run_in_threadpool(mcp_auth.access_token, conn)`.
4. **Mở phiên MCP, đối chiếu hash & giành quyền thực thi (atomic claim)**:
   - Mở `async with notion.session(token) as active:`, gọi `await notion.schemas(active)` lấy lại `schema` mới nhất của `"notion-create-pages"`.
   - So sánh `notion.fingerprint(schema) == row["schema_hash"]` và `notion.fingerprint(row["arguments"]) == row["arguments_hash"]` ([dòng 171](../services/plugin_actions.py#L171)). Nếu sai khác -> dừng, yêu cầu tạo preview mới.
   - Gọi [`checked_connection()`](../services/plugin_actions.py#L48) lần cuối rồi dùng cập nhật nguyên tử đổi `status` từ `"pending"` (kèm điều kiện `expires_at > now`) sang `"running"` (`claimed = modified_count == 1`). Chỉ 1 request giành được bản ghi, chặn chạy trùng nếu bấm xác nhận nhiều lần.
5. **Gọi tool thật & cập nhật kết quả**:
   - Gọi `result = await active.call_tool("notion-create-pages", row["arguments"])` ([dòng 178](../services/plugin_actions.py#L178)) gửi `tools/call` tới Notion MCP.
   - Nếu thành công (`not result.isError`): gọi [`result_url(result, row)` · dòng 111](../services/plugin_actions.py#L111) đọc JSON metadata từ `result.structuredContent`/`result.content`, chuẩn hóa ID/URL trang mới qua `notion.page_id()` (bắt buộc khác trang cha) -> `outcome = {"status": "completed", "result": url}`.
   - Nếu có lỗi hoặc `result.isError` xảy ra **sau khi đã claim (`claimed=True`)**: chuyển sang `outcome = {"status": "needs_review", "result": None}` để tránh tự gửi lại gây trùng trang.
   - Cập nhật document từ `"running"` sang `outcome` ([dòng 186–187](../services/plugin_actions.py#L186-L187)) và trả [`public_action(updated)`](../services/plugin_actions.py#L94) (`id`, `tool`, `status`, `preview`, `result`) kết thúc pipeline.
