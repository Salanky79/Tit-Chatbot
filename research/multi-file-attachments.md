# Chọn và gửi nhiều ảnh/tài liệu trong một lượt chat

## Mục đích và hành vi

Cửa sổ chọn file cho phép chọn nhiều tệp có định dạng khác nhau trong cùng lần chọn: PDF, DOCX, TXT, MD, PY, CSV, JPG, JPEG, PNG và WEBP. Người dùng có thể chọn bổ sung, bỏ từng tệp rồi gửi một câu hỏi chung. Frontend upload tuần tự; không upload song song và không ghép nhiều file vào một request multipart.

## Code và luồng xử lý

1. [templates/index.html](../templates/index.html), input `fileInput`, dùng `multiple` và giữ danh sách `accept` hiện có.
2. [static/js/chat.js](../static/js/chat.js), `uploadFile()`, thêm các đối tượng `{file, result}` vào `pendingFiles`. `showPendingAttachments()` tạo chip cho mỗi tệp và nút bỏ riêng; `clearPendingAttachment()` dọn danh sách khi đổi ngữ cảnh. Không cho chọn/bỏ tệp trong lúc đang gửi. [static/css/chat.css](../static/css/chat.css), `#attachmentPreview`, cho các chip xuống dòng.
3. `sendMessage()` chụp danh sách tại lúc bấm gửi và lưu user/thread/Project hiện tại. Mỗi tệp chưa xử lý được gửi tới `POST /api/upload` bằng request riêng. `readUploadStream()`, `updateUploadProgress()` và `finishUploadProgress()` giữ nguyên cách đọc SSE và ước lượng tiến trình. Tên tệp xuất hiện trên từng khối upload.
4. [api/documents.py](../api/documents.py), `upload_document()`, `rag_generator()` và `_run_rag_upload()`, tiếp tục xử lý một tệp mỗi request, với callback, queue, heartbeat, publish và rollback như trước. Tài liệu thêm [nhận diện file gửi lại](upload-idempotency.md): giữ ID/checkpoint, completed trả cache qua SSE; request cùng file đang chạy trả HTTP 409.
5. Khi tất cả tệp completed, frontend gửi đúng một `POST /api/chat/stream` gồm câu hỏi và `attachments`. Nếu không nhập câu hỏi, chỉ hiện danh sách file và thông báo upload, không gọi agent.
6. [api/chat.py](../api/chat.py), `chat_stream()`, kiểm tra cấu trúc danh sách, quyền cuộc chat và membership Project trước khi gọi `resolve_chat_attachments()` trong threadpool. Chỉ sau khi resolve thành công mới lưu user turn và chạy graph. ID không tồn tại/khác phạm vi hoặc summary chưa ready trả HTTP 400 trước stream. Quyền cuộc chat vẫn có thể trả 403/404 như trước.
7. [services/documents/rag.py](../services/documents/rag.py), `resolve_chat_attachments()`, đọc metadata bằng ID trong đúng thread, Project và user của chat cá nhân. Với Project, uploader khác nhau vẫn dùng chung phạm vi Project đã được API kiểm tra membership. Hàm lấy `source` và `kind` từ dữ liệu server, không tin tên/loại file do client gửi. ID trùng trong request được gộp, giữ thứ tự chọn đầu tiên.
8. [agent_tools/context.py](../agent_tools/context.py), `set_current_attachments()` và `get_current_attachments()`, giữ danh sách riêng theo request và trả bản sao cho các tool. `_apply_chat_context()` và `_chat_event_generator()` trong API chat truyền danh sách qua các lần yield; lượt tiếp theo không có attachment được reset. Nếu có đúng một tệp, các getter attachment cũ vẫn trả ID/source của tệp đó.
9. [agent.py](../agent.py), `build_agent()`/`chatbot_node()`, đưa danh sách đã xác minh vào reference `current_attachments`. [prompts/agent.py](../prompts/agent.py), `SYSTEM_PROMPT`, hướng dẫn chọn exact source cho từng tool. Danh sách được serialize bằng `reference_packet()` tại [services/llm/prompt_context.py](../services/llm/prompt_context.py), được coi là dữ liệu nguồn không đáng tin về mặt chỉ dẫn.

## API chat và tương thích

Ví dụ phần body mới:

```json
{
  "thread_id": "current-chat",
  "message": "Đối chiếu tài liệu với biểu đồ trong ảnh",
  "attachments": [
    {"document_id": "document-uuid", "source": "stored_report.pdf"},
    {"document_id": "image-uuid", "source": "chart.png"}
  ]
}
```

`attachments` là trường tùy chọn. Client cũ không gửi trường này vẫn dùng `attachment_source` và `attachment_document_id`. Khi có danh sách mới, danh sách đó được ưu tiên; frontend vẫn gửi hai trường cũ khi chỉ đính kèm một tệp. Không có attachment thì frontend gửi danh sách rỗng và context của lượt trước được xóa.

## Logic của tool

- [agent_tools/documents.py](../agent_tools/documents.py), `search_uploaded_documents()`, truyền danh sách ID tài liệu vào `search_rag(..., document_ids=...)`. Chỉ lấy các tài liệu text trong lượt gửi; không lẫn ảnh hoặc tài liệu cũ không được đính kèm. Tài liệu vẫn phải ready, đúng scope và chunks vẫn phải đạt ngưỡng. Lượt không đính kèm giữ cách tìm/fallback cũ. Chỉ đính kèm ảnh thì tìm tài liệu không tự chuyển sang tài liệu khác.
- `summarize_uploaded_document()`/`_summarize_upload()` tiếp tục tóm tắt một tài liệu mỗi lần gọi. Nếu chỉ có một tài liệu text trong danh sách hỗn hợp thì có thể chọn nó khi không có filename. Nếu có nhiều tài liệu và chưa xác định mục tiêu thì hỏi lại. Yêu cầu tóm tắt nhiều file được hướng dẫn gọi tool riêng theo exact source, không trộn chunks.
- `analyze_uploaded_image()` tiếp tục phân tích một ảnh mỗi lần gọi. `_prefer_attached_uploads()` ưu tiên ID của ảnh trong lượt gửi trước khi chọn theo tên, tránh lấy một upload cũ có cùng tên. Có nhiều ảnh cùng tên trong chính lượt gửi thì hỏi lại thay vì tự chọn.
- [agent_tools/images.py](../agent_tools/images.py), `_resolve_image()`, chọn đúng một ảnh đính kèm hoặc filename được chỉ định. Nhiều ảnh hiện tại mà không nêu mục tiêu thì trả clarification; không tự chọn ảnh đầu hoặc ảnh kết quả cũ. Giới hạn một lần tạo/chỉnh ảnh trong một lượt chat không thay đổi.
- `route_after_tools()` trong [agent.py](../agent.py): khi lượt có nhiều attachment và batch chứa summary thành công/partial cùng tool khác, quay lại chatbot để tổng hợp đủ các kết quả. Batch chỉ summary vẫn có thể trả trực tiếp. Quy tắc dừng khi summary error/clarification được giữ nguyên để tránh tự retry.

## Lỗi, partial và tiếp tục thao tác

- Mỗi entry giữ `result` sau khi có kết quả xác nhận. Tệp completed vẫn nằm trong danh sách pending nếu tệp sau chưa hoàn tất. Lần gửi tiếp bỏ qua upload các entry completed và dùng lại ID/source đã nhận.
- Khi gặp `partial`, dừng các tệp tiếp theo, giữ câu hỏi và danh sách, hiển thị thông báo tiếp tục summary hiện có. Không tự gửi chat, resume hoặc upload lại.
- Khi HTTP lỗi, result error hoặc stream mất kết quả cuối, dừng các tệp tiếp theo và giữ lỗi trên entry. Bấm gửi lại không tự upload lại entry lỗi vì kết quả server có thể chưa xác định. Người dùng bỏ entry lỗi/partial khỏi danh sách để gửi các tệp còn lại; việc bỏ chip không xóa file đã lưu trên server. Muốn tiếp tục summary thì dùng yêu cầu tóm tắt hiện có; muốn upload lại thì chủ động chọn file lại.
- Sau khi bỏ entry lỗi, các entry completed còn lại được dùng lại và các entry chưa upload tiếp tục chạy theo thứ tự. Đổi chat/Project/user khi đang chờ thì dừng cập nhật ngữ cảnh cũ và không khởi chạy các tệp còn lại. Task upload đã bắt đầu trên server vẫn theo vòng đời upload hiện có.
- Danh sách và kết quả trong frontend chỉ ở RAM, không khôi phục qua reload. Không tự retry request chat khi đã bắt đầu gửi.

## Phân quyền

Không mở rộng quyền do đính kèm nhiều tệp. Ví dụ An sở hữu chat cá nhân: An upload và hỏi trên các tệp trong chat; Bình không được dùng cùng thread hoặc giả mạo ID/source để đọc tệp của An. Resolver lọc metadata theo user ngay cả khi hai người có cùng chuỗi thread ID.

Trong cùng chat Project, An là editor và Bình là viewer: An có thể upload nhiều tệp; Bình vẫn bị chặn upload trước ghi file. Sau publish, Bình có thể hỏi trên các tệp của chat nếu membership còn hợp lệ. Danh sách attachment không cho phép vượt sang Project khác hoặc biến file từ chat khác thành attachment của chat hiện tại. SSE upload chỉ trả về request đã mở stream, không broadcast cho thành viên khác.

## DB và cấu hình

Thêm `upload_jobs` với khóa unique để tài liệu gửi lại giữ cùng ID theo user/chat/project/tên/hash byte, khóa xử lý có thời hạn và TTL. Schema tại [upload-idempotency.md](upload-idempotency.md). Tái sử dụng summary jobs/checkpoints và project_files. Danh sách attachment trong context là dữ liệu RAM theo request, không ghi thêm vào DB. Tin nhắn vẫn lưu phần text với các nhãn đính kèm như trước.

Không thêm giới hạn số tệp hoặc cơ chế ghép file. Giữ kiểm tra định dạng/dung lượng mỗi tệp, mốc % và timing từ [config.py](../config.py). Tổng thời gian chờ là thời gian của các upload tuần tự; không bảo đảm mọi tệp đều thành công cùng nhau và không rollback các tệp đã completed khi tệp sau lỗi.

## Kiểm tra và giới hạn

- [tests/test_upload_stream.js](../tests/test_upload_stream.js): chạy chính picker/preview và `sendMessage()` với nhiều định dạng, chọn bổ sung/bỏ riêng, thứ tự request, một câu hỏi chứa tất cả ID, lỗi/partial ở tệp thứ hai, không tự retry, dùng lại tệp completed, không upload các tệp còn lại khi đổi chat, cùng các ca SSE/timer hiện có.
- [tests/test_multi_file_attachments.py](../tests/test_multi_file_attachments.py), `MultiFileAttachmentTests`: resolver thật trên Chroma in-memory, canonical source/kind, ready/scope hai user/Project/chat, truy xuất nhiều tài liệu, chọn ảnh đúng ID, trùng tên, context qua yield/reset, catalog trong graph thật với model giả, route summary cùng image analysis, HTTP validation và từ chối user khác.
- [tests/test_frontend_assets.py](../tests/test_frontend_assets.py), `FrontendAssetTests`: HTML thật có `multiple` và danh sách định dạng.
- [tests/test_upload_progress.py](../tests/test_upload_progress.py), `UploadProgressTests`, [tests/test_rag_pipeline.py](../tests/test_rag_pipeline.py), `UploadPublicationTests`, [tests/test_upload_resolution.py](../tests/test_upload_resolution.py), `UploadResolutionTests`, và [tests/test_image_tools.py](../tests/test_image_tools.py), `ImageToolsTests`: hồi quy upload, quyền, chọn tệp và công cụ ảnh.

Kiểm tra dùng embedding/model giả và Chroma in-memory; không chứng minh câu trả lời của LLM thật luôn sử dụng đủ các tệp. Vision vẫn gọi từng ảnh, không có một request vision gộp nhiều ảnh. Trùng tên chưa xác định được mục tiêu thì cần người dùng làm rõ. Chưa kiểm chứng provider thật hoặc streaming qua reverse proxy production trong lần thay đổi này.

Kết quả ngày 2026-12-13:

- Bộ ứng dụng: 211 test, 207 đạt và 4 bỏ qua do chưa cấu hình MongoDB thật qua `SUMMARY_TEST_MONGOD`; không failure/error.
- Hai bộ đánh giá `evaluation/rag_eval/tests` và `evaluation/rag_tradeoff/tests`: lần lượt 29 và 20 test đạt.
- `node --test tests/test_upload_stream.js`: 19 test đạt; `node --check static/js/chat.js` thành công.
- Chrome headless dùng HTML/static thật và API upload/chat giả lập: chọn PDF/PNG/CSV, bỏ một chip, chọn bổ sung, hiển thị ở viewport 375 px, upload theo đúng thứ tự và gửi một request chat chứa đủ ID. Không có JavaScript page error. Đây là kiểm tra UI tích hợp, không gọi provider thật.
- Kiểm tra cú pháp Python, catalog Babel tiếng Việt và link Markdown tương đối trong các tài liệu liên quan thành công. Các suite Python thêm `.cache/test-deps` vào cuối `sys.path` để dùng dependency kiểm thử đã có; không đổi requirements hoặc cài thêm dependency.
