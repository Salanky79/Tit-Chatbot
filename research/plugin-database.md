# Cơ sở dữ liệu plugin: Notion và Google Calendar

Tài liệu mô tả code hiện tại, đối chiếu ngày **23/12/2026**. Đây là tài liệu về cấu trúc và vòng đời dữ liệu; không phải đề xuất thêm collection hoặc thay đổi DB. Các ID, email, token và lịch trong ví dụ đều là dữ liệu minh họa.

## 1. Tổng quan: mỗi collection trả lời câu hỏi gì?

| Collection | Câu hỏi nó trả lời | Phạm vi | Thời gian lưu |
| --- | --- | --- | --- |
| `plugin_connections` | User này đã kết nối plugin nào, dùng tài khoản và token nào? | Mỗi user + plugin | Không có TTL; xóa khi Disconnect hoặc xóa user |
| `plugin_oauth_clients` | Ứng dụng Tit đã đăng ký OAuth client nào với Notion? | Cấu hình ứng dụng, dùng chung giữa các user | Không có TTL; Disconnect không xóa |
| `plugin_oauth_states` | Lượt Connect đang quay về có đúng user, plugin và yêu cầu ban đầu không? | Từng lần bắt đầu OAuth | Dùng một lần; hết hạn sau 10 phút |
| `plugin_actions` | User đang duyệt yêu cầu gì, và yêu cầu đã được thực hiện chưa? | Từng bản nháp ghi hoặc lượt đọc cần duyệt thêm | Tối đa 24 giờ từ lúc tạo, có thể ngắn hơn theo hạn chat tạm |
| `chat_plugin_settings` | Dữ liệu bật/tắt Notion theo chat từ cơ chế cũ | Dữ liệu cũ theo user + chat + plugin | Code hiện tại chỉ còn dọn xóa, không tạo hoặc dùng để bật tool |

Bốn collection đầu đang được sử dụng. Collection cuối được giữ tương thích với dữ liệu cũ. Tên trong code là `plugin_connections`, `plugin_oauth_clients`, `plugin_oauth_states`, `plugin_actions`; không có collection hiện hành tên đơn giản là `plugin_oauth`.

Các collection này nằm trong DB do `MONGODB_DB_NAME` chọn, mặc định là `tit_chatbot`. Điểm truy cập chung là [get_db()/get_collection()](../storage/mongo_client.py#L72). Không có một database riêng cho từng plugin hoặc từng user.

MongoDB lưu document, gần tương ứng với một bản ghi; field gần tương ứng với một cột. Các field được ghi khi `insert_one()` hoặc `update_one(..., upsert=True)` chạy. Module plugin không khai báo một bảng SQL hay một MongoDB schema validator bắt buộc toàn bộ field.

## 2. Mô hình quan hệ

Các sơ đồ dùng Mermaid. Trình xem Markdown cần hỗ trợ Mermaid để hiển thị thành hình.

### 2.1. Quan hệ giữa các collection đang dùng

```mermaid
erDiagram
    users ||..o{ plugin_connections : user_id
    users ||..o{ plugin_oauth_states : user_id
    users ||..o{ plugin_actions : user_id
    plugin_oauth_clients o|..o{ plugin_connections : "client - Notion"
    plugin_oauth_clients o|..o{ plugin_oauth_states : "client - Notion"
    plugin_connections o|..o{ plugin_actions : "connection_id và connection_version"
    conversations o|..o{ plugin_actions : thread_id
    projects o|..o{ plugin_actions : project_id
    users ||..o{ project_members : user_id
    projects ||..o{ project_members : project_id

    users {
        ObjectId _id PK
        boolean is_active
    }
    plugin_connections {
        ObjectId _id PK
        ObjectId user_id FK
        string plugin_id
        string connection_version
        ObjectId client FK "Chỉ Notion"
        string encrypted_credentials
        object settings "Hiện dùng cho Calendar"
    }
    plugin_oauth_clients {
        ObjectId _id PK
        string issuer
        string redirect_uri
        string client_id
    }
    plugin_oauth_states {
        string _id PK "Hash của OAuth state"
        ObjectId user_id FK
        string plugin_id
        ObjectId client FK "Chỉ Notion"
        string verifier "Đã mã hóa"
        date expires_at
    }
    plugin_actions {
        ObjectId _id PK
        ObjectId user_id FK
        string plugin_id
        ObjectId connection_id FK
        string connection_version
        string thread_id FK
        ObjectId project_id FK "Có thể null"
        string kind
        string status
        date expires_at
    }
    conversations {
        ObjectId _id PK
        string thread_id UK
        ObjectId project_id FK
    }
    projects {
        ObjectId _id PK
    }
    project_members {
        ObjectId project_id FK
        ObjectId user_id FK
    }
```

**Cách đọc:** một user có nhiều connection, nhưng mỗi `plugin_id` chỉ có tối đa một connection của user đó. Một connection có thể có nhiều action. Một OAuth client Notion có thể được nhiều connection và nhiều lượt OAuth dùng chung.

`PK` là khóa chính, `UK` là khóa duy nhất, `FK` thể hiện **tham chiếu logic**. MongoDB không tự kiểm tra khóa ngoại hoặc tự cascade giữa các collection này. Dấu `o|` cho biết có thể không có document đích: Google không có `client`; action ngoài chat không có conversation; action cũ có thể còn tồn tại sau khi connection bị xóa. Quyền và tính hợp lệ được kiểm tra trong service.

`users`, `conversations`, `projects`, `project_members` là dữ liệu của hệ thống tài khoản/chat/Project, không phải collection do plugin tạo riêng. Sơ đồ chỉ liệt kê các trường liên quan tới plugin của những collection này.

### 2.2. Những ID dễ nhầm

| Trường | Ví dụ / kiểu | Đang định danh cái gì? |
| --- | --- | --- |
| `plugin_id` | `"notion"`, `"google_calendar"` | Loại plugin trong [registry provider](../services/integrations/providers.py); không trỏ tới một collection `plugins` |
| `user_id` | `ObjectId` | Tài khoản đăng nhập Tit, tham chiếu `users._id` |
| `plugin_connections._id` | `ObjectId` | Một bản ghi kết nối thuộc user + plugin |
| `connection_id` | `ObjectId` | Bản chụp tham chiếu tới `plugin_connections._id` lúc tạo action hoặc setting cũ |
| `connection_version` | Chuỗi `uuid4().hex` | Phiên bản kết nối; đổi sau mỗi lần OAuth hoàn tất thành công |
| `client` | `ObjectId` | Tham chiếu tới `plugin_oauth_clients._id` của Notion |
| `client_id` | Chuỗi do nhà cung cấp cấp | ID ứng dụng OAuth; không phải ID tài khoản user |
| `account_id` | Google `sub`, kiểu string | Tài khoản Google đang kết nối; khác với `user_id` của Tit |
| `thread_id` | String | Tham chiếu `conversations.thread_id`, không phải `conversations._id` |
| `project_id` | `ObjectId` hoặc `null` trong action | Project chứa chat; `null` khi không thuộc Project |
| `arguments.calendarId` | String, ví dụ `"primary"` | ID lịch phía Google, không phải MongoDB ObjectId |
| `continuation.message_id` | String | ID `ToolMessage` trong trạng thái LangGraph, không phải mặc định `chat_messages._id` |

## 3. `plugin_connections`: tài khoản và token đã kết nối

### 3.1. Trường dùng chung

| Field | Kiểu lưu | Được tạo / cập nhật ở đâu? | Ý nghĩa |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | MongoDB sinh khi upsert tạo document mới | Định danh bản ghi connection |
| `user_id` | `ObjectId` | `store.user_key()` trong bộ lọc upsert | Chủ sở hữu là tài khoản Tit |
| `plugin_id` | string | `store.user_key()` | `notion` hoặc `google_calendar` |
| `status` | string | `finish()`; `credentials.access_token()` | `connected` khi đã nối; `reconnect` khi refresh gặp `invalid_grant` hoặc không có refresh token cần thiết |
| `connection_version` | string | `finish()` tạo `uuid4().hex` | Ngăn runtime/action cũ tiếp tục dùng kết nối đã được thay thế |
| `encrypted_credentials` | string | `credentials.token_fields()` gọi `seal()` | Chuỗi Fernet chứa access token và refresh token |
| `token_expires_at` | BSON Date hoặc `null` | `token_fields()` | Hạn access token, tính từ `expires_in`; không có TTL trên field này |
| `account_label` | string | `provider.auth.account_fields()` | Nhãn tài khoản/workspace hiển thị trên UI |
| `created_at` | BSON Date | `$setOnInsert` trong `finish()` | Thời điểm document connection được tạo |
| `updated_at` | BSON Date | `$set` trong `finish()` | Thời điểm OAuth hoàn tất gần nhất; hiện không phải mốc cập nhật của mọi thao tác settings/refresh |
| `refresh_lease` | string, tùy lúc có | `credentials.access_token()` | Token sở hữu khóa refresh tạm thời |
| `lease_until` | BSON Date, tùy lúc có | `credentials.access_token()` | Hạn khóa refresh: lúc claim + 45 giây; không phải hạn của connection |

Nguồn: [plugin_auth.finish()](../services/integrations/plugin_auth.py#L64), [token_fields()/access_token()](../services/integrations/plugin_credentials.py#L35), [store.user_key()](../storage/plugins.py#L11).

`disconnected` là trạng thái API trả khi **không tìm thấy** connection. Luồng Disconnect hiện tại xóa document, không giữ lại document với `status="disconnected"`.

### 3.2. Trường riêng của từng nhà cung cấp

| Plugin | Field | Kiểu | Ý nghĩa |
| --- | --- | --- | --- |
| Notion | `server_url` | string | Endpoint MCP Notion được lưu cùng connection |
| Notion | `client` | `ObjectId` | Tham chiếu tới OAuth client DCR đã lưu |
| Google Calendar | `account_id` | string | `sub` lấy từ Google UserInfo, dùng nhận biết có đổi tài khoản Google không |
| Google Calendar | `scopes` | array[string] | Quyền Google trả về trong token response, được chuẩn hóa thành danh sách có sắp xếp |
| Google Calendar | `settings` | object | Lịch đọc, lịch ghi mặc định, múi giờ và danh sách lịch đã lấy |

Notion lấy `account_label` từ `workspace_name`, nếu không có thì dùng `workspace_id`, cuối cùng là `"Notion"`. Google lấy nhãn từ `email` của UserInfo. Cách chuẩn bị các field nằm ở [Notion account_fields()](../services/integrations/notion_auth.py#L90) và [Google account_fields()](../services/integrations/gg_calendar_auth.py#L32).

`scopes` lưu lại quyền được cấp, không tự cấp quyền mới. Code kiểm tra có đủ quyền danh sách lịch và sự kiện trước khi hoàn tất kết nối Google. Quyền thực tế trên từng lịch vẫn do Google quyết định theo token và quyền của tài khoản.

### 3.3. `settings` của Google Calendar

Đây là object **nhúng trong connection**, không phải một collection riêng và cũng không phải `chat_plugin_settings` cũ.

| Field con | Kiểu | Được ghi khi nào? | Dùng làm gì? |
| --- | --- | --- | --- |
| `calendars` | array[object] | GET danh sách lịch thành công | Cache metadata các lịch trả về từ Google để UI hiển thị và API đối chiếu lựa chọn |
| `calendar_ids` | array[string] | User lưu cài đặt | Các lịch mặc định để đọc sự kiện |
| `write_calendar_id` | string | User lưu cài đặt | Lịch mặc định để tạo sự kiện |
| `time_zone` | string | User lưu cài đặt | Múi giờ IANA, ví dụ `Asia/Ho_Chi_Minh` |

Mỗi object trong `calendars` được giữ từ phản hồi provider; code dùng `id` để kiểm tra lựa chọn. Không có schema DB cố định bắt buộc mọi object phải có cùng toàn bộ metadata. UI có thể dùng thêm tên lịch và thông tin quyền mà provider trả về.

```json
{
  "settings": {
    "calendars": [
      {"id": "an@example.com", "summary": "Cá nhân"},
      {"id": "work-calendar-id", "summary": "Công việc"}
    ],
    "calendar_ids": ["an@example.com", "work-calendar-id"],
    "write_calendar_id": "work-calendar-id",
    "time_zone": "Asia/Ho_Chi_Minh"
  }
}
```

Luồng ghi tại [api/plugins.py: calendars()/save_calendar_settings()](../api/plugins.py#L100): lấy lịch bằng token của user, lưu `settings.calendars`, rồi chỉ cho lưu lựa chọn thuộc danh sách đã lấy và múi giờ hợp lệ. Lệnh cập nhật kèm `_id` + `connection_version` để không ghi cài đặt vào phiên kết nối đã thay đổi.

Luồng đọc tại [agent_tools/google_calendar.py](../agent_tools/google_calendar.py#L15): dùng settings làm giá trị mặc định. Tham số lịch/múi giờ được truyền rõ vào tool có thể thay thế mặc định; `calendar_ids` không phải danh sách phân quyền bắt buộc cho mọi lời gọi tool. Nếu chưa chọn lịch, helper có thể dùng `primary`; múi giờ phải được cung cấp hoặc đã có trong settings.

Khi OAuth lại trong lúc connection cũ còn tồn tại:

- Cùng Google `sub`: giữ settings cũ; có thể dùng refresh token cũ nếu Google không trả refresh token mới.
- Google `sub` khác: gán `settings={}` và không dùng refresh token của tài khoản trước.
- Nếu đã Disconnect thì document cũ đã mất; lần Connect tiếp theo bắt đầu với connection/settings mới.

### 3.4. Dữ liệu được mã hóa và cách refresh cập nhật DB

Giá trị trước khi mã hóa có cấu trúc:

```json
{
  "access_token": "ACCESS_TOKEN_MINH_HOA",
  "refresh_token": "REFRESH_TOKEN_MINH_HOA"
}
```

`refresh_token` có thể là `null` nếu không có token mới hoặc cũ để giữ lại. `seal()` JSON hóa object, mã hóa bằng Fernet với khóa `PLUGIN_ENCRYPTION_KEY`, rồi lưu chuỗi vào `encrypted_credentials`. Khóa nằm trong cấu hình server, không nằm trong document connection. `open_secret()` thực hiện chiều ngược lại. Không lưu hai token thành field plaintext độc lập.

Khi access token còn hạn hơn 30 giây, code dùng lại. Nếu `token_expires_at=null`, code không tự refresh theo thời gian vì không có hạn được cung cấp.

Khi cần refresh, `credentials.access_token()`:

1. Claim khóa bằng bộ lọc `_id`, `connection_version`, `status`, `encrypted_credentials` và điều kiện lease trống/hết hạn.
2. Ghi `refresh_lease` và `lease_until=now()+45 giây` trên chính connection.
3. Gọi token endpoint bằng refresh token đã giải mã.
4. Ghi lại `encrypted_credentials` và `token_expires_at`; giữ refresh token cũ nếu phản hồi refresh không có token mới.
5. Gỡ các field lease trong quá trình hoàn tất/finally. Nếu gặp `GrantExpired`, chuyển `status` sang `reconnect`.

Refresh bình thường **không đổi `connection_version`** và không tạo thêm connection. Nếu tiến trình chết để lại lease, lần refresh khác có thể claim sau khi lease hết hạn; `lease_until` không làm Mongo xóa connection.

## 4. `plugin_oauth_clients`: đăng ký OAuth client của ứng dụng

Collection này hiện chỉ được ghi bởi [notion_auth.client()](../services/integrations/notion_auth.py#L33).

| Field | Kiểu | Ý nghĩa |
| --- | --- | --- |
| `_id` | `ObjectId` | ID document để state/connection Notion tham chiếu |
| `issuer` | string | Máy chủ cấp quyền của Notion; thuộc bộ lọc upsert |
| `redirect_uri` | string | Callback URL đăng ký với Notion; thuộc bộ lọc upsert |
| `client_id` | string | ID ứng dụng do Notion cấp qua Dynamic Client Registration (DCR) |
| `authorize` | string | Authorization endpoint |
| `token` | string | Token endpoint; là URL, không phải access token |
| `revoke` | string hoặc `null` | Endpoint thu hồi token nếu metadata có cung cấp |

Unique index là `(issuer, redirect_uri)`. Cùng cấu hình đó, An và Bình tái sử dụng một OAuth client. Collection này không chứa token tài khoản của An/Bình, không có `user_id`, và code hiện tại không lưu `client_secret` Notion vì đăng ký theo `token_endpoint_auth_method="none"`.

Google dùng OAuth client bạn tạo trên Google Cloud. [gg_calendar_auth.client()](../services/integrations/gg_calendar_auth.py#L28) dựng dict từ `GOOGLE_CALENDAR_CLIENT_ID`, `GOOGLE_CALENDAR_CLIENT_SECRET`, `GOOGLE_CALENDAR_REDIRECT_URI` cùng các endpoint cố định; không insert vào Mongo. Do đó **có connection Google nhưng không có OAuth client Google trong collection này là hành vi dự kiến**.

```mermaid
flowchart TD
    A["Bắt đầu Connect"] --> B{"Plugin nào?"}
    B -->|Notion| C["Tìm plugin_oauth_clients theo issuer + redirect_uri"]
    C --> D{"Đã có?"}
    D -->|Có| E["Dùng lại OAuth client đã lưu"]
    D -->|Chưa| F["Đọc metadata và đăng ký DCR với Notion"]
    F --> G["Lưu plugin_oauth_clients"]
    G --> E
    B -->|Google Calendar| H["Đọc client ID/secret/callback từ biến môi trường"]
    E --> I["Tạo plugin_oauth_states cho user + plugin"]
    H --> I
    I --> J["Chuyển trình duyệt sang trang cấp quyền"]
```

Disconnect và xóa user không xóa `plugin_oauth_clients`, vì đây là cấu hình dùng chung của ứng dụng.

## 5. `plugin_oauth_states`: dữ liệu tạm của từng lần OAuth

| Field | Kiểu | Ý nghĩa |
| --- | --- | --- |
| `_id` | string, 64 ký tự hex | SHA-256 của OAuth `state`; không phải ObjectId |
| `user_id` | `ObjectId` | User Tit bắt đầu kết nối |
| `plugin_id` | string | Plugin của lượt kết nối |
| `verifier` | string | PKCE verifier đã được Fernet mã hóa |
| `expires_at` | BSON Date | Lúc tạo + 10 phút |
| `client` | `ObjectId`, chỉ có ở Notion | OAuth client DCR được dùng lúc bắt đầu |

Nguồn: [oauth_state()/consume_state()](../services/integrations/plugin_credentials.py#L46).

`oauth_state()` sinh `state` và PKCE verifier. State gốc và challenge được dùng trong luồng trình duyệt; DB lưu hash state và verifier đã mã hóa. Challenge không được lưu thành field riêng. Document mới cũng không có field `created_at` do hàm này ghi.

`consume_state()` tìm đúng **hash state + user_id + plugin_id + chưa hết hạn**, rồi `find_one_and_delete()` trong một thao tác. Trả về context cùng verifier đã giải mã để đổi authorization code lấy token.

Đây là dữ liệu dùng một lần: `oauth_state()` tạo trước khi rời Tit; `consume_state()` lấy và xóa khi callback quay về. Chúng không phải hai hàm làm cùng một việc.

```mermaid
sequenceDiagram
    actor U as User
    participant T as Tit API / OAuth service
    participant S as plugin_oauth_states
    participant P as Notion / Google
    participant C as plugin_connections
    U->>T: Bấm Connect
    T->>S: Insert state hash, user, plugin, encrypted verifier, expires_at
    T-->>U: URL cấp quyền kèm state + PKCE challenge
    U->>P: Đăng nhập và cấp quyền
    P-->>U: Redirect tới callback của Tit
    U->>T: Callback với state và code
    T->>S: find_one_and_delete đúng user/plugin/hash, còn hạn
    S-->>T: Context + encrypted verifier
    T->>P: Đổi code với verifier đã giải mã
    P-->>T: Tokens
    T->>C: Upsert connection, credentials mã hóa, version mới
    T-->>U: Redirect về giao diện Tit
```

Trong `finish()`, state được consume **trước bước kiểm tra code/issuer và trước request đổi token**. Vì vậy state đã mất không đồng nghĩa connection chắc chắn thành công: một lỗi sau bước consume vẫn có thể làm OAuth thất bại, và user cần bắt đầu lượt Connect mới.

Nếu user đóng cửa sổ cấp quyền, state còn lại tới khi TTL dọn sau hạn 10 phút. Disconnect cũng xóa các state của đúng user + plugin. Collection trống sau khi kết nối xong là bình thường.

## 6. `plugin_actions`: bản nháp, form duyệt và kết quả

### 6.1. Khi nào có document mới?

| Hoạt động | Có tạo action không? | Code |
| --- | --- | --- |
| Connect / callback OAuth | Không | `plugin_auth.begin()/finish()` dùng state và connection |
| Tìm/đọc Notion hoặc đọc Calendar thành công trực tiếp | Không | `_read_requests()` trả dữ liệu trực tiếp |
| Chuẩn bị tạo trang, nối nội dung Notion hoặc tạo sự kiện Calendar | Có, `kind="write"`, `status="pending"` | [draft()](../services/integrations/plugin_actions.py#L191) |
| Provider trả `input_required` trong lúc đọc | Có, `kind="read"`, `status="awaiting_google"` | [_read_requests()](../services/integrations/plugin_actions.py#L154) |
| Đọc tiếp sau approval và lại cần một approval khác | Có thể tạo action tiếp theo | `decide()` và `_read_requests()` |

Action là dữ liệu phục vụ xác nhận/tiếp tục xử lý, không phải lịch sử đầy đủ của mọi request MCP và không phải một bản sao toàn bộ Notion/Google Calendar.

### 6.2. Trường nền của action

| Field | Kiểu | Ý nghĩa |
| --- | --- | --- |
| `_id` | `ObjectId` | ID action; API trả dạng string cho UI |
| `user_id` | `ObjectId` | User Tit sở hữu yêu cầu, cũng là người được duyệt |
| `plugin_id` | string | Nhà cung cấp thực hiện tool |
| `thread_id` | string | Chat liên quan; có thể là `""` với thao tác ở màn Plugins ngoài chat |
| `project_id` | `ObjectId` hoặc `null` | Project chứa chat, nếu có |
| `connection_id` | `ObjectId` | `_id` của connection lúc tạo action |
| `connection_version` | string | Phiên bản connection lúc tạo action |
| `tool_name` | string | Tên tool remote; ví dụ `create_event`, `notion-create-pages` |
| `arguments` | object | Payload đã được kiểm tra, sẽ gửi tới MCP khi duyệt |
| `arguments_hash` | string | SHA-256 của JSON chuẩn hóa `arguments`, dùng đối chiếu trước khi chạy |
| `schema_hash` | string | SHA-256 của input schema tool tại lúc chuẩn bị; đối chiếu schema lấy lại lúc duyệt |
| `preview` | object | Nội dung hiển thị cho user kiểm tra |
| `kind` | string | `write` hoặc `read`; bản nháp Notion cũ có thể thiếu field này |
| `status` | string | Trạng thái xử lý trong sơ đồ bên dưới |
| `created_at` | BSON Date | Thời điểm tạo action |
| `expires_at` | BSON Date | `min(created_at + 24 giờ, hạn chat tạm nếu có)` |

Nguồn: [_record()](../services/integrations/plugin_actions.py#L129), [fingerprint()](../plugins/results.py#L6). Hai hash là phép đối chiếu dữ liệu, không phải mã hóa; action không lưu toàn bộ input schema tool trong một field `schema` riêng.

`connection_id` và `connection_version` có hai vai trò khác nhau: OAuth lại khi document còn tồn tại thường giữ `_id` nhưng đổi version; Disconnect rồi Connect tạo document mới nên đổi cả ID. Action giữ bản chụp cũ và không tự chuyển sang tài khoản/kết nối mới.

### 6.3. Các trường được bổ sung theo nhánh xử lý

| Field | Kiểu | Khi nào có và để làm gì? |
| --- | --- | --- |
| `approval` | object | Provider yêu cầu nhập/duyệt; gồm `message:string`, `schema:object` là JSON Schema của câu trả lời |
| `encrypted_request_state` | string | Fernet mã hóa `requestState` do provider trả; dùng khi gửi câu trả lời form |
| `read_context` | object | Đọc đang dở; giữ `requests:array[object]` và `records:array[object]` |
| `tool_result` | string | Chuỗi JSON kết quả đọc đã hoàn tất sau approval, để tiếp tục agent hoặc trả danh sách lịch cho UI |
| `result` | string hoặc `null` | URL đích khi ghi thành công, hoặc thông báo lỗi/hủy/cần kiểm tra |
| `continuation` | object | Dữ liệu nối kết action đọc với lượt gọi tool đang chờ trong graph |

`read_context.requests` giữ các yêu cầu còn phải làm, gồm cả yêu cầu đang chờ provider duyệt. `read_context.records` giữ các kết quả đã nhận, mỗi phần tử có `request` và `result`. Với Calendar, dữ liệu có thể gồm nhiều lịch và nhiều trang của từng lịch; không phải nhiều trang Notion.

`continuation` do [bind_continuation()](../services/integrations/plugin_actions.py#L292) ghi:

```json
{
  "continuation": {
    "message_id": "tool-message-id",
    "tool_call_id": "model-tool-call-id",
    "model": "model-id",
    "resumed": false
  }
}
```

[resume_plugin_action()](../api/chat.py#L609) lấy kết quả đọc đã hoàn tất, kiểm tra đúng user/quyền chat/connection và đúng ToolMessage sau tin nhắn user gần nhất, rồi claim `continuation.resumed: false → true` trước khi tiếp tục agent. Nếu chat đã chuyển sang lượt khác thì từ chối ghép kết quả cũ.

ToolMessage nằm trong trạng thái LangGraph; [agent.py](../agent.py#L349) dùng `MongoDBSaver` với DB từ `MONGODB_CHECKPOINT_DB`. Đây là bộ nhớ chung của agent, không phải collection plugin mới. `continuation` chỉ lưu tham chiếu cần thiết, không nhân bản toàn bộ graph vào `plugin_actions`.

### 6.4. Vòng đời trạng thái

```mermaid
stateDiagram-v2
    [*] --> pending: Chuẩn bị thao tác ghi
    [*] --> awaiting_google: Đọc cần form provider
    pending --> cancelled: User hủy hoặc Disconnect
    pending --> running: User duyệt và claim thành công
    awaiting_google --> running: User chọn câu trả lời hợp lệ và claim
    awaiting_google --> cancelled: Disconnect
    running --> awaiting_google: Provider yêu cầu thêm form
    running --> completed: Có kết quả thành công
    running --> error: Provider trả lỗi
    running --> cancelled: Nhánh từ chối hoặc chuyển sang action duyệt tiếp
    running --> needs_review: Exception sau khi đã claim
```

Tên `awaiting_google` hiện được giữ trong dữ liệu/API. Nó có nghĩa đang chờ form approval của provider, **khác với OAuth Connect** và vẫn dùng chung collection với Notion.

[decide()](../services/integrations/plugin_actions.py#L208) chỉ claim một action còn hạn, đang `pending` hoặc `awaiting_google`, sang `running` bằng cập nhật có điều kiện. Hai lần bấm duyệt cùng action không cùng claim thành công. Cơ chế này không gộp hai action khác nhau có cùng nội dung và không phải bảo đảm tuyệt đối provider chỉ thực thi một lần khi mạng gặp lỗi.

Khi không xác nhận được kết quả sau claim, action chuyển `needs_review`; code không tự gửi lại thao tác ghi. Nếu tiến trình dừng đột ngột trước khi lưu outcome, document có thể còn `running` tới hạn TTL; action không có lease và không có worker tự chạy lại.

Khi đọc tiếp cần form khác, code tạo action kế tiếp, chép `continuation` sang đó và đánh dấu action trước `cancelled` kèm thông báo cần approval tiếp. Không có field khóa ngoại `next_action_id` được ghi.

**Hoàn thành hoặc hủy không xóa action ngay.** Các trạng thái vẫn lưu tới `expires_at`, trừ khi luồng xóa chat/user xóa sớm. Thời hạn không được kéo dài sau mỗi lần duyệt.

### 6.5. Ví dụ action tạo sự kiện

Ví dụ sau dùng cú pháp Mongo shell (`ObjectId`, `ISODate`) và lược bớt field để tập trung vào quan hệ:

```javascript
const actionMinhHoa = {
  _id: ObjectId("000000000000000000000301"),
  user_id: ObjectId("000000000000000000000001"),
  plugin_id: "google_calendar",
  thread_id: "shared-chat-01",
  project_id: ObjectId("000000000000000000000401"),
  connection_id: ObjectId("000000000000000000000101"),
  connection_version: "version-luc-tao-ban-nhap",
  kind: "write",
  tool_name: "create_event",
  arguments: {
    calendarId: "work-calendar-id",
    summary: "Học tiếng Anh",
    startTime: "2026-12-24T08:00:00",
    endTime: "2026-12-24T10:00:00",
    timeZone: "Asia/Ho_Chi_Minh",
    useDefaultReminders: true
  },
  status: "pending",
  created_at: ISODate("2026-12-23T03:00:00Z"),
  expires_at: ISODate("2026-12-24T03:00:00Z")
};
```

`arguments.startTime/endTime` là string nghiệp vụ gửi Google; `created_at/expires_at` là BSON Date dùng cho vòng đời document. Giờ sự kiện không quyết định TTL: sự kiện có thể diễn ra tuần sau, nhưng bản nháp chưa duyệt vẫn hết hạn sau tối đa 24 giờ.

### 6.6. Dữ liệu nào được trả ra giao diện?

`preview` hiện có `title:string` và `fields:array[object]`; mỗi phần tử có `label:string`, `value:string` để dựng một dòng thông tin, chẳng hạn lịch/thời gian hoặc trang/nội dung. Bản nháp Notion cũ có thể dùng `preview.workspace`, `preview.target`, `preview.title`, `preview.content` và chưa có `kind`. `public_action()` chuyển preview cũ sang dạng fields khi trả UI, mặc định kind thiếu là `write`; không ghi lại hàng loạt document cũ.

[public_action()](../services/integrations/plugin_actions.py#L99) chỉ trả `id`, `plugin`, `tool`, `kind`, `status`, `preview`, `result`, `approval`, `can_resume`. Không trả credentials, encrypted request state, arguments/hash hay nội dung read context qua API thẻ duyệt.

Trong DB, `arguments`, `preview`, `read_context`, `tool_result`, settings và metadata không được `seal()` mã hóa ở tầng ứng dụng này. Phần mã hóa của plugin gồm credentials, PKCE verifier và provider request state. Vì vậy action có thể chứa nội dung trang, mô tả sự kiện hoặc kết quả đọc phục vụ lượt duyệt; không nên hiểu mọi field trong collection đều đã được Fernet mã hóa.

## 7. `chat_plugin_settings`: dữ liệu cũ của enable theo chat

**Hiện không cần enable riêng từng chat.** [load_runtimes()](../services/integrations/plugin_actions.py#L75) lấy các connection `connected` của người gửi và provider đã đăng ký để đưa tool vào lượt chat.

Theo writer cũ `set_enabled()` trong bản Git `0113381ca48f5e41e190fe635f4549a5052cd829`, file `storage/plugins.py`, document có cấu trúc:

| Field cũ | Kiểu | Ý nghĩa trước đây |
| --- | --- | --- |
| `_id` | `ObjectId` | ID document |
| `user_id` | `ObjectId` | User bật plugin |
| `thread_id` | string | Chat được bật |
| `plugin_id` | string | Trước đây là `notion` |
| `enabled` | boolean | Cho phép dùng trong chat đó |
| `connection_id` | `ObjectId` | Connection được bật |
| `connection_version` | string | Phiên bản connection được bật |
| `updated_at` | BSON Date | Lần bật/cập nhật |
| `expires_at` | BSON Date, có thể thiếu | Hạn chat tạm nếu có |

Phần này mô tả **dữ liệu lịch sử**, không phải schema mà writer hiện tại tiếp tục tạo. Code hiện chỉ còn xóa setting cũ khi Disconnect đúng connection, xóa thread hoặc xóa user. Không backfill, không tự drop collection và không dùng setting cũ để quyết định tool.

Index TTL và unique index của collection cũ có thể vẫn tồn tại trong Atlas từ lần chạy phiên bản cũ. `ensure_indexes()` hiện không tạo lại và cũng không drop chúng. Vì thế dữ liệu cũ có `expires_at` vẫn có thể bị TTL cũ dọn nếu index đó còn.

## 8. Khóa, index và ràng buộc hiện tại

[storage/plugins.ensure_indexes()](../storage/plugins.py#L30) khai báo các index sau, ngoài unique `_id` mặc định của MongoDB:

| Collection | Key của index | Tùy chọn | Tác dụng |
| --- | --- | --- | --- |
| `plugin_connections` | `user_id:1, plugin_id:1` | `unique=True` | Mỗi user có tối đa một connection cho mỗi plugin |
| `plugin_oauth_clients` | `issuer:1, redirect_uri:1` | `unique=True` | Dùng lại cùng OAuth client Notion theo cấu hình |
| `plugin_oauth_states` | `expires_at:1` | `expireAfterSeconds=0` | Dọn state đã quá thời điểm `expires_at` |
| `plugin_actions` | `expires_at:1` | `expireAfterSeconds=0` | Dọn action đã quá thời điểm `expires_at` |
| `plugin_actions` | `user_id:1, thread_id:1, created_at:-1` | Không unique | Hỗ trợ danh sách action gần đây của user trong chat |

Các index này được gọi từ [storage/mongo_client.ensure_indexes()](../storage/mongo_client.py#L163). Những index ghi ở đây là khai báo trong source; trạng thái index thực tế trên Atlas cần kiểm tra ở tab Indexes. Nếu tạo index thất bại, hàm khởi tạo ngoài cùng ghi warning, nên không thể chỉ dựa vào việc app mở được để kết luận index đã tồn tại.

`expireAfterSeconds=0` nghĩa là dùng **mốc cụ thể trong `expires_at`**, không phải xóa ngay sau insert. Mongo dọn TTL bất đồng bộ; document có thể còn thấy một lúc sau khi hết hạn. Service vẫn lọc `expires_at > now()` khi consume state, duyệt action, tải action gần đây hoặc resume.

Không có TTL cho `token_expires_at` hay `lease_until`. Token hết hạn dẫn tới refresh; lease hết hạn cho phép claim lại khóa; cả hai không tự xóa connection.

Các ràng buộc còn lại do code kiểm tra: user hoạt động, quyền truy cập chat/Project, đúng chủ action, đúng connection ID/version, thời gian/lựa chọn lịch hợp lệ, schema tool và hash arguments. Đây không phải khóa ngoại hoặc check constraint do MongoDB tự thực thi.

## 9. Bảng vòng đời: sự kiện nào ghi/xóa gì?

| Sự kiện | Connections | OAuth clients | OAuth states | Actions | Chat settings cũ |
| --- | --- | --- | --- | --- | --- |
| Bắt đầu Connect | Chưa tạo mới ở bước này | Notion dùng lại hoặc đăng ký/lưu; Google đọc env | Insert một state | Không tạo | Không đổi |
| Callback OAuth | Thành công thì upsert, đổi version | Notion đọc client đã lưu | Consume và xóa trước khi đổi token | Không tạo | Không đổi |
| Refresh token | Ghi lease, credentials/hạn mới; có thể đổi status thành `reconnect` | Notion có thể đọc client | Không đổi | Không đổi | Không đổi |
| Tải/lưu cài đặt Calendar | Cập nhật `settings` | Không đổi | Không đổi | Chỉ tạo nếu lượt đọc cần form provider | Không đổi |
| Đọc tool bình thường | Đọc connection; có thể refresh | Có thể đọc để refresh | Không đổi | Không tạo nếu không cần approval | Không đổi |
| Chuẩn bị ghi | Đọc connection; có thể refresh | Có thể đọc để refresh | Không đổi | Insert draft `pending` | Không đổi |
| Duyệt / hủy | Kiểm tra connection; có thể refresh | Có thể đọc để refresh | Không đổi | Cập nhật trạng thái/kết quả; có thể tạo action duyệt tiếp | Không đổi |
| Disconnect | Xóa đúng user + plugin | Giữ lại | Xóa theo user + plugin | Hủy `pending`/`awaiting_google` đúng connection bị ngắt | Xóa đúng connection bị ngắt |
| Hết hạn TTL | Không xóa | Không xóa | Mongo dọn state hết hạn | Mongo dọn action hết hạn ở mọi trạng thái | Phụ thuộc index TTL cũ còn tồn tại hay không |
| Xóa chat qua service | Giữ lại | Giữ lại | Giữ lại | Xóa theo `thread_id` | Xóa theo `thread_id` |
| Xóa Project qua service | Giữ lại | Giữ lại | Giữ lại | Xóa theo các thread được liệt kê của Project | Xóa theo các thread đó |
| Xóa user qua service | Xóa của user | Giữ lại cấu hình ứng dụng | Xóa của user | Xóa của user | Xóa của user |

Nguồn dọn xóa: [disconnect()](../services/integrations/plugin_auth.py#L97), [clear_thread()](../storage/plugins.py#L25), [delete_conversation()](../storage/conversations.py#L296), [delete_project()](../storage/projects.py#L215), [delete_user()](../storage/users.py#L222).

Disconnect xóa dữ liệu kết nối cục bộ trước rồi mới thử revoke phía provider. Nếu revoke lỗi thì local connection vẫn đã bị xóa. Action `running` hoặc đã hoàn tất không bị Disconnect đổi trạng thái; action còn chờ chỉ bị hủy nếu khớp **user + plugin + connection_id** vừa ngắt. Khi connection không còn, các lần xử lý tiếp theo không vượt qua kiểm tra kết nối.

OAuth lại trực tiếp không tự hủy hàng loạt draft cũ; version mới khiến các draft mang version cũ không được thực hiện. Việc xóa theo service ở bảng trên là code gọi rõ ràng, không phải cascade do khóa ngoại. TTL xóa conversation cũng không tự kích hoạt `clear_thread()`; action chat tạm có hạn riêng được giới hạn ngay lúc tạo.

Xóa user trong code hiện tại là dọn document cục bộ, không phải gọi lần lượt `disconnect()` để revoke mọi token từ xa.

## 10. Ví dụ An và Bình dùng chung cuộc chat

Giả sử An và Bình đều là thành viên hợp lệ của Project P, cùng mở chat `shared-chat-01`. Mỗi người đã Connect cả Notion và Google Calendar.

| Document connection | `user_id` | `plugin_id` | Token / settings thuộc về ai? |
| --- | --- | --- | --- |
| N-A | An | `notion` | Workspace/token của An |
| G-A | An | `google_calendar` | Google của An; đọc Công việc, tạo vào Công việc; múi giờ Việt Nam |
| N-B | Bình | `notion` | Workspace/token của Bình |
| G-B | Bình | `google_calendar` | Google của Bình; đọc Cá nhân, tạo vào Cá nhân; múi giờ Paris |

Với cùng `issuer` và callback Notion, số lượng có thể là:

| Collection | Số document sau khi cả hai Connect xong, chưa tạo draft/form |
| --- | --- |
| `plugin_connections` | 4 |
| `plugin_oauth_clients` | 1 OAuth client Notion dùng chung |
| `plugin_oauth_states` | 0 vì các callback đã consume state |
| `plugin_actions` | 0 nếu chưa có draft hoặc lượt đọc cần duyệt |
| `chat_plugin_settings` | Không phát sinh document mới |

Khi **An** yêu cầu tạo sự kiện, action lưu `user_id=An`, `connection_id=G-A`, version của G-A và cùng `thread_id` của chat chung. Khi **Bình** yêu cầu tạo sự kiện, action dùng `user_id=Bình`, connection G-B và cài đặt của Bình.

Bình đoán hoặc nhìn thấy ID action của An vẫn không duyệt được: `decide()` tìm theo `_id + user_id + plugin_id`, rồi kiểm tra quyền chat và connection. Việc là thành viên cùng Project không biến token/settings/action cá nhân thành tài sản chung. Nếu Bình chưa Connect thì lượt chat của Bình không có tool plugin tương ứng chỉ vì An đã Connect.

Kết quả mà agent đã gửi thành tin nhắn trong chat Project vẫn tuân theo cơ chế chia sẻ chat của ứng dụng. Không nên nhầm quyền xem câu trả lời trong chat với quyền truy cập token hoặc duyệt action của người khác.

## 11. Đọc dữ liệu trên Atlas và giải thích collection trống

| Quan sát | Giải thích theo code |
| --- | --- |
| Connection có cả Notion và Google, OAuth clients chỉ có Notion | Google client lấy từ env; Notion client DCR được cache Mongo |
| OAuth states trống sau khi đăng nhập xong | Callback đã lấy và xóa state |
| OAuth states tự mất dù không quay lại callback | State hết hạn và TTL dọn, hoặc Disconnect/xóa user đã xóa |
| Actions trống sau khi chỉ Connect hoặc đọc thành công | Những thao tác này không nhất thiết tạo action |
| Action đã completed vẫn còn | Hoàn thành không xóa ngay; chờ TTL hoặc luồng dọn chat/user |
| Action cũ biến mất sau một ngày | Hạn tối đa 24 giờ từ lúc tạo, không phải từ lúc hoàn thành |
| Connection còn dù token đã hết hạn | Không có TTL token; code sẽ thử refresh khi cần dùng |
| Có collection chat settings cũ nhưng app không cần enable | Dữ liệu/index cũ còn; luồng hiện tại không đọc chúng để bật tool |

Nếu một draft **vừa được lưu thành công** nhưng ngay lúc đó không có action, không thể giải thích bằng việc `completed` tự xóa: cần đối chiếu đúng DB, filter Atlas và luồng tạo draft. Tài liệu này xác minh source code, không khẳng định đã trực tiếp kiểm tra dữ liệu hay index trong Atlas của một môi trường đang chạy.

Các truy vấn sau chỉ đọc, dùng trong Mongo shell của đúng DB ứng dụng. ID user là giá trị minh họa cần thay bằng ID thật của user Tit; phần projection connection không lấy credentials:

```javascript
// Connection của An, chỉ xem thông tin định danh/trạng thái.
db.plugin_connections.find(
  {user_id: ObjectId("000000000000000000000001")},
  {user_id: 1, plugin_id: 1, account_label: 1, status: 1, connection_version: 1}
);

// Metadata đăng ký ứng dụng OAuth Notion.
db.plugin_oauth_clients.find({}, {issuer: 1, redirect_uri: 1, client_id: 1});

// State đang tồn tại, không lấy encrypted verifier.
db.plugin_oauth_states.find(
  {user_id: ObjectId("000000000000000000000001")},
  {user_id: 1, plugin_id: 1, expires_at: 1, client: 1}
);

// Action gần đây của An trong một chat.
db.plugin_actions.find(
  {user_id: ObjectId("000000000000000000000001"), thread_id: "shared-chat-01"},
  {plugin_id: 1, tool_name: 1, kind: 1, status: 1, connection_id: 1, created_at: 1, expires_at: 1}
).sort({created_at: -1});

// Xem index thực tế, gồm cả index cũ còn lưu trong Atlas.
db.plugin_connections.getIndexes();
db.plugin_oauth_clients.getIndexes();
db.plugin_oauth_states.getIndexes();
db.plugin_actions.getIndexes();
```

## 12. Bản đồ code và phạm vi kiểm chứng

| Nhóm | File và hàm cần đọc |
| --- | --- |
| DB, khóa user/provider và index | [storage/mongo_client.py](../storage/mongo_client.py): `get_db()`, `get_collection()`, `ensure_indexes()`; [storage/plugins.py](../storage/plugins.py): `user_key()`, `connection()`, `connected()`, `clear_thread()`, `ensure_indexes()` |
| OAuth và ghi connection | [plugin_auth.py](../services/integrations/plugin_auth.py): `begin()`, `finish()`, `access_token()`, `disconnect()` |
| Mã hóa/state/refresh | [plugin_credentials.py](../services/integrations/plugin_credentials.py): `seal()`, `open_secret()`, `token_fields()`, `oauth_state()`, `consume_state()`, `access_token()` |
| Client/account theo provider | [notion_auth.py](../services/integrations/notion_auth.py): `client()`, `account_fields()`, `revoke()`; [gg_calendar_auth.py](../services/integrations/gg_calendar_auth.py): các hàm tương ứng |
| Action và kiểm tra quyền | [plugin_actions.py](../services/integrations/plugin_actions.py): `check_chat()`, `checked_connection()`, `_record()`, `_read_requests()`, `draft()`, `decide()`, `bind_continuation()` |
| API settings/duyệt/resume | [api/plugins.py](../api/plugins.py): `calendars()`, `save_calendar_settings()`, `decide()`; [api/chat.py](../api/chat.py#L609): `resume_plugin_action()` |
| Dựng payload và preview | [plugins/notion.py](../plugins/notion.py), [plugins/google_calendar.py](../plugins/google_calendar.py), [agent_tools/google_calendar.py](../agent_tools/google_calendar.py) |
| Xóa dữ liệu theo tài khoản/chat/Project | [storage/users.py](../storage/users.py#L222), [storage/conversations.py](../storage/conversations.py#L296), [storage/projects.py](../storage/projects.py#L215) |

Các test hiện có làm căn cứ đối chiếu hành vi: [test_plugin_auth.py](../tests/test_plugin_auth.py) kiểm tra ràng buộc state, hai user/hai provider, reconnect và Disconnect đúng connection; [test_plugins.py](../tests/test_plugins.py) kiểm tra draft, quyền và dữ liệu Notion cũ; [test_google_calendar.py](../tests/test_google_calendar.py) kiểm tra settings, approval đọc/ghi, nhiều lịch và hai user trong cùng chat.

Tài liệu chỉ bổ sung giải thích; không thêm field, index, collection, migration hay backfill. Phần legacy được phân biệt rõ với writer hiện hành. Dữ liệu và index thực tế trên Atlas, lịch thực tế của Google và workspace thực tế của Notion chưa được kiểm tra trực tiếp khi soạn tài liệu.
