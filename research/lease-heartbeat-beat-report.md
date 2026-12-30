# Report: Lease, heartbeat và Celery Beat trong luồng upload

Cập nhật: 30/12/2026. Đối chiếu với code hiện tại của project.

Ghi chú sau chuyển provider: sáu tác vụ LLM đã chuyển sang OpenAI Luna; cơ chế lease và Beat trong report giữ nguyên. Tình huống lỗi Groq tại mục 9.5 là ghi nhận trước chuyển đổi. Xem [OpenAI migration](openai-migration.md) cho cấu hình model hiện tại.

Tài liệu ghi lại cơ chế đang có và các câu hỏi đã thảo luận. Việc tạo report không thay đổi code ứng dụng, cấu hình chạy hoặc index trong MongoDB. Các đoạn code dài được rút gọn sẽ được ghi rõ.

## 1. Ba cơ chế cần phân biệt

| Cơ chế | Câu hỏi nó giải quyết | Nơi thực hiện |
|---|---|---|
| Lease | Lần xử lý này được giữ quyền làm job tới khi nào? | Các trường trong MongoDB `job_reloading` |
| Heartbeat gia hạn lease | Trong lúc xử lý, làm sao tiếp tục giữ quyền? | Thread phụ trong process đang chạy upload |
| Beat và task phục hồi | Nếu job chưa được gửi thành công hoặc quyền xử lý đã hết hạn thì ai kiểm tra để gửi lại? | Beat lên lịch; Celery worker thực thi task kiểm tra |

SSE là một cơ chế khác: chuyển tiến trình từ worker về giao diện. Dòng `: heartbeat` trong SSE không gia hạn lease và không đưa job vào queue.

Đường đi tổng thể:

```text
API nhận upload
    |
    +--> Lưu file vào uploads và tạo job_reloading: queued
    |
    +--> Gửi uploads.ingest vào Redis DB 0, queue uploads
                    |
                    v
              Worker nhận task
                    |
                    +--> claim_upload(): cấp token và lease
                    |
                    +--> process_upload()
                    |      +--> Luồng xử lý RAG
                    |      +--> Thread heartbeat gia hạn lease
                    |
                    +--> Lưu kết quả, bỏ token và lease

Beat chạy theo lịch
    |
    +--> Gửi uploads.recover vào Redis DB 0, queue maintenance
                    |
                    v
              Worker nhận task kiểm tra
                    |
                    +--> Đọc job_reloading trong MongoDB
                    +--> Xem xét queued hoặc running đã hết lease
                    +--> Thử gửi uploads.ingest vào queue uploads
```

Hai queue nằm trong Redis. Beat và thread heartbeat có thể cùng nằm trong container `worker`, nhưng là các thành phần khác nhau. Một container không đồng nghĩa chỉ có một process: cấu hình hiện tại dùng Celery prefork và bật Beat bằng `--beat`.

## 2. Vì sao có `status` rồi vẫn cần lease?

`status` cho biết trạng thái được lưu gần nhất. Nó không tự chứng minh rằng worker còn hoạt động.

Ví dụ chỉ có trạng thái:

```text
10:00:00  Worker nhận job, ghi status = running
10:00:10  Worker bị tắt đột ngột
10:10:00  Trong MongoDB vẫn là status = running
```

Worker đã dừng nên không thể tự ghi `error` hay đổi trạng thái. Nếu chỉ chặn mọi job `running`, job này có thể bị mắc mãi.

Có lease, bản ghi thêm một thời hạn:

```text
status      = running
lease_until = 10:01:30
```

Nếu không được gia hạn, sau thời điểm này job có thể đủ điều kiện để được nhận lại. Hết lease không khẳng định process đã chết: process có thể treo, mất kết nối DB hoặc không gia hạn kịp. Ý nghĩa chính xác là quyền xử lý cũ không còn hợp lệ.

Lease hết hạn cũng không tự giết thread, hủy lời gọi AI hoặc tạo task mới. Code phục hồi phải được chạy để xem xét gửi lại; các lần cập nhật được bảo vệ phải kiểm tra quyền sở hữu.

## 3. Những trường dữ liệu liên quan

Nguồn: [upload_jobs.py](../services/documents/upload_jobs.py), các hàm `open_upload()`, `claim_upload()`, `owner_filter()` và `finish_upload()`.

| Trường trong `job_reloading` | Kiểu giá trị | Vai trò |
|---|---|---|
| `document_id` | String | Nhận diện tài liệu/job upload |
| `celery_task_id` | String UUID | Nhận diện lần yêu cầu thực thi Celery hiện tại |
| `status` | String | `queued`, `running`, `completed`, `partial`, `error`, `interrupted` |
| `worker_token` | String UUID | Nhận diện lần nhận quyền xử lý thành công |
| `lease_until` | BSON datetime UTC | Hạn giữ quyền xử lý |
| `dispatched_at` | Datetime UTC hoặc `null` | Mốc giữ chỗ/gửi task gần nhất |
| `updated_at` | Datetime UTC | Dùng theo dõi cập nhật và kiểm tra thay đổi đồng thời |
| `expires_at` | Datetime UTC, có thể không có | Hạn lưu trữ của job thuộc chat có thời hạn |
| `result`, `error` | Object/string hoặc `null` | Kết quả cuối và thông tin lỗi |

`worker_token` và `lease_until` được thêm khi claim thành công, rồi được bỏ khi hoàn tất hoặc thu hồi quyền. Job vừa tạo ở trạng thái `queued` chưa nhất thiết có hai trường này.

**`lease_until` khác `expires_at`:** hết lease có thể cho phép xử lý lại; hết hạn lưu trữ làm job không còn được coi là còn hiệu lực và TTL có thể dọn bản ghi. Hạn lease không phải thời gian sống của file hoặc thời gian tối đa chạy RAG.

### 3.1. Task ID được tạo và lưu ở đâu?

Trong `open_upload()`, dictionary `fields` có:

```python
fields = {
    # Các trường khác của job...
    "celery_task_id": str(uuid4()),
    "dispatched_at": None,
}
```

Dictionary trên được rút gọn để tập trung vào hai trường. Khi tạo job mới, `fields` được ghi vào MongoDB bằng `$setOnInsert`:

```python
return collection.find_one_and_update(
    key, {"$setOnInsert": fields},
    upsert=True, return_document=ReturnDocument.AFTER,
)
```

Khi gửi việc, [upload_dispatcher.py](../services/documents/upload_dispatcher.py) dùng đúng mã đã lưu:

```python
celery_app.send_task("uploads.ingest", args=[job["document_id"]],
                     task_id=job["celery_task_id"], queue="uploads", retry=False)
```

Worker đọc mã đó từ `task.request.id`, rồi truyền vào `claim_upload()`.

### 3.2. Vì sao task ID không thay thế worker token?

Task ID nhận diện yêu cầu Celery. Một bản tin Celery có thể được giao lại với cùng task ID. Worker token nhận diện lần giành quyền trong MongoDB; mỗi lần claim thành công có token mới.

Ví dụ minh họa một task được giao lại sau khi lease cũ hết:

```text
A nhận task T, claim thành công: token A
A bị treo, lease hết hạn
B nhận lại task T, claim thành công: token B
A hoạt động trở lại, vẫn giữ token A trong bộ nhớ
```

MongoDB hiện giữ token B, nên thao tác được bảo vệ mang token A không khớp điều kiện.

Trong nhánh phục hồi qua `requeue_expired()`, code còn thay cả `celery_task_id` bằng mã mới để chặn bản tin của lần chạy cũ. Token là lớp kiểm tra quyền cập nhật của lần claim, không phải mã cố định của process worker.

## 4. Nhận job và tạo lease: `claim_upload()`

Nguồn: [upload_tasks.py](../services/documents/upload_tasks.py), hàm `ingest_upload()`:

```python
with mutation_lock():
    job = upload_jobs.claim_upload(document_id, task_id=task.request.id)
```

### 4.1. Chuẩn bị trạng thái cho phép nhận

Trong [upload_jobs.py](../services/documents/upload_jobs.py):

```python
timestamp = now()
statuses = ["queued", "interrupted"]
if retry:
    statuses += ["partial", "error"]
```

Worker thông thường không truyền `retry=True`. Danh sách mặc định là `queued` và `interrupted`.

### 4.2. Tạo điều kiện nhận đúng job

```python
query = {"status": "queued", **live_filter()}
if document_id is not None:
    query = {"document_id": document_id, "$and": [live_filter(), {"$or": [
        {"status": {"$in": statuses}},
        {"status": "running", "lease_until": {"$lte": timestamp}},
    ]}]}
if task_id is not None:
    query["celery_task_id"] = task_id
```

Trong lời gọi thực tế của worker, có cả `document_id` và `task_id`. Điều kiện là:

1. Đúng tài liệu và đúng task Celery hiện tại.
2. Job còn hiệu lực theo `live_filter()`.
3. Trạng thái thuộc danh sách được nhận, hoặc đang `running` nhưng lease đã hết.

`$and` là phải thỏa tất cả; `$or` là thỏa ít nhất một nhánh; `$lte` là nhỏ hơn hoặc bằng.

`live_filter()` kiểm tra hạn lưu trữ:

```python
return {"$or": [
    {"expires_at": {"$exists": False}},
    {"expires_at": {"$gt": now()}},
]}
```

Nếu không truyền `document_id`, hàm giữ query mặc định chỉ chọn `queued`; không áp dụng nhánh nhận lại `running` hết lease ở trên.

### 4.3. Đoạn thực sự tạo lease

```python
return get_collection(COLLECTION).find_one_and_update(query, {"$set": {
    "status": "running", "worker_token": str(uuid4()),
    "lease_until": timestamp + timedelta(seconds=LEASE_SECONDS),
    "result": None, "error": None, "updated_at": timestamp,
}}, sort=[("created_at", 1), ("_id", 1)], return_document=ReturnDocument.AFTER)
```

`LEASE_SECONDS = 90`. Nhận job lúc `10:00:00` thì hạn ban đầu là `10:01:30`.

`find_one_and_update()` kiểm tra điều kiện và cập nhật một bản ghi trong cùng thao tác nguyên tử. Đây là phần tránh hai bên cùng nhận một job đang chờ. Nếu bên đầu vừa nhận và cấp lease mới, bên sau không còn khớp điều kiện nhận đó.

Chỉ viết `if status == "queued"` rồi cập nhật bằng một thao tác riêng không có cùng bảo đảm này: hai bên có thể cùng đọc được `queued` trước khi bên nào cập nhật.

Hàm trả bản ghi sau cập nhật nhờ `ReturnDocument.AFTER`. Nếu không có bản ghi khớp, nó trả `None`. Trong `ingest_upload()`, worker kiểm tra kết quả đã lưu của đúng task hoặc dùng `Ignore()` để bỏ bản tin không nhận được quyền, thay vì tự coi là upload mới thành công.

## 5. Heartbeat tự gia hạn lease

Nguồn: [ingestion.py](../services/documents/ingestion.py), `keep_upload_alive()` và `process_upload()`.

### 5.1. Một job đang xử lý có thêm thread gia hạn

```python
@contextmanager
def keep_upload_alive(job: dict):
    stopped = threading.Event()

    def heartbeat():
        while not stopped.wait(upload_jobs.LEASE_SECONDS / 3):
            try:
                upload_jobs.renew_upload(job)
            except Exception:
                logger.exception("Lost upload lease for %s", job["document_id"])
                return

    pulse = threading.Thread(target=heartbeat, daemon=True, name="upload-lease")
    pulse.start()
    try:
        yield
    finally:
        stopped.set()
        pulse.join(timeout=1)
```

Trong process đang thực thi upload:

```text
Luồng xử lý upload                       Thread upload-lease
Kiểm tra job và file                     Chờ khoảng 30 giây
Đọc, chia chunk, tóm tắt, embedding       renew_upload(job)
Ghi vector và lưu kết quả                Chờ khoảng 30 giây tiếp theo
```

Thread được tạo một lần cho mỗi lần đi vào context này. Hàm `heartbeat()` được chạy một lần trong thread đó; vòng lặp bên trong gọi `renew_upload()` nhiều lần. Không tạo thread mới sau mỗi 30 giây.

### 5.2. `stopped.wait(LEASE_SECONDS / 3)` nghĩa là gì?

`90 / 3 = 30`. `stopped.wait(30)` chờ tối đa 30 giây hoặc tới khi nhận tín hiệu dừng:

| Kết quả `wait()` | `not` kết quả đó | Hành vi |
|---|---|---|
| `False`: chờ hết thời gian, chưa có tín hiệu dừng | `True` | Chạy thân vòng lặp để gia hạn |
| `True`: đã nhận tín hiệu dừng | `False` | Thoát vòng lặp |

Lần gia hạn đầu tiên diễn ra sau lượt chờ đầu, không phải ngay tại `pulse.start()`. Lease ban đầu đã được cấp bởi `claim_upload()`.

Chu kỳ thực tế có thể dài hơn 30 giây do thời gian cập nhật MongoDB và việc điều phối thread. Code không bảo đảm một nhịp thời gian thực tuyệt đối.

### 5.3. `daemon=True` nghĩa là gì?

Thread daemon không giữ process Python sống chỉ để đợi nó. Khi process kết thúc, thread có thể bị dừng theo process mà không hoàn tất công việc.

`daemon=True` không tạo chu kỳ 30 giây, không tạo process khác và không tự dừng thread khi RAG xong. Dừng bình thường được thực hiện bằng `stopped.set()`.

### 5.4. `with keep_upload_alive(job)` và `yield`

Trong `process_upload()`:

```python
with keep_upload_alive(job):
    # Các bước kiểm tra, xử lý RAG và lưu kết quả nằm trong khối này.
    ...
```

Đây là minh họa rút gọn thân `with`. `@contextmanager` cho phép hàm quản lý phần trước và sau khối đó:

```text
process_upload() đi tới with
    -> keep_upload_alive() chuẩn bị tín hiệu và bật thread
    -> gặp yield: tạm dừng hàm quản lý context
    -> chạy phần thân with trong process_upload()
    -> rời khối with, kể cả bằng return hoặc lỗi
    -> quay lại hàm quản lý context, chạy finally
    -> stopped.set(): báo dừng
    -> join(timeout=1): chờ tối đa 1 giây cho thread kết thúc
```

`yield` ở đây không gửi SSE ra trình duyệt. Nó nhường điều khiển cho khối `with`; thread heartbeat đã bật vẫn hoạt động riêng. Không chạy lại `process_upload()` từ đầu.

`join(timeout=1)` không cưỡng bức giết thread. Nếu thread đang kẹt trong lời gọi DB, nó có thể chưa kết thúc khi hết một giây; nó đã nhận tín hiệu để dừng ở lượt kiểm tra tiếp theo.

### 5.5. Code gia hạn và kiểm tra token

Trong [upload_jobs.py](../services/documents/upload_jobs.py):

```python
def owner_filter(job: dict) -> dict:
    return {"document_id": job["document_id"], "worker_token": job["worker_token"],
            "project_id": job["project_id"],
            "status": "running", "lease_until": {"$gt": now()}, **live_filter()}


def renew_upload(job: dict) -> None:
    updated = get_collection(COLLECTION).update_one(owner_filter(job), {"$set": {
        "lease_until": now() + timedelta(seconds=LEASE_SECONDS), "updated_at": now(),
    }})
    if not updated.matched_count:
        raise UploadOwnershipLost("Upload no longer belongs to this worker.")
```

Muốn gia hạn phải còn đúng tài liệu, token, project, trạng thái `running`, lease chưa hết và hạn lưu trữ còn hiệu lực. Không được tự gia hạn một lease đã hết bằng hàm này.

| Thời điểm minh họa | Hành động | `lease_until` mới |
|---|---|---|
| 10:00:00 | Claim job | 10:01:30 |
| 10:00:30 | Heartbeat gia hạn | 10:02:00 |
| 10:01:00 | Heartbeat gia hạn | 10:02:30 |

Mỗi lần đặt hạn bằng **thời gian hiện tại + 90 giây**, không cộng thêm 90 giây vào hạn cũ.

Nếu gia hạn lỗi, heartbeat hiện tại ghi log rồi kết thúc. Điều đó không tự hủy ngay luồng RAG. Các điểm kiểm tra quyền tiếp theo, kể cả trước các thao tác ghi được bảo vệ, sẽ ngăn bên đã mất quyền tiếp tục cập nhật theo quyền cũ.

### 5.6. Khi upload kết thúc

`finish_upload()` cũng dùng `owner_filter(job)` rồi thực hiện:

```python
{
    "$set": {
        "status": result["status"],
        "result": result,
        "error": None if result.get("success") else result.get("message"),
        "updated_at": now(),
    },
    "$unset": {"worker_token": "", "lease_until": ""},
}
```

Đây là phần cập nhật được trích từ lời gọi `update_one()`. Sau khi lưu kết quả, rời `with` sẽ yêu cầu thread gia hạn dừng. Nếu job đã mất quyền, thao tác hoàn tất cũng không được phép ghi đè kết quả của chủ sở hữu mới.

## 6. Beat được bật ở đâu và `beat_schedule` là gì?

Nguồn: [compose.yaml](../compose.yaml), service `worker`:

```yaml
command: [celery, -A, services.documents.celery_app:celery_app, worker,
          --loglevel=INFO, --pool=prefork, "--queues=uploads,maintenance",
          --beat, --schedule=/app/data/celerybeat-schedule]
```

| Thành phần | Ý nghĩa |
|---|---|
| `-A ...:celery_app` | Nạp ứng dụng Celery được khai báo trong project |
| `--queues=uploads,maintenance` | Worker nhận việc từ cả hai queue |
| `--beat` | Bật bộ lên lịch Beat cùng cách khởi động worker này |
| `--schedule=/app/data/celerybeat-schedule` | Đường dẫn lưu trạng thái bộ lên lịch, ví dụ thông tin lần chạy trước |

File `celerybeat-schedule` không phải file upload, collection MongoDB hay file khóa mutation. Nó được đặt trong thư mục `data` đang mount ra máy host.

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

Đoạn trên là phần cấu hình truyền vào `celery_app.conf.update()`:

| Trường | Ý nghĩa |
|---|---|
| `recover-uploads` | Tên mục lịch, do ứng dụng đặt |
| `task` | Tên task Celery cần gửi, không phải tên queue |
| `schedule` | Chu kỳ lên lịch gửi task; mặc định 30 giây |
| `options.queue` | Queue nhận task kiểm tra: `maintenance` |
| `options.expires` | Thời hạn để task kiểm tra được bắt đầu; task cũ quá hạn có thể bị worker loại bỏ |

`expires` của task kiểm tra không phải lease và không giới hạn thời gian chạy RAG. Nó cũng không có tác dụng dừng một task đã bắt đầu thực thi.

Beat duy trì bộ lên lịch; không phải vòng lặp tự quét MongoDB từng giây. Đến lịch, Beat phát bản tin Celery vào Redis. Worker mới là bên thực thi code kiểm tra. Bộ lập lịch không cần frontend hoặc API upload gọi để kích hoạt mỗi lượt.

## 7. Từ Beat tới task phục hồi, từng bước code

### 7.1. Bản tin đi vào queue `maintenance`

Broker được cấu hình trong Compose:

```yaml
CELERY_BROKER_URL: redis://redis:6379/0
CELERY_RESULT_BACKEND: redis://redis:6379/1
```

Beat gửi task kiểm tra vào DB 0 theo broker URL. Celery thực hiện việc gửi/nhận bản tin; project không cần tự viết một vòng `lpush`/`brpop` cho chức năng này.

### 7.2. Worker chọn hàm dựa vào tên task

Trong [upload_tasks.py](../services/documents/upload_tasks.py):

```python
@celery_app.task(name="uploads.recover", ignore_result=True)
def recover_pending_uploads() -> int:
    return recover_uploads()
```

Tên `uploads.recover` khớp cấu hình lịch. Module task được nạp qua `include=["services.documents.upload_tasks"]` khi tạo ứng dụng Celery.

`ignore_result=True` nghĩa là không lưu giá trị trả về thông thường của task kiểm tra vào Celery result backend. Hàm vẫn chạy và log vẫn có thể ghi `received`/`succeeded`. Việc nó cập nhật MongoDB hoặc gửi task upload khác vẫn diễn ra theo code.

Queue `maintenance` không tự kiểm tra task chết. Nó chứa yêu cầu chạy hàm kiểm tra. Cùng worker đang được cấu hình nhận cả queue này và queue `uploads`; không có một worker bảo trì riêng được định nghĩa trong Compose hiện tại.

### 7.3. Worker tìm job cần xem xét trong MongoDB

Trong [upload_dispatcher.py](../services/documents/upload_dispatcher.py), `recover_uploads()`:

```python
upload_jobs.ensure_upload_indexes()
collection = upload_jobs.get_collection(upload_jobs.COLLECTION)
query = {"$and": [upload_jobs.live_filter(), {"$or": [
    {"status": "queued"},
    {"status": "running", "lease_until": {"$lte": upload_jobs.now()}},
]}]}
```

| Trạng thái/điều kiện | Được chọn bởi truy vấn phục hồi hiện tại? |
|---|---|
| `queued`, job còn hiệu lực | Có |
| `running`, lease đã hết, job còn hiệu lực | Có |
| `running`, lease chưa hết | Không |
| `completed` | Không |
| `partial` | Không |
| `error` | Không |
| `interrupted` | Không |
| Hạn lưu trữ `expires_at` đã hết | Không |

`claim_upload()` có thể nhận `interrupted` trong một số lời gọi, nhưng truy vấn Beat hiện tại không tự chọn trạng thái đó. Không nên suy từ điều kiện claim sang điều kiện phục hồi.

Job `queued` được chọn chưa chứng minh bản tin đã mất; nó còn phải qua điều kiện chống gửi lại quá sớm ở `send_upload()`.

### 7.4. Duyệt tối đa 100 kết quả và kiểm tra lại job hết lease

```python
sent = 0
for job in collection.find(query).sort([("dispatched_at", 1), ("created_at", 1)]).limit(100):
    if job["status"] == "running":
        from services.documents.mutations import mutation_lock
        with mutation_lock():
            job = upload_jobs.requeue_expired(job)
        if job is None:
            continue
    try:
        sent += int(send_upload(job))
    except QueueUnavailable:
        logger.warning("Upload queue unavailable during recovery")
        break
return sent
```

Hàm ưu tiên theo mốc gửi rồi mốc tạo, lấy tối đa 100 kết quả mỗi lượt. `sent` là số lần `send_upload()` trả `True`, không phải số tài liệu xử lý RAG thành công.

`requeue_expired()` kiểm tra lại `_id`, trạng thái, `updated_at`, thời hạn lease và hạn lưu trữ bằng thao tác nguyên tử. Điều này tránh nhận lại một snapshot đã bị bên khác cập nhật sau lúc đọc danh sách.

Nếu không còn khớp thì trả `None` và vòng lặp bỏ qua. Nếu khớp, nó:

```python
{
    "$set": {
        "status": "queued",
        "celery_task_id": str(uuid4()),
        "dispatched_at": None,
        "result": None,
        "error": None,
        "updated_at": now(),
    },
    "$unset": {"worker_token": "", "lease_until": ""},
}
```

Đây là phần cập nhật được trích từ `requeue_expired()`. `document_id` và file được giữ lại; task ID được thay, token và lease cũ bị bỏ. Nếu process cũ trở lại, nó không còn khớp quyền xử lý trước đó.

### 7.5. `send_upload()` giữ chỗ trước khi gửi lại

Điều kiện giữ chỗ gồm:

```python
query = {
    "_id": job["_id"],
    "status": "queued",
    "celery_task_id": job["celery_task_id"],
    "$or": [
        {"dispatched_at": None},
        {"dispatched_at": {
            "$lt": timestamp - timedelta(seconds=cfg.UPLOAD_RECOVERY_SECONDS)
        }},
    ],
}
reservation = collection.update_one(query, {"$set": {"dispatched_at": timestamp}})
if not reservation.matched_count:
    return False
```

`dispatched_at` chưa có, hoặc lần giữ chỗ/gửi trước đã đủ cũ, thì mới được thử gửi. Việc giữ chỗ là nguyên tử, giúp các lần gửi cạnh tranh không đồng thời thắng cùng điều kiện.

Sau khi giữ chỗ, code gọi `celery_app.send_task("uploads.ingest", ...)` vào queue `uploads`. Nếu gặp các lỗi broker được bắt bởi hàm, nó trả `dispatched_at` của lần giữ chỗ đó về `None` rồi ném `QueueUnavailable` để có thể thử lại sau.

Giữ chỗ MongoDB và gửi Redis không phải một giao dịch nguyên tử xuyên hai hệ thống. Có thể process dừng giữa hai việc; đó là một trong các lý do tồn tại kiểm tra phục hồi.

### 7.6. Worker chạy lại upload

```text
maintenance chứa uploads.recover
    -> Worker chạy recover_uploads()
    -> Nếu cần, gửi một task uploads.ingest vào queue uploads
    -> Worker nhận uploads.ingest
    -> claim_upload() cấp token và lease mới
    -> process_upload() xử lý và gia hạn trong lúc chạy
```

Không phải chuyển nguyên bản tin kiểm tra từ queue `maintenance` sang `uploads`. Task kiểm tra gửi một yêu cầu xử lý upload.

Phục hồi không bảo đảm tiếp tục đúng dòng code đang dở hoặc không tính lại embedding. Lần xử lý mới chạy lại pipeline; phần tóm tắt có cơ chế checkpoint riêng. Tham khảo [hướng dẫn luồng upload](upload-flow-code-guide.md).

## 8. Các chu kỳ và điều kiện chạy

| Việc | Giá trị hiện tại/mặc định | Chạy khi nào? | Nguồn |
|---|---|---|---|
| Cấp lease | Hạn bằng hiện tại + 90 giây | Claim thành công | `upload_jobs.LEASE_SECONDS`, `claim_upload()` |
| Heartbeat gia hạn | Chờ 90 / 3 = 30 giây giữa các lượt gia hạn | Chỉ khi context xử lý upload đang hoạt động | `ingestion.keep_upload_alive()` |
| Beat gửi kiểm tra | Mặc định 30 giây | Beat đang bật, kể cả không có upload | `celery_app.conf.beat_schedule` |
| Giới hạn tuổi task kiểm tra | Bằng `UPLOAD_RECOVERY_SECONDS` | Task kiểm tra được phát | `options.expires` |
| Cho phép thử gửi lại queued | Lần gửi/giữ chỗ trước cũ hơn `UPLOAD_RECOVERY_SECONDS`, hoặc chưa có | Khi `send_upload()` được gọi | `upload_dispatcher.send_upload()` |
| SSE kiểm tra kết quả và phát comment heartbeat | Khoảng 15 giây, còn có kiểm tra ngay khi nhận tín hiệu kết thúc | Kết nối SSE đang mở | `upload_progress.stream_upload()` |
| SSE chờ sự kiện Redis | Mỗi lần `XREAD` chờ tối đa 1 giây, có dữ liệu có thể trả sớm | Kết nối SSE đang mở | `block=1000` |

Nguồn cấu hình: [config.py](../config.py). Nguồn SSE: [upload_progress.py](../services/documents/upload_progress.py).

`UPLOAD_RECOVERY_SECONDS` hiện được dùng cho nhiều chỗ trong bảng, không chỉ nhịp Beat. Đổi giá trị này không đổi chu kỳ gia hạn lease: heartbeat lấy trực tiếp `LEASE_SECONDS / 3`.

Đến lịch gửi không đồng nghĩa bắt đầu xử lý ngay. Worker có thể đang bận RAG; task kiểm tra phải chờ lượt, và có thể hết `expires` trước khi được thực thi. `RAG_UPLOAD_CONCURRENCY` mặc định là 1, nên không được hiểu là có sẵn một suất xử lý bảo trì riêng.

Log định kỳ khi không upload có thể đến từ Beat, cơ chế nội bộ Celery, Docker healthcheck hoặc Redis lưu dữ liệu. Không phải tất cả là thread gia hạn lease. Redis lưu dữ liệu không đồng nghĩa có người vừa upload PDF mới.

## 9. Tình huống minh họa

### 9.1. Upload bình thường kéo dài hơn 90 giây

Claim cấp lease 90 giây, heartbeat tiếp tục gia hạn trong lúc RAG chạy. RAG được phép chạy lâu hơn 90 giây. Kết quả được lưu; token và lease bị bỏ; ra khỏi `with` sẽ yêu cầu dừng heartbeat.

### 9.2. F5 trình duyệt hoặc restart riêng API

Worker vẫn có thể tiếp tục nếu process worker, file dùng chung và các dịch vụ phụ thuộc vẫn hoạt động. Thread gia hạn thuộc process xử lý upload, không thuộc tab trình duyệt hoặc process API.

Kết nối SSE cũ có thể bị mất. Worker tiếp tục không đồng nghĩa giao diện tự khôi phục thanh tiến trình; đó là chức năng UI riêng. Beat không khôi phục nội dung ô nhập hoặc tự gửi lại lời nhắn chưa tới API.

### 9.3. Worker dừng và không gia hạn được

Ví dụ heartbeat cuối lúc `10:01:00`, hạn mới là `10:02:30`. Sau hạn này, một lượt kiểm tra phục hồi được thực thi có thể chuyển job sang `queued`, thay task ID và thử gửi lại.

Không bảo đảm phục hồi đúng tại giây thứ 90 hoặc trong đúng 30 giây kế tiếp: còn phụ thuộc lịch Beat, hàng đợi, khả năng kết nối và worker có hoạt động hay không. Nếu cả container worker đang dừng, cấu hình Beat chạy cùng container cũng đang dừng.

### 9.4. API lưu job nhưng chưa gửi được Redis

File và job `queued` đã có trong MongoDB. Nếu broker lỗi hoặc process dừng ở khoảng giao tiếp MongoDB–Redis, lượt phục hồi sau có thể thử gửi lại job. Không cần người dùng liên tục giữ tab mở cho việc kiểm tra này.

### 9.5. Gọi AI bị 403, job chuyển sang `error`

Đây là lỗi nghiệp vụ được `process_upload()` ghi nhận. Truy vấn Beat hiện tại không chọn `error`, nên không liên tục tự chạy lại lời gọi AI này. Beat không sửa quyền truy cập hay kết nối tới Groq.

`process_upload()` có thể bắt lỗi và trả dictionary `success=False`; về mặt Celery, hàm task vẫn có thể kết thúc bình thường và log `succeeded`. Cần đọc `result.status`/`result.success` để biết upload có thành công hay không.

### 9.6. Tắt Beat thì còn gì và mất gì?

Upload thông thường vẫn có thể chạy: API gửi task, worker nhận, thread gia hạn và SSE hoạt động. Các cơ chế Celery giao lại bản tin vẫn tồn tại theo cấu hình broker, nhưng không thay thế toàn bộ việc đối soát MongoDB với Redis.

Phần mất đi là lịch kiểm tra chủ động các job `queued` bị bỏ sót và các job `running` đã hết lease. Chúng có thể mắc lại cho tới khi có thao tác phục hồi khác. Một bản tin giao lại quá sớm, trong lúc lease cũ chưa hết, có thể bị `claim_upload()` từ chối và `Ignore()`; không nên giả định Celery tự chữa mọi tình huống này.

Tài liệu chỉ phân tích trường hợp tắt Beat; cấu hình hiện tại vẫn bật Beat.

## 10. Race condition, hai người dùng và FileLock

Hai người upload không mặc nhiên là cùng một job. Khóa định danh upload hiện tại gồm:

```python
IDENTITY_FIELDS = (
    "user_id", "thread_id", "project_id", "filename", "content_sha256"
)
```

Ví dụ An là owner, Bình là editor của cùng project; hai người dùng chung một chat project và cùng gửi một file có cùng tên, nội dung: `user_id` khác nhau nên khóa định danh upload vẫn khác. Đây không phải cơ chế cấm hai người upload cùng lúc. Nếu Bình chỉ có quyền `chat_only` thì yêu cầu upload bị chặn ở bước kiểm tra quyền project; lease không cấp thêm quyền truy cập cho Bình.

Lease và token bảo vệ cùng một job khỏi các lần thực thi cũ/trùng. Các thao tác cập nhật có điều kiện nguyên tử trong MongoDB quyết định bên nào nhận được quyền.

[mutations.py](../services/documents/mutations.py) cung cấp `FileLock` để tuần tự hóa các vùng thay đổi tài liệu giữa API và worker có chung thư mục dữ liệu. FileLock khác lease: nó là khóa của một đoạn code; lease là quyền có thời hạn được lưu trong job. Heartbeat gia hạn không dựa vào file khóa đó mà dùng `update_one(owner_filter(job), ...)`.

## 11. Hiệu năng truy vấn và `ensure_upload_indexes()`

### 11.1. Field dữ liệu khác index

`status` và `lease_until` là giá trị trong bản ghi. `claim_upload()` ghi chúng bằng `$set`.

Index `(status, lease_until)` là cấu trúc tra cứu riêng giúp MongoDB tìm theo các trường đó hiệu quả hơn. Không có index này vẫn được ghi dữ liệu và viết query theo hai trường. Thiếu index phù hợp có thể làm truy vấn phải xét nhiều dữ liệu hơn.

Index không sắp xếp lại toàn bộ các bản ghi gốc thành một bảng mới. Số `1` trong `create_index([("status", 1), ...])` quy định chiều tăng dần của khóa index.

### 11.2. Hàm ensure làm gì và vì sao gọi ở nhiều chỗ?

```python
@lru_cache(maxsize=1)
def ensure_upload_indexes() -> None:
    # Kiểm tra collection cũ, rồi khai báo các index cần thiết.
    ...
```

Đây là minh họa rút gọn; code đầy đủ nằm trong [upload_jobs.py](../services/documents/upload_jobs.py).

Các lệnh `create_index()` tạo index nếu chưa có; nếu đã có đúng index với cấu hình tương ứng thì không xây lại nó. Index đã tạo được MongoDB tự duy trì khi dữ liệu thay đổi.

`@lru_cache` nhớ kết quả của lần gọi thành công. Vì hàm không có tham số, các lần gọi tiếp theo trong cùng bộ nhớ process thường dùng kết quả cache, không chạy lại thân hàm. Cache không phải dữ liệu dùng chung giữa các process. Nếu lần gọi ném exception thì kết quả lỗi đó không được cache; hai lời gọi đồng thời trước khi lần đầu hoàn tất cũng có thể cùng thực thi thân hàm.

Hàm được gọi trước một số thao tác ghi và phục hồi để bảo đảm index cần thiết sẵn sàng ngay cả khi worker chạy riêng. Nó còn chặn chạy nếu collection cũ `upload_jobs` vẫn có dữ liệu chưa migrate. Việc xuất hiện nhiều lời gọi không đồng nghĩa mỗi vòng Beat lại sắp xếp lại collection.

Index unique còn ngăn dữ liệu trùng; index TTL giúp dọn bản ghi hết hạn theo `expires_at`. Vì vậy chức năng ensure không chỉ liên quan tốc độ.

### 11.3. Heartbeat có quét hết DB để tìm task ID không?

Heartbeat tìm bằng `document_id` cùng token và các điều kiện quyền. DB có unique index trên `document_id`, nên có thể dùng index tới bản ghi tương ứng rồi kiểm tra các điều kiện còn lại.

Một job đang xử lý phát sinh khoảng một lượt cập nhật mỗi 30 giây. Không có upload đang xử lý thì không có thread gia hạn cho upload đó. Với nhiều job đang chạy, tải ghi tăng theo số job hoạt động, không chỉ theo tổng số job lịch sử.

### 11.4. Beat có query cả DB mỗi lượt không?

`recover_uploads()` query collection `job_reloading`, không duyệt mọi collection trong database. Hiệu quả thực tế phụ thuộc index, số job phù hợp, sắp xếp và dữ liệu đang có.

`.limit(100)` giới hạn kết quả trả về; nó không bảo đảm MongoDB chỉ đọc tối đa 100 bản ghi hoặc không phải sắp xếp nhiều kết quả trước khi lấy 100.

Trong phiên thảo luận ngày 30/12/2026, đã chạy `explain` chỉ đọc và ghi nhận:

| Truy vấn thử | Kết quả quan sát |
|---|---|
| `find` dùng bộ lọc heartbeat trên một job mẫu | Dùng index `document_id_1`, xét 1 key và 1 bản ghi; không thực hiện gia hạn thật |
| Truy vấn phục hồi với sort và limit như code | Dùng index `status_1_lease_until_1`; lúc kiểm tra không có job phù hợp nên xét 0 key/0 bản ghi, khoảng 4 ms; vẫn có bước `SORT` |

Đây là quan sát ở một thời điểm trên dữ liệu hiện tại, không phải kiểm chứng tải lớn hoặc cam kết độ trễ. Cần đo lại khi có nhiều job đang chờ/chạy.

DB hiện tại có index `(status, lease_until)`, nhưng `ensure_upload_indexes()` hiện chỉ khai báo các index sau:

| Index được code khai báo | Quy tắc chính |
|---|---|
| Các trường `IDENTITY_FIELDS` kết hợp | Unique |
| `(status, created_at)` | Hỗ trợ truy vấn theo trạng thái/thời gian |
| `(status, dispatched_at)` | Hỗ trợ truy vấn theo trạng thái/mốc gửi |
| `document_id` | Unique |
| `expires_at` | TTL, `expireAfterSeconds=0` |

Chưa xác minh nguồn tạo index `(status, lease_until)` đã tồn tại. Khi đổi code, MongoDB không tự xóa index cũ. Với DB mới, hàm hiện tại vẫn tạo dữ liệu job và các trường trạng thái/lease như thường, nhưng không tự tạo thêm index kết hợp này.

Report ghi nhận điểm không đồng bộ giữa index hiện có và khai báo code; không bổ sung hay xóa index trong lần viết tài liệu này.

## 12. Cấu hình và giới hạn cần nhớ

Trong [config.py](../config.py):

```python
UPLOAD_RECOVERY_SECONDS = _env_int("UPLOAD_RECOVERY_SECONDS", 30, 5)
```

Ví dụ đặt `.env`:

```dotenv
UPLOAD_RECOVERY_SECONDS=60
```

Giá trị này ảnh hưởng chu kỳ Beat, tuổi task kiểm tra và ngưỡng thử gửi lại job queued. Muốn container đang chạy nhận biến môi trường mới từ `.env`, cần tạo lại các container ứng dụng; restart đơn thuần không nạp lại cấu hình môi trường của container đã tạo.

Lệnh áp dụng cấu hình, chạy tại thư mục project khi người vận hành muốn thực hiện thay đổi:

```bash
docker compose up -d --force-recreate api worker
```

Trong khi đó, `LEASE_SECONDS = 90` hiện là hằng số trong Python, không phải biến `.env`. Đổi nó cần thay code và rebuild image theo workflow Docker của repo. Report này không đề xuất đổi các giá trị đó và không thực thi lệnh tạo lại container.

`visibility_timeout=86400` và `result_expires=86400` trong cấu hình Celery là những thời hạn khác: cơ chế giao lại bản tin của broker và tuổi kết quả Celery. Chúng không thay thế lease 90 giây hay chu kỳ Beat 30 giây.

## 13. Bản đồ code để đọc lại

| Thứ tự | File và điểm đọc | Nội dung |
|---|---|---|
| 1 | [upload_jobs.py](../services/documents/upload_jobs.py): `open_upload()` | Tạo job queued và task ID |
| 2 | [upload_dispatcher.py](../services/documents/upload_dispatcher.py): `send_upload()` | Giữ chỗ gửi và phát task upload |
| 3 | [upload_tasks.py](../services/documents/upload_tasks.py): `ingest_upload()` | Worker nhận task và gọi claim |
| 4 | [upload_jobs.py](../services/documents/upload_jobs.py): `claim_upload()` | Nhận quyền, cấp token và lease |
| 5 | [ingestion.py](../services/documents/ingestion.py): `keep_upload_alive()` | Thread heartbeat và context manager |
| 6 | [upload_jobs.py](../services/documents/upload_jobs.py): `owner_filter()`, `renew_upload()`, `finish_upload()` | Kiểm tra quyền, gia hạn và hoàn tất |
| 7 | [compose.yaml](../compose.yaml): service `worker` | Bật Beat và hai queue |
| 8 | [celery_app.py](../services/documents/celery_app.py): `beat_schedule` | Lên lịch task kiểm tra |
| 9 | [upload_tasks.py](../services/documents/upload_tasks.py): `recover_pending_uploads()` | Entry point của task phục hồi |
| 10 | [upload_dispatcher.py](../services/documents/upload_dispatcher.py): `recover_uploads()` | Tìm và xử lý các job cần xem xét |
| 11 | [upload_jobs.py](../services/documents/upload_jobs.py): `requeue_expired()` | Chặn lần chạy cũ, chuẩn bị gửi lại |
| 12 | [upload_progress.py](../services/documents/upload_progress.py): `stream_upload()` | Heartbeat SSE, tách biệt với lease |

Tài liệu liên quan: [luồng upload tổng thể](upload-flow-code-guide.md), [Celery upload](celery-upload.md), [idempotency upload](upload-idempotency.md). Một số tài liệu cũ mô tả các giai đoạn trước của hệ thống; khi có khác biệt, đối chiếu code hiện tại và các phạm vi đã nêu trong report này.

## 14. Tham khảo kỹ thuật

- [Celery: Periodic Tasks](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html): Beat lên lịch phát task, worker thực thi; các trường của lịch.
- [Python: contextlib.contextmanager](https://docs.python.org/3/library/contextlib.html#contextlib.contextmanager): quan hệ giữa `with`, `yield` và phần dọn dẹp.
- [Python: threading](https://docs.python.org/3/library/threading.html): `Thread`, `Event`, `join` và daemon thread.
- [Python: functools.lru_cache](https://docs.python.org/3/library/functools.html#functools.lru_cache): cache kết quả và giới hạn khi có lời gọi đồng thời.
- [MongoDB: createIndex](https://www.mongodb.com/docs/manual/reference/method/db.collection.createIndex/): tạo index và hành vi khi index đã tồn tại.
- [MongoDB: Explain Results](https://www.mongodb.com/docs/manual/reference/explain-results/): đọc kế hoạch thực thi, số key và bản ghi được xét.
