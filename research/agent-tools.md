# Đăng ký công cụ Agent

## Luồng hiện tại

[tools.py](../tools.py) giữ facade và 14 tool mặc định. Không có calculator thực thi biểu thức Python. Các plugin bổ sung tool theo **kết nối của tài khoản đang gửi**, áp dụng cho mọi chat cá nhân/Project; không có bước enable riêng từng chat.

1. [chat_stream()](../api/chat.py) xác thực quyền chat/project, gọi `load_runtimes()` lấy các kết nối đang hoạt động.
2. [get_agent()](../agent.py) cache graph theo model + tập provider, không giữ user, token hoặc settings.
3. [registry.py](../agent_tools/registry.py) cấp local tool của các provider đã nối. Cùng `active_tools` được dùng cho `bind_tools()` và `ToolNode`.
4. Runtime được gắn vào `ContextVar` của stream. Wrapper gọi service chung; service đọc lại quyền, connection/version và lấy token của người gửi khi thực hiện thao tác.
5. Tool trả kết quả cho vòng lặp model; ghi ra dịch vụ ngoài đi qua draft và quyết định duyệt ở Plugins.

| Provider | Agent tools | Chỉ backend/UI |
| --- | --- | --- |
| Notion | `search_notion`, `read_notion_page`, `prepare_notion_page`, `prepare_notion_append` | OAuth, draft decision |
| Google Calendar | `list_google_calendar_events`, `prepare_google_calendar_event` | `list_calendars`, cấu hình lịch/múi giờ, OAuth và approval |

Có thể dùng cả hai provider cùng lượt. Không bind toàn bộ remote tools, không ghép prompt workflow riêng theo nhà cung cấp. Metadata lịch hiện tại được đưa vào `references`, cùng cơ chế tham khảo sẵn có. Model dùng mô tả/schema tool để quyết định phối hợp các thao tác.

Batch summary hoàn tất cùng tool khác quay lại model, kể cả không có attachment ở lượt hiện tại. Summary lỗi/cần làm rõ vẫn kết thúc theo quy tắc cũ để tránh tự retry; batch chỉ chứa summary/ảnh vẫn có thể trả trực tiếp.

## Quyền

An và Bình cùng chat Project dùng runtime và kết nối riêng. An connect cả hai thì có sáu tool; Bình chưa connect thì không có các tool đó. Bình không thể duyệt draft/resume của An. Nếu Bình nối Google khác, lịch và múi giờ của Bình không dùng lại cấu hình An. Nội dung đã trả vào chat Project vẫn chia sẻ theo membership.

Plugin không thay quyền tool sẵn có: [project_memory.py](../agent_tools/project_memory.py) kiểm tra quyền editor khi sửa fact; [image_generation.py](../services/images/image_generation.py) yêu cầu editor/owner khi tạo/sửa ảnh trong Project.

## Code và kiểm tra

- [plugin_actions.py](../services/integrations/plugin_actions.py): kiểm tra quyền, runtime và vòng đời action dùng chung. Comment chia ba phần: ghi chú luồng/preview cũ của Notion, helper form approval Google và các hàm chung. `read()`, `draft()`, `decide()` vẫn phục vụ cả hai provider; các nhánh riêng được đánh dấu ngay trong hàm chung.
- [providers.py](../services/integrations/providers.py): đăng ký auth/adapter và deadline riêng; [plugin_credentials.py](../services/integrations/plugin_credentials.py): mã hóa/refresh.
- [plugin_auth.py](../services/integrations/plugin_auth.py): luồng OAuth dùng chung (configuration, HTTP, begin/finish, lấy token, disconnect). Hai adapter auth giữ metadata và phần tài khoản riêng. Disconnect hủy hai trạng thái chờ theo đúng user/plugin/connection ID; dữ liệu DB và URL callback giữ nguyên.
- [mcp_client.py](../plugins/mcp_client.py): kết nối, lấy schema theo allowlist và gọi tool qua `mcp==2.4.0`, dùng chung cho Notion/Calendar. Adapter giữ tham số và cách trình bày riêng; tên/schema local tool, API và bước duyệt giữ nguyên. Không thêm dữ liệu DB hoặc thay OAuth.
- [Notion MCP](mcp_notion.md): đọc/tìm và tạo bản nháp Notion, tương thích dữ liệu cũ.
- [Google Calendar MCP](google-calendar-mcp.md): OAuth Google, hai tool, phân trang, reminder, approval/resume và schema DB.
- [test_plugins.py](../tests/test_plugins.py), [test_google_calendar.py](../tests/test_google_calendar.py): fixture DB/HTTP và graph thật trong RAM; không thay token hoặc dữ liệu tài khoản thật.
- [test_mcp_client.py](../tests/test_mcp_client.py): kiểm tra giao tiếp SDK chung, JSON/SSE, schema hash, phân trang tool, approval và lỗi/timeout.
- [test_plugin_auth.py](../tests/test_plugin_auth.py): OAuth chung, state cũ, tách user/provider và phạm vi Disconnect.
- [test_summary_flow.py](../tests/test_summary_flow.py): giữ kết quả Calendar trong batch có summary.
- [test_plugins_ui.js](../tests/test_plugins_ui.js): UI connect/decision và phản hồi cũ khi đổi tài khoản.

Chạy `TESTING=1`, tắt tracing, rồi `python -m unittest discover -s tests -q` và `node --test tests/test_upload_stream.js tests/test_plugins_ui.js`. Ngày 23/12/2026: 43 test plugin/OAuth đạt; 25 test Node đạt. Toàn bộ 290 test Python có 283 đạt, 6 skip MongoDB thật và 1 lỗi timing ở test heartbeat upload; lỗi cũng tái hiện với các module OAuth trước refactor. Không sửa phần upload trong đợt này. Chưa kiểm tra OAuth/model trên tài khoản thật. Chi tiết tại tài liệu Calendar ở trên.
