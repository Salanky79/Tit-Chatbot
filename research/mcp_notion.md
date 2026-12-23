# Notion MCP

Cập nhật ngày 23/12/2026: Notion và Google Calendar dùng chung MCP client và luồng OAuth. Adapter Notion giữ discovery/DCR và metadata workspace; các tool và cơ chế kết nối theo tài khoản giữ nguyên.

## Khả năng hiện tại

| Local tool agent | Remote MCP tool | Hành vi |
| --- | --- | --- |
| `search_notion` | `notion-search` | Tìm trang bằng từ khóa; yêu cầu tối đa 10 kết quả nếu schema hỗ trợ `page_size` |
| `read_notion_page` | `notion-fetch` | Đọc trang được xác định bằng URL hoặc UUID |
| `prepare_notion_page` | `notion-create-pages` | Chuẩn bị tạo trang con dưới trang cha đã xác định |
| `prepare_notion_append` | `notion-update-page` | Chuẩn bị nối Markdown vào trang; không mở khả năng sửa tùy ý |

Thao tác đọc có thể thực hiện ngay theo quyền của người gửi. Hai thao tác ghi tạo bản nháp, cần xác nhận trong Plugins mới gọi remote tool. Không tự đăng ký toàn bộ tool do Notion cung cấp.

Ví dụ “Tìm trang Kế hoạch chatbot rồi tóm tắt”: model có thể gọi search, đọc ứng viên phù hợp rồi viết tóm tắt trong cùng lượt. Nếu chưa xác định được trang thì cần hỏi lại. Không có prompt ép một chuỗi bước riêng cho Notion; mô tả và schema của tool cung cấp thông tin cho model. Mỗi kết quả đọc giới hạn 12.000 ký tự, có `partial` và cảnh báo khi cắt; không được hiểu đây là đã đọc toàn trang.

## Kết nối và OAuth

Đặt biến môi trường trên server:

```dotenv
PLUGIN_ENCRYPTION_KEY=<khóa Fernet ổn định của hệ thống>
NOTION_MCP_REDIRECT_URI=https://your-tit.example/api/plugins/notion/callback
```

Local được dùng HTTP ở `localhost`/`127.0.0.1`. Không thay khóa mã hóa khi nâng cấp; khóa mới không đọc được token cũ.

1. Người dùng đăng nhập Tit và chọn **Plugins → Notion → Connect**.
2. [plugin_auth.begin()](../services/integrations/plugin_auth.py) lấy client qua `notion_auth.client()`: khám phá metadata cố định của Notion, tái sử dụng hoặc đăng ký OAuth client (DCR) theo issuer/callback. Hàm chung tạo state/PKCE qua `plugin_credentials`, lưu theo user/provider với hạn 10 phút và giữ tham chiếu client DCR.
3. Trình duyệt tới Notion với `code_challenge` S256. Token không đi qua JavaScript của Tit.
4. Callback gọi `plugin_auth.finish()`, kiểm tra session user, state một lần, issuer và thời hạn; dùng client đã lưu trong state để gửi code/verifier đổi token. `notion_auth.account_fields()` lấy nhãn workspace; hàm chung mã hóa và lưu kết nối.
5. MongoDB lưu token mã hóa với `connection_version` mới. Access token gần hết hạn được refresh qua [plugin_credentials.py](../services/integrations/plugin_credentials.py); giữ refresh token hiện có nếu phản hồi không cấp mới.
6. `plugin_auth.disconnect()` xóa kết nối cục bộ, state và cài đặt chat cũ thuộc kết nối; hủy cả action `pending` và `awaiting_google` theo đúng user/plugin/connection ID. Action đang chạy, đã hoàn tất hoặc thuộc kết nối khác giữ trạng thái hiện tại. `notion_auth.revoke()` thử thu hồi token; nếu thất bại, UI báo kiểm tra quyền ở nhà cung cấp.

[Hướng dẫn client Notion](https://developers.notion.com/guides/mcp/build-mcp-client) là tài liệu nhà cung cấp. Repo dùng `mcp==2.4.0` qua [plugins/mcp_client.py](../plugins/mcp_client.py), cùng client với Google Calendar. Notion vẫn dùng endpoint `https://mcp.notion.com/mcp`. Cả hai chọn giao thức `2026-07-28`; SDK xử lý header, JSON-RPC và phản hồi JSON/SSE. OAuth dùng [plugin_auth.py](../services/integrations/plugin_auth.py); adapter Notion giữ quy tắc endpoint, DCR, workspace và revoke.

## Connect là đủ, không có enable theo chat

[chat_stream()](../api/chat.py) kiểm tra quyền cuộc chat, lấy các kết nối `status=connected` của người gửi rồi chọn graph theo model + tập provider. Không gọi OAuth hoặc `tools/list` khi chỉ gửi tin nhắn bình thường. Graph dùng lại được vì không giữ token hay cài đặt tài khoản.

Runtime mới tại [plugin_actions.py](../services/integrations/plugin_actions.py):

```python
@dataclass(frozen=True)
class Runtime:
    user_id: str
    thread_id: str
    project_id: str
    connection_version: str
    plugin_id: str
```

`current_runtimes` là `ContextVar` chứa map provider → runtime, được gắn vào context của stream. Không còn `ctx.schemas`: schema được lấy khi thực sự gọi tool, rồi validate payload ở adapter. `checked_connection()` đọc lại quyền chat, trạng thái và version hiện tại trước thao tác; việc ngắt/kết nối lại làm runtime cũ mất hiệu lực.

An và Bình cùng một chat Project: lượt An chỉ lấy kết nối Notion của An; lượt Bình chỉ lấy của Bình. Bình chưa connect thì không có tool Notion. Bình không thể duyệt draft của An, kể cả cùng Project. Các câu trả lời An đã đưa vào chat Project vẫn được thành viên đọc theo quyền chat hiện có.

## Luồng tool và vị trí code

```text
API chat xác thực người gửi
  → load_runtimes(user, thread, project)
  → get_agent(model, provider_ids)
  → registry chọn local tools
  → ContextVar của stream
  → ToolNode gọi wrapper
  → shared read()/draft()
  → checked_connection() + lấy access token
  → mcp_client.session(provider, token) → schemas(active, SUPPORTED)
  → Notion arguments() validate dữ liệu
  → read gọi remote / draft lưu bản xem trước
```

| Module | Trách nhiệm |
| --- | --- |
| [agent_tools/notion.py](../agent_tools/notion.py) | Mô tả, schema và wrapper cho bốn local tool |
| [agent_tools/registry.py](../agent_tools/registry.py) | Ánh xạ provider sang local tool |
| [providers.py](../services/integrations/providers.py) | Đăng ký auth/remote adapter |
| [plugins/mcp_client.py](../plugins/mcp_client.py) | Kết nối SDK, lấy schema theo allowlist và gọi tool, dùng chung với Calendar |
| [plugins/notion.py](../plugins/notion.py) | Endpoint/tool names, URL/UUID, tham số đọc/ghi, preview và kết quả riêng của Notion |
| [plugins/results.py](../plugins/results.py) | Hash JSON chuẩn hóa và đọc text/structured content, tránh nhân đôi cùng dữ liệu |
| [plugin_actions.py](../services/integrations/plugin_actions.py) | Runtime, kiểm tra quyền, bản nháp, claim và quyết định duyệt dùng chung |
| [plugin_auth.py](../services/integrations/plugin_auth.py) | Configuration, HTTP OAuth, begin/finish, lấy token và disconnect dùng chung |
| [notion_auth.py](../services/integrations/notion_auth.py) | Metadata OAuth, kiểm tra endpoint, discovery/DCR, workspace và request revoke riêng |
| [plugin_credentials.py](../services/integrations/plugin_credentials.py) | Mã hóa và refresh dùng chung; không phụ thuộc callback Notion |
| [api/plugins.py](../api/plugins.py) | API kết nối và quyết định duyệt |
| [storage/plugins.py](../storage/plugins.py) | Truy vấn kết nối/index/lifecycle |
| [plugins.js](../static/js/plugins.js) | Panel chung cho Notion và Calendar |

`read_arguments(name, schema, value)` được adapter gọi khi chạy search/fetch: `name` là remote tool cố định, `schema` từ `tools/list`, `value` là từ khóa hoặc trang. Hàm chỉ tạo đúng các trường được wrapper cho phép, hỗ trợ schema bọc trong `data` và validate trước khi gọi server.

`draft()` lấy schema, tạo payload hợp lệ và lưu snapshot. `decide()` chỉ nhận action ID, không nhận payload ghi mới từ trình duyệt. Nó kiểm tra chủ sở hữu, quyền hiện tại, hạn dùng, connection ID/version, hash arguments và schema mới nhất. Cập nhật trạng thái có điều kiện để chỉ một request chuyển sang `running`. Timeout sau khi thực thi thành `needs_review`, không tự retry ghi.

`session()`, `schemas()` và `call_tool()` đã được chuyển khỏi adapter Notion sang module chung. Timeout HTTP/request là 20 giây; deadline 35 giây của toàn thao tác Notion được giữ trong registry provider. Danh sách tool tối đa 20 trang, có kiểm tra cursor lặp. Mỗi thao tác mở client với token của người gửi; không cache client/schema qua các tài khoản. Các schema JSON được giữ nguyên nội dung để hash của draft cũ tiếp tục khớp khi nhà cung cấp chưa đổi schema.

Kết quả text/structured được giữ mà không lặp hai bản giống nhau. Link kết quả chỉ được dựng từ trang Notion hợp lệ. Lỗi provider được thay bằng thông báo chung, không trả token hoặc payload nội bộ.

## DB và dữ liệu cũ

Không thêm collection cho Notion, không backfill. Kết nối cũ giữ định dạng Fernet, `plugin_id="notion"`, version, client DCR và các trường token. Unique `(user_id, plugin_id)` tiếp tục áp dụng. Draft cũ thiếu `kind` được coi là `write`; preview cũ được chuyển sang các trường hiển thị khi trả API. Hash arguments/schema giữ cùng cách chuẩn hóa JSON.

Đợt gom OAuth không đổi field, kiểu dữ liệu, index hoặc URL callback. State Notion đang chờ vẫn có `client:ObjectId` và `verifier` mã hóa theo định dạng cũ; hàm consume dùng chung trả cả bản ghi để giữ tham chiếu này. Token còn hạn và refresh tiếp tục dùng client DCR đã lưu, không đăng ký lại chỉ vì refactor. An và Bình cùng chat vẫn có state/token riêng; Disconnect của An chỉ hủy action chờ của kết nối An vừa ngắt.

`chat_plugin_settings` không còn được đọc để cấp tool và không tạo setting/index mới. Dữ liệu/index cũ không bị drop tự động; cleanup tài khoản/chat vẫn xóa các dữ liệu thuộc scope khi thực hiện thao tác xóa tương ứng.

Schema đầy đủ các collection dùng chung, trường mới cho Calendar và approval nằm trong [Google Calendar MCP](google-calendar-mcp.md#db-và-tương-thích).

## Kiểm tra

[tests/test_plugins.py](../tests/test_plugins.py) dùng DB/remote fixture: state/PKCE ràng buộc tài khoản, callback một lần, refresh/revoke, DCR dùng lại, API session/origin, schema, duyệt trùng, thay quyền, timeout không retry và bind runtime theo người gửi. Có chạy qua SDK Streamable HTTP với server fixture để kiểm tra tạo trang con. Không gọi Notion thật hoặc model tính phí.

[tests/test_mcp_client.py](../tests/test_mcp_client.py) kiểm tra client SDK chung qua HTTP giả: JSON/SSE, phân trang và allowlist, schema hash, approval thủ công, lỗi không tự retry, deadline và token riêng của An/Bình trên cả hai provider.

[tests/test_plugin_auth.py](../tests/test_plugin_auth.py) kiểm tra OAuth chung qua HTTP/DB giả: cấu hình, state theo user/provider, callback cũ, refresh, API Connect/Callback/Disconnect và phạm vi hủy cả hai trạng thái chờ.

Lệnh kiểm tra và giới hạn xác minh chung: [Google Calendar MCP](google-calendar-mcp.md#kiểm-tra). Kiến trúc đăng ký agent: [agent-tools.md](agent-tools.md).
