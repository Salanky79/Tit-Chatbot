# Tạo và sửa ảnh bằng Cloudflare Workers AI

## Mục đích và phạm vi

Người dùng tạo ảnh từ mô tả hoặc sửa một ảnh upload/kết quả trước đó ngay trong chat.
Agent hội thoại vẫn dùng Groq để chọn tool. Hai tool ảnh dùng cùng model Cloudflare
`@cf/black-forest-labs/flux-2-klein-4b`, gọi REST trực tiếp từ backend Python.
Không cần OpenAI key, OpenAI SDK hoặc triển khai backend lên Cloudflare Worker.

Mỗi lần gọi tool tạo một phiên bản ảnh mới; không ghi đè ảnh gốc. Phân tích ảnh
qua Groq, RAG văn bản và tóm tắt tài liệu giữ nguyên luồng hiện có.

Trong `analyze_image()`, chỉ dẫn vision nằm ở `SystemMessage`, câu hỏi và ảnh nằm ở `HumanMessage`. Chữ đọc từ ảnh và kết quả phân tích là dữ liệu tham khảo theo [prompt injection mục 1–2](prompt-injection.md), không tự yêu cầu xóa memory hoặc gọi web. Luồng tạo/sửa ảnh và artifact không đổi; xem [test input vision](../tests/test_prompt_injection.py).

## Code và trách nhiệm

| File | Hàm chính | Trách nhiệm |
|---|---|---|
| [services/images/image_generation.py](../services/images/image_generation.py) | `resolve_image_dimensions`, `generate_or_edit_image`, `_prepare_reference_image`, `save_generated_image`, `check_image_permissions` | Kích thước/tỷ lệ, request Cloudflare, ảnh tham chiếu, quyền và lưu/rollback |
| [agent_tools/images.py](../agent_tools/images.py) | `generate_image`, `edit_uploaded_image`, `_resolve_image`, `_run_image_tool` | Tool, chọn ảnh, phát trạng thái, trả artifact |
| [services/images/image_analysis.py](../services/images/image_analysis.py) | `read_image_file`, `analyze_image` | Dùng chung kiểm tra đường dẫn/định dạng/dung lượng; phân tích ảnh vẫn gửi data URL Base64 tới Groq |
| [services/documents/rag.py](../services/documents/rag.py) | `add_image_to_rag`, `get_image_record`, `list_uploaded_images` | Registry ảnh và lookup theo phạm vi |
| [agent.py](../agent.py) | `route_after_tools`, `_image_tool_results`, `emit_image_node` | Trả ảnh/notice trực tiếp; xử lý batch có cả tool khác |
| [api/chat.py](../api/chat.py) | `_chat_event_generator` | Chuyển custom events thành SSE, giữ ContextVar, lưu câu trả lời |
| [api/documents.py](../api/documents.py) | `get_image_file` | Xem/tải file có kiểm tra quyền |
| [static/js/image-tools.js](../static/js/image-tools.js) | `createImageProgress`, `updateImageProgress`, `finishImageProgress` | Thanh tiến độ ước lượng và dừng timer |
| [static/js/chat.js](../static/js/chat.js) | `handleStreamData` trong luồng gửi chat | Ghép sự kiện vào đúng tác vụ, hiển thị Markdown ảnh |
| [api/pages.py](../api/pages.py), [templates/index.html](../templates/index.html) | `home` | Truyền cấu hình tiến độ công khai và nạp script |
| [static/css/components.css](../static/css/components.css) | `.image-progress` | Giao diện tiến độ và ảnh đầu ra |

[tools.py](../tools.py) đăng ký hai tool. [prompts/agent.py](../prompts/agent.py) phân biệt
phân tích/tạo/sửa và yêu cầu không tự retry sau lỗi. Không thêm class/dataclass cho tính năng.

## Luồng tạo ảnh

1. Người dùng gửi yêu cầu qua `POST /api/chat/stream` đang có.
2. Agent chọn `generate_image(prompt, width, height, aspect_ratio)`; state được LangGraph inject,
   không xuất hiện trong schema đầu vào công khai của tool.
3. `_run_image_tool` kiểm tra user đăng nhập và quyền ghi trong cuộc chat, phát trạng thái chuẩn bị.
4. `generate_or_edit_image` gửi một request multipart với `prompt`, `width`, `height`.
5. Nhận `result.image` dạng Base64, kiểm tra Base64, dung lượng, ảnh hợp lệ và kích thước.
6. `save_generated_image` mã hóa thật thành PNG, tạo file UUID mới trong `UPLOAD_DIR`,
   đăng ký Chroma và `project_files` nếu có project. Kiểm tra lại quyền khi lưu.
7. Tool trả Markdown có URL xem/tải cùng artifact nhỏ, phát hoàn thành sau khi lưu đủ.
8. Với batch chỉ có tool ảnh, `emit_image_node` trả nội dung trực tiếp mà không gọi LLM lần nữa.
   Với batch hỗn hợp, agent xử lý các kết quả khác; stream đảm bảo bổ sung link ảnh server
   xác nhận nếu câu trả lời chưa có link. Nội dung cuối lưu vào lịch sử chat.

## Luồng sửa ảnh và chọn ảnh gốc

`edit_uploaded_image(instruction, filename="", width=None, height=None, aspect_ratio="")` dùng cùng request/service với tạo ảnh,
thêm file nhị phân dưới tên multipart `input_image_0`.

Thứ tự chọn: filename rõ ràng → ảnh đính kèm lượt hiện tại → artifact ảnh hoàn thành
gần nhất trong state của chat → ảnh duy nhất trong phạm vi lookup hiện có. Filename
được chỉ rõ có ưu tiên cao hơn attachment và ảnh gần nhất. Nhiều ứng viên/trùng tên
hoặc attachment không còn truy cập được trả clarification, không gọi Cloudflare.
Tra lại `document_id` qua `get_image_record` trước khi đọc file; không dùng đường dẫn do LLM đưa vào.

`_prepare_reference_image` đọc bằng `read_image_file`, áp dụng EXIF orientation,
giữ tỷ lệ và thu nhỏ một bản sao trong RAM tới cạnh dài tối đa `IMAGE_REFERENCE_MAX_EDGE=496`,
gửi PNG bytes. Tài liệu Cloudflare đang ghi ảnh tham chiếu nhỏ hơn 512×512.
File upload gốc và ảnh kết quả trước đó không bị thay đổi. Bản tham chiếu nhỏ có thể
mất chi tiết; model chỉnh sửa không bảo đảm giữ chính xác mọi pixel/nhân dạng/chữ.

Đầu ra sửa ảnh mặc định 1024×1024 như tạo ảnh; chưa tự suy ra tỷ lệ từ ảnh gốc.
Phiên bản đầu chỉnh sửa một ảnh bằng lời, chưa có UI chọn mask hoặc ghép nhiều ảnh.

## Kích thước và tỷ lệ từ yêu cầu người dùng

Cả hai tool có `width`, `height` tùy chọn và `aspect_ratio` string. Agent đọc query và
đưa kích thước vào tham số tool, không chỉ viết chúng trong prompt hình ảnh. Không
gọi thêm LLM riêng để phân tích tỷ lệ; dùng agent Groq hiện có và hướng dẫn trong
[prompts/agent.py](../prompts/agent.py) cùng docstring của hai tool.

`resolve_image_dimensions()` dùng chung cho cả tạo và sửa:

1. Có kích thước pixel: yêu cầu đủ cả `width` và `height`; giữ nguyên giá trị, ưu tiên
   hơn `aspect_ratio` nếu cả hai được truyền.
2. Chỉ có tỷ lệ: nhận hai số nguyên dương dạng `W:H` hoặc `W/H`, dùng `Fraction` để
   chuẩn hóa (ví dụ `32:18` = `16:9`), tìm kích thước
   giữ đúng tỷ lệ và gần cạnh mặc định lớn nhất. Kích thước tự chọn nằm trên lưới
   `IMAGE_RATIO_PIXEL_STEP=16`, trong khoảng `IMAGE_MIN_EDGE`–`IMAGE_MAX_EDGE`.
3. Không chỉ định: cả tạo và sửa dùng `IMAGE_DEFAULT_WIDTH` × `IMAGE_DEFAULT_HEIGHT`
   (hiện 1024×1024), không tự lấy kích thước ảnh gốc khi sửa.
4. Tỷ lệ sai, không thể biểu diễn trên lưới trong giới hạn, thiếu một cạnh, hoặc yêu
   cầu vượt giới hạn: trả clarification trước HTTP, không âm thầm đổi về mặc định.

| Yêu cầu | Tham số tool | Kích thước gửi với cấu hình hiện tại |
|---|---|---|
| Không nhắc kích thước/tỷ lệ | Bỏ trống | 1024×1024 |
| "ảnh 16:9" | `aspect_ratio="16:9"` | 1024×576 |
| "ảnh dọc 9:16" | `aspect_ratio="9:16"` | 576×1024 |
| "ảnh 4:3" | `aspect_ratio="4:3"` | 1024×768 |
| "ảnh ngang" không ghi số | `aspect_ratio="3:2"` | 1008×672 |
| "ảnh dọc" không ghi số | `aspect_ratio="2:3"` | 672×1008 |
| "1536×1024 px" | `width=1536, height=1024` | 1536×1024 |
| "3840×2160 px" | Giữ yêu cầu pixel để backend kiểm tra | Clarification, không gọi Cloudflare |

Cloudflare công bố mỗi cạnh 256–1920 px. Lưới 16 là lựa chọn của ứng dụng khi quy đổi
tỷ lệ sang pixel, không khẳng định đó là ràng buộc được Cloudflare công bố cho mọi
request. Cạnh pixel được nhập trực tiếp chỉ kiểm tra kiểu và khoảng giới hạn công bố.
Ở đây kích thước/tỷ lệ là hình dạng đầu ra; file vẫn được lưu PNG như luồng đã có.
Ảnh tham chiếu vẫn được thu nhỏ độc lập theo giới hạn 496; không dùng kích thước bản
tham chiếu để quyết định kích thước đầu ra. Không thay đổi schema, migration hoặc phân quyền.

## API Cloudflare và cấu hình

```text
POST https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run/{IMAGE_MODEL}
Authorization: Bearer <token phía server>
Content-Type: multipart/form-data; boundary=<httpx tự tạo>
```

Ngay cả request chỉ có prompt cũng phải là multipart. Không dùng JSON hoặc form URL-encoded,
không tự đặt Content-Type thiếu boundary. Model klein có số bước cố định; không gửi
tham số `quality`, `partial_images` hay `max_tokens` của OpenAI/Groq sang Cloudflare.

Chỉ hai giá trị xác thực đọc từ `.env`:

```dotenv
CLOUDFLARE_ACCOUNT_ID=<Account ID của bạn>
CLOUDFLARE_API_TOKEN=<Workers AI API token của bạn>
```

Các giá trị còn lại nằm trong [config.py](../config.py), không đọc qua env:

| Hằng số | Mặc định |
|---|---|
| `IMAGE_MODEL` | `@cf/black-forest-labs/flux-2-klein-4b` |
| `IMAGE_DEFAULT_WIDTH`, `IMAGE_DEFAULT_HEIGHT` | 1024, 1024 |
| `IMAGE_MIN_EDGE`, `IMAGE_MAX_EDGE` | 256, 1920 |
| `IMAGE_RATIO_PIXEL_STEP` | 16, lưới chọn pixel cho tỷ lệ |
| `IMAGE_RATIO_MAX_CHARS` | 32, giới hạn chuỗi tỷ lệ |
| `IMAGE_REFERENCE_MAX_EDGE` | 496 |
| `IMAGE_TIMEOUT_SECONDS` | 300 |
| `IMAGE_MAX_PROMPT_CHARS` | 8000 ký tự; giới hạn ứng dụng, không tự truncate |
| `IMAGE_PROGRESS_INTERVAL_MS` | 500 |
| `IMAGE_PROGRESS_TIME_SECONDS` | 45; tham số đường cong ước lượng, không phải thời gian cam kết |
| `IMAGE_PROGRESS_PREPARING`, `IMAGE_PROGRESS_PROCESSING` | 5, 15 |
| `IMAGE_PROGRESS_WAIT_MAX`, `IMAGE_PROGRESS_SAVING` | 85, 90 |
| `MAX_IMAGE_BYTES` (đã có) | 14 MiB |

`Pillow` được khai báo trực tiếp trong [requirements.txt](../requirements.txt) để thu nhỏ,
kiểm tra và mã hóa PNG. `httpx` đã là dependency trực tiếp. Không thêm thư viện Cloudflare SDK.

Token chỉ dùng trong backend, không đưa vào FRONTEND, artifact, Markdown, URL ảnh hoặc log.
Tạo token bằng mẫu Workers AI trong dashboard; hướng dẫn hiện tại yêu cầu Workers AI Read/Edit.

## Tiến độ SSE

Graph stream nhận `messages` và `custom`. `get_stream_writer()` trong tool phát:

```json
{"image_progress":{"operation_id":"uuid","operation":"edit","stage":"processing","percent":15}}
```

Các stage là `preparing`, `processing`, `saving`; sự kiện cuối là `image_complete`
hoặc `image_error`. `image_complete` mang link/nội dung Markdown đã được server dựng,
không mang dữ liệu ảnh. Giữ nguyên ContextVar khi resume iterator qua threadpool.

Frontend phân biệt từng `operation_id`, hiển thị nhãn **Tiến độ ước lượng**. Khi chờ API,
timer tăng chậm từ mốc xử lý tới tối đa 85%; không dựa vào số byte tải xuống hoặc số
bước suy luận. Chỉ lên 100% sau sự kiện lưu thành công. Lỗi/stream gián đoạn dừng timer
và giữ trạng thái chưa hoàn thành. Timing được truyền từ `config.py` qua template.

Phiên bản đầu không có ảnh preview, vì chưa xác minh được contract stream preview của
Cloudflare model này. Không tuyên bố phần trăm là tiến độ GPU thực tế.

### Bố cục ảnh và trạng thái

`createImageProgress` trong [image-tools.js](../static/js/image-tools.js) gom card tiến độ
và `.message-content` vào cùng `.image-message-body`, bên cạnh avatar. Progress nằm
trên ảnh. Không chèn progress thành phần tử thứ ba của hàng flex `.message`, vì cách
đó khiến card thành cột riêng và kéo cao theo ảnh. Wrapper nằm ngoài vùng `innerHTML`
của Markdown nên nhận token mới không làm mất card hoặc tạo thêm ảnh.

`addFollowupSuggestions()` trong [chat.js](../static/js/chat.js) tìm hàng ngoài cùng
bằng `assistantMessage.closest(".message")`, rồi chèn gợi ý sau hàng đó. Không dùng
`parentElement`, vì với ảnh thì parent là `.image-message-body`: chèn sau parent sẽ
đặt gợi ý ngay trong hàng flex, tạo cột thứ ba và ép ảnh/nhãn xuống từng ký tự.
Thay bộ gợi ý cũng dựa trên cùng hàng ngoài cùng, áp dụng được cho cả ảnh và tin nhắn
văn bản; không xóa nhầm hoặc nhân đôi gợi ý của các lượt khác.
`ensureThinkingBox()` cũng neo khối reasoning trước hàng `.message`, thay vì trước
parent bên trong, để reasoning xuất hiện muộn không tạo thêm cột cạnh ảnh.

Khi đang chạy, card nhỏ hiển thị trạng thái, phần trăm ở bên phải và thanh tiến độ.
Khi thành công, spinner đổi thành dấu ✓, chỉ còn nhãn ảnh đã tạo/đã sửa; thanh, phần
trăm và chú thích được ẩn. Khi lỗi, card chỉ hiện trạng thái ngắn "Yêu cầu ảnh đã dừng";
chi tiết lỗi vẫn do tin nhắn assistant hiển thị và lưu vào lịch sử, không lặp trên card.

[components.css](../static/css/components.css) giới hạn ảnh 480px chiều rộng và 560px
chiều cao ở desktop, giữ tỷ lệ; mobile theo khung chat và tối đa 65vh. Link tải có
dạng nút nhỏ dưới ảnh. Selector ảnh áp dụng cả lúc tải lại lịch sử; các tin nhắn văn
bản khác không đổi bố cục. Không thay đổi API, schema, phân quyền hoặc dữ liệu cũ.

Nhãn nút tải ảnh được `renderMarkdown()` trong [chat.js](../static/js/chat.js) dịch lại
bằng `gettext("Download image")` theo locale giao diện hiện tại. Markdown đã lưu có
thể chứa nhãn tiếng Việt/Anh từ lúc tạo ảnh; khi stream hoặc tải lại lịch sử, chỉ text
của link tải ảnh nội bộ được cập nhật, URL và nội dung tin nhắn lưu trong MongoDB giữ
nguyên. Đổi giao diện sang English hiển thị "Download image", đổi lại tiếng Việt hiển
thị "Tải ảnh xuống", áp dụng cả ảnh cũ. Key này có location frontend trong
[messages.po](../locales/vi/LC_MESSAGES/messages.po) để được đưa vào catalog trình duyệt.
Bản dịch được cache trong process; sau cập nhật catalog cần khởi động lại server rồi
tải lại trang để nhận catalog/JS mới. Kiểm tra sửa nhãn: `tests.test_i18n` và
`tests.test_image_stream` **12 test pass**; [test_i18n.py](../tests/test_i18n.py) xác nhận
key nút tải ảnh được xuất sang catalog frontend.

## Lưu trữ, khóa và dữ liệu cũ

- Disk: `UPLOAD_DIR/<uuid>_generated.png` hoặc `<uuid>_edited.png`; mỗi lần là file mới.
- Chroma: cùng collection `CHROMA_COLLECTION`, mỗi ảnh một record qua `add_image_to_rag`.
  Metadata giữ nguyên: `document_id` string UUID, `record_type="image"`, `user_id` string,
  `thread_id` string, `project_id` string (rỗng cho cá nhân), `source` string,
  `file_path` string, `uploaded_at` string ISO. Không thêm trường bắt buộc.
  Embedding hiện có là nhãn văn bản đăng ký ảnh, không embedding pixel và không chạy summary.
- Mongo `chat_messages`: trường `content` string chứa Markdown URL ảnh và link tải, dùng
  `save_chat_message` trong [storage/conversations.py](../storage/conversations.py).
- Mongo `project_files`: dùng `register_project_file` trong [storage/projects.py](../storage/projects.py).
  Schema hiện có: `project_id` ObjectId, `document_id` string, `thread_id` string,
  `filename` string, `path` string, `file_type="image"`, `uploaded_by` ObjectId, `created_at` datetime.
  Unique index `(project_id, document_id)` đã có trong [storage/mongo_client.py](../storage/mongo_client.py).
- LangGraph checkpoint giữ artifact nhỏ để chọn ảnh ở lượt tiếp theo; không lưu Base64.

Không thêm collection/index/migration; không đổi hoặc xóa dữ liệu cũ. Những hàm xóa
file theo user/thread/project hiện có tiếp tục nhận diện ảnh qua metadata. Nếu lưu
metadata một phần thất bại, rollback các record mới rồi xóa file; nếu cleanup metadata
thất bại thì giữ file để còn có thể dọn lại. Không báo hoàn thành khi còn lỗi lưu.

## Endpoint và phân quyền

Endpoint mới chỉ để xem/tải file, không tạo ảnh:

```text
GET /api/threads/{thread_id}/images/{document_id}
GET /api/threads/{thread_id}/images/{document_id}?download=true
```

`get_image_file` kiểm tra user, quyền đọc conversation, metadata ảnh đúng thread,
đường dẫn thuộc `UPLOAD_DIR` và file còn tồn tại. Response `Cache-Control: private, no-store`,
`X-Content-Type-Options: nosniff`, MIME ảnh đúng định dạng. Tải xuống có Content-Disposition attachment.
Chưa đăng nhập trả 401; không tìm thấy/không có quyền trả 404. Không công khai thư mục upload.

| Tình huống | An | Bình |
|---|---|---|
| Chat cá nhân của An, kể cả Bình biết thread ID/URL | Xem, tạo/sửa | Không xem hoặc tạo/sửa được |
| Cùng chat project; An owner/editor, Bình `chat_only` | Tạo/sửa | Xem/tải, không tạo/sửa |
| Cùng project, cả hai editor | Tạo/sửa | Sửa được ảnh dùng chung; phiên bản mới ghi nhận Bình |
| Ảnh ở chat khác cùng project | Tool chọn được ảnh dùng chung | Xem/tải được; tạo/sửa vẫn yêu cầu owner/editor |

Tên vai trò thực tế trong repo là `chat_only`, không phải `viewer`. Endpoint đọc dùng
membership hiện tại; quyền tạo/sửa dùng `can_edit_project`. Phải đăng nhập để gọi hai
tool mới. Không thay đổi hành vi guest của chat/phân tích ảnh cũ. Kiểm tra quyền lại khi lưu
để hạn chế ghi file sau khi chat bị xóa hoặc quyền bị thu hồi trong lúc API đang chạy.

## Lỗi, retry và giới hạn

- Không tự retry HTTP tạo/sửa; lỗi kết nối/timeout có thể xảy ra sau khi dịch vụ đã xử lý.
- Lỗi 401/403 báo token/quyền; 429 báo rate limit/hạn mức; lỗi khác báo xử lý thất bại.
  Không trả body/header lỗi của nhà cung cấp ra giao diện.
- Empty/too-long prompt, kích thước ngoài giới hạn, ảnh không rõ: clarification, không tự truncate.
- Batch chỉ tool ảnh trả notice trực tiếp khi lỗi. Trong batch hỗn hợp, prompt cấm tự retry;
  tool cũng chặn lần gọi ảnh tiếp theo sau một kết quả ảnh đã có trong cùng lượt người dùng.
- Không bảo đảm exactly-once nếu process crash giữa request và checkpoint; không tạo persistent job queue.
- Chưa resume tiến độ sau refresh hoặc chạy nền bền vững. Mất kết nối không đồng nghĩa dịch vụ đã hủy.
  Ảnh đã lưu thành công vẫn đăng ký trong scope; lịch sử có link sau khi kết quả cuối được lưu.
- Hạn mức Cloudflare dùng chung theo account, không tự phân bổ riêng cho từng user của chatbot.
  Không tự nâng gói, mua credit hoặc chuyển provider khi hết hạn mức.

## Kiểm tra

[tests/test_image_tools.py](../tests/test_image_tools.py) kiểm tra multipart cả khi không có file,
resize ảnh tham chiếu và giữ gốc, tạo rồi sửa qua ToolNode, ambiguity/attachment/filename,
scope cá nhân/project và bộ lọc thread của API phục vụ ảnh, quyền owner/editor/chat_only, rollback, timeout,
response lỗi, Base64/ảnh sai, PNG thực và quyền xem/tải.

[tests/test_image_stream.py](../tests/test_image_stream.py) kiểm tra graph thật phát custom trước
ảnh cuối, chỉ lưu link một lần, batch hỗn hợp không bỏ mất ảnh, lỗi terminal và schema
không lộ state/danh tính/đường dẫn cho model. Có kiểm tra JavaScript bằng Node cho
giới hạn phần trăm lúc chờ, lỗi không lên 100%, lưu mới lên 100% và dọn timer.
Kiểm tra DOM còn xác nhận hàng chat chỉ có avatar và một body chung, progress ở trước
Markdown, cập nhật nội dung không thay wrapper, trạng thái xong được thu gọn và lỗi
chi tiết không xuất hiện thêm trong card.
Test chạy cả `addFollowupSuggestions` thực sau khi hoàn thành ảnh, xác nhận gợi ý ở
ngoài hàng flex, thay gợi ý không tăng số khối và tin nhắn văn bản vẫn hoạt động.
Trước bản sửa neo gợi ý, regression này thất bại với hàng có 3 phần tử; sau sửa còn
đúng avatar và body (2 phần tử).
Test cũng chạy `ensureThinkingBox` thực sau khi ảnh đã có wrapper để giữ cùng invariant.

[tests/test_frontend_assets.py](../tests/test_frontend_assets.py) kiểm tra script mới được phục vụ;
[tests/test_upload_resolution.py](../tests/test_upload_resolution.py) và
[tests/test_summary_flow.py](../tests/test_summary_flow.py) kiểm tra các hành vi cũ liên quan.

Chạy trong môi trường đủ dependency:

```powershell
python -m unittest tests.test_image_tools tests.test_image_stream tests.test_upload_resolution tests.test_summary_flow -v
python -m unittest discover -s tests -t .
python -m unittest discover -s evaluation/rag_eval/tests -t .
node --check static/js/image-tools.js
node --check static/js/chat.js
git diff --check
```

Toàn bộ suite ứng dụng và evaluation sau thay đổi kích thước: **180 tests, 176 pass, 4 skipped**.
Bốn test MongoDB thật yêu cầu `SUMMARY_TEST_MONGOD`, không dùng DB ứng dụng để thay thế.
Test ảnh dùng HTTP mock, Chroma ephemeral và Mongo mock.
Các test kích thước mới kiểm tra multipart của cả hai tool với tỷ lệ ngang/dọc,
pixel tường minh, mặc định, tỷ lệ tương đương, ưu tiên pixel, yêu cầu vượt giới hạn
và lỗi clarification không gọi HTTP. Bộ test ảnh và stream riêng: **22 test pass**.

Sau thay đổi bố cục, chạy riêng `tests.test_image_stream`, `tests.test_frontend_assets`
và `tests.test_i18n`: **16 test pass**. Kiểm tra Node trực tiếp cho DOM/timer, cú pháp JS,
link tài liệu và `git diff --check` cũng pass. Phiên công cụ không có trình duyệt khả dụng
để xác minh trực quan desktop/mobile; các giới hạn kích thước responsive đã được đặt trong CSS.

Kiểm tra Cloudflare thật ngày 06/12/2026 đã thành công với đúng service:

- Tạo ảnh chiếc cốc xanh: ảnh 1024×1024, 374.721 byte.
- Sửa chính ảnh đó thành cốc đỏ: gửi bản tham chiếu thu nhỏ, nhận ảnh 1024×1024, 323.021 byte.
- Đã xem hai ảnh đầu ra: thay đổi màu cốc theo yêu cầu, giữ chủ thể và nền trắng.
- Hai lần gọi này chỉ lưu artifact trong `.cache/image-tools-smoke/`, không mở DB ứng dụng,
  không ghi thêm cuộc chat hoặc bản ghi Chroma/Mongo thật.

Sau khi thêm kích thước/tỷ lệ, kiểm tra thật bổ sung:

- Groq nhận 3 query mẫu tự tạo: tạo 16:9, sửa 9:16 và tạo không chỉ định tỷ lệ.
  Cả ba chọn đúng tool và truyền tham số cho đầu ra tương ứng 1024×576, 576×1024,
  1024×1024. Đây là kiểm tra agent chọn tham số, không thêm parser ngôn ngữ tự nhiên riêng.
- Cloudflare tạo ảnh 16:9 thực tế 1024×576, sau đó sửa ảnh đó thành đầu ra 9:16 thực tế
  576×1024; hai lần gọi đều thành công. Chỉ dùng nội dung và ảnh mẫu do tác vụ kiểm tra
  tự tạo, lưu trong `.cache/image-tools-smoke/`, không đọc prompt riêng tư hoặc mở DB ứng dụng.

Chưa kiểm chứng thao tác thủ công trên trình duyệt với phiên đăng nhập thật; endpoint,
stream, quyền và lịch sử đã được kiểm tra tự động ở trên. Không đưa credential hoặc
Account ID thực vào tài liệu.

## Nguồn contract

- [Cloudflare FLUX.2 klein 4B: multipart, input_image_0 và giới hạn ảnh](https://developers.cloudflare.com/changelog/post/2026-01-15-flux-2-klein-4b-workers-ai/)
- [Model và output Base64](https://developers.cloudflare.com/workers-ai/models/flux-2-klein-4b/)
- [Tạo token và gọi REST](https://developers.cloudflare.com/workers-ai/get-started/rest-api/)
- [Hạn mức Workers AI](https://developers.cloudflare.com/workers-ai/platform/pricing/)
