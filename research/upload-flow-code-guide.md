# Đọc code upload: process, idempotent, tự tóm tắt và SSE

Tài liệu mô tả **code hiện có**, đối chiếu ngày 29/12/2026; bổ sung nhịp nền, heartbeat, lease, trường hợp bỏ Beat và bộ hình minh họa ngày 30/12/2026. Không phải kế hoạch sửa code. Các giá trị “mặc định” có thể được ghi đè bằng biến môi trường. Luồng chính dưới đây là upload một tài liệu mới và xử lý thành công; các nhánh gửi trùng, lỗi và phục hồi được tách riêng.

## Cách đọc để không lạc flow

0. **Xem mục 0 trước**: năm hình SVG và ví dụ một file xuyên suốt. Các hình được nhúng như ảnh, không cần bộ render Mermaid để xem phần này.
1. Đọc mục 1–2 để biết mỗi thành phần chạy ở đâu, dữ liệu nằm ở đâu.
2. Đọc mục 3 theo một lượt upload bình thường. Chỉ theo nhánh worker trước.
3. Đọc mục 4 để hiểu gửi lại cùng tài liệu.
4. Đọc mục 5 để tìm đúng chỗ tự gọi tóm tắt.
5. Đọc mục 6 để theo nhánh SSE chạy song song với worker.
6. Đọc mục 7–9 khi cần tra bảng MongoDB, lease và phục hồi.
7. Đọc mục 10 để biết việc nào lặp lại mỗi mấy giây, chạy lúc nào và cấu hình ở đâu. Đọc mục 11 để biết điều gì thay đổi **nếu bỏ Beat**; hiện Beat vẫn được bật.

Các liên kết code dùng đường dẫn tương đối trong repo. Tìm theo **tên hàm** nếu số dòng trong editor thay đổi. Đoạn có dấu `...` là trích rút gọn để giải thích, không phải code thay thế.

## 0. Minh họa trước khi đọc code: theo một file từ đầu đến cuối

Phần này dùng một ví dụ duy nhất: **An upload `cv.pdf` vào `chat-01`**. Các mã dưới đây được rút gọn để dễ nhìn, không phải định dạng UUID thật được code sinh ra.

| Tên trong ví dụ | Đại diện cho điều gì? | Được tạo / dùng ở đâu? |
|---|---|---|
| `doc-01` | `document_id`, mã tài liệu | API tạo lúc chuẩn bị upload mới; worker và Chroma dùng lại |
| `run-01` | `celery_task_id`, mã một lần chạy | API tạo cùng job; Celery nhận làm task ID |
| `uploads/doc-01_cv.pdf` | File nguồn đầy đủ trên ổ đĩa | API lưu byte; worker đọc cùng đường dẫn qua mount |
| `uploads` | Queue chứa yêu cầu thực thi | Redis DB 0, do Celery/Kombu quản lý |
| `uploads.ingest` | Tên loại công việc | Nối bản tin với hàm `ingest_upload()` |
| `uploads:progress:doc-01:run-01` | Key Redis Stream tiến trình | Worker ghi `XADD`; API đọc `XREAD` |

### 0.1. Hình 01 — Các process/server và cách chúng giao tiếp

![Bản đồ process, dịch vụ và giao tiếp trong luồng upload](images/upload-flow/01-process-map.svg)

Đọc theo đường upload: **trình duyệt → API → Redis → worker**. API ghi file và job trước khi gửi yêu cầu; worker nhận việc rồi đọc những dữ liệu ấy. Trong hình, RAG là code ingestion chạy trong process con của worker; không có container RAG riêng.

| Đường nối | Cách giao tiếp thực tế | Dữ liệu đi qua | Chỗ đối chiếu code |
|---|---|---|---|
| Trình duyệt → API | HTTP, cổng máy bạn `8080` | File và thông tin chat/project; header yêu cầu SSE | [chat.js](../static/js/chat.js), `sendMessage()`; [documents.py](../api/documents.py), `upload_document()` |
| API → Redis | Celery/Kombu kết nối Redis, cổng `6379`, DB 0 | Bản tin task chứa `document_id` và task ID, không phải toàn bộ PDF | [upload_dispatcher.py](../services/documents/upload_dispatcher.py), `send_upload()` |
| Redis → worker | Worker chủ động chờ nhận queue bằng thư viện Celery/Kombu | Task `uploads.ingest` và tham số | [compose.yaml](../compose.yaml), `--queues`; [upload_tasks.py](../services/documents/upload_tasks.py), `ingest_upload()` |
| API và worker ↔ MongoDB | Kết nối MongoDB qua PyMongo | Metadata job, quyền xử lý, lease, result và checkpoint tóm tắt | [upload_jobs.py](../services/documents/upload_jobs.py), [summary_jobs.py](../services/documents/summary_jobs.py) |
| API / worker ↔ thư mục uploads | Filesystem được mount dùng chung | Byte file nguồn | [compose.yaml](../compose.yaml), `./uploads:/app/uploads`; `save_file()` |
| Worker → Chroma | HTTP trong mạng Docker, `chroma:8000` | Vector đã tính, text và metadata | [rag.py](../services/documents/rag.py), `get_vectorstore()` và `upsert()` |
| Worker → dịch vụ model | Client LLM gọi API model qua HTTPS | Prompt và kết quả tóm tắt | [summary_model.py](../services/documents/summary_model.py) |
| Worker → Redis → API | Thư viện Redis: worker `XADD`, API chờ `XREAD` | Các mốc stage/percent và finished | [upload_progress.py](../services/documents/upload_progress.py) |
| API → trình duyệt | HTTP SSE trên phản hồi của POST upload | Sự kiện tiến trình và result cuối | `StreamingResponse(stream_upload(job))` |

Trong Docker, `redis` và `chroma` là tên service để các container tìm nhau. Khi mở web trên máy Windows, dùng `localhost:8080`. Thư mục dùng chung giúp worker đọc file mà không cần gọi API để tải lại file. Sau upload, chat/query ở API vẫn có thể gọi cùng Chroma server; hình tập trung vào ingestion nên không vẽ mọi đường truy vấn của agent.

### 0.2. Hình 02 — Redis được bố trí như thế nào?

![Redis DB 0 chứa queue và stream, DB 1 chứa kết quả Celery](images/upload-flow/02-redis-layout.svg)

**Đây là một Redis server với hai database logic.** Không có việc chuyển bản tin từ queue uploads sang maintenance rồi sang DB 1.

| Vị trí | Ai ghi / đọc? | Nội dung minh họa | Khi nào dùng? |
|---|---|---|---|
| DB 0, queue `uploads` | API gửi qua Celery; worker nhận qua Celery | `task=uploads.ingest`, `args=[doc-01]`, `task_id=run-01` | Giao việc xử lý tài liệu |
| DB 0, queue `maintenance` | Beat gửi; worker nhận | `task=uploads.recover` | Kiểm tra phục hồi upload theo lịch hiện tại |
| DB 0, Stream `uploads:progress:doc-01:run-01` | Worker ghi trực tiếp bằng Redis client; API đọc trực tiếp | `stage=summarizing, percent=30`, rồi có thể có `finished=true` | Chuyển tiến trình cho SSE |
| DB 1, key kết quả theo `run-01` | Thư viện Celery lưu; nhánh `wait_upload()` có thể chờ đọc | Metadata thực thi Celery và dictionary task trả về | Result backend, không phải queue mới |

Tên key `celery-task-meta-run-01` trong hình minh họa quy tắc prefix mặc định của Redis result backend. Queue được vẽ ở mức logic; Redis còn các key metadata/ACK và có thể có cách phân chia list theo cấu hình của Kombu. Hình không tuyên bố đây là toàn bộ key của server.

**Chọn DB ở đâu?** Trong [celery_app.py](../services/documents/celery_app.py):

```python
broker=cfg.CELERY_BROKER_URL
backend=cfg.CELERY_RESULT_BACKEND
```

Đây là hai tham số trong lời gọi tạo đối tượng Celery. [Compose](../compose.yaml) cấp lần lượt `redis://redis:6379/0` và `redis://redis:6379/1`.

**Mốc tiến trình chọn DB/key ở đâu?** [progress_publisher()](../services/documents/upload_progress.py) dùng `redis.Redis.from_url(cfg.CELERY_BROKER_URL, ...)`, nên client ghi mốc dùng DB 0. Sau đó `xadd(progress_key(job), ...)` chọn key Stream bên trong DB ấy. API cũng dùng broker URL và cùng `progress_key(job)` để đọc đúng mốc. Mốc mới được thêm vào Stream riêng, không tìm rồi sửa bản tin task trong queue uploads.

### 0.3. Hình 03 — Xem từng bước của file `cv.pdf`

![Trình tự một lượt upload qua trình duyệt, API, Redis, worker và MongoDB](images/upload-flow/03-upload-sequence.svg)

Đọc từ trên xuống. Đây là một cách các process có thể xen kẽ; sau khi gửi task, API và worker độc lập về tiến độ. Không cần đợi RAG hoàn tất rồi mới mở SSE. Hình rút gọn, chỉ vẽ một mốc tiến trình; bước embedding/Chroma nằm trong phần RAG của worker.

| Mốc trong hình | Điều xảy ra | Hàm/file cần mở |
|---|---|---|
| 1–3 | Nhận file; kiểm tra loại/quyền/chat/project; ghi file nguồn rồi tạo job queued có đường dẫn | `upload_document()` → `_prepare_document()` → `submit_upload()` → `save_file()` / `open_upload()` |
| 4 | Gửi yêu cầu `uploads.ingest(doc-01)` với task ID run-01 vào queue uploads | `send_upload()` → `celery_app.send_task()` |
| 5–6 | Worker nhận; tìm đúng job/lần chạy, nhận quyền và chuyển running | `ingest_upload()` → `claim_upload()` |
| 7 | API bắt đầu đọc các sự kiện của key tiến trình | `StreamingResponse()` → `stream_upload()` → `XREAD` |
| 8 | Trong lúc xử lý, worker báo một mốc | `write_progress()` → callback `on_stage` → `report_stage()` → `publish_progress()` → `XADD` |
| 9–10 | Redis trả entry cho lượt đọc của API; API phát SSE cho trình duyệt | `stream_upload()` → `yield sse(event)` |
| 11 | RAG thành công; worker công bố ready rồi lưu completed/result MongoDB | `publish_document()` → `finish_upload()` |
| 12–15 | Worker báo finished; API đọc result MongoDB, gửi SSE cuối và kết thúc | `publish_progress()` → `stream_upload()` → `get_upload()` → `yield result` / `return` |

Chuỗi hàm bên worker để lần lại khi đang mở editor:

```text
upload_tasks.py: ingest_upload()
  → upload_jobs.py: claim_upload()
  → ingestion.py: process_upload()
  → rag.py: add_document_to_rag()
  → quay lại ingestion.py
      → rag.publish_document()                 [nhánh completed]
      → upload_jobs.finish_upload(job, response)
      → upload_progress.publish_progress(job, {finished: true})
      → return response                       [trả cho Celery]
```

Trong sơ đồ, ID và hash nhận diện công việc, còn quyền vẫn phải được kiểm tra bằng code. Cụ thể: An được upload khi có quyền sửa project; Bình chỉ có quyền xem thì bị chặn dù cùng vào chat project. Việc thấy tên file hoặc đoán được ID không tự cấp quyền.

### 0.4. Hình 04 — Worker xong rồi trả kết quả theo đường nào?

![Hai đường kết quả: SSE qua Redis DB 0 và MongoDB, result Celery ở Redis DB 1](images/upload-flow/04-result-paths.svg)

Hình tách hai vai trò mà trước đó dễ bị gộp thành một:

| Đường | Ai đọc từ đâu? | Điểm cần nhớ |
|---|---|---|
| **SSE hiện frontend dùng** | API đọc mốc/finished ở Redis DB 0, đọc result cuối ở MongoDB | Không đợi lấy result Celery từ Redis DB 1 |
| **Result backend Celery** | Celery lưu giá trị hàm task trả về ở Redis DB 1 | Không tự gửi HTTP response về trình duyệt |
| **Nhánh HTTP JSON không yêu cầu SSE** | `wait_upload()` chờ `AsyncResult.get()` qua result backend, sau đó đọc lại result MongoDB | Là nhánh lựa chọn khác của API, không phải bước tiếp sau SSE |

Chỗ chốt ở worker, nhánh thành công:

```python
rag.publish_document(document_id)
# ... tạo response ...
upload_jobs.finish_upload(job, response)
upload_progress.publish_progress(job, {"finished": True})
return response
```

`publish_document()` đánh dấu bản ghi summary trong Chroma `ready=True`; `finish_upload()` ghi MongoDB `status="completed"`, không phải `done`. `finished=True` là tín hiệu lần xử lý kết thúc, không tự chứng minh thành công. Với lỗi thông thường được bắt và worker còn quyền ghi, response có `success=False, status="error"`, job được chốt error và API gửi kết quả lỗi.

Một task trả dictionary báo upload lỗi vẫn có thể là Celery `SUCCESS`, vì hàm đã bắt ngoại lệ rồi trả về bình thường. Phải phân biệt:

```text
Trạng thái thực thi Celery: SUCCESS
Giá trị task trả về:       {success: false, status: error, message: ...}
Trạng thái MongoDB job:    error
```

Trường hợp mất quyền xử lý đi qua `UploadOwnershipLost`/`Ignore` riêng để tránh worker cũ chốt đè kết quả. Nếu có partial thì tài liệu chưa được công bố như nhánh completed. Các nhánh lỗi cụ thể ở mục 5, 8 và 11.

### 0.5. Hình 05 — Chọn lại file, F5 và idempotent

![Các nhánh idempotent khi gửi lại cùng tài liệu](images/upload-flow/05-idempotency.svg)

Ví dụ An F5 rồi chọn lại **đúng `cv.pdf`, đúng byte, đúng chat/project**. `submit_upload()` tính hash và tìm job trước khi quyết định tạo việc mới:

| Job cũ trong ví dụ | Kết quả |
|---|---|
| Không có | Tạo doc-01/run-01, lưu file/job rồi gửi task |
| Đang running với lease còn hạn | Dùng job doc-01/run-01 đang có; worker cũ tiếp tục, không bắt đầu thêm ingestion do F5 |
| Đang queued | Dùng lại job; `send_upload()` kiểm tra mốc gửi để quyết định có cần phát bản tin |
| Đã completed, có result | Trả JSON đã lưu, không gọi lại RAG |
| Error/partial/interrupted hợp lệ hoặc running đã hết lease | Giữ doc-01, tạo attempt run-02 rồi retry |

Nếu Bình cũng có quyền upload trong cùng chat project và gửi cùng file, bộ danh tính có user_id khác nên có thể có job riêng. Idempotent theo bộ `user + chat + project + filename + hash`, không chỉ theo hash toàn hệ thống.

Khi retry, ID chunk ổn định và `upsert` tránh nhân đôi bản ghi. Không có nghĩa tất cả phép tính được tiếp tục đúng vị trí: embedding có thể phải tính lại nếu worker chết; summary có thể dùng checkpoint đã lưu. Khi chỉ F5 và worker khỏe, worker đang chạy tiếp tục bình thường.

### 0.6. Đọc hình trực tiếp và tạo lại khi cập nhật tài liệu

Năm hình SVG nằm trong [images/upload-flow](images/upload-flow). Chúng được tạo bằng [render_diagrams.py](images/upload-flow/render_diagrams.py), chỉ dùng Matplotlib để vẽ tài liệu, không chạy task hay truy cập database. Các hình là minh họa từ source đã đối chiếu, không phải ảnh chụp trạng thái live của container.

Nếu môi trường Python có Matplotlib, có thể tạo lại từ thư mục gốc repo:

```bash
python research/images/upload-flow/render_diagrams.py
```

Script ghi SVG bên cạnh file script và bản PNG để kiểm tra trong `.cache/upload-flow-previews`. Không cần Docker Engine để tạo hình. Các sơ đồ Mermaid ở các mục phía dưới vẫn giữ để đọc thêm; phần SVG này xem được bằng Markdown preview hỗ trợ ảnh SVG thông thường.

## 1. Thành phần nào là process? RAG chạy ở đâu?

### 1.1. Theo cấu hình Docker Compose hiện tại

[compose.yaml](../compose.yaml) khai báo **bốn service**, đều có thể chạy local trên máy Windows thông qua Docker Desktop:

| Thành phần | Cách khởi động | Công việc trong luồng upload |
|---|---|---|
| `api` | Lệnh Uvicorn trong [Dockerfile](../Dockerfile) | FastAPI nhận file, kiểm tra quyền, lưu file/job, gửi tác vụ; giữ kết nối SSE |
| `worker` | `celery ... worker --pool=prefork --queues=uploads,maintenance --beat ...` | Nhận tác vụ upload, chạy pipeline RAG; có Beat lên lịch phục hồi |
| `redis` | Image `redis:7.4-alpine`, lệnh `redis-server` | Giữ bản tin công việc, các sự kiện tiến trình và kết quả Celery |
| `chroma` | Image `chromadb/chroma:1.5.9` | Chroma server nhận yêu cầu đọc/ghi vector qua HTTP |

MongoDB dùng kết nối từ `.env`; Compose **không khai báo service MongoDB**. Môi trường đã trao đổi và kiểm tra trước đó dùng MongoDB Atlas. Không đưa URI hoặc mật khẩu vào tài liệu.

**Service/container không đồng nghĩa chỉ có một process.** Trong service `worker`, cấu hình prefork có process điều phối và process con thực thi tác vụ. `--beat` bật bộ lên lịch Beat đi kèm. Một job đang xử lý còn có thread `upload-lease` để gia hạn quyền xử lý. Đây là mô tả cấu hình, không phải số PID được đo trực tiếp ở thời điểm đọc tài liệu.

`RAG_UPLOAD_CONCURRENCY` mặc định là **1**: một chỗ thực thi tác vụ trong worker instance này. Một tác vụ maintenance cũng dùng chỗ thực thi của worker. Tăng concurrency không đồng nghĩa tăng số container; threadpool của FastAPI cũng là cấu hình khác.

Tóm tắt map/reduce còn dùng `ThreadPoolExecutor` theo `SUMMARY_WORKERS` (mặc định 1) bên trong process đang gọi service tóm tắt. Thread gia hạn, thread gọi model và process con Celery là các khái niệm khác nhau; không suy ra “40 lượt RAG” từ việc API có threadpool.

### 1.2. Những tên không phải là process riêng

| Tên | Thực chất là gì? |
|---|---|
| `celery_app` | Đối tượng cấu hình thư viện Celery được import trong cả API và worker |
| RAG | Các hàm Python, chủ yếu trong [rag.py](../services/documents/rag.py); ingestion tài liệu chạy ở process con của worker |
| `uploads` | Tên queue công việc trong Redis DB 0 |
| `maintenance` | Tên queue phục hồi job upload, cũng trong Redis DB 0 |
| `uploads.ingest` | Tên task nối bản tin với hàm `ingest_upload()` |
| `uploads.recover` | Tên task nối bản tin với hàm `recover_pending_uploads()` |
| `job_reloading` | Collection MongoDB; không phải queue Redis |
| SSE | Dạng phản hồi HTTP được FastAPI phát về trình duyệt |

**Chỉ pipeline ingestion tài liệu được chuyển sang Celery.** Điều phối chat/agent, tool tóm tắt được gọi trong chat, embedding câu hỏi và truy vấn Chroma vẫn ở phía API. Upload ảnh vẫn dùng `_store_image()` trong threadpool FastAPI.

### 1.3. Sơ đồ tổng thể

```mermaid
flowchart LR
    B["Trình duyệt"] -->|"POST /api/upload"| A["Service api: FastAPI"]
    A -->|"ghi byte file"| F["Thư mục uploads dùng chung"]
    A -->|"tạo / lấy job"| M["MongoDB: job_reloading"]
    A -->|"Celery send_task"| R["Service redis"]
    subgraph W["Service worker"]
        C["Celery nhận bản tin"] --> P["Process con: ingest_upload / process_upload"]
        P --> G["RAG: đọc, chia chunk, tóm tắt, embedding"]
        T["Beat: lên lịch phục hồi"]
    end
    R -->|"bản tin tác vụ"| C
    T -->|"uploads.recover"| R
    P -->|"đọc file"| F
    P -->|"claim / lease / kết quả"| M
    G -->|"checkpoint / summary"| S["MongoDB: summary_jobs và summary_job_checkpoints"]
    G -->|"gọi model tóm tắt"| L["Dịch vụ LLM bên ngoài"]
    G -->|"gửi vector đã tính"| H["Service chroma"]
    P -->|"XADD mốc tiến trình"| R
    R -->|"trả dữ liệu cho XREAD"| A
    A -->|"SSE"| B
```

Embedding được tính bởi model ở process Python gọi `embed_documents()`; Chroma server nhận vector để lưu. Trong Compose, `CHROMA_HOST=chroma` khiến [get_vectorstore()](../services/documents/rag.py) dùng `chromadb.HttpClient`. API vẫn truy vấn cùng Chroma server khi người dùng hỏi tài liệu.

## 2. Dữ liệu nằm ở đâu? Redis 0, Redis 1, MongoDB và file

### 2.1. Một Redis, hai database logic

Địa chỉ được khai báo trong [compose.yaml](../compose.yaml), đọc vào biến trong [config.py](../config.py):

```yaml
CELERY_BROKER_URL: redis://redis:6379/0
CELERY_RESULT_BACKEND: redis://redis:6379/1
```

Phần `/0` và `/1` chọn database logic; không phải hai Redis server. Từ container, `redis` là tên service và `6379` là cổng. API và worker nhận cấu hình dùng chung qua `<<: *application`.

```text
Service Redis
├── DB 0 — CELERY_BROKER_URL
│   ├── queue uploads: bản tin task uploads.ingest
│   ├── queue maintenance: bản tin task uploads.recover
│   ├── key uploads:progress:<document_id>:<celery_task_id>
│   │   └── Redis Stream chứa các mốc tiến trình
│   └── dữ liệu nội bộ khác do Celery/Kombu quản lý
└── DB 1 — CELERY_RESULT_BACKEND
    └── trạng thái / kết quả thực thi của Celery theo task ID
```

Không có bước chuyển cùng một task từ `uploads` sang `maintenance` rồi sang DB 1. Queue được chọn **khi gửi bản tin**; DB 1 lưu kết quả thực thi, không phải queue tiếp theo.

`uploads.recover` có `ignore_result=True`: riêng task bảo trì này không lưu kết quả trả về thông thường vào result backend. `uploads.ingest` có thể lưu kết quả vào backend khi thực thi kết thúc. Trạng thái Celery `SUCCESS` nói hàm task trả về bình thường; kết quả upload thành công hay lỗi phải xem `result.status`/`result.success` và MongoDB, vì code có thể trả một dictionary báo lỗi.

Kết quả Celery ở DB 1 có thời hạn `result_expires=86400` trong `celery_app.py` (một ngày). Đây là cấu hình riêng với TTL stream tiến trình ở DB 0; hết hạn Redis không làm MongoDB mất job đã lưu.

### 2.2. Phân biệt nơi lưu

| Dữ liệu | Nơi lưu | Hàm/chỗ liên quan |
|---|---|---|
| Byte PDF/DOCX/TXT… gốc | Thư mục `uploads` trên ổ đĩa, mount vào cả API và worker | `save_file()` |
| Job, hash, đường dẫn, trạng thái cuối | MongoDB `job_reloading` | `open_upload()`, `claim_upload()`, `finish_upload()` |
| Bản tóm tắt cuối để tái sử dụng | MongoDB `summary_jobs.final_summary` | `SummaryJobStore.complete()` |
| Kết quả từng nhóm map/reduce | MongoDB `summary_job_checkpoints` | `SummaryJobStore.save_result()` |
| Chunk, vector, metadata, bản ghi summary phục vụ RAG | Chroma | `add_document_to_rag()`, `publish_document()` |
| Yêu cầu giao công việc | Redis DB 0, queue `uploads` hoặc `maintenance` | `send_task()`, Beat |
| Mốc tiến trình | Redis DB 0, các key `uploads:progress:...` | `publish_progress()` |
| Kết quả thực thi kỹ thuật của Celery | Redis DB 1 | Celery result backend |

MongoDB **không chứa byte file gốc** trong `job_reloading`. `file_path` chỉ là đường dẫn để worker đọc file trên ổ đĩa.

Mount và lưu trữ trong Compose: `./uploads:/app/uploads`, `./data:/app/data`, `./chroma_server_data:/data` cho Chroma. Redis có volume `redis_data` và cấu hình AOF. Các dịch vụ Redis/Chroma/API/worker chạy local không có nghĩa MongoDB Atlas hoặc dịch vụ LLM cũng chạy local.

## 3. Luồng upload theo thứ tự code và process

### 3.1. Bản đồ gọi hàm chính

```text
[Trình duyệt] chat.js: sendMessage()
  └─ fetch POST /api/upload

[FastAPI] documents.py: upload_document()
  ├─ đọc file, kiểm tra loại file, user/chat/project
  ├─ run_in_threadpool(_prepare_document, ...)
  │   └─ submit_upload()
  │       ├─ tính hash, tìm job trùng
  │       ├─ nếu mới: save_file() → open_upload()
  │       └─ nếu cần retry: chuẩn bị lại cùng document_id
  ├─ nếu job có result: trả JSON ngay
  ├─ run_in_threadpool(send_upload, job)
  │   └─ celery_app.send_task("uploads.ingest", ...)
  └─ nhánh SSE: StreamingResponse(stream_upload(job))

          Bản tin qua Redis DB 0 / queue uploads

[Worker] upload_tasks.py: ingest_upload(task, document_id)
  ├─ claim_upload(document_id, task_id=task.request.id)
  └─ nếu nhận được quyền: process_upload(job)
      ├─ keep_upload_alive(job): thread gia hạn lease
      ├─ assert_upload_scope(job), kiểm tra file/hash
      ├─ rag.add_document_to_rag(..., publish=False)
      │   ├─ _load_documents() → _split_documents()
      │   ├─ summarize_documents()
      │   └─ embed_documents() → Chroma upsert()
      ├─ đăng ký file project nếu có
      ├─ nếu summary completed: rag.publish_document()
      ├─ finish_upload(job, response)
      ├─ publish_progress(job, {"finished": True})
      └─ return response

[FastAPI, song song] stream_upload(job)
  └─ XREAD mốc Redis, đọc kết quả MongoDB → yield SSE
```

API và worker là **hai nhánh chạy song song sau khi đã gửi tác vụ**. `send_task()` không gọi `ingest_upload()` trực tiếp trong process API và không chờ toàn bộ RAG hoàn tất.

### 3.2. Từng điểm dừng khi mở editor

| Bước | Chạy ở đâu? | Code cần mở | Đầu vào → đầu ra / tác động |
|---|---|---|---|
| U1 | Trình duyệt | [chat.js](../static/js/chat.js), `sendMessage()` | File và chat → `FormData`, POST với `Accept: text/event-stream` |
| U2 | FastAPI/event loop | [documents.py](../api/documents.py), `upload_document()` | Nhận file, đọc `contents`, xác định user/chat/project, kiểm tra quyền |
| U3 | Threadpool **của API** | `documents.py`, `_prepare_document()` | Kiểm tra lại trong khóa; chuẩn bị conversation; gọi `submit_upload()` → job dictionary |
| U4 | Cùng thread API | [upload_jobs.py](../services/documents/upload_jobs.py), `submit_upload()` | Hash + phạm vi → tìm/tạo/retry job; lưu file trước khi tạo job mới |
| U5 | FastAPI | `documents.py`, `if job.get("result")` | Có kết quả sẵn → trả JSON, không gửi thêm RAG |
| U6 | Threadpool API | [upload_dispatcher.py](../services/documents/upload_dispatcher.py), `send_upload()` | Giành quyền gửi bằng `dispatched_at`, gửi task chứa `document_id` |
| U7 | Redis server | Celery/Kombu xử lý bản tin | Giữ yêu cầu trong queue `uploads`, chờ worker nhận |
| U8 | Celery worker/process con | [upload_tasks.py](../services/documents/upload_tasks.py), `ingest_upload()` | Nhận `document_id`; `task.request.id` là ID lần chạy được gửi từ API |
| U9 | Cùng process worker | `upload_jobs.py`, `claim_upload()` | Mongo cập nhật job hợp lệ thành `running`, cấp token và lease → job hoặc `None` |
| U10 | Cùng process worker | [ingestion.py](../services/documents/ingestion.py), `process_upload()` | Duy trì lease, kiểm tra scope/file/hash, gọi RAG |
| U11 | Cùng process worker | [rag.py](../services/documents/rag.py), `add_document_to_rag()` | Đọc/chia/tóm tắt/embedding; gửi yêu cầu upsert sang process Chroma |
| U12 | Worker gọi Chroma/Mongo/Redis | `ingestion.py`, cuối `process_upload()` | Công bố ready, lưu kết quả Mongo, báo finished vào Redis, trả về Celery |
| U13 | FastAPI | [upload_progress.py](../services/documents/upload_progress.py), `stream_upload()` | Nhận tiến trình, gửi kết quả cuối qua SSE rồi kết thúc |
| U14 | Trình duyệt | `chat.js`, `readUploadResult()` → `readUploadEvents()` | Đọc SSE, cập nhật thanh tiến trình, nhận `result` |

### 3.3. Trước `send_task()` đã có gì?

Trong `submit_upload()`, nhánh tài liệu mới có thứ tự:

```python
file_id = str(uuid4())
path = _file_path(file_id, filename)
save_file(path, contents)
job = open_upload(context, filename, digest, file_id=file_id)
```

`save_file()` ghi file tạm, `flush()`/`fsync()`, rồi đổi thành đường dẫn chính thức. `open_upload()` tạo/lấy bản ghi MongoDB bằng `find_one_and_update(..., upsert=True)` với `$setOnInsert`.

```text
Byte trong RAM API
→ file đầy đủ trong uploads
→ job MongoDB có status queued và file_path
→ send_task() gửi bản tin Redis
```

`queued` là nhãn code tự ghi vào MongoDB, **không phải bằng chứng Redis đã nhận bản tin**. `dispatched_at` cũng là mốc đặt trước khi gửi, không phải ACK chứng minh worker đã hoàn tất.

### 3.4. Chỗ gửi Redis và chỗ worker nhận

Trong `send_upload()`:

```python
celery_app.send_task("uploads.ingest", args=[job["document_id"]],
                     task_id=job["celery_task_id"], queue="uploads", retry=False)
```

Trong [celery_app.py](../services/documents/celery_app.py):

```python
celery_app = Celery(
    "tit_uploads", broker=cfg.CELERY_BROKER_URL, backend=cfg.CELERY_RESULT_BACKEND,
    include=["services.documents.upload_tasks"],
)
```

Thư viện dùng broker URL Redis để gửi bản tin. Redis transport của Kombu dùng thao tác kiểu `LPUSH` để thêm bản tin và `BRPOP` để chờ/lấy bản tin. Không cần viết lại vòng nhận queue trong project. Số dòng thư viện thay đổi theo phiên bản; tìm `Channel._put()` và `Channel._brpop_start()` trong `kombu/transport/redis.py` nếu cần đọc sâu.

Worker được Compose khởi động với `--queues=uploads,maintenance`. Khi nhận tên task `uploads.ingest`, Celery chọn hàm đã đăng ký:

```python
@celery_app.task(bind=True, name="uploads.ingest", resultrepr_maxsize=0)
def ingest_upload(task, document_id: str) -> dict:
    with mutation_lock():
        job = upload_jobs.claim_upload(document_id, task_id=task.request.id)
```

`bind=True` cung cấp đối tượng `task`; `task.request.id` là ID bản tin đang thực thi. Worker không nhận toàn bộ PDF qua Redis: nó nhận `document_id`, đọc job MongoDB rồi đọc file trong thư mục dùng chung.

### 3.5. Nhận job thất bại không đồng nghĩa bỏ người dùng

`claim_upload()` trả `None` khi không có bản ghi thỏa đủ điều kiện nhận quyền: job đang được xử lý với lease còn hạn, đã hoàn tất, thuộc lần chạy khác, đã hết hạn/bị xóa, hoặc trạng thái không được nhận trong lời gọi đó.

`ingest_upload()` đọc lại job. Nếu cùng lần chạy và đã có kết quả thì trả kết quả đó; nếu không thì `raise Ignore()`. Đây là bỏ qua **bản tin không được quyền xử lý**, không xóa tài liệu hay hủy một worker hợp lệ đang làm. Celery xử lý tín hiệu Ignore, không ghi một kết quả bình thường mới cho bản tin ấy.

### 3.6. Upload ảnh và lời nhắn gửi kèm

Nhánh ảnh trong `documents.py` gọi:

```python
result = await run_in_threadpool(_store_image, file_path, contents, filename, file_id,
                                 thread_id, user_id, is_temp_bool, project_id)
return JSONResponse(result)
```

Đây là thread trong FastAPI, không qua pipeline job Celery của tài liệu. Không áp cơ chế hash/job của tài liệu sang nhánh ảnh chỉ vì cùng route `/api/upload`.

Frontend đợi các tài liệu đính kèm hoàn thành rồi mới gửi lời nhắn tới chat. Nếu chỉ đính kèm file mà không có lời nhắn, nhánh `attachments.length && !message` hiển thị thông báo upload và kết thúc, không tự gửi một câu hỏi tóm tắt vào chat. Tóm tắt trong ingestion ở mục 5 vẫn được tạo. Câu hỏi đang chờ gửi trong bộ nhớ frontend chưa được lưu bền vững để tự gửi tiếp sau F5.

## 4. Luồng idempotent: gửi lại cùng tài liệu

### 4.1. Nhận diện bằng gì?

Trong [upload_jobs.py](../services/documents/upload_jobs.py):

```python
digest = content_digest(contents)
key = _identity(context, filename, digest)
job = collection.find_one({**key, **live_filter()})
```

`content_digest()` dùng SHA-256 của **byte gốc**, không phải hash văn bản sau OCR. Bộ danh tính là:

```text
user_id + thread_id + project_id + filename + content_sha256
```

Đổi tên file, đổi chat, đổi user hoặc đổi byte có thể tạo danh tính mới. Chỉ cùng nội dung đọc được về mặt ý nghĩa chưa đủ để coi là cùng file.

### 4.2. Quyết định theo trạng thái

| Job tìm được | `submit_upload()` làm gì? | Có tạo tài liệu mới không? |
|---|---|---|
| Không có / bản ghi đã hết hạn | Lưu file rồi tạo job `queued` | Có `document_id` mới |
| `queued` | Dùng lại job; cơ chế gửi quyết định có cần phát bản tin | Không |
| `running`, lease còn hạn | Dùng lại job đang chạy; `send_upload()` bỏ qua vì không queued | Không |
| `completed`, có `result` | API trả kết quả JSON đã lưu | Không, không gọi lại pipeline |
| `partial`, `error`, `interrupted` | Chuẩn bị retry, giữ `document_id`, tạo `celery_task_id` mới | Không tạo danh tính tài liệu mới |
| `running`, lease hết hạn | Có thể chuyển về `queued` với ID lần chạy mới | Giữ `document_id` |

Expired job bị loại ngay trong truy vấn bằng `live_filter()`, kể cả khi lượt TTL MongoDB chưa kịp xóa bản ghi.

### 4.3. Những lớp chống trùng phối hợp

1. Unique index MongoDB trên bộ danh tính ngăn tạo hai bản ghi cùng file/phạm vi.
2. `$setOnInsert` giữ bản ghi đã có thay vì đặt lại toàn bộ job.
3. `send_upload()` đặt `dispatched_at` theo điều kiện để tránh nhiều request cùng phát bản tin ngay lập tức.
4. `claim_upload()` nhận quyền bằng một thao tác MongoDB có điều kiện; ID lần chạy và lease ngăn nhận một job đang được giữ hợp lệ.
5. Khi ghi Chroma, chunk dùng ID ổn định và `upsert`:

   ```python
   record_ids = [f"{document_id}:chunk:{index}" for index in range(len(chunks))]
   record_ids.append(f"{document_id}:summary")
   ```

   Các ID cũ không thuộc tập mới được dọn trước khi ghi. Ghi lại cùng ID cập nhật bản ghi, không thêm bản sao có ID ngẫu nhiên.
6. Checkpoint tóm tắt giúp dùng lại nhóm đã hoàn thành khi namespace cấu hình/prompt khớp.

**Idempotent không có nghĩa mọi phép tính chỉ chạy đúng một lần.** Nếu worker chết và job được chạy lại, embedding hiện chưa có checkpoint để bỏ qua từng batch đã lưu: có thể tính lại rồi upsert cùng ID. Nếu chỉ F5 trong lúc worker khỏe, worker tiếp tục vòng lặp hiện tại, không bắt đầu lại vì thao tác F5.

### 4.4. Hai user, kể cả cùng chat

Ví dụ An và Bình cùng được truy cập một chat project, đều có quyền upload:

| Upload | User | Chat/project | File/hash | Kết quả nhận diện |
|---|---|---|---|---|
| Lần 1 | An | Cùng chat/project | `a.pdf`, hash X | Tạo job A |
| Lần 2 | An | Cùng chat/project | `a.pdf`, hash X | Dùng lại job A |
| Lần 3 | Bình | Cùng chat/project | `a.pdf`, hash X | Danh tính khác vì `user_id` khác |

Đây là quy tắc nhận diện upload, không tự cấp quyền đọc dữ liệu. API còn kiểm tra quyền chat/project. Nếu An có quyền sửa project còn Bình chỉ có quyền xem, Bình bị chặn upload trước khi tạo job. Chat cá nhân của An không tự trở thành dữ liệu Bình được đọc chỉ vì Bình có cùng file/hash. Tool tóm tắt trong project có cơ chế scope riêng để dùng summary của tài liệu đã được chia sẻ hợp lệ; xem [agent_tools/documents.py](../agent_tools/documents.py).

## 5. Tự động tóm tắt khi upload: điểm gọi thật sự

### 5.1. Tóm tắt được gọi từ pipeline Python

Trong [rag.py](../services/documents/rag.py), `add_document_to_rag()`:

```python
write_progress("chunking")
chunks = _split_documents(raw_docs)
# ... kiểm tra chunks ...
write_progress("summarizing")
summary = summarize_documents(chunks, job_context=job_context)
```

**`summarize_documents(...)` thực hiện tóm tắt.** `write_progress("summarizing")` chỉ báo bắt đầu bước đó. Không phải MongoDB trigger hay Beat tự quyết định tóm tắt một file mới.

```text
[Worker] ingest_upload()
→ process_upload()
→ add_document_to_rag()
→ _load_documents()
→ _split_documents()
→ summarize_documents()          ← tự gọi mỗi ingestion cần xử lý
→ tạo embedding, upsert Chroma
→ process_upload() chốt job
```

### 5.2. Cache và map–reduce

Trong [summarization.py](../services/documents/summarization.py), `summarize_documents()` mở kho tóm tắt theo context/ngôn ngữ:

```python
store = SummaryJobStore.open(job_context, language)
if store.final_summary:
    return SummaryResult(store.final_summary)
```

Nếu chưa có bản cuối, hàm gọi `_execute_map_reduce()`: nội dung ngắn vừa ngân sách dùng single; nội dung dài dùng map, các tầng reduce nếu cần, rồi final. `_invoke_groups_parallel()` đọc checkpoint và chỉ gọi nhóm còn thiếu; `SummaryJobStore.save_result()` lưu nhóm hoàn thành. Bản cuối được lưu qua `store.complete(result.text)`.

| Collection | Vai trò tóm tắt |
|---|---|
| `summary_jobs` | Context, ngôn ngữ và `final_summary` |
| `summary_job_checkpoints` | `job_id`, `stage`, `group_index`, `content`, thời hạn nếu có |
| `job_reloading` | Trạng thái upload tổng thể và response; không thay thế hai collection tóm tắt |

Hàm `_build_groq_llm()` trong [summary_model.py](../services/documents/summary_model.py) tạo client gọi model. Phần điều phối chạy trong worker của ingestion, model tóm tắt là dịch vụ bên ngoài. Nếu tool tóm tắt được gọi qua chat, cùng service tóm tắt có thể chạy từ API và dùng cache sau kiểm tra scope.

### 5.3. Hoàn tất, dở dang và lỗi reduce đang tồn tại

`process_upload()` truyền `publish=False`, nên RAG ghi summary ở trạng thái `ready=False`. Worker đăng ký project file nếu có, rồi khi summary hoàn tất mới gọi `rag.publish_document(document_id)`. Hàm này kiểm tra có đúng một summary không rỗng và có chunk, sau đó đặt `ready=True` trên bản ghi summary.

Nếu hết quota ngày được xử lý thành `partial`, bản nháp/checkpoint được giữ, summary trong Chroma chưa được công bố ready; job trả trạng thái partial để có thể tiếp tục. Lỗi khác được lưu thành `error` ở luồng xử lý lỗi.

Điều kiện gây lỗi `Reduce budget cannot combine summaries safely.` **vẫn còn trong code hiện tại**:

```python
groups = groups_by_budget(summaries, reduce_budget)
if len(groups) >= len(summaries):
    raise ValueError("Reduce budget cannot combine summaries safely.")
```

Phương án sửa điều kiện reduce đã được thảo luận nhưng người dùng tạm gác để đọc code. Tài liệu này không tuyên bố lỗi đó đã được sửa. Nếu lỗi xảy ra ở tóm tắt, lượt đó chưa đi đến bước embedding mới phía dưới.

## 6. SSE: tuần tự từ worker ghi mốc đến trình duyệt nhận

### 6.1. Tách hai đường dữ liệu

```text
GIAO VIỆC: API → Celery send_task → Redis queue uploads → worker

TIẾN TRÌNH: worker → Redis XADD → FastAPI XREAD → yield SSE → trình duyệt
```

SSE chạy ở **FastAPI**. Worker không trực tiếp giữ kết nối HTTP với trình duyệt. Mốc tiến trình được ghi bằng thư viện `redis`, không phải Celery tự sinh phần trăm.

```mermaid
sequenceDiagram
    participant B as Trình duyệt
    participant A as FastAPI
    participant R as Redis DB 0
    participant W as Celery worker
    participant M as MongoDB
    B->>A: POST /api/upload, Accept text/event-stream
    A->>M: Tạo hoặc lấy job sau khi lưu file
    A->>R: send_task vào queue uploads
    R-->>W: Worker nhận bản tin
    A-->>B: SSE queued 0%
    A->>R: XREAD key tiến trình, chờ sự kiện
    W->>R: XADD extracting 10%
    R-->>A: Trả sự kiện cho XREAD
    A-->>B: yield SSE extracting 10%
    Note over A,W: API chờ/đọc và worker xử lý song song
    W->>M: finish_upload lưu result
    W->>R: XADD finished true
    R-->>A: Trả sự kiện finished
    A->>M: get_upload đọc result
    M-->>A: Kết quả upload
    A-->>B: SSE result, completed thì 100%
    Note over A,B: API kết thúc generator, đóng Redis client của luồng
```

### 6.2. S1 — Frontend yêu cầu SSE; API tạo luồng

Trong [chat.js](../static/js/chat.js), `sendMessage()`:

```javascript
const uploadResponse = await fetch("/api/upload", {
    method: "POST",
    headers: {Accept: "text/event-stream"},
    body: formData
});
```

Sau `send_upload()`, [documents.py](../api/documents.py) kiểm tra header:

```python
if "text/event-stream" in str(request.headers.get("accept", "")):
    return StreamingResponse(stream_upload(job), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
```

Chính phản hồi của `POST /api/upload` được stream; không có endpoint upload-progress khác cần frontend gọi định kỳ. Job đã có result được trả JSON ngay; frontend hỗ trợ cả JSON và SSE.

### 6.3. S2 — Worker báo một mốc

Trong [ingestion.py](../services/documents/ingestion.py), worker gọi RAG với:

```python
on_stage=lambda stage: upload_progress.report_stage(job, stage)
```

Trong [rag.py](../services/documents/rag.py):

```python
write_progress = on_stage or (lambda stage: None)
write_progress("extracting")
```

Ở lượt upload này, `write_progress` trỏ tới hàm lambda đã nhận. Lambda giữ sẵn `job`, nên RAG chỉ cần đưa `stage`; lời gọi tương đương `report_stage(job, "extracting")`. Nếu bên gọi không cung cấp `on_stage`, hàm dự phòng nhận stage nhưng không làm gì.

### 6.4. S3 — Code ghi sự kiện thật vào Redis

Trong [upload_progress.py](../services/documents/upload_progress.py):

```python
def report_stage(job: dict, stage: str) -> None:
    publish_progress(job, {"stage": stage, "percent": cfg.RAG_UPLOAD_STAGE_PERCENT[stage]})
```

`progress_publisher()` tạo Redis client bằng `redis.Redis.from_url(cfg.CELERY_BROKER_URL, ...)`, tức **DB 0** trong cấu hình Compose. `publish_progress()` thực hiện:

```python
with progress_publisher().pipeline() as pipeline:
    pipeline.xadd(progress_key(job), {"data": json.dumps(event)}, maxlen=64, approximate=False)
    pipeline.expire(progress_key(job), 86400)
    pipeline.execute()
```

`pipeline` ở đây là nhóm lệnh Redis. `XADD` thêm một entry vào Redis Stream; `execute()` thực thi nhóm lệnh. Key được tạo bằng:

```python
return f"uploads:progress:{job['document_id']}:{job['celery_task_id']}"
```

Ví dụ minh họa:

```text
Redis DB 0
└─ uploads:progress:doc-123:lan-chay-1
   ├─ entry 1: data = {"stage":"extracting","percent":10}
   ├─ entry 2: data = {"stage":"chunking","percent":25}
   └─ entry 3: data = {"stage":"summarizing","percent":30}
```

Giới hạn 64 entry mới nhất. TTL 86.400 giây được đặt lại mỗi lần ghi, kể cả sự kiện finished: thường hết hạn một ngày sau lần ghi cuối. Không xóa stream ngay khi xong, để API có thể đọc lại mốc đã phát. Redis hết hạn key này không xóa MongoDB, file hay Chroma. Báo tiến trình là best effort: lỗi Redis được ghi log, không làm riêng việc báo mốc khiến RAG thất bại.

### 6.5. S4 — FastAPI chờ đọc Redis

Trong `stream_upload(job)`:

```python
client = async_redis.Redis.from_url(cfg.CELERY_BROKER_URL, decode_responses=True,
                                   socket_connect_timeout=2, socket_timeout=3)
cursor = "0-0"
next_check = 0
redis_connected = True
```

Đầu vào là job đã xác thực/phân quyền ở route, đặc biệt `document_id` và `celery_task_id`. Đầu ra là các chuỗi SSE được tạo dần bởi async generator.

```python
yield sse({"stage": "queued", "percent": 0})
# Trong vòng while True:
messages = await client.xread({progress_key(job): cursor}, block=1000, count=32)
```

`queued 0%` là sự kiện khởi đầu luồng, không phải kết luận mới đọc từ MongoDB. `cursor="0-0"` cho phép đọc từ các entry còn lưu, kể cả mốc đã được worker ghi trước đó.

`await xread()` **chỉ chờ lượt đọc Redis**, không chờ toàn bộ RAG. Có entry phù hợp thì trả dữ liệu; chưa có thì Redis chờ tối đa 1.000 ms. `count=32` là tối đa 32 entry, không phải đợi đủ 32. Event loop API có thể phục vụ công việc khác trong lúc await. Nếu Redis lỗi, code ghi cảnh báo, chờ một giây và tiếp tục; nhánh đọc MongoDB vẫn được kiểm tra.

### 6.6. S5 — FastAPI gửi từng entry thành SSE

```python
for _, entries in messages:
    for cursor, fields in entries:
        event = json.loads(fields["data"])
        if event.get("stage") in cfg.RAG_UPLOAD_STAGE_PERCENT:
            yield sse(event)
        finished = finished or event.get("finished", False)
```

`XREAD` lấy dữ liệu **Redis → RAM API**. `yield sse(event)` đưa dữ liệu **API → trình duyệt**. Đó là hai bước riêng. Cursor được cập nhật bằng ID entry vừa đọc.

Hàm `sse()` đóng gói đúng dạng HTTP SSE:

```python
def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
```

Worker ghi một mốc thì API có thể phát mốc đó trong lúc worker vẫn đang xử lý các bước sau. Redis trả lời lệnh đọc đang chờ; nó không tự gọi một HTTP API của FastAPI.

### 6.7. S6 — Worker chốt kết quả, API gửi kết quả cuối

Ở cuối nhánh thành công của [process_upload()](../services/documents/ingestion.py):

```python
upload_jobs.finish_upload(job, response)
upload_progress.publish_progress(job, {"finished": True})
return response
```

Thứ tự quan trọng: **lưu result MongoDB trước**, sau đó mới báo Redis. `return response` trả cho Celery, không trực tiếp trả HTTP cho trình duyệt.

Trong `stream_upload()`, khi đọc thấy finished hoặc đến mốc kiểm tra dự phòng:

```python
current = await run_in_threadpool(upload_jobs.get_upload, job["document_id"])
if current.get("result"):
    result = dict(current["result"])
    if result["status"] == "completed":
        result["percent"] = 100
    yield sse({"result": result})
    return
```

Đoạn trên là trích nhánh có result; code còn kiểm tra `current is None` trước khi truy cập. Ba trường hợp dừng:

| Điều kiện | Dữ liệu gửi ra | Hành vi |
|---|---|---|
| Job không còn hợp lệ / đã xóa / hết hạn | Result error | Kết thúc SSE |
| Job đã có result | Result cuối, completed thì 100% | Kết thúc SSE |
| Chưa có result nhưng `celery_task_id` đã đổi | Result trạng thái accepted, hướng dẫn lấy lại kết quả | Kết thúc SSE cũ |

MongoDB được kiểm tra ở lượt đầu, khi có finished, và khoảng mỗi 15 giây để dự phòng sự kiện Redis bị thiếu. Đây là kiểm tra **nội bộ API → MongoDB**, không phải browser gọi HTTP mỗi 15 giây. Code gửi thêm comment `: heartbeat\n\n`; heartbeat HTTP này khác heartbeat gia hạn lease của worker.

Khi generator kết thúc hoặc bị hủy vì trình duyệt ngắt kết nối, `finally` đóng Redis client bằng `await client.aclose()` trong `CancelScope(shield=True)`. Dọn client SSE không hủy công việc RAG.

### 6.8. S7 — Frontend cập nhật giao diện

Trong [chat.js](../static/js/chat.js):

```text
readUploadResult(response, onStage)
→ nếu Content-Type là text/event-stream: readUploadEvents(response, onStage)
→ response.body.getReader().read()
→ ghép buffer, tách sự kiện bằng dòng trống
→ parseSSEPart()
   ├─ có stage: gọi onStage(stage, percent) → updateUploadProgress()
   └─ có result: giữ kết quả cuối để trả cho sendMessage()
```

Đọc chunk HTTP không đồng nghĩa nhận đúng một sự kiện: frontend có buffer để xử lý sự kiện bị chia giữa nhiều chunk hoặc nhiều sự kiện trong một chunk. Luồng đóng mà không có result hợp lệ thì báo không xác nhận được kết quả upload.

### 6.9. Phần trăm là mốc ước lượng

Nguồn: `RAG_UPLOAD_STAGE_PERCENT` trong [config.py](../config.py).

| Stage | Mốc | Ý nghĩa khi bắt đầu bước |
|---|---:|---|
| `queued`, `saving` | 0 | Khởi đầu/chờ xử lý; saving là mốc cấu hình, worker hiện phát từ extracting |
| `extracting` | 10 | Đọc/trích xuất nội dung, OCR nếu cần |
| `chunking` | 25 | Chia chunk |
| `summarizing` | 30 | Tóm tắt |
| `indexing` | 75 | Embedding và ghi Chroma |
| `registering` | 95 | Đăng ký project file, chỉ khi có project |
| `publishing` | 98 | Công bố tài liệu ready |
| Result completed | 100 | Kết quả cuối đã được chốt |

Frontend tăng ước lượng giữa các mốc, có dấu `≈`; ví dụ 50% trong summarizing không có nghĩa đã tóm tắt đúng nửa tài liệu. Nó không tự tăng thành 100% trước result completed. SSE không bị áp thời hạn chờ 120 giây của nhánh JSON.

## 7. Bảng MongoDB `job_reloading`

### 7.1. Đây là collection gì?

Một bản ghi biểu diễn một danh tính upload còn hiệu lực, có thể trải qua nhiều lần thực thi. Nó lưu thông tin để API/worker phối hợp; **không chứa byte file**, không phải bảng các sự kiện phần trăm, không thay thế cache tóm tắt.

`COLLECTION = "job_reloading"` được định nghĩa trong [upload_jobs.py](../services/documents/upload_jobs.py). Tên collection hiện tại thay cho tên cũ `upload_jobs`. Tài liệu này không đổi schema, không chạy migration. Cơ chế migration hiện có được mô tả trong [celery-upload.md](celery-upload.md).

```mermaid
erDiagram
    JOB_RELOADING {
        ObjectId _id PK
        string document_id UK
        string user_id
        string thread_id
        string project_id
        string filename
        string content_sha256
        string file_path
        string ui_locale
        string status
        object result
        string error
        datetime created_at
        datetime updated_at
        datetime expires_at
        string celery_task_id
        datetime dispatched_at
        string worker_token
        datetime lease_until
    }
```

Sơ đồ là mô tả trường MongoDB, không phải SQL. Các trường có thể thiếu hoặc nhận `null` theo bảng dưới. Unique theo bộ danh tính được giải thích riêng, không phải từng trường trong bộ đều unique.

### 7.2. Các trường và thời điểm ghi

| Trường | Kiểu BSON / dạng dữ liệu | Khi nào ghi / đổi? | Ý nghĩa |
|---|---|---|---|
| `_id` | ObjectId | Mongo tạo khi insert | Khóa chính bản ghi |
| `document_id` | string UUID | Khi tạo upload | Mã tài liệu, giữ ổn định khi retry cùng job |
| `user_id` | string | `_identity()` | ID người upload; chuẩn hóa `""` nếu không có |
| `thread_id` | string | `_identity()` | Cuộc chat chứa upload |
| `project_id` | string | `_identity()` | Project; `""` nếu không có; có thể được đổi bởi luồng chuyển chat/project |
| `filename` | string | `_identity()` | Tên file gốc, thuộc bộ nhận diện |
| `content_sha256` | string SHA-256 hex | Tính trước khi tạo/tìm job | Hash byte gốc |
| `file_path` | string | `open_upload()` | Đường dẫn file trên ổ đĩa dùng chung; có thể là đường dẫn tương đối với project |
| `ui_locale` | string | `open_upload()` | Ngôn ngữ thông báo của lượt upload |
| `status` | string | Tạo/claim/finish/retry/revoke | Trạng thái tổng thể của job |
| `result` | object hoặc null | Ban đầu null; `finish_upload()` ghi; retry/claim xóa về null | Response upload: success, status, document_id, source, message |
| `error` | string hoặc null | `finish_upload()` khi success false; retry/claim đặt null | Thông báo lỗi gần nhất |
| `created_at` | BSON date, UTC | Khi insert | Thời điểm tạo job |
| `updated_at` | BSON date, UTC | Claim, heartbeat, finish, retry… | Thời điểm cập nhật gần nhất, có dùng trong điều kiện chống cập nhật bản ghi đã thay đổi |
| `expires_at` | BSON date, tùy chọn | Kế thừa chat nếu có | TTL cùng vòng đời chat; không phải thời hạn 24h của Redis |
| `celery_task_id` | string UUID | Tạo job; đổi khi tạo attempt retry/requeue | Mã lần chạy Celery, dùng chặn bản tin cũ |
| `dispatched_at` | BSON date hoặc null | Đặt trước khi gửi; có thể reset khi lỗi | Mốc giành quyền gửi; không bảo đảm broker đã nhận |
| `worker_token` | string UUID, tùy chọn | `claim_upload()` tạo; finish/requeue xóa trường | Mã quyền xử lý của lần nhận job; không phải PID hay user ID |
| `lease_until` | BSON date, tùy chọn | Claim đặt +90s; heartbeat gia hạn; finish/requeue xóa trường | Hạn quyền xử lý |

`user_id`/`thread_id`/`project_id` là liên kết logic được code kiểm tra; collection này không khai báo SQL foreign key. `stage` và `percent` không phải trường trong schema job hiện tại; chúng nằm trong sự kiện Redis.

### 7.3. Ví dụ bản ghi đang chờ

Ví dụ rút gọn, dùng Extended JSON để biểu diễn ObjectId/date; ID và hash dưới đây chỉ minh họa:

```json
{
  "_id": {"$oid": "6a0000000000000000000001"},
  "document_id": "doc-123",
  "user_id": "user-an",
  "thread_id": "chat-123",
  "project_id": "",
  "filename": "tailieu.pdf",
  "content_sha256": "<64-ky-tu-hex-SHA-256>",
  "file_path": "uploads/doc-123_tailieu.pdf",
  "ui_locale": "vi",
  "status": "queued",
  "result": null,
  "error": null,
  "created_at": {"$date": "2026-12-29T03:00:00Z"},
  "updated_at": {"$date": "2026-12-29T03:00:00Z"},
  "celery_task_id": "lan-chay-1",
  "dispatched_at": null
}
```

Khi claim: status thành running, thêm worker_token/lease_until. Khi hoàn tất: status thành completed, result được lưu, worker_token/lease_until bị unset; document_id và file_path vẫn giữ.

### 7.4. Status và các chuyển đổi

| Status trong Mongo | Ai ghi? | Ý nghĩa |
|---|---|---|
| `queued` | `open_upload()`, retry, `requeue_expired()` | File/job sẵn sàng chờ được nhận; có thể chưa gửi Redis |
| `running` | `claim_upload()` | Đã có quyền xử lý có thời hạn |
| `completed` | `finish_upload()`, hoặc `mark_ready()` khi tool hoàn tất bản partial | Ingestion đã hoàn tất, tài liệu đã được công bố ready |
| `partial` | `finish_upload()` | Tóm tắt dở dang được giữ để tiếp tục |
| `error` | Luồng bắt lỗi rồi `finish_upload()` | Xử lý gặp lỗi, job lưu thông báo |
| `interrupted` | Có thể từ dữ liệu cũ hoặc `revoke_uploads()` | Quyền xử lý bị thu hồi/gián đoạn; luồng xóa thường tiếp tục dọn bản ghi |

```mermaid
stateDiagram-v2
    [*] --> queued: File đã lưu và tạo job
    queued --> running: claim_upload
    running --> completed: Publish ready và finish_upload
    running --> partial: Giữ bản tóm tắt dở
    running --> error: Lỗi được ghi nhận
    running --> queued: Lease hết hạn và được requeue
    partial --> queued: Gửi lại file để retry
    error --> queued: Gửi lại file để retry
    partial --> completed: Tool hoàn tất summary và mark_ready
    queued --> interrupted: Thu hồi khi dọn dữ liệu
    running --> interrupted: Thu hồi khi dọn dữ liệu
    interrupted --> queued: Retry nếu scope vẫn hợp lệ
    interrupted --> [*]: Dọn job sau khi thu hồi
```

`accepted` là trạng thái response yêu cầu người dùng lấy lại kết quả khi chưa xác nhận xong, không phải status được ghi cho job bởi các hàm tạo/claim/finish trong luồng này. `extracting`, `summarizing`, `indexing` là stage tiến trình, khác status tổng thể.

### 7.5. Index và TTL

`ensure_upload_indexes()` tạo:

| Index | Ràng buộc / tác dụng |
|---|---|
| `(user_id, thread_id, project_id, filename, content_sha256)` | Unique: cùng danh tính chỉ một job |
| `document_id` | Unique: không dùng chung mã tài liệu cho hai job |
| `(status, created_at)` | Hỗ trợ tìm job theo trạng thái/thời gian |
| `(status, dispatched_at)` | Hỗ trợ đối soát/gửi lại |
| `expires_at` | TTL `expireAfterSeconds=0`; xóa bản ghi khi đến thời điểm nếu trường có tồn tại |

MongoDB TTL xóa theo đợt nên query còn dùng `live_filter()` để không tái sử dụng bản ghi hết hạn. TTL trên job không tự thể hiện một transaction dọn file/Chroma; các luồng dọn tài liệu/chat có logic riêng.

## 8. File lock, lease và phục hồi: mỗi cái giải quyết việc gì?

### 8.1. File lock bảo vệ đoạn sửa dữ liệu ngắn

Trong [mutations.py](../services/documents/mutations.py):

```python
def serialized_mutation(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        with mutation_lock():
            return function(*args, **kwargs)
    return guarded
```

`mutation_lock()` lấy đối tượng FileLock theo PID/path, được cache trong process. API và worker phối hợp qua file `/app/data/rag-mutation.lock` trên mount dùng chung. File không lưu nội dung tài liệu hay danh sách job; hệ điều hành quản lý việc giữ khóa. File còn tồn tại không chứng minh đang có ai giữ khóa.

`_prepare_document()` và `submit_upload()` đều có decorator. Trong đường gọi lồng nhau, cùng thread dùng lại cùng đối tượng FileLock nên có thể lấy khóa lồng; chỉ thoát lớp ngoài cùng mới nhả khóa thật. Decorator ở submit giúp bảo vệ cả khi hàm được gọi trực tiếp.

Khóa không giữ suốt OCR/tóm tắt/embedding. RAG tính embedding bên ngoài khóa rồi kiểm tra quyền và upsert từng batch trong khóa. Khóa chỉ phối hợp những đoạn cũng chủ động dùng cơ chế khóa ấy.

### 8.2. Lease bảo vệ quyền xử lý trong thời gian dài

```text
claim_upload: cấp worker_token và lease_until = hiện tại +90 giây
keep_upload_alive: thread heartbeat gọi renew_upload khoảng mỗi 30 giây
finish_upload: lưu kết quả và xóa token/lease
```

90 giây không phải giới hạn tổng thời gian RAG. Nếu worker chết, không gia hạn được; job running còn trong MongoDB có thể được nhận diện là hết quyền. `assert_owner()` dùng token, trạng thái, project và hạn lease để chặn một worker cũ ghi/chốt job sau khi đã mất quyền. Hết lease không chứng minh process chết; chỉ chứng minh quyền không được gia hạn kịp.

Điểm cấp hạn trong [claim_upload(), upload_jobs.py](../services/documents/upload_jobs.py#L172):

```python
{
    "lease_until": timestamp + timedelta(seconds=LEASE_SECONDS),
}
```

Đây là một trường trong dictionary cập nhật MongoDB; `LEASE_SECONDS = 90` ở đầu cùng file. Khi worker nhận quyền, nó đồng thời tạo `worker_token` mới. Token là mã quyền của lần nhận job, không phải PID, user ID hay `celery_task_id`.

Điểm đặt nhịp gia hạn trong [keep_upload_alive(), ingestion.py](../services/documents/ingestion.py#L25):

```python
def heartbeat():
    while not stopped.wait(upload_jobs.LEASE_SECONDS / 3):
        try:
            upload_jobs.renew_upload(job)
        except Exception:
            logger.exception("Lost upload lease for %s", job["document_id"])
            return
```

`90 / 3 = 30` giây. `stopped.wait()` chờ nhưng có thể thức dậy sớm khi được phát tín hiệu dừng. Thread này được khởi động khi vào `with keep_upload_alive(job)`; khi ra khỏi khối, `finally` gọi `stopped.set()` và chờ thread kết thúc tối đa một giây. `join(timeout=1)` là thời gian chờ dọn dẹp, không phải lịch gia hạn thêm mỗi giây.

Thao tác gia hạn thật nằm trong [renew_upload(), upload_jobs.py](../services/documents/upload_jobs.py#L194):

```python
def renew_upload(job: dict) -> None:
    updated = get_collection(COLLECTION).update_one(owner_filter(job), {"$set": {
        "lease_until": now() + timedelta(seconds=LEASE_SECONDS), "updated_at": now(),
    }})
    if not updated.matched_count:
        raise UploadOwnershipLost("Upload no longer belongs to this worker.")
```

`owner_filter(job)` yêu cầu job vẫn running, token/project khớp, chưa hết lease và chưa hết hạn bản ghi. Không khớp thì không được tự gia hạn lại quyền cũ.

Ví dụ khi worker khỏe:

```text
10:00:00 claim job  → lease_until = 10:01:30
10:00:30 gia hạn   → lease_until = 10:02:00
10:01:00 gia hạn   → lease_until = 10:02:30
... tiếp tục trong lúc xử lý ...
finish_upload     → ghi result, xóa worker_token và lease_until
```

Nếu worker chết sau lần gia hạn lúc 10:01:00, hạn trong ví dụ vẫn là 10:02:30. Qua hạn, job **đủ điều kiện** cho cơ chế phục hồi; MongoDB không tự đổi status ngay tại thời điểm đó. Phải có bản tin hợp lệ được nhận lại, một lượt `recover_uploads()` hoặc một lượt người dùng gửi lại file để thực hiện bước nhận/requeue tương ứng. Mục 11 giải thích khi không có Beat.

### 8.3. Beat tự gọi phục hồi; người dùng không gọi API này

Trong [celery_app.py](../services/documents/celery_app.py):

```python
beat_schedule={
    "recover-uploads": {
        "task": "uploads.recover",
        "schedule": cfg.UPLOAD_RECOVERY_SECONDS,
        "options": {"queue": "maintenance", "expires": cfg.UPLOAD_RECOVERY_SECONDS},
    },
},
```

`UPLOAD_RECOVERY_SECONDS` mặc định 30. Compose bật `--beat`. Đến lịch, Beat gửi một task khác tên `uploads.recover` vào queue maintenance. Worker gọi:

```python
@celery_app.task(name="uploads.recover", ignore_result=True)
def recover_pending_uploads() -> int:
    return recover_uploads()
```

Trong [recover_uploads()](../services/documents/upload_dispatcher.py): tìm job còn hiệu lực ở trạng thái queued hoặc running đã hết lease, duyệt tối đa 100 bản ghi theo thứ tự đối soát. Job running hết hạn được `requeue_expired()` chuyển queued, đổi task ID để chặn bản tin cũ; sau đó gọi lại `send_upload(job)`.

Tác vụ này không tự OCR/tóm tắt/embedding và không phục hồi các API khác. Nó gửi lại yêu cầu cho **cùng pipeline upload**. Không tự chạy lại completed/partial/error qua lượt quét này.

```text
API đã lưu file + job nhưng chết trước send_task
→ Mongo còn queued
→ recover_uploads tìm thấy và thử gửi

Worker chết trong lúc running
→ hết lease
→ recover_uploads requeue attempt mới và thử gửi
```

30 giây là lịch gửi việc kiểm tra, không bảo đảm thực thi đúng mỗi 30 giây. Worker hiện nghe cả uploads và maintenance với concurrency mặc định 1; đang chạy RAG thì maintenance phải chờ chỗ. Repo không đặt ưu tiên riêng giữa hai queue; không diễn giải thứ tự `--queues=uploads,maintenance` là phải làm hết uploads mới đến maintenance.

Celery còn có late ACK, reject khi process con mất và Redis visibility timeout 86.400 giây. Đó là cơ chế giao lại bản tin ở tầng broker; lease/token/recovery là cơ chế quyền job ở MongoDB. Không đồng nhất lease 90 giây với visibility timeout 24 giờ hay TTL tiến trình 24 giờ.

## 9. F5, restart và giới hạn hiện tại

| Tình huống | Hành vi hiện tại |
|---|---|
| F5 khi file chưa được API nhận/lưu xong | Có thể ngắt upload; chưa bảo đảm đã có file/job để xử lý |
| F5 sau khi file đầy đủ và job đã lưu, worker khỏe | Worker tiếp tục; HTTP/SSE cũ đóng |
| F5 khi đang embedding/upsert | Worker tiếp tục vòng lặp, không tính lại chỉ vì F5 |
| Restart riêng API, worker/Redis/Mongo/Chroma vẫn hoạt động | Worker đang xử lý có thể tiếp tục; kết nối HTTP phải tạo lại |
| API chết sau lưu job, trước gửi bản tin | Tác vụ phục hồi có thể phát lại job queued |
| Chính worker chết | Không chạy liên tục trong thời gian chết; redelivery/recovery có thể chạy lại sau khi dịch vụ hoạt động và đủ điều kiện |
| Worker chạy lại ingestion giữa bước embedding | Có thể tính lại embedding; ID ổn định + upsert tránh nhân bản vector |
| SSE Redis bị thiếu sự kiện | API kiểm tra MongoDB dự phòng để lấy kết quả |

Sau F5, UI **chưa tự khôi phục thanh tiến trình hoặc lượt gửi đang chờ**. Người dùng chọn lại cùng file trong cùng tài khoản/chat/project để dùng lại job: nếu đang chạy có thể đọc lại mốc, nếu đã hoàn thành trả JSON kết quả cũ. Câu hỏi gửi kèm nhưng chưa được gửi sang chat chưa được cơ chế upload này lưu để tự tiếp tục.

Nhánh không yêu cầu SSE trong API dùng `wait_upload()`: chờ result Celery bằng một executor giới hạn riêng rồi đọc kết quả MongoDB. Mặc định chờ 120 giây, không có nghĩa worker bị hủy sau 120 giây. Khi chưa xác nhận được, API có thể trả HTTP 202 với result accepted. Nhánh ảnh và nhánh cache hoàn tất trả JSON.

## 10. Những việc lặp theo giây: chạy khi nào, code ở đâu?

### 10.1. Bảng phân biệt lúc rảnh và lúc có upload

Phạm vi bảng là luồng upload, Celery, Redis và Docker đang dùng cho luồng này. Chu kỳ gửi/lên lịch không đồng nghĩa việc được thực thi chính xác ở giây đó; còn phụ thuộc hàng đợi, thời gian xử lý và kết nối.

| Việc | Nhịp / điều kiện thời gian | Chạy ở đâu? | Không upload vẫn có? | Nguồn cấu hình / code |
|---|---|---|---|---|
| Beat gửi việc phục hồi | Mặc định 30 giây/lần | Beat gửi qua Redis, worker thực thi | **Có** khi Beat bật | [config.py](../config.py#L146): `UPLOAD_RECOVERY_SECONDS`; [celery_app.py](../services/documents/celery_app.py#L30): `beat_schedule`; [compose.yaml](../compose.yaml#L48): `--beat` |
| Heartbeat của **dịch vụ Celery worker** | Thư viện mặc định 2 giây khi heartbeat được bật | Celery worker | **Có**; không cần job upload | Thư viện `celery.worker.heartbeat.Heart`; xem mục 10.2 |
| Heartbeat **gia hạn lease của job** | `LEASE_SECONDS / 3`, tức 30 giây | Thread `upload-lease` trong process đang làm RAG | **Không**, chỉ khi đang ở khối xử lý job | [ingestion.py](../services/documents/ingestion.py#L25): `keep_upload_alive()`; [upload_jobs.py](../services/documents/upload_jobs.py#L194): `renew_upload()` |
| SSE đọc MongoDB dự phòng và gửi comment heartbeat | Lượt đầu, khoảng mỗi 15 giây; finished thì kiểm tra ngay | FastAPI, trong `stream_upload()` | Chỉ khi luồng SSE đang mở và còn chờ kết quả | [upload_progress.py](../services/documents/upload_progress.py#L81): `next_check`, `yield ": heartbeat..."` |
| SSE chờ đọc Redis | `XREAD block=1000`: chờ tối đa 1 giây mỗi lượt, có sự kiện có thể trả sớm | FastAPI | Chỉ khi luồng SSE đang mở | [upload_progress.py](../services/documents/upload_progress.py#L67); không phải một task Beat mỗi giây |
| Frontend ước lượng phần trăm | Mặc định 500 ms | Trình duyệt | Chỉ khi tiến trình upload tương ứng còn hoạt động | [config.py](../config.py#L151): `UPLOAD_PROGRESS_INTERVAL_MS`; [chat.js](../static/js/chat.js#L821): `updateUploadProgress()`; không gửi HTTP mỗi 500 ms |
| Docker healthcheck Redis | 5 giây/lần | Docker chạy `redis-cli ping` trong container Redis | **Có** khi container hoạt động | [compose.yaml](../compose.yaml#L31): `healthcheck.interval: 5s` |
| Redis đồng bộ AOF | `everysec`: khoảng mỗi giây khi có dữ liệu ghi cần đồng bộ | Redis server | Có thể có vì tác vụ nền vẫn ghi Redis | [compose.yaml](../compose.yaml#L26): `--appendonly yes --appendfsync everysec` |
| Redis lưu snapshot RDB | Đạt một trong các ngưỡng thời gian + số thay đổi, không phải lịch cố định duy nhất | Redis server tạo process lưu nền | Có thể có dù không upload | Cấu hình `save` của Redis đang chạy; xem mục 10.4 |

Nếu không có upload đang chạy và không có kết nối SSE upload, **thread gia hạn job và vòng SSE không chạy**. Beat, heartbeat dịch vụ Celery, Docker healthcheck và các cơ chế lưu dữ liệu Redis vẫn có thể hoạt động.

Worker còn có vòng chờ nhận bản tin Redis do Celery/Kombu triển khai bằng `BRPOP`; đây là chờ I/O, không phải đến 30 giây mới kiểm tra queue. Mốc 30 giây của Beat đọc **job MongoDB**, không phải lịch nhận task từ queue.

### 10.2. Ba thứ cùng được gọi là heartbeat

| Tên | Đang nói điều gì? | Có gia hạn `job_reloading.lease_until` không? |
|---|---|---|
| Celery worker heartbeat | “Dịch vụ worker còn hoạt động”, phục vụ sự kiện/trạng thái worker | Không |
| Upload lease heartbeat | “Lần xử lý này vẫn giữ quyền làm job” | **Có**, qua `renew_upload()` |
| SSE heartbeat comment | Một comment giữ hoạt động trên kết nối HTTP đang chờ | Không |

Heartbeat Celery là phần mặc định của thư viện, không có hàm định nghĩa tương ứng trong source project. Compose hiện không truyền `--without-heartbeat` hoặc một khoảng heartbeat riêng. Trong container đã kiểm tra, nguồn là:

```text
/usr/local/lib/python3.11/site-packages/celery/worker/heartbeat.py
    class Heart, phương thức __init__

/usr/local/lib/python3.11/site-packages/celery/worker/consumer/heart.py
    bước khởi động Heart của worker
```

Dòng chọn nhịp trong thư viện:

```python
self.interval = float(interval or 2.0)
```

Có thể tự xem nguồn đang cài bằng lệnh chỉ đọc:

```bash
docker compose exec worker python -c "import inspect; from celery.worker.heartbeat import Heart; print(inspect.getsourcefile(Heart)); print(inspect.getsource(Heart.__init__))"
```

Tài liệu chính thức cũng mô tả mặc định 2 giây: [Celery worker heartbeat](https://docs.celeryq.dev/en/stable/internals/reference/celery.worker.heartbeat.html). Đây không phải lệnh gọi LLM, không chạy lại RAG và không thay cho lease của từng job.

Lease heartbeat có source riêng trong project, đã trình bày ở mục 8.2. SSE heartbeat nằm tại [upload_progress.py](../services/documents/upload_progress.py#L97):

```python
next_check = monotonic() + 15
yield ": heartbeat\n\n"
```

Trong cùng vòng lặp, điều kiện vào phần kiểm tra là:

```python
if finished or monotonic() >= next_check:
    current = await run_in_threadpool(upload_jobs.get_upload, job["document_id"])
```

Frontend không cần gọi lại một API tiến trình mỗi 15 giây. Những dòng này chạy ở FastAPI trong kết nối SSE đã mở. Khi result được gửi rồi `return`, hoặc kết nối bị hủy, vòng này kết thúc.

### 10.3. Beat 30 giây gọi gì, ở đâu?

Điểm đặt giá trị là [config.py](../config.py#L146):

```python
UPLOAD_RECOVERY_SECONDS = _env_int("UPLOAD_RECOVERY_SECONDS", 30, 5)
```

`30` là mặc định; `5` là giá trị tối thiểu được hàm đọc cấu hình chấp nhận, không phải một nhịp kiểm tra thứ hai.

Lần theo code:

```text
compose.yaml: --beat
→ celery_app.py: beat_schedule, schedule=cfg.UPLOAD_RECOVERY_SECONDS
→ Beat gửi task uploads.recover vào queue maintenance
→ upload_tasks.py: recover_pending_uploads()
→ upload_dispatcher.py: recover_uploads()
→ đọc collection MongoDB job_reloading
→ queued hoặc running đã hết lease: thử send_upload(job)
```

Phần điều kiện tìm job thực tế trong [recover_uploads()](../services/documents/upload_dispatcher.py#L77):

```python
query = {"$and": [upload_jobs.live_filter(), {"$or": [
    {"status": "queued"}, {"status": "running", "lease_until": {"$lte": upload_jobs.now()}},
]}]}
```

Không có điều kiện “chỉ lên lịch khi người dùng upload”: lịch vẫn gửi task kiểm tra lúc rảnh. Một lượt có thể không gửi lại job nào và trả `0`. Đó là chi phí của thiết kế phục hồi định kỳ hiện tại.

`UPLOAD_RECOVERY_SECONDS` còn được dùng trong điều kiện đặt/gửi lại `dispatched_at` của `send_upload()`. Vì vậy đổi giá trị này không chỉ đổi lịch Beat, mà còn đổi khoảng bảo vệ gửi lại bản tin queued. Không nhầm nó với thời hạn lease 90 giây.

### 10.4. Docker ping, Redis AOF và Redis snapshot: code nào làm?

**Docker ping mỗi 5 giây** được khai báo ở [compose.yaml](../compose.yaml#L31):

```yaml
healthcheck:
  test: [CMD, redis-cli, ping]
  interval: 5s
  timeout: 3s
  retries: 10
```

`interval` mới là nhịp lặp. `timeout: 3s` là hạn chờ của một lượt; `retries: 10` là ngưỡng thất bại liên tiếp để đánh giá sức khỏe, không phải cứ 3 giây lại chạy một lượt hoặc tạo 10 task upload.

**Redis AOF** được bật ở [compose.yaml](../compose.yaml#L26):

```yaml
command: [redis-server, --appendonly, "yes", --appendfsync, everysec]
```

Redis ghi nhật ký các thao tác thay đổi dữ liệu để phục hồi khi khởi động. `everysec` yêu cầu đồng bộ AOF xuống đĩa khoảng mỗi giây khi cần. Không phải cứ mỗi giây lại lưu lại toàn bộ PDF hay gọi pipeline upload. Volume `redis_data:/data` giữ dữ liệu Redis ngoài vòng đời của một container.

**Redis snapshot RDB** là nguồn các dòng `Background saving ... DB saved on disk`. Compose hiện không đặt `--save`; các ngưỡng bên dưới được đọc từ Redis đang chạy ngày 30/12/2026 bằng:

```bash
docker compose exec redis redis-cli CONFIG GET save appendonly appendfsync
```

Kết quả liên quan:

```text
save = 3600 1 300 100 60 10000
appendonly = yes
appendfsync = everysec
```

| Cặp `save` | Khi Redis đủ điều kiện lưu snapshot |
|---|---|
| `3600 1` | Đã qua ít nhất 3.600 giây từ lần lưu trước, và có ít nhất 1 thay đổi kể từ lần lưu đó |
| `300 100` | Đã qua ít nhất 300 giây, và có ít nhất 100 thay đổi |
| `60 10000` | Đã qua ít nhất 60 giây, và có ít nhất 10.000 thay đổi |

Chỉ cần đạt một trong các ngưỡng. Đây không phải ba task luôn chạy đúng mỗi 60/300/3.600 giây. `100 changes` cũng không có nghĩa 100 tài liệu hay 100 key khác nhau.

RDB là chụp dataset Redis; AOF là nhật ký các thao tác ghi. Cả hai có thể cùng bật. Thao tác chạy/lưu này nằm trong Redis server, không có hàm Python của project tự ghi snapshot mỗi giây. Xem [Redis persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/).

### 10.5. Vì sao không thao tác mà log vẫn chạy?

```text
Không có người upload
→ Beat vẫn đến lịch
→ gửi bản tin kiểm tra qua Redis
→ worker nhận, đọc MongoDB, kết thúc với 0 job được gửi lại
→ gửi/nhận/xác nhận bản tin vẫn tạo ghi dữ liệu Redis
→ có thể đạt ngưỡng lưu snapshot RDB
```

Ví dụ một lượt kiểm tra có ba dòng:

```text
17:10:04 ... Beat ... Sending due task
17:10:04 ... MainProcess ... received
17:10:04 ... ForkPoolWorker ... succeeded ...: 0
17:10:34 ... Beat ... Sending due task
```

Các dòng sát nhau không phải nhiều lượt RAG: một lượt in nhiều thông báo, rồi khoảng 30 giây sau có lượt kiểm tra tiếp. `0` là số upload được phát lại trong lượt đó, không phải lỗi và cũng không chứng minh collection MongoDB hoàn toàn trống. `ForkPoolWorker-2` là tên process con, không chứng minh đang chạy hai upload.

Muốn xem riêng từng loại log bằng Git Bash trong thư mục project:

```bash
docker compose logs --tail 30 -f worker
```

```bash
docker compose logs --tail 30 -f redis
```

Các lệnh này chỉ xem log; Ctrl+C thoát xem log mà không dừng service. Giảm mức log chỉ giảm dòng hiển thị, không ngừng tác vụ định kỳ hoặc thao tác lưu Redis.

### 10.6. Thời hạn khác với nhịp định kỳ

| Giá trị | Nó giới hạn gì? | Không diễn giải thành |
|---|---|---|
| Lease 90 giây | Hạn quyền của một worker trên một job, có gia hạn | RAG buộc phải hoàn thành trong 90 giây |
| Visibility timeout 86.400 giây | Điều kiện/thời gian giao lại bản tin chưa ACK ở broker | Chu kỳ gia hạn hoặc deadline tự hủy RAG |
| TTL stream Redis 86.400 giây | Hạn lưu mốc tiến trình, đặt lại khi ghi mốc | Redis xử lý RAG mỗi ngày |
| `result_expires=86400` | Hạn lưu result Celery trong Redis DB 1 | Xóa job MongoDB sau một ngày |
| `UPLOAD_WAIT_SECONDS=120` | Chờ result ở nhánh HTTP JSON | Hủy worker sau 120 giây |
| `XREAD block=1000` | Thời gian tối đa chờ một lượt đọc Redis | Đợi RAG hoàn tất hoặc đợi đủ 32 sự kiện |
| `restart: unless-stopped` | Chính sách khởi động lại service khi phù hợp | Một task upload chạy mỗi vài giây |

## 11. Nếu bỏ Beat: mất gì và cần làm gì?

**Đây là phân tích phương án, chưa được áp dụng. Code hiện tại vẫn có `beat_schedule` và Compose vẫn bật `--beat`.** Bảng này giả sử chỉ ngừng lịch phục hồi Beat, giữ nguyên phần nhận task, lease, idempotent, SSE và Redis.

### 11.1. Các tình huống cụ thể

| Tình huống | Khi không có Beat, giữ nguyên code còn lại | Cần làm gì? |
|---|---|---|
| F5 hoặc restart riêng API khi worker khỏe và đã nhận việc | Worker vẫn tiếp tục RAG | Không cần phục hồi công việc; UI/SSE cần kết nối lại như mục 9 |
| Task đã nằm trong Redis, worker chưa chạy | Worker có thể nhận khi bật lại, nếu bản tin còn được giữ | Khởi động worker |
| API lưu đủ file + job MongoDB rồi chết trước `send_task()` | Có thể còn job queued nhưng không có bản tin Redis để nhận | Người dùng gửi lại đúng file hoặc quản trị chạy phục hồi một lượt |
| Không kết nối được Redis ở lúc gửi; job/file đã lưu | Redis hoạt động lại không tự đọc collection job để phát task còn thiếu | Gửi lại file hoặc chạy phục hồi một lượt khi dịch vụ đã hoạt động |
| Bản tin Redis bị mất nhưng MongoDB và file vẫn còn | Worker không tự biết để tìm job đó chỉ bằng việc nghe queue | Gửi lại file hoặc chạy phục hồi thủ công |
| Worker chết giữa RAG | Có thể được Celery giao lại, nhưng không bảo đảm chạy tiếp với logic claim/Ignore hiện tại | Đợi lease cũ hết hạn, rồi gửi lại file hoặc chạy phục hồi một lượt |
| Job partial hoặc error | Beat hiện tại vốn không tự retry hai trạng thái này | Khắc phục nguyên nhân/quota, rồi gửi lại; partial còn có tool tiếp tục tóm tắt |
| File chưa được lưu đầy đủ và chưa tạo job | Beat cũng không có đủ job/file để phục hồi | Gửi lại file nguồn |

### 11.2. Vì sao không thể chỉ dựa vào Celery giao lại task?

Code bật `task_acks_late=True` và `task_reject_on_worker_lost=True`, cho phép các cơ chế giao lại bản tin khi có sự cố. Tuy nhiên điều kiện nhận job của project là một lớp riêng:

```text
Worker cũ chết, MongoDB vẫn running và lease cũ chưa hết
→ bản tin được giao lại sớm
→ claim_upload() không nhận job vì quyền cũ vẫn còn hạn
→ ingest_upload() nhận job=None
→ không có result thích hợp, nên raise Ignore()
→ bản tin đó được ACK bỏ qua
→ sau khi lease hết hạn, có thể không còn bản tin để kích hoạt xử lý
```

Xem [claim_upload()](../services/documents/upload_jobs.py#L158) và [ingest_upload()](../services/documents/upload_tasks.py#L13). Celery mô tả `Ignore` là không ghi trạng thái task mới nhưng bản tin vẫn được acknowledged: [Celery Ignore](https://docs.celeryq.dev/en/stable/userguide/tasks.html#ignore).

Nếu bản tin hợp lệ được giao lại **sau** khi lease đã hết hạn thì `claim_upload()` có thể nhận được. Vì vậy không kết luận “worker chết thì luôn kẹt”, cũng không khẳng định “Celery luôn tự xử lý hết”. Việc giao lại còn tùy dạng sự cố; cấu hình visibility timeout Redis hiện là 24 giờ, không nên coi mọi sự cố đều có redelivery ngay. [Celery với Redis](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html#visibility-timeout).

### 11.3. Cách người dùng và quản trị phục hồi khi cần

**Người dùng:** gửi lại đúng tên file, đúng byte, trong cùng tài khoản/chat/project. `submit_upload()` nhận diện job cũ. Với running thì phải chờ lease hết hạn; với error/partial thì cần nguyên nhân lỗi đã được xử lý. API tiếp tục gọi `send_upload()` khi đủ điều kiện. Gửi lại completed chỉ trả kết quả đã có.

**Quản trị:** khi MongoDB, Redis và worker đã hoạt động, có thể chủ động chạy hàm đang có trong repo một lượt:

```bash
docker compose exec worker python -c "from services.documents.upload_dispatcher import recover_uploads; print(recover_uploads())"
```

Lệnh tạo một process Python cho lần gọi này trong container worker; không thêm một Celery worker chạy lâu dài và không tạo lịch Beat. Hàm tìm job MongoDB queued hoặc running hết lease, tối đa 100 bản ghi/lượt, requeue nếu cần và thử gửi task upload. Số in ra là số task upload đã gửi trong lượt đó. Trả `0` có thể là chưa có job đủ điều kiện hoặc khoảng bảo vệ gửi lại chưa qua; không có nghĩa chắc chắn database trống.

Nếu lease cũ còn hạn, đợi đến hạn (mặc định tối đa khoảng 90 giây từ lần gia hạn cuối) rồi mới mong job running đủ điều kiện. Nếu MongoDB hoặc Redis vẫn lỗi, phải khôi phục kết nối trước. Lệnh này không tự sửa lỗi nội dung file, lỗi thuật toán reduce hoặc quota LLM.

### 11.4. Bỏ Beat không làm toàn bộ hệ thống ngừng có nhịp nền

Ngừng lịch Beat chỉ loại bỏ việc tự gửi `uploads.recover` mỗi 30 giây. Heartbeat dịch vụ Celery, chờ nhận queue, Redis AOF/RDB, Docker healthcheck và TTL vẫn có cơ chế riêng. Có job đang xử lý thì lease heartbeat vẫn cần thiết với thiết kế hiện tại; có SSE đang mở thì vòng đọc Redis/MongoDB vẫn tồn tại.

Tách process giúp worker khỏe tiếp tục khi API restart. Beat phục hồi bổ sung giúp công việc bị bỏ sót hoặc mất quyền được thử giao lại tự động. Giảm tần suất Beat vẫn là kiểm tra lúc rảnh; ngừng Beat chuyển một số trách nhiệm phục hồi sang người dùng/quản trị. Mọi phương án sửa code hoặc cấu hình sẽ được chốt riêng, không được thực hiện chỉ bởi việc cập nhật tài liệu này.

## 12. Mục lục tra code theo câu hỏi

| Muốn tìm gì? | Mở file / tên hàm |
|---|---|
| Nhận upload, chọn tài liệu hay ảnh, chọn SSE hay JSON | [api/documents.py](../api/documents.py), `upload_document()` |
| Chuẩn bị chat/quyền rồi tạo/lấy job | `api/documents.py`, `_prepare_document()` |
| Tính hash, tìm job cũ, lưu file, retry | [upload_jobs.py](../services/documents/upload_jobs.py), `submit_upload()` |
| Ghi byte file tạm rồi đổi tên | `upload_jobs.py`, `save_file()` |
| Insert MongoDB trước khi gửi Celery | `upload_jobs.py`, `open_upload()` |
| Gửi vào queue Redis | [upload_dispatcher.py](../services/documents/upload_dispatcher.py), `send_upload()` |
| Task được worker nhận vào hàm nào | [upload_tasks.py](../services/documents/upload_tasks.py), `ingest_upload()` |
| Nhận quyền xử lý, gia hạn, chốt kết quả | `upload_jobs.py`, `claim_upload()`, `renew_upload()`, `finish_upload()` |
| Điều phối cả lần ingestion trong worker | [ingestion.py](../services/documents/ingestion.py), `process_upload()` |
| Thread gia hạn lease | `ingestion.py`, `keep_upload_alive()` |
| Điểm tự tóm tắt khi upload | [rag.py](../services/documents/rag.py), `add_document_to_rag()` gọi `summarize_documents()` |
| Cache/checkpoint và map–reduce | [summarization.py](../services/documents/summarization.py), [summary_jobs.py](../services/documents/summary_jobs.py) |
| Ghi mốc tiến trình vào Redis DB 0 | [upload_progress.py](../services/documents/upload_progress.py), `report_stage()` → `publish_progress()` |
| Đọc Redis và phát SSE từ API | `upload_progress.py`, `stream_upload()` |
| Frontend đọc SSE, cập nhật phần trăm | [chat.js](../static/js/chat.js), `readUploadEvents()`, `updateUploadProgress()` |
| Tự kiểm tra phục hồi upload | `upload_tasks.py`, `recover_pending_uploads()` → `upload_dispatcher.py`, `recover_uploads()` |
| Nhịp nào chạy dù không upload? | Mục 10.1 và 10.5; lịch Beat ở `celery_app.py`, healthcheck/AOF ở `compose.yaml` |
| Heartbeat Celery 2 giây có phải gia hạn lease không? | Không; mục 10.2 chỉ rõ source thư viện và hàm project |
| Cấp lease, gia hạn và bỏ quyền khi hoàn tất | Mục 8.2; `upload_jobs.py`, `claim_upload()`, `renew_upload()`, `finish_upload()` |
| Bỏ Beat thì sự cố nào cần can thiệp? | Mục 11, gồm điều kiện claim/Ignore và lệnh phục hồi một lượt |
| Địa chỉ Redis, số chỗ chạy, phần trăm | [config.py](../config.py), [celery_app.py](../services/documents/celery_app.py) |
| Chạy service, chia sẻ file và bật Beat | [compose.yaml](../compose.yaml), [Dockerfile](../Dockerfile) |

Tài liệu vận hành/migration: [celery-upload.md](celery-upload.md). Chi tiết tóm tắt: [map_reduce.md](map_reduce.md), [summary-token-budget.md](summary-token-budget.md).
