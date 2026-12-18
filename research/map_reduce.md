# Map–reduce cho tài liệu upload

Một **job** trả lời yêu cầu tóm tắt trọn một tài liệu trong một phạm vi hội thoại và một ngôn ngữ. Một **checkpoint** lưu đầu ra của một nhóm mà pipeline còn cần để tổng hợp. Nếu người dùng yêu cầu tiếp tục, server dựng lại cùng cách chia nhóm, đọc các kết quả đã lưu và chỉ gọi model cho phần còn thiếu.

![Ví dụ chạy lại một job có bốn nhóm map. Nhóm 0, 1 và 3 đọc từ MongoDB, nhóm 2 gọi lại model. Final reduce nhận kết quả theo thứ tự 0–3.](images/map_reduce.png)

## 1. Từ upload đến câu trả lời

```mermaid
flowchart TD
    A["Upload → document_id"] --> B["Tool chọn file trong scope được phép"]
    B --> C{"Job có final_summary?"}
    C -->|Có| H["Trả kết quả về LangGraph và SSE"]
    C -->|Chưa| D["Đọc chunk từ Chroma, ghép overlap theo offset"]
    D --> E{"Vừa ngân sách single?"}
    E -->|Có| F["Gọi model một lần"]
    E -->|Chưa| M["Map các nhóm còn thiếu, ghi checkpoint"]
    M --> R{"Các kết quả vừa ngân sách final?"}
    R -->|Chưa| I["Reduce một tầng, ghi checkpoint"]
    I --> R
    R -->|Có| G["Final reduce"]
    F --> S["Ghi final_summary vào job"]
    G --> S
    S --> H
```

| Thành phần | Trách nhiệm |
|---|---|
| [Upload](../api/documents.py) và [giao diện chat](../static/js/chat.js) | Cấp UUID cho lần upload và gửi ID tài liệu đính kèm ở lượt chat. |
| [Tool tài liệu](../agent_tools/documents.py) và [RAG](../services/documents/rag.py) | Chọn đúng file trong thread, tài khoản hoặc Project. Ảnh đi qua tool xử lý ảnh. File được yêu cầu rõ ràng có ưu tiên trước gợi ý từ file đính kèm. |
| [Lập kế hoạch](../services/documents/summary_planning.py) | Ghép văn bản theo vị trí, tính ngân sách và tạo các nhóm xác định. |
| [Điều phối](../services/documents/summarization.py) và [gọi model](../services/documents/summary_model.py) | Chạy single, map, reduce, xử lý quota và dùng model dự phòng theo cấu hình. |
| [Repository MongoDB](../services/documents/summary_jobs.py) | Tìm job, lưu kết quả từng nhóm, chốt bản cuối và dọn dữ liệu. |
| [Agent](../agent.py) và [API chat](../api/chat.py) | Định tuyến theo artifact của tool. Theo cấu hình mặc định, node `emit_summary` phát câu trả lời. `_chat_event_generator` gửi SSE và lưu nội dung hiển thị vào lịch sử. |

## 2. Hai collection trong MongoDB

### 2.1. Sơ đồ quan hệ thực thể

![Sơ đồ các bảng MongoDB. conversations.thread_id nối với summary_jobs.context.thread_id. summary_jobs._id nối với summary_job_checkpoints.job_id. Cả hai quan hệ đều là một–nhiều.](images/map_reduce_schema.svg)

Một hội thoại có thể có nhiều job, chẳng hạn khi người dùng tóm tắt cùng tài liệu sang hai ngôn ngữ. Mỗi job có thể có từ 0 đến nhiều checkpoint. Job chạy một lượt (`single`) ghi thẳng vào `final_summary`. Job chạy map–reduce lưu một checkpoint cho mỗi nhóm đã hoàn thành ở tầng `map` hoặc `reduce:N`.

<details>
<summary>Xem sơ đồ Mermaid</summary>

```mermaid
erDiagram
    CONVERSATIONS ||--o{ SUMMARY_JOBS : "chứa job (thread_id)"
    SUMMARY_JOBS ||--o{ SUMMARY_JOB_CHECKPOINTS : "lưu checkpoint (job_id)"

    CONVERSATIONS {
        ObjectId _id PK
        string thread_id UK
        date expires_at "Nếu hội thoại có hạn lưu"
    }
    SUMMARY_JOBS {
        ObjectId _id PK
        string thread_id FK "context.thread_id"
        string user_id "context.user_id, có thể null"
        string project_id "context.project_id, có thể null"
        string document_id
        string target_language
        string final_summary "null khi chưa có bản cuối"
        date expires_at "Nếu hội thoại có hạn lưu"
    }
    SUMMARY_JOB_CHECKPOINTS {
        ObjectId _id PK
        ObjectId job_id FK "summary_jobs._id"
        string stage "map hoặc reduce:N"
        int group_index "Đếm từ 0"
        string content
        date expires_at "Cùng hạn với job"
    }
```

</details>

### 2.2. Ví dụ dữ liệu

#### Bảng `summary_jobs`

Ví dụ này là một job đang tóm tắt tài liệu sang tiếng Việt trong hội thoại `thread-01`.

| Trường | Giá trị ví dụ | Ý nghĩa |
|---|---|---|
| `_id` | `ObjectId("650000000000000000000001")` | ID của job do MongoDB sinh. |
| `context.thread_id` | `"thread-01"` | Hội thoại chứa yêu cầu tóm tắt. |
| `context.user_id` | `"user-01"` | Tài khoản gửi yêu cầu. |
| `context.project_id` | `null` | Hội thoại trong ví dụ nằm ngoài Project. |
| `document_id` | `"uuid-cua-lan-upload"` | UUID do API cấp cho lần upload. Hai file cùng tên vẫn có thể tạo hai job riêng. |
| `target_language` | `"Vietnamese"` | Ngôn ngữ đầu ra đã chuẩn hóa. |
| `final_summary` | `null` | Job đang làm dở. Khi hoàn tất, trường này chứa bản tóm tắt cuối. |
| `expires_at` | Vắng mặt trong ví dụ | Thời điểm hết hạn, lấy từ hội thoại nếu hội thoại có hạn lưu. |

#### Bảng `summary_job_checkpoints`

Checkpoint dưới đây ghi kết quả của **nhóm map thứ ba**. Để tìm các nhóm map đã lưu, pipeline tra theo `job_id` của job trên và `stage = "map"`.

| Trường | Giá trị ví dụ | Ý nghĩa |
|---|---|---|
| `_id` | `ObjectId("650000000000000000000002")` | ID riêng của checkpoint do MongoDB sinh. |
| `job_id` | `ObjectId("650000000000000000000001")` | Cùng giá trị và kiểu BSON với `_id` của job ở bảng trên. |
| `stage` | `"map"` | Tầng tạo kết quả. Tầng reduce trung gian dùng `reduce:1`, `reduce:2`, … |
| `group_index` | `2` | Vị trí nhóm trong tầng, đếm từ 0. |
| `content` | `"Các ý chính của nhóm thứ ba."` | Văn bản được dùng lại khi tổng hợp hoặc tiếp tục job. |
| `expires_at` | Vắng mặt trong ví dụ | Cùng thời điểm hết hạn với job nếu job có hạn lưu. |

### 2.3. Các trường và index dùng khi chạy

| Trường hoặc index | Ý nghĩa khi chạy |
|---|---|
| Unique trên `context.thread_id, context.user_id, context.project_id, document_id, target_language` | Cùng phạm vi hội thoại, lần upload và ngôn ngữ đầu ra sẽ dùng lại cùng job. Ngôn ngữ được chuẩn hóa trước khi tra cứu. |
| Unique trên `job_id, stage, group_index` | Mỗi vị trí trong một tầng có một kết quả. Ví dụ `("map", 0)` và `("reduce:1", 0)` là hai vị trí khác nhau của cùng job. |
| `final_summary` | `null` nghĩa là job chưa có bản cuối. Khi có nội dung, server trả bản này cho yêu cầu trùng. |
| `expires_at` và TTL index | Khi conversation có hạn lưu, job lấy hạn tại thời điểm tạo. Mỗi checkpoint nhận cùng hạn với job. |
| Index trên `document_id` | Hỗ trợ dọn các job dùng cùng file, kể cả job tạo từ một thread khác qua fallback của tài khoản. |

Bộ trường trên đủ để tìm job và xác định vị trí của một nhóm. Tên model thuộc lượt thực thi nên người dùng có thể đổi model giữa chừng. Một bản cuối vì thế có thể tổng hợp các nhóm do nhiều model khác nhau xử lý. [Code tạo index và job](../services/documents/summary_jobs.py)

## 3. Vì sao cache hit không cần đọc text?

```python
if job_context:
    store = SummaryJobStore.open(job_context, language)
    if store.final_summary:
        return SummaryResult(store.final_summary)

settings = SummarySettings.from_env(input_token_budget)
chunks = documents() if callable(documents) else documents
```

Tool đã tra metadata Chroma để kiểm tra scope và chọn `document_id`. Nó truyền một hàm đọc chunk cho service. Đoạn trên chỉ gọi hàm đó sau khi đã kiểm tra bản cuối. Vì vậy lượt đọc cache vẫn kiểm tra được tài liệu nào đang được phép truy cập, đồng thời tiết kiệm việc tải text và gọi model summary. [Tool chọn file](../agent_tools/documents.py) · [Điểm vào pipeline](../services/documents/summarization.py)

## 4. Chia nhóm như thế nào?

`page_texts()` duyệt chunk theo thứ tự trang và offset do RAG trả về. Ví dụ cùng trang có `abc123` ở offset 0 và `123xyz` ở offset 3. Offset trỏ vào đúng đoạn `123` và nội dung hai phía khớp, nên kết quả là `abc123xyz`. Cùng cụm `123` ở vị trí khác vẫn được giữ.

Với tài liệu cần map, `source_groups_by_budget()` ưu tiên ranh giới Điều/Chương/Mục/Phần, Article/Chapter/Section/Part và heading Markdown. Chỉ bỏ dấu, chuyển chữ thường để nhận diện; văn bản OCR gốc không bị sửa. Một điều khoản tiếp nối qua trang vẫn là một đơn vị nếu vừa ngân sách. Điều khoản quá dài được chia theo đoạn/dòng/dấu câu/khoảng trắng rồi mới tới ký tự; mỗi phần lặp nhãn `Source unit`, trang và heading để nối lại ngữ cảnh. Nhãn cũng chiếm ngân sách đầu vào. Toàn bộ ký tự nguồn và thứ tự được giữ. Văn bản không nhận diện được heading tiếp tục dùng `groups_by_budget()` như trước; nhận diện heading là heuristic, không phải parser pháp lý đầy đủ.

Map trích ghi chú ngắn gắn vị trí nguồn: đối tượng, quy định/kết quả, điều kiện và ngoại lệ, số liệu/đơn vị/cơ sở tính, ngày. Reduce gộp ghi chú, giữ quan hệ “một trong”/“đồng thời”, so sánh và dẫn chiếu; final tổng hợp theo chủ đề và ưu tiên nội dung quan trọng, không sao chép danh mục điều dài. Đây là hướng dẫn model, không phải bước tự xác minh độ đúng hoặc kiểm tra output length. [Prompt](../prompts/summarization.py) · [Test cấu trúc nguồn](../tests/test_summary_planning.py)

```python
instruction = template.format(language=language_phrase(language), documents="")
overhead = estimate_prompt_tokens(summary_system_prompt(language) + instruction)
return limit - overhead - framing_tokens  # summary: framing_tokens mặc định 512
```

`text_budget()` tính phần nguồn sau khi trừ hướng dẫn, ngôn ngữ và biên an toàn 512 token. Ngân sách **đầu vào** single/map và reduce/final mặc định đều là 7.500. Tóm tắt gửi `max_completion_tokens` theo mức tối đa của model trong config (GPT-OSS 20B/120B: 65.536; Qwen 3.8 27B: 16.384), không ép số từ/bullet hay chia budget output theo stage. Fallback lấy mức riêng; model chưa xác minh giữ cách bỏ tham số output. GPT-OSS summary giữ reasoning low, một worker. Text không rỗng API trả được nhận và lưu, không kiểm tra length, không tự viết tiếp; metadata finish reason chỉ ghi log. Fallback vẫn dùng cho lỗi API/response rỗng. Hash checkpoint dùng `model-maximum-v1` cùng mapping output để không đọc lại nhóm dưới chính sách cũ; không sửa schema hoặc tự xóa final cache. Riêng trích bằng chứng hỏi đáp RAG giữ trần 1.024 và phép trừ output cũ. Xem [ngân sách, cache, nguồn giới hạn model và kiểm tra](summary-token-budget.md). Đây vẫn là ước lượng theo ký tự; usage provider có thể khác. [Lập kế hoạch](../services/documents/summary_planning.py) · [Gọi model và prompt hệ thống](../services/documents/summary_model.py)

## 5. Lưu ngay khi một nhóm hoàn thành

```python
results = job_store.get_results(stage) if job_store else {}
missing = (i for i in range(len(prompts)) if i not in results)
```

Ở đầu mỗi tầng, `results` ánh xạ chỉ số nhóm sang text đã ghi. Ví dụ có bốn prompt và các chỉ số đã lưu là `0, 1, 3`, hàng đợi chỉ còn `2`. Chỉ số trong DB bắt đầu từ 0. Số nhóm hiển thị trong bản nháp và log bắt đầu từ 1.

```python
text = future.result()
results[group] = job_store.save_result(stage, group, text) if job_store else text
```

Executor mặc định giữ tối đa một tác vụ đang chạy. Khi một future trả kết quả, vòng điều phối ghi MongoDB rồi mới cấp tiếp việc trong chỗ trống. `copy_context()` mang ngữ cảnh request sang worker. Khi thấy một lỗi, vòng điều phối dừng cấp nhóm mới và thu nốt kết quả của tác vụ đã gửi. Cuối tầng, `[results[i] for i in range(len(prompts))]` khôi phục thứ tự tài liệu, kể cả khi nhóm sau hoàn thành sớm hơn. [Vòng thực thi nhóm](../services/documents/summarization.py)

```python
key = {"job_id": self.job_id, "stage": stage, "group_index": index}
checkpoints = get_collection(CHECKPOINTS)
row = _get_or_insert(checkpoints, key, {"content": content, **self.expiry})
```

`_get_or_insert()` dùng upsert với `$setOnInsert` và trả lại bản ghi thực tế từ MongoDB. Hai request có thể cùng tiêu token cho một nhóm. Unique index và quy tắc ghi đầu tiên khiến cả hai dùng cùng `row["content"]` khi reduce. Nếu process dừng sau khi provider trả lời nhưng trước khi MongoDB xác nhận ghi, lần resume phải gọi lại nhóm đó. [Ghi checkpoint](../services/documents/summary_jobs.py)

## 6. Reduce, kết quả dở và bản cuối

```python
stage = f"reduce:{level}"
groups = groups_by_budget(summaries, reduce_budget)
if len(groups) >= len(summaries):
    raise ValueError("Reduce budget cannot combine summaries safely.")
summaries = run_groups(groups, REDUCE_PROMPT, stage)
```

Khi toàn bộ kết quả map vừa ngân sách tổng hợp cuối, pipeline gọi final reduce ngay. Nếu cần một tầng trung gian, đoạn trên tạo `reduce:1`, rồi `reduce:2` nếu cần. Kiểm tra số nhóm bảo đảm mỗi tầng có tiến triển. `single` và `final` ghi trực tiếp kết quả cuối vào job. Chỉ `map` và những tầng `reduce:N` trung gian tạo checkpoint.

| Điểm dừng | Người dùng nhận gì? | Lượt tiếp tục chạy gì? |
|---|---|---|
| Trước khi có kết quả single | Thông báo đã xử lý 0/1 nhóm nếu hết quota ngày | Chạy lại single |
| Giữa map | Bản nháp của các nhóm đã lưu, kèm số nhóm đã làm | Chạy nhóm map còn thiếu |
| Giữa reduce trung gian | Bản nháp từ tầng gần nhất đã hoàn thành, thông báo còn bước tổng hợp | Dùng lại các checkpoint đã ghi ở tầng đang dở |
| Ở final reduce | Thông báo đã đọc đủ nhóm nhưng còn tổng hợp cuối | Gọi lại final reduce |
| Gặp lỗi DB hoặc cấu hình | Tool trả trạng thái `error`. Checkpoint đã ghi vẫn dùng được | Sửa nguyên nhân rồi gọi lại |
| Đã hoàn thành | Bản cuối được lưu vào lịch sử chat | Đọc cache |

Việc chốt bản cuối dùng điều kiện `{"_id": self.job_id, "final_summary": None}`. Nếu một request khác đã ghi trước, request hiện tại đọc và trả bản cuối đó. Khi xóa job, repository xóa parent rồi dọn checkpoint. Worker trả về sau khi parent đã bị xóa sẽ dọn checkpoint vừa ghi và báo lỗi. [Điều phối](../services/documents/summarization.py) · [Repository](../services/documents/summary_jobs.py) · [Thông báo quota](../services/llm/token_limit_handler.py)

## 7. Kiểm chứng

Chạy unit test từ thư mục gốc của repo:

```powershell
python -B -m unittest discover -s tests
```

Để chạy cả kiểm thử MongoDB, đặt biến sau trỏ đến executable MongoDB cục bộ rồi chạy cùng lệnh. Test tự mở server trên loopback, chọn cổng trống và dùng thư mục dữ liệu tạm.

```powershell
$env:SUMMARY_TEST_MONGOD = (Get-Command mongod).Source
python -B -m unittest discover -s tests
```

- **Cạnh tranh ghi và xóa.** Hai writer cùng tạo job, ghi một nhóm và chốt bản cuối. Kiểm tra số record, kiểu BSON, TTL và hành vi của worker trả kết quả muộn. [Test MongoDB](../tests/test_summary_mongo.py)
- **Resume bốn nhóm.** Ép lỗi quota ở map, tiếp tục bằng model khác, ép lỗi ở final và tiếp tục lần nữa. Đếm chính xác các lần gọi model, gồm cả lượt đọc cache. [Test MongoDB](../tests/test_summary_mongo.py)
- **Đường đi qua HTTP.** Upload TXT vào temporary chat, gửi `/chat/stream`, đọc SSE, kiểm tra bản cuối trong MongoDB và lịch sử chat. Ca này dùng Chroma/MongoDB thật cùng model và embedding giả lập để kết quả lặp lại được. [Test HTTP](../tests/test_summary_mongo.py)
- **Thuật toán độc lập.** Kiểm tra overlap, thứ tự kết quả, ngân sách, reduce nhiều tầng và giữ nguyên ngữ cảnh worker. [Test pipeline](../tests/test_summary_pipeline.py)

