# Thông báo lời mời Project qua Socket.IO

> Trạng thái tài liệu: mục 1–9 mô tả code hiện có. **Mục 10 là kế hoạch mở rộng
> thông báo lưu DB, chưa triển khai và chưa chạy migration.** Việc lưu kế hoạch
> không đồng nghĩa đã duyệt sửa code. Các link dòng ở phần hiện có được đối chiếu
> lại khi cập nhật kế hoạch ngày 2026-12-10.

## 1. Mục đích và phạm vi

Backend phát event ngay sau thao tác thay đổi Project/lời mời thành công. FE nhận
event rồi đọc trạng thái hiện tại qua API. Không còn quét MongoDB mỗi hai giây,
hash trạng thái Project hoặc polling API dự phòng mỗi mười giây.

Chuông trên topbar chỉ hiển thị **lời mời đang chờ, còn hạn**. Badge là số lời mời
chờ; mở panel không đánh dấu đã đọc, không làm giảm số đếm. Không có toast tự động,
lịch sử thông báo hoặc bảng lưu event. Email, link mời và SSE streaming câu trả lời
chat tiếp tục dùng luồng riêng hiện có.

Phạm vi vận hành: **một tiến trình backend / một worker**. Một tiến trình vẫn phục
vụ nhiều user và nhiều kết nối async. Chưa có Redis hoặc chuyển event giữa các
tiến trình.

## 2. Các module và hàm chính

| File | Trách nhiệm |
| --- | --- |
| [services/notifications/realtime.py](../services/notifications/realtime.py) | `RealtimeHub`, `Connection`, `_identity()`: xác thực cookie, room theo user, gửi event, thu hồi kết nối và hẹn hết phiên |
| [services/notifications/project_events.py](../services/notifications/project_events.py) | `publish_project_change()`, `snapshot_project_audience()`, `snapshot_user_audiences()`: phát tín hiệu sau thao tác, chụp người nhận trước xóa |
| [storage/projects.py](../storage/projects.py) | `project_event_audience()`, `user_project_event_audiences()`, `get_invitation_for_user()`; tái sử dụng CRUD và vòng đời lời mời hiện có |
| [api/projects.py](../api/projects.py) | Gọi publisher sau khi tạo/sửa/xóa Project, mời/phản hồi/thu hồi và đổi quyền thành viên |
| [api/auth.py](../api/auth.py) | `auth_signout()`: thu hồi kết nối của session đã logout |
| [api/admin.py](../api/admin.py) | `admin_set_user_status()`, `admin_delete_user()`: ngắt socket tài khoản bị khóa và đồng bộ dữ liệu bị ảnh hưởng bởi xóa user |
| [app.py](../app.py) | Mount `socketio.ASGIApp` cùng FastAPI; `shutdown_realtime()` dọn runtime |
| [api/pages.py](../api/pages.py) | `home()`: truyền đường dẫn Socket.IO xuống template |
| [static/js/notifications.js](../static/js/notifications.js) | `ProjectNotifications`: tải/render danh sách, badge, lỗi/thử lại, deadline hết hạn và chống response cũ |
| [static/js/chat.js](../static/js/chat.js) | `syncProjectEvents()`, `stopProjectEvents()`, `loadProjects()`, `queueProjectRefresh()`, `respondProjectInvite()`: kết nối socket, auth và đồng bộ workspace |
| [templates/index.html](../templates/index.html) | Chuông, panel và thứ tự nạp Socket.IO client/module FE |
| [static/css/components.css](../static/css/components.css) | Giao diện chuông, panel và layout mobile |
| [locales/vi/LC_MESSAGES/messages.po](../locales/vi/LC_MESSAGES/messages.po) | Bản dịch nhãn, số lời mời, trạng thái tải và lỗi |

### 2.1. Bắt đầu đọc code: A mời B → chuông của B cập nhật

Đọc theo thứ tự dưới đây. Các link có hậu tố `#L...` trỏ tới dòng code cụ thể,
tương đối từ tài liệu này. Số dòng đã đối chiếu với code ngày 2026-12-10; khi thêm
hoặc xóa code phía trên, cần cập nhật lại số dòng cùng tài liệu.

| Thứ tự | Điểm đọc cụ thể | Cần hiểu điều gì? |
| --- | --- | --- |
| 1 | [api/projects.py:275 — invite_member()](../api/projects.py#L275) | Điểm nhận HTTP request khi A bấm Mời. Theo dõi kiểm tra tài khoản, ghi DB, phát event rồi gửi email. |
| 2 | [storage/projects.py:274 — invite_project_member()](../storage/projects.py#L274) | Kiểm tra quyền owner, tìm B, tạo/cập nhật bản ghi lời mời. Đây là nơi lưu dữ liệu bền vững. |
| 3 | [api/projects.py:290 — gọi publish_project_change()](../api/projects.py#L290) | Backend chủ động phát tín hiệu ngay sau khi lưu thành công, trước bước gửi email; không chờ vòng quét DB. |
| 4 | [services/notifications/project_events.py:25 — publish_project_change()](../services/notifications/project_events.py#L25) | Chọn loại event và người nhận; [dòng 38](../services/notifications/project_events.py#L38) gửi `project_invitation_changed` cho người có lời mời bị ảnh hưởng. |
| 5 | [storage/projects.py:417 — project_event_audience()](../storage/projects.py#L417) | Phân biệt owner/thành viên accepted với invitees. Hàm được gọi khi cần phát event hoặc chụp snapshot trước xóa, không chạy định kỳ. |
| 6 | [services/notifications/realtime.py:65 — RealtimeHub.connect()](../services/notifications/realtime.py#L65), rồi [dòng 139 — emit_to_users()](../services/notifications/realtime.py#L139) | B đã được xác thực và đưa vào room `user:B` khi kết nối. Khi gửi event, backend kiểm tra lại session rồi gửi tới room đó, bao gồm các tab hợp lệ của B. |
| 7 | [static/js/chat.js:893 — syncProjectEvents()](../static/js/chat.js#L893), đặc biệt [listener tại dòng 909](../static/js/chat.js#L909) | FE đăng ký nhận `project_invitation_changed`; khi nhận tín hiệu thì gọi `projectNotifications.load()`. |
| 8 | [static/js/notifications.js:53 — ProjectNotifications.load()](../static/js/notifications.js#L53) | FE gọi `GET /api/projects/invitations` để lấy danh sách hiện tại. Event không chứa toàn bộ lời mời. |
| 9 | [api/projects.py:118 — invitations()](../api/projects.py#L118), rồi [storage/projects.py:340 — list_pending_invitations()](../storage/projects.py#L340) | Backend lấy lời mời còn hạn của đúng tài khoản B và trả kết quả cho FE. |
| 10 | [static/js/notifications.js:102 — ProjectNotifications.render()](../static/js/notifications.js#L102) | Dựng danh sách, tính số badge và hẹn cập nhật UI khi lời mời hết hạn. |

Chuỗi cần giữ khi đọc:

```text
invite_member → invite_project_member → publish_project_change
→ emit_to_users → listener trên FE → load → API invitations → render
```

### 2.2. Đọc tiếp: phản hồi, offline, logout và kiểm thử

| Tình huống | Link tới code |
| --- | --- |
| B bấm Accept/Decline | [static/js/chat.js:1370 — respondProjectInvite()](../static/js/chat.js#L1370) |
| Gom yêu cầu cập nhật workspace | [static/js/chat.js:924 — queueProjectRefresh()](../static/js/chat.js#L924) |
| Đổi tài khoản, bỏ dữ liệu và response cũ | [static/js/notifications.js:36 — setUser()](../static/js/notifications.js#L36), tiếp theo `load()` và `generation` trong `render()` |
| Hết phiên và ngắt socket | [services/notifications/realtime.py:109 — expire()](../services/notifications/realtime.py#L109) |
| Logout một session | [api/auth.py:199 — auth_signout()](../api/auth.py#L199), rồi [services/notifications/realtime.py:129 — revoke_session()](../services/notifications/realtime.py#L129) |
| Admin khóa/xóa tài khoản | [api/admin.py:83 — admin_set_user_status()](../api/admin.py#L83), [dòng 104 — admin_delete_user()](../api/admin.py#L104) |
| Gắn Socket.IO vào FastAPI và dọn khi tắt | [app.py:111 — mount](../app.py#L111), [dòng 134 — shutdown_realtime()](../app.py#L134) |
| Ví dụ thực thi A mời B với hai tab của B | [tests/test_realtime.py:139 — test_invite_and_accept_reach_owner_and_two_recipient_tabs()](../tests/test_realtime.py#L139) |
| B offline rồi đọc lại lời mời đã lưu | [tests/test_realtime.py:162 — test_reconnect_can_fetch_invitation_created_while_offline()](../tests/test_realtime.py#L162) |
| Hết phiên mà không polling DB | [tests/test_realtime.py:74 — test_expiry_deadline_disconnects_without_database_polling()](../tests/test_realtime.py#L74) |

## 3. Luồng xử lý

### B online khi A mời

```mermaid
sequenceDiagram
    participant A as FE của A (owner)
    participant API as API Project
    participant DB as MongoDB
    participant RT as Socket.IO
    participant B as Các tab của B
    B->>RT: Kết nối với session cookie
    RT->>DB: Kiểm tra session và user
    RT->>RT: Gán kết nối vào room user:B
    A->>API: POST /api/projects/{id}/members
    API->>DB: Kiểm tra quyền và lưu lời mời
    DB-->>API: Lưu thành công
    API->>RT: publish_project_change(reason=invited)
    RT-->>B: project_invitation_changed
    B->>API: GET /api/projects/invitations
    API->>DB: Lấy lời mời còn hạn của B
    API-->>B: Danh sách hiện tại
    B->>B: Cập nhật badge và panel
    Note over API: Gửi email sau bước phát event
```

`invite_member()` chỉ phát event sau `invite_project_member()` thành công. Gửi
email thất bại không xóa lời mời hoặc vô hiệu link vừa tạo. Event thông báo lỗi
kết nối không biến một thay đổi DB đã thành công thành lỗi tạo lời mời.

### B offline hoặc rớt mạng

Event không được lưu để phát lại. Lời mời vẫn tồn tại trong MongoDB. Khi mở app,
đăng nhập, socket kết nối lại, quay lại tab bị ẩn hoặc mở panel, FE lấy lại dữ liệu
qua API. Handler `connect` gọi `queueProjectRefresh(true)`, giúp đồng bộ cả thay
đổi phát sinh giữa lần tải trang đầu tiên và lúc thiết lập xong kết nối.

Tab bị ẩn vẫn giữ socket; `pagehide` đóng socket và `pageshow` thiết lập lại.
Không có interval tải lời mời hoặc tải Project định kỳ. Socket.IO tự thực hiện
heartbeat/reconnect ở tầng kết nối. HTTP long-polling của Engine.IO (khi khởi tạo
hoặc chưa upgrade được WebSocket) không phải thao tác quét DB tìm lời mời.

### Người nhận phản hồi và nhiều tab

`respondProjectInvite()` gọi API Accept/Decline bằng ID. Link email tiếp tục gọi
`respond_invitation_link()` với token. Cả hai đường đều phát tín hiệu sau khi cập
nhật nguyên tử thành công. B chấp nhận ở một tab thì các tab của B tải lại lời mời;
workspace của B và danh sách thành viên bên A cũng được đồng bộ.

`queueProjectRefresh()` giữ hàng đợi refresh Project. `refreshProjectMembersWhenSafe()`
tránh render đè modal thành viên khi owner đang đổi role hoặc xác nhận xóa.

## 4. Room, event và người nhận

Room `user:{user_id}` chứa các **kết nối** đã được backend xác thực là cùng một tài
khoản. Hai tab của B có hai socket ID khác nhau nhưng cùng room `user:B`.
Không tạo room theo từng lời mời; không dùng room cuộc chat để gửi thông báo riêng.

Trước khi gửi tới room user, `emit_to_users()` kiểm tra lại session của các kết
nối hiện có, loại kết nối không hợp lệ rồi emit. Không có bước kiểm tra DB định kỳ.

| Event | Người nhận và xử lý |
| --- | --- |
| `projects_changed` | Owner và thành viên accepted liên quan; FE refresh Project, hội thoại và modal thành viên khi phù hợp |
| `project_invitation_changed` | User có lời mời vừa thay đổi; hoặc invitees khi Project đổi thông tin/xóa; FE tải lại lời mời |
| `session_expired` | Kết nối có session hết hạn/thu hồi; FE kiểm tra lại tài khoản, xóa trạng thái cũ và đóng socket |

Hai event Project có payload thực tế:

```json
{
  "project_id": "<project-id>",
  "reason": "invited",
  "members_changed": true
}
```

Các reason hiện dùng: `created`, `updated`, `deleted`, `invited`,
`invitation_responded`, `role_changed`, `member_removed`, `user_deleted`.
Không gửi token hoặc email trong event. Event chỉ là tín hiệu; quyền và dữ liệu
trả về vẫn được quyết định tại API.

Một thao tác có thể cần báo nhiều room và nhiều phần giao diện. “Gửi một lần” là
không phát lặp theo thời gian; không phải cam kết mỗi user luôn nhận đúng một gói.
Badge được tính lại từ danh sách, không cộng thêm theo số event. Gửi lại lời mời
dùng lại bản ghi membership hiện có và không tạo mục trùng trên FE.

Thu hồi thành viên/xóa Project dùng snapshot trước xóa để thông báo được cả user
vừa mất quyền. Xóa tài khoản chụp audience của các Project liên quan trước cascade;
nếu cleanup thất bại giữa chừng vẫn gửi hint để các user đọc lại trạng thái thực.

## 5. Phân quyền và phiên đăng nhập

- Chỉ session cookie hiện có thiết lập danh tính socket. `auth.user_id`, tên room
  hoặc credentials trong query do client cung cấp không được dùng để chọn user.
- Socket.IO giữ kiểm tra origin mặc định cùng origin; không bật wildcard CORS.
- API HTTP tiếp tục kiểm tra owner/editor/membership như trước. Socket không thêm
  API sửa dữ liệu hoặc quyền tự join room.
- Logout ngắt các socket của session vừa logout, giữ các session khác của cùng
  user. Khóa/xóa user ngắt các socket của cả tài khoản.
- Mỗi kết nối có một timer theo `sessions.expires_at`; khi ngắt kết nối thì hủy
  timer. Hết phiên không cần vòng lặp đọc DB. Heartbeat không thay thế xác thực.
- FE xóa dữ liệu khi đổi user. `ProjectNotifications.version`, AbortController và
  kiểm tra user/kết nối hiện tại ngăn response/event cũ cập nhật tài khoản mới.
  `generation` tách các lượt đổi tài khoản; trạng thái busy theo ID lời mời ngăn
  refresh vô tình bật lại nút của một thao tác chưa xong, lỗi phản hồi giữ tại dòng.

Ví dụ A là owner, B đang invited: A mời B thì chỉ B có mục lời mời. B chưa được đọc
Project trước khi Accept. Sau khi A và B dùng chung một cuộc chat trong Project,
room thông báo vẫn riêng theo tài khoản. A đổi B thành `chat_only` thì B không được
sửa Project; A thu hồi B thì API chặn truy cập dù UI chưa kịp refresh.

## 6. DB và logic badge

Không có migration, collection hoặc index mới. Dùng `project_members` hiện có:
`_id`, `project_id`, `user_id`, `invited_by` là ObjectId; `role`, `status` là string;
`created_at`, `expires_at`, `accepted_at` là ngày giờ. Ràng buộc duy nhất theo
`project_id + user_id` và index tra user/status/hạn, token hash vẫn giữ nguyên tại
[storage/mongo_client.py](../storage/mongo_client.py). Không thêm TTL xóa membership.

`list_pending_invitations()` lọc `status=invited`, còn hạn và Project còn tồn tại.
`_member_public()` tiếp tục chuẩn hóa hạn cho lời mời cũ. Hash SHA-256 của token
mời vẫn được giữ; chỉ bỏ hash dùng so sánh snapshot trạng thái SSE.

FE lọc lại theo `expires_at`, hẹn một timer đến hạn gần nhất để loại mục hết hạn
khỏi badge/panel. Timer này chỉ xử lý dữ liệu trong bộ nhớ trình duyệt, không gọi
API. Quyết định Accept/Decline cuối cùng vẫn dùng đồng hồ và validation backend.
Khi API tải lỗi, giữ dữ liệu đã biết và hiển thị lỗi/thử lại, không đổi số đếm thành
0 giả. Số 0 được ẩn, panel hiển thị trạng thái không có lời mời.

## 7. API, dependency và cấu hình

- Endpoint Socket.IO: `SOCKET_IO_PATH` trong [config.py](../config.py), mặc định
  `/socket.io`. `home()` truyền xuống `data-socket-path` để backend và FE dùng cùng
  đường dẫn.
- Dependency server: `python-socketio==5.19.0`, `uvicorn[standard]==0.48.0` trong
  [requirements.txt](../requirements.txt). Client JS bản cố định 4.8.1 được nạp từ
  CDN trong template, trước `notifications.js` và `chat.js`.
- API lấy lời mời: `GET /api/projects/invitations`; FE dùng `cache: no-store`.
- Phản hồi: `POST /api/projects/invitations/{id}/accept`, `/decline`; preview và
  respond bằng token tiếp tục dùng các route cũ.
- Endpoint SSE Project `/api/projects/events` đã gỡ. Các hằng polling/heartbeat SSE
  Project và `project_update_state()` cũng đã gỡ. SSE chat không thay đổi.
- `PUBLIC_APP_URL` và cấu hình SMTP tiếp tục áp dụng cho email/link mời.

Chạy local sau khi cài dependency: `python app.py` hoặc
`python -m uvicorn app:app --host 127.0.0.1 --port 5000 --workers 1`.
Không chạy nhiều worker/replica cho realtime phiên bản này. Trước khi mở rộng phải
bổ sung cơ chế chuyển event giữa các tiến trình; nếu giữ transport long-polling
còn phải xem xét session affinity của bộ cân bằng tải.

## 8. Kiểm tra và kết quả

- [tests/test_projects.py](../tests/test_projects.py): vòng đời/token lời mời,
  phân biệt audience invited/accepted, API phát event sau thành công, snapshot
  trước thu hồi và xử lý lỗi emit.
- [tests/test_realtime.py](../tests/test_realtime.py): `RealtimeTests` kiểm tra
  danh tính cookie, session/room/thu hồi/deadline; `SocketProtocolTests` truyền
  Engine.IO/Socket.IO qua WebSocket thật trong ASGI, owner và hai tab người nhận,
  phục hồi lời mời offline, idle không query DB và từ chối origin/danh tính sai.
- [tests/test_frontend_assets.py](../tests/test_frontend_assets.py) kiểm tra chuông
  và thứ tự nạp module; [tests/test_i18n.py](../tests/test_i18n.py) kiểm tra bản dịch.

Lệnh kiểm tra:

```powershell
$env:TESTING = '1'
python -m unittest tests.test_projects tests.test_realtime tests.test_frontend_assets tests.test_i18n -v
python -m unittest discover -s tests -q
node --check static/js/chat.js
node --check static/js/notifications.js
```

Ngày 2026-12-10: suite toàn repo chạy 163 test, 159 qua và 4 skip vì chưa cấu hình
`SUMMARY_TEST_MONGOD` cho các test MongoDB thật. Kiểm tra Chrome headless với DB mongomock riêng và Socket.IO client
thật đã xác nhận gửi đúng tài khoản, hai tab, Accept, đổi quyền/thu hồi, offline,
reconnect, không gọi API lời mời định kỳ trong 12 giây đứng yên, lỗi/thử lại, response
cũ khi đổi tài khoản, logout nhiều tab, bản dịch Việt/Anh, hết hạn UI không gọi API,
busy qua refresh và layout desktop/mobile. Thư viện markdown
và font bên ngoài được stub trong kiểm tra UI; không gọi dịch vụ email/model thật.

## 9. Giới hạn

Không có durable event queue, retry giao nghiệp vụ hoặc bảo đảm exactly-once.
Backend có thể dừng sau khi ghi DB nhưng trước emit; mở panel/reconnect/tải lại dữ
liệu sẽ khôi phục trạng thái. Sửa DB hoặc thu hồi session trực tiếp ngoài API không
tự phát event; thay đổi được nhận ở lần đọc/kiểm tra tiếp theo. Mất kết nối/CDN
Socket.IO lỗi vẫn có thể lấy lời mời qua HTTP khi mở app/panel, nhưng không nhận
được cập nhật realtime trong thời gian đó.

Chưa kiểm chứng production MongoDB/proxy hoặc cấu hình nhiều tiến trình. Hạn lời
mời hiển thị tại FE dựa vào đồng hồ trình duyệt; backend là nơi kiểm tra hiệu lực
và quyền khi người dùng thực hiện thao tác.

## 10. Kế hoạch: thông báo bị xóa khỏi Project, trạng thái đã đọc và dọn dữ liệu

**Trạng thái: đề xuất để duyệt, chưa có code/API/collection mới của mục này.**

### 10.1. Mục tiêu và phạm vi đề xuất

Giải quyết trường hợp A xóa B khỏi Project khi B offline: B đăng nhập sau vẫn thấy
“A đã xóa bạn khỏi Project P”. Chuông hiển thị chung hai loại mục:

| Loại mục | Nguồn dữ liệu | Khi còn hiển thị | Làm giảm badge khi nào? |
| --- | --- | --- | --- |
| Lời mời Project | `project_members` hiện có | `invited`, còn hạn, Project còn tồn tại | Accept/Decline, thu hồi hoặc hết hạn; xem không đánh dấu đã đọc |
| Thông báo bị xóa khỏi Project | Collection `notifications` mới | Chưa đọc và chưa quá 30 ngày | Khi bản ghi được đánh dấu đã đọc, hoặc hết hạn |

- Giữ nút chuông, không tự mở panel/toast, không thêm màn hình lịch sử.
- Tải 20 mục mỗi trang, có nút Tải thêm. Badge đếm toàn bộ mục còn hiệu lực, không
  bị giới hạn bởi số mục đã tải.
- Thông báo thông tin được đánh dấu đã đọc khi thực sự hiển thị trong panel đang
  mở và tab đang hiển thị. Không đánh dấu toàn bộ dữ liệu chỉ vì fetch thành công.
- Mục vừa đọc vẫn giữ trong panel đang mở; đóng rồi mở lại sẽ không lấy lại mục đó.
  Trạng thái đã đọc dùng chung cho các tab/thiết bị của cùng user.
- Thông báo thông tin hết hiệu lực sau 30 ngày từ lúc tạo, kể cả chưa đọc. Không
  gia hạn khi mở chuông hoặc đánh dấu đã đọc.
- Bản đầu chỉ tạo thông báo thông tin khi owner **thu hồi một membership accepted**
  bằng API xóa member. Thu hồi lời mời đang pending chỉ bỏ lời mời khỏi chuông.
  Đổi role, xóa Project, admin xóa tài khoản tiếp tục đồng bộ trạng thái bằng các
  event hiện có, chưa tạo thêm loại thông báo lưu DB.
- Socket.IO tiếp tục là tín hiệu tải lại; giữ phạm vi một tiến trình backend.
  Không bổ sung Redis, job Python dọn định kỳ hoặc vòng polling DB/API.

Ví dụ: B có một lời mời và một thông báo bị xóa, badge là 2. B mở chuông, thông báo
bị xóa xuất hiện và được xác nhận đã đọc thì badge còn 1. Lời mời vẫn còn cho đến
khi B xử lý hoặc hết hạn. Lần mở chuông tiếp theo chỉ còn lời mời.

### 10.2. Căn cứ từ code hiện tại

- [delete_member()](../api/projects.py#L327) chụp audience, gọi storage xóa membership
  rồi phát event; chưa lưu thông báo để đọc sau.
- [remove_project_member()](../storage/projects.py#L478) đang `delete_one()` bản ghi
  membership và trả bool; sau xóa không còn dữ liệu để biết B từng bị thu hồi.
- [publish_project_change()](../services/notifications/project_events.py#L25) phát event có reason
  `member_removed`; event không được lưu trong DB.
- [ProjectNotifications.load()](../static/js/notifications.js#L53) chỉ gọi API lời
  mời; [render()](../static/js/notifications.js#L102) tính badge từ danh sách đó.
- [ensure_indexes()](../storage/mongo_client.py#L103) đã có cơ chế index/TTL cho các
  collection khác; có thể dùng lại quy ước này cho collection mới.

Phương án được đề xuất là giữ lời mời lấy từ membership, chỉ lưu thêm thông báo
thông tin. Nếu tạo bản ghi notification cho mọi lời mời, phải đồng bộ hai nguồn
trạng thái và backfill lời mời cũ; chưa có nhu cầu đó ở phạm vi này.

### 10.3. Luồng xóa member và tính nhất quán dữ liệu

Luồng dự kiến cho A là owner, B đã accepted:

```text
DELETE /api/projects/P/members/B
  → xác thực A và kiểm tra quyền owner
  → bắt đầu MongoDB transaction
      → đọc đúng membership của B và snapshot tên Project/người thực hiện
      → xóa đúng membership đã đọc
      → tạo notification cho B, read_at=null, expires_at=created_at+30 ngày
  → commit cả hai thay đổi
  → phát projects_changed theo audience đã chụp trước xóa
  → phát notifications_changed tới user:B
  → trả kết quả thành công
```

Yêu cầu đề xuất: nếu không lưu được notification thì rollback việc xóa membership,
trả lỗi để A thử lại. Không ghi trước một thông báo có thể sai, cũng không báo xóa
thành công nhưng bỏ mất thông báo do lỗi ghi DB. Lỗi Socket.IO **sau commit** không
rollback DB; B offline hoặc bỏ lỡ event vẫn lấy được bản ghi khi đăng nhập lại.

Snapshot tên Project/actor và notification nằm trong cùng transaction; danh sách
audience để phát event vẫn được chụp trước xóa. Filter xóa dùng `_id`
membership gốc, `project_id`, `user_id` và trạng thái tương ứng. Mọi thao tác DB
trong transaction nhận cùng `ClientSession`. Không emit socket/gửi email bên trong
callback transaction vì driver có thể chạy lại callback khi retry.

Một membership accepted bị xóa chỉ tạo một notification. Hai request thu hồi đồng
thời hoặc HTTP retry không tạo hai mục. Nếu B được mời/accepted lại sau khi bản ghi
cũ đã xóa, membership mới có ID khác; một lần thu hồi mới là một sự kiện riêng.
Thông báo cũ chưa đọc vẫn là sự kiện có thật, có thời gian hiển thị để phân biệt.

**Điều kiện cần xác minh trước khi triển khai:** topology MongoDB hiện chưa được
kiểm tra. Transaction nhiều document yêu cầu deployment hỗ trợ; MongoDB standalone
không hỗ trợ. Một worker backend không đồng nghĩa MongoDB standalone; đây là hai
cấu hình độc lập. Dùng [get_client() hiện có](../storage/mongo_client.py#L47) để kiểm tra
khả năng này trước khi đổi luồng xóa; không in URI, mật khẩu hoặc session token.
Nếu không đáp ứng, phải trình phương án/hạ tầng bổ sung để duyệt; không tự chuyển
MongoDB sang replica set hoặc âm thầm hạ xuống cách ghi không nguyên tử.
[Cơ chế atomic transaction](https://www.mongodb.com/docs/manual/core/transactions/),
[điều kiện triển khai transaction](https://www.mongodb.com/docs/manual/core/transactions-production-consideration/).

### 10.4. Collection, trường, khóa và ràng buộc mới

Collection dự kiến: `notifications`, chỉ chứa loại thông tin đã nêu; không nhân đôi
lời mời pending và không lưu gói Socket.IO để phát lại.

| Trường | BSON type | Ràng buộc/mục đích |
| --- | --- | --- |
| `_id` | ObjectId | Khóa chính MongoDB |
| `user_id` | ObjectId | Bắt buộc; người nhận B, bất biến |
| `type` | string | Bắt buộc; enum bản đầu `project_member_removed` |
| `membership_id` | ObjectId | Bắt buộc; ID bản ghi membership đã bị xóa, dùng chống trùng |
| `project_id` | ObjectId | Bắt buộc; tham chiếu lịch sử, không dùng để cấp quyền |
| `project_name` | string | Snapshot bắt buộc; giới hạn theo `PROJECT_NAME_CHARS` hiện có |
| `actor_id` | ObjectId | Bắt buộc lúc tạo; tài khoản owner đã thực hiện thao tác |
| `actor_name` | string | Snapshot tên hiển thị công khai, giới hạn theo quy ước hồ sơ hiện có |
| `created_at` | date | Bắt buộc, UTC, do server tạo |
| `expires_at` | date | Bắt buộc, UTC, bằng `created_at + 30 ngày` |
| `read_at` | date hoặc null | Bắt buộc, ban đầu null; chỉ set lần đầu đọc thành công |

Các ID tham chiếu không phải foreign key bắt buộc bản ghi đích tồn tại vĩnh viễn.
Tên snapshot giúp B đọc được thông báo sau khi Project hoặc actor bị xóa/đổi tên.
Không lưu email, token mời, token session hoặc dữ liệu cuộc chat. Chuỗi hiển thị
được dựng từ type và các trường snapshot, dịch bằng catalog hiện có; không lưu HTML.

Index dự kiến:

1. `_id`: index mặc định.
2. Unique `(user_id ASC, type ASC, membership_id ASC)`: chống trùng cùng một lần thu hồi.
3. `(user_id ASC, read_at ASC, created_at DESC, _id DESC)`: đọc/count thông báo chưa đọc
   và phân trang theo thời gian.
4. TTL đơn trường `(expires_at ASC)`, `expireAfterSeconds=0`: dọn bản ghi hết hạn.

Collection có `$jsonSchema` validator cho required fields, BSON type và enum. Lớp
storage kiểm tra các quan hệ nghiệp vụ như recipient đúng membership, thời hạn
30 ngày và không cho caller tự ghi `read_at`/actor/recipient tùy ý.

TTL xóa vật lý có thể trễ. Mọi query list/count/read phải lọc `expires_at > now`
để mục hết hạn không tiếp tục xuất hiện trong thời gian chờ MongoDB dọn. TTL là
cơ chế sẵn có của MongoDB; không thêm vòng dọn dữ liệu trong ứng dụng.
[Tài liệu TTL và thời điểm xóa](https://www.mongodb.com/docs/manual/core/index-ttl/#timing-of-the-delete-operation).

### 10.5. Migration, dữ liệu cũ và xóa tài khoản

File dự kiến: `scripts/migrate_project_notifications.py` (chưa tạo).

- Chế độ `--check` chỉ đọc: kiểm tra topology/capability, collection/index hiện có
  và điều kiện tạo schema; log chỉ chứa kết quả đã loại thông tin kết nối bí mật.
- Chế độ `--apply` sau khi duyệt triển khai: tạo collection, validator và index một
  cách idempotent; kiểm tra xung đột index/schema trước khi thay đổi. Tích hợp phần
  ensure index với [storage/mongo_client.py](../storage/mongo_client.py).
- Không đổi schema/status hoặc TTL của `project_members`; không backfill notification
  cho lời mời cũ. Lời mời hiện có vẫn được đọc từ collection cũ.
- Không dựng lại các lần xóa member đã xảy ra trước rollout: bản ghi đã mất nên
  không đủ căn cứ xác định actor/thời gian/tên Project. Chỉ các lần thu hồi accepted
  sau khi triển khai thành công mới có thông báo lưu DB.
- Khi [delete_user()](../storage/users.py#L222) xóa recipient B, xóa các notification
  `user_id=B`. Xóa actor A hoặc Project P không xóa notification của B; bản ghi
  snapshot còn hiệu lực đến hạn, không tạo quyền quay lại Project.
- Rollback ứng dụng giữ collection để bảo toàn dữ liệu; không tự drop collection
  hay xóa dữ liệu notification. UI phiên bản cũ chỉ còn hiện lời mời như trước.

### 10.6. API đọc, đếm và đánh dấu đã đọc

Tạo router dự kiến `api/notifications.py`, đăng ký trong [app.py](../app.py).
Tất cả route dùng user từ session hiện tại, không nhận `user_id` để chọn recipient.
Response dữ liệu cá nhân dùng `Cache-Control: private, no-store`.

| API đề xuất | Request/response chính | Logic |
| --- | --- | --- |
| `GET /api/notifications/summary` | `pending_invitation_count`, `unread_notification_count`, `total_count`, `server_time`, `next_expiry_at` | Đếm toàn bộ dữ liệu hợp lệ của current user; không phụ thuộc 20 mục đầu |
| `GET /api/notifications?limit=20&cursor=...` | `items`, `next_cursor`, `server_time` | Feed hợp nhất lời mời chờ và thông báo chưa đọc; mặc định 20, tối đa 50 mục/request |
| `POST /api/notifications/read` | Body `{"ids": ["<notification-id>"]}`; trả số cập nhật và summary mới | Chỉ đánh dấu các notification thông tin thuộc current user, còn hạn, chưa đọc; tối đa 50 ID/batch |

Item có `kind` phân biệt `invitation` và `information`, source ID, `created_at`,
`expires_at` và dữ liệu hiển thị phù hợp. Khóa UI là `kind:id` để không nhầm hai
nguồn. Lời mời giữ nguyên ID để dùng API Accept/Decline hiện có. Item thông tin
không có nút Accept/Decline và không yêu cầu quyền truy cập Project đã bị thu hồi.

Nguồn lời mời dùng lại điều kiện pending/expiry/Project tồn tại của
[list_pending_invitations()](../storage/projects.py#L340). Thêm helper phân trang và
count dùng chung điều kiện; không tải toàn bộ lời mời vào RAM chỉ để cắt 20 mục.
Query thông tin dùng `user_id=current`, `read_at=null`, `expires_at>server_now`.
Không đếm bản ghi lời mời có Project đã mất; giữ xử lý hạn legacy và ngày UTC hiện có.

Feed merge hai nguồn theo `(created_at DESC, kind DESC, source_id DESC)` ổn định.
Mỗi nguồn lấy giới hạn đủ cho một trang rồi mới merge. Cursor keyset chứa khóa cuối
cùng, kiểm tra format/kiểu/limit ở server; không dùng offset vì read mới làm thay đổi
tập unread. Cursor không chứa quyền truy cập và không được dùng làm filter user.
Lời mời legacy thiếu timestamp cần có khóa sort xác định từ ID; không thay đổi hạn
hoặc status của dữ liệu cũ chỉ để phục vụ sort. Nếu profiling cho thấy cần thêm
index pagination ở membership, trình index cụ thể trước khi mở rộng migration.

`read` là thao tác idempotent: lọc đồng thời `_id in ids`, `user_id=current`,
`read_at=null`, `expires_at>now`, rồi set `read_at=server_now`. ID hợp lệ nhưng không
thuộc user, đã đọc, hết hạn hoặc không tồn tại không làm lộ dữ liệu và không cập
nhật bản ghi. ID lời mời không được đánh dấu đọc vì API chỉ thao tác collection
notifications. Body/ID sai format trả 400; chưa đăng nhập trả 401.

`GET` không tự đánh dấu đã đọc: tải badge lúc login/reconnect không đồng nghĩa user
đã xem. `next_expiry_at` là hạn gần nhất của toàn bộ mục đang được tính vào badge;
nếu không có thì null. FE hẹn một lần theo hạn/`server_time` rồi tải lại summary,
không thêm interval quét. Query loại hết hạn ngay cả khi TTL chưa xóa vật lý.

### 10.7. Socket.IO và vòng đời panel

- Giữ `projects_changed`, `project_invitation_changed`, `session_expired` và room
  user hiện có. Bổ sung event `notifications_changed` cho B, reason `created` hoặc
  `read`; payload chỉ là hint/ID cần thiết, không chứa toàn bộ nội dung hoặc số đếm
  tăng/giảm để client tự cộng trừ.
- Tạo notification phải thực hiện ngay cả khi `hub.connections` rỗng. Chỉ bước
  emit được phép skip khi offline. Không đặt việc ghi DB sau guard “không có socket
  thì return” của [publish_project_change()](../services/notifications/project_events.py#L25).
- Sau commit thu hồi: gọi publisher Project như hiện có, rồi báo notification cho
  recipient. Sau read thành công và có thay đổi: báo `notifications_changed` tới
  các kết nối khác/cùng user; không broadcast tới toàn bộ thành viên Project.
- Khi panel đóng, login/reconnect/event/focus cập nhật summary. Khi mở panel, lấy
  trang đầu; Tải thêm mới lấy trang tiếp. Không preload và đánh dấu tất cả lịch sử.
  Event tạo mới khi panel đang mở tải lại phần đầu, merge theo `kind:id`, giữ các
  mục người dùng đang đọc. Refresh phần đầu không được ghi đè cursor của các trang
  đã tải thêm; lọc trùng ở UI, không dùng offset dựa trên số row đang hiển thị.
- Dùng `IntersectionObserver` với vùng scroll của panel để nhận diện item thông tin
  thực sự xuất hiện; chỉ xác nhận đọc khi panel mở và tab không bị ẩn. Batch các ID
  đã xuất hiện bằng một lượt hẹn ngắn theo tương tác; không setInterval và không
  gửi ID của trang chưa tải/row chưa hiển thị. Đóng panel/đổi user phải hủy các lượt
  hẹn chưa gửi và observer cũ.
- Notification đang đọc giữ tại panel hiện tại dù read thành công hoặc event từ
  tab khác tới. Đóng panel thì bỏ các mục đọc đã giữ trong RAM; mở lại query unread.
  Badge lấy summary server; lời mời chờ không bị đọc/ẩn chỉ do mở panel.
  Các row được giữ cục bộ vẫn phải ẩn khi `expires_at` tới hạn; timer UI của row
  không đọc DB và không phụ thuộc việc summary đã loại row đọc khỏi số đếm.
- Event `reason=read` chỉ cập nhật summary/trạng thái các mục đã tải, không tự fetch
  trang unread mới rồi đánh dấu tiếp. Tránh vòng “đọc → reload trang đầu → kéo mục
  cũ khác lên → đọc tiếp” làm sạch cả hộp mà user chưa xem.
- Giữ guard version/generation/AbortController, busy theo ID và lỗi/thử lại hiện có.
  Read lỗi thì không giả định đã đọc hoặc tự giảm badge; chỉ retry theo lần mở/xem
  tiếp hoặc thao tác thử lại, không có vòng retry vô hạn. Mỗi request read phải
  ràng buộc với phiên/generation đã khởi tạo để không ghi cho tài khoản mới.
- Nếu DB đã commit nhưng socket lỗi, login/mở panel/reconnect/focus vẫn đọc lại DB.
  Không bổ sung outbox/job phát lại Socket.IO trong phạm vi bản này.

### 10.8. Phân quyền: hai tài khoản, kể cả dùng chung cuộc chat

A là owner, B accepted trong P; A và B có thể cùng dùng chat T của P.

1. A gọi xóa B: quyền owner kiểm tra tại server; chỉ B có notification mới.
2. Sau commit, B mất quyền Project/chat ngay ở lớp API; B vẫn được đọc notification
   riêng của mình bằng session, không cần membership đã xóa.
3. A không đọc/đánh dấu notification của B bằng cách đổi ID/body/cursor. A có mục
   riêng khác thì chỉ thấy dữ liệu của A, kể cả hai người từng dùng chung chat T.
4. B đọc trên tab 1 thì badge các tab khác của B cập nhật, không làm thay đổi badge A.
5. B được mời lại vẫn thấy lời mời mới và có thể còn thông báo cũ chưa đọc; tên/thời
   điểm của bản ghi thông tin là lịch sử thu hồi thật, không phải trạng thái quyền
   hiện tại. Thông báo không cấp quyền mở chat/Project.
6. Đổi tài khoản A → B trong cùng trình duyệt phải xóa dữ liệu/observer/request của
   A. Không gửi request read đã xếp hàng của A bằng cookie phiên mới của B.

### 10.9. Thứ tự triển khai đề xuất

Các file mới bên dưới **chưa tồn tại**, vì vậy ghi dưới dạng tên dự kiến, không tạo
link dòng code/migration/test giả. Link tới file hiện có dùng để đọc căn cứ.

| Bước | File/module | Hiện tại → thay đổi cụ thể và lý do | Cách kiểm tra |
| --- | --- | --- | --- |
| 1 | [storage/mongo_client.py](../storage/mongo_client.py); script dự kiến `scripts/migrate_project_notifications.py` | Chưa biết topology → kiểm tra read-only transaction support; chuẩn bị migration idempotent, validator/index và phương án rollback. Đây là điều kiện trước thay đổi DB/luồng thu hồi. | `--check` không ghi dữ liệu/không in URI; phát hiện standalone/index xung đột; `--apply` chạy lại không lỗi trên DB test hỗ trợ transaction. |
| 2 | File mới `storage/notifications.py`; [config.py](../config.py); migration ở bước 1 | Chưa có persistence notification → CRUD bản ghi thông tin, query unread/expiry/count/keyset, read batch có ownership. Thêm retention 30 ngày, page size 20/max 50, read batch max 50 trong config. | Validator/type/UTC, TTL index, unique chống trùng, read idempotent và hết hạn bị loại trước khi TTL chạy. |
| 3 | [storage/projects.py](../storage/projects.py); file mới `services/notifications.py`; [api/projects.py](../api/projects.py#L327) | Xóa member rồi chỉ emit → coordinator đồng bộ chạy trong threadpool, cùng một ClientSession xóa đúng membership và tạo notification, emit sau commit. Dùng lại kiểm tra owner; thêm tham số session/filter ID cần thiết mà giữ contract bool của hàm storage hiện có cho caller cũ. | MongoDB transaction thật: insert lỗi rollback delete; hai lần thu hồi chỉ một notification; pending invite bị thu hồi không tạo thông báo thông tin; lỗi quyền không ghi/gửi gì. |
| 4 | [storage/projects.py](../storage/projects.py#L340); `storage/notifications.py`, `services/notifications.py` mới | Danh sách lời mời không phân trang → helper pending/count/page dùng chung điều kiện cũ; ghép hai nguồn thành feed và summary nhất quán. | Hơn 20 mục hai loại, cùng timestamp, orphan Project, cursor sai, ngày legacy/UTC và count không phụ thuộc page size. |
| 5 | File mới `api/notifications.py`; [app.py](../app.py); [services/notifications/project_events.py](../services/notifications/project_events.py); [services/notifications/realtime.py](../services/notifications/realtime.py) | Chỉ API lời mời/hint Project → thêm ba API ở 10.6 và event `notifications_changed` qua hub hiện có; giữ API Accept/Decline/link cũ. | 401, body sai, user khác không đọc/đánh dấu được, response no-store, event đúng room, offline vẫn lưu DB, read không tạo vòng event vô hạn. |
| 6 | [static/js/notifications.js](../static/js/notifications.js); [static/js/chat.js](../static/js/chat.js); [templates/index.html](../templates/index.html); [static/css/components.css](../static/css/components.css); [catalog tiếng Việt](../locales/vi/LC_MESSAGES/messages.po) | Panel chỉ lời mời và count từ list → feed typed, tổng badge server, read khi hiển thị, giữ mục vừa đọc tới đóng panel, Tải thêm và deadline summary. | Desktop/mobile, 20+ mục, row chưa thấy chưa đọc, mở/đóng, lỗi read/retry, nhiều tab, đổi tài khoản với request chậm và keyboard/Escape. |
| 7 | [storage/users.py](../storage/users.py#L222) | Xóa user chưa dọn notification → xóa notification của recipient bị xóa, giữ thông báo thuộc người khác khi actor/project mất. | Xóa B dọn dữ liệu B; xóa A không xóa notice B; không cấp lại quyền qua notification. |
| 8 | Test mới dự kiến `tests/test_notifications.py`; cập nhật [tests/test_projects.py](../tests/test_projects.py), [tests/test_realtime.py](../tests/test_realtime.py), [tests/test_i18n.py](../tests/test_i18n.py), [tests/test_frontend_assets.py](../tests/test_frontend_assets.py); tài liệu này và [README](../README.md) | Mới có test lời mời/realtime → bổ sung test DB/API/transaction/UI, cập nhật mục 1–9 theo code thực tế khi triển khai, thêm link hàm/migration/test sau khi file tồn tại. | Chạy suite liên quan rồi suite repo; kiểm tra link và thông tin bí mật; ghi rõ kết quả/skip/phần chưa kiểm chứng. |

### 10.10. Tiêu chí nghiệm thu và giới hạn cần báo

- A xóa B accepted khi B offline; B đăng nhập sau thấy đúng một thông báo còn hạn.
  A không có mục đó; B mất quyền Project/chat từ ngay sau commit.
- Có 1 lời mời và 1 notification: badge 2; xem notification thành công còn 1,
  notification giữ trong panel hiện tại nhưng không xuất hiện lại ở lần mở sau.
- Mở chuông không tự Accept/Decline hoặc đánh dấu lời mời đã đọc. Không tự đánh dấu
  các thông báo chưa tải/chưa xuất hiện trong panel; Tải thêm không bỏ sót/trùng do
  các trang trước vừa được đánh dấu đọc.
- B đọc ở một tab thì các tab/thiết bị khác cùng user cập nhật; A không bị ảnh hưởng.
  Hủy/đổi user khi đang fetch/read không làm lộ hoặc ghi nhầm trạng thái.
- Gửi lại request read không đổi `read_at` lần đầu; thu hồi đồng thời/retry không
  tạo trùng. Tên snapshot vẫn đọc được khi Project/actor mất hoặc đổi tên.
- Quá 30 ngày không còn trong list/count dù TTL chưa xóa vật lý; lời mời vẫn dùng
  hạn riêng. Không có worker Python dọn hoặc interval đọc DB.
- Thử lỗi ghi notification và rollback với **MongoDB hỗ trợ transaction thật**.
  Mongomock/unit mock không đủ để khẳng định tính nguyên tử. Nếu chưa có môi trường
  đó, phải báo chưa kiểm chứng; không ghi kế hoạch này là tính năng đã hoàn tất.
- Dữ liệu trước rollout không có notification thu hồi để backfill. Chưa hỗ trợ
  lịch sử riêng, toast, thông báo mọi loại thay đổi hoặc nhiều worker backend.

Các bài test/kết quả ở mục 8 là của phiên bản hiện có; **chưa kiểm thử hay chạy
migration cho mục 10**. Cần duyệt kế hoạch, xác minh điều kiện transaction ở bước 1
rồi mới thực hiện phần triển khai.
