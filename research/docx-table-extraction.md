# Giữ quan hệ cột–giá trị khi đọc bảng DOCX

## Mục đích và phạm vi

Reader cũ gọi `docx2txt.process()` cho toàn bộ DOCX. Nội dung ô vẫn có nhưng trở thành các đoạn văn nối tiếp, khiến model dễ ghép số của phương pháp này với phương pháp khác. Reader mới ghi tên cột cạnh từng giá trị trước khi chia chunk và tóm tắt. Không chỉnh sửa DOCX gốc, không tự sửa số liệu và không đổi reader PDF/text.

## Luồng và logic

Trong [rag_helpers.py](../services/documents/rag_helpers.py):

1. `_load_documents()` chọn `_read_docx()` theo phần mở rộng như trước.
2. `_docx_text_with_tables()` đọc `word/document.xml` trong ZIP DOCX. Nếu không có bảng, trả nguyên kết quả `docx2txt.process()` để giữ hành vi cũ.
3. Nếu có bảng, giữ thứ tự đoạn văn/bảng trong body, giữ text header/footer. Nội dung chữ vẫn được chuyển bằng `docx2txt.docx2txt.xml2text()`.
4. `_docx_table_text()` dùng hàng đầu làm nhãn cột và giữ cả hàng đó trong kết quả. Mỗi hàng có dạng `[Table 1, row 2] Method = ReformMatch | Certified = 105 | Unknown = 0`. Số 0 và ô rỗng không bị loại. Nhãn trùng/rỗng được thêm số thứ tự cột; ô vượt chiều rộng hàng đầu dùng `Column [n]`.
5. `gridBefore` giữ vị trí cột bỏ trống ở đầu hàng; `gridSpan` chèn vị trí rỗng cho phần ô gộp, tránh đẩy số của cột sau sang trái. Không suy đoán giá trị cho ô trống/ô gộp. Nhiều đoạn trong một ô được nối bằng ` / `.
6. `_read_docx()` vẫn trả một `Document` với `source/thread_id/user_id/page=1`. `_split_documents()` dùng chunk/overlap/offset hiện có. [summarization.py](../services/documents/summarization.py), `summarize_documents()`, nhận text có nhãn cột qua pipeline hiện có; xem [ngân sách summary](summary-token-budget.md).

## API, cấu hình, quyền và DB

Không thêm API, dependency, biến môi trường, collection, cột, index, khóa, ràng buộc hoặc migration. Dữ liệu cũ không tự reindex. Upload mới dùng reader mới; chunks đã lưu vẫn giữ text cũ. Tái tạo riêng một summary từ file gốc không đồng nghĩa sửa toàn bộ chunks hoặc lịch sử chat.

Quyền truy cập không đổi: reader xử lý file sau bước xác định scope hiện có. An upload tài liệu cá nhân thì Bình không được đọc/thay summary của An, kể cả biết cùng thread ID. Với tài liệu Project, bước kiểm tra membership hiện có vẫn áp dụng; định dạng bảng không trao thêm quyền.

## Kiểm tra

[test_docx_tables.py](../tests/test_docx_tables.py), `DocxTableTests`: thứ tự đoạn/bảng, tên cột gắn đúng số và số 0, metadata, hash file không đổi, ô gộp/thiếu cột đầu, nhãn trùng/rỗng/cột dư, ô nhiều đoạn, header/footer, DOCX không có bảng và file rỗng. Fixture DOCX tạo cục bộ bằng ZIP/XML, không cần file riêng tư hoặc gọi model.

Đối chiếu ReformMatch dùng đủ bảy bảng của file gốc, gồm bảng tìm ánh xạ và bảng kiểm chứng ánh xạ được cung cấp. Đây là hai điều kiện thí nghiệm khác nhau. Kết quả model phải được đọc đối chiếu; `finish_reason=stop` chỉ xác nhận không bị cắt bởi trần output.

Ngày 13/12/2026: sáu test reader đạt; kiểm tra file thật xác nhận đủ bảy bảng/39 hàng và SHA-256 không đổi. Kết quả chạy đầy đủ và kiểm tra model được ghi tại [ngân sách summary](summary-token-budget.md).

## Giới hạn

Hàng đầu được dùng làm nhãn, không tự nhận diện header nhiều tầng hoặc bảng không có header. Bảng lồng được giữ chữ trong ô ngoài, chưa có nhãn riêng theo bảng con. Không khôi phục bố cục trang Word, đồ thị/ảnh, công thức dạng ảnh hoặc ý nghĩa tự động của ô gộp dọc. Header/footer được giữ text, không mô phỏng lặp theo từng trang. Nhãn cột làm text dài hơn nên có thể tăng số nhóm map; engine chia theo ngân sách thay vì bỏ bớt nguồn. Định dạng rõ hơn giúp giảm nhầm cột, không bảo đảm model diễn giải đúng mọi kết quả.
