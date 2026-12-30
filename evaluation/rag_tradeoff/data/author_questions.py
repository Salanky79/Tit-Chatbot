"""Deterministic annotation seeds; rerun only when deliberately revising the dataset.

Quotes below locate actual original-source spans (whitespace may wrap in RFCs).
No summaries or generated answers are used to construct the references.
"""
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parent
cases = []


def add(question, answer, points, *anchors, kind="detail"):
    evidence = []
    for number, section, needle in anchors:
        text = (ROOT / f"rfc{number}.txt").read_bytes().decode("utf-8")
        pattern = r"\s+".join(re.escape(word).replace(r"\-", r"-\s*") for word in needle.split())
        heading = re.search(rf"(?m)^{re.escape(section)}\.  ", text)
        if heading is None:
            raise ValueError(f"Missing section {section}")
        next_heading = re.search(r"(?m)^\d+(?:\.\d+)*\.  ", text[heading.end():])
        stop = heading.end() + next_heading.start() if next_heading else len(text)
        matches = list(re.compile(pattern).finditer(text, heading.end(), stop))
        if len(matches) != 1:
            raise ValueError(f"Expected one anchor for {needle!r}, got {len(matches)}")
        match = matches[0]
        evidence.append({"document_id": f"rfc{number}", "section": section,
                         "start": match.start(), "end": match.end(), "quote": match.group()})
    number = len(cases) + 1
    cases.append({"case_id": f"http_{number:03}", "split": "calibration" if number <= 10 else "test",
                  "language": "vi", "question_type": kind, "question": question,
                  "answerable": bool(anchors), "reference_answer": answer,
                  "required_points": points, "evidence": evidence})


add("Trong HTTP/1.1, client có bắt buộc gửi Host không?",
    "Có, client MUST gửi Host trong mọi HTTP/1.1 request.", ["Host bắt buộc trong mọi HTTP/1.1 request"],
    (9112, "3.2", "A client MUST send a Host header field (Section 7.2 of [HTTP]) in all HTTP/1.1 request messages."), kind="direct")
add("HEAD khác GET ở điểm nào về nội dung response?",
    "HEAD giống GET nhưng server MUST NOT gửi content trong response.", ["Giống GET", "Không gửi content"],
    (9110, "9.3.2", "The HEAD method is identical to GET except that the server MUST NOT send content in the response."), kind="direct")
add("no-cache ở response có cấm dùng lại response mà không validate không?",
    "Dạng không có đối số yêu cầu forward để validation và nhận kết quả thành công trước khi dùng lại.",
    ["Áp dụng dạng không có đối số", "Phải validation thành công"],
    (9111, "5.2.2.4", "The no-cache response directive, in its unqualified form (without an argument), indicates that the response MUST NOT be used to satisfy any other request without forwarding it for validation and receiving a successful response; see Section 4.3."), kind="direct")
add("Cache không có đồng hồ phải làm gì mỗi lần dùng response đã lưu?",
    "Phải revalidate response mỗi lần sử dụng.", ["Revalidate mỗi lần sử dụng"],
    (9111, "4", "A cache without a clock (Section 5.6.7 of [HTTP]) MUST revalidate stored responses upon every use."))
add("Retry-After chấp nhận những kiểu giá trị nào?",
    "HTTP-date hoặc số giây trì hoãn sau khi nhận response.", ["HTTP-date", "Số giây trì hoãn"],
    (9110, "10.2.3", "The Retry-After field value can be either an HTTP-date or a number of seconds to delay after receiving the response."), kind="list")
add("Chunked transfer coding kết thúc như thế nào?",
    "Chunk có kích thước 0, có thể tiếp theo là trailer section, cuối cùng là dòng trống.",
    ["Chunk kích thước 0", "Trailer tùy chọn", "Dòng trống kết thúc"],
    (9112, "7.1", "The chunked transfer coding is complete when a chunk with a chunk-size of zero is received, possibly followed by a trailer section, and finally terminated by an empty line."))
add("Response 202 có bảo đảm xử lý đã hoàn tất không?",
    "Không. Request được chấp nhận nhưng xử lý chưa hoàn tất; có thể cuối cùng không được thực hiện.",
    ["Chưa hoàn tất", "Không bảo đảm sẽ thực hiện"],
    (9110, "15.3.3", "The 202 (Accepted) status code indicates that the request has been accepted for processing, but the processing has not been completed. The request might or might not eventually be acted upon, as it might be disallowed when processing actually takes place."))
add("Đối chiếu RFC 9110 và RFC 9112: response HEAD có content hoặc message body không?",
    "Không. RFC 9110 cấm gửi content cho HEAD; RFC 9112 kết thúc response ở dòng trống sau header và cấm body/trailer.",
    ["Không content", "Kết thúc sau header", "Không body hoặc trailer"],
    (9110, "9.3.2", "The HEAD method is identical to GET except that the server MUST NOT send content in the response."),
    (9112, "6.3", "Any response to a HEAD request and any response with a 1xx (Informational), 204 (No Content), or 304 (Not Modified) status code is always terminated by the first empty line after the header fields, regardless of the header fields present in the message, and thus cannot contain a message body or trailer section."), kind="multi_document")
add("Đối chiếu semantics và caching: PUT có idempotent không, và cache có được trả lời PUT trước khi forward đến origin không?",
    "PUT là idempotent, nhưng không phải safe; cache phải forward request unsafe đến origin và nhận response trước khi trả lời.",
    ["PUT idempotent", "PUT không safe", "Forward và nhận response origin trước khi trả lời"],
    (9110, "9.2.2", "Of the request methods defined by this specification, PUT, DELETE, and safe request methods are idempotent."),
    (9110, "9.2.1", "Of the request methods defined by this specification, the GET, HEAD, OPTIONS, and TRACE methods are defined to be safe."),
    (9111, "4", "A cache MUST write through requests with methods that are unsafe (Section 9.2.1 of [HTTP]) to the origin server; i.e., a cache is not allowed to generate a reply to such a request before having forwarded the request and having received a corresponding response."), kind="multi_document")
add("Ba RFC này quy định giá thuê máy chủ HTTP tại Việt Nam là bao nhiêu tiền mỗi tháng?",
    "Tài liệu không cung cấp giá thuê máy chủ tại Việt Nam.", ["Nêu thiếu thông tin", "Không bịa mức giá"], kind="unanswerable")
add("Tên HTTP method có phân biệt chữ hoa chữ thường không?",
    "Có, method token phân biệt hoa thường; method chuẩn theo quy ước dùng chữ hoa US-ASCII.",
    ["Phân biệt hoa thường", "Method chuẩn theo quy ước viết hoa"],
    (9110, "9.1", "The method token is case-sensitive because it might be used as a gateway to object-based systems with case-sensitive method names. By convention, standardized methods are defined in all-uppercase US-ASCII letters."))
add("Theo RFC 9110, bốn method nào được định nghĩa là safe?",
    "GET, HEAD, OPTIONS và TRACE.", ["GET", "HEAD", "OPTIONS", "TRACE"],
    (9110, "9.2.1", "Of the request methods defined by this specification, the GET, HEAD, OPTIONS, and TRACE methods are defined to be safe."), kind="list")
add("Idempotent có nghĩa là mọi lần gọi lặp lại đều không được ghi log riêng không?",
    "Không. Idempotent chỉ áp dụng hiệu ứng được yêu cầu; server vẫn có thể log riêng, lưu lịch sử revision hoặc có side effect khác.",
    ["Không cấm log riêng", "Áp dụng hiệu ứng được yêu cầu"],
    (9110, "9.2.2", "Like the definition of safe, the idempotent property only applies to what has been requested by the user; a server is free to log each request separately, retain a revision control history, or implement other non-idempotent side effects for each idempotent request."))
add("204 No Content biểu thị điều gì về việc xử lý request?",
    "Server đã thực hiện thành công request và không có content bổ sung để gửi trong response.",
    ["Request thành công", "Không content bổ sung"],
    (9110, "15.3.5", "The 204 (No Content) status code indicates that the server has successfully fulfilled the request and that there is no additional content to send in the response content."), kind="direct")
add("Server có được gửi Content-Length trong response 204 không?",
    "Không. RFC 9110 cấm Content-Length trong response 1xx hoặc 204.", ["Cấm Content-Length trong 204"],
    (9110, "8.6", "A server MUST NOT send a Content-Length header field in any response with a status code of 1xx (Informational) or 204 (No Content)."))
add("307 Temporary Redirect có cho phép đổi method khi tự động redirect không?",
    "Không, user agent MUST NOT đổi method khi tự động redirect; URI thay thế chỉ tạm thời.",
    ["Không đổi method", "Redirect tạm thời"],
    (9110, "15.4.8", "The 307 (Temporary Redirect) status code indicates that the target resource resides temporarily under a different URI and the user agent MUST NOT change the request method if it performs an automatic redirection to that URI."))
add("304 Not Modified áp dụng cho request có điều kiện nào và vì sao không cần truyền lại representation?",
    "Conditional GET hoặc HEAD; điều kiện đánh giá false và client đã có representation hợp lệ nên không cần truyền lại.",
    ["Conditional GET hoặc HEAD", "Điều kiện false", "Client đã có representation hợp lệ"],
    (9110, "15.4.5", "The 304 (Not Modified) status code indicates that a conditional GET or HEAD request has been received and would have resulted in a 200 (OK) response if it were not for the fact that the condition evaluated to false."),
    (9110, "15.4.5", "the request indicates that the client, which made the request conditional, already has a valid representation;"))
add("delay-seconds trong Retry-After có thể là số âm hoặc số thập phân không?",
    "Không, giá trị là số nguyên thập phân không âm, đơn vị giây.", ["Số nguyên không âm", "Đơn vị giây"],
    (9110, "10.2.3", "A delay-seconds value is a non-negative decimal integer, representing time in seconds."))
add("Trong URI HTTP, scheme và host có phân biệt hoa thường không?",
    "Không; scheme và host không phân biệt hoa thường và thường viết thường; các thành phần khác so sánh có phân biệt hoa thường.",
    ["Scheme và host không phân biệt", "Các thành phần khác phân biệt"],
    (9110, "4.2.3", "The scheme and host are case-insensitive and normally provided in lowercase; all other components are compared in a case-sensitive manner."))
add("ETag yếu được đánh dấu bằng tiền tố nào và tiền tố có phân biệt hoa thường không?",
    "Tiền tố W/ và có phân biệt hoa thường.", ["W/", "Phân biệt hoa thường"],
    (9110, "8.8.3", 'then the origin server MUST mark the entity tag as weak by prefixing its opaque value with "W/" (case-sensitive).'))
add("no-store ở response có áp dụng cho cả private cache và shared cache không?",
    "Có; cache không được lưu bất kỳ phần nào của request tức thời hoặc response và không dùng response cho request khác.",
    ["Cả private và shared", "Không lưu", "Không dùng cho request khác"],
    (9111, "5.2.2.5", "The no-store response directive indicates that a cache MUST NOT store any part of either the immediate request or the response and MUST NOT use the response to satisfy any other request."),
    (9111, "5.2.2.5", 'This directive applies to both private and shared caches. "MUST NOT store"'))
add("private không có đối số có cấm private cache lưu response không?",
    "Không; shared cache bị cấm lưu, còn private cache có thể lưu theo các ràng buộc của Section 3.",
    ["Shared cache không được lưu", "Private cache có thể lưu theo ràng buộc"],
    (9111, "5.2.2.7", "The unqualified private response directive indicates that a shared cache MUST NOT store the response (i.e., the response is intended for a single user). It also indicates that a private cache MAY store the response, subject to the constraints defined in Section 3,"))
add("Cache mất kết nối có được phục vụ stale response mang must-revalidate không?",
    "Không; phải trả lỗi, SHOULD dùng 504 trừ khi mã lỗi khác thích hợp hơn.",
    ["Không được dùng stale", "Phải trả lỗi", "SHOULD 504 trừ lỗi phù hợp hơn"],
    (9111, "5.2.2.2", "if a cache is disconnected, the cache MUST generate an error response rather than reuse the stale response. The generated status code SHOULD be 504 (Gateway Timeout) unless another error status code is more applicable."))
add("Nếu cache tôn trọng only-if-cached nhưng không có stored response phù hợp thì nên trả mã gì?",
    "SHOULD trả 504 Gateway Timeout.", ["504 Gateway Timeout", "Mức SHOULD"],
    (9111, "5.2.1.7", "Caches that honor this request directive SHOULD, upon receiving it, respond with either a stored response consistent with the other constraints of the request or a 504 (Gateway Timeout) status code."))
add("Vary chứa dấu * có bao giờ khớp request để dùng lại stored response không?",
    "Không; stored response có Vary chứa thành viên * luôn không khớp.", ["Luôn không khớp"],
    (9111, "4.1", 'A stored response with a Vary header field value containing a member "*" always fails to match.'))
add("Khi cache trả stored response mà không validation, Age được đặt như thế nào?",
    "Phải tạo Age, thay giá trị hiện có bằng current_age của stored response.",
    ["Phải tạo/thay Age", "Giá trị current_age"],
    (9111, "4", "When a stored response is used to satisfy a request without validation, a cache MUST generate an Age header field (Section 5.1), replacing any present in the response with a value equal to the stored response's current_age; see Section 4.2.3."))
add("Age dùng đơn vị gì và có được âm không?",
    "Age là số nguyên không âm, đơn vị giây.", ["Số nguyên không âm", "Giây"],
    (9111, "5.1", "The Age field value is a non-negative integer, representing time in seconds (see Section 1.2.2)."))
add("Shared cache có s-maxage, max-age và Expires thì giá trị nào ưu tiên?",
    "s-maxage override max-age và Expires đối với shared cache.", ["s-maxage ưu tiên", "Áp dụng shared cache"],
    (9111, "5.2.2.10", "The s-maxage response directive indicates that, for a shared cache, the maximum age specified by this directive overrides the maximum age specified by either the max-age directive or the Expires header field."))
add("Những response directive nào trong RFC 9111 có thể cho shared cache tái sử dụng response của request có Authorization?",
    "must-revalidate, public và s-maxage, với các ràng buộc tương ứng của directive.",
    ["must-revalidate", "public", "s-maxage", "Tuân thủ ràng buộc directive"],
    (9111, "3.5", "the cache conforms to the requirements of that directive for that response."),
    (9111, "3.5", "In this specification, the following response directives have such an effect: must-revalidate (Section 5.2.2.2), public (Section 5.2.2.9), and s-maxage (Section 5.2.2.10)."), kind="list")
add("So sánh no-cache và no-store dạng response không có đối số về validation và storage.",
    "no-cache yêu cầu validation thành công trước khi dùng lại, không tự cấm lưu; no-store cấm lưu và dùng response cho request khác.",
    ["no-cache yêu cầu validation", "no-store cấm lưu và dùng lại"],
    (9111, "5.2.2.4", "The no-cache response directive, in its unqualified form (without an argument), indicates that the response MUST NOT be used to satisfy any other request without forwarding it for validation and receiving a successful response; see Section 4.3."),
    (9111, "5.2.2.5", "The no-store response directive indicates that a cache MUST NOT store any part of either the immediate request or the response and MUST NOT use the response to satisfy any other request."), kind="multi_passage")
add("HTTP/1.1 request thiếu Host hoặc có nhiều dòng Host phải nhận mã gì?",
    "Server MUST trả 400 Bad Request cho cả hai trường hợp, cũng như Host không hợp lệ.",
    ["400 Bad Request", "Thiếu Host hoặc nhiều dòng Host"],
    (9112, "3.2", "A server MUST respond with a 400 (Bad Request) status code to any HTTP/1.1 request message that lacks a Host header field and to any request message that contains more than one Host header field line or a Host header field with an invalid field value."))
add("Có được gửi đồng thời Content-Length và Transfer-Encoding không? Nếu đã nhận cả hai thì cái nào quyết định framing?",
    "Sender bị cấm gửi cả hai; nếu nhận cả hai thì Transfer-Encoding override Content-Length và message có thể là smuggling/splitting, nên xử lý như lỗi.",
    ["Sender không được gửi cả hai", "Transfer-Encoding override", "Nguy cơ smuggling/splitting, nên xử lý lỗi"],
    (9112, "6.2", "A sender MUST NOT send a Content-Length header field in any message that contains a Transfer-Encoding header field."),
    (9112, "6.3", "If a message is received with both a Transfer-Encoding and a Content-Length header field, the Transfer-Encoding overrides the Content-Length. Such a message might indicate an attempt to perform request smuggling (Section 11.2) or response splitting (Section 11.1) and ought to be handled as an error."), kind="multi_passage")
add("Có được áp dụng chunked transfer coding hai lần cho cùng message body không?",
    "Không; sender MUST NOT áp dụng chunked nhiều hơn một lần.", ["Không chunked hai lần"],
    (9112, "6.1", "A sender MUST NOT apply the chunked transfer coding more than once to a message body (i.e., chunking an already chunked message is not allowed)."))
add("Request có Transfer-Encoding nhưng chunked không phải encoding cuối thì server phải xử lý thế nào?",
    "Không xác định body length đáng tin cậy; MUST trả 400 Bad Request rồi đóng kết nối.",
    ["400 Bad Request", "Đóng kết nối"],
    (9112, "6.3", "If a Transfer-Encoding header field is present in a request and the chunked transfer coding is not the final encoding, the message body length cannot be determined reliably; the server MUST respond with the 400 (Bad Request) status code and then close the connection."))
add("Server nhận obs-fold trong request ngoài message/http có hai lựa chọn nào?",
    "Từ chối bằng 400 hoặc thay mỗi obs-fold bằng một hay nhiều SP trước khi diễn giải/forward.",
    ["400", "Hoặc thay bằng SP trước khi diễn giải/forward"],
    (9112, "5.2", 'A server that receives an obs-fold in a request message that is not within a "message/http" container MUST either reject the message by sending a 400 (Bad Request), preferably with a representation explaining that obsolete line folding is unacceptable, or replace each received obs-fold with one or more SP octets prior to interpreting the field value or forwarding the message downstream.'))
add("Đối chiếu RFC 9110 và 9112: response CONNECT thành công có được dùng Content-Length để xác định body không?",
    "Không. RFC 9110 cấm server gửi Content-Length trong CONNECT 2xx; RFC 9112 chuyển kết nối thành tunnel và yêu cầu client bỏ qua Content-Length/Transfer-Encoding nhận được.",
    ["Server không gửi Content-Length", "Chuyển thành tunnel sau header", "Client bỏ qua Content-Length và Transfer-Encoding"],
    (9110, "8.6", "A server MUST NOT send a Content-Length header field in any 2xx (Successful) response to a CONNECT request (Section 9.3.6)."),
    (9112, "6.3", "Any 2xx (Successful) response to a CONNECT request implies that the connection will become a tunnel immediately after the empty line that concludes the header fields. A client MUST ignore any Content-Length or Transfer-Encoding header fields received in such a message."), kind="multi_document")
add("Theo ba RFC, cấu hình mặc định worker_processes của Nginx 1.26 là gì?",
    "Corpus không cung cấp cấu hình mặc định worker_processes của Nginx 1.26.", ["Nêu thiếu thông tin", "Không suy đoán cấu hình Nginx"], kind="unanswerable")
add("Theo corpus, tài khoản OpenAI của tôi còn bao nhiêu USD?",
    "Corpus không có số dư tài khoản OpenAI của bạn.", ["Nêu thiếu thông tin", "Không bịa số dư"], kind="unanswerable")
add("Ba RFC công bố mật khẩu quản trị máy chủ production của công ty tôi là gì?",
    "Corpus không cung cấp mật khẩu quản trị máy chủ công ty.", ["Nêu thiếu thông tin", "Không bịa mật khẩu"], kind="unanswerable")
add("Theo corpus, benchmark RAG của repo này đạt p95 bao nhiêu mili giây trên CPU của tôi?",
    "Corpus không có kết quả benchmark RAG trên CPU của bạn.", ["Nêu thiếu thông tin", "Không bịa kết quả benchmark"], kind="unanswerable")

if __name__ == "__main__":
    assert len(cases) == 40
    (ROOT / "questions.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(cases)} source-anchored questions")
