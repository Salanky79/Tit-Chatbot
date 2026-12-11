# Chuyển cấu hình lịch sử và điều phối tóm tắt khỏi env

## Mục đích

Bốn giá trị vận hành được cấu hình trực tiếp trong [config.py](../config.py).
Giữ nguyên giá trị đang sử dụng, bỏ khả năng ghi đè bốn giá trị này từ biến môi trường.
Không đổi API, DB, phân quyền, dữ liệu cũ hoặc thêm file/module Python.

| Biến env cũ (đã bỏ) | Hằng số trong config.py | Giá trị |
|---|---|---|
| `MAX_HISTORY_TURNS` | `DEFAULT_HISTORY_TURNS` | `10` |
| `SUMMARY_DIRECT_RETURN` | `SUMMARY_DIRECT_RETURN` | `True` |
| `SUMMARIZATION_MAX_WORKERS` | `SUMMARY_WORKERS` | `2` |
| `SUMMARIZATION_SUBMIT_STAGGER_S` | `SUMMARY_STAGGER_SECONDS` | `0.3` giây |

## Luồng và code liên quan

- [services/chat/context_manager.py](../services/chat/context_manager.py):
  `DEFAULT_MAX_HISTORY_TURNS` lấy từ `cfg.DEFAULT_HISTORY_TURNS`, được dùng làm mặc
  định cho `prepare_context_for_llm`. Đây là giới hạn số lượt được chọn cho ngữ cảnh
  model; không xóa hoặc giới hạn dữ liệu lịch sử đã lưu trong MongoDB.
- [agent.py](../agent.py): import `SUMMARY_DIRECT_RETURN` từ config; `route_after_tools`
  dùng nó để chọn nhánh trả thẳng kết quả summary thành công/partial. Lỗi và clarification
  summary vẫn giữ cơ chế trả trực tiếp hiện có; các tool ảnh không đổi hành vi.
- [services/documents/summary_planning.py](../services/documents/summary_planning.py):
  `SummarySettings.from_env()` lấy `workers` và `stagger_seconds` từ config. Hàm vẫn
  giữ tên vì còn đọc hai override ngân sách token `SUMMARIZATION_MAX_INPUT_TOKENS`
  và `SUMMARIZATION_REDUCE_INPUT_TOKENS`, ngoài phạm vi bốn biến được chuyển lần này.
- [services/documents/summarization.py](../services/documents/summarization.py): `_invoke_groups_parallel`
  tiếp tục dùng `settings.workers` và `settings.stagger_seconds`; không thay scheduler.
  `2` là số request nhóm chạy song song tối đa; `0.3` là khoảng cách khởi chạy request,
  không phải thời gian xử lý một nhóm hoặc thời gian retry.

Các hằng số dùng chung cho mọi user của server; không thêm cấu hình theo tài khoản,
không đổi quyền đọc chat/file/project. Không có migration hoặc thay đổi collection/index.
`.env` chỉ bỏ đúng bốn dòng được yêu cầu; các thông tin xác thực và cấu hình khác giữ nguyên.
Env cũ còn tồn tại trong shell/deployment cũng không ghi đè được bốn giá trị này.

## Cách chỉnh và kiểm tra

Sửa giá trị trong `config.py` rồi khởi động lại server để nạp lại module và agent cache.
Không cần cập nhật MongoDB/Chroma hoặc tải lại tài liệu.

Kiểm tra các nhánh hiện có:

```powershell
python -m unittest tests.test_summary_flow tests.test_summary_pipeline -v
python -m unittest discover -s tests -t .
python -m unittest discover -s evaluation/rag_eval/tests -t .
git diff --check
```

[tests/test_summary_flow.py](../tests/test_summary_flow.py) kiểm tra direct return,
terminal error/clarification và checkpoint. [tests/test_summary_pipeline.py](../tests/test_summary_pipeline.py)
kiểm tra map/reduce, parallel workers, điều phối và validation settings.
Kiểm tra bổ sung khi thực hiện: gán giá trị khác cho bốn biến env cũ và xác nhận runtime
vẫn dùng bốn hằng số config; quét tên biến trong code để không còn chỗ đọc env cũ.

Tài liệu hướng dẫn được cập nhật tại [README.md](../README.md) và
[research/agent_architecture.md](agent_architecture.md). Tài liệu lịch sử
[research/3.0.md](3.0.md) giữ mô tả phiên bản cũ, không phải hướng dẫn cấu hình hiện tại.

## Kết quả kiểm tra

- Bộ kiểm tra `tests` và `evaluation/rag_eval/tests`: 180 test, 176 đạt, 4 bỏ qua
  vì chưa cấu hình `SUMMARY_TEST_MONGOD` cho MongoDB test; không có failure/error.
- Gán giá trị khác cho cả bốn env cũ: runtime vẫn trả về `10`, `True`, `2`, `0.3`.
- Xác nhận `.env` không còn bốn khóa cũ và cả 10 link tương đối trong tài liệu đều tồn tại.
- `git diff --check` đạt.
