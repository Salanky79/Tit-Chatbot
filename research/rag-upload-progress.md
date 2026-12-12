# Tiến độ nạp tài liệu vào RAG

## Mục đích và phạm vi

Hiển thị tiến độ ngay trong chat khi nạp PDF, DOCX, TXT, MD, PY hoặc CSV. Backend
báo công đoạn thực sự đã bắt đầu và số batch Chroma đã ghi thành công; frontend
tăng phần trăm ước lượng trong khoảng của công đoạn đó. Chỉ kết quả publish thành
công mới hiển thị 100%.

Upload ảnh giữ response JSON hiện có. Tạo/sửa ảnh tiếp tục dùng custom stream
LangGraph riêng. Mỗi lần gửi hiện có một file; tính năng không thêm chọn nhiều
file hoặc hệ thống quản lý job lâu dài.

## Code và luồng xử lý

1. `sendMessage()` trong [chat.js](../static/js/chat.js) tạo card bằng
   `uploadTools.createProgress()`, gửi multipart tới `POST /api/upload`, không cần
   header `Accept` để chọn stream. Trong thời gian truyền
   file, card hiển thị trạng thái chờ, chưa có số phần trăm.
2. `upload_document()` trong [api/documents.py](../api/documents.py) kiểm tra định
   dạng, quyền chat/Project và lưu file theo luồng hiện có. Lỗi ở đây vẫn trả JSON
   và HTTP status tương ứng trước khi mở SSE.
3. `_stream_document_upload()` khởi động task xử lý trước khi gửi header response.
   Task được giữ trong `_upload_tasks` tới khi kết thúc. Mỗi request có một hàng
   đợi riêng, tối đa 32 sự kiện; khi client chậm, bỏ cập nhật cũ để giữ cập nhật mới.
4. `_process_document_upload()` xử lý tài liệu và trả kết quả nội bộ cho SSE:
   tạo/cập nhật chat, gọi `add_document_to_rag()` trong threadpool, đăng ký file
   Project, rồi publish khi tóm tắt hoàn chỉnh. API truyền `writer` vào RAG để báo
   tiến độ. `JSONResponse` bên trong hàm chỉ dùng để đóng gói kết quả cho `process()`.
5. `add_document_to_rag()` và `write_upload_progress()` trong
   [services/documents/rag.py](../services/documents/rag.py) phát mốc trước khi đọc
   file, chia chunk, tóm tắt và embedding/ghi Chroma. Sau mỗi lần `add_documents()`
   thành công, phát `completed_batches` và `total_batches`. Một batch gồm các bản
   ghi chunk/summary, theo `RAG_SCAN_BATCH_SIZE` hiện có.
6. `writer` của API dùng `loop.call_soon_threadsafe()` chuyển cập nhật từ thread
   xử lý về event loop. Generator `events()` yield SSE cho client. Terminal event
   được xếp sau các cập nhật đã lên lịch, và là sự kiện cuối của request.
7. `readResponse()` trong [upload-progress.js](../static/js/upload-progress.js)
   dùng `TextDecoder` dạng stream và `parseSSEPart()` của [chat.js](../static/js/chat.js)
   để đọc frame, kể cả khi UTF-8 hoặc dấu phân cách SSE bị chia giữa nhiều chunk.
   `updateProgress()` cập nhật card; `finishProgress()` xử lý kết quả cuối.

`writer` ở luồng này là callback do API tạo, không lấy từ `get_stream_writer()`.
Kiểu gọi là `writer(event)`. Tham số `writer=None` giữ tương thích với các caller
RAG không cần nhận tiến độ. Lỗi gửi thông báo được log và không làm hỏng ingestion.

Reader, OCR, cách chia chunk, prompt, single/map-reduce, retry, checkpoint và cache
tóm tắt tiếp tục dùng code hiện có tại
[rag_helpers.py](../services/documents/rag_helpers.py),
[summarization.py](../services/documents/summarization.py) và
[summary_jobs.py](../services/documents/summary_jobs.py).

## API và sự kiện

URL và form giữ nguyên: `POST /api/upload`, các trường `file`, `thread_id`,
`is_temporary`, `project_id`.

Tài liệu sau khi kiểm tra và lưu file luôn trả SSE HTTP 200, không phụ thuộc header
`Accept`. Client phải đọc stream thay cho `.json()` với upload tài liệu được chấp
nhận. Response có `Content-Type: text/event-stream`,
`Cache-Control: private, no-store`, `X-Accel-Buffering: no`.
Lỗi trước khi mở stream và upload ảnh tiếp tục trả JSON. Partial và lỗi xử lý sau
khi mở stream được biểu diễn bằng terminal event, không đổi HTTP status.

Ví dụ frame:

```text
data: {"upload_progress":{"document_id":"example","stage":"summarizing","percent":30}}

```

| Sự kiện | Nội dung và ý nghĩa |
|---|---|
| `upload_progress` | `document_id`, `stage`, `percent`; batch đã xong có thêm `completed_batches`, `total_batches` |
| `upload_complete` | Payload thành công gồm `success`, `source`, `document_id`, `message`; publish đã xong |
| `upload_partial` | `success: true`, `status: partial`, `source`, `document_id`, `message`; chưa publish |
| `upload_error` | `success: false`, `document_id`, `message`; xử lý/rollback đã được thực hiện |

API gửi heartbeat SSE dạng comment khi chờ lâu. Mỗi request có đúng một terminal
event. HTTP status của response SSE đã gửi không đổi thành 202/500 giữa chừng;
client đọc loại terminal event để biết kết quả nghiệp vụ.

Progress không chứa nội dung chunk, đường dẫn file hoặc thông tin xác thực. Payload
kết quả cuối giữ thông báo của upload hiện có, gồm phần tóm tắt khi `partial`.

## Phần trăm và giao diện

Cấu hình tập trung tại [config.py](../config.py):

| Stage | Mốc backend | Trần FE |
|---|---:|---:|
| `reading` | 5 | 19 |
| `splitting` | 20 | 29 |
| `summarizing` | 30 | 79 |
| `indexing` | 80 | 94 |
| `finalizing` | 95 | 99 |

- `UPLOAD_PROGRESS_STAGES`: các mốc/trần trong bảng.
- `UPLOAD_PROGRESS_INTERVAL_MS = 500`: khoảng giữa hai lần cập nhật FE.
- `UPLOAD_PROGRESS_TIME_SECONDS = 45`: hệ số tăng chậm, không phải dự đoán thời
  gian hoàn tất.
- `UPLOAD_PROGRESS_HEARTBEAT_SECONDS = 15`: chu kỳ heartbeat khi chưa có sự kiện.

`home()` tại [api/pages.py](../api/pages.py) truyền cấu hình vào `data-settings` của
script trong [index.html](../templates/index.html). Không thêm biến môi trường
hoặc thư viện frontend.

Trong một stage, `updateProgress()` dùng `performance.now()`, `setInterval()` và
công thức `initial + (ceiling - initial) * (1 - exp(-elapsed / timeSeconds))`.
Phần trăm tăng dần trong giới hạn stage, không lùi khi nhận cập nhật batch mới và
chỉ chuyển stage khi backend gửi mốc tiếp theo. Cập nhật sai `document_id`, stage
cũ và cập nhật sau terminal bị bỏ qua. Khi card bị gỡ khỏi DOM, timer được dọn ở
lần cập nhật/tick tiếp theo.

Card hiển thị tên file bằng `textContent`, nhãn công đoạn và `≈ ...%`. Style tại
[components.css](../static/css/components.css) hỗ trợ trạng thái chờ, thành công,
partial, lỗi và giảm chuyển động. Chuỗi giao diện qua `gettext()` và
[messages.po](../locales/vi/LC_MESSAGES/messages.po).

Kết quả upload được phản ánh lên card trước khi gọi hook `notionPanel.afterUpload()`.
Nếu hook này lỗi sau terminal, card vẫn giữ kết quả upload đã xác nhận; thông báo
gồm kết quả upload và lỗi của hook, không báo nhầm upload mất kết nối.

`upload_complete` hiển thị 100% và dấu thành công. `upload_partial` dừng timer,
ẩn thanh/phần trăm và hiển thị file đã lưu nhưng tóm tắt chưa hoàn tất. Lỗi và mất
kết nối cũng dừng timer, không nâng thành 100%. Nhánh partial của `sendMessage()`
tiếp tục hiện hướng dẫn yêu cầu tóm tắt lại, thay vì tự gửi tiếp câu hỏi tới chat.

## Phân quyền và cô lập

Giữ `_can_access_conversation()` tại [api/dependencies.py](../api/dependencies.py)
và kiểm tra membership/quyền sửa Project trong API upload. Tiến độ đi qua response
của request upload, không broadcast theo chat hoặc Project, không có endpoint
subscribe bằng `document_id`.

- **Chat cá nhân:** An upload vào chat thuộc An. Bình dùng cùng `thread_id` bị từ
  chối trước khi ghi file và mở stream; Bình không nhận cập nhật của An.
- **Chat Project dùng chung:** An có quyền sửa được upload. Bình có quyền chỉ đọc
  có thể truy cập chat theo quyền hiện có nhưng không được upload. Bình không tự
  nhận tiến độ của An; truy xuất tài liệu sau publish theo scope Project hiện có.
- Guest và chat tạm tiếp tục theo quy tắc upload hiện có. Hai request, kể cả cùng
  tài khoản, có hàng đợi và `document_id` riêng.

## Lỗi, ngắt kết nối và DB

`_upload_failure()` dùng chung rollback cho nhánh tài liệu và nhánh ảnh: dọn vector,
summary job và bản ghi Project khi đã được ghi; xóa file khi có thể. Nếu gặp
`RagCleanupError` hoặc rollback lỗi, giữ file để dọn lại theo hành vi hiện có.
Hàm RAG vẫn chịu trách nhiệm rollback một batch ghi dở trước khi trả lỗi cho API.

Hết quota tóm tắt dẫn tới `partial`: giữ file, chunks, pending summary và checkpoint
hiện có. Không publish hoặc phát `upload_complete`. Cơ chế tiếp tục bằng tool tóm
tắt hiện có không thay đổi; không thêm progress riêng cho lần tiếp tục đó.

Ngắt stream không cưỡng bức hủy thread đang ghi dữ liệu. Generator ngừng nhận sự
kiện và dọn queue; task tiếp tục commit hoặc rollback rồi tự rời `_upload_tasks`.
Nếu mất stream hoặc stream kết thúc thiếu terminal, FE báo kết quả chưa xác định
và không tự upload lại, tránh tạo bản upload trùng.

MongoDB và Chroma không thêm bảng/collection, trường metadata, khóa, ràng buộc
hoặc index. Không có migration hoặc xử lý lại dữ liệu cũ. Tiến độ chỉ nằm trong
RAM; reload không khôi phục card, process bị dừng/khởi động lại không có bảo đảm
task tiếp tục. Thời gian OCR/LLM/model embedding không được đo thành phần trăm
thời gian thực; trang PDF và nhóm map/reduce không phát progress chi tiết.

## Kiểm tra

- [test_upload_progress.py](../tests/test_upload_progress.py): `RagWriterTests`
  xác nhận batch thành công, rollback batch lỗi, lỗi writer; `UploadProgressTests`
  kiểm tra tiến độ trước khi worker xong, SSE không cần Accept, partial, quyền, hai request,
  giới hạn queue, disconnect, heartbeat, thứ tự đăng ký/publish và HTTP multipart.
- [upload_progress_frontend.cjs](../tests/upload_progress_frontend.cjs): chạy module
  FE thực với DOM/thời gian giả; kiểm tra trần %, tăng dần, cô lập document, dọn
  timer, terminal, JSON fallback, lỗi mạng và frame bị chia thành từng byte UTF-8.
  `FrontendUploadProgressTests` gọi kiểm tra này qua Node.js.
- [test_rag_pipeline.py](../tests/test_rag_pipeline.py),
  [test_upload_summary_resume.py](../tests/test_upload_summary_resume.py): hồi quy
  publication, rollback, scope và checkpoint/resume hiện có.
- `upload_result()` trong [rag_support.py](../tests/rag_support.py) đọc hết SSE
  trong cùng event loop cho các test ingestion/resume. Helper đổi terminal event
  thành kết quả nghiệp vụ để tái sử dụng các assertion hiện có; status 200/202/500
  của helper không phải HTTP status thực tế của stream. Test HTTP riêng xác nhận
  response SSE luôn 200 sau khi upload được chấp nhận.
- [test_frontend_assets.py](../tests/test_frontend_assets.py),
  [test_i18n.py](../tests/test_i18n.py): script mới được serve, URL cache và bản dịch.
- [test_image_tools.py](../tests/test_image_tools.py),
  [test_image_stream.py](../tests/test_image_stream.py),
  [test_summary_pipeline.py](../tests/test_summary_pipeline.py),
  [test_projects.py](../tests/test_projects.py): hồi quy các phần liên quan.

Lệnh kiểm tra (môi trường đã cài dependency ứng dụng và `tests/requirements.txt`):

```powershell
$env:TESTING='true'
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -B -m unittest tests.test_upload_progress tests.test_rag_pipeline tests.test_upload_summary_resume tests.test_frontend_assets tests.test_i18n tests.test_image_tools tests.test_image_stream tests.test_summary_pipeline tests.test_projects tests.test_upload_resolution
node --check static/js/upload-progress.js
node --check static/js/chat.js
node tests/upload_progress_frontend.cjs
git diff --check
```

Kết quả ngày 12/12/2026 sau khi bỏ lựa chọn qua header Accept: bộ hồi quy trên chạy
**144 test, tất cả thành công**.
Kiểm tra cú pháp Python/JavaScript, Node.js harness, `git diff --check`, 25 link
tài liệu và 12 chuỗi giao diện mới/được dùng trong module đều hợp lệ. Môi trường
chạy thực tế dùng `.cache/rag-test-venv/Scripts/python.exe`, bổ sung dependency có
sẵn qua `PYTHONPATH=.cache/socketio-deps`; interpreter `python` mặc định thiếu Babel.

Các kiểm tra dùng dịch vụ giả lập/in-memory, không ghi database ứng dụng hoặc gọi
LLM/OCR/embedding bên ngoài.
Phiên công cụ không có browser kết nối nên chưa xác minh tương tác/hiển thị trên
trình duyệt thật hoặc một upload với toàn bộ dịch vụ thật.
