# Ngân sách token cho pipeline tóm tắt

> Cập nhật retry 31/12/2026: summary gọi model trực tiếp; SDK retry tối đa hai lần
> cho mỗi lời gọi, không còn vòng `max_retries=None`. 429 quota có thể được SDK
> thử lại; khi SDK trả lỗi tài khoản thì không fallback. Xem
> [retry hiện tại](openai-migration.md#retry-sdk-và-xử-lý-lỗi).

> Cập nhật 30/12/2026: Tóm tắt hiện dùng OpenAI với trần output 128.000 cho ba model; RAG giữ cap 1.024. `_build_summary_llm` dùng client chung; fallback chỉ hạ model và dừng lỗi tài khoản/credit. Chữ ký checkpoint thêm provider/model. Các cấu hình và phép đo Groq phía dưới là lịch sử, không dùng để suy ra quota hoặc chất lượng OpenAI.
> Xem [cấu hình và luồng hiện hành](openai-migration.md).

## Mục đích

Tóm tắt tài liệu theo ngân sách đầu vào, không chia ngân sách output riêng theo single/map/reduce/final hoặc ép số từ/bullet. Theo bổ sung được duyệt ngày 18/12/2026, summary gửi `max_completion_tokens` bằng mức tối đa model được hỗ trợ, để tránh mặc định API đã thực tế cắt ở 2.048 token. Đây vẫn là trần hữu hạn của API, không phải output vô hạn. Ứng dụng nhận text không rỗng API trả về, không kiểm tra `length`, không tự viết tiếp và không từ chối text theo `finish_reason`. Trạng thái `completed` nghĩa là pipeline đã nhận và lưu kết quả, không xác nhận model đã viết đủ nội dung.

## Cấu hình thực tế

Các giá trị trong [config.py](../config.py):

| Cấu hình | Giá trị | Ý nghĩa |
|---|---:|---|
| `DEFAULT_INPUT_TOKEN_BUDGET` | 7.500 | Ngân sách đầu vào ước lượng cho single/map, gồm hướng dẫn, nguồn và biên an toàn |
| `REDUCE_INPUT_TOKEN_BUDGET` | 7.500 | Ngân sách đầu vào tương tự cho reduce/final |
| `SUMMARY_MODEL_MAX_COMPLETION_TOKENS` | GPT-OSS 20B/120B: 65.536; Qwen 3.8 27B: 16.384 | Gửi `max_completion_tokens` theo model cho mọi stage; không ép model dùng hết mức này |
| `RAG_EVIDENCE_OUTPUT_TOKENS` | 1.024 | Trần riêng cho trích bằng chứng hỏi đáp RAG, không áp dụng vào tóm tắt tài liệu |
| `SUMMARY_FRAMING_TOKENS` | 512 | Biên an toàn cho sai số ước lượng/framing |
| `SUMMARY_REASONING_EFFORT` | `low` | Mức reasoning riêng cho summary dùng GPT-OSS |
| `SUMMARY_WORKERS` | 1 | Số nhóm chạy cùng lúc trong một pipeline |

`SUMMARIZATION_MAX_INPUT_TOKENS` và `SUMMARIZATION_REDUCE_INPUT_TOKENS` trong môi trường ghi đè hai ngân sách đầu vào. `SummarySettings.from_env()` tại [summary_planning.py](../services/documents/summary_planning.py) đọc chúng; margin, workers và reasoning lấy mặc định từ config khi khởi động. Ba hằng số `MAP_SUMMARY_OUTPUT_TOKENS`, `REDUCE_SUMMARY_OUTPUT_TOKENS`, `FINAL_SUMMARY_OUTPUT_TOKENS` đã được bỏ. Ngân sách lịch sử chat toàn cục giữ hành vi hiện có.

Mức output trong config được đối chiếu ngày 18/12/2026 với Groq: [GPT-OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b), [GPT-OSS 120B](https://console.groq.com/docs/model/openai/gpt-oss-120b), [Qwen 3.8 27B](https://console.groq.com/docs/model/qwen/qwen3.8-27b). Fallback tự lấy mức của model đó, không sao chép 65.536 sang Qwen. Nếu cấu hình một model ngoài danh sách này qua môi trường, code giữ cách bỏ qua tham số output, không đoán giới hạn của model chưa xác minh. Giới hạn model có thể thay đổi; cập nhật mapping khi bổ sung model.

`text_budget()` tính:

```text
phần nguồn tóm tắt = ngân sách đầu vào − prompt overhead − margin
ví dụ: 7.500 − 500 − 512 = 6.488 token nguồn ước lượng
```

`text_budget()` vẫn nhận `output_tokens=0` mặc định; riêng `prepare_rag_context()` tại [rag.py](../services/documents/rag.py) truyền `RAG_EVIDENCE_OUTPUT_TOKENS` để giữ phép trừ và trần 1.024 cũ của trích bằng chứng. Đây là ngân sách khác với tóm tắt toàn tài liệu.

`estimate_tokens()` và `estimate_prompt_tokens()` tại [token_utils.py](../utils/token_utils.py) vẫn dùng hệ số ký tự hiện có; đây không phải tokenizer chính xác của provider. 7.500 là ngân sách input, không phải input + output; không trừ mức output tối đa khỏi phần nguồn. Đầu ra có thể làm tăng thời gian, lượng token và khả năng gặp quota. Giữ retry theo header/backoff; một worker không phải bộ giới hạn TPM toàn hệ thống. API vẫn có trần completion và context riêng, xem [Groq API](https://console.groq.com/docs/api-reference) và [model limits](https://console.groq.com/docs/models). Gửi mức tối đa không bảo đảm provider luôn trả bản hoàn chỉnh hoặc model luôn đúng.

## Luồng xử lý

1. `summarize_documents()` trong [summarization.py](../services/documents/summarization.py) giữ cách tra final cache hiện có. Cache final đã tồn tại vẫn được trả lại, không tự xóa hàng loạt khi đổi cấu hình.
2. `_execute_map_reduce()` ghép chunks bằng `page_texts()`, dùng budget single để quyết định có thể gọi một lần hay cần map. Không cắt bỏ đầu/cuối nguồn để làm vừa budget.
3. Single/map/reduce/final dùng model được cấp, không gọi `.bind(max_tokens=...)` hoặc tạo model với cap theo stage. Các phép tính nhóm chỉ trừ prompt overhead và `settings.framing_tokens`. Map dùng `source_groups_by_budget()` để giữ đơn vị có heading và nhãn nguồn; nguồn không có heading và reduce giữ `groups_by_budget()`. Không bỏ ký tự nguồn; kiểm tra reduce không thể gộp an toàn vẫn được giữ.
4. `_build_groq_llm()` tại [summary_model.py](../services/documents/summary_model.py) mặc định `max_tokens=None`: với model đã xác minh, thêm `model_kwargs.max_completion_tokens` theo mapping config. Fallback mặc định có `max_tokens=None` nên cũng lấy mức riêng. Caller truyền `max_tokens` cụ thể (trích bằng chứng RAG) thì chỉ gửi cap này, không gửi đồng thời `max_completion_tokens`; fallback RAG giữ cùng cap. GPT-OSS vẫn dùng `reasoning_effort=low`; các family khác không nhận tham số reasoning này. Không sửa cấu hình reasoning của agent chat.
5. `_invoke()` gọi model qua retry lỗi API/quota hiện có, lấy text bằng `_content_text()` và trả ngay khi text không rỗng. `finish_reason` chỉ được ghi log; không dùng để từ chối, gọi tiếp hoặc đổi model. Đã bỏ ngoại lệ output limit, vòng viết tiếp, lịch sử đuôi câu trả lời và logic ghép fragment. Response rỗng hoặc API báo lỗi vẫn thử fallback theo logic hiện có.
6. `_invoke_groups_parallel()` lưu text nhóm trả về, kể cả khi metadata API báo length. Chỉ nhánh hết quota ngày còn tạo `SummaryResult(status="partial")` và giữ các nhóm đã có. `assemble_partial_summary()` trong [token_limit_handler.py](../services/llm/token_limit_handler.py) chỉ ghép thông báo quota ngày; không còn tham số `reason` hoặc thông báo output limit. Luồng trích bằng chứng RAG dùng chung `_invoke()` nên cũng không từ chối text theo finish reason; kiểm tra trích dẫn vẫn giữ nguyên.
7. [api/documents.py](../api/documents.py), `_run_rag_upload()`, tiếp tục giữ file/chunks của partial, chưa publish; `rag_generator()` không gán 100% cho partial. Tool [summarize_uploaded_document()](../agent_tools/documents.py) có thể tiếp tục các nhóm còn thiếu theo logic hiện có.

## Prompt và đo usage

[prompts/summarization.py](../prompts/summarization.py): map trích ghi chú bằng chứng ngắn gọn, reduce gộp và loại lặp, single/final trình bày tổng hợp đủ ý. Không còn mốc 6–10 bullet, 240/350/800–1.200 từ hoặc chỉ dẫn “within the output budget”. Prompt giữ liên hệ số liệu–phương pháp–điều kiện, không tính thêm tỷ lệ/ranking không có trong nguồn, hoàn tất câu/bullet và kết luận. Đây không phải cơ chế tự xác minh mọi số liệu hoặc ngôn ngữ model chọn ở chế độ auto.

Cập nhật chất lượng ngày 18/12/2026: map/reduce được hướng dẫn dùng ghi chú có trang/điều hoặc `Source unit`, giữ đúng đối tượng, điều kiện ANY/ALL, ngoại lệ, mức trên/tối thiểu/tối đa, đơn vị và cơ sở tính. Giữ ngày hiệu lực/chuyển tiếp khi nguồn có và phân biệt điều khoản hiện tại với dẫn chiếu văn bản khác. Final trình bày theo chủ đề, không chép danh mục điều hoặc tự suy ra “nguồn không nêu” chỉ vì ghi chú thiếu chi tiết. Nội dung OCR mơ hồ được giữ/đánh dấu thay vì đoán sửa. Cách chia nguồn có heading, giới hạn của heuristic và phương án cho nguồn không heading được mô tả ở [map–reduce](map_reduce.md#4-chia-nhóm-như-thế-nào). Đây là prompt, không phải xác minh tự động; không thêm kiểm tra length hoặc tự viết tiếp.

`_invoke()` gọi `log_token_usage()` từ [usage_logging.py](../utils/usage_logging.py), đồng thời ghi log `SummaryCompletion`: model, stage, group, input ước lượng, `output_cap` thực từ `max_tokens` hoặc `model_kwargs.max_completion_tokens`, input/output token thực, reasoning token nếu provider trả và finish_reason. Metadata chỉ phục vụ quan sát, không điều khiển kết quả. Log không chứa nội dung tài liệu, reasoning text, API key hoặc token đăng nhập. Nhánh summary worker của [harness đánh giá prompt injection](../evaluation/prompt_injection/harness.py), `run_case()`, vẫn dùng model caller truyền; không ép cap theo stage.

## Cache, DB và dữ liệu cũ

Giữ schema của `summary_jobs` và `summary_job_checkpoints`; không thêm collection, trường, kiểu dữ liệu, index, khóa hoặc migration. [SummaryJobStore](../services/documents/summary_jobs.py) vẫn dùng unique index `(job_id, stage, group_index)` và TTL hiện có. **Giá trị** `stage` của checkpoint mới vẫn dạng `map@<hash>` hoặc `reduce:1@<hash>`; stage trong log/notice vẫn là `map`/`reduce:1`.

`SummarySettings.checkpoint_stage()` băm toàn bộ danh sách prompt, tên stage, system prompt/ngôn ngữ, ngân sách đầu vào, margin, reasoning effort, `output_policy="model-maximum-v1"` và mapping mức output theo model. Thay cấu hình/nguồn/prompt tạo namespace tương ứng; namespace mới không dùng lại nhóm từ chính sách mặc định 2.048 hoặc kế hoạch có cap theo stage cũ. Không đưa model đang chọn vào hash để tiếp tục hỗ trợ đổi model khi resume; workers và thời gian stagger không quyết định nội dung nhóm.

Checkpoint cũ dùng tên stage trần hoặc hash có output cap không được dùng lại bởi pipeline mới. Chúng được giữ cho tới khi job được dọn/TTL; không backfill hoặc tự xóa tất cả. Resume lần đầu sau cập nhật có thể phải chạy lại các nhóm theo kế hoạch mới. Final cache đã hoàn tất vẫn được trả nguyên theo cơ chế hiện có; không suy ra mọi bản cũ bị cắt hoặc tự tái tạo hàng loạt.

Bỏ kiểm tra finish reason ngày 16/12 không cần đổi namespace; lần bổ sung mức output theo model ngày 18/12 đổi namespace bằng hash ở trên. Kết quả mới có text được ghi như thường, kể cả text provider đã cắt; cache không có cờ phân biệt trường hợp này. Không tự tái tạo final cache của tài liệu khác.

`complete_document_summary(..., replace_ready=True)` tại [rag.py](../services/documents/rag.py) cho tác vụ bảo trì đã được cho phép thay summary Chroma đã ready và tính lại embedding. Mặc định vẫn bỏ qua bản ready để giữ hành vi resume/cache cũ. Hàm vẫn tra đúng scope; không đổi file, chunks hoặc quyền truy cập. Không có endpoint công khai mới để tùy ý xóa cache.

## Phân quyền

Giữ scope `user_id/thread_id/project_id` và `document_id/target_language` của job. Ví dụ An có một file cá nhân: Bình không được đọc hoặc thay summary của An, kể cả biết cùng thread ID. Trong Project, An upload và Bình có quyền đọc thì có thể tiếp tục cùng job nguồn; namespace không bỏ kiểm tra membership/scope. Hai người dùng chung Groq key vẫn dùng chung quota organization, dù dữ liệu được tách scope.

## Kiểm tra

- [test_summary_planning.py](../tests/test_summary_planning.py): giữ điều kiện cùng điều khoản qua trang, marker trang đúng đơn vị, heading OCR/Markdown, nguồn không heading dùng cách chia cũ, phần quá dài giữ nhãn nguồn/ký tự/khoảng trắng/thứ tự và vừa ngân sách gồm cả nhãn; map thực sự nhận qualifier và ngày từ nguồn.
- [test_summary_token_budget.py](../tests/test_summary_token_budget.py), `SummaryTokenBudgetTests`: payload thực qua ChatGroq gửi mức tối đa riêng của model chính/fallback cho mọi stage, model chưa biết không bị đoán cap, ngân sách chỉ trừ input overhead/margin, RAG giữ trần riêng và không gửi hai tham số cap; output dài được lưu đủ, single/map/final nhận và lưu text bất kể finish reason, không gọi tiếp; cache và cách ly namespace cũ.
- [test_summary_pipeline.py](../tests/test_summary_pipeline.py), `SummaryPipelineTests`: giữ đủ ký tự, nhóm theo budget, nhiều tầng reduce, context của worker, thứ tự output và resume.
- [test_upload_summary_resume.py](../tests/test_upload_summary_resume.py), `UploadSummaryResumeTests`: upload nhận text có finish reason length vẫn lưu final/publish/completed/100%, gọi model một lần; quota, cache, scope hai user và Project.
- [test_rag_pipeline.py](../tests/test_rag_pipeline.py), `EmbeddingAndSummaryTests`/`RagPipelineTests`: nhận text không phân loại finish reason, retry/failover lỗi API, cập nhật summary ready có chủ đích và giữ chunks/scope.
- [test_summary_mongo.py](../tests/test_summary_mongo.py), `SummaryMongoTests`: concurrency/TTL/resume với MongoDB local khi đặt `SUMMARY_TEST_MONGOD`.

### Kiểm chứng chia nguồn và mức output theo model ngày 18/12/2026

Chạy 170 test gồm planning/budget/pipeline/upload/RAG/flow/Mongo, prompt injection, upload progress và hai bộ đánh giá RAG: **166 đạt, bốn bỏ qua** vì thiếu `SUMMARY_TEST_MONGOD`. Kiểm thử payload dùng ChatGroq thật với client API giả lập; xác nhận mức riêng của primary/fallback, trần RAG 1.024, namespace và hành vi nhận text bất kể finish reason. Không thêm dependency. Link Markdown tương đối trong README và ba tài liệu liên quan được kiểm tra.

Đối chiếu một PDF OCR 35 trang, 104 chunk với sự cho phép gửi toàn bộ nội dung tới Groq; các lượt đánh giá bỏ qua final cache, không ghi DB. Baseline có tám response GPT-OSS 20B: năm response `length` ở đúng 2.048 token, request không gửi cap. Sau khi gửi mức 65.536, cả chín response của lượt tiếp theo đều `stop`, output thực tối đa 4.707 token; pipeline vẫn dừng ở kiểm tra reduce không gộp được vì ghi chú chưa nén đủ. Do đó `stop` cũng không chứng nhận toàn pipeline hoặc nội dung đạt yêu cầu.

Prompt reduce được làm rõ về chọn lọc/nén ý, giữ ngôn ngữ ghi chú và chép nguyên cụm so sánh. Kiểm tra thủ công lượt thử trước đó phát hiện model 20B đảo hướng so sánh; chưa có bản cuối được đối chiếu đạt, chưa thay Mongo final/checkpoint hoặc summary/embedding Chroma của PDF. Các artifact chứa nguồn, backup BSON/vector và log giữ cục bộ trong `.cache`, không đưa vào fixture hoặc Git. Không đổi model mặc định; kiểm chứng model khác cần được chốt riêng. Trong các lượt đánh giá có 429 theo phút, HTTP 413 rồi retry thành công và chạm quota ngày của 20B; fallback giữ cơ chế cũ và dùng mức output riêng đã kiểm chứng.

Quyết định cuối của người dùng: **giữ GPT-OSS 20B, dừng đánh giá và chưa thay cache**. Không chạy lượt kiểm chứng 120B. Prompt cuối đã qua bộ test cục bộ trên nhưng chưa có lượt đánh giá PDF đầy đủ được đối chiếu đạt; không coi chất lượng tóm tắt tài liệu này đã hoàn tất. Đọc lại dữ liệu thật xác nhận Mongo final/bảy checkpoint, summary/vector/metadata Chroma, 104 chunk và PDF nguồn đều khớp snapshot gốc.

### Kiểm chứng sau khi bỏ toàn bộ kiểm tra output ngày 16/12/2026

Chạy `.cache/rag-test-venv/Scripts/python.exe -m unittest` với các module summary budget/pipeline/upload/RAG/flow/Mongo, prompt injection, upload progress và hai bộ đánh giá RAG như danh sách lệnh bên dưới: **158 test, 154 đạt, bốn bỏ qua** vì chưa đặt `SUMMARY_TEST_MONGOD`. Các test đã đổi xác nhận text có metadata length vẫn được trả, lưu checkpoint/final và publish/completed/100%, không có lượt viết tiếp; trường hợp model chính lỗi rồi fallback trả length cũng được nhận một lần. Test quota ngày, cache, An/Bình cùng chat và Project vẫn đạt.

`git diff --check` đạt; 145 link Markdown tương đối trong README và bốn tài liệu research đã sửa đều tồn tại. Không còn class ngoại lệ output limit, prompt/helper/vòng continuation hoặc nhánh phân loại finish reason trong code xử lý tóm tắt. Không gọi lại API thật hoặc tái tạo DB/cache thật trong lần gỡ này; kiểm chứng hành vi metadata bằng client giả lập để chủ động tạo response length.

### Kiểm chứng cập nhật bỏ trần output ngày 16/12/2026

Đây là lịch sử kiểm chứng lần bỏ trần output, trước khi người dùng chốt bỏ cả kiểm tra finish reason. Không mô tả nhánh kiểm soát output đã được gỡ sau đó.

Chạy bằng `.cache/rag-test-venv/Scripts/python.exe -m unittest` với các module `tests.test_summary_token_budget`, `tests.test_summary_pipeline`, `tests.test_upload_summary_resume`, `tests.test_rag_pipeline`, `tests.test_summary_flow`, `tests.test_summary_mongo`, `tests.test_prompt_injection`, `tests.test_upload_progress`, `evaluation.rag_eval.tests.test_evaluation`, `evaluation.rag_tradeoff.tests.test_tradeoff`: **158 test, 154 đạt, bốn bỏ qua** do chưa cấu hình `SUMMARY_TEST_MONGOD`. Các test tích hợp MongoDB giả lập vẫn chạy, gồm An/Bình trong cùng chat và Project. Môi trường test dùng `langchain-groq` 1.2.1; test request đi qua `ChatGroq` thật với client API giả lập, xác nhận mọi stage và fallback không gửi `max_tokens`/`max_completion_tokens`. Không cần cài thêm dependency hoặc đổi requirements.

Smoke qua Groq API thực tế bằng pipeline `summarize_documents()` với một văn bản mẫu ngắn không có dữ liệu riêng tư: model `openai/gpt-oss-20b`, không gửi giới hạn output, `finish_reason=stop`, `status=completed`, 372 prompt token, 191 completion token, nội dung 520 ký tự. Không truyền `job_context`, không ghi DB/cache thật. Phép thử này xác nhận request và luồng single hoạt động, không chứng minh mọi tài liệu dài hoặc mọi model sẽ hoàn tất; map/reduce/final và fallback được kiểm tra bằng client giả lập.

`git diff --check` đạt; 145 link Markdown tương đối trong README và bốn tài liệu research đã sửa đều trỏ tới đường dẫn tồn tại. Không sửa dữ liệu hoặc tái tạo final cache cũ.

### Đối chiếu thực tế ngày 13/12/2026

Phần dưới là lịch sử kiểm chứng trước khi bỏ trần output; các cap và số đo trong phần này không mô tả cấu hình hiện tại.

`unittest` chạy 226 test: 222 đạt, bốn test MongoDB local bỏ qua vì chưa đặt `SUMMARY_TEST_MONGOD`. Hai bộ đánh giá tại [rag_eval](../evaluation/rag_eval/tests/test_evaluation.py) và [rag_tradeoff](../evaluation/rag_tradeoff/tests/test_tradeoff.py) đạt lần lượt 29 và 20 test. `git diff --check` và các link tương đối trong bốn tài liệu research liên quan được kiểm tra.

DOCX ReformMatch có bảy bảng, 39 hàng; reader giữ đủ các hàng và hash file không đổi. Với reader mới, Groq GPT-OSS-120B chạy hai map và một final, tất cả `finish_reason=stop`: output thực lần lượt 647, 629 và 1.940 token, nằm dưới cap 1.024/1.024/4.096. Không cần reduce trung gian trong lần này. Provider vẫn có trả 429 theo phút và SDK chờ retry; ngân sách một call không loại bỏ quota tổng.

Bản tự sinh 120B dài 1.212 từ, còn lỗi diễn giải, ví dụ so sánh 837 với 820 và phạm vi solver-free. Bản phục hồi ReformMatch được đọc đối chiếu với nguồn và hiệu đính thành 1.068 từ trước khi thay cache có chủ đích. Đây là hiệu đính một tài liệu đã xác định lỗi, không phải tính năng tự kiểm chứng số liệu. Model mặc định của app và chế độ ngôn ngữ `auto` không bị đổi sang 120B/Vietnamese; lần đối chiếu này chọn rõ hai tham số đó. Các artifact chẩn đoán chứa nội dung tài liệu được giữ cục bộ trong `.cache`, không đưa vào research hoặc test fixture.

Đã sao lưu và thay đúng final cache MongoDB cùng summary/embedding Chroma của tài liệu ReformMatch được duyệt. Xác nhận hai nơi cùng bản 5.097 ký tự, `ready=true`; vẫn 27 records gồm 26 chunks không đổi và một summary, DOCX không đổi. Đã dọn bốn checkpoint cũ của riêng job lỗi. Gọi lại `summarize_documents()` với context/ngôn ngữ `auto` của job trả đúng cache mới, không đọc chunks hoặc gọi model. Không sửa các tin nhắn lịch sử: cần yêu cầu tóm tắt lại để nhận bản mới. Không thay schema hoặc dữ liệu tài liệu khác.

## Giới hạn

Không có kiểm tra length hoặc tự viết tiếp; text không rỗng được nhận, lưu cache và publish theo pipeline dù API có cắt đầu ra. Không thể xem trạng thái completed là xác nhận bản tóm tắt đủ ý. Giới hạn của API và kiểm tra chiều dài đầu vào embedding vẫn tồn tại; không sửa phần embedding để ép nhận text quá dài. Ngân sách input vẫn là ước lượng; lượng token/thời gian/quota do API/model và số nhóm quyết định. Reader DOCX tại [rag_helpers.py](../services/documents/rag_helpers.py), `_read_docx()`, và [test_docx_tables.py](../tests/test_docx_tables.py) giữ hành vi đã có; không tự sửa nguồn hoặc reindex chunks cũ.
