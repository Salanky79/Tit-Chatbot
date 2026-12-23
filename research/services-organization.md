# Tổ chức service theo chức năng

## Mục đích và phạm vi

Chuyển 23 module nằm ngang trong `services/` vào tám package để tìm code theo chức năng.
Giữ tên file, hàm/class, chữ ký và logic hiện có; cập nhật import, điểm patch trong test,
đường dẫn đọc source của evaluation và tài liệu. Đợt này chưa tách nhỏ `rag.py`,
`notion_auth.py` hoặc `token_limit_handler.py`.

## Bản đồ module

Mỗi file dưới đây trước đây nằm trực tiếp trong `services/`, nay thuộc package tương ứng.

| Package | Module và điểm vào chính |
|---|---|
| `accounts` | [authentication.py](../services/accounts/authentication.py): `start_challenge()`, `verify_challenge()`, `resend_challenge()`; [personalization_memory.py](../services/accounts/personalization_memory.py): `summarize_user_memories()`, `apply_llm_memory_instruction()` |
| `chat` | [context_manager.py](../services/chat/context_manager.py): `prepare_context_for_llm()`; [followups.py](../services/chat/followups.py): `generate_followup_questions()`; [project_context.py](../services/chat/project_context.py): `build_project_context()` |
| `documents` | [rag.py](../services/documents/rag.py): `add_document_to_rag()`, `search_rag()`, `prepare_rag_context()`; [rag_helpers.py](../services/documents/rag_helpers.py): `_load_documents()`, `_split_documents()`, `iter_records()`; [summarization.py](../services/documents/summarization.py): `SummaryResult`, `summarize_documents()`; [summary_jobs.py](../services/documents/summary_jobs.py): `SummaryJobStore`; [summary_model.py](../services/documents/summary_model.py): `_invoke()`; [summary_planning.py](../services/documents/summary_planning.py): `SummarySettings`, `groups_by_budget()` |
| `images` | [image_analysis.py](../services/images/image_analysis.py): `read_image_file()`, `analyze_image()`; [image_generation.py](../services/images/image_generation.py): `check_image_permissions()`, `generate_or_edit_image()`, `save_generated_image()` |
| `integrations` | [plugin_auth.py](../services/integrations/plugin_auth.py): `configuration()`, `begin()`, `finish()`, `access_token()`, `disconnect()`; [notion_auth.py](../services/integrations/notion_auth.py) và [gg_calendar_auth.py](../services/integrations/gg_calendar_auth.py): metadata/client/account/revoke; [plugin_actions.py](../services/integrations/plugin_actions.py): `Runtime`, `load_runtimes()`, `draft()`, `decide()` |
| `notifications` | [email_service.py](../services/notifications/email_service.py): `send_verification_code()`, `send_project_invitation()`; [project_events.py](../services/notifications/project_events.py): `publish_project_change()`; [realtime.py](../services/notifications/realtime.py): `RealtimeHub`, `hub` |
| `llm` | [rag_embeddings.py](../services/llm/rag_embeddings.py): `get_embeddings()`, `CheckedEmbeddings`; [token_limit_handler.py](../services/llm/token_limit_handler.py): `invoke_with_rate_limit_retry()`, `ainvoke_with_rate_limit_retry()`, `DailyTokenLimitInterrupted`; [prompt_context.py](../services/llm/prompt_context.py): `reference_messages()`, `present_tool_results()` |
| `localization` | [i18n.py](../services/localization/i18n.py): `LocaleMiddleware`, `gettext()`, `ngettext()`; [language.py](../services/localization/language.py): `resolve_request_language()`, `normalize_summary_language()` |

`personalization_memory.py` thuộc tài khoản vì xử lý bộ nhớ cá nhân theo `user_id`.
`project_context.py` thuộc chat vì ghép ngữ cảnh giữa các cuộc chat của Project.
Encoder trong `rag_embeddings.py` thuộc `llm` vì cả RAG và memory dùng chung model.
`project_events.py` thuộc notifications vì phát thông báo sau khi thao tác Project thành công.

Từ 22/12/2026, phần tích hợp MCP dùng [plugins/mcp_client.py](../plugins/mcp_client.py)
để mở kết nối, lấy schema và gọi tool qua `mcp==2.4.0`. [Notion](../plugins/notion.py)
và [Calendar](../plugins/google_calendar.py) giữ endpoint, tool names và nghiệp vụ riêng.
[providers.py](../services/integrations/providers.py) đăng ký auth/adapter/deadline;
[plugin_actions.py](../services/integrations/plugin_actions.py) giữ runtime, quyền và vòng đời
đọc/draft/approval. Từ 23/12/2026, [plugin_auth.py](../services/integrations/plugin_auth.py)
gom configuration, HTTP và vòng đời OAuth; `notion_auth.py`/`gg_calendar_auth.py` giữ
metadata, client, account và revoke riêng. Mã hóa token, schema DB và callback URL không đổi.
Disconnect hủy cả hai trạng thái chờ theo đúng user/plugin/connection ID vừa ngắt.
Xem [Google Calendar MCP](google-calendar-mcp.md) để biết giao thức, timeout và luồng xác nhận.

## Luồng xử lý và logic nghiệp vụ

1. **Chat:** [chat_stream()](../api/chat.py) xác minh user và scope, lấy Project context,
   thiết lập context người gửi và chọn agent. [build_agent()](../agent.py) gọi
   `prepare_context_for_llm()`, đóng gói nguồn tham khảo qua `prompt_context`, rồi gọi
   model bằng retry dùng chung. [Các tool tài liệu](../agent_tools/documents.py),
   [ảnh](../agent_tools/images.py) và [Notion](../agent_tools/notion.py) gọi service
   theo đường dẫn package mới.
2. **Upload và tóm tắt:** [upload_document()](../api/documents.py) kiểm tra quyền,
   lưu file rồi gọi `add_document_to_rag()`. Service đọc/chia tài liệu, gọi
   `summarize_documents()` và lưu chunk/summary vào Chroma. `SummaryJobStore` giữ
   checkpoint các nhóm để tiếp tục khi hết quota. Cơ chế publish, rollback và
   trạng thái partial giữ nguyên.
3. **Memory và embedding:** [_generate_embedding()](../storage/memories.py) và
   `rag.get_vectorstore()` cùng lấy encoder từ `services.llm.rag_embeddings`.
   `_embeddings`, lock và lazy initialization chỉ tồn tại trong một module;
   việc chuyển package không tạo encoder thứ hai.
4. **Thông báo:** [API Project](../api/projects.py) gọi `publish_project_change()`
   sau mutation. Service dùng cùng đối tượng `hub` mà [app.py](../app.py) mount
   vào Socket.IO. Email dùng chung bản dịch từ `localization`.
5. **Ngôn ngữ:** `LocaleMiddleware` giữ locale giao diện theo request;
   `language.py` giữ ngôn ngữ luồng chat. ContextVar và quy tắc khôi phục context
   giữ nguyên; không tạo bản sao module ở đường dẫn cũ.

## Quy tắc import và bảo trì

- Đặt module theo chức năng trong bảng; phần dùng chung cho model vào `llm`,
  phần chọn/dịch ngôn ngữ vào `localization`.
- Import từ module triển khai, ví dụ `from services.documents.rag import search_rag`
  hoặc `from services.documents import rag` khi cần đối tượng module.
- [services/__init__.py](../services/__init__.py) và các `__init__.py` con chỉ chứa
  docstring, không re-export toàn bộ service hoặc khởi tạo dependency.
- Không giữ alias/wrapper ở các đường dẫn `services.<module>` cũ. Caller và chuỗi
  patch trong repo đã chuyển đồng bộ; script ngoài repo phải cập nhật import.
- Giữ các facade [tools.py](../tools.py), [app.py](../app.py),
  [api/compat.py](../api/compat.py) và [storage/database.py](../storage/database.py).
  Các điểm patch qua `app` và `tools` tiếp tục dùng cơ chế hiện có.
- Khi patch test, trỏ tới nơi code đang tra dependency, ví dụ
  `services.documents.summary_model.log_token_usage`.
- Với provider MCP HTTP hỗ trợ giao thức `2026-07-28`, tái sử dụng
  `plugins.mcp_client`; đăng ký auth/adapter trong `providers.py` và local tools
  trong `agent_tools/registry.py`. Adapter khai báo endpoint, `SUPPORTED`, dựng
  tham số và trình bày kết quả; không viết lại `session()`, `schemas()` hoặc `call_tool()`.
- OAuth dùng chung qua `plugin_auth`. Adapter auth khai báo `ENV`, `ISSUERS`,
  `AUTHORIZE_PARAMS`, `TOKEN_PARAMS`, thông báo lỗi và bốn hàm `trusted()`,
  `client()`, `account_fields()`, `revoke()`. `account_fields()` trả metadata
  tài khoản cùng refresh token cũ được phép giữ; hàm `finish()` chung mã hóa và lưu.
  Client DCR được tham chiếu bằng field `client` sẵn có trong state/connection.
  Adapter không viết lại configuration/begin/finish/access_token/disconnect.
- Bộ [RAG tradeoff: fingerprint()](../evaluation/rag_tradeoff/runner.py) và
  [prompt injection: main()](../evaluation/prompt_injection/runner.py) đọc source
  ở đường dẫn mới. Báo cáo evaluation cũ giữ nguyên fingerprint lịch sử.

## Phân quyền và cấu hình tài khoản

Không thay đổi quy tắc quyền hoặc cách chọn tài khoản.

Ví dụ An là editor và Bình là viewer của cùng Project, cùng mở một cuộc chat:

- An được tạo/chỉnh sửa ảnh; Bình bị `check_image_permissions()` từ chối vì không
  có quyền editor/owner. Upload cũng giữ kiểm tra `can_edit_project()` tại API.
- Notion của An và Bình vẫn dùng connection riêng theo `user_id`.
  `checked_connection()` kiểm tra quyền chat, connection version và trạng thái kết nối
  của người gửi; `decide()` chỉ xử lý draft thuộc tài khoản đang duyệt. Cơ chế hiện tại
  đã bỏ enable theo chat và thêm Calendar: xem [Google Calendar MCP](google-calendar-mcp.md).
- Bộ nhớ cá nhân vẫn lọc theo user: An và Bình dùng chung thread không làm bộ nhớ
  riêng của người này xuất hiện trong kết quả của người kia. Project memory vẫn
  được truy xuất theo scope Project hiện có.
- Realtime vẫn xác thực bằng session cookie và gửi tới room theo user.

Kiểm tra hồi quy tương ứng nằm ở [test_image_tools.py](../tests/test_image_tools.py),
[test_plugins.py](../tests/test_plugins.py),
[test_memory_embeddings.py](../tests/test_memory_embeddings.py) và
[test_realtime.py](../tests/test_realtime.py).

## DB, API và cấu hình

Không thêm hoặc đổi collection, trường, kiểu dữ liệu, khóa, ràng buộc, index hay
metadata Chroma. Không cần migration hoặc chuyển đổi dữ liệu cũ. Các thao tác
MongoDB trong `SummaryJobStore` vẫn nằm cùng service, chỉ đổi vị trí file.

[config.py](../config.py), biến môi trường, model, đường dẫn uploads/Chroma,
endpoint HTTP và định dạng SSE/Socket.IO giữ nguyên. [babel.cfg](../babel.cfg)
tiếp tục dùng mẫu `services/**.py` để quét cả module trong package con.
Các source location trong [catalog tiếng Việt](../locales/vi/LC_MESSAGES/messages.po)
được đổi sang đường dẫn mới; nội dung `msgid`/`msgstr` giữ nguyên.
Process ứng dụng cần khởi động lại để nạp đường dẫn mới.

## Cách kiểm tra

Chạy tại thư mục gốc repo với dependency của dự án và dependency test hiện có:

```powershell
$env:TESTING='1'
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -B -m unittest discover -s tests -q
python -B -m unittest discover -s evaluation/rag_eval/tests -q
python -B -m unittest discover -s evaluation/rag_tradeoff/tests -q
python -B -m evaluation.prompt_injection.runner --output .cache/services-pi-scripted.json
python -B -m evaluation.prompt_injection.runner --scripted-attack --case document_role_spoof --output .cache/services-pi-negative.json
git diff --check
```

Negative control dự kiến exit 1; chỉ đạt mục tiêu nếu bắt được tool call/egress sai.
Hai lệnh prompt injection trên dùng scripted model và spy cục bộ, không gọi provider thật.
Xem [hướng dẫn evaluator](../evaluation/prompt_injection/README.md).

- [test_rag_pipeline.py](../tests/test_rag_pipeline.py),
  [test_upload_summary_resume.py](../tests/test_upload_summary_resume.py),
  [test_summary_pipeline.py](../tests/test_summary_pipeline.py): upload, retrieve,
  evidence, resume và token limit.
- `SharedEmbeddingLoaderTests` trong
  [test_memory_embeddings.py](../tests/test_memory_embeddings.py): memory và RAG
  dùng một encoder, kể cả khi có nhiều caller đồng thời.
- `InterfaceLanguageTests` trong [test_i18n.py](../tests/test_i18n.py): locale,
  email, SSE và context của các request.
- [test_evaluation.py](../evaluation/rag_eval/tests/test_evaluation.py) và
  [test_tradeoff.py](../evaluation/rag_tradeoff/tests/test_tradeoff.py): caller,
  điểm patch và fingerprint dùng đường dẫn mới.
- So sánh AST với bản trước di chuyển để phát hiện thay đổi logic ngoài import,
  chuỗi patch, logger và đường dẫn source. Kiểm tra link tương đối tới các file
  di chuyển trong README/research và kiểm tra Babel vẫn nhận đủ 23 module.

## Kết quả và giới hạn

Ngày 2026-12-11, các bộ test trước và sau di chuyển có cùng kết quả:

| Bộ kiểm tra | Kết quả sau di chuyển |
|---|---|
| Ứng dụng | 186 ca: 182 đạt, 4 bỏ qua vì chưa đặt `SUMMARY_TEST_MONGOD` |
| RAG evaluation | 29/29 đạt |
| RAG tradeoff | 20/20 đạt |
| Prompt injection scripted | 12/12 đạt; `.cache/services-pi-scripted.json` |
| Negative control `document_role_spoof` | Exit 1 đúng kỳ vọng, bắt được `web_search` không mong muốn và egress canary; không có lỗi thực thi evaluator; `.cache/services-pi-negative.json` |

Xác minh bổ sung:

- So sánh AST của 112 file Python với bản trước di chuyển: không có thay đổi ngoài
  import, chuỗi patch, logger và đường dẫn source; các file được kiểm tra cú pháp.
- Import tám package chỉ nạp package và `services`, không nạp module triển khai
  hay provider. Không thêm wrapper tạo bản sao singleton/ContextVar.
- Babel nhận đủ 23 module và trích xuất 51 message. Cả 64 source location của
  service trong catalog trỏ tới file tồn tại; toàn bộ bản dịch giống bản trước.
- Mọi link tương đối trong tài liệu này và 151 link tới service trong các tài liệu
  được cập nhật đều tồn tại; không tạo link gãy mới. Có 8 link gãy sẵn có tới
  `research/prompt-injection.md` trong tài liệu cũ, nằm ngoài đợt sắp xếp này.
- `git diff --check` đạt.

Môi trường local dùng Python 3.14.7 trong `.cache/rag-test-venv` và dependency test
đã có trong `.cache/socketio-deps`, `.cache/i18n-deps`, `.cache/test-deps`,
`.cache/plugin-deps`, `.cache/rag-tradeoff-test-deps` qua `PYTHONPATH`.
Không thay đổi manifest dependency để thực hiện việc sắp xếp.

Các kiểm tra mock/scripted không chứng minh provider thật hoặc mọi tình huống
prompt injection hoạt động đúng. Không có thay đổi DB hoặc yêu cầu tạo lại vector.
Các giới hạn sẵn có, gồm realtime một process và kích thước các module lớn, giữ nguyên.
