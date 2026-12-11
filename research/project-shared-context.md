# Ngữ cảnh dùng chung trong Project

## Mục đích và phạm vi

Mọi chat thuộc cùng Project dùng chung tài liệu, ảnh, các quyết định đã lưu và một phần lịch sử chat gần đây. Không còn luồng chọn chế độ: giao diện không có dropdown, API không đọc cấu hình mode, MongoDB không lưu trường mode cho Project mới và agent không truyền ContextVar cho mode.

Memory cá nhân và personalization cá nhân không được dùng trong chat Project. Chat cá nhân ngoài Project giữ hành vi cũ. Không triển khai các guardrails khác trong thay đổi này.

## Luồng xử lý và nghiệp vụ

1. [`chat_stream()`](../api/chat.py) kiểm tra quyền truy cập conversation và membership Project, rồi đọc instructions của Project.
2. [`build_project_context()`](../services/chat/project_context.py) lấy message từ các chat khác cùng `project_id`, bổ sung Project memory phù hợp. Thread hiện tại được loại khỏi bước này vì LangGraph đã có lịch sử riêng của thread.
3. [`_apply_chat_context()`](../api/chat.py) và [`set_current_project(project_id)`](../agent_tools/context.py) truyền phạm vi Project xuyên suốt SSE bằng `contextvars.copy_context()`. Không còn đối số chọn mode.
4. [`build_agent()` / `chatbot_node()`](../agent.py) truyền Project Instructions dưới nhãn `project_preferences` và Project context dưới nhãn `project_context`, tách khỏi system message; bỏ qua personalization cá nhân. Quy tắc chung trong [`SYSTEM_PROMPT`](../prompts/agent.py) yêu cầu chỉ dùng dữ liệu của Project. Xem [cách phân biệt chỉ dẫn và dữ liệu nguồn](prompt-injection.md).
5. [`search_uploaded_documents()`, `_summarize_upload()`, `analyze_uploaded_image()`](../agent_tools/documents.py) và [`_resolve_image()`](../agent_tools/images.py) truyền `project_id` tới RAG. Agent dùng toàn Project, không thu hẹp về chat hiện tại theo cấu hình người dùng.
6. [`_allow_personal_memory()`](../agent_tools/memory.py) trả `False` trong mọi chat Project, chặn cả đọc, ghi, sửa và xóa memory cá nhân. Khi rời Project, personal memory hoạt động bình thường.
7. [`remember_project_fact()`, `search_project_facts()`, `update_project_fact()`, `forget_project_fact()`](../agent_tools/project_memory.py) dùng Project memory, giữ nguyên kiểm tra quyền, ID, version và yêu cầu tìm đúng memory trong lượt hiện tại trước khi sửa/xóa.

Các bộ lọc service theo thread trong [`_scope_candidates()`, `get_image_record()`](../services/documents/rag.py) vẫn phục vụ caller cần lấy đúng tài nguyên. Ví dụ [`get_image_file()`](../api/documents.py) chỉ trả ảnh đúng thread trong URL. Cờ nội bộ `current_chat_only` của service không phải chế độ của Project và không được lấy từ cấu hình user/Project.

## Phân quyền: An và Bình

Giả sử An là owner/editor và Bình là thành viên `chat_only` đã accept lời mời trong cùng Project P, kể cả khi cả hai nhắn trong cùng chat T1:

| Thao tác | An | Bình |
|---|---|---|
| Hỏi về file/ảnh đã upload từ chat T2 thuộc P | Được đọc | Được đọc |
| Dùng ngữ cảnh chat khác và memory chung của P | Được | Được |
| Ghi/sửa/xóa Project memory, upload hoặc tạo/sửa ảnh | Được theo quyền hiện có | Bị từ chối |
| Đọc/ghi personal memory bằng tool trong T1 | Bị chặn | Bị chặn |
| Dùng dữ liệu cá nhân hoặc dữ liệu Project khác làm nguồn của P | Không được | Không được |

[`get_membership()`, `can_edit_project()`, `create_project_memory()`](../storage/projects.py) vẫn là căn cứ phân quyền backend. Không thay đổi quyền thành viên, Notion, việc chia sẻ file hoặc chủ sở hữu chat.

## DB, API và giao diện

- Collection `projects`: [`create_project()`](../storage/projects.py) tạo `_id: ObjectId`, `owner_id: ObjectId`, `name`, `description`, `instructions` kiểu chuỗi, `created_at` và `updated_at` kiểu datetime. Không còn ghi `memory_mode`.
- [`update_project()`](../storage/projects.py) chỉ cập nhật `name`, `description`, `instructions` và timestamp; trường khác bị bỏ qua theo quy ước hiện có. Payload cũ gửi `memory_mode` không kích hoạt hành vi hay lưu lại trường đó.
- `POST /api/projects`, `PATCH /api/projects/{project_id}` giữ endpoint và kiểm tra quyền tại [`api/projects.py`](../api/projects.py). Các collection, khóa, index và ràng buộc khác không đổi.
- Không tạo hoặc chạy migration. Người dùng tự xóa Project cũ trên DB; thay đổi này không xóa dữ liệu thật và không dọn trường cũ trong những document còn tồn tại.
- [`home()`](../api/pages.py) không truyền danh sách/default mode vào template. [`templates/index.html`](../templates/index.html) bỏ dropdown, hiển thị mô tả dữ liệu dùng chung và chuyển autofocus sang tên Project.
- [`updateProjectWorkspace()`, `editProjectSettings()`, `saveProjectSettings()`](../static/js/chat.js) không đọc, chọn hoặc gửi mode. Bản dịch liên quan được cập nhật trong [`messages.po`](../locales/vi/LC_MESSAGES/messages.po).
- [`static/css/chat.css`](../static/css/chat.css) bỏ selector dành riêng cho dropdown và gợi ý chọn mode.
- [`config.py`](../config.py) bỏ các hằng số lựa chọn/default mode. Giữ `PROJECT_CONTEXT_THREADS`, `PROJECT_CONTEXT_MESSAGES`, `MAX_PROJECT_CONTEXT_CHARS`, `MEMORY_TOP_K` và các giới hạn hiện có.

## Kiểm tra

- [`ProjectSharedContextTests`](../tests/test_project_shared_context.py): Project mới không lưu mode; cập nhật không bật lại mode; hai user cùng chat không đọc/ghi/sửa/xóa personal memory; rời Project dùng lại personal memory; Project memory chia sẻ đúng quyền; context từ chat khác không lẫn dữ liệu cá nhân hoặc Project khác. Mongo dùng `mongomock`, embedding giả lập, không dùng DB/model thật.
- [`tests/test_rag_pipeline.py`](../tests/test_rag_pipeline.py): tài liệu khác chat, khác uploader trong cùng Project vẫn được tìm thấy; dữ liệu cá nhân/Project khác bị loại.
- [`tests/test_image_tools.py`](../tests/test_image_tools.py): `_resolve_image()` đọc ảnh ở chat khác cùng Project; chặn Project khác; bộ lọc kỹ thuật theo thread vẫn hoạt động cho API phục vụ ảnh.
- [`tests/test_upload_summary_resume.py`](../tests/test_upload_summary_resume.py): tiếp tục tóm tắt và scope Project sau khi bỏ tham số mode.
- [`tests/test_i18n.py`](../tests/test_i18n.py), [`tests/test_frontend_assets.py`](../tests/test_frontend_assets.py): trang render mô tả chung bằng tiếng Việt/Anh và không còn input chọn mode.
- [`tests/test_projects.py`](../tests/test_projects.py): hồi quy quyền Project và thông báo.

Lệnh chuẩn:

```powershell
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
node --check static/js/chat.js
git diff --check
```

Kết quả xác minh ngày 2026-12-10: bộ ứng dụng chạy 168 test, 164 thành công và 4 test MongoDB tích hợp được skip vì chưa đặt `SUMMARY_TEST_MONGOD`; bộ RAG evaluation chạy 29 test thành công. `node --check static/js/chat.js` thành công. Môi trường kiểm thử sử dụng Python tại `.cache/rag-test-venv/Scripts/python.exe` và các dependency đã có trong `.cache`, với `TESTING=1` và tracing tắt.

## Giới hạn

Dùng chung context không có nghĩa model luôn nạp toàn bộ lịch sử. Builder vẫn chọn số thread/message gần đây và giới hạn ký tự; RAG chọn bằng ngưỡng tương đồng. Thay đổi không xóa các câu trả lời cũ đã chứa dữ liệu cá nhân, không gộp checkpoint của các thread, không thay đổi job tóm tắt và không bổ sung realtime streaming câu trả lời giữa nhiều trình duyệt.

Kiểm thử tự động xác minh logic bằng dữ liệu giả lập; cần phân biệt với kiểm chứng model thật, DB triển khai và thao tác UI trong trình duyệt.
