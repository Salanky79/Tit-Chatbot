# Stream stage khi thêm tài liệu vào RAG

## Mục đích

Hiển thị công việc server đang bắt đầu xử lý trong tab upload, thay vì chỉ đợi một JSON cuối. Dùng duy nhất `POST /api/upload`, không có phần trăm, thanh tiến độ, số nhóm hoặc tầng map-reduce. Không đổi nội dung tóm tắt, embedding, chunk, batching hoặc kết quả tìm kiếm.

## Code và luồng xử lý

- [api/documents.py](../api/documents.py): `upload_document()` kiểm tra định dạng, ảnh và quyền trước khi mở stream; `_upload_events()` nối sự kiện từ threadpool sang SSE; `_process_upload()` thực hiện lưu file, ingestion, đăng ký Project, publish và rollback.
- [services/documents/rag.py](../services/documents/rag.py): `add_document_to_rag(..., on_stage=None)` nhận callback tùy chọn. Caller nội bộ/evaluation không truyền callback vẫn nhận kết quả như trước. `publish_document()` tiếp tục là điểm công bố `ready=True`.
- [static/js/chat.js](../static/js/chat.js): `sendMessage()` gọi cùng API; `readUploadStream()` dùng `parseSSEPart()` để đọc các frame; `finishUploadProgress()` phân biệt hoàn tất, partial và lỗi.
- [static/css/chat.css](../static/css/chat.css): `.upload-finished` dừng hiệu ứng chờ; `.upload-status-icon` và `.upload-error` hiển thị partial/lỗi, không dùng dấu hoàn tất.
- [locales/vi/LC_MESSAGES/messages.po](../locales/vi/LC_MESSAGES/messages.po): bản dịch trạng thái. Dùng lại locale theo request từ [LocaleMiddleware](../services/localization/i18n.py), được threadpool sao chép vào pipeline xử lý.

Stage được phát **ngay trước** bước tương ứng:

| Stage | Công việc bắt đầu |
|---|---|
| `saving` | Ghi file đã nhận xuống thư mục upload |
| `extracting` | Đọc nội dung tài liệu, gồm OCR PDF khi cần |
| `chunking` | Chia nội dung thành chunks theo cấu hình hiện có |
| `summarizing` | Gọi nguyên pipeline single/map-reduce/final hiện có |
| `indexing` | Lấy vectorstore/model, embedding và ghi Chroma |
| `registering` | Đăng ký file Project, chỉ có khi upload vào Project |
| `publishing` | Công bố tài liệu text sẵn sàng truy xuất, chỉ có khi summary hoàn tất |

Upload ảnh chỉ có `saving`, `indexing`, và `registering` nếu thuộc Project; không chạy stage đọc/chia/tóm tắt tài liệu. Việc thêm `document_id` vào kết quả ảnh cho phép frontend giữ đúng ID ảnh đính kèm.

## API và sự kiện

Form giữ nguyên: `file`, `thread_id`, `is_temporary`, `project_id`. Sau kiểm tra thành công, response là HTTP 200, `Content-Type: text/event-stream`, `Cache-Control: no-store`, `X-Accel-Buffering: no`.

```text
data: {"stage": "saving"}

data: {"stage": "extracting"}

data: {"stage": "summarizing"}

data: {"result": {"success": true, "status": "completed", "source": "...", "document_id": "...", "message": "..."}}

```

Ví dụ trên lược bỏ các stage còn lại. Mỗi kết nối có queue riêng và đúng một `result` cuối:

- `completed`: file được ghi và đăng ký thành công; với tài liệu text, summary đã được publish. Frontend có thể gửi tiếp câu hỏi đính kèm.
- `partial`: hết quota theo logic hiện có; file, chunks và checkpoint được giữ, summary chưa ready. Frontend hiện thông báo và giữ câu hỏi, không tự gửi chat hoặc retry upload. Người dùng có thể yêu cầu tóm tắt lại bằng tool cũ.
- `error`: xử lý thất bại; giữ quy tắc rollback hiện có, gồm giữ file nếu `RagCleanupError` báo rollback không thành công. Frontend hiện lỗi, không gửi chat tiếp.

Lỗi định dạng/quyền/ảnh không hợp lệ trước stream vẫn trả JSON cùng HTTP 4xx tương ứng; lỗi chuẩn bị ngoài dự kiến trả HTTP 500. Khi headers SSE đã gửi, lỗi/partial nằm trong `result`, không đổi HTTP thành 500/202. Client cũ dùng `response.json()` phải chuyển sang đọc stream; không duy trì chế độ JSON thành công riêng.

Trong lúc xử lý lâu, `_upload_events()` gửi comment `: keep-alive` sau 15 giây không có event. Comment không phải stage. Không có cấu hình phần trăm hoặc dependency mới cho tính năng.

## Vòng đời kết nối và giao diện

Pipeline blocking chạy một lần trong threadpool hiện có. `_upload_tasks` giữ tham chiếu tới các task đang chạy, bỏ tham chiếu khi xong; đây là trạng thái RAM, không phải kho job. Đóng stream không hủy pipeline đã bắt đầu: pipeline tiếp tục tới kết quả hoặc rollback; callback ngừng đưa event vào queue của kết nối đã đóng.

Frontend xử lý frame bị cắt giữa các network chunk, UTF-8, heartbeat và frame cuối không có dòng trống. Nếu EOF không có `result` hoặc mạng lỗi, giao diện báo không xác nhận được kết quả, không tự gửi lại file. Stage chỉ cập nhật khi user, thread và Project vẫn đúng với lúc bắt đầu; kết quả của chat cũ không tự gửi vào chat mới.

## Quyền truy cập

Giữ nguyên `_can_access_conversation()` và kiểm tra membership/owner/editor tại [api/dependencies.py](../api/dependencies.py) và [storage/projects.py](../storage/projects.py). Không có room Socket.IO hoặc API đăng ký theo dõi upload.

Ví dụ An là editor, Bình là viewer của cùng Project và cùng mở một chat: An được upload và chỉ request/tab của An nhận stage; Bình không nhận stream của An. Bình tự upload bị 403 trước khi lưu file. Sau publish, cả hai truy xuất tài liệu theo quyền Project hiện có. Với chat cá nhân của An, Bình không được upload vào chat đó dù biết cùng `thread_id`.

## DB và dữ liệu cũ

Không thêm collection, cột/trường, khóa, ràng buộc hoặc index; không có migration/backfill. Giữ metadata Chroma và `ready`, `project_files`, `summary_jobs`, `summary_job_checkpoints` hiện có. Callback và stage không được ghi vào metadata hay lịch sử chat.

Checkpoint/cache và resume tiếp tục dùng [SummaryJobStore](../services/documents/summary_jobs.py), [summarize_documents()](../services/documents/summarization.py) và [_summarize_upload()](../agent_tools/documents.py). Tài liệu/summary đã lưu trước thay đổi không cần xử lý lại. Xem [luồng RAG và resume](document-summary-rag.md).

## Kiểm tra

- [UploadProgressTests](../tests/test_upload_progress.py): thứ tự stage và result, stage/heartbeat đến trước khi summary xong, HTTP SSE và lỗi JSON, partial chưa searchable, rollback, ảnh bỏ qua summary, đăng ký Project trước publish, hai queue riêng và pipeline hoàn tất sau disconnect.
- [UploadPublicationTests](../tests/test_rag_pipeline.py): rollback, giữ file khi cleanup lỗi và viewer bị chặn trước ghi file. [UploadSummaryResumeTests](../tests/test_upload_summary_resume.py): giữ checkpoint và tiếp tục phần thiếu, cache, cô lập hai user và chia sẻ Project.
- [test_upload_stream.js](../tests/test_upload_stream.js): chạy chính `readUploadStream()`/`finishUploadProgress()` của frontend với frame phân mảnh, UTF-8, partial/error, EOF thiếu result, mất kết nối và HTTP 403; chạy `sendMessage()` để xác nhận partial giữ câu hỏi và đổi chat/tài khoản bỏ qua upload cũ.
- [collect_upload()](../tests/rag_support.py) đọc stream trong cùng event loop của worker để test không kết thúc loop trước khi ingestion chạy.

```powershell
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
python -m unittest discover -s evaluation/rag_tradeoff/tests -q
node --check static/js/chat.js
node --test tests/test_upload_stream.js
```

Kết quả kiểm tra ngày 2026-12-12: bộ ứng dụng chạy 196 test, thành công với 4 test MongoDB thật được bỏ qua vì chưa đặt `SUMMARY_TEST_MONGOD`; hai bộ đánh giá RAG lần lượt 29 và 20 test thành công; 9 test Node thành công. Kiểm tra cú pháp JavaScript, catalog bản dịch và link Markdown tương đối cũng thành công. Dependency kiểm thử còn thiếu được cài vào `.cache/test-deps` của workspace; không đổi requirements hay môi trường Python toàn cục. Các suite Python được chạy bằng cách thêm thư mục này vào cuối `sys.path` trước khi gọi `unittest`, để tiếp tục dùng dependency hiện có của môi trường.

Các test upload dùng Chroma trong bộ nhớ, embedding rẻ cố định và model được mock. Chưa kiểm chứng OCR/LLM thật hoặc streaming qua reverse proxy production trong lần triển khai này.

## Giới hạn

Stream bắt đầu sau khi FastAPI đã nhận multipart và API đã kiểm tra quyền/định dạng; không đo tiến trình truyền byte từ trình duyệt. Mỗi stage có thể kéo dài trong khi LLM retry, OCR hoặc model embedding đang nạp; heartbeat chỉ duy trì kết nối.

Không khôi phục stream sau reload, không đảm bảo công việc tiếp tục qua restart/crash server, không broadcast cho thành viên/tab khác và không bổ sung stream khi tool tiếp tục summary sau quota. Reverse proxy cần cho phép SSE không buffering; header ứng dụng không thay thế việc kiểm tra cấu hình hạ tầng thực tế.
