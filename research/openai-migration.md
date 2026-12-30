# Chuyển sáu tác vụ LLM sang OpenAI Luna

Cập nhật: 30/12/2026.

## 1. Phạm vi đã chốt

Sáu tác vụ dưới đây cùng dùng **`gpt-6-luna` qua OpenAI Responses API**. Không đặt `reasoning_effort` hoặc ép về `none`/`low`; model dùng mức reasoning mặc định của provider. Theo tài liệu Luna tại thời điểm chuyển đổi, mặc định là `medium`.

Không tự giảm token budget, cắt thêm prompt hoặc tắt tính năng để tiết kiệm. Việc chọn Luna là lựa chọn model của người dùng, không phải yêu cầu hạ mức suy luận.

| Tác vụ | Điểm gọi hiện tại | Thay đổi |
|---|---|---|
| Chat và agent gọi tools | [agent.py](../agent.py), `build_agent()` | Dùng `create_openai_model(streaming=True)` rồi `bind_tools()` như luồng cũ |
| Tóm tắt tài liệu | [summary_model.py](../services/documents/summary_model.py), `_build_summary_model()` | Hàm có tên theo tác vụ, dùng client OpenAI chung; không giữ alias tên provider cũ |
| Rút gọn bằng chứng RAG | [rag.py](../services/documents/rag.py), `prepare_rag_context()` | Dùng cùng hàm tạo model summary với giới hạn output riêng của evidence |
| Đọc và phân tích ảnh | [image_analysis.py](../services/images/image_analysis.py), `analyze_image()` | Gửi ảnh bằng Responses qua LangChain, trả text như giao diện tool hiện tại |
| Gợi ý câu hỏi tiếp theo | [followups.py](../services/chat/followups.py), `generate_followup_questions()` | Giữ native async và schema `FollowupSuggestions` |
| Xử lý bộ nhớ cá nhân | [personalization_memory.py](../services/accounts/personalization_memory.py), `_make_memory_llm()` | Dùng OpenAI cho tóm tắt và tạo kế hoạch cập nhật memory; giữ kiểm tra ID/version trước khi ghi |

Giữ nguyên BGE-M3 chạy local, vector ChromaDB, MongoDB, Celery/Redis, lease/Beat, Tavily và phần tạo/chỉnh ảnh Cloudflare. Đây không phải chuyển embedding hay thay hệ thống RAG bằng dịch vụ lưu trữ của OpenAI.

## 2. Vì sao dùng Responses API?

Responses là endpoint của OpenAI, không phải một process hoặc API mới của project:

```text
Trình duyệt/Postman
    -> FastAPI: /api/chat/stream hoặc /api/upload
    -> Agent trong API hoặc pipeline trong worker
    -> ChatOpenAI: chuyển message của LangChain thành request
    -> OpenAI: /v1/responses
    -> gpt-6-luna
```

Các URL, request body và giao thức SSE frontend của project được giữ. Một số helper đọc kết quả model trong backend được cập nhật vì Responses có các content block thay vì luôn là một chuỗi.

Theo tài liệu Luna, Chat Completions chỉ hỗ trợ function calling khi reasoning effort là `none`. Responses cho phép giữ reasoning mặc định và tiếp tục dùng các tool hiện có. Đó là lý do thay lựa chọn endpoint trong plan ban đầu; không phải vì muốn bỏ LangGraph hoặc viết lại các API đăng nhập, lịch sử, project, admin.

## 3. Client dùng chung

File mới: [services/llm/client.py](../services/llm/client.py).

```python
def create_openai_model(
    model: str | None = None,
    *,
    streaming: bool = False,
    max_tokens: int | None = None,
    timeout: float | None = None,
    callbacks: list[Any] | None = None,
) -> ChatOpenAI:
    # Phần thân thực tế xem trong file liên kết phía trên.
    ...
```

Đoạn trên chỉ minh họa chữ ký hàm. Các lựa chọn quan trọng của phần thân:

| Tham số | Giá trị/chính sách | Lý do |
|---|---|---|
| `model` | Model không hợp lệ được chuẩn hóa về `gpt-6-luna` | Tất cả sáu tác vụ dùng cùng model đã chốt |
| `use_responses_api` | `True` | Dùng endpoint Responses |
| `output_version` | `responses/v1` | LangChain chuẩn hóa text, tool calls và reasoning items |
| `reasoning_effort` | Không truyền | Giữ mặc định provider |
| `temperature` | Không truyền | Không mang tham số model cũ sang reasoning model mới |
| `reasoning.summary` | `auto` khi streaming | Cho phép UI nhận phần tóm lược reasoning công khai nếu provider trả về; không đặt effort |
| `store` | `False` | Không dùng việc lưu response phía OpenAI làm cơ chế lịch sử của ứng dụng |
| `include` | `reasoning.encrypted_content` | Giữ item reasoning mã hóa khi tiếp tục các lượt gọi tool theo cách stateless |
| `use_previous_response_id` | Không bật | MongoDB/LangGraph vẫn quản lý lịch sử, không tự bỏ message để dựa vào trạng thái server OpenAI |
| `max_retries` của SDK | `0` | Tránh nhân số lần retry với handler sẵn có của ứng dụng |
| `max_tokens`, `timeout`, `callbacks` | Truyền theo caller | Giữ ràng buộc và callback của từng tác vụ |

`max_tokens` là tên tham số Python của wrapper LangChain. Khi gửi Responses, thư viện chuyển nó thành **`max_output_tokens`**. Không tự viết HTTP serialization ở mỗi module.

`store=False` ở đây không phải tuyên bố Zero Data Retention và không thay các chính sách lưu giữ dữ liệu của nhà cung cấp. Nó điều khiển việc lưu response để truy xuất/truyền trạng thái qua API; project tiếp tục dùng MongoDB của mình.

### Ví dụ gọi thông thường

```python
from langchain_core.messages import HumanMessage
from services.llm.client import create_openai_model

model = create_openai_model()
response = model.invoke([HumanMessage(content="Giải thích RAG ngắn gọn.")])
```

### Ví dụ dùng tool

```python
model = create_openai_model(streaming=True)
model_with_tools = model.bind_tools(active_tools)
```

Tên, schema và quyền của các tool nghiệp vụ vẫn do project kiểm soát. Không tự bật công cụ web search/file search/image generation được host bởi OpenAI trong lần chuyển đổi này.

## 4. Thứ tự thay đổi trong code

### Bước 1 — Dependency, model và cấu hình

- [requirements.txt](../requirements.txt): dùng `langchain-openai==1.7.3`, bỏ dependency provider cũ.
- [config.py](../config.py): danh sách model hiện tại chỉ có `gpt-6-luna`; chat, vision và follow-up cùng chọn Luna.
- Bỏ cấu hình reasoning format/effort và temperature cũ thay vì âm thầm áp dụng chúng cho OpenAI.
- Các biến chọn model/fallback của provider cũ không còn được dùng.

### Bước 2 — Chuyển các điểm gọi model

Sáu caller sử dụng hàm chung. `_build_summary_model()` vẫn là adapter riêng cho tác vụ summary: nó chọn trần output đúng chính sách của summary hoặc trần do RAG evidence truyền vào.

```python
model = _build_summary_model()
evidence_model = _build_summary_model(max_tokens=cfg.RAG_EVIDENCE_OUTPUT_TOKENS)
```

Tên hàm cũ không được giữ lại dưới dạng alias. Các chỗ import, test và evaluation gọi tên mới.

### Bước 3 — Đọc kết quả và stream

[api/chat.py](../api/chat.py) đọc text block và phần `summary` công khai của reasoning block. `encrypted_content` không được phát ra frontend hay ghép vào câu trả lời hiển thị.

[agent.py](../agent.py) cập nhật bộ theo dõi output để nhận biết khi phần tóm lược công khai đã bắt đầu stream. Cơ chế không replay nội dung đã hiển thị khi retry vẫn được giữ.

```text
OpenAI Responses stream
    -> LangChain AIMessageChunk
    -> helper tách text / phần tóm lược công khai
    -> sự kiện SSE của project
    -> giao diện hiện tại
```

[api/pages.py](../api/pages.py) truyền danh sách model từ `config.py` cho [templates/index.html](../templates/index.html), nên bộ chọn model hiển thị Luna theo cùng cấu hình backend. [static/js/chat.js](../static/js/chat.js) chỉ khôi phục lựa chọn trong localStorage nếu model đó còn trong danh sách. Giá trị cũ được đặt lại theo model hiện có.

### Bước 4 — Rate limit và quota

[token_limit_handler.py](../services/llm/token_limit_handler.py) kiểm tra `insufficient_quota`/`quota_exceeded` trong thuộc tính `code` và body lỗi có cấu trúc, ngoài cách kiểm tra chuỗi lỗi trước đây.

SDK OpenAI có thể không đưa mã quota vào chuỗi `str(error)`. Nếu chỉ đọc chuỗi, lỗi hết quota có thể bị coi là 429 tạm thời và đi vào vòng retry. Test transport thực tế qua SDK được bổ sung để chặn trường hợp này.

Không tự chuyển model hoặc provider sau lỗi quota/xác thực. Các mức retry theo từng caller hiện có được giữ; summary vẫn có thể chờ rate limit tạm thời theo chính sách hiện tại khi caller không đặt giới hạn lần thử. Không nên hiểu `max_retries=0` của SDK là tắt cả retry ở tầng ứng dụng.

Các tên helper quota cũ không gắn provider được giữ để tránh đổi giao diện nội bộ không cần thiết, nhưng thông báo đã chuyển sang quota/thanh toán project OpenAI, không hướng người dùng chọn một model khác khi danh sách chỉ còn Luna.

### Bước 5 — Evaluation, giao diện và đóng gói

- Các client generation/judge và bộ đo lời gọi trong [evaluation](../evaluation) chuyển sang OpenAI/client chung.
- Các test, mock và sample model trong collection [Postman](../postman/collections/FastAPI/api/chat/followups/Chat%20Followups.request.yaml) được cập nhật.
- Bản dịch thông báo lỗi model trong [messages.po](../locales/vi/LC_MESSAGES/messages.po) được cập nhật.
- [Dockerfile](../Dockerfile) biên dịch bản dịch bằng Babel khi build, để thông báo mới có mặt trong image.

## 5. Token budget: điều gì được giữ, điều gì theo model mới?

| Phần | Chính sách hiện tại |
|---|---|
| Ngân sách context hội thoại | Giữ `128000` theo cấu hình ứng dụng, không tự mở lên toàn context window của Luna |
| Dự phòng câu trả lời trong phép tính context | Giữ `2048`; đây không tự trở thành cap output của request chat |
| Nội dung tool trong context | Giữ `8000` |
| Input summary / reduce | Giữ `7500` / `7500` mặc định |
| Output summary | Giữ chính sách dùng mức tối đa model công bố; Luna là `128000`, không còn bảng giới hạn model cũ |
| Output RAG evidence | Giữ `1024` |
| Output đọc ảnh | Giữ `800` |
| Output gợi ý câu hỏi | Giữ `500` mặc định |
| Output tóm tắt memory | Giữ `700` |
| Output kế hoạch cập nhật memory | Giữ `800` |

Các cap output OpenAI có thể gồm cả reasoning và text trả về. Trần nhỏ không đồng nghĩa model chắc chắn dành hết phần đó cho text. Nếu một tác vụ phức tạp hết output budget trước khi có kết quả hợp lệ, cần xem usage/status và cân nhắc điều chỉnh đúng tác vụ; lần chuyển đổi này không tự hạ reasoning hoặc tự tăng mọi cap.

Trần 128000 không phải số token luôn được sử dụng hay chi phí trả trước. Log usage phản ánh lượng token thực tế. Có thể cấu hình riêng output summary trong một thay đổi sau nếu người dùng muốn thay chính sách; hiện tại giữ đúng nguyên tắc cũ.

## 6. Dữ liệu, checkpoint và quyền người dùng

- Không đổi tên collection, schema hoặc index MongoDB. Không chạy migration DB cho việc đổi provider.
- Không xóa file upload, vector ChromaDB hoặc tạo lại embedding. BGE-M3 tiếp tục xử lý cả vector tài liệu và query.
- Kết quả summary hoàn chỉnh đã cache theo tài liệu/phạm vi/ngôn ngữ vẫn được tái sử dụng như trước, kể cả nếu kết quả đó được tạo trước khi chuyển provider.
- Namespace checkpoint nhóm có chữ ký mới gồm chính sách OpenAI Responses, output capacity và reasoning mặc định. Nhóm còn dở của cấu hình khác không bị dùng nhầm; checkpoint cũ không bị xóa chỉ vì đổi model.
- `job_reloading`, lease 90 giây, heartbeat gia hạn và Beat phục hồi giữ luồng hiện có. Đổi provider không làm Beat tự retry các job `error` hoặc `partial`.

Ví dụ hai tài khoản An và Bình:

| Tình huống | Hành vi giữ nguyên |
|---|---|
| Chat/tài liệu cá nhân của An | Bình không được đọc chỉ vì cả hai dùng cùng model/API key phía backend |
| An và Bình cùng chat project, có quyền truy cập | Nội dung dùng chung theo scope project và quyền hiện tại |
| Bình chỉ có quyền `chat_only` | Không được upload hoặc thực hiện thao tác yêu cầu quyền editor |
| Yêu cầu sửa memory cá nhân của An | Vẫn kiểm tra ID thuộc An và version; model đề xuất ID không làm vượt quyền |

API key của backend được dùng chung cho các request tới provider; nó không thay thế kiểm tra quyền ứng dụng. Quota/chi phí phía OpenAI được tính theo project cấp key.

## 7. Cấu hình và khởi động

Trong `.env` ở thư mục gốc:

```dotenv
OPENAI_API_KEY=your_openai_api_key
```

Tên phải là `OPENAI_API_KEY`, không phải `OPEN_API_KEY`. Giá trị có thể có hoặc không có dấu ngoặc kép. Không ghi key vào source, tài liệu hoặc log.

Các biến `GROQ_*`, `SUMMARIZATION_MODEL`, `SUMMARIZATION_FALLBACK_MODELS` và `FOLLOWUP_MODEL` cũ không còn chọn provider/model. Model được khai báo trong `config.py` theo phạm vi đã chốt. Hai biến `GROQ_API_KEY`/`GROQ_MODEL` đã được bỏ khỏi `.env` local; giữ key OpenAI và các cấu hình khác. Không cần thêm key khác cho Responses API.

Với Docker, build lại code/dependency rồi tạo lại hai container ứng dụng:

```bash
docker compose up -d --build api worker
docker compose logs --tail 30 -f api worker
```

Redis/Chroma và các volume dữ liệu được giữ. Không dùng `docker compose down -v` cho việc chuyển provider.

Nếu chạy Python trực tiếp trong môi trường Conda:

```bash
conda activate tit
python -m pip install -r requirements.txt
pybabel compile -d locales -D messages
python app.py
```

Cách chạy trực tiếp vẫn cần các dịch vụ phụ thuộc đang hoạt động và cấu hình host phù hợp. Không chạy thêm API native trên cùng cổng khi đang dùng API container.

`.env*` nằm trong `.dockerignore`; key được truyền bằng `env_file` cho API và worker, không được copy vào image bởi Dockerfile.

## 8. Kiểm tra

### Kiểm tra không gọi model thật

- [test_openai_models.py](../tests/test_openai_models.py): HTTP transport tổng hợp nhưng dùng serializer/parser thật của SDK và LangChain. Kiểm tra Responses, mặc định reasoning, function calling nhiều lượt, giữ reasoning mã hóa trong context, không phát phần mã hóa ra SSE, stream text/usage, vision, JSON memory và async follow-up.
- [test_summary_token_budget.py](../tests/test_summary_token_budget.py): request `max_output_tokens`, giữ output policy của summary và cap evidence, quota không bị retry như TPM, cache/checkpoint.
- Các test RAG, upload, project, tools, i18n và evaluation hiện có được cập nhật import/mock tương ứng.
- Các test JavaScript kiểm tra giao thức SSE, attachment và chống cập nhật nhầm chat/user.

```bash
python -m pip install -r tests/requirements.txt
python -m unittest discover -s tests
python -m unittest evaluation.rag_eval.tests.test_evaluation evaluation.rag_tradeoff.tests.test_tradeoff
node --test tests/test_upload_stream.js tests/test_image_stream.js tests/test_plugins_ui.js
```

Các test transport dùng key giả và dữ liệu tổng hợp, không gửi dữ liệu thật đến provider.

Kết quả sau khi cập nhật đồng bộ backend và bộ chọn model:

| Kiểm tra | Kết quả |
|---|---|
| `unittest discover -s tests` | 309 test, qua; 6 test MongoDB tích hợp được skip vì chưa đặt `SUMMARY_TEST_MONGOD` |
| Hai module test evaluation RAG | 49 test, qua; không chạy benchmark trả phí |
| Ba bộ test JavaScript | 19 test, qua |
| Model transport và trang/i18n, chạy riêng | 15 test, qua |
| `pip check` trong Conda `tit` | Không có dependency bị hỏng |
| Parse các file Python thay đổi, `node --check`, link file trong report | Qua |
| Catalog tiếng Việt | `pybabel compile` thành công ở local và trong bước build image |

Chưa chạy sáu test cần tiến trình `mongod` riêng; không dùng database thật của người dùng để thay cho môi trường DB dùng một lần của các test này.

### Kiểm tra model thật

Lấy danh sách model thành công chưa đủ chứng minh inference hoạt động. Một request thử bằng Luna qua client mới đã trả `OK` với trạng thái `completed`, tổng usage 16 token (11 input, 5 output).

Sáu luồng gọi thật tiếp theo đều đã qua với cùng key OpenAI local:

| Luồng | Dữ liệu tổng hợp và kết quả | Cap được giữ |
|---|---|---|
| Chat stream và function calling | Model gọi tool mẫu, nhận `ToolMessage`, tiếp tục stream câu trả lời `42`; usage lượt cuối có 44 reasoning token | Không thêm cap riêng cho chat |
| Tóm tắt tài liệu | Tóm tắt đúng giờ mở/đóng của thư viện mẫu | `128000` theo chính sách model maximum |
| RAG evidence | Giữ đúng thông tin mở cửa lúc 9 AM | `1024` |
| Vision | Nhận đúng ảnh PNG màu xanh tự tạo | `800` |
| Follow-up async | Trả đúng hai gợi ý hợp lệ | `500`, timeout `5s` |
| Memory | Tóm tắt dữ liệu truyền trực tiếp và parse kế hoạch JSON có danh sách thao tác rỗng | `700` / `800` |

Các mốc trên chứng minh khả năng tương thích trên dữ liệu mẫu, chưa phải benchmark độ chính xác hoặc tốc độ trên tài liệu lớn. Không dùng tài liệu riêng và không cập nhật memory thật trong các thử nghiệm provider.

### Bản chạy Docker đã xác minh

- Đã build lại image `tit-chatbot:local` và tạo lại riêng `api`, `worker`. Redis/Chroma tiếp tục chạy trên container và volume cũ.
- Trang chủ container trả HTTP `200`, bộ chọn model chỉ có `gpt-6-luna`.
- Celery worker trả `pong`, có một node online; luồng queue/Beat giữ nguyên cấu hình đã có.
- Tám test riêng cho OpenAI transport, SSE normalization, tool calling, ảnh, structured output và model picker đều qua bên trong API container.
- Gọi OpenAI thật từ worker bằng pipeline summary trả đúng dữ liệu mẫu. Worker dùng Responses và không truyền reasoning effort; `reasoning=None` ở object Python nghĩa là bỏ tham số đó khỏi request, không phải đặt effort thành `none`.
- `langchain-openai` trong image là `1.7.3`; SDK `openai` được resolver chọn là `3.76.1`. Môi trường Conda kiểm tra dùng SDK `3.40.0`. Cả hai đã được kiểm tra theo phạm vi nêu trên; không giả định mọi dependency được pin giống nhau vì repo còn dùng các khoảng phiên bản.
- `pip check` trong image không báo dependency hỏng. Không còn package `langchain_groq` hoặc biến key Groq trong runtime container mới.
- BGE-M3 đã được load từ cache local trong worker với chế độ offline và tạo đúng vector `1024` chiều cho một câu mẫu; không tải model mới hoặc ghi vector thử vào ChromaDB.

Khi mở Docker Desktop lần sau, nếu các container này đang chạy thì chỉ cần mở `http://localhost:8080`. Không cần chạy thêm `python app.py` trên cổng đó. Khi muốn xem log, dùng `docker compose logs --tail 30 -f api worker` trong thư mục project.

Không dùng một lần upload tài liệu lớn vào database thật làm kiểm tra cuối của lần chuyển đổi. Các kết quả trên gồm test tự động, kiểm tra HTTP/worker và inference tổng hợp; chúng không phải cam kết độ trễ hoặc chất lượng tóm tắt cho mọi tài liệu.

## 9. Tham khảo

- [OpenAI Luna](https://developers.openai.com/api/docs/models/gpt-6-luna): capabilities, reasoning mặc định, output capacity và khác biệt function calling giữa các endpoint.
- [Chuyển sang Responses](https://developers.openai.com/api/docs/guides/migrate-to-responses): định dạng request/output, tool calls và trạng thái hội thoại.
- [LangChain ChatOpenAI](https://docs.langchain.com/oss/python/integrations/chat/openai): wrapper Responses và structured output.
- [Report lease và Beat](lease-heartbeat-beat-report.md): cơ chế chạy nền giữ nguyên khi thay model.
