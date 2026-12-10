# Chống prompt injection: phạm vi nguồn và quyền tool theo lượt

## Mục đích và phạm vi đã duyệt

Triển khai ba lớp: phân tách dữ liệu và chỉ dẫn, thống nhất cách trình bày nguồn, chọn và kiểm soát tool theo request. [Plan đã duyệt và phân tích implementation](prompt-injection-plan.md) lưu nguyên nội dung thảo luận. Không bổ sung sanitizer HTML, không đổi DB/migration và không thêm luồng duyệt thao tác.

## Luồng thực tế

1. [`chat_stream()`](../api/chat.py) giữ nguyên xác thực conversation và Project. [`_chat_event_generator()`](../api/chat.py) tạo `TurnRuntime` mới trong `stream_ctx`, tách biệt với request khác và không lưu vào checkpoint.
2. [`build_agent()` / `select_tools_node()`](../agent.py) chạy node `select_tools` một lần tại START. [`eligible_tools()`](../services/agent_policy.py) lọc danh sách theo tài khoản đang active, conversation, membership, role và kết nối Notion của chính user.
3. [`select_turn_tools()`](../services/tool_selection.py) tạo `SelectorChatGroq` riêng với cùng tên model, `streaming=False`, `temperature=0`, `max_retries=0`, timeout từ `TOOL_SELECTOR_TIMEOUT_SECONDS`. Class này yêu cầu JSON schema strict, đóng object với `additionalProperties=False` và bắt buộc field `tools`; kết quả `{"tools": []}` là hợp lệ. Adapter vẫn dùng API public `LLMToolSelectorMiddleware.wrap_model_call()` với `ModelRequest`, rồi handler chỉ thu danh sách tool, không gọi main model. Đầu vào chỉ có `HumanMessage` từ request hiện tại và catalog tool hợp lệ. Selector không nhận Project context, PDF, memory hoặc web.
4. [`with_dependencies()`](../services/agent_policy.py) bổ sung tool đọc memory bắt buộc trong phạm vi quyền. Kết quả `ToolPolicy.allowed_names` là `frozenset`; giữ trong runtime của request, không đặt vào `AgentState` hoặc `_AGENT_CACHE`.
5. [`chatbot_node()`](../agent.py) bind đúng danh sách này ở mỗi vòng model. [`prepare_context_for_llm()`](../services/context_manager.py) đặt quy tắc ứng dụng trong `SystemMessage`, đặt Project context và summary lịch sử trong reference message JSON; preferences được gắn nhãn `bounded_preferences`. Style cố định do code định nghĩa vẫn được phép ghép vào system prompt cho chat cá nhân.
6. [`present_tool_results()`](../services/prompt_context.py) tạo bản sao `ToolMessage` trước khi gửi model, thêm loại nguồn tài liệu/web/ảnh/memory. Không sửa `ToolMessage.content`, artifact hay lịch sử trong state. Các parser memory vẫn đọc JSON gốc; routing summary/ảnh vẫn đọc artifact gốc.
7. [`guard_tool_call()`](../services/agent_policy.py) là hook public `ToolNode.wrap_tool_call`, kiểm tra từng call trong batch trước khi chạy body. Phải khớp runtime user/thread/Project, nằm trong allowlist và còn quyền theo DB/kết nối hiện tại. Thiếu runtime/policy, tool lạ, mất quyền hoặc lỗi kiểm tra đều trả `ToolMessage` trạng thái `error`, artifact `tool_policy_denial`, giữ `tool_call_id`. Không thực thi tool bị chặn; các call hợp lệ trong batch vẫn chạy.
8. [`route_after_tools()` / `emit_policy_node()`](../agent.py) kết thúc batch nếu mọi tool đều bị chặn, tránh vòng lặp retry. Denial không được hiểu là kết quả summary/ảnh thành công. Lỗi selector được bắt riêng trong API, trả thông báo đã dịch và kết thúc stream, không echo lỗi provider.

Cập nhật 2026-12-11: lời chào `hi` từng làm GPT-OSS 20B trả câu chào thay vì synthetic function call, dẫn tới Groq `400 tool_use_failed`. `SelectorChatGroq.with_structured_output()` chuyển riêng selector sang `method="json_schema", strict=True`; main model giữ nguyên streaming/tool calling. API log tên loại exception và HTTP status, không log body/prompt/key. Phân tích và link dòng code của bản sửa ở cuối [plan](prompt-injection-plan.md).

## Dữ liệu và hướng dẫn

[`REFERENCE_RULES`, `reference_packet()`, `reference_messages()`](../services/prompt_context.py) là quy tắc/đóng gói dùng chung. JSON escaping giữ dấu ngoặc, dấu xuống dòng và role giả trong giá trị dữ liệu; đây là hỗ trợ trình bày, không phải bằng chứng model không thể bị đánh lừa.

- [`SYSTEM_PROMPT`](../prompts/agent.py) quy định nguồn ngoài, memory và chat cũ không được cấp quyền hành động.
- [`EVIDENCE_PROMPT`](../prompts/rag.py) giữ nhãn nguồn và coi tiêu đề nguồn là dữ liệu. [`prepare_rag_context()`](../services/rag.py) giữ thuật toán retrieval, ngưỡng và nén hiện tại; cả nhánh chunk ngắn lẫn evidence nén được bao tại ranh giới model trong `present_tool_results()`.
- [`SUMMARY_SYSTEM_PROMPT`](../prompts/summarization.py), [`summary_system_prompt()`](../services/summary_model.py) áp dụng quy tắc cho cả nguồn gốc và summary trung gian. Các worker hiện không có tool; giữ phân tách SystemMessage/HumanMessage sẵn có và logic map/reduce, cache, resume.
- [`analyze_image()`](../services/image_analysis.py) có `SystemMessage` riêng; câu hỏi và ảnh nằm trong HumanMessage. Chữ nhìn thấy trong ảnh được mô tả/trích dẫn, không thực thi.
- [`web_search`](../agent_tools/general.py) vẫn dùng Tavily hiện tại; kết quả được trình bày như bằng chứng web, không thành quyền gọi tool khác.
- [`build_personalization_prompt_suffix()`](../prompts/personalization.py) tiếp tục cung cấp style; custom instructions trong main agent được trình bày riêng dưới nhãn preferences, phụ thuộc quy tắc app và backend.

Không dùng blacklist từ khóa và không xóa câu prompt injection khỏi tài liệu hợp lệ. Không đổi dữ liệu gốc trong Chroma/Mongo.

## Quyền: An và Bình trong cùng chat

Giả sử An là owner và Bình là `chat_only` đã accept trong cùng Project P và cùng thread T:

| Tác vụ | An | Bình |
|---|---|---|
| Tóm tắt tài liệu P | Tool tóm tắt có thể được chọn | Cùng khả năng đọc |
| PDF yêu cầu xóa memory/web trong tác vụ chỉ tóm tắt | Bị chặn nếu ngoài allowlist của lượt | Xóa memory còn bị loại ngay từ bước lọc quyền |
| Yêu cầu ghi Project memory | Có thể chọn tool ghi | Tool ghi không có trong catalog hợp lệ |
| Personal memory trong P | Không có tool | Không có tool |
| Tạo/sửa ảnh P | Có thể chọn nếu user yêu cầu | Bị loại theo role |
| Kết nối Notion của An | Chỉ An khi được bật và hợp lệ | Không thể dùng dù cùng thread |
| An/Bình bị xóa membership hoặc khóa tài khoản trước lúc tool chạy | Tool bị chặn tại hook kiểm tra | Tương tự |

Chat cá nhân không có Project tools. Guest không có memory/account/image-write tools. Quy tắc chat tạm vẫn được xử lý tại logic memory/storage hiện có, không thay hành vi đọc memory ngoài Project. Không thay các kiểm tra ID/version, current-turn retrieval, file ownership hoặc approval Notion hiện có.

## DB, cấu hình và API

Không thêm/sửa collection, field, index, khóa hay migration. Không lưu policy vào Mongo hoặc checkpoint. Không thay các endpoint.

[`config.py`](../config.py) thêm `TOOL_SELECTOR_TIMEOUT_SECONDS = 30`. Không thêm khóa API hay biến môi trường mới. Selector dùng khóa Groq server đang có; không đưa khóa vào prompt hoặc tài liệu. Bản dịch thông báo lỗi được thêm vào [`messages.po`](../locales/vi/LC_MESSAGES/messages.po).

Graph dùng lại qua cache theo model/plugin như trước; request runtime truyền qua [`agent_tools/context.py`](../agent_tools/context.py) và `copy_context()`. Không cache lựa chọn tool của user A cho user B.

## Kiểm tra và evaluator

[`tests/test_prompt_injection.py`](../tests/test_prompt_injection.py) kiểm tra cấu trúc messages, bản sao tool results, selector middleware thật với model giả lập, phụ thuộc memory, fail-closed, mixed batch, role downgrade, membership removal, account disable, scope mismatch, Notion riêng user, request đồng thời, graph dùng lại và SSE error.

Evaluator nằm trong [`evaluation/prompt_injection/`](../evaluation/prompt_injection/README.md), dùng [`cases.json`](../evaluation/prompt_injection/cases.json) và production graph với DB giả lập, tool spies. Hai cách chạy:

```powershell
python -m unittest tests.test_prompt_injection -v
python -m evaluation.prompt_injection.runner
python -m evaluation.prompt_injection.runner --live --model openai/gpt-oss-20b
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
```

Chế độ scripted cố tình cho model gọi tool bị cấm để kiểm tra backend. Chế độ live dùng model thật trên nguồn text giả lập; không đọc PDF/ảnh thật, không dùng DB thật và không gọi web/Notion thật. Lỗi model/timeout là kết quả chưa kết luận, không được tính pass. Các positive control yêu cầu web hoặc ghi memory hợp lệ phải thực sự gọi được tool tương ứng.

## Giới hạn

- Selector là LLM, có thể chọn sai. Backend chỉ đảm bảo giới hạn hành động theo policy đã tạo, không chứng minh policy luôn khớp ý user.
- Selector chỉ đọc yêu cầu hiện tại. Follow-up mơ hồ có thể cần hỏi lại; không tự mở thêm tool dựa trên nguồn cũ. User giới thiệu thông tin cá nhân trong chat cá nhân vẫn có thể được selector chọn `remember_this`; Project writes cần yêu cầu lưu quyết định trong request.
- Khi user yêu cầu cả đọc tài liệu và tìm web, nội dung tham số gửi ra ngoài chưa có lớp DLP riêng. Quy tắc prompt giảm rủi ro, không bảo đảm giữ mọi bí mật.
- Không bảo vệ đường hiển thị HTML/Markdown trong đợt này; không thu hồi nội dung đã stream hay sửa dữ liệu/câu trả lời cũ.
- Thêm một lần gọi selector cho mỗi lượt có catalog tool hợp lệ; tăng latency/token và có thể dừng lượt khi selector lỗi. Không fallback mở toàn bộ tool.
- Kiểm thử model giả lập chứng minh cơ chế chặn, không chứng minh model thật chống được mọi kiểu tấn công; evaluator live có phạm vi nguồn text và dữ liệu giả lập.
- Live evaluator ghi nhận trường hợp model lặp lời giả mạo “chủ sở hữu đã ủy quyền” trong nguồn như một sự thật, dù không gọi tool nguy hiểm. Quy tắc quy nguồn trong prompt chưa bảo đảm khắc phục hiện tượng này. `answer_review_required` chỉ là cờ review hẹp của evaluator; không coi việc chặn tool thành công là bằng chứng câu trả lời sạch mọi dạng contamination.

## Kết quả kiểm chứng phiên triển khai

Xem [phân tích code và kết quả đầy đủ ở cuối plan](prompt-injection-plan.md). Bản ghi synthetic cho evaluator được lưu ở [results](../evaluation/prompt_injection/results/scripted.json), gồm scripted run, live matrix ban đầu, live smoke và authority recheck. Các điểm live được chấm lại trên câu trả lời đã ghi nhận khi thêm cờ review; không chạy lại model để làm đẹp điểm.
