# Benchmark tradeoff truy vấn RAG: chunk trực tiếp và summary → chunk

## Mục đích và phạm vi

So sánh **A: truy vấn thẳng chunk** với **B: pipeline summary → chunk hiện tại**, theo chi phí provider, thời gian và chất lượng bằng chứng/câu trả lời. Sau mỗi lần chạy truy vấn, kể cả bị ngắt hoặc có lỗi, tự xuất `report.html`, `summary.csv`, `summary.json`, `results.jsonl`, `calls.jsonl` và `run_metadata.json` dưới `evaluation/rag_tradeoff/results/<run>/`.

Phạm vi người dùng đã duyệt ngày 2026-12-11: ba RFC HTTP công khai, script, dữ liệu, kiểm thử và báo cáo demo; **chưa chạy API tính phí**. Demo dùng văn bản RFC thật nhưng summary, embedding, câu trả lời giả lập; không phải kết quả benchmark model thật. Không thay đổi hành vi ứng dụng.

## Luồng production làm căn cứ

- [`add_document_to_rag()`](../services/documents/rag.py) gọi reader, splitter và [`summarize_documents()`](../services/documents/summarization.py), sau đó embedding cả chunk gốc và summary. Summary chỉ được truy xuất khi `ready=True` qua `publish_document()`.
- [`search_rag()`](../services/documents/rag.py) embedding query, quét summary theo scope, chọn tài liệu với `RAG_DOCUMENT_THRESHOLD`, quét chunk và tự tính cosine bằng [`cosine_score()` / `iter_records()`](../services/documents/rag_helpers.py). Không dùng ANN hoặc top-k.
- Khi không chọn được summary, thử mọi tài liệu ready trong scope. Khi chọn được tài liệu nhưng không có chunk đạt ngưỡng, thử lại mọi tài liệu ready. Khi đã có chunk đạt ngưỡng, trả ngay; một tài liệu khác vẫn có thể chứa bằng chứng bị bỏ sót.
- [`prepare_rag_context()`](../services/documents/rag.py) giữ nguyên context dưới budget hoặc gọi LLM gom bằng chứng có citation. Cuối cùng benchmark gọi trực tiếp model trả lời; **không chạy toàn bộ agent, history, tool routing hoặc memory**.
- Model, revision, chunking, threshold và budget lấy từ [`config.py`](../config.py). Thông số và hash code thực tế được lưu theo run, không suy ra từ mô tả tài liệu.

## Corpus và ground truth

[`load_corpus()` / `validate_questions()`](../evaluation/rag_tradeoff/corpus.py) đọc [`manifest.json`](../evaluation/rag_tradeoff/data/manifest.json), kiểm tra SHA-256 của từng file gốc:

| ID | Nguồn gốc đã lưu | Chủ đề |
|---|---|---|
| rfc9110 | [rfc9110.txt](../evaluation/rag_tradeoff/data/rfc9110.txt) · [RFC Editor](https://www.rfc-editor.org/rfc/rfc9110.txt) | HTTP Semantics |
| rfc9111 | [rfc9111.txt](../evaluation/rag_tradeoff/data/rfc9111.txt) · [RFC Editor](https://www.rfc-editor.org/rfc/rfc9111.txt) | HTTP Caching |
| rfc9112 | [rfc9112.txt](../evaluation/rag_tradeoff/data/rfc9112.txt) · [RFC Editor](https://www.rfc-editor.org/rfc/rfc9112.txt) | HTTP/1.1 |

Giữ nguyên văn bản gốc và thông báo copyright/license; nguồn license được ghi trong manifest. Không tải lại tài liệu khi import hoặc chạy benchmark. Text được nạp từ bytes UTF-8 để giữ nguyên offset LF trên Windows; [`.gitattributes`](../evaluation/rag_tradeoff/.gitattributes) tắt chuyển đổi newline cho RFC để checksum không đổi sau checkout.

[`questions.json`](../evaluation/rag_tradeoff/data/questions.json) có **40 câu hỏi tiếng Việt**: 10 calibration, 30 test; 35 câu có đáp án từ corpus, 5 câu thiếu thông tin. Bao gồm trực tiếp, chi tiết nhỏ, tổng hợp nhiều đoạn và nhiều tài liệu. Mỗi câu gồm:

- `case_id`, `split`, `language`, `question_type`, `question`, `answerable`.
- `reference_answer`, `required_points`: đáp án và ý bắt buộc, dựa trên nguồn gốc, không dựa vào summary.
- `evidence`: `document_id`, số section, `start`, `end` (offset ký tự, end exclusive), `quote` khớp nguyên văn nguồn.

[`author_questions.py`](../evaluation/rag_tradeoff/data/author_questions.py), hàm `add()`, lưu seed gán nhãn có thể kiểm tra lại. Nó chỉ tìm anchor trong đúng section, yêu cầu một kết quả duy nhất và giữ offset nguyên bản; không gọi model. Việc sửa dataset là thay đổi benchmark, cần review. Bộ câu hỏi này do cộng sự soạn từ nguồn, **chưa có đánh giá độc lập của chuyên gia HTTP**.

Chỉ dùng calibration để chọn threshold; test giữ riêng sau khi chốt cấu hình. CLI mặc định chạy `test`. `--split all` vẫn báo cáo hai split riêng. Pilot ba tài liệu chưa đo khả năng mở rộng theo số tài liệu.

## Hai pipeline và tính công bằng

[`index_pipeline()` / `scoped_chunks()` / `retrieve()`](../evaluation/rag_tradeoff/pipelines.py):

| Công đoạn | A | B |
|---|---|---|
| Reader, splitter, embedding | Dùng logic production | Dùng logic production |
| Index | Chỉ chunk; registry tài liệu hoàn tất trong metadata run | Gọi thẳng `add_document_to_rag()`; summary + chunk |
| Query | Cùng embedding query; cosine threshold trên mọi chunk thuộc scope/registry | Gọi thẳng `search_rag()`; không sao chép lại logic summary/fallback |
| Context | Cùng `prepare_rag_context()` trong end-to-end | Cùng `prepare_rag_context()` trong end-to-end |
| Answer | Cùng model, prompt và output budget | Cùng model, prompt và output budget |

[`StableStore`](../evaluation/rag_tradeoff/runner.py) gán cùng ID từ hash nguồn/type/page/start/content cho chunk A/B; score bằng nhau không gây khác thứ tự context do UUID ngẫu nhiên. A không tạo summary giả hay tính phí sinh summary. B có summary incomplete thì hủy run index và không cho so sánh corpus khác nhau.

[`build_indexes()`](../evaluation/rag_tradeoff/runner.py) đo model load và warm-up embedding riêng; tạo hai Chroma riêng, đổi thứ tự index giữa các run và ghi thứ tự. [`run_queries()`](../evaluation/rag_tradeoff/runner.py) dùng lại index, kiểm tra corpus/cấu hình/hash code không đổi, xáo thứ tự câu bằng seed, cân bằng AB/BA theo ID và đảo thứ tự ở lần lặp kế tiếp. Warm-up dùng câu đầu đã chọn, ghi thành dòng riêng với `warmup=True`; không tính vào số tổng hợp. Repeats mặc định 3, warm-up mặc định một cặp.

Không dùng reference answer để retrieval hoặc trả lời. [`judge_answer()`](../evaluation/rag_tradeoff/runner.py) không nhận tên A/B; judge nhìn câu trả lời, reference, required points và **context cuối sau nén** mà model trả lời thực sự nhận.

## Metric và cách diễn giải

[`retrieval_metrics()`](../evaluation/rag_tradeoff/corpus.py):

- Document recall: số document có gold evidence được trả về / tổng document có gold evidence.
- Evidence recall: số anchor có toàn bộ khoảng ký tự được các chunk trả về phủ kín / tổng anchor. Gộp khoảng nên anchor bị cắt qua hai chunk liền/overlap vẫn có thể được tính đủ; khoảng thiếu một ký tự không tính đủ.
- All evidence rate: tỷ lệ câu lấy đủ mọi anchor đã gán nhãn.
- Anchor chunk precision: tỷ lệ chunk giao với gold anchor. Đây **không phải semantic relevance precision**, vì các đoạn hữu ích khác có thể chưa gán nhãn.
- Câu unanswerable có recall/precision `null`, không được tính thành recall 1. Retrieval rỗng báo riêng, không được coi là trả lời từ chối đúng.

End-to-end có `--judge-model` mới chấm correctness và groundedness 0–4, chuẩn hóa về 0–1; groundedness có thể `null` nếu không có factual claim. Correct abstention chỉ tổng hợp trên câu unanswerable. Judge là phép đo tự động có sai số, cần đối chiếu thủ công các case quan trọng. Không có judge hoặc là demo thì các chỉ số này ghi chưa đo. Lỗi judge tách khỏi lỗi pipeline và có mẫu số chấm riêng.

[`RetrievalTrace`](../evaluation/rag_tradeoff/instrumentation.py) đo query embedding, I/O + cosine cho summary/chunk, số row đọc, collection get, lượt quét và fallback. `summary_io_cosine_ms` / `chunk_io_cosine_ms` chỉ gồm I/O và cosine được quan sát, **không phải toàn bộ thời gian stage**; creation/sort/loop overhead nằm trong retrieval tổng. `chunk_rows` tính cả row đọc lặp khi fallback. Fallback probe phục vụ benchmark một scope và không nên dùng làm metric nghiệp vụ đa scope.

[`measure_case()`](../evaluation/rag_tradeoff/runner.py) đo retrieval/context/answer/pipeline/judge riêng. Pipeline không bao gồm judge. Ước lượng token context dùng [`estimate_tokens()`](../utils/token_utils.py); đây không phải usage trả phí. Metadata ghi thông tin hệ điều hành, package, số CPU, process CPU time và RSS trước/sau nếu có `psutil`; không đo peak RAM, điện năng hoặc thông lượng đồng thời. p50/p95 nội suy trên các lượt chạy thành công; số lỗi hiển thị riêng. Các lần lặp cùng câu không được coi là câu độc lập hay dùng để khẳng định ý nghĩa thống kê.

## Giá, API và cấu hình

[`CallRecorder.record_groq()` / `known_usage()` / `price_call()` / `total_cost()`](../evaluation/rag_tradeoff/instrumentation.py) quan sát raw `ChatGroq._generate` trước khi parser structured output bỏ metadata. Dùng lại [`extract_token_usage()`](../utils/usage_logging.py) **sau khi** xác nhận input/output usage có thật. Ghi model thực tế, stage, thời gian, usage, lỗi, giá ước tính. Retry/failover ở ranh giới LangChain được quan sát; retry nội bộ SDK không đếm đầy đủ như request qua mạng.

Giá = `(input_tokens × input_rate + output_tokens × output_rate) / 1e6`, dùng đơn giá USD/million token do người chạy xác minh từ nhà cung cấp. [`prices.example.json`](../evaluation/rag_tradeoff/data/prices.example.json) để giá `null`, không nhúng giá có thể lỗi thời. Bảng giá cần `as_of`, `source`, `models`; thêm **mọi model fallback và judge** để tính đầy đủ. Đây là giá theo standard token rate, chưa mô hình hóa cache discount, tier hay hóa đơn.

Thiếu usage, thiếu giá hoặc provider call lỗi → chi phí `null`, tuyệt đối không thành 0. Không gọi provider → provider cost bằng 0; chi phí CPU/RAM local vẫn chưa quy đổi USD. Index và query có thể dùng bảng giá khác nhau, lưu riêng trong metadata; muốn báo đủ giá thì truyền bảng giá cả khi index và query. Báo cáo không tự reprice run cũ.

Tách chi phí index, query (trích evidence + answer), judge và warm-up. Bảng chi phí toàn thí nghiệm cộng index một lần với mọi query/judge/warm-up; khi dùng lại index, phần index là chi phí đã phát sinh trước đó. Báo cáo phân bổ `C_index + Q × C_query` cho Q = 1/100/1000/10000, không cộng judge vào chi phí vận hành. Tất cả call vẫn nằm trong `calls.jsonl` để đối soát.

`index` và `run --mode end-to-end` bắt buộc `--allow-paid-api`; `validate`, `demo`, `report` không gọi provider. `run --mode retrieval` chỉ đọc index đã có và embedding local, không chuẩn bị context bằng LLM. Cờ cho phép API **không phải ngân sách USD**; runner chưa thực thi hard spending cap. Người dùng hiện chưa duyệt chạy các lệnh có phí.

Tracing LangSmith được tắt và khôi phục bằng [`disable_langsmith_tracing()`](../evaluation/rag_eval/runner.py). Không sync dataset hoặc upload trace. Mọi patch benchmark chỉ sống trong process chuyên dụng và được phục hồi khi có exception; không chạy chung process với web server.

## Phân quyền, DB và dữ liệu cũ

Không thêm bảng, cột, Mongo collection, khóa, migration hoặc backfill. Không đọc/ghi/xóa Chroma ứng dụng. [`make_store()` / `new_run()` / `existing_run()`](../evaluation/rag_tradeoff/runner.py) giới hạn đường dẫn dưới `evaluation/rag_tradeoff/results/`, từ chối mở index thiếu, ghi đè index hoặc đường dẫn thoát thư mục. Index B không truyền `job_context`, nên không ghi Mongo summary checkpoint.

Chroma thử nghiệm giữ nguyên metadata của production: `document_id`, `record_type`, `thread_id`, `user_id`, `project_id`, `source`, `file_path`, `uploaded_at`; chunk có `page`, `start_index`; summary có `ready`. A lưu danh sách `ready_ids: list[str]` trong JSON metadata của run thay vì tạo vector summary.

`scoped_chunks()` dùng `_scope_candidates()` hiện có. Minh họa được kiểm thử bằng [`PipelineTests`](../evaluation/rag_tradeoff/tests/test_tradeoff.py):

| Hai user | Kỳ vọng A và B |
|---|---|
| An và Bình cùng chat, mỗi người có file cá nhân | An chỉ tìm file An; Bình chỉ tìm file Bình |
| An tìm từ chat khác | Có fallback đến file cá nhân An, không lấy file Bình |
| An/Bình đã được tầng API xác nhận quyền đọc project P | Có thể đọc file project P theo scope chung |
| Đặt `current_chat_only=True` trong project | Chỉ đọc file project thuộc chat yêu cầu |

Tương tự production service, helper nhận project scope **đã được caller cấp quyền**, không tự kiểm tra membership. Test này không thay thế test ACL HTTP. Corpus benchmark thật chạy trong thread thử nghiệm riêng với user rỗng, không dùng tài khoản thật.

## Chạy và đầu ra

Từ root repo, dùng môi trường đã cài [`requirements.txt`](../requirements.txt) và [`tests/requirements.txt`](../tests/requirements.txt):

```powershell
python -m evaluation.rag_tradeoff.runner validate
python -m unittest discover -s evaluation/rag_tradeoff/tests -v
python -m evaluation.rag_tradeoff.runner demo
```

Demo tự in đường dẫn báo cáo HTML, có cảnh báo không dùng để kết luận tradeoff. HTML standalone, không dùng CDN và escape nội dung tài liệu/câu trả lời. CSV UTF-8 BOM để mở Excel. `summary.json` giữ `null` rõ ràng; CSV ô trống là chưa xác định.

Chỉ chạy các bước sau khi đã duyệt gọi API và chuẩn bị bảng giá xác minh:

```powershell
python -m evaluation.rag_tradeoff.runner index --allow-paid-api --prices <prices.json>
python -m evaluation.rag_tradeoff.runner run --index-run <index-folder-name> --mode retrieval --split calibration
python -m evaluation.rag_tradeoff.runner run --index-run <index-folder-name> --mode retrieval --split test
python -m evaluation.rag_tradeoff.runner run --index-run <index-folder-name> --mode end-to-end --split test --repeats 3 --model <answer-model> --judge-model <judge-model> --prices <prices.json> --allow-paid-api
python -m evaluation.rag_tradeoff.runner report --run <query-folder-name>
```

Giữ bộ cấu hình index/query nhất quán. Nếu thay threshold, model embedding, code pipeline hoặc budget sau calibration, tạo index mới; runner cố ý từ chối dùng index với fingerprint cũ. Model answer được ghi riêng; có thể chọn khi chạy. Output là dữ liệu kết quả local, được gitignore để tránh commit vector DB/log cồng kềnh. Corpus, seed và câu hỏi được theo dõi trong git.

[`write_report()` / `summarize()` / `paired_misses()`](../evaluation/rag_tradeoff/report.py) luôn tạo báo cáo sau query trong `finally`, kể cả khi run bị ngắt; các dòng JSONL được flush ngay sau từng lượt. CLI query trả exit code 1 khi hoàn tất có lỗi pipeline. Báo cáo có bảng/biểu đồ, delta B−A, giá theo số query, cặp câu A phủ nhiều evidence hơn B, từng case và cấu hình. Không tự kết luận B nhanh hơn/chính xác hơn nếu chưa có số đo. Không có summary LLM thật thì không thể đo hiệu quả gating thật; không thay bằng summary tự soạn rồi gọi đó là production benchmark.

## Kiểm tra và kết quả thực tế

[`test_tradeoff.py`](../evaluation/rag_tradeoff/tests/test_tradeoff.py): `CorpusTests`, `PipelineTests`, `CostTests`, `ReportTests`, `CliTests` kiểm tra checksum/anchor, gộp interval, lỗi summary bỏ sót khi có partial match, fallback, hai user cùng chat, scope project, A không tóm tắt, phục hồi patch, judge sau nén, giá chưa biết, loại warm-up, lỗi/escape HTML, ghép cặp đúng repeat và chặn CLI có phí.

Kết quả ngày 2026-12-11:

- Validate đủ 3 checksum RFC và toàn bộ evidence của 40 câu hỏi.
- Bộ benchmark mới: **20 test đạt**, gồm ghi usage tại provider boundary, provider lỗi và xuất báo cáo khi bị ngắt giữa chừng.
- Bộ hồi quy [`tests.test_rag_pipeline`](../tests/test_rag_pipeline.py): **32 test đạt**. Môi trường ban đầu thiếu Babel; cài đúng `Babel==2.17.0` vốn đã có trong requirements vào `.cache/rag-tradeoff-test-deps`, rồi chỉ thêm đường dẫn đó vào process chạy test, không thay đổi Python dùng chung.
- Bộ đánh giá [`evaluation/rag_eval/tests`](../evaluation/rag_eval/tests/test_evaluation.py): **29 test đạt**. Tổng ba bộ: **81 test đạt**.
- Demo index từ RFC thật: A có **1.020 chunk**, B có **1.020 chunk + 3 summary giả lập**; chạy hai câu × hai pipeline, xuất đủ báo cáo; **0 provider call**.
- Kiểm tra cú pháp Python, whitespace và link Markdown tương đối đều đạt. Môi trường không có browser surface, nên **chưa kiểm tra trực quan HTML trong trình duyệt**; đã kiểm tra tạo file, nội dung, escape HTML và các liên kết artifact bằng tự động.

Chưa chạy model embedding BGE-M3 thật, summarizer/answer/judge thật hoặc đo accuracy/giá/latency production trong phạm vi này. Báo cáo demo và chỉ dẫn chạy thật nằm trong thư mục kết quả local do CLI in ra, không commit vector DB hoặc kết quả giả lập vào corpus.
