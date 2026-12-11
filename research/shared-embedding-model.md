# BGE-M3 dùng chung cho RAG và long-term memory

## Mục đích và phạm vi

RAG và toàn bộ long-term memory dùng duy nhất `BAAI/bge-m3`: dense vector 1.024 chiều, đầu vào tối đa 8.192 token theo tokenizer embedding, có kiểm tra trước khi encode. Người dùng đã yêu cầu bỏ model memory riêng và sẽ tự xóa ChromaDB cùng MongoDB để làm mới dữ liệu. Việc sửa code không thực hiện thao tác xóa database hoặc cache model trên máy.

Phạm vi này cập nhật quyết định giữ encoder riêng cho memory ở lần triển khai RAG trước. Không còn cấu hình model memory riêng, loader riêng hoặc fallback sang model khác. Prompt tóm tắt và thuật toán truy xuất tài liệu hai tầng tiếp tục như mô tả trong [document-summary-rag.md](document-summary-rag.md).

Các luồng RAG nằm ở [services/documents/rag.py](../services/documents/rag.py), reader và helper ở [services/documents/rag_helpers.py](../services/documents/rag_helpers.py), còn loader dùng chung ở [services/llm/rag_embeddings.py](../services/llm/rag_embeddings.py). Việc tách helper không thay đổi encoder hoặc cách memory sử dụng model.

## Các bước triển khai và link code

| Bước | Trước → sau | Lý do và cách kiểm tra |
|---|---|---|
| 1. Cấu hình | [config.py](../config.py): hai model → chỉ `EMBEDDING_MODEL=BAAI/bge-m3` cùng revision, device, cache, batch size và giới hạn token chung | Tránh hai không gian vector. Kiểm tra kwargs khởi tạo trong `SharedEmbeddingLoaderTests` |
| 2. Loader | [services/llm/rag_embeddings.py](../services/llm/rag_embeddings.py): thay loader riêng của memory bằng `get_embeddings()`, chuyển loader BGE-M3 từ RAG về đây | Cùng một `_embeddings` và `_model_lock` cho mỗi process; kiểm tra một lần khởi tạo khi memory gọi trước và khi 16 caller đồng thời gọi |
| 3. RAG | [services/documents/rag.py](../services/documents/rag.py): bỏ singleton model tại module RAG, import/re-export `get_embeddings()` dùng chung; `get_vectorstore()` dùng encoder đó | Giữ giao diện `rag.get_embeddings()` cho caller và bộ đánh giá; chạy test ingestion, threshold và upload |
| 4. Memory | [storage/memories.py](../storage/memories.py): `_generate_embedding()` gọi `services.llm.rag_embeddings.get_embeddings()` | Memory không cần import reader/OCR hoặc khởi tạo Chroma để tạo vector. Kiểm tra lưu, sửa và tìm memory 1.024 chiều |
| 5. Tài liệu và hồi quy | Cập nhật [README.md](../README.md), [tài liệu RAG](document-summary-rag.md), [test_rag_pipeline.py](../tests/test_rag_pipeline.py); thêm [test_memory_embeddings.py](../tests/test_memory_embeddings.py) | Bỏ kỳ vọng vector memory theo model trước; kiểm tra link tương đối, cú pháp và toàn bộ test |

## Load model, token và cache

`get_embeddings()` khởi tạo `HuggingFaceEmbeddings` theo nhu cầu, dùng `EMBEDDING_MODEL`, `EMBEDDING_REVISION`, `EMBEDDING_DEVICE`, `EMBEDDING_CACHE_DIR` và `EMBEDDING_BATCH_SIZE` từ [config.py](../config.py). Nó thử cache local trước; nếu thiếu trọng số thì tải đúng model và revision đang cấu hình. Không có bước thử một model embedding khác.

Vector được normalize qua `normalize_embeddings=True`. `CheckedEmbeddings.validate()` đếm token bằng tokenizer thực, bao gồm special token, rồi so với giá trị nhỏ hơn giữa cấu hình 8.192 và `model.max_seq_length`. Cả query, memory, chunk và summary đều dùng lớp kiểm tra này; không âm thầm cắt phần cuối input.

Cache trên ổ đĩa mặc định `.cache/huggingface/hub` tồn tại qua lần khởi động lại server. RAM giữ một encoder cho mỗi process. Nếu chạy nhiều worker, mỗi worker vẫn có một model trong RAM riêng. Query memory lần đầu có thể tốn thời gian nạp BGE-M3; những lần sau dùng lại cùng instance với RAG. Việc xóa database không tự xóa model cache.

## Luồng nghiệp vụ memory

Code chính: [save_memory_entry(), update_memory_by_id(), get_user_memories(), _generate_embedding(), _cosine_similarity()](../storage/memories.py).

1. **Lưu:** xác định scope cá nhân/project, kiểm tra chat tạm thời, trim nội dung, tạo vector BGE-M3 rồi ghi `long_term_memory`.
2. **Cập nhật:** lọc đúng scope, `_id`, `is_deleted=False` và `version`; tạo lại embedding từ nội dung mới, tăng version nếu bản ghi khớp.
3. **Tìm:** lấy các memory đang hoạt động trong scope, tạo vector query bằng encoder chung, tính cosine với vector đã lưu. Memory thiếu embedding vẫn được thử tạo lại theo hành vi hiện có.
4. **Fallback:** giữ nguyên quy tắc đọc toàn bộ memory trong scope nếu không có semantic match và `allow_full_fallback=True`; query rỗng là yêu cầu đọc đầy đủ theo cơ chế hiện có.

`MEMORY_SIMILARITY_THRESHOLD=0.38` và `MEMORY_TOP_K=5` giữ nguyên. Đây là cơ chế riêng của memory; không thay bằng ngưỡng 0,45/0,50 hoặc cơ chế không top-k của RAG. Đổi model có thể làm phân phối cosine thay đổi; chưa hiệu chỉnh lại ngưỡng memory bằng tập đánh giá thực tế trong thay đổi này.

Hành vi lỗi vẫn giữ: `_generate_embedding()` log cảnh báo và trả `[]` nếu encoding thất bại. Vì vậy một memory có thể được lưu với embedding rỗng và được thử tạo lại khi query. Input quá dài bị từ chối encode, không được encode phần đầu. Việc không có vector khác với việc có một vector hợp lệ 1.024 chiều.

## Database, khóa và xử lý dữ liệu cũ

Không thêm collection, trường model hoặc vector index. MongoDB vẫn là nơi lưu memory; Chroma vẫn chỉ chứa bản ghi tài liệu/ảnh của RAG.

| Thành phần | Kiểu / ràng buộc | Sau thay đổi |
|---|---|---|
| `long_term_memory._id` | BSON ObjectId, khóa chính MongoDB | Giữ nguyên |
| `embedding` | Array các số thực; encoding thành công trả 1.024 phần tử, lỗi có thể trả `[]` | Dùng BGE-M3 cho cả dữ liệu ghi và query |
| `memory` | String | Nội dung nguồn của embedding |
| `user_id` | ObjectId đối với memory cá nhân | Phạm vi cá nhân giữ nguyên |
| `project_id` | ObjectId đối với memory project | Phạm vi chia sẻ giữ nguyên |
| `created_by`, `updated_by` | ObjectId nếu được ghi cho thao tác project | Giữ nguyên |
| `thread_id` | String nếu có chat nguồn | Không dùng thay cho scope sở hữu |
| `version` | Integer, bắt đầu 1; điều kiện cập nhật/xóa mềm | Giữ nguyên optimistic concurrency |
| `is_deleted`, `created_at`, `updated_at`, `deleted_at` | Boolean và datetime/nullable | Giữ nguyên |

Các index hiện có được tạo bởi [storage/mongo_client.py — ensure_indexes()](../storage/mongo_client.py): index theo user/project kết hợp trạng thái và thời gian, index thread, cùng text index. Không đổi index hoặc thêm MongoDB schema validator ép độ dài mảng trong thay đổi này. MongoDB không có khóa ngoại bắt buộc giữa memory và user/project; ứng dụng xử lý scope/quyền.

**Xử lý dữ liệu cũ:** người dùng chọn tự reset cả hai database. Không có migration, backfill hoặc lệnh xóa tự động trong code mới. Vector không rỗng của model trước không được tự chuyển sang BGE-M3; không dùng lẫn chúng với vector mới. `_cosine_similarity()` vẫn trả 0 khi số chiều không khớp theo cơ chế phòng lỗi hiện có. Không coi đây là hỗ trợ migration hoặc giữ dữ liệu cũ.

## Phân quyền: hai user trong cùng chat

Scope được dựng bởi [_memory_scope_filter()](../storage/memories.py). Quyền project tiếp tục đi qua [storage/projects.py — create_project_memory(), search_project_memory_entries()](../storage/projects.py) và caller đã xác thực; đổi encoder không cấp thêm quyền đọc/ghi.

| Tình huống | An | Bình |
|---|---|---|
| An và Bình dùng cùng `thread_id`, mỗi người lưu memory cá nhân | Chỉ tìm memory cá nhân có `user_id=An` | Chỉ tìm memory cá nhân có `user_id=Bình` |
| An là editor, Bình là viewer trong cùng project | Có thể ghi fact chung theo quyền hiện có | Có thể đọc fact chung qua luồng đã xác thực; không được ghi như editor |
| Tìm memory project do An tạo | Dùng `project_id` | Dùng cùng `project_id`, không lọc theo người tạo |
| Memory cá nhân của An trong chat thuộc project | Không tự chia sẻ chỉ vì chung chat | Không xuất hiện trong scope cá nhân của Bình hoặc scope project |

Việc chung encoder chỉ là chung trọng số model. Vector được tạo độc lập cho từng input; bộ lọc MongoDB quyết định dữ liệu mà caller được đọc.

## Kiểm tra

- [SharedEmbeddingLoaderTests](../tests/test_memory_embeddings.py): memory gọi trước rồi RAG dùng lại encoder; khởi tạo đồng thời; cache miss vẫn nạp đúng BGE-M3 và revision.
- [MemoryEmbeddingFlowTests](../tests/test_memory_embeddings.py): dùng MongoDB giả lập `mongomock` và encoder giả để kiểm tra ghi/query hai user cùng chat, cập nhật vector và version, project/personal scope và từ chối input quá dài.
- [EmbeddingAndSummaryTests](../tests/test_rag_pipeline.py): memory và RAG dùng cùng backend; kiểm tra tokenizer và hồi quy tóm tắt.
- [tests/test_summary_mongo.py](../tests/test_summary_mongo.py): test MongoDB local thật cần `SUMMARY_TEST_MONGOD`; không dùng MongoDB ứng dụng để kiểm thử.

Chạy sau khi cài [requirements.txt](../requirements.txt) và [tests/requirements.txt](../tests/requirements.txt):

```powershell
python -m unittest tests.test_memory_embeddings tests.test_rag_pipeline
python -m unittest discover -s tests
python -m unittest discover -s evaluation/rag_eval/tests
```

Kết quả chạy thực tế:

- Sau khi dùng nguyên pipeline tóm tắt cũ cho upload, toàn bộ test ứng dụng và bộ đánh giá: **158 test, 154 đạt, 4 skip**, không failure/error. Bốn test skip cần MongoDB local riêng qua `SUMMARY_TEST_MONGOD`; kiểm thử đồng thời/checkpoint trên server MongoDB thật chưa được chạy. Giao diện hiện tại và cách xử lý token được ghi tại [document-summary-rag.md](document-summary-rag.md).
- Smoke test **BGE-M3 thật từ cache, offline**: memory và RAG cùng một instance, vector 1.024 chiều; query diễn đạt lại bằng tiếng Việt tìm đúng memory với cosine khoảng **0,6426**, user khác trong cùng chat không bị lẫn kết quả. Chroma in-memory dùng cùng encoder truy xuất đúng chunk mẫu. MongoDB trong smoke test là `mongomock`; không truy cập database ứng dụng.
- Kiểm tra cú pháp các file Python đã thay đổi, `git diff --check` và link Markdown tương đối của hai tài liệu tính năng đều đạt. Quét source Python không còn tên/config/loader của model embedding trước.

Smoke test nhỏ không phải bộ đánh giá chất lượng memory thực tế. Ngưỡng 0,38 và fallback đầy đủ vẫn cần được đánh giá trên dữ liệu sử dụng thật; không coi bộ test MongoDB giả lập là kiểm thử đồng thời trên server MongoDB thật.
