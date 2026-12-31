# Chuyển ứng dụng từ Groq sang OpenAI

Ngày cập nhật: 31/12/2026. Chỉ các luồng ứng dụng được chuyển; `evaluation/` và
`tests/test_prompt_injection.py` phụ thuộc harness đánh giá được giữ nguyên để làm lại sau.

## Client và model

[client.py](../services/llm/client.py) tạo `ChatOpenAI` từ `langchain-openai==1.7.3`,
đọc `OPENAI_API_KEY` phía server. Client dùng Chat Completions, `stream_usage=True`,
`use_responses_api=False`, `max_retries=cfg.LLM_MAX_RETRIES` (mặc định 2). SDK quản
lý retry; không có vòng retry riêng ở các service hoặc agent.
Không dùng state phía OpenAI hoặc thay MongoDBSaver/LangGraph bằng một agent mới.

| Tác vụ | Model mặc định |
|---|---|
| Chat | `gpt-5.4-mini`; dropdown có thêm `gpt-5.4`, `gpt-5.5` |
| Tóm tắt khi upload | `gpt-5.4-mini` hoặc `SUMMARIZATION_MODEL` |
| Tóm tắt theo yêu cầu, rút gọn evidence RAG | Model đang chọn của lượt chat |
| Phân tích ảnh | `gpt-5.4-mini` hoặc `OPENAI_VISION_MODEL` |
| Followups | `gpt-5.4-mini` hoặc `FOLLOWUP_MODEL`, độc lập dropdown |
| Tóm tắt và cập nhật bộ nhớ cá nhân | `gpt-5.4-mini` |

Chỉ ba model trên được chấp nhận. `normalize_model_name()` chuyển tên Groq cũ,
tên không hợp lệ hoặc lựa chọn thiếu về `DEFAULT_MODEL`. `OPENAI_MODEL` đặt model
chat mặc định; giá trị không hợp lệ trở về mini. HTML lấy model từ config qua
`api/pages.py`; JavaScript sửa lựa chọn `selected_model` cũ trong localStorage.
Luồng tiếp tục kết quả plugin cũng chuẩn hóa model trước khi chạy agent/context.

Chat, vision, followups và memory dùng `reasoning_effort=none` để không lấy ngân
sách output nhỏ cho reasoning. Summary/evidence dùng `low`; khi reasoning bật,
client bỏ `temperature`. Không gửi tham số `reasoning_format` của Groq.
Chat Completions không cung cấp raw reasoning tương đương Groq: giao diện vẫn
báo đang xử lý và stream câu trả lời, không bật reasoning summary qua Responses.

## Cấu hình và giữ key Groq

**File `.env` hiện có được giữ nguyên**, gồm cả `GROQ_API_KEY` và `OPENAI_API_KEY`.
Không xóa, đổi hoặc in key. Các biến `GROQ_MODEL`, `GROQ_VISION_MODEL`,
`GROQ_REASONING_*` cũ không còn được ứng dụng đọc.

Cấu hình tùy chọn, không bắt buộc bổ sung vào `.env` hiện có:

```dotenv
OPENAI_MODEL=gpt-5.4-mini
OPENAI_VISION_MODEL=gpt-5.4-mini
FOLLOWUP_MODEL=gpt-5.4-mini
SUMMARIZATION_MODEL=gpt-5.4-mini
SUMMARIZATION_FALLBACK_MODELS=gpt-5.4,gpt-5.4-mini
```

API và Celery worker cùng nạp config/.env; cần khởi động lại cả hai sau khi cập
nhật dependency và code để thay agent/client đã cache. Compose đã truyền chung
`.env`; không đổi queue, worker concurrency, Chroma, embeddings BGE-M3 hay provider
tạo/sửa ảnh Cloudflare.

Sau khi sửa code/config/dependency, chạy `docker compose up -d --build api worker`
để build image và cập nhật hai dịch vụ. Không bật Watch hoặc tự cập nhật khi lưu
file; terminal có thể đóng sau khi lệnh hoàn tất. Xem
[cập nhật code](celery-upload.md#cập-nhật-code-sau-khi-sửa).

## Output, retry và fallback

Giữ input budget summary/reduce 7.500 token ước lượng, framing margin 512, một
worker và stagger 0,3 giây. Single/map/reduce/final gửi `max_completion_tokens`
128.000 theo trần công bố của cả ba model; đây là trần, không phải lượng token
luôn sinh. Cap RAG 1.024, vision 800, followup 500 và memory 700/800 vẫn riêng.
Không viết tiếp hoặc từ chối text chỉ vì `finish_reason=length`.

Summary chỉ fallback khi model không khả dụng, lỗi kết nối/server hoặc rate limit
tạm thời sau retry. Thứ tự mặc định: `gpt-5.5 → gpt-5.4 → gpt-5.4-mini`;
`gpt-5.4 → gpt-5.4-mini`; mini không nâng model. Env fallback chỉ lọc danh sách
này, không được nâng cấp. RAG fallback giữ nguyên cap 1.024.

Sau khi SDK trả lỗi, 401/403, `insufficient_quota`, hết credit hoặc spend/usage
limit không được tầng ứng dụng retry/fallback qua model khác. HTTP 429 quota vẫn
có thể được SDK thử lại trong ngân sách hai lần. API phân biệt lỗi key, quyền,
model và giới hạn tạm thời. Khi stream lỗi sau khi đã có text, giữ text và lưu thông báo gián
đoạn cùng câu trả lời. Các helper tên `is_daily_token_limit` và exception quota cũ
được giữ để tương thích pipeline, nay bao gồm quota/thanh toán chứ không chỉ quota ngày.

## Retry SDK và xử lý lỗi

Từ 31/12/2026, `LLM_MAX_RETRIES = 2` trong [config.py](../config.py) là cấu hình
retry chung cho ChatOpenAI, bao gồm chat, summary, RAG evidence, ảnh, followups và
memory. Các service gọi `invoke()`/`ainvoke()` trực tiếp. Một lời gọi API có tối đa
ba lần gửi; cả lượt chat hoặc toàn bộ pipeline có thể chứa nhiều lời gọi API.
Số lần retry hữu hạn không phải deadline chung; timeout hiện có được giữ nguyên.

SDK xử lý retry lỗi kết nối/timeout, 408, 409, 429 và 5xx theo HTTP headers và
backoff của SDK. 400/401/403/404/422 thông thường không retry. Không tự viết lại
parser Retry-After, x-ratelimit-reset-tokens, sleep hay exponential backoff.
Các cấu hình cũ `CHAT_RATE_LIMIT_MAX_RETRIES`, `VISION_RATE_LIMIT_MAX_RETRIES`,
`FOLLOWUP_RATE_LIMIT_MAX_RETRIES`, `MAX_RATE_LIMIT_WAIT_SECONDS`,
`RATE_LIMIT_BACKOFF_BASE_SECONDS`, `RATE_LIMIT_BACKOFF_JITTER_SECONDS`,
`MIN_RETRY_WAIT_SECONDS`, `MAX_BACKOFF_EXPONENT` được gỡ khỏi code; các env cũ nếu
còn tồn tại không có tác dụng. File `.env` hiện có không bị sửa.

Thay đổi hành vi đã duyệt: 429 quota/billing có thể được SDK gửi lại tối đa hai
lần trước khi ứng dụng nhận lỗi. Sau đó `token_limit_handler.py` phân loại để
thông báo/giữ partial, không retry hoặc đổi model vì lỗi tài khoản. Summary dùng
hết ngân sách SDK của một model rồi mới hạ model khi lỗi cho phép. Với ba model
đều lỗi tạm thời có thể có tối đa chín lần gửi cho một prompt nhóm, không phải
vòng chờ vô hạn như `max_retries=None` trước đây. Không đổi thứ tự fallback,
chữ ký checkpoint, final cache hoặc cách tiếp tục upload.

SDK không tự phát lại quá trình đọc stream đã bắt đầu. Agent đã bỏ
`_OutputStartedTracker`/`can_retry` và vòng gọi lại toàn request; API tiếp tục lưu
nội dung đã stream cùng notice. Trong memory, SDK retry request LLM; thao tác
thêm/sửa/xóa DB vẫn nằm sau khi nhận kế hoạch hợp lệ, không bị bọc trong retry.
Fallback định dạng JSON schema/json mode hiện có vẫn giữ nguyên.

`token_limit_handler.py` chỉ giữ thông tin exception, phân loại lỗi, quyết định
model fallback và định dạng partial/notice. Đã bỏ `RetryDecision`, các hàm phân
tích delay, backoff, `wait_for_retry`, `invoke_with_rate_limit_retry` và
`ainvoke_with_rate_limit_retry`. An và Bình dùng cùng cấu hình retry phía server;
scope cá nhân/Project và quyền của hai người không đổi. Không có migration DB.

[test_llm_retry.py](../tests/test_llm_retry.py) chạy SDK thật qua MockTransport,
đếm số request giả lập và thay sleep để không phải chờ. Bao gồm sync/async,
kết nối/timeout, 429/5xx, lỗi không retry, quota không fallback, downgrade hữu hạn,
stream không lặp và memory mutation một lần cho hai user. Không gửi prompt thật,
không chạy evaluation, không rebuild/restart container trong lần đổi retry này.
Để áp dụng vào Docker sau khi duyệt code, dùng lệnh build thủ công đã chọn.

Kiểm chứng retry ngày 31/12/2026:

- 68 test tập trung đạt. Bộ ứng dụng đầy đủ: 303 test, 297 đạt, 6 bỏ qua vì chưa
  cấu hình `SUMMARY_TEST_MONGOD`; không có failure/error.
- Kiểm tra cú pháp 92 file Python và link tài liệu tương đối đạt;
  `git diff --check` đạt.
- Runtime không còn wrapper retry, backoff/parser delay riêng hoặc output tracker.
  SDK có tối đa ba lần gửi cho mỗi call trong fixture lỗi tạm thời; quota dừng ở
  model hiện tại sau SDK, stream không phát lại và memory ghi một lần cho mỗi user.
- Hash `.env` trước/sau khớp nguyên trạng. Tất cả request test đi qua transport
  giả lập với key giả và HTTP thật bị chặn; không tiêu thụ token API tính phí.
- Image/container Docker chưa được cập nhật bởi lần thay đổi retry này.

## DB và dữ liệu cũ

Không đổi collection, field, kiểu dữ liệu, khóa, ràng buộc, index hoặc migration.
Giữ nguyên file, vectors/chunks, history, memory và final summary đã hoàn tất.
Chữ ký checkpoint nhóm thêm provider/model và policy `openai-model-maximum-v1`:
resume có thể cần tính lại nhóm dở; checkpoint cũ không bị xóa và vẫn theo TTL cũ.
Final summary hoàn tất vẫn được tái sử dụng theo hành vi hiện có.

User An và Bình dùng chung key server và hạn mức OpenAI. Với chat cá nhân của An,
Bình vẫn bị chặn khi không có quyền. Trong cùng chat Project, cả hai phải là
thành viên; thông tin cá nhân/plugin credentials tiếp tục theo người đang thao tác,
còn context chung theo Project. Đổi provider không cấp thêm quyền hoặc đổi scope.

## Kiểm tra không tính phí token

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r tests/requirements.txt
.\.venv\Scripts\python.exe -B -m tests.run_offline
node --test tests/test_upload_stream.js tests/test_plugins_ui.js tests/test_model_selector.js
git diff --check
```

[run_offline.py](../tests/run_offline.py) thay key bằng key giả trong process test,
tắt tracing, chặn HTTP transport thật của `httpx`/`httpx2`/`requests` và yêu cầu
mock kết nối database ứng dụng. TestClient chạy
trong process, còn OpenAI adapter đọc fixture qua MockTransport: không gửi prompt
tới dịch vụ, không dùng token tính phí, không thay key trong file `.env`.

[test_llm_openai.py](../tests/test_llm_openai.py) kiểm tra wire format, streaming
usage, tool calling, structured output, model mặc định, downgrade, lỗi quota/key,
checkpoint và giữ partial text cho hai user. Các test ứng dụng hiện có tiếp tục
kiểm tra upload/RAG/memory/Project. Fake model của test đính kèm nằm trong
`tests/llm_fakes.py`, độc lập `evaluation/`.

Không chạy evaluation hoặc smoke test API thật. Vì vậy quyền inference, quota
thực tế, độ trễ và chất lượng câu trả lời của từng model chưa được kiểm chứng.
Kết quả kiểm tra ngày 30/12/2026:

- Runner offline: 293 test, 287 đạt, 6 bỏ qua vì chưa cấu hình
  `SUMMARY_TEST_MONGOD`; không có failure/error, process kết thúc mã 0.
- Node: 24 test đạt, gồm khôi phục model cũ trong localStorage, upload stream
  và giao diện plugin. `node --check static/js/chat.js` đạt.
- Phân tích cú pháp 91 file Python thuộc ứng dụng/test: đạt.
- `git diff --check` đạt. Không thay đổi file trong `evaluation/` hoặc `.env`.
- Quét module runtime không còn import/khởi tạo Groq hoặc đọc `GROQ_*`.
  Kiểm tra tên biến xác nhận cả key Groq và OpenAI vẫn tồn tại; không in giá trị.

## Tài liệu provider

- [LangChain ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai)
- [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
- [GPT-5.4](https://developers.openai.com/api/docs/models/gpt-5.4)
- [GPT-5.5](https://developers.openai.com/api/docs/models/gpt-5.5)
- [OpenAI error codes](https://developers.openai.com/api/docs/guides/error-codes)
- [OpenAI SDK retries](https://github.com/openai/openai-python#retries)
