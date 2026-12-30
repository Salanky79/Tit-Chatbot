> Ghi chép phiên bản trước khi chuyển sang Celery. Tiến trình SSE hiện nhận mốc từ Redis Streams của worker riêng và xác nhận kết quả trong job_reloading. Luồng, schema, retry, migration và kiểm thử hiện tại nằm trong [tài liệu Celery upload](celery-upload.md).

# Stream stage và tiến độ ước lượng khi thêm tài liệu vào RAG

## Mục đích

Hiển thị công việc server đang bắt đầu xử lý trong tab upload, thay vì chỉ đợi một JSON cuối. Dùng duy nhất `POST /api/upload`; backend gửi mốc % cố định của stage, frontend tăng % ước lượng theo thời gian giữa các mốc. Cách này gọi là **tiến độ ước lượng theo thời gian** (time-based estimated progress). Có dấu `≈` và tooltip "Estimated progress"; không đếm nhóm/tầng map-reduce và không thêm thanh tiến độ. Không đổi nội dung tóm tắt, embedding, chunk, batching hoặc kết quả tìm kiếm.

## Code và luồng xử lý

Tài liệu có [nhận diện file gửi lại](upload-idempotency.md) trước RAG, dùng lại ID/job cũ. Completed trả cache qua SSE; request đang chạy trả HTTP 409. Vẫn dùng queue và `rag_generator()` hiện có.

- [api/documents.py](../api/documents.py): `upload_document()` kiểm tra định dạng, ảnh và quyền trước khi mở stream; `rag_generator()` nối sự kiện từ threadpool sang SSE; `_run_rag_upload()` thực hiện lưu file, ingestion, đăng ký Project, publish và rollback. Trong generator, `process()` chạy pipeline qua threadpool với `on_stage=write_progress`; `write_progress()` chuyển stage sang event loop, còn `enqueue()` đưa event vào queue của request.
- [config.py](../config.py): `RAG_UPLOAD_STAGE_PERCENT` chứa mốc % của từng stage. `write_progress()` trong `rag_generator()` đọc trực tiếp mapping này để tạo event. `UPLOAD_PROGRESS_INTERVAL_MS=500` và `UPLOAD_PROGRESS_TIME_SECONDS=45` điều chỉnh tốc độ cập nhật và đường cong ước lượng của frontend.
- [api/pages.py](../api/pages.py), [templates/index.html](../templates/index.html): `home()` truyền `upload_progress_settings` vào thuộc tính `data-upload-progress` của script chat. `uploadProgressSettings` trong JavaScript đọc JSON này; không khai báo lặp lại các mốc % trong JavaScript.
- [services/documents/rag.py](../services/documents/rag.py): `add_document_to_rag(..., on_stage=None, upload_job=None)` nhận callback báo tiến trình và bản ghi upload để giữ checkpoint khi lỗi. Vòng ghi batch giữ như cũ, không đặt ID chunk/summary, kiểm tra khóa từng batch hoặc dọn obsolete. Caller nội bộ/evaluation không quản lý upload dùng mặc định `None`. `publish_document()` tiếp tục là điểm công bố `ready=True`.
- [static/js/chat.js](../static/js/chat.js): `sendMessage()` gọi cùng API; `readUploadStream()` dùng `parseSSEPart()` để đọc các frame; `updateUploadProgress()` tăng % ước lượng bằng timer; `finishUploadProgress()` dừng timer và phân biệt hoàn tất, partial và lỗi.
- [static/css/chat.css](../static/css/chat.css): `.upload-finished` dừng hiệu ứng chờ; `.upload-status-icon` và `.upload-error` hiển thị partial/lỗi, không dùng dấu hoàn tất.
- [locales/vi/LC_MESSAGES/messages.po](../locales/vi/LC_MESSAGES/messages.po): bản dịch trạng thái. Dùng lại locale theo request từ [LocaleMiddleware](../services/localization/i18n.py), được threadpool sao chép vào pipeline xử lý.

Stage được phát **ngay trước** bước tương ứng:

| Stage | % mặc định | Công việc bắt đầu |
|---|---:|---|
| `saving` | 0 | Ghi file đã nhận xuống thư mục upload |
| `extracting` | 10 | Đọc nội dung tài liệu, gồm OCR PDF khi cần |
| `chunking` | 25 | Chia nội dung thành chunks theo cấu hình hiện có |
| `summarizing` | 30 | Gọi nguyên pipeline single/map-reduce/final hiện có |
| `indexing` | 75 | Lấy vectorstore/model, embedding và ghi Chroma |
| `registering` | 95 | Đăng ký file Project, chỉ có khi upload vào Project |
| `publishing` | 98 | Công bố tài liệu text sẵn sàng truy xuất, chỉ có khi summary hoàn tất |

Ví dụ, backend báo bắt đầu tóm tắt với 30%. Frontend có thể hiện `Đang tóm tắt tài liệu… — ≈ 31%`, `≈ 32%`... trong lúc chưa có sự kiện mới. Chờ lâu thì dừng tối đa 74%, ngay trước mốc indexing 75%. Stage mới sẽ lấy mốc server gửi làm điểm bắt đầu, không làm % lùi. Publishing 98% chỉ được ước lượng tới 99%; chỉ kết quả `completed` có `percent=100`. `partial`/`error` dừng timer và giữ % ước lượng đang hiển thị.

Các số trung gian là ước lượng từ thời gian đã chờ, không đo khối lượng công việc hay thời gian còn lại. Chỉnh các giá trị trong `config.py`, khởi động lại server và tải lại trang; giữ đủ khóa stage, các mốc tăng dần trong khoảng 0–99, interval/timeSeconds dương.

`updateUploadProgress()` dùng cùng dạng đường cong với tiến trình tạo ảnh: `start + (limit - start) * (1 - exp(-elapsed / timeSeconds))`, trong đó `limit` thấp hơn mốc kế tiếp một điểm %. Mỗi 500 ms cập nhật giao diện; 45 giây là hằng số điều chỉnh tốc độ tăng, không phải timeout hoặc thời gian hoàn tất. Không bảo đảm hiện đủ mọi số nguyên nếu các bước hoàn tất nhanh. Các số trung gian được tính tại frontend, không phát thêm sự kiện SSE cho từng số.

Upload ảnh chỉ có `saving`, `indexing`, và `registering` nếu thuộc Project; không chạy stage đọc/chia/tóm tắt tài liệu. Việc thêm `document_id` vào kết quả ảnh cho phép frontend giữ đúng ID ảnh đính kèm.

## API và sự kiện

Giao diện cho phép chọn nhiều ảnh/tài liệu trong một lượt gửi, upload tuần tự qua các request riêng và chỉ gửi câu hỏi chung khi tất cả completed. Mỗi request vẫn xử lý một tệp với contract bên dưới. Xem [danh sách đính kèm, xử lý lỗi/partial và phạm vi truy xuất](multi-file-attachments.md).

Form giữ nguyên: `file`, `thread_id`, `is_temporary`, `project_id`. Sau kiểm tra thành công, response là HTTP 200, `Content-Type: text/event-stream`, `Cache-Control: no-store`, `X-Accel-Buffering: no`.

```text
data: {"stage": "saving", "percent": 0}

data: {"stage": "extracting", "percent": 10}

data: {"stage": "summarizing", "percent": 30}

data: {"result": {"success": true, "status": "completed", "percent": 100, "source": "...", "document_id": "...", "message": "..."}}

```

Ví dụ trên lược bỏ các stage còn lại. Mỗi kết nối có queue riêng và đúng một `result` cuối:

- `completed`: file được ghi và đăng ký thành công; với tài liệu text, summary đã được publish. Frontend có thể gửi tiếp câu hỏi đính kèm.
- `partial`: hết quota theo logic hiện có; file, chunks và checkpoint được giữ, summary chưa ready. Frontend hiện thông báo và giữ câu hỏi, không tự gửi chat hoặc retry upload. Người dùng có thể yêu cầu tóm tắt lại bằng tool cũ.
- `error`: tài liệu giữ file/checkpoint để gửi lại cùng ID; ảnh giữ rollback cũ. Frontend hiện lỗi, không gửi chat tiếp.

Lỗi định dạng/quyền/ảnh không hợp lệ trước stream vẫn trả JSON cùng HTTP 4xx tương ứng; lỗi chuẩn bị ngoài dự kiến trả HTTP 500. Khi headers SSE đã gửi, lỗi/partial nằm trong `result`, không đổi HTTP thành 500/202. Client cũ dùng `response.json()` phải chuyển sang đọc stream; không duy trì chế độ JSON thành công riêng.

Trong lúc xử lý lâu, `rag_generator()` gửi comment `: keep-alive` sau 15 giây không có event. Comment không phải stage và không làm tăng %. Không có dependency mới cho tính năng.

## Vòng đời kết nối và giao diện

Pipeline blocking chạy một lần trong threadpool hiện có. `_upload_tasks` giữ tham chiếu tới các task đang chạy, bỏ tham chiếu khi xong; đây là trạng thái RAM, không phải kho job. Đóng stream không hủy pipeline đã bắt đầu: pipeline tiếp tục tới kết quả; tài liệu giữ checkpoint khi lỗi, ảnh dùng rollback cũ; callback ngừng đưa event vào queue của kết nối đã đóng.

Frontend xử lý frame bị cắt giữa các network chunk, UTF-8, heartbeat và frame cuối không có dòng trống. `readUploadStream()` truyền `stage, percent` cho callback của `sendMessage()`; `updateUploadProgress()` thay timer stage cũ bằng timer của stage mới. `finishUploadProgress()` dừng timer, nhận 100% khi completed, giữ % ước lượng hiện tại khi partial/lỗi. Khối `finally` trong nhánh upload cũng dọn timer khi thoát sớm. Nếu EOF không có `result` hoặc mạng lỗi, giao diện báo không xác nhận được kết quả, không tự gửi lại file. Stage và mỗi tick timer đều kiểm tra user, thread và Project còn đúng với lúc bắt đầu; khi đổi ngữ cảnh timer dừng, không cập nhật màn hình của chat/tài khoản mới.

## Quyền truy cập

Giữ nguyên `_can_access_conversation()` và kiểm tra membership/owner/editor tại [api/dependencies.py](../api/dependencies.py) và [storage/projects.py](../storage/projects.py). Không có room Socket.IO hoặc API đăng ký theo dõi upload.

Ví dụ An là editor, Bình là viewer của cùng Project và cùng mở một chat: An được upload và chỉ request/tab của An nhận stage; Bình không nhận stream của An. Bình tự upload bị 403 trước khi lưu file. Sau publish, cả hai truy xuất tài liệu theo quyền Project hiện có. Với chat cá nhân của An, Bình không được upload vào chat đó dù biết cùng `thread_id`.

## DB và dữ liệu cũ

Collection `upload_jobs` bổ sung khóa unique theo user/chat/project/tên/hash byte, kết quả, khóa xử lý có thời hạn và TTL theo chat. Không lưu stage/event để phục hồi giao diện; không có status API hoặc vòng tự khởi động lại công việc. Schema tại [upload-idempotency.md](upload-idempotency.md). Giữ `summary_jobs`/`summary_job_checkpoints` hiện có.

Checkpoint/cache và resume tiếp tục dùng [SummaryJobStore](../services/documents/summary_jobs.py), [summarize_documents()](../services/documents/summarization.py) và [_summarize_upload()](../agent_tools/documents.py). Tài liệu/summary đã lưu trước thay đổi không cần xử lý lại. Xem [luồng RAG và resume](document-summary-rag.md).

## Kiểm tra

- [UploadProgressTests](../tests/test_upload_progress.py): thứ tự stage/% và result, thay đổi config được phản ánh trong stream, chỉ completed có 100%, stage/heartbeat đến trước khi summary xong, HTTP SSE và lỗi JSON, partial chưa searchable, giữ file khi tài liệu lỗi, ảnh bỏ qua summary, đăng ký Project trước publish, hai queue riêng và pipeline hoàn tất sau disconnect.
- [UploadPublicationTests](../tests/test_rag_pipeline.py): giữ file khi lỗi để gửi lại và viewer bị chặn trước ghi file. [UploadSummaryResumeTests](../tests/test_upload_summary_resume.py): giữ checkpoint và tiếp tục phần thiếu, cache, cô lập hai user và chia sẻ Project.
- [test_upload_stream.js](../tests/test_upload_stream.js): chạy chính `readUploadStream()`/`updateUploadProgress()`/`finishUploadProgress()` với frame phân mảnh, UTF-8, lỗi và HTTP 403; dùng đồng hồ giả để kiểm tra % tăng khi chưa có SSE mới, tôn trọng timing/mốc config, không lùi hoặc chạm mốc sau, publishing không tự đạt 100%, partial/lỗi giữ % và dừng timer, đổi chat không cập nhật ngữ cảnh mới. Chạy `sendMessage()` để kiểm tra giữ câu hỏi và dọn timer khi stream bị gián đoạn.
- [FrontendAssetTests](../tests/test_frontend_assets.py): kiểm tra `home()` đưa các giá trị interval, timeSeconds và stagePercent từ config vào script chat, gồm trường hợp thay cấu hình.
- [collect_upload()](../tests/rag_support.py) đọc stream trong cùng event loop của worker để test không kết thúc loop trước khi ingestion chạy.

```powershell
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
python -m unittest discover -s evaluation/rag_tradeoff/tests -q
node --check static/js/chat.js
node --test tests/test_upload_stream.js
```

Kết quả kiểm tra ngày 2026-12-12: bộ ứng dụng chạy 196 test, thành công với 4 test MongoDB thật được bỏ qua vì chưa đặt `SUMMARY_TEST_MONGOD`; hai bộ đánh giá RAG lần lượt 29 và 20 test thành công; 9 test Node thành công. Kiểm tra cú pháp JavaScript, catalog bản dịch và link Markdown tương đối cũng thành công. Dependency kiểm thử còn thiếu được cài vào `.cache/test-deps` của workspace; không đổi requirements hay môi trường Python toàn cục. Các suite Python được chạy bằng cách thêm thư mục này vào cuối `sys.path` trước khi gọi `unittest`, để tiếp tục dùng dependency hiện có của môi trường.

Kiểm tra bổ sung ngày 2026-12-13 cho mốc % từ config: 81 test Python liên quan upload/RAG/summary/frontend assets và 10 test Node đều thành công. Có test đổi mốc `summarizing` trong config, xác nhận payload SSE và giao diện sử dụng giá trị mới; partial/lỗi giữ % trước đó và chỉ completed đạt 100%.

Kiểm tra bổ sung ngày 2026-12-13 cho frontend ước lượng: 14 test Node và 28 test Python (frontend assets, upload progress, image stream, i18n) thành công. Kiểm tra timer dùng đồng hồ giả, gồm tăng % khi không có SSE mới, giới hạn mốc tiếp theo, giữ % khi partial/lỗi và dừng khi đổi ngữ cảnh. Chưa kiểm tra trực quan bằng trình duyệt hoặc upload qua provider thật trong lần cập nhật này.

Kiểm tra đổi tên ngày 2026-12-13: dùng `rag_generator()`, `_run_rag_upload()` và `write_progress`, giữ nguyên `process()`, `on_stage` và `enqueue()`. Ba bộ Python `tests.test_upload_progress`, `tests.test_rag_pipeline`, `tests.test_upload_summary_resume` chạy 52 test thành công; `node --test tests/test_upload_stream.js` chạy 14 test thành công. Kiểm tra cú pháp ba file Python liên quan và 21 link Markdown tương đối trong tài liệu đều thành công. Chỉ đổi tên và tham chiếu, giữ nguyên endpoint, payload SSE, config, phân quyền và DB.

Các test upload dùng Chroma trong bộ nhớ, embedding rẻ cố định và model được mock. Chưa kiểm chứng OCR/LLM thật hoặc streaming qua reverse proxy production trong lần triển khai này.

## Giới hạn

Stream bắt đầu sau khi FastAPI đã nhận multipart và API đã kiểm tra quyền/định dạng; không đo tiến trình truyền byte từ trình duyệt. Mỗi stage có thể kéo dài trong khi LLM retry, OCR hoặc model embedding đang nạp; heartbeat chỉ duy trì kết nối.

Không khôi phục stream sau reload, không đảm bảo công việc tiếp tục qua restart/crash server, không broadcast cho thành viên/tab khác và không bổ sung stream khi tool tiếp tục summary sau quota. Reverse proxy cần cho phép SSE không buffering; header ứng dụng không thay thế việc kiểm tra cấu hình hạ tầng thực tế.
