# Đăng ký công cụ Agent

## Mục đích và phạm vi

[`tools.py`](../tools.py) là facade tương thích và chứa danh sách `tools` gồm 14 công cụ mặc định. Tool thử nghiệm `calculator` đã được gỡ khỏi implementation, import và danh sách đăng ký; không còn thực thi biểu thức Python bằng `eval()` trong công cụ chung. [`agent_tools/general.py`](../agent_tools/general.py) hiện cung cấp `web_search`.

## Luồng xử lý và logic

1. [`chat_stream()`](../api/chat.py) kiểm tra quyền cuộc chat/project, thiết lập context của người gửi và chọn agent bằng `get_agent()`.
2. [`build_agent()`](../agent.py) sao chép danh sách `tools`; nếu người gửi bật Notion, bổ sung tool được server hỗ trợ từ [`agent_tools/notion.py`](../agent_tools/notion.py): `search_notion`, `read_notion_page`, `prepare_notion_page`, `prepare_notion_append`. Cùng một danh sách `active_tools` được truyền cho `bind_tools()` và `ToolNode`.
3. Model chọn công cụ từ danh sách được cung cấp. `ToolNode` thực thi công cụ; graph quay lại model hoặc trả trực tiếp kết quả tóm tắt/ảnh theo `route_after_tools()`.

Các câu hỏi tính toán vẫn có thể được model trả lời bằng văn bản; hệ thống không cung cấp công cụ calculator riêng để thực thi phép tính.

## Phân quyền

Việc gỡ tool thử nghiệm không đổi quyền các công cụ còn lại. Ví dụ An là editor và Bình là viewer trong cùng một project và cuộc chat: cả hai truy xuất dữ liệu project theo membership; An có thể sửa project memory và tạo ảnh, Bình bị chặn các thao tác đó.

- [`update_project_fact()` và `forget_project_fact()`](../agent_tools/project_memory.py) kiểm tra `can_edit_project()`, kết quả truy xuất của lượt hiện tại và version.
- [`check_image_permissions()`](../services/images/image_generation.py) yêu cầu quyền editor/owner cho thao tác tạo/chỉnh sửa ảnh trong project.
- [`draft()` và `decide()`](../services/integrations/plugin_actions.py) gắn bản nháp Notion với tài khoản người gửi và yêu cầu duyệt trước khi ghi ra dịch vụ ngoài.
- `read()` trong cùng module thực hiện tìm/đọc trực tiếp, dùng kết nối của người gửi và kiểm tra lại quyền trước/sau remote call. An và Bình cùng chat project vẫn dùng token riêng; Bình chưa kết nối không dùng được Notion của An. Câu trả lời và checkpoint trong chat project có thể chia sẻ nội dung An đã đọc cho Bình.

Ví dụ “Tìm trang Kế hoạch chatbot rồi tóm tắt”: `search_notion` trả các ứng viên, `read_notion_page` đọc trang được xác định phù hợp, model viết tóm tắt trong cùng lượt. Nhiều ứng viên chưa rõ thì hỏi người dùng chọn. Search yêu cầu 10 kết quả khi schema hỗ trợ `page_size`; phần nội dung mỗi lần đọc giới hạn 12.000 ký tự và có thông báo nếu cắt. Chi tiết luồng và giới hạn tại [Notion MCP](mcp_notion.md#95-tìm-trang-đọc-và-tóm-tắt-trong-cùng-một-lượt).

## DB, API và cấu hình

Không thay đổi API, cấu hình, collection, trường, index hoặc dữ liệu cũ; không cần migration. Lịch sử và checkpoint cũ được giữ nguyên. Process ứng dụng đang chạy cần nạp lại code để tạo agent từ danh sách mới, vì `get_agent()` cache graph trong bộ nhớ process.

## Kiểm tra và giới hạn

- Kiểm tra import `tools` và `agent_tools.general`; danh sách mặc định phải giữ đủ 14 công cụ còn lại, không xuất thuộc tính calculator.
- [`ImageToolsTests`](../tests/test_image_tools.py) có các kiểm tra `test_project_chat_only_member_cannot_generate_but_editor_can` và `test_repeated_image_request_in_same_turn_does_not_call_provider`.
- [`test_stream_binds_tools_to_sender_and_emits_private_draft_event`](../tests/test_plugins.py) kiểm tra việc gắn tool Notion với người gửi trong cuộc chat chung.
- Cùng module có test tìm → đọc một trang → trả bản tóm tắt qua SSE (model giả lập), read-only discovery, hai token trong cùng chat, đổi quyền/kết nối giữa lúc đọc, giới hạn nội dung và lỗi MCP. Đọc không tạo draft; ghi vẫn cần duyệt.
- [`FrontendAssetTests`](../tests/test_frontend_assets.py) kiểm tra app import và các route/asset giao diện.

Các kiểm tra dùng mock không xác nhận hoạt động của provider thật. Việc gỡ công cụ thử nghiệm chưa bổ sung chính sách chống prompt injection, kiểm tra nội dung memory, quota hoặc bộ lọc stream.

### Kết quả xác minh khi gỡ calculator

- Python 3.12.10 import thành công `tools` và `agent_tools.general`; 14 công cụ còn lại giữ nguyên tên và thứ tự so với code trước thay đổi. Hai module không còn export calculator và không còn gọi `eval()`.
- Cả 10 link tương đối trong tài liệu này trỏ tới file tồn tại; `git diff --check` không báo lỗi.
- Lệnh `python -B -m unittest tests.test_image_tools tests.test_plugins tests.test_frontend_assets -q` chạy thành công 4 test của `FrontendAssetTests`; hai module test ảnh và Notion không import được do môi trường thiếu `mongomock`. Kết quả chung của lệnh là lỗi dependency, chưa xác minh được hai module đó.

### Kết quả bổ sung tìm/đọc Notion ngày 2026-12-21

Môi trường test đã có đủ phụ thuộc: 25 test Notion/giao diện đạt; toàn repo 266 test, 260 đạt và 6 skip MongoDB thật. Compile Python, catalog tiếng Việt và link tương đối hợp lệ. MCP và model trong kiểm tra là fixture, chưa thử kết nối Notion của Tit hoặc model thật. Chi tiết tại [kết quả xác minh Notion MCP](mcp_notion.md#144-kết-quả-xác-minh-bổ-sung-tìmđọc-ngày-2026-12-21).
