# Upload tài liệu bằng Celery và Redis

FastAPI tiếp nhận file và lưu công việc bền vững trong MongoDB. Celery worker xử lý tài liệu ở process Linux riêng. Sau khi file và job đã được lưu, người dùng có thể reload trình duyệt hoặc restart riêng API trong lúc worker tiếp tục xử lý.

## 1. Phạm vi và cách chạy local

Pipeline tài liệu PDF, DOCX, TXT, MD, PY và CSV chạy trong Celery. FastAPI tiếp tục điều phối chat/agent, embedding câu hỏi, truy vấn tài liệu, tool tóm tắt trong chat và upload ảnh. Chroma server thực hiện các yêu cầu đọc/ghi vector do hai bên gửi đến.

```mermaid
flowchart LR
    Browser[Trình duyệt] --> API[FastAPI]
    API --> Mongo[MongoDB hiện tại]
    API --> Redis[Redis]
    Redis --> Worker[Celery worker]
    Worker --> Mongo
    Worker --> Chroma[Chroma server local]
    API --> Chroma
    API --> Files[Thư mục uploads dùng chung]
    Worker --> Files
```

Compose chạy bốn service trên máy local. API và worker sử dụng cùng image Python với hai lệnh khởi động riêng. Redis lưu hàng đợi và kết quả Celery. MongoDB lưu trạng thái nghiệp vụ lâu dài. Chroma server sở hữu thư mục `chroma_server_data`. Model BGE-M3 chạy CPU ở các process cần embedding và dùng lại cache Hugging Face trên máy. Image có Tesseract với dữ liệu tiếng Anh và tiếng Việt để đọc PDF scan.

Sau khi hoàn tất migration dữ liệu cũ ở mục 6, khởi động trong thư mục repo bằng Docker Desktop đang chạy.

```powershell
docker compose up -d --build
docker compose ps
docker compose logs -f worker
```

Truy cập ứng dụng ở `http://localhost:8080`. `.env` hiện tại được nạp lúc chạy container. API và worker dùng chung các mount `uploads`, `data` và `.cache/huggingface`. [Dockerfile](../Dockerfile) và [compose.yaml](../compose.yaml) khai báo môi trường chạy.

### Cập nhật code sau khi sửa

```powershell
docker compose up -d --build api worker
```

Chạy lại lệnh trên sau khi sửa source, `config.py`, giao diện, dependency hoặc
`Dockerfile`. Docker build image từ code hiện tại rồi cập nhật API/worker; có thể
đóng terminal khi hoàn tất. Lưu file không tự thay đổi container đang chạy,
và `docker compose restart` không chép lại code từ máy vào image.

Giữ nguyên `.env`, key và các volume uploads/data/cache; không đổi DB, queue hoặc
phân quyền. Khi cập nhật biến môi trường mà container chưa được tạo lại, dùng
`docker compose up -d --force-recreate api worker`. Hai user An/Bình vẫn dùng
chung cấu hình server và giữ kiểm tra scope dữ liệu hiện có.

Ngày 30/12/2026, đã gỡ cấu hình Watch và dừng đúng tiến trình Watch nền của phiên
thiết lập. Các container API/worker tiếp tục chạy; không gọi API AI để kiểm tra.
Cấu hình Compose và `git diff --check` được kiểm tra lại sau khi rút gọn.

## 2. Quản lý job bằng các hàm

Code chia module theo trách nhiệm. Route và Celery task gọi các hàm điều phối, dùng lại parser, splitter, summarizer và checkpoint đã có.

| Module | Trách nhiệm |
|---|---|
| `api/documents.py` | Nhận request, kiểm tra quyền, chuẩn bị job, trả SSE hoặc JSON |
| `services/documents/upload_jobs.py` | Hash, nhận diện file, lưu file nguyên vẹn, claim/renew/finish và thu hồi job |
| `services/documents/upload_dispatcher.py` | Gửi task, chờ kết quả có giới hạn và đối soát job chưa hoàn tất |
| `services/documents/upload_progress.py` | Nhận mốc từ worker qua Redis Streams và phát SSE về trình duyệt |
| `services/documents/upload_tasks.py` | Điểm vào Celery, kiểm tra quyền nhận job rồi gọi pipeline |
| `services/documents/ingestion.py` | Điều phối một lần xử lý upload, gia hạn lease và chốt kết quả |
| `services/documents/rag.py` | Đọc/chia/tóm tắt/index tài liệu và các thao tác RAG hiện có |
| `services/documents/mutations.py` | Khóa thao tác ghi/xóa/chuyển tài liệu giữa các process local |

Ví dụ một request bàn giao công việc sau khi xác thực và chuẩn bị context của conversation.

```python
job = upload_jobs.submit_upload(context, filename, contents)
send_upload(job)
result = await wait_upload(job)
```

Route chạy các thao tác đồng bộ ngắn trong threadpool. Frontend yêu cầu SSE qua header `Accept: text/event-stream` và nhận tiến trình từ worker. Client yêu cầu JSON dùng `wait_upload()` với executor riêng, tối đa tám lượt đợi kết quả đồng thời. Khi hết chỗ đợi JSON, request trả `202` để worker tiếp tục. [Route upload](../api/documents.py), [tiến trình](../services/documents/upload_progress.py) và [dispatcher](../services/documents/upload_dispatcher.py) chứa luồng thực tế.

## 3. MongoDB và trạng thái

Collection `job_reloading` thay thế `upload_jobs`. Một hàng đại diện cho một tài liệu trong phạm vi upload. `uploads` là thư mục file gốc. Chroma chứa chunk/vector và summary phục vụ truy vấn. `summary_jobs` cùng `summary_job_checkpoints` lưu kết quả tóm tắt đã làm. `project_files` chứa metadata để liệt kê/tải file project.

| Trường | Kiểu MongoDB | Ý nghĩa |
|---|---|---|
| `_id` | ObjectId | Khóa chính |
| `document_id` | string UUID | Mã tài liệu ổn định qua các lần thử |
| `user_id`, `thread_id`, `project_id` | string | Phạm vi dữ liệu, giá trị thiếu được chuẩn hóa thành chuỗi rỗng |
| `filename`, `content_sha256` | string | Tên file gốc và SHA-256 của byte file |
| `file_path`, `ui_locale` | string | File gốc và ngôn ngữ giao diện khi gửi |
| `status` | string | Trạng thái nghiệp vụ |
| `result`, `error` | object/null, string/null | Kết quả trả lại và nguyên nhân lỗi |
| `celery_task_id` | string UUID | Mã lần chạy, đổi khi bắt đầu lại một lần xử lý đã dừng |
| `dispatched_at` | date/null | Mốc đặt chỗ gửi task, dùng phát hiện lần bàn giao bị gián đoạn |
| `worker_token`, `lease_until` | string UUID, date | Quyền xử lý hiện tại, chỉ có khi job đang chạy |
| `created_at`, `updated_at` | date UTC | Mốc tạo và cập nhật |
| `expires_at` | date UTC tùy chọn | Kế thừa thời hạn của conversation tạm hoặc guest |

Unique index trên `document_id` và bộ `(user_id, thread_id, project_id, filename, content_sha256)` bảo vệ nhận diện file. Index `(status, dispatched_at)` phục vụ đối soát. Index `(status, created_at)` hỗ trợ duyệt công việc. TTL trên `expires_at` có `expireAfterSeconds=0`. Truy vấn cũng loại bản ghi hết hạn trong thời gian MongoDB chưa chạy lượt TTL tiếp theo. [Upload jobs](../services/documents/upload_jobs.py) định nghĩa các trường và index.

| Status | Thời điểm lưu | Cách xử lý tiếp |
|---|---|---|
| `queued` | API đã lưu đủ file và tạo job | Dispatcher gửi mã job qua Redis |
| `running` | Worker claim thành công bằng cập nhật Mongo có điều kiện | Gia hạn lease mỗi 30 giây, thời hạn mỗi lease là 90 giây |
| `completed` | Đã lưu đủ chunk, đăng ký file project nếu có và công bố summary sẵn sàng | Gửi lại cùng file trả kết quả đã lưu |
| `partial` | Quota tóm tắt dừng lần xử lý, chunk/file và checkpoint đã được giữ | Gửi lại file hoặc gọi tool tóm tắt để tiếp tục |
| `error` | Lần xử lý kết thúc với lỗi | Gửi lại cùng file để thử lại và dùng checkpoint phù hợp |
| `interrupted` | Dữ liệu cũ hoặc job đã thu hồi để cleanup | Explicit reupload có thể thử lại khi dữ liệu còn hợp lệ |

Worker chết đột ngột có thể để job ở `running`. Lease hết hạn cho phép tác vụ đối soát tạo lần chạy mới. `worker_token` phân biệt người đang giữ quyền xử lý một job. `celery_task_id` phân biệt các lần chạy của tài liệu. Worker cũ mất quyền sẽ bị chặn khi ghi batch hoặc chốt kết quả.

Ví dụ Mongo ở lúc file đang chờ.

```json
{
  "document_id": "doc-123",
  "user_id": "an",
  "thread_id": "chat-A",
  "project_id": "",
  "filename": "baocao.pdf",
  "content_sha256": "<sha256-cua-file>",
  "file_path": "uploads/doc-123_baocao.pdf",
  "status": "queued",
  "celery_task_id": "attempt-456",
  "dispatched_at": null,
  "result": null,
  "error": null
}
```

## 4. Pipeline và các trường hợp gián đoạn

1. FastAPI kiểm tra user, chat và quyền editor nếu upload vào project. Quyền và phạm vi conversation được kiểm tra lại trong khóa trước khi tạo job.
2. `submit_upload()` tính hash, tìm job cũ và tái sử dụng `document_id`. File mới được ghi vào file tạm, flush/fsync rồi đổi tên trước khi Mongo công bố `queued`.
3. `send_upload()` đặt `dispatched_at` bằng cập nhật có điều kiện trước khi gửi task. Hai request trùng có thể cùng nhận một job và chờ cùng kết quả.
4. Task nhận quyền bằng `claim_upload()` và chuyển `running`. Worker xác nhận conversation còn đúng phạm vi, kiểm tra byte file theo hash và chạy pipeline hiện có.
5. Summary dùng các checkpoint đã lưu. Chunk có ID ổn định `document_id:chunk:index`, summary có ID `document_id:summary`. Retry upsert theo các ID này và loại ID cũ không thuộc lần chia hiện tại.
6. Worker đăng ký project file rồi công bố `ready=True`. Cuối cùng Mongo ghi `completed`. Nếu tiến trình dừng sau publish và trước khi finish, retry vẫn tái sử dụng checkpoint và ID chunk.

```python
job = upload_jobs.claim_upload(document_id, task_id=task.request.id)
with use_ui_locale(job.get("ui_locale")):
    result = process_upload(job)
```

Một message có thể được giao lại. Task trùng trong lúc chủ sở hữu còn chạy kết thúc bằng Celery `Ignore`, tránh ghi kết quả thành công sớm vào Redis. Worker dùng late acknowledgment, `task_reject_on_worker_lost` và prefetch bằng một. Mongo kiểm soát quyền xử lý tài liệu. Redis result có thời hạn một ngày, kết quả nghiệp vụ trong Mongo tiếp tục phục vụ reupload sau thời hạn đó. [Celery app](../services/documents/celery_app.py) và [task entry points](../services/documents/upload_tasks.py) khai báo các thiết lập.

Celery Beat được khởi động cùng worker trong cấu hình một instance ban đầu. Nó gửi task đối soát mỗi 30 giây vào hàng đợi `maintenance`. Đối soát gửi lại job chờ nếu cần và nhận diện `running` hết lease. Khi tất cả slot worker đang bận, đối soát đợi slot xử lý. Các lần đối soát cũ có thời hạn để hạn chế tích tụ. Lỗi nghiệp vụ và quota được lưu để người dùng chủ động thử lại.

Redis bật AOF, lưu trên Docker volume. Mongo đối soát bù khoảng trống giữa việc ghi job và publish vào Redis. Browser reload chỉ có thể để worker tiếp tục sau khi server đã nhận đủ file và tạo job.

Khóa file trong `data/rag-mutation.lock` được chia sẻ giữa API và worker trong Compose. Ghi batch, công bố, thu hồi, xóa và chuyển project dùng cùng khóa. Tóm tắt và tạo embedding diễn ra ngoài khóa. Worker xác nhận lại quyền ngay trước khi upsert vector để thao tác xóa có thể hoàn tất trong lúc model còn tính embedding. Hệ điều hành giải phóng khóa khi process chết. Cấu hình này áp dụng cho các process cùng máy và cùng filesystem mount. Các thao tác filesystem, Mongo và Chroma có thể cần retry khi một hệ thống gặp lỗi. Cleanup giữ đường dẫn/job khi việc xóa file hoặc Chroma thất bại để lần sau có thể dọn tiếp. [Mutations](../services/documents/mutations.py), [RAG](../services/documents/rag.py) và [conversation routes](../api/conversations.py) thực hiện đồng bộ.

## 5. HTTP, giao diện và nhiều người dùng

Frontend gửi `Accept: text/event-stream`. API phát các mốc `queued`, `extracting`, `chunking`, `summarizing`, `indexing`, `registering` nếu có project và `publishing`, sau đó phát một kết quả cuối. SSE chờ đến khi có kết quả hoặc kết nối đóng. Client dùng JSON tiếp tục có thời gian chờ `UPLOAD_WAIT_SECONDS`, mặc định 120 giây. Cached result, upload ảnh và trường hợp queue tạm mất kết nối có thể trả JSON. [chat.js](../static/js/chat.js) đọc cả SSE và JSON.

```text
data: {"stage":"summarizing","percent":30}

data: {"stage":"indexing","percent":75}

data: {"result":{"success":true,"status":"completed","percent":100,"document_id":"doc-123","message":"Upload completed."}}

```

Worker ghi mốc vào Redis Stream `uploads:progress:<document_id>:<celery_task_id>`, tối đa 64 sự kiện và TTL một ngày. API đọc từ đầu stream rồi dùng `XREAD` chờ mốc mới. Mốc phát trước khi trình duyệt bắt đầu đọc vẫn được nhận lại. MongoDB xác nhận kết quả cuối. API gửi heartbeat và kiểm tra Mongo mỗi 15 giây để tìm kết quả khi Redis thiếu sự kiện. Đóng stream sẽ giải phóng Redis client của kết nối đó.

Thanh phần trăm dùng lại mốc cấu hình và ước lượng giữa các mốc, đánh dấu `≈`, giữ dưới mốc kế tiếp. Completed mới đạt 100%. Timer dừng khi kết thúc, lỗi hoặc đổi user/chat/project. Frontend giữ câu hỏi và attachment khi partial, lỗi hoặc accepted. Bấm gửi lại sẽ lấy kết quả hoặc tiếp tục từ job cũ. Sau F5, chọn lại cùng file trong đúng chat để dùng lại job. Worker tiếp tục chạy khi stream đóng.

```json
{
  "success": true,
  "status": "accepted",
  "document_id": "doc-123",
  "message": "Upload accepted. Send the same file again to retrieve the result."
}
```

Khi worker đã hoàn tất, reupload trả `200` với kết quả cũ.

```json
{
  "success": true,
  "status": "completed",
  "document_id": "doc-123",
  "source": "doc-123_baocao.pdf",
  "message": "Uploaded doc-123_baocao.pdf. Chunks created: 12."
}
```

Validation lỗi dùng HTTP 4xx. Lỗi xử lý của worker được lưu dưới `status=error` và `success=false`. `accepted` là phản hồi nhận việc của HTTP. Trong Mongo, job tương ứng có thể đang `queued` hoặc `running`.

An và Bình là hai editor trong cùng chat project P. Hai người gửi cùng tên và cùng byte vẫn có hai job riêng vì khóa nhận diện chứa uploader. Các thành viên có quyền xem P có thể truy vấn tài liệu đã sẵn sàng trong phạm vi P. Khi Bình có vai trò `chat_only`, request upload bị từ chối. Với chat cá nhân của An, Bình bị chặn trước khi tính hash. Trong lúc worker chạy, xóa/chuyển tài liệu thu hồi quyền của worker theo đúng phạm vi.

Mặc định có một worker instance với `RAG_UPLOAD_CONCURRENCY=1`. Ba người gửi ba tài liệu thì một task chạy, hai task đợi. Đặt biến này bằng `3` trong `.env` rồi recreate worker để cho phép ba task upload chạy đồng thời.

```powershell
docker compose up -d --force-recreate worker
```

Mỗi slot `prefork` là một process con. Summarizer còn có số nhóm xử lý đồng thời riêng. Tăng concurrency làm tăng nhu cầu CPU, RAM và số lượt gọi model. Dữ liệu đã đồng bộ Chroma được API truy vấn trong luồng chat sau upload.

## 6. Migration dữ liệu cũ

Chạy trên máy Windows đang giữ thư mục upload và Chroma cũ, sau khi dừng API/worker cũ. Script mặc định xem trước. BSON backup được kiểm tra số lượng và checksum trước khi ghi Mongo. Nếu hai collection đều chứa dữ liệu, script báo xung đột để kiểm tra. Collection cũ rỗng được chấp nhận khi `job_reloading` đã có dữ liệu.

```powershell
python -m scripts.migrate_rag_jobs
python -m scripts.migrate_rag_jobs --apply .cache/jobs-before-celery.bson
```

Migration giữ `_id`, `document_id`, hash, kết quả, thời hạn và các checkpoint. Nó bổ sung mã task, chuẩn hóa đường dẫn trong job và `project_files` sang đường dẫn upload dùng được trong container, tạo index và đổi tên collection khi cần. Lease còn hiệu lực sẽ chặn migration. Job chạy dở có file hợp lệ và lease hết hạn được đưa về `queued`. Có thể chạy preview lại để xác nhận số job cần cập nhật bằng 0. [Migration Mongo](../scripts/migrate_rag_jobs.py) chứa logic.

Chroma server dùng thư mục mới `chroma_server_data`. Mở server trước, xuất collection cũ rồi nhập dữ liệu, gồm ID, nội dung, metadata, embedding và cấu hình khoảng cách.

```powershell
docker compose up -d redis chroma
python -m scripts.migrate_chroma --backup .cache/chroma-before-celery.jsonl --apply
```

Nếu quá trình import bị ngắt, tiếp tục từ cùng bản xuất.

```powershell
python -m scripts.migrate_chroma --import-backup .cache/chroma-before-celery.jsonl --apply
```

Script đối chiếu record đã nhập trước khi ghi phần thiếu và chặn destination có ID ngoài bản xuất. Nội dung và metadata được so sánh chính xác. Vector được kiểm tra bằng `atol=1e-7`, `rtol=1e-6` để chấp nhận sai số số thực khi Chroma chuẩn hóa vector cosine. Bản xuất chuẩn hóa đường dẫn metadata, thư mục Chroma cũ tiếp tục là bản gốc để đối chiếu. [Migration Chroma](../scripts/migrate_chroma.py) thực hiện export/import và kiểm chứng.

Trong lần triển khai ngày 28/12/2026, Mongo đã được backup và nâng cấp 11 job. Chroma local đã xuất và nhập 836 bản ghi sang HTTP server. Các bản backup nằm trong `.cache`, ngoài Git.

## 7. Kiểm thử

```powershell
python -m pip install -r requirements.txt -r tests/requirements.txt
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
python -m unittest discover -s evaluation/rag_tradeoff/tests -q
node --test tests/test_upload_stream.js tests/test_plugins_ui.js
```

Các test upload kiểm tra reupload, request đồng thời, checkpoint quota, ID chunk ổn định, hủy request, xóa giữa lúc xử lý, project scope, broker gap, message trùng và migration. `tests/test_summary_mongo.py` chạy thêm trên Mongo server tạm khi khai báo `SUMMARY_TEST_MONGOD`.

Smoke test Linux dùng API và worker ở các process riêng, Redis/Chroma/Mongo thật và model giả xác định để kiểm tra điều phối. Nó yêu cầu database test riêng có tên bắt đầu bằng `tit_celery_smoke_`. Test tự xóa database/collection test sau khi kết thúc. Ví dụ chạy trong PowerShell khi Redis và Chroma đã sẵn sàng.

```powershell
docker compose run --rm --no-deps `
  -e TESTING=1 -e LANGSMITH_TRACING=false `
  -e MONGODB_DB_NAME=tit_celery_smoke_local `
  -e CHROMA_COLLECTION=tit_celery_smoke_local `
  -e CELERY_BROKER_URL=redis://redis:6379/14 `
  -e CELERY_RESULT_BACKEND=redis://redis:6379/15 `
  -e UPLOAD_DIR=/app/.cache/celery-smoke/uploads `
  -e RAG_MUTATION_LOCK=/app/.cache/celery-smoke/mutations.lock `
  -e UPLOAD_WAIT_SECONDS=1 api python -m tests.celery_smoke
```

Bốn tình huống đã chạy thành công gồm kết quả cache và truy vấn sau upload, restart API khi worker đang chạy, ba uploader độc lập, và kill worker sau một batch rồi phục hồi bằng checkpoint. [Smoke test](../tests/celery_smoke.py) chứa quy trình tái hiện.

Probe riêng bằng model thật đã hoàn tất upload, dùng lại kết quả khi gửi cùng file và truy vấn được đúng chunk bằng BGE-M3 1.024 chiều. PDF scan giả đã được đọc thành công qua OCR. Các probe dùng database riêng và tài liệu giả. Đối chiếu dữ liệu cũ cũng xác nhận đủ 37 file vật lý được tham chiếu bởi 836 bản ghi Chroma.

Trước khi khôi phục SSE, suite ứng dụng chạy thành công 296 test, các bộ đánh giá chạy 29 và 20 test. Test xóa trong lúc embedding đang tính xác nhận thao tác xóa hoàn tất trước khi model trả vector và vector đến muộn bị chặn.

Bản khôi phục SSE bổ sung các ca kiểm tra sự kiện đến trước khi tóm tắt xong, đóng kết nối giữa chừng, Redis thiếu sự kiện, Redis mất kết nối, job bị xóa và lần chạy được thay thế. Các test JavaScript kiểm tra UTF-8 chia nhỏ, CRLF, heartbeat, EOF, lỗi worker và dọn timer.

Lần kiểm tra bản SSE chạy thành công 301 test ứng dụng gồm MongoDB tạm, 19 test JavaScript và sáu smoke test với process Linux riêng. Sau khi cập nhật Docker, trang chủ và JavaScript phục vụ thực tế đã được kiểm tra có cấu hình tiến trình và bộ đọc SSE, worker trả `pong`.

Xem log API và worker trong terminal bằng `docker compose logs -f api worker`. Terminal chạy `python app.py` hiển thị log của process Windows đó, còn Docker quản lý log của các container.

Backup thực tế của lần migration này gồm `.cache/job-reloading-before-celery-20261228.bson`, `.cache/job-reloading-before-celery-20261228-project-files.bson` và `.cache/chroma-before-celery-20261228.jsonl`.

Các hành vi broker và concurrency được đối chiếu với [Celery Redis](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html), [Celery worker](https://docs.celeryq.dev/en/stable/userguide/workers.html#concurrency) và [Chroma client/server](https://cookbook.chromadb.dev/core/system_constraints/).
