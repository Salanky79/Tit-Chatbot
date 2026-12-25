# Tách upload và Chroma khỏi process API

Một tài liệu đã được bàn giao khi **file gốc đã được lưu hoàn chỉnh và bản ghi `queued` đã có trong MongoDB**. Từ thời điểm đó có thể đóng tab hoặc restart riêng API. Process RAG có đủ dữ liệu để hoàn tất công việc, kể cả khi không còn client nào đợi kết quả.

```mermaid
sequenceDiagram
    participant B as Trình duyệt
    participant A as FastAPI
    participant M as MongoDB
    participant R as Process RAG
    participant C as Chroma
    B->>A: POST /api/upload (file + chat)
    A->>A: Kiểm tra quyền, hash, lưu file vào uploads/
    A->>M: Ghi job queued hoặc tìm lại job cùng khóa
    A->>R: Đợi kết quả qua HTTP nội bộ nếu job chưa xong
    R->>M: Nhận nguyên tử một job queued
    R->>R: Đọc file, trích xuất, chia chunk, tóm tắt
    R->>C: Ghi chunk và summary, công bố khi sẵn sàng
    R->>M: Lưu kết quả theo document_id
    R-->>A: Kết quả nếu kết nối còn mở
    A-->>B: Một JSON
    B->>A: POST /api/chat/stream nếu gửi kèm câu hỏi
    A->>R: Truy vấn tài liệu theo phạm vi được phép
    R-->>A: Đoạn liên quan hoặc bản tóm tắt
```

## 1. Khởi động hai process độc lập

Chạy từ thư mục repo, cùng môi trường Python và cấu hình MongoDB. Với DB cũ, thực hiện bước 6 trước lần khởi động đầu tiên.

```powershell
# Terminal 1
python rag_service.py

# Terminal 2
python app.py
```

API công khai dùng cổng 8080 mặc định. RAG dùng `127.0.0.1:8081`. Khi triển khai dưới trình quản lý dịch vụ, khai báo hai lệnh thành hai dịch vụ có vòng đời riêng. Chỉ chạy một instance RAG cho thư mục Chroma cục bộ. Hai process dùng cùng thư mục `uploads` tính từ gốc repo. [Entry point RAG](../rag_service.py) · [Cấu hình](../config.py)

| Cấu hình | Mặc định | Tác dụng |
|---|---|---|
| `RAG_SERVICE_PORT` | `8081` | Cả hai process dùng cùng cổng HTTP nội bộ |
| `RAG_UPLOAD_CONCURRENCY` | `1` | Số tài liệu được xử lý đồng thời trong process RAG |
| `RAG_SERVICE_TOKEN` | Tự tạo ở `.cache/rag-service.token` | API xác thực với service bằng header nội bộ. Có thể cấp cùng giá trị qua môi trường của hai process |

Ví dụ An, Bình và Chi gửi ba tài liệu khi số tác vụ đồng thời là một. API có thể nhận cả ba file. Worker lấy job đang chờ lâu nhất, rồi nhận job kế tiếp khi hoàn thành. Endpoint truy vấn vẫn có thể phục vụ trong lúc worker đợi model. Công việc được lấy theo thời điểm ghi job. Thời điểm bắt đầu truyền file của trình duyệt có thể khác thứ tự này.

## 2. API nhận file, xác định danh tính và bàn giao

Trước đây `api/documents.py` tạo asyncio task và chạy toàn bộ pipeline trong threadpool của API. Hiện route xác minh user, chat, project và quyền upload. Với tài liệu, API tính SHA-256 trên byte gốc, tra Mongo theo user, chat, project, tên file và hash. Nếu chưa có job, API ghi file tạm, flush, fsync, đổi tên rồi mới ghi job. Hai request trùng khóa đồng thời sẽ cùng nhận một `document_id`. Request thua unique index dọn file dư của mình. [Route upload](../api/documents.py) · [Hàm lưu và bàn giao](../services/documents/upload_jobs.py)

```python
# Trích từ upload_document()
job = await run_in_threadpool(upload_jobs.submit_upload, context, filename, contents)
del contents
if job.get("result"):
    return JSONResponse(job["result"])
```

| Trạng thái khi gửi lại cùng file | Kết quả |
|---|---|
| `queued`, `running` còn lease | Chờ kết quả của cùng job |
| `completed` | Trả ngay kết quả Mongo đã lưu |
| `partial` | Trả bản dở và hướng dẫn yêu cầu tóm tắt tiếp. Tool tóm tắt dùng checkpoint |
| `error`, `interrupted`, `running` đã hết lease | Khi người dùng gửi lại, kiểm tra/khôi phục file từ đúng byte rồi đưa cùng ID về hàng chờ |

Nếu trình duyệt ngắt giữa lúc đang gửi byte, người dùng gửi lại file. Nếu cả API bị dừng đúng khoảng giữa đổi tên file và commit Mongo, có thể còn file trên đĩa chưa có job. Worker chỉ nhận bản ghi đã commit. Khi Mongo trả lỗi mạng với kết quả ghi chưa rõ, API giữ file để một job đã commit vẫn đọc được.

## 3. Worker nhận job, xử lý và công bố kết quả

`UploadWorker` quản lý số lượt upload đồng thời, vòng nhận job, gia hạn lease và thông báo kết quả cho request đang đợi. `claim_upload()` dùng một `find_one_and_update` để chọn và đổi `queued → running`, sắp theo `created_at` rồi `_id`. API gọi tới sẽ đánh thức worker. Khi rảnh worker cũng kiểm tra Mongo sau tối đa ba giây, kể cả nếu API đã tắt ngay sau khi ghi job. [UploadWorker](../services/documents/upload_worker.py) · [Hàm claim](../services/documents/upload_jobs.py)

```python
# Trong vòng nhận job của process RAG
job = await asyncio.to_thread(upload_jobs.claim_upload)
if job:
    await self.process(job)
    continue
```

Worker dùng đường dẫn đã lưu để đọc file, trích xuất/OCR khi cần, chia chunk và tóm tắt. Khi ghi lại sau lỗi, worker kiểm tra quyền sở hữu, dọn các bản ghi Chroma cũ **của đúng document_id** và kiểm tra token trước từng batch. Checkpoint và kết quả tóm tắt đã lưu vẫn dùng được. Sau khi ghi chunk và summary, worker đăng ký file project nếu có. Summary hoàn chỉnh mới được công bố cho tìm kiếm. [Pipeline](../services/documents/rag.py) · [Kho checkpoint](../services/documents/summary_jobs.py)

Ví dụ lần đầu đã ghi một batch nhưng lỗi ở batch sau. Khi người dùng gửi lại, cùng job dùng lại phần tóm tắt đã xong và xây lại chỉ mục của riêng tài liệu. Test kiểm tra số chunk sau retry và số lần gọi model. Trong lúc xóa hoặc chuyển chat, service thu hồi token để lượt cũ không thể công bố tài liệu sai phạm vi. [Test retry và thu hồi](../tests/test_upload_idempotency.py)

Nếu chính process RAG bị dừng đột ngột, công việc đang chạy bị ngắt. Job `queued` được nhận sau khi service khởi động lại. Với job `running` đã mất worker, gửi lại cùng file sau khi lease 90 giây hết hạn để chạy tiếp. Restart riêng API không làm mất lease vì process RAG tự gia hạn.

## 4. Giao các thao tác Chroma khác qua HTTP nội bộ

`RagClient` gửi dữ liệu theo từng thao tác qua loopback. Service xác thực token, tra danh sách hàm cho phép và chạy thao tác đồng bộ ngoài event loop HTTP. Chỉ process RAG mở Chroma trong ứng dụng đang phục vụ. [Client](../services/documents/rag_client.py) · [Service và danh sách thao tác](../rag_service.py)

| Điểm vào công khai | Lệnh ở process RAG |
|---|---|
| Chat kèm attachment | Đối chiếu ID với chat, user, project và trạng thái ready |
| Tool hỏi trên tài liệu | Tìm các chunk và chuẩn bị đoạn dẫn chứng cho câu hỏi |
| Tool tóm tắt tài liệu | Đọc chunk của tài liệu đã chọn, dùng model và ngôn ngữ được truyền rõ, cập nhật summary trong đúng phạm vi |
| Upload, xem, tạo hoặc sửa ảnh | Ghi/tra/dọn metadata ảnh. Ảnh dùng HTTP trực tiếp, upload ảnh không tạo job tài liệu |
| Chuyển chat sang project | Cập nhật phạm vi các job, gắn project vào các bản ghi Chroma và trả danh sách file cần đăng ký |
| Xóa chat, file, project, user hoặc tài liệu admin | Thu hồi job liên quan, dọn file và chỉ mục, trả kết quả về API |
| Admin liệt kê tài liệu | Đọc danh sách từ Chroma |

Ví dụ API gửi lệnh `search_context` với câu hỏi, user, chat, project, model và các ID attachment. Service trả đoạn dẫn chứng. SSE của **câu trả lời chat** vẫn do API cung cấp. [Tool tài liệu](../agent_tools/documents.py) · [Route chat](../api/chat.py)

**Hai người dùng.** An gửi báo cáo vào chat riêng. Bình dùng ID của An sẽ không qua kiểm tra quyền của chat. Trong một chat project chung, nếu cả hai là editor thì mỗi người có thể upload cùng file và có job riêng theo `user_id`. Thành viên được đọc tài liệu theo quyền project. Nếu Bình là viewer, thao tác upload dừng ở API trước khi tạo job. [Quyền upload](../api/documents.py) · [Test quyền và file dùng chung](../tests/test_upload_idempotency.py)

## 5. Frontend nhận một kết quả JSON

Tab đang mở hiển thị thông báo đang xử lý. `sendMessage()` chờ một kết quả trên chính request upload. Frontend không gọi API định kỳ. Sau F5 trang không khôi phục thanh tiến trình. Người dùng có thể chọn lại cùng file để nhận kết quả. [Frontend](../static/js/chat.js) · [Các ca nhiều attachment](../tests/test_upload_stream.js)

```powershell
curl.exe -X POST http://127.0.0.1:8080/api/upload -F "thread_id=demo-chat" -F "file=@report.txt"
```

Lệnh minh họa dùng chat khách mới. Với chat riêng hoặc project, gửi request trong phiên của người dùng có quyền. Kết quả minh họa khi file hoàn tất:

```json
{
  "success": true,
  "status": "completed",
  "document_id": "e0c45dc3-64c8-4d56-9889-d7810630aa4a",
  "source": "e0c45dc3-64c8-4d56-9889-d7810630aa4a_report.txt",
  "message": "Upload completed."
}
```

Nếu API ghi job thành công nhưng chưa lấy được kết quả qua HTTP nội bộ, phản hồi là `202` với `status: "accepted"` và `document_id`. Khi gửi “file + câu hỏi”, chỉ `completed` mới cho gửi tiếp câu hỏi. Với `accepted`, `partial` hoặc lỗi, frontend giữ câu hỏi. Nếu F5 trước khi câu hỏi được gửi, RAG tiếp tục xử lý tài liệu, còn câu hỏi cần được gửi lại.

## 6. MongoDB, migration và chuyển phiên bản

`job_reloading` dùng lại dữ liệu của `upload_jobs`. `summary_jobs` và `summary_job_checkpoints` vẫn lưu công việc và các phần tóm tắt. [Repository upload](../services/documents/upload_jobs.py) · [Script migration](../scripts/migrate_rag_jobs.py)

| Trường BSON | Kiểu và ràng buộc |
|---|---|
| `_id`, `document_id` | ObjectId khóa chính, chuỗi UUID có unique index |
| `user_id`, `thread_id`, `project_id`, `filename`, `content_sha256` | Chuỗi, unique index phối hợp cả năm trường |
| `file_path`, `ui_locale` | Chuỗi đường dẫn, mã ngôn ngữ tùy chọn. Bản ghi cũ thiếu locale dùng mặc định |
| `status`, `result`, `error` | Chuỗi trạng thái, object/null, chuỗi/null |
| `worker_token`, `lease_until` | Chuỗi và BSON date trong lượt xử lý |
| `created_at`, `updated_at`, `expires_at` | BSON date. TTL trên `expires_at` áp dụng cho chat tạm |
| Index hàng chờ | `status` và `created_at` tăng dần |

1. Chạy preview từ máy có thư mục upload gốc và kết nối đúng database. Lệnh đọc số bản ghi và so khớp file của các job chưa hoàn tất.
2. Chọn thời điểm bảo trì, ngừng nhận upload và đợi các upload đang chạy kết thúc nếu có thể. Dừng phiên bản cũ trước khi áp dụng migration. Dùng một đường dẫn backup mới trong thư mục chỉ người vận hành được đọc.
3. Chạy lệnh apply bên dưới. Script ghi BSON gốc bằng chế độ tạo file mới, flush xuống đĩa, đọc lại bản sao và đối chiếu số lượng cùng SHA-256 với nguồn theo thứ tự `_id`. Nếu bản sao không khớp hoặc nguồn thay đổi trong lần đối chiếu, script dừng trước khi ghi MongoDB. Khi đổi tên, ID và index cũ được giữ, đồng thời có thêm index hàng chờ. Job thiếu file hoặc sai hash thành `error`. Job `running` cũ còn đủ file thành `interrupted`. Job `queued` có file hợp lệ được worker mới tiếp nhận. Tài liệu `completed` giữ kết quả cũ.
4. Khởi động RAG rồi API. Gửi lại một file đã hoàn tất để kiểm tra kết quả cũ, sau đó thử một file mới. Nếu cả hai tên collection đã tồn tại, script dừng để người vận hành đối chiếu. Chạy lại sau khi đã migrate trả `already migrated`.

```powershell
python -m scripts.migrate_rag_jobs
python -m scripts.migrate_rag_jobs --apply D:\backups\tit-upload-jobs-before-rag.bson
```

Thư mục backup phải tồn tại trước. Backup chứa bản ghi job, đường dẫn và kết quả, không chứa nội dung nhị phân của file upload hay thư mục Chroma. Khi cần quay lại phiên bản cũ sau khi đã có upload mới, lưu riêng các job và file mới trước khi khôi phục.

## Kiểm chứng

Test tích hợp mở một MongoDB tạm, khởi động riêng API và RAG, dùng HTTP thật và Chroma trên đĩa tạm. Test dùng embedding và bản tóm tắt xác định trước để chủ động giữ pipeline giữa chừng. Khi có ba request đồng thời từ ba chat, test đọc Mongo và xác nhận **một job đang chạy, hai job đang chờ**. Sau đó test dừng hẳn PID của API, truy vấn RAG khi worker đang bận và đợi cả ba job hoàn tất trong lúc API vẫn tắt. Khi khởi động API với PID mới và gửi lại file, kết quả phải khớp Mongo, chat đầu chỉ có một job và tài liệu phải truy vấn được. [Test hai process](../tests/test_rag_processes.py)

| Kiểm tra ngày 23/12/2026 | Kết quả |
|---|---|
| Bộ test ứng dụng, bật MongoDB thật dành riêng cho test | 287 đạt, gồm migration và restart API |
| Hai bộ đánh giá RAG | 29 test retrieval và 20 test tradeoff đạt |
| Các test JavaScript trong `tests/` | 15 đạt |
| Import hai entry point bằng Conda `tit` | Cả hai nạp thành công. Import API không nạp module mở Chroma |

Ngày 24/12/2026 đã chạy lại 287 test ứng dụng và test hai process riêng bằng Conda `tit`. Migration trên DB cấu hình của ứng dụng đã đối chiếu đủ 11 bản ghi và 11 `document_id` với bản sao BSON. Cả 9 bản ghi `completed` giống hệt bản gốc. Một job `running` đã hết lease chuyển sang `interrupted` và có thể nhận lại khi người dùng gửi cùng file.

Sau migration, API trên `127.0.0.1:8080` trả HTTP 200 và RAG trên `127.0.0.1:8081` trả đúng kết quả của một job cũ. Một file TXT tổng hợp được gửi qua API vào chat tạm với cấu hình model thật. Upload trả `200 completed`, gửi lại cho cùng ID và kết quả, Mongo có một job, Chroma xác nhận attachment sẵn sàng. Xóa chat test qua API thành công và collection còn đúng 11 job gốc. Đây là phép thử chức năng với một file nhỏ. Thông lượng nhiều người dùng phụ thuộc tài liệu, phần cứng và quota model.

```powershell
# Đặt đường dẫn tới mongod.exe dùng riêng cho test
$env:SUMMARY_TEST_MONGOD = "D:\tools\mongodb\bin\mongod.exe"
python -m unittest tests.test_rag_processes -v
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
python -m unittest discover -s evaluation/rag_tradeoff/tests -q
node --test tests/test_upload_stream.js
```
