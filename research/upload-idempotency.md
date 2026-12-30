> Ghi chép phiên bản trước khi chuyển sang Celery. Tiến trình SSE hiện nhận mốc từ Redis Streams của worker riêng và xác nhận kết quả trong job_reloading. Luồng, schema, retry, migration và kiểm thử hiện tại nằm trong [tài liệu Celery upload](celery-upload.md).

# Chống upload tài liệu trùng

## Chính sách và luồng

Trong cùng user/chat/project, tên file gốc và SHA-256 của **byte file** tạo thành khóa nhận diện. Chọn lại đúng file dùng cùng `document_id`; thay tên, byte, chat hoặc uploader tạo tài liệu khác. Hash được tính trước RAG, không OCR, chia chunk, embedding hay gọi model. File vẫn cần truyền lên server để kiểm chứng byte. Áp dụng cho `DOCUMENT_EXTENSIONS`; ảnh dùng luồng cũ.

1. [api/documents.py](../api/documents.py) kiểm tra quyền rồi tính hash.
2. [upload_jobs.py](../services/documents/upload_jobs.py) upsert theo khóa unique để tạo/lấy ID. Completed trả kết quả lưu qua SSE; request khác đang xử lý trả JSON HTTP 409. Không khởi chạy pipeline thứ hai.
3. Request được chạy dùng lại `rag_generator()` và queue/heartbeat SSE cũ. Khóa xử lý có hạn 90 giây, gia hạn mỗi 15 giây trong lúc chạy; đóng stream không hủy công việc đã bắt đầu.
4. Khi người dùng gửi lại file sau gián đoạn và khóa cũ đã hết hạn, request nhận lại cùng ID. [SummaryJobStore](../services/documents/summary_jobs.py) và [summarize_documents()](../services/documents/summarization.py) hiện có dùng final cache/checkpoint và xử lý phần thiếu.
5. [rag.py](../services/documents/rag.py) dùng nguyên vòng `store.add_documents()` theo batch. Không tự đặt ID chunk/summary, kiểm tra khóa từng batch hoặc dọn bản ghi obsolete. Lỗi giữ file/checkpoint; file được ghi qua file tạm rồi đổi tên.

`process()` truyền trực tiếp bản ghi `upload_job` vào `_run_rag_upload()`, rồi vào `add_document_to_rag()`. API vẫn kiểm tra khóa ở các stage, trước thay file, đăng ký project và publish; RAG không thêm kiểm tra từng batch. Có bản ghi upload thì giữ checkpoint khi lỗi; caller không quản lý upload để `upload_job=None`. Không truyền cờ xử lý hoặc callback kiểm tra khóa qua nhiều lớp.

Server **không tự tìm hoặc chạy tiếp công việc sau restart**. Frontend **không tự khôi phục upload sau reload**. Không có API status, polling hoặc marker upload trong localStorage. Người dùng chọn lại file để kích hoạt lại, hoặc dùng tool tóm tắt hiện có cho tài liệu đã lưu. SSE mất terminal result báo chưa xác nhận kết quả như trước.

## MongoDB và quyền

Collection `upload_jobs` chỉ lưu nhận diện, kết quả và khóa chống chạy đồng thời. Không sửa schema `summary_jobs`/`summary_job_checkpoints`.

| Trường | Kiểu | Mục đích |
|---|---|---|
| `_id` | ObjectId | Khóa chính |
| `user_id`, `thread_id`, `project_id` | string | Phạm vi; vắng chuẩn hóa thành chuỗi rỗng |
| `filename`, `content_sha256` | string | Tên gốc và hash hex |
| `document_id`, `file_path` | string | ID ổn định và đường dẫn để dọn file |
| `status` | string | queued/running/completed/partial/error; interrupted khi chuyển project |
| `result`, `error` | object/null, string/null | Kết quả và lỗi |
| `worker_token`, `lease_until` | string, datetime | Khóa có thời hạn trong lúc xử lý |
| `created_at`, `updated_at`, `expires_at` | datetime UTC | Tạo/cập nhật; hạn dùng tùy loại chat |

Unique index trên `(user_id, thread_id, project_id, filename, content_sha256)` và `document_id`; TTL index `expires_at` với `expireAfterSeconds=0`. Không lưu stage hoặc event để phục hồi giao diện. Trường/index theo dõi tiến trình từ bản thử nghiệm trước, nếu có, không còn được dùng; code không tự xóa dữ liệu DB ứng dụng.

Xóa file/chat/project/user dọn bản ghi upload tương ứng và thu hồi worker. Chuyển chat vào project cập nhật phạm vi, thu hồi worker cũ. Tool tóm tắt hoàn tất bản partial cập nhật kết quả upload để lần gửi lại trả cache.

An chọn lại cùng file trong cùng chat dùng ID của An. Bình không được upload vào chat riêng của An dù biết thread ID. Trong cùng chat project, An và Bình là editor có khóa nhận diện riêng theo user; viewer vẫn bị chặn upload. Quyền đọc tài liệu project giữ nguyên.

Nhận diện chống trùng chỉ áp dụng cho các upload đã có bản ghi trong `upload_jobs`. File cũ chưa có bản ghi không được tự quét hoặc gắn với ID cũ; nếu gửi lại, nó được tạo bản ghi upload mới. Dữ liệu cũ đang lưu không bị thay đổi.

## Kiểm tra và giới hạn

[test_upload_idempotency.py](../tests/test_upload_idempotency.py) kiểm tra gửi lại không chạy RAG/LLM, cùng tên khác byte, request đồng thời trả 409, đóng stream, retry lỗi indexing, gửi lại sau khóa hết hạn, token cũ và hai user. [test_upload_stream.js](../tests/test_upload_stream.js) giữ nguyên hành vi frontend trước khi thêm phục hồi giao diện.

Test dùng MongoDB giả lập, Chroma in-memory, model/embedding giả; chưa kiểm chứng MongoDB thật, trình duyệt hoặc proxy production. Crash sau model response nhưng trước checkpoint vẫn có thể phải gọi lại phần đó. Lease và kiểm tra quyền trước ghi không phải transaction xuyên MongoDB/filesystem/Chroma.

Theo yêu cầu bỏ khối xử lý ID Chroma: retry sau khi lần trước đã ghi một phần hoặc toàn bộ bản ghi RAG không còn được chống trùng ở Chroma. Bản tóm tắt vẫn lấy từ cache nhưng `add_documents()` có thể thêm chunk/summary mới; nhiều summary cùng document_id khiến `publish_document()` báo lỗi. Test ghi nhận rõ giới hạn này. Upload đã completed vẫn trả cache và không chạy lại RAG.

Sau khi bỏ backfill: **258 test Python, 252 đạt và 6 skip** do chưa cấu hình MongoDB thật; **19 test JavaScript đạt ở lần kiểm tra trước**. Compile Python, catalog tiếng Việt và 119 link tài liệu tương đối đều hợp lệ. Nội dung `app.py` và `static/js/chat.js` đã trở về trước thay đổi; không còn vòng tự khôi phục, status API hoặc mã phục hồi giao diện upload.
