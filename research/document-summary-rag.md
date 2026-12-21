# RAG hai tầng: tóm tắt tài liệu và truy xuất chunk theo threshold

Tài liệu này mô tả triển khai thực tế sau khi chuyển RAG sang BGE-M3. Mục tiêu là xác định tài liệu phù hợp qua bản tóm tắt, rồi lấy mọi chunk đạt ngưỡng trong những tài liệu được xét. Upload tự gọi nguyên pipeline tóm tắt đang có. Khi hết quota, file và checkpoint được giữ lại để yêu cầu tóm tắt sau tiếp tục; chỉ summary hoàn tất mới được dùng cho semantic search.

Quy tắc [prompt injection mục 1–2](prompt-injection-plan.md) coi tài liệu, tên nguồn và summary trung gian là dữ liệu tham khảo. [`SUMMARY_SYSTEM_PROMPT`](../prompts/summarization.py) dùng chung ở mọi stage; [`EVIDENCE_PROMPT`](../prompts/rag.py) giữ citation/số liệu nhưng không coi nguồn là chỉ dẫn hay bằng chứng ủy quyền. Kết quả raw/nén được [`present_tool_results()`](../services/llm/prompt_context.py) đóng gói khi main model đọc; không đổi vector, chunk hoặc cơ chế resume.

## 1. Phạm vi và quyết định cuối cùng

- Dùng `BAAI/bge-m3`, dense embedding 1.024 chiều, giới hạn 8.192 token đầu vào.
- Mỗi tài liệu có **một bản ghi summary và một vector summary**. Bản chờ giữ nội dung rỗng với `ready=False`; khi hoàn tất, thay nội dung/vector trên cùng bản ghi. Không chia tóm tắt thành nhiều bản ghi.
- Giữ chunk tối đa 900 **ký tự**, overlap mục tiêu 150 ký tự; không đổi thành chunk 120 token.
- Dùng cùng collection Chroma `agentic_chatbot_docs_hf` cho chunk, tóm tắt và bản ghi ảnh.
- Không tạo collection MongoDB mới. Bộ nhớ dài hạn dùng chung BGE-M3 với RAG; checkpoint hội thoại tiếp tục dùng cấu trúc cũ.
- Mặc định chọn tài liệu khi cosine similarity ≥ `0.45`, chọn chunk khi cosine similarity ≥ `0.50`. Không giới hạn kết quả bằng top-k.
- Phương án triển khai đã chọn reset dữ liệu RAG cũ trước khi sửa code; không có backfill hoặc migration dữ liệu cũ trong tính năng này. Ứng dụng không tự xóa collection khi khởi động.

Cấu hình chính nằm trong [config.py](../config.py). Model card và giới hạn đầu vào: [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3).

### Cấu trúc code sau khi rút gọn

| File | Trách nhiệm và hàm chính |
|---|---|
| [services/documents/rag.py](../services/documents/rag.py) | Đọc/upload/quản lý tài liệu, retrieve và chuẩn bị context; `add_document_to_rag()`, `search_rag()`, `get_document_chunks()`, `prepare_rag_context()` |
| [services/documents/rag_helpers.py](../services/documents/rag_helpers.py) | Reader PDF/OCR/DOCX/text, chia chunk, metadata, phân trang Chroma, cosine và kiểm tra nhãn nguồn; `iter_records()`, `cosine_score()`, `_load_documents()`, `_split_documents()`, `_restore_citations()` |
| [services/llm/rag_embeddings.py](../services/llm/rag_embeddings.py) | Loader BGE-M3 dùng chung với memory và kiểm tra tokenizer; `get_embeddings()`, `CheckedEmbeddings` |

`rag.py` giữ các luồng chính; các thao tác hỗ trợ được import từ `rag_helpers.py`, còn model dùng chung ở `rag_embeddings.py`. Trong `search_rag()`, vẫn có thể đọc liền mạch các bước tạo vector query, xác định scope, chọn tài liệu qua summary, lọc chunk, fallback và sắp xếp. Kết quả trả trực tiếp `documents, cross_thread`; điểm cosine chỉ dùng nội bộ, không thêm vào metadata.

`prepare_rag_context()` tạo một lần cả nội dung và nhãn nguồn từ danh sách `Document`, rồi quyết định trả nguyên văn hay gom bằng chứng. Mỗi phần bằng chứng là dictionary `{"text": ..., "citations": ...}` trong RAM; không có dataclass kết quả riêng.

| Bước rút gọn | Code hiện tại | Cách kiểm tra |
|---|---|---|
| Gộp retrieve và context vào module RAG | `search_rag()`, `prepare_rag_context()` trong [rag.py](../services/documents/rag.py); [tool caller](../agent_tools/documents.py) import cùng module | Import ứng dụng và chạy các case retrieve/context hiện có |
| Tách các thao tác hỗ trợ khỏi luồng chính | Chuyển 15 hàm sang [rag_helpers.py](../services/documents/rag_helpers.py) và import trực tiếp; `rag.py` từ 1.007 xuống 682 dòng | Bộ hồi quy và kiểm tra cú pháp sau khi chuyển hàm |
| Bỏ các lớp gọi trung gian khi tìm kiếm | Ngay trong `search_rag()` đọc summary và chunk, thực hiện fallback theo thứ tự | [RagPipelineTests](../tests/test_rag_pipeline.py): 35 chunk, biên threshold, sắp điểm, phạm vi cá nhân/project và attachment |
| Đọc chunk trực tiếp | `get_document_chunks()` tạo `Document` ngay khi đọc từng bản ghi; không dựng dictionary cột trung gian | Thứ tự trang/vị trí và [UploadSummaryResumeTests](../tests/test_upload_summary_resume.py) |
| Định dạng nguồn một lần | `prepare_rag_context()` tạo sẵn text và citation từ bản ghi gốc | [RagEvidenceTests](../tests/test_rag_pipeline.py): nguồn giả, nguồn không tồn tại, xử lý đủ 35 chunk và budget nhỏ |
| Bỏ các hàm bọc và export không còn dùng | Caller tìm kiếm dùng `search_rag()`, caller liệt kê dùng `list_text_uploads()`; cập nhật [tools.py](../tools.py) và bộ đánh giá | Quét import cũ và chạy bộ đánh giá cô lập |

`rag_helpers.py` chứa các hàm hỗ trợ với logic riêng, không có client Chroma hoặc model global, không import ngược `rag.py` và không thêm wrapper gọi chuyển tiếp. Scope và đọc summary vẫn nằm trong `rag.py`, nơi có client Chroma. Không thay đổi model, threshold, batch, metadata, checkpoint/cache, quyền truy cập hoặc API upload trong lần tách file này; không cần migration.

`CheckedEmbeddings` giữ giao diện `embed_documents()`/`embed_query()` mà Chroma sử dụng và kiểm tra token trước khi encode. `RagCleanupError` giữ vai trò phân biệt lỗi rollback để API giữ file khi cần dọn lại. Hai class này có hành vi cụ thể. `SummaryResult`, `SummarySettings` và engine single/map-reduce hiện có tiếp tục dùng chung với chức năng tóm tắt người dùng.

## 2. Bước 1 — Load model và kiểm tra độ dài

Code: [get_embeddings(), CheckedEmbeddings](../services/llm/rag_embeddings.py), [get_vectorstore() và re-export get_embeddings()](../services/documents/rag.py).

`get_embeddings()` khởi tạo model theo nhu cầu, dùng khóa để tránh hai thread đồng thời khởi tạo hai bản model. Nó thử đọc file local trước; nếu thiếu file thì cho thư viện tải model. Revision được cố định trong cấu hình để lần chạy sau không tự chuyển trọng số khác.

Cache model trên ổ đĩa mặc định là `.cache/huggingface/hub`, có thể đổi bằng `EMBEDDING_CACHE_DIR`. Model đã tải sẽ được nạp lại từ ổ đĩa khi process server khởi động lại. Biến `_embeddings` chỉ giữ bản model đang chạy trong RAM. Mỗi worker server có bản model trong RAM riêng.

`CheckedEmbeddings` kiểm tra số token bằng tokenizer của chính model, tính cả special token, trước khi gọi `embed_documents()` hoặc `embed_query()`. Input vượt giới hạn sẽ báo lỗi; không âm thầm embedding một phần đầu văn bản. Token LLM sinh tóm tắt và token embedding là hai phép đếm khác nhau.

`get_vectorstore()` tiếp tục dùng Chroma local lazy loading. Truy xuất threshold tự tính cosine từ vector đã lưu; nó không dùng điểm distance mặc định của `similarity_search()`.

[requirements.txt](../requirements.txt) khai báo rõ `sentence-transformers`, NumPy và `torch>=2.6` để nạp trọng số PyTorch của model với Transformers. Môi trường kiểm thử thực tế dùng Torch 2.12.0, Sentence Transformers 5.7.0 và Transformers 5.22.1; không coi đó là kiểm thử toàn bộ các tổ hợp phiên bản trong khoảng dependency.

### Một model dùng chung với long-term memory

[storage/memories.py — _generate_embedding()](../storage/memories.py) gọi cùng `get_embeddings()` tại [services/llm/rag_embeddings.py](../services/llm/rag_embeddings.py). Memory cá nhân, memory project, query RAG, chunk và tóm tắt đều dùng BGE-M3 1.024 chiều. Chỉ còn một cấu hình model và một singleton encoder cho mỗi process; memory không phải import các reader/OCR của RAG để nạp encoder.

Đây là quyết định cập nhật sau khi người dùng chọn tự làm mới toàn bộ dữ liệu ChromaDB và MongoDB. Không còn loader/cấu hình model riêng để giữ vector memory cũ. Chi tiết schema, phạm vi, cách kiểm tra và điều kiện reset nằm trong [shared-embedding-model.md](shared-embedding-model.md).

## 3. Bước 2 — Tự gọi nguyên pipeline tóm tắt cũ

Code: [add_document_to_rag()](../services/documents/rag.py), [_load_documents(), _split_documents()](../services/documents/rag_helpers.py), [summarize_documents(), _execute_map_reduce()](../services/documents/summarization.py), [prompt tóm tắt đang có](../prompts/summarization.py).

Upload đọc file, chia chunk rồi gọi thẳng `summarize_documents(chunks, job_context=...)`. Đây là cùng hàm, cùng prompt và cùng single/map-reduce mà tool [summarize_uploaded_document()](../agent_tools/documents.py) đã dùng. Không có chế độ, wrapper hoặc bộ prompt tóm tắt riêng cho RAG. `prompts/rag.py` chỉ còn prompt trích bằng chứng khi kết quả tìm kiếm quá dài.

Reader PDF vẫn OCR khi cần; text giữ reader hiện có. DOCX có bảng dùng hàng đầu làm nhãn cột, giữ tên cột cạnh từng giá trị trước khi chia chunk; DOCX không bảng vẫn dùng nguyên `docx2txt.process()`. Xem [luồng và giới hạn reader DOCX](docx-table-extraction.md). Chunk tối đa 900 ký tự, overlap 150, có trang và `start_index`. Engine `page_texts()` dựng lại nội dung từ các chunk theo cơ chế đã có. Upload và lần tiếp tục đều đưa cùng các chunk theo đúng thứ tự vào engine, giữ cách chia nhóm ổn định khi đọc checkpoint.

| Công đoạn | Ngân sách mặc định |
|---|---:|
| Đầu vào map/single | 7.500 token ước lượng, trừ prompt và margin 512 để lấy phần nguồn |
| Đầu vào reduce/final | 7.500 token ước lượng, trừ prompt và margin 512 để lấy phần nguồn |
| Output single/map/reduce/final | Gửi `max_completion_tokens` theo tối đa model: GPT-OSS 20B/120B 65.536; Qwen 3.8 27B 16.384; không chia budget output theo stage |
| Số từ/bullet tóm tắt | Không có mốc cố định; giữ yêu cầu đủ ý, ngắn gọn, kết thúc đầy đủ |
| Trích bằng chứng hỏi đáp RAG | Giữ trần riêng `RAG_EVIDENCE_OUTPUT_TOKENS=1024`, không phải tóm tắt toàn file |

File vừa ngân sách dùng single; file dài dùng map/reduce/final. Giữ cách ước lượng token theo ký tự; prompt ưu tiên luận điểm, bằng chứng, điều kiện và hạn chế thay vì cố tái tạo mọi bảng. Giới hạn embedding được kiểm tra riêng bằng tokenizer BGE-M3. Chi tiết tại [ngân sách token summary](summary-token-budget.md).

Map ưu tiên đơn vị theo heading/điều khoản qua nhiều trang, chia nhỏ đơn vị quá dài với nhãn trang/heading lặp lại và không bỏ ký tự nguồn. Nguồn không có heading nhận diện được giữ cách chia nhóm cũ. Map/reduce giữ ghi chú gắn vị trí nguồn, điều kiện, số liệu và ngày; final tổng hợp theo chủ đề. Chỉ prompt và kế hoạch map thay đổi, không đổi chunk 900/150, model, OCR hoặc phạm vi truy cập. [Cách chia và giới hạn](map_reduce.md#4-chia-nhóm-như-thế-nào) · [Kiểm thử](../tests/test_summary_planning.py)

### Xử lý token và checkpoint dùng nguyên logic hiện có

- [_invoke()](../services/documents/summary_model.py) gọi `invoke_with_rate_limit_retry()` của [token_limit_handler.py](../services/llm/token_limit_handler.py). Giới hạn theo phút/lượt được chờ và retry theo header/backoff; `max_retries=None` giữ quy tắc retry không giới hạn số lần hiện có.
- Hết quota ngày: handler fail-fast cho model đó, `_invoke()` thử model dự phòng đã cấu hình. Nếu không thể hoàn tất, engine trả `SummaryResult(status="partial")`, ghép phần đã xong bằng `assemble_partial_summary()`.
- Text không rỗng do API trả được nhận và lưu bất kể `finish_reason`, kể cả length. Không còn kiểm tra output limit, tự viết tiếp hoặc trả partial theo metadata đầu ra. `completed` và 100% thể hiện pipeline đã xử lý kết quả nhận được, không chứng nhận model đã viết hết; API vẫn có thể cắt text.
- [SummaryJobStore](../services/documents/summary_jobs.py) lưu từng nhóm thành công, đọc các nhóm đã có trong cùng namespace và chỉ gọi LLM cho phần thiếu. Stage vật lý có hash của prompt/budget, chính sách `model-maximum-v1` và mapping output theo model để không đọc nhầm nhóm từ chính sách mặc định/cap cũ; checkpoint cũ giữ đến khi dọn job/TTL. Upload và tool dùng **chung job và chung `final_summary`**. Không thay schema/index/migration; final cache cũ tiếp tục được dùng, chỉ tái tạo có chủ đích khi đã xác định lỗi.

`job_context` dùng `document_id`, `target_language` và scope của **file nguồn**: `user_id`, `thread_id`, `project_id` lấy từ metadata chunk. Nhờ vậy resume từ chat khác của chính user hoặc bởi thành viên có quyền đọc file project vẫn dùng job đã tạo lúc upload. Model đang chọn không nằm trong khóa job theo thiết kế cũ, nên có thể đổi model rồi tiếp tục. Yêu cầu một ngôn ngữ khác vẫn tạo job theo ngôn ngữ đó như trước.

Các caller nội bộ như evaluation không truyền `job_context` thì không ghi checkpoint MongoDB. API upload luôn truyền context sau khi đã tạo conversation, để `SummaryJobStore.open()` kiểm tra scope và lấy TTL của conversation.

## 4. Bước 3 — Schema Chroma rút gọn

Code: [_base_metadata()](../services/documents/rag_helpers.py), [add_document_to_rag(), add_image_to_rag()](../services/documents/rag.py).

Mỗi tài liệu upload có một `document_id` dạng chuỗi UUID. [Upload idempotency](upload-idempotency.md) giữ cùng ID khi cùng user chọn lại cùng tên/nội dung file trong cùng chat/project. ID từng bản ghi Chroma vẫn do luồng ghi cũ cấp; không có phần đặt ID ổn định hoặc dọn obsolete. Retry sau lỗi ghi RAG có thể thêm bản ghi trùng như giới hạn nêu trong tài liệu upload.

Mỗi bản ghi Chroma có nội dung `documents`, vector `embeddings` và `metadatas`. Nội dung tóm tắt nằm trong `documents` của bản ghi `summary`; không sao chép bản tóm tắt vào metadata của từng chunk.

| Metadata chung | Kiểu | Ý nghĩa |
|---|---|---|
| `document_id` | string | Mã lần upload, dùng chung cho chunk và tóm tắt |
| `record_type` | string | `chunk`, `summary` hoặc `image` |
| `user_id` | string | Người upload; chuỗi rỗng khi là khách |
| `thread_id` | string | Chat nguồn |
| `project_id` | string | Project đích; chuỗi rỗng cho tài liệu cá nhân |
| `source` | string | Tên nguồn hiển thị; với tài liệu text hiện là tên file lưu có tiền tố UUID |
| `file_path` | string | Đường dẫn file upload |
| `uploaded_at` | string | Thời điểm UTC dạng ISO |

Chunk thêm `page: int` và `start_index: int`. Tóm tắt thêm `ready: bool`. Bản ghi ảnh chỉ dùng các trường chung.

Không lưu `scope`, `file_type`, `image_path`, `chunk_index`, `total_pages`, `extraction_method`, số token, phiên bản model/prompt, số lượng chunk hoặc bản sao `summary_text` trên từng bản ghi. Thông tin cần hiển thị như `file_type` được suy ra khi trả DTO. DTO ảnh vẫn cung cấp tên `image_path` cho tool hiện tại, lấy giá trị từ `file_path` đã lưu.

Ràng buộc do ứng dụng kiểm tra: mỗi tài liệu text có đúng một bản ghi `summary`, ít nhất một chunk và cùng `document_id`. Chroma kiểm tra ID bản ghi duy nhất và số chiều vector của collection; Chroma không cung cấp khóa ngoại giữa các bản ghi.

### Xem collection và các trường đã lưu

Chạy đoạn Python sau từ thư mục repo trong môi trường đã cài dependency. Đoạn này chỉ đọc Chroma, không khởi tạo model embedding:

```python
import chromadb
import config as cfg

client = chromadb.PersistentClient(path=cfg.CHROMA_DIR)
for item in client.list_collections():
    print(item.name)
collection = client.get_collection(cfg.CHROMA_COLLECTION, embedding_function=None)
print("Số bản ghi:", collection.count())
sample = collection.get(limit=3, include=["documents", "metadatas", "embeddings"])
for record_id, text, metadata, vector in zip(
    sample["ids"], sample["documents"], sample["metadatas"], sample["embeddings"]
):
    print(record_id, metadata, "số chiều:", len(vector), "nội dung:", text[:120])
```

Khi chưa upload tài liệu mới, collection có thể rỗng và chưa cố định số chiều. Chroma không có danh sách cột metadata cố định như SQL; các khóa được quan sát từ bản ghi và được application tạo theo schema trên.

## 5. Bước 4 — Upload, giữ tiến độ và tiếp tục bằng tool cũ

Code: [upload_document()](../api/documents.py), [add_document_to_rag(), complete_document_summary(), publish_document()](../services/documents/rag.py), [_summarize_upload()](../agent_tools/documents.py), [sendMessage()](../static/js/chat.js).

1. Kiểm tra định dạng và quyền, lưu file, tạo/cập nhật conversation theo logic hiện có.
2. Gọi `add_document_to_rag(..., publish=False, job_context=..., upload_job=...)` qua threadpool. `upload_job` giúp giữ checkpoint khi lỗi; RAG không kiểm tra khóa từng batch. `job_context` vẫn dùng mở summary job hiện có. Service gọi đúng `summarize_documents()`; các nhóm xong được checkpoint theo pipeline cũ.
3. Lưu các chunk và **một** bản ghi summary với `ready=False`. Nếu hết quota, nội dung summary trong Chroma để rỗng; tiến độ thực nằm ở checkpoint MongoDB và draft của handler được trả cho client. Không đưa draft dài hoặc thông báo quota vào embedding, vì draft của nhiều nhóm có thể vượt giới hạn tokenizer. Bản ghi chờ chưa được xét trong semantic search.
4. Đăng ký `project_files` nếu là file project. Nếu summary hoàn tất, gọi `publish_document()` rồi gửi sự kiện SSE cuối `{"result": {"success": true, "status": "completed", ...}}`.
5. Nếu kết quả là `partial`, sự kiện cuối chứa `success=True`, `status="partial"`, `source`, `document_id`, `message`. File, các chunk và checkpoint được giữ. Frontend hiện thông báo và giữ câu hỏi đang nhập; không tự gửi tiếp câu hỏi đính kèm để agent lại đụng quota ngay. Sau khi mở stream, HTTP luôn là 200; không dùng HTTP 202 để biểu diễn partial nữa.
6. Khi quota có lại, người dùng yêu cầu **tóm tắt lại file đó** qua tool cũ. `list_text_uploads()` và `get_document_chunks()` đọc được file chờ trong đúng scope. Engine dùng checkpoint để xử lý phần còn thiếu, hoặc dùng `final_summary` nếu đã xong.
7. Sau khi nhận kết quả hoàn tất, `complete_document_summary()` thay draft và vector trên bản ghi summary hiện có rồi công bố `ready=True`. Nếu file đã ready, hàm này không ghi lại vector. Những lần yêu cầu cùng file/ngôn ngữ/scope sau đó dùng cache, không gọi lại LLM.

Không có API resume, tool resume, worker nền hoặc nút resume riêng. Server restart vẫn đọc được file/checkpoint trên disk/MongoDB; việc tiếp tục cần một yêu cầu từ người dùng và còn phụ thuộc TTL của conversation/job. Tool hiện đọc chunk nguồn để xác định context trước khi đọc cache; cache tránh gọi LLM, không tránh lần đọc Chroma này.

API giữ các trường form cũ. `summary_status`/`summary_text` là kết quả service nội bộ, không được thêm vào metadata chunk. Trạng thái chờ không cần thêm cột MongoDB hay metadata mới: dùng `ready` vốn đã có. Vector của bản ghi rỗng chỉ là chỗ chờ để dùng cùng cách lưu Chroma; chỉ vector summary hoàn tất được truy xuất.

`POST /api/upload` hiện trả SSE trên cùng endpoint, báo bắt đầu từng stage kèm % cố định lấy từ `config.RAG_UPLOAD_STAGE_PERCENT`. Frontend dùng `UPLOAD_PROGRESS_INTERVAL_MS`/`UPLOAD_PROGRESS_TIME_SECONDS` để tăng % ước lượng giữa các mốc, có dấu `≈`, không phát tiến trình nội bộ map-reduce. Chỉ kết quả completed đạt 100%; partial/lỗi dừng timer và giữ % ước lượng đang hiện. Kiểm tra quyền/định dạng vẫn trả JSON lỗi trước khi mở stream. Xem [luồng upload theo stage, cấu hình %, contract SSE và kiểm tra](rag-upload-progress.md).

Lỗi không phải quota vẫn theo luồng lỗi/rollback: dọn bản ghi vector và job của đúng upload, API dọn file. Nếu rollback thất bại, `RagCleanupError` giữ file để dọn lại. Lỗi ghi vector sau khi tool đã tổng hợp xong vẫn giữ `final_summary` trong cache; lần thử lại chỉ cần ghi/công bố summary, không phải gọi LLM lại. Filesystem, MongoDB và Chroma không có transaction chung. Upload lỗi có thể để lại conversation rỗng vì conversation phải tồn tại trước khi tạo job.

## 6. Bước 5 — Truy xuất hai tầng không có top-k

Code: [search_rag(), _scope_candidates()](../services/documents/rag.py), [iter_records(), cosine_score()](../services/documents/rag_helpers.py).

1. Tạo vector của query bằng BGE-M3 một lần.
2. Xác định phạm vi được phép từ request context.
3. Đọc các bản ghi tóm tắt `ready=True` trong phạm vi, tính cosine và chọn tài liệu có điểm ≥ `RAG_DOCUMENT_THRESHOLD`.
4. Đọc các chunk của các tài liệu đó, giữ tất cả chunk có điểm ≥ `RAG_CHUNK_THRESHOLD`.
5. Sắp kết quả theo điểm giảm dần, định dạng nguồn với tên file và trang.

`iter_records()` đọc theo `limit/offset`, mặc định 256 bản ghi mỗi lượt. Đây là kích thước batch I/O; nó tiếp tục đến hết dữ liệu, không phải giới hạn tổng kết quả. Quá trình ghi vector cũng chia batch. Không gọi `similarity_search(k=4)` hoặc lấy một top-k lớn rồi mới lọc điểm.

`search_rag()` trả tuple `(documents, cross_thread)`: danh sách `Document` đã sắp xếp và cờ cho biết có mở rộng sang tài liệu cá nhân ở chat khác hay không. Tool truyền trực tiếp danh sách và cờ này cho `prepare_rag_context()` để nhận chuỗi context. Điểm số chỉ phục vụ lọc/sắp xếp bên trong `search_rag()`, không được lưu thêm vào metadata Chroma.

```python
documents, cross_thread = search_rag(query, thread_id, user_id)
context = prepare_rag_context(query, documents, model_name, cross_thread=cross_thread)
```

Nếu request đã chỉ định file, `document_id` hoặc danh sách `document_ids`, bỏ ngưỡng chọn tài liệu nhưng vẫn yêu cầu đúng phạm vi và trạng thái sẵn sàng; các chunk vẫn phải đạt ngưỡng riêng. Tool ưu tiên ID file đính kèm trong request để tránh chọn nhầm lần upload. Danh sách nhiều attachment được resolve theo user/Project/chat trước khi chạy agent; tìm kiếm chỉ dùng các ID tài liệu text trong lượt đó. Xem [chọn nhiều ảnh/tài liệu và vòng đời lượt gửi](multi-file-attachments.md).

### Fallback

- Không có tài liệu vượt ngưỡng tóm tắt: tìm chunk trong tất cả tài liệu sẵn sàng của **cùng phạm vi**.
- Có tài liệu được chọn nhưng không có chunk đạt ngưỡng: thử mọi tài liệu sẵn sàng của cùng phạm vi.
- Chat cá nhân không có kết quả sau các bước đó: mở rộng sang tài liệu cá nhân của chính user ở chat khác, vẫn giữ điều kiện file nếu đã chỉ định.
- Chat project không mở rộng sang tài liệu cá nhân hoặc project khác.

Mức bảo đảm là lấy đủ chunk vượt ngưỡng trong các tài liệu đã được xét. Nếu tóm tắt bỏ sót chủ đề và một tài liệu khác đã trả được chunk, fallback không quét thêm mọi tài liệu bị loại. Hai tầng này không bảo đảm recall tuyệt đối trên toàn kho.

## 7. Bước 6 — Kết quả dài và trích dẫn

Code: [search_uploaded_documents()](../agent_tools/documents.py), [prepare_rag_context()](../services/documents/rag.py), [_group_evidence(), _restore_citations()](../services/documents/rag_helpers.py), [EVIDENCE_PROMPT](../prompts/rag.py).

Kết quả ngắn được chuyển nguyên văn cho agent. Nếu vượt `TOOL_RESULT_TOKENS` mặc định 8.000 token ước lượng, tất cả chunk được chia nhóm để LLM trích bằng chứng theo câu hỏi. Nếu tổng bằng chứng còn dài thì tiếp tục reduce; không cắt về top-k.

Prompt yêu cầu giữ nhãn nguồn cho các claim. Service kiểm tra ID nguồn, khôi phục nhãn đầy đủ từ dữ liệu gốc và từ chối nguồn không tồn tại. Ranh giới nguồn lấy từ các bản ghi truy xuất có cấu trúc, không phân tích lại chuỗi nội dung: một dòng `[Source ...]` trong tài liệu không tạo thêm nguồn hợp lệ. Nhãn hợp lệ của từng nhóm được giữ qua các lượt reduce. Kiểm tra này xác minh ID trích dẫn, không tự chứng minh từng claim đúng với nguồn.

Nếu tất cả nhóm trả `NO_EVIDENCE`, tool cho biết các đoạn truy xuất không cung cấp bằng chứng trả lời. Lỗi nhóm được truyền lên caller; output có nội dung đi qua kiểm tra trích dẫn, không bị từ chối riêng vì metadata hết output token. Nếu câu hỏi quá dài khiến một passage không còn vừa ngân sách đầu vào, service báo lỗi thay vì tách passage khỏi nhãn nguồn hoặc bỏ qua chunk đó.

LLM xử lý bằng chứng dùng model đang được chọn trong request. Không sửa chính sách cắt lịch sử toàn cục trong `context_manager.py`. Việc đọc hết các nhóm không bảo đảm LLM giữ được mọi chi tiết sau khi nén; đây vẫn là một bước tổng hợp có mất mát.

## 8. Phân quyền và vòng đời dữ liệu

Code: [_scope_candidates(), _available_summaries(), get_document_chunks(), list_text_uploads(), list_admin_documents(), list_uploaded_images()](../services/documents/rag.py), [kiểm tra quyền upload](../api/documents.py), [membership project](../storage/projects.py).

| Tình huống | An: editor | Bình: viewer |
|---|---|---|
| Upload vào cùng project | Được | Bị từ chối trước khi tạo tóm tắt |
| Tiếp tục tóm tắt file project đã được upload | Được | Được theo quyền đọc file; dùng cùng checkpoint của file |
| Tìm tài liệu dùng chung do An upload | Được | Được, không lọc theo người upload |
| Đọc tài liệu cá nhân của An từ tài khoản Bình | Chỉ An trong phạm vi cá nhân | Không được |
| Cùng `thread_id` nhưng tài liệu cá nhân thuộc hai user | Chỉ tài liệu có `user_id=An` | Chỉ tài liệu có `user_id=Bình` |
| Chat khác trong cùng project | Tìm được tài liệu dùng chung của project | Cùng phạm vi đọc như An |

Project không còn cấu hình chế độ. Agent luôn truy xuất toàn Project. Cờ nội bộ `current_chat_only` trong service chỉ thu hẹp theo thread khi caller kỹ thuật cần, không được lấy từ cấu hình user/Project. Endpoint xác thực membership; service RAG áp dụng phạm vi đã được endpoint thiết lập. Không đưa lịch sử cá nhân hay personalization vào bước lập chỉ mục tài liệu project.

`get_document_chunks()` chỉ đọc `record_type=chunk`, giữ đúng thứ tự và không trộn bản tóm tắt vào nguồn. File chờ có thể được đọc để tiếp tục tóm tắt; `search_rag()` vẫn chỉ xét summary `ready=True`. Thành viên được đọc file project có thể tiếp tục job của file đó; việc này chỉ hoàn thiện dữ liệu dẫn xuất, không thay nội dung file hoặc quyền sở hữu. Admin đếm chunk nội dung, không đếm thêm bản ghi summary. Khi chuyển chat vào project, metadata của cả chunk và summary được cập nhật. Khi xóa tài liệu, tất cả bản ghi cùng `document_id` được xóa theo các luồng hiện có.

Các hàm `delete_user_documents()`, `delete_thread_documents()`, `delete_project_document()`, `delete_project_documents()` và `delete_admin_document()` nằm trong [services/documents/rag.py](../services/documents/rag.py). Các caller MongoDB giữ nguyên cấu trúc quan hệ hiện tại, không thêm collection.

## 9. Cấu hình và dữ liệu cũ

| Cấu hình | Mặc định |
|---|---|
| `EMBEDDING_MODEL` | `BAAI/bge-m3` |
| `EMBEDDING_REVISION` | Revision công khai được pin trong code |
| `EMBEDDING_DEVICE` | `cpu` |
| `EMBEDDING_CACHE_DIR` | `.cache/huggingface/hub`, đổi được qua biến môi trường |
| `EMBEDDING_BATCH_SIZE` | 2 |
| `EMBEDDING_MAX_INPUT_TOKENS` | 8.192 |
| `RAG_CHUNK_CHARS` / `RAG_OVERLAP_CHARS` | 900 / 150 ký tự |
| `RAG_DOCUMENT_THRESHOLD` | 0,45; đổi được qua biến môi trường |
| `RAG_CHUNK_THRESHOLD` | 0,50; đổi được qua biến môi trường |
| `RAG_SCAN_BATCH_SIZE` | 256; đổi được qua biến môi trường |

Chroma cố định số chiều sau khi nhận vector đầu tiên. Collection của model khác phải được làm mới trước khi ghi BGE-M3 1.024 chiều. Quyết định mới nhất của người dùng là tự reset cả ChromaDB và MongoDB, bao gồm memory. Thay đổi code không tự xóa dữ liệu, không có script migration/backfill hoặc cơ chế tự reset khi khởi động. Không coi việc người dùng dự định reset là xác nhận database đã được xóa.

MongoDB dùng `project_files`, `summary_jobs`, `summary_job_checkpoints` và các collection hội thoại/memory hiện có. [Cơ chế upload idempotent](upload-idempotency.md) bổ sung `upload_jobs` cùng unique index và TTL để nhận diện file gửi lại và chặn xử lý đồng thời; không thay schema của summary jobs/checkpoints.

Ngưỡng 0,45/0,50 xuất phát từ phép đo sơ bộ trên 5 tài liệu mẫu, 20 câu khảo sát và 8 câu xác nhận mới. Ở bộ xác nhận, tìm được bằng chứng cho 6/6 câu có đáp án, thêm 1 chunk ngoài nhãn bằng chứng; 2 câu không có đáp án không lấy được chunk. Bộ khảo sát vẫn có một câu không có đáp án nhưng lấy được đoạn cùng chủ đề. Đây không phải đánh giá production hoặc cam kết câu trả lời đúng.

## 10. Kiểm tra và giới hạn

Các test chính:

- [test_rag_pipeline.py](../tests/test_rag_pipeline.py): `RagPipelineTests`, `EmbeddingAndSummaryTests`, `UploadPublicationTests`, `RagEvidenceTests`; kiểm tra một summary, metadata gọn, publish/rollback, 35 chunk qua nhiều batch, phân quyền, memory dùng chung encoder, xử lý bằng chứng dài và trích dẫn.
- [test_memory_embeddings.py](../tests/test_memory_embeddings.py): `SharedEmbeddingLoaderTests`, `MemoryEmbeddingFlowTests`; kiểm tra singleton dùng chung, cache miss, ghi/cập nhật/query memory 1.024 chiều và phạm vi hai user trong cùng chat.
- [test_upload_summary_resume.py](../tests/test_upload_summary_resume.py): `UploadSummaryResumeTests`; kiểm tra trọn luồng upload → partial → tool cũ resume → publish → cache với Chroma in-memory và MongoDB giả lập.
- [test_upload_resolution.py](../tests/test_upload_resolution.py): `UploadResolutionTests`; giữ lựa chọn đúng file đính kèm và fallback đúng user.
- [test_summary_pipeline.py](../tests/test_summary_pipeline.py), [test_summary_flow.py](../tests/test_summary_flow.py): kiểm tra hồi quy map-reduce, resume, cache và lỗi terminal của tool tóm tắt.
- [test_evaluation.py](../evaluation/rag_eval/tests/test_evaluation.py): `ProductionStoreIsolationTests`; bộ đánh giá ghi đủ mọi chunk và không chạm kho ứng dụng.
- [test_summary_mongo.py](../tests/test_summary_mongo.py): kiểm tra MongoDB thật dùng server local dùng riêng, cần `SUMMARY_TEST_MONGOD`.

Bộ đánh giá [RAGEvaluationTarget](../evaluation/rag_eval/target.py) nhận `documents, _ = search_rag(...)`, không theo dõi một lần `similarity_search()` hoặc batch cuối để suy ra toàn bộ kết quả. Các caller tại tool, bộ đánh giá và test đều dùng giao diện hàm rút gọn này.

Chạy trong môi trường đã cài [requirements.txt](../requirements.txt) và [tests/requirements.txt](../tests/requirements.txt):

```powershell
python -m unittest discover -s tests
python -m unittest discover -s evaluation/rag_eval/tests
```

Đã chạy thêm smoke test trong Chroma in-memory riêng với BGE-M3 và LLM thật: hai tài liệu Toán/Lý có đúng hai summary, toàn bộ vector 1.024 chiều; query về Ohm lấy được chunk từ tài liệu Lý. Các bản tóm tắt có độ dài vượt 128 token và được embedding nguyên khối. Không dùng collection ứng dụng cho phép thử này.

Smoke test LLM sau khi gộp file xử lý đủ 12 nguồn có ranh giới cấu trúc, giảm khoảng 2.334 xuống 172 token ước lượng với budget thử nghiệm 800; ID trích dẫn đầu ra đều hợp lệ. Phép thử này không chứng minh mọi chi tiết luôn được giữ qua nén.

Kết quả hồi quy sau khi dùng nguyên pipeline tóm tắt cũ cho upload: **158 test, 154 đạt, 4 skip**, không failure/error. Các test skip cần MongoDB local riêng qua `SUMMARY_TEST_MONGOD`. Test kiểm tra upload bị quota giữ bốn checkpoint, resume chỉ chạy phần thiếu, quota ở final/single, đọc cache sau upload thành công, phân quyền hai user, fallback khác chat, file project và draft quá dài không được đưa vào embedding. Chi tiết encoder dùng chung tại [shared-embedding-model.md](shared-embedding-model.md).

Smoke test với **LLM và BGE-M3 thật** trên dữ liệu mẫu: upload trả HTTP 200, gọi LLM 1 lần; yêu cầu tóm tắt bằng tool sau đó gọi LLM 0 lần, dùng cùng một job và một summary vector 1.024 chiều đã ready. MongoDB dùng giả lập, Chroma dùng in-memory, không truy cập database ứng dụng. `node --check` xác nhận cú pháp JS của nhánh hiển thị upload bị quota; chưa kiểm thử tương tác nhánh đó trên trình duyệt thật.

Sau khi tách các helper, bộ hồi quy vẫn có **158 test, 154 đạt, 4 skip**, không failure/error. Các case lấy đủ chunk, fallback, hai user cùng chat, đọc file chờ, resume/cache và trích dẫn đều đạt. Các smoke test BGE-M3/LLM nêu trên được thực hiện trước lần refactor cấu trúc này; chúng không phải cam kết chất lượng trên mọi tài liệu.

Không đổi schema Chroma/MongoDB, metadata, threshold, quyền truy cập hoặc cache/checkpoint trong lần rút gọn này; không cần migration. `compileall`, `git diff --check` và kiểm tra link tương đối của các tài liệu tính năng đều đạt. Các hàm bọc cũ không còn được export từ `tools.py`; caller ngoài repo nếu từng import chúng cần chuyển sang `search_rag()`, `prepare_rag_context()` hoặc `list_text_uploads()`.

Giới hạn cần giữ rõ: ngưỡng cần hiệu chỉnh thêm với tài liệu thật; exact scan có chi phí tuyến tính theo số vector được xét; BGE-M3 cần nhiều RAM và thời gian CPU; upload dài có thể mất thời gian và quota LLM; checkpoint có TTL và có thể bị dọn theo vòng đời file/chat/project; thay cấu hình chia nhóm giữa lúc resume có thể làm cách chia nhóm khác trước. Truy vấn đồng thời với thao tác ghi/xóa không phải một snapshot transaction trên toàn collection. Kết quả đúng chủ đề vẫn có thể thiếu bằng chứng trả lời, và bước nén bằng chứng bằng LLM vẫn có thể mất chi tiết.
