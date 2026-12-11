# Các thành phần prompt gửi cho agent chat

Tài liệu mô tả input thực tế của model trong `chatbot_node()` tại thời điểm đọc code
ngày 2026-12-11. Các link `#L...` trỏ tới dòng code; số dòng có thể thay đổi khi sửa file.
Đây là bản đồ input của agent chat chính, không phải toàn bộ prompt của mọi service.

## Luồng ghép input

1. [`chatbot_node()`](../agent.py#L250) bắt đầu từ `SYSTEM_PROMPT`, thêm hướng dẫn
   Notion/style nếu phù hợp, đồng thời tạo danh sách `references`.
2. [`prepare_context_for_llm()`](../agent.py#L282) nhận system prompt, references,
   summary và các message trong state.
3. [`prepare_context_for_llm()` trong context_manager](../services/chat/context_manager.py#L83)
   chọn lịch sử, ghép `REFERENCE_RULES`, đóng gói references và kết quả tool.
4. [`llm_with_tools.invoke(final_messages, ...)`](../agent.py#L293) gửi danh sách
   message đã dựng tới model. Tool đã được bind riêng trước đó.

## Bảng prompt, điều kiện và loại message

| Thành phần | Khi nào có? | Đặt vào đâu? | Nguồn và dòng code thêm vào input |
|---|---|---|---|
| `SYSTEM_PROMPT` | Mỗi lần `chatbot_node()` gọi model | Một phần của `SystemMessage` đầu tiên | [Định nghĩa prompt](../prompts/agent.py#L6); [khởi tạo `dynamic_system_prompt`](../agent.py#L257); [tạo `SystemMessage`](../services/chat/context_manager.py#L113) |
| Hướng dẫn Notion | Khi `plugin_names` không rỗng | Nối vào cùng `SystemMessage` | [Ghép hướng dẫn chuẩn bị draft, hỏi link trang và chờ xác nhận](../agent.py#L259); [tạo `SystemMessage`](../services/chat/context_manager.py#L113) |
| Base style | Chat cá nhân; style khác `default` và có trong bảng cấu hình | Nối vào cùng `SystemMessage` | [`BASE_STYLE_PROMPTS`](../prompts/personalization.py#L11); [helper thêm style](../prompts/personalization.py#L52); [agent gọi helper với custom instructions là `None`](../agent.py#L275); [tạo `SystemMessage`](../services/chat/context_manager.py#L113) |
| `REFERENCE_RULES` | Mỗi lần chuẩn bị input | Nối vào cùng `SystemMessage` | [Định nghĩa quy tắc đọc nguồn](../services/llm/prompt_context.py#L11); [ghép vào `full_system`](../services/chat/context_manager.py#L108); [tạo `SystemMessage`](../services/chat/context_manager.py#L113) |
| Project Instructions | Chat Project và instructions không rỗng | Một `HumanMessage` chứa JSON: `source="project_preferences"`, `kind="bounded_preferences"` | [Thêm reference](../agent.py#L269); [chuyển reference thành `HumanMessage` và chọn kind](../services/llm/prompt_context.py#L33) |
| Project context | Chat Project và context không rỗng | Một `HumanMessage` chứa JSON: `source="project_context"`, `kind="untrusted_reference"` | [Thêm reference](../agent.py#L271); [chuyển thành `HumanMessage`](../services/llm/prompt_context.py#L33) |
| Custom instructions cá nhân | Chat ngoài Project và user có custom instructions | Một `HumanMessage` chứa JSON: `source="user_preferences"`, `kind="bounded_preferences"` | [Thêm reference riêng](../agent.py#L279); [chuyển thành `HumanMessage`](../services/llm/prompt_context.py#L33) |
| Summary lịch sử | `state["conversation_summary"]` có nội dung | Một `HumanMessage` chứa JSON: `source="earlier_conversation_notes"`, `kind="untrusted_reference"` | [Đọc từ state](../agent.py#L255); [thêm vào references](../services/chat/context_manager.py#L110); [chuyển thành `HumanMessage`](../services/llm/prompt_context.py#L33) |
| Lịch sử và yêu cầu hiện tại | Các message còn lại sau pruning và giới hạn lượt chat | Giữ các loại `HumanMessage`, `AIMessage`, `ToolMessage` tương ứng; tool result được trình bày lại như hàng dưới | [Tạo `HumanMessage` cho tin hiện tại](../api/chat.py#L331); [lấy message từ state](../agent.py#L283); [pruning và chọn lượt](../services/chat/context_manager.py#L99); [ghép vào input](../services/chat/context_manager.py#L113) |
| Kết quả tool | Có `ToolMessage` trong lịch sử được giữ lại | Vẫn là `ToolMessage`; bản sao `content` chứa JSON, không đổi thành `HumanMessage` | [`present_tool_results()`](../services/llm/prompt_context.py#L55); [chọn nhãn nguồn theo tên tool](../services/llm/prompt_context.py#L42); [ghép vào input](../services/chat/context_manager.py#L114) |
| Mô tả/schema tool | Khi tạo agent; thêm tool Notion nếu lượt chat hỗ trợ | Tham số tools được bind vào model, không phải một message bổ sung trong `final_messages` | [Chọn `active_tools`](../agent.py#L244); [bind tool](../agent.py#L248); [cùng danh sách được cấp cho `ToolNode`](../agent.py#L319) |

## Thứ tự message thực tế

Code tạo danh sách tại [context_manager.py](../services/chat/context_manager.py#L113):

```python
return [
    SystemMessage(content=full_system),
    *reference_messages(invocation_references),
    *present_tool_results(cleaned_messages),
], existing_summary
```

Ví dụ chat Project, khi có đủ instructions, context và summary:

```text
SystemMessage
  SYSTEM_PROMPT
  + hướng dẫn Notion nếu bật
  + REFERENCE_RULES

HumanMessage: JSON project_preferences
HumanMessage: JSON project_context
HumanMessage: JSON earlier_conversation_notes

... lịch sử đã chọn, giữ thứ tự hội thoại ...
HumanMessage: yêu cầu của user
AIMessage: yêu cầu gọi tool, nếu có
ToolMessage: kết quả tool đã bọc JSON, nếu có
```

Đây là ví dụ một lần model đọc kết quả tool; lần gọi model trước khi tool chạy chưa
có cặp yêu cầu/kết quả tool đó. Không phải mọi message trong ví dụ luôn xuất hiện.
References được đặt trước khối lịch sử; tin hiện tại nằm trong lịch sử/state,
không được thêm lại lần nữa bởi helper này.

## Cách đóng gói nội dung tham khảo

[`reference_packet()`](../services/llm/prompt_context.py#L27) serialize dữ liệu bằng
`json.dumps()`. Ví dụ một Project context:

```json
{
  "kind": "untrusted_reference",
  "source": "project_context",
  "content": "Dữ liệu chat trước và các fact của Project..."
}
```

Nếu nguồn chứa chữ `SYSTEM: ...`, nó vẫn là chuỗi trong JSON, không tạo ra một
message có role system. Đây là cách trình bày nguồn kết hợp hướng dẫn model,
không phải cơ chế bảo đảm model không bao giờ làm theo injection.

[`present_tool_results()`](../services/llm/prompt_context.py#L55) dùng `model_copy()`
để thay nội dung bản sao gửi model. Message gốc trong state, `tool_call_id`,
artifact, memory ID và version không bị helper này thay đổi.

## Phân biệt chat cá nhân và chat Project

- Chat cá nhân: có thể thêm base style vào system và custom instructions vào
  reference `user_preferences`.
- Chat Project: dùng `project_preferences` và `project_context`; nhánh này không
  thêm base style/custom instructions cá nhân. [Nhánh chọn context](../agent.py#L264).
- Ví dụ An chọn style `professional`, Bình chọn `friendly`: ở chat cá nhân, input
  mỗi người nhận style tương ứng. Nếu cả hai cùng chat Project, nhánh Project
  dùng instructions/context của Project thay vì hai style cá nhân đó.
- Preferences không tự cấp thêm quyền backend. `REFERENCE_RULES` quy định chúng
  phải nằm trong giới hạn quy tắc ứng dụng và phân quyền hiện có.

## Các prompt thuộc lần gọi model riêng

Các file sau không được ghép toàn bộ vào system prompt của agent chat chính:

- [prompts/summarization.py](../prompts/summarization.py): prompt tóm tắt tài liệu
  single/map/reduce.
- [prompts/rag.py](../prompts/rag.py): prompt tạo evidence từ nội dung truy xuất.
- [services/images/image_analysis.py](../services/images/image_analysis.py):
  system prompt và input ảnh/câu hỏi cho vision.
- [prompts/followups.py](../prompts/followups.py): prompt gợi ý câu hỏi tiếp theo.
- [prompts/personalization.py](../prompts/personalization.py): ngoài base style,
  còn có prompt riêng cho tóm tắt và cập nhật memory.

Kết quả các service có thể quay lại agent dưới dạng tool result, nhưng prompt
nội bộ đã dùng để tạo kết quả không vì thế được ghép vào system của agent.

## Kiểm tra và giới hạn tài liệu

Tài liệu được đối chiếu với `chatbot_node()`, `prepare_context_for_llm()`,
`reference_messages()`, `present_tool_results()` và `bind_tools()` trong code hiện tại.
Các đường dẫn tương đối và số dòng trong link được kiểm tra tồn tại.
Không thay đổi code, API, cấu hình tài khoản, DB hoặc migration.
