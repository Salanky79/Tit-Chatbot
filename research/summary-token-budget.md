# Ngân sách token cho pipeline tóm tắt

## Mục đích

Giữ đủ luận điểm, bằng chứng, kết quả chính, điều kiện thí nghiệm và hạn chế trong bản tóm tắt tài liệu dài, hướng tới 800–1.200 từ. Không coi output bị cắt ở giới hạn token là một bản hoàn tất. Tài liệu ngắn được tóm tắt ngắn hơn; số từ là mục tiêu của prompt, không phải bảo đảm cứng.

## Cấu hình thực tế

Các giá trị trong [config.py](../config.py):

| Cấu hình | Giá trị | Ý nghĩa |
|---|---:|---|
| `DEFAULT_INPUT_TOKEN_BUDGET` | 7.500 | Tổng ngân sách ước lượng cho single/map, gồm hướng dẫn, nguồn, output dự phòng và biên an toàn |
| `REDUCE_INPUT_TOKEN_BUDGET` | 7.500 | Tổng ngân sách tương tự cho reduce/final |
| `MAP_SUMMARY_OUTPUT_TOKENS` | 1.024 | Trần output map |
| `REDUCE_SUMMARY_OUTPUT_TOKENS` | 1.536 | Trần output reduce trung gian, không dùng chung cap map |
| `FINAL_SUMMARY_OUTPUT_TOKENS` | 4.096 | Trần output single/final |
| `SUMMARY_FRAMING_TOKENS` | 512 | Biên an toàn cho sai số ước lượng/framing |
| `SUMMARY_REASONING_EFFORT` | `low` | Mức reasoning riêng cho summary dùng GPT-OSS |
| `SUMMARY_WORKERS` | 1 | Số nhóm chạy cùng lúc trong một pipeline |

`SUMMARIZATION_MAX_INPUT_TOKENS` và `SUMMARIZATION_REDUCE_INPUT_TOKENS` trong môi trường vẫn có thể ghi đè hai tổng ngân sách. `SummarySettings.from_env()` tại [summary_planning.py](../services/documents/summary_planning.py) đọc chúng; các trần output, margin, workers và reasoning lấy mặc định từ config khi khởi động. Không đổi ngân sách lịch sử chat toàn cục, không tự tăng trần output khi provider báo length.

`text_budget()` tính:

```text
phần nguồn = tổng budget − output cap − prompt overhead − margin
```

`estimate_tokens()` và `estimate_prompt_tokens()` tại [token_utils.py](../utils/token_utils.py) vẫn dùng hệ số ký tự hiện có; đây không phải tokenizer chính xác của provider. Hướng dẫn prompt cũng chiếm token. Kết quả thực tế cần đo bằng usage của từng call. Tổng request dưới 7.500 không bảo đảm tổng lưu lượng dưới quota theo phút, nhất là khi nhiều request/user dùng chung organization/API key. Giữ cơ chế retry theo header/backoff; một worker không phải bộ giới hạn TPM toàn hệ thống.

## Luồng xử lý

1. `summarize_documents()` trong [summarization.py](../services/documents/summarization.py) giữ cách tra final cache hiện có. Cache final đã tồn tại vẫn được trả lại, không tự xóa hàng loạt khi đổi cấu hình.
2. `_execute_map_reduce()` ghép chunks bằng `page_texts()`, dùng budget single để quyết định có thể gọi một lần hay cần map. Không cắt bỏ đầu/cuối nguồn để làm vừa budget.
3. Map dùng `settings.map_output_tokens`; các tầng reduce dùng `settings.reduce_output_tokens`; single/final dùng `settings.final_output_tokens`. Các phép tính nhóm trừ đúng cap của stage tương ứng và `settings.framing_tokens`.
4. `_build_groq_llm()` tại [summary_model.py](../services/documents/summary_model.py) áp dụng `reasoning_effort=low` cho tên model bắt đầu bằng `openai/gpt-oss`. Các model khác không nhận tham số này một cách mù quáng. Builder dùng chung cho model đầu và model dự phòng nên giữ cap và chính sách reasoning theo stage. Không sửa cấu hình reasoning của agent chat.
5. `_invoke()` đọc `response_metadata.finish_reason`. `length`, `max_tokens` hoặc `max_output_tokens` gây `SummaryOutputLimitError`, kể cả content không rỗng. Không tự gửi lại hay chuyển model chỉ vì output length. Response thiếu finish_reason vẫn được xử lý tương thích với integration/model giả hiện có; đây không phải chứng nhận chất lượng nội dung.
6. `_invoke_groups_parallel()` chỉ lưu nhóm trả về thành công. Khi output bị cắt, engine trả `SummaryResult(status="partial")`, giữ các nhóm hợp lệ và chưa ghi `final_summary`. `assemble_partial_summary(reason="output_limit")` trong [token_limit_handler.py](../services/llm/token_limit_handler.py) báo đúng giới hạn độ dài, không gán nhầm thành hết quota ngày.
7. [api/documents.py](../api/documents.py), `_run_rag_upload()`, tiếp tục giữ file/chunks của partial, chưa publish; `rag_generator()` không gán 100% cho partial. Tool [summarize_uploaded_document()](../agent_tools/documents.py) có thể tiếp tục các nhóm còn thiếu theo logic hiện có.

## Prompt và đo usage

[prompts/summarization.py](../prompts/summarization.py): map chỉ trích 6–10 ghi chú bằng chứng ngắn, tối đa 240 từ, không tái tạo mọi bảng; reduce tối đa 350 từ; single/final hướng tới 800–1.200 từ khi đủ nội dung. Prompt yêu cầu giữ liên hệ số liệu–phương pháp–điều kiện, không tính thêm tỷ lệ/ranking không có trong nguồn và hoàn tất câu/bullet trong cap. Những yêu cầu này giảm áp lực output nhưng không tự xác minh tính đúng của bảng hoặc ngôn ngữ mà model chọn ở chế độ auto.

`_invoke()` gọi lại `log_token_usage()` từ [usage_logging.py](../utils/usage_logging.py), đồng thời ghi log `SummaryCompletion`: model, stage, group, input ước lượng, output cap, input/output token thực, reasoning token nếu provider trả và finish_reason. Log không chứa nội dung tài liệu, reasoning text, API key hoặc token đăng nhập.

## Cache, DB và dữ liệu cũ

Không thêm collection, trường, index, khóa hoặc migration. [SummaryJobStore](../services/documents/summary_jobs.py) vẫn dùng unique index `(job_id, stage, group_index)` và TTL hiện có. **Giá trị** `stage` của checkpoint mới được đặt dạng `map@<hash>` hoặc `reduce:1@<hash>`; stage trong log/notice vẫn là `map`/`reduce:1`.

`SummarySettings.checkpoint_stage()` băm toàn bộ danh sách prompt của stage, system prompt/ngôn ngữ, tổng budget, cap stage, margin và reasoning effort. Thay cấu hình/nguồn/prompt có thể tạo namespace mới, nên index nhóm 0 của kế hoạch mới không đọc nội dung nhóm 0 của kế hoạch cũ. Không đưa model vào hash để tiếp tục hỗ trợ đổi model khi resume; workers và thời gian stagger không quyết định nội dung nhóm.

Checkpoint cũ dùng tên stage trần không được dùng lại bởi pipeline mới. Các checkpoint khác namespace được giữ cho tới khi job được dọn/TTL; không backfill hoặc tự xóa tất cả. Final cache cũ không có thông tin finish_reason nên không thể suy ra mọi bản cũ bị cắt. Cần tái tạo có chủ đích với tài liệu đã xác định lỗi.

`complete_document_summary(..., replace_ready=True)` tại [rag.py](../services/documents/rag.py) cho tác vụ bảo trì đã được cho phép thay summary Chroma đã ready và tính lại embedding. Mặc định vẫn bỏ qua bản ready để giữ hành vi resume/cache cũ. Hàm vẫn tra đúng scope; không đổi file, chunks hoặc quyền truy cập. Không có endpoint công khai mới để tùy ý xóa cache.

## Phân quyền

Giữ scope `user_id/thread_id/project_id` và `document_id/target_language` của job. Ví dụ An có một file cá nhân: Bình không được đọc hoặc thay summary của An, kể cả biết cùng thread ID. Trong Project, An upload và Bình có quyền đọc thì có thể tiếp tục cùng job nguồn; namespace không bỏ kiểm tra membership/scope. Hai người dùng chung Groq key vẫn dùng chung quota organization, dù dữ liệu được tách scope.

## Kiểm tra

- [test_summary_token_budget.py](../tests/test_summary_token_budget.py), `SummaryTokenBudgetTests`: cap theo stage, nguồn còn budget dương, reasoning theo family, log finish reason, single/map/final bị length không lưu thành hoàn tất, resume chỉ phần thiếu và không dùng nhầm checkpoint khi đổi prompt/cap.
- [test_summary_pipeline.py](../tests/test_summary_pipeline.py), `SummaryPipelineTests`: giữ đủ ký tự, nhóm theo budget, nhiều tầng reduce, context của worker, thứ tự output và resume.
- [test_upload_summary_resume.py](../tests/test_upload_summary_resume.py), `UploadSummaryResumeTests`: output length giữ upload partial/file/checkpoint, chưa searchable; quota, cache, scope hai user và Project.
- [test_rag_pipeline.py](../tests/test_rag_pipeline.py), `EmbeddingAndSummaryTests`/`RagPipelineTests`: từ chối response length, retry/failover, cập nhật summary ready có chủ đích và giữ chunks/scope.
- [test_summary_mongo.py](../tests/test_summary_mongo.py), `SummaryMongoTests`: concurrency/TTL/resume với MongoDB local khi đặt `SUMMARY_TEST_MONGOD`.

### Đối chiếu thực tế ngày 13/12/2026

`unittest` chạy 226 test: 222 đạt, bốn test MongoDB local bỏ qua vì chưa đặt `SUMMARY_TEST_MONGOD`. Hai bộ đánh giá tại [rag_eval](../evaluation/rag_eval/tests/test_evaluation.py) và [rag_tradeoff](../evaluation/rag_tradeoff/tests/test_tradeoff.py) đạt lần lượt 29 và 20 test. `git diff --check` và các link tương đối trong bốn tài liệu research liên quan được kiểm tra.

DOCX ReformMatch có bảy bảng, 39 hàng; reader giữ đủ các hàng và hash file không đổi. Với reader mới, Groq GPT-OSS-120B chạy hai map và một final, tất cả `finish_reason=stop`: output thực lần lượt 647, 629 và 1.940 token, nằm dưới cap 1.024/1.024/4.096. Không cần reduce trung gian trong lần này. Provider vẫn có trả 429 theo phút và SDK chờ retry; ngân sách một call không loại bỏ quota tổng.

Bản tự sinh 120B dài 1.212 từ, còn lỗi diễn giải, ví dụ so sánh 837 với 820 và phạm vi solver-free. Bản phục hồi ReformMatch được đọc đối chiếu với nguồn và hiệu đính thành 1.068 từ trước khi thay cache có chủ đích. Đây là hiệu đính một tài liệu đã xác định lỗi, không phải tính năng tự kiểm chứng số liệu. Model mặc định của app và chế độ ngôn ngữ `auto` không bị đổi sang 120B/Vietnamese; lần đối chiếu này chọn rõ hai tham số đó. Các artifact chẩn đoán chứa nội dung tài liệu được giữ cục bộ trong `.cache`, không đưa vào research hoặc test fixture.

Đã sao lưu và thay đúng final cache MongoDB cùng summary/embedding Chroma của tài liệu ReformMatch được duyệt. Xác nhận hai nơi cùng bản 5.097 ký tự, `ready=true`; vẫn 27 records gồm 26 chunks không đổi và một summary, DOCX không đổi. Đã dọn bốn checkpoint cũ của riêng job lỗi. Gọi lại `summarize_documents()` với context/ngôn ngữ `auto` của job trả đúng cache mới, không đọc chunks hoặc gọi model. Không sửa các tin nhắn lịch sử: cần yêu cầu tóm tắt lại để nhận bản mới. Không thay schema hoặc dữ liệu tài liệu khác.

## Giới hạn

Không có auto continuation khi length, không tự tăng cap vô hạn, không thêm bộ điều phối quota toàn organization hoặc nhiều process. Chỉ `stop` không chứng minh model đã hiểu đúng mọi số liệu. Phần bổ sung đã duyệt dùng [reader DOCX giữ nhãn cột](docx-table-extraction.md), `_read_docx()` trong [rag_helpers.py](../services/documents/rag_helpers.py), và [test_docx_tables.py](../tests/test_docx_tables.py). Reader không tự sửa số liệu trong nguồn, không tự reindex chunks cũ; điều kiện thí nghiệm và chất lượng diễn giải vẫn cần đối chiếu.
