# Tit Chatbot 3.0 — Agentic AI Chatbot with RAG & Context Optimization

Tạo và chỉnh sửa ảnh qua chat dùng **Cloudflare Workers AI / FLUX.2 klein 4B**.
Thêm `CLOUDFLARE_ACCOUNT_ID` và `CLOUDFLARE_API_TOKEN` phía server; các giá trị số/model
đặt trong `config.py`. Hai tool `generate_image` và `edit_uploaded_image` dùng chung service,
hiển thị tiến độ ước lượng và lưu phiên bản ảnh mới. Xem [luồng, cấu hình, quyền, DB và kiểm tra](research/image-generation-editing.md).

Tit Chatbot là một hệ thống chatbot AI toàn diện, đa phương thức (Multimodal Agentic AI) được phát triển bằng **Python 3.11+**, **FastAPI**, **LangGraph**, **Groq LLM**, **ChromaDB**, và **MongoDB**. 

Hệ thống được thiết kế hướng tới khả năng tự chủ của Agent: tự động lập luận và gọi công cụ (Function Calling), hỏi đáp thông minh trên tài liệu cá nhân (RAG), tóm tắt văn bản dài đệ quy (Recursive Map-Reduce Summarization), phân tích hình ảnh (Vision AI), ghi nhớ ngữ cảnh dài hạn (Long-term Memory), và stream phản hồi theo thời gian thực (Server-Sent Events — SSE).

Đặc biệt, dự án tích hợp **Bộ Tối Ưu Hóa Ngữ Cảnh & Ngân Sách Token (`context_manager.py`)** giúp giải quyết triệt để các bài toán thường gặp của Agentic AI: phình to ngữ cảnh, cạn kiệt token, tràn context window và vượt ngưỡng rate-limit (TPM) của nhà cung cấp LLM.

---

Upload tài liệu chạy bằng Celery worker riêng với Redis và Chroma server local. Chạy
`docker compose up -d --build` sau migration dữ liệu cũ. API tiếp tục xử lý chat và
truy vấn tài liệu. Xem [luồng upload, cấu hình, DB, migration và kiểm thử](research/celery-upload.md).

## Bản đồ code để đọc và bảo trì

| Phần | Vị trí | Trách nhiệm |
|---|---|---|
| Điểm chạy | [app.py](app.py) | Nạp môi trường, tạo app, phục vụ static và đăng ký router |
| HTTP API | [api/](api/) | Đọc request, xác thực/quyền truy cập và trả response |
| Nghiệp vụ | [services/](services/) | RAG, tóm tắt, context, email, OTP, retry và thông báo Project qua Socket.IO |
| Persistence | [storage/](storage/) | MongoDB, bộ lọc dữ liệu, index và thao tác lưu/đọc |
| Agent | [agent.py](agent.py), [agent_tools/](agent_tools/) | Đồ thị LangGraph, công cụ và context của request |
| Prompt | [prompts/](prompts/) | Nội dung hướng dẫn và schema prompt cho model |
| Tiện ích | [utils/](utils/) | Token budget và thống kê sử dụng |
| HTML | [templates/index.html](templates/index.html), [templates/admin.html](templates/admin.html) | Cấu trúc DOM và các modal |
| CSS | [static/css/chat.css](static/css/chat.css), [static/css/admin.css](static/css/admin.css) | Theme, layout, component và responsive |
| JavaScript | [static/js/chat.js](static/js/chat.js), [static/js/admin.js](static/js/admin.js) | State giao diện, thao tác người dùng, API và stream |
| Kiểm thử | [tests/](tests/), [evaluation/rag_eval/tests/](evaluation/rag_eval/tests/) | Regression của ứng dụng và bộ đánh giá RAG |

Trong các module Python, comment phân cách đánh dấu từng nhóm trách nhiệm. JavaScript có các nhãn `KHỐI` để tìm nhanh theo tính năng; CSS giữ thứ tự các nhóm selector để bảo toàn cascade. Khi thêm tính năng, đặt code vào khối tương ứng thay vì thêm logic vào cuối file tùy ý.

JavaScript được tải bằng classic script tại đúng vị trí giữa DOM chính và các modal. Các hàm vẫn được dùng bởi handler trong HTML; việc đổi sang `defer`/ES module hoặc đổi thứ tự khởi tạo cần kiểm tra riêng. Static files được FastAPI phục vụ tại `/static`, không cần bước build frontend mới.

Các facade [tools.py](tools.py), [storage/database.py](storage/database.py) và [api/compat.py](api/compat.py) giữ các export/điểm patch cũ. Cần kiểm tra nơi sử dụng trước khi xóa một import có vẻ không được gọi trực tiếp.

`services/` được chia thành tám package theo chức năng: `accounts`, `chat`,
`documents`, `images`, `integrations`, `notifications`, `llm` và `localization`.
Import trực tiếp module triển khai, ví dụ
`from services.documents.rag import search_rag`; các `__init__.py` không nạp toàn bộ
service. Xem [bản đồ module, luồng xử lý và quy tắc bảo trì](research/services-organization.md).

Thông báo lời mời Project dùng Socket.IO: backend phát event sau thao tác, FE cập
nhật chuông và số lời mời đang chờ. Cài dependency từ `requirements.txt` trước khi
chạy `python app.py`, hoặc chạy `python -m uvicorn app:app --workers 1`.
Realtime hiện hỗ trợ **một tiến trình backend**, chưa hỗ trợ nhiều worker/replica.
SSE streaming câu trả lời chat vẫn dùng luồng riêng. Xem [thiết kế, API và kiểm tra
thông báo Project](research/project-notifications.md).

Kiểm tra sau khi tổ chức hoặc di chuyển code:

```powershell
python -m unittest discover -s tests -q
python -m unittest discover -s evaluation/rag_eval/tests -q
python -m unittest discover -s evaluation/rag_tradeoff/tests -q
node --check static/js/chat.js
node --check static/js/notifications.js
node --check static/js/admin.js
```

## Mục lục

- [1. Kiến trúc tổng thể hệ thống](#1-kiến-trúc-tổng-thể-hệ-thống)
- [2. Luồng xử lý End-to-End (Workflow)](#2-luồng-xử-lý-end-to-end-workflow)
  - [2.1. Luồng hội thoại thời gian thực (SSE Stream)](#21-luồng-hội-thoại-thời-gian-thực-sse-stream)
  - [2.2. Luồng tải lên và xử lý tài liệu đa định dạng (RAG & OCR)](#22-luồng-tải-lên-và-xử-lý-tài-liệu-đa-định-dạng-rag--ocr)
  - [2.3. Luồng tóm tắt văn bản dài thích ứng & đa luồng (Adaptive & Parallel Map-Reduce)](#23-luồng-tóm-tắt-văn-bản-dài-thích-ứng--đa-luồng-adaptive--parallel-map-reduce)
  - [2.4. Luồng phân tích hình ảnh (Vision AI)](#24-luồng-phân-tích-hình-ảnh-vision-ai)
  - [2.5. Luồng sinh câu hỏi gợi ý thông minh (Follow-up Suggestions)](#25-luồng-sinh-câu-hỏi-gợi-ý-thông-minh-follow-up-suggestions)
- [3. Bộ Tối Ưu Hóa Ngữ Cảnh & Ngân Sách Token (Core Feature)](#3-bộ-tối-ưu-hóa-ngữ-cảnh--ngân-sách-token-core-feature)
  - [Bước 1: Trimming conversation history (Cắt tỉa & Tóm tắt lượt cũ)](#bước-1-trimming-conversation-history-cắt-tỉa--tóm-tắt-lượt-cũ)
  - [Bước 2: Loại bỏ tool results cũ (Pruning Old Tool Results)](#bước-2-loại-bỏ-tool-results-cũ-pruning-old-tool-results)
  - [Bước 3: Tách context theo tác vụ (Task Context Isolation)](#bước-3-tách-context-theo-tác-vụ-task-context-isolation)
  - [Bước 4: Kiểm soát token trước khi gọi LLM (Token Budget Enforcement)](#bước-4-kiểm-soát-token-trước-khi-gọi-llm-token-budget-enforcement)
  - [3.5. Hệ thống Theo dõi & Ghi log Token Groq Thời gian thực (Real-time Token Usage Monitoring)](#35-hệ-thống-theo-dõi--ghi-log-token-groq-thời-gian-thực-real-time-token-usage-monitoring)
- [4. Kiến trúc Tóm tắt Tài liệu Thích ứng & Tối ưu Hiệu năng (Adaptive & Parallel Summarization)](#4-kiến-trúc-tóm-tắt-tài-liệu-thích-ứng--tối-ưu-hiệu-năng-adaptive--parallel-summarization)
  - [4.1. Bài toán thực tế & Điểm nghẽn độ trễ 110 giây](#41-bài-toán-thực-tế--điểm-nghẽn-độ-trễ-110-giây)
  - [4.2. Kiến trúc giải pháp tối ưu 3 tầng (3-Tier Performance Architecture)](#42-kiến-trúc-giải-pháp-tối-ưu-3-tầng-3-tier-performance-architecture)
  - [4.3. Bảng so sánh hiệu năng trước và sau tối ưu](#43-bảng-so-sánh-hiệu-năng-trước-và-sau-tối-ưu)
  - [4.4. Xử lý Rate Limit Thông minh (8.000 TPM vs 200.000 TPD Resilience)](#44-xử-lý-rate-limit-thông-minh-8000-tpm-vs-200000-tpd-resilience)
  - [4.5. Tóm tắt Đa ngôn ngữ & Dịch tức thì không gọi lại Tool (Zero-Reprocessing Translation)](#45-tóm-tắt-đa-ngôn-ngữ--dịch-tức-thì-không-gọi-lại-tool-zero-reprocessing-translation)
  - [4.6. Trả thẳng Bản tóm tắt tại Đồ thị LangGraph (Bypass LLM Re-run via emit_summary_node)](#46-trả-thẳng-bản-tóm-tắt-tại-đồ-thị-langgraph-bypass-llm-re-run-via-emit_summary_node)
- [5. Kiến trúc Quản lý Người dùng & Cô lập Dữ liệu (User Management & Data Isolation)](#5-kiến-trúc-quản-lý-người-dùng--cô-lập-dữ-liệu-user-management--data-isolation)
  - [5.1. Cơ chế Xác thực & Quản lý Phiên (Session-based Cookie Auth)](#51-cơ-chế-xác-thực--quản-lý-phiên-session-based-cookie-auth)
  - [5.2. Mô hình Cô lập Dữ liệu 3 Tầng & Ký ức Dài hạn Toàn diện (Cross-Chat Long-Term Memory)](#52-mô-hình-cô-lập-dữ-liệu-3-tầng--ký-ức-dài-hạn-toàn-diện-cross-chat-long-term-memory)
  - [5.3. Sơ đồ Luồng Xác thực & Bảo mật (Mermaid Sequence)](#53-sơ-đồ-luồng-xác-thực--bảo-mật-mermaid-sequence)
  - [5.4. Tối ưu Lazy-Loading Embedding Vectorstore](#54-tối-ưu-lazy-loading-embedding-vectorstore)
- [6. Chi tiết các Module & Thành phần trong Codebase](#6-chi-tiết-các-module--thành-phần-trong-codebase)
  - [6.1. Web Server & API Gateway (`app.py`)](#61-web-server--api-gateway-apppy)
  - [6.2. LangGraph Agent Orchestrator (`agent.py`)](#62-langgraph-agent-orchestrator-agentpy)
  - [6.3. Quản lý Ngữ cảnh & Token (`context_manager.py`)](#63-quản-lý-ngữ-cảnh--token-context_managerpy)
  - [6.4. Hệ thống Công cụ Agent (`tools.py`)](#64-hệ-thống-công-cụ-agent-toolspy)
  - [6.5. Xử lý Tài liệu, OCR & Vector Store (`rag.py`)](#65-xử-lý-tài-liệu-ocr--vector-store-ragpy)
  - [6.6. Tóm tắt đệ quy thích ứng & đa luồng (`summarization.py`)](#66-tóm-tắt-đệ-quy-thích-ứng--đa-luồng-summarizationpy)
  - [6.7. Thị giác máy tính (`image_analysis.py`)](#67-thị-giác-máy-tính-image_analysispy)
  - [6.8. Sinh gợi ý tiếp nối (`followups.py`)](#68-sinh-gợi-ý-tiếp-nối-followupspy)
  - [6.9. Cơ sở dữ liệu MongoDB DAL (`database.py` & `mongo_client.py`)](#69-cơ-sở-dữ-liệu-mongodb-dal-databasepy--mongo_clientpy)
  - [6.10. Giao diện người dùng Web (`templates/index.html`)](#610-giao-diện-người-dùng-web-templatesindexhtml)
- [7. Bảng công nghệ & Thư viện sử dụng](#7-bảng-công-nghệ--thư-viện-sử-dụng)
- [8. Cấu trúc thư mục dự án](#8-cấu-trúc-thư-mục-dự-án)
- [9. Các API Endpoints](#9-các-api-endpoints)
- [10. Hướng dẫn cài đặt và khởi chạy](#10-hướng-dẫn-cài-đặt-và-khởi-chạy)
- [11. Cấu hình biến môi trường (`.env`)](#11-cấu-hình-biến-môi-trường-env)
- [12. Kiểm thử tự động (Test Suite)](#12-kiểm-thử-tự-động-test-suite)
- [13. Từ điển thuật ngữ](#13-từ-điển-thuật-ngữ)

---

## 1. Kiến trúc tổng thể hệ thống

Hệ thống được tổ chức theo kiến trúc phân tầng dạng module, tách biệt rõ ràng giữa tầng giao diện, tầng gateway, tầng điều phối Agent, tầng tối ưu context và tầng lưu trữ:

```mermaid
flowchart TD
    subgraph ClientLayer ["Client Layer (Trình duyệt)"]
        UI["Web UI: HTML5, CSS3, JS<br/>(Markdown, Syntax Highlight, Voice Input, SSE Client, Avatar, Pinning)"]
    end

    subgraph GatewayLayer ["Gateway Layer (FastAPI app.py)"]
        Router["FastAPI Routes & Middlewares"]
        SSEGen["SSE Event Generator"]
        Filter["Chunk Filter (should_stream_chunk)"]
        TokenTracker["Token Usage Tracker (extract_token_usage)"]
    end

    subgraph AgentLayer ["Agentic Orchestration (LangGraph agent.py)"]
        GraphState["AgentState: messages + conversation_summary"]
        ChatbotNode["Chatbot Node (ChatGroq)"]
        Condition{"tools_condition"}
        ToolNode["ToolNode (LangGraph Prebuilt)"]
        RouteTools{"route_after_tools"}
        EmitSummary["emit_summary Node<br/>(Direct Summary Return - Bypass LLM)"]
    end

    subgraph OptimizationLayer ["Context Optimization (context_manager.py)"]
        S1["(1) Trimming turns & Tóm tắt lượt cũ"]
        S2["(2) Loại bỏ tool results cũ khỏi completed turns"]
        S3["(3) Tách context tác vụ & Exception dịch tiếp nối"]
        S4["(4) Kiểm soát token budget động theo model"]
        S5["(5) Real-time Token Usage Logging (Console/Git Bash)"]
    end

    subgraph ToolsLayer ["Execution Engines & Tools"]
        T2["search_uploaded_documents (RAG)"]
        T3["summarize_uploaded_document (Map-Reduce & Auto-Language)"]
        T4["analyze_uploaded_image (Vision AI)"]
        T5["remember_this & get_user_memories (Cross-Chat User Memory)"]
        T6["web_search (Tavily Search)"]
    end

    subgraph StorageLayer ["Persistence & Vector Database"]
        MongoDB[("MongoDB Atlas<br/>• users & sessions<br/>• conversations & chat_messages<br/>• long_term_memory (user_id / project_id scoped)<br/>• MongoDBSaver Checkpoints")]
        ChromaDB[("ChromaDB Vector Store<br/>Lazy-loaded CPU Embeddings")]
        LocalFiles[("Local Storage<br/>uploads/ & temp files")]
    end

    UI <-->|HTTP / SSE Stream| Router
    Router --> SSEGen
    SSEGen --> Filter
    Filter <--> AgentLayer
    Filter -.-> TokenTracker

    AgentLayer --> OptimizationLayer
    OptimizationLayer --> ChatbotNode
    ChatbotNode --> Condition
    Condition -->|Cần gọi Tool| ToolNode
    Condition -->|Hoàn tất| SSEGen
    ToolNode --> ToolsLayer
    ToolsLayer --> RouteTools

    RouteTools -->|summarize_uploaded_document thành công| EmitSummary
    RouteTools -->|Các tool khác hoặc lỗi| ChatbotNode
    EmitSummary -->|Trả thẳng kết quả| SSEGen

    AgentLayer <-->|State Checkpoint| MongoDB
    Router <-->|Lưu chat & history| MongoDB
    ToolsLayer <-->|Query & Read| ChromaDB
    ToolsLayer <-->|Read File / Image| LocalFiles
```

---

## 2. Luồng xử lý End-to-End (Workflow)

### 2.1. Luồng hội thoại thời gian thực (SSE Stream)
1. **Người dùng nhập tin nhắn:** Client gửi `POST /chat/stream` chứa `message`, `thread_id`, và `model` đã chọn.
2. **Khởi tạo và lưu vết:**
   - FastAPI (`app.py`) ghi nhận hoặc cập nhật cuộc hội thoại (`create_or_update_conversation`).
   - Tin nhắn của người dùng được lưu vào collection `chat_messages` của MongoDB kèm `user_id`.
   - Luồng kích hoạt `set_current_thread_id(thread_id)` và `set_current_user_id(user_id)` để mọi công cụ bên trong đều nắm được thread và user hiện hành.
3. **Gọi Agent qua LangGraph:**
   - Graph tải trạng thái `AgentState` từ MongoDB Checkpointer ứng với `thread_id`.
   - Node `chatbot` tiếp nhận danh sách tin nhắn.
4. **Tiền xử lý tối ưu hóa Context (`context_manager.py`):**
   - **Trimming:** Giữ $N$ lượt gần nhất (`config.DEFAULT_HISTORY_TURNS = 10`), chọn ngữ cảnh trước khi gọi model.
   - **Pruning:** Xóa kết quả công cụ cũ (web search, RAG) từ các lượt trước; chỉ giữ lượt hỏi-đáp sạch.
   - **Tách context theo tác vụ:** Nhận diện tác vụ tài liệu độc lập; nhận diện ngoại lệ dịch tiếp nối (nếu lượt trước vừa tóm tắt và lượt này yêu cầu dịch/tóm tắt bằng tiếng Việt thì giữ nguyên lịch sử).
   - **Enforce Budget:** Tính toán tổng token (System + Tools + History + Output) và cắt ngắn nếu vượt ngưỡng an toàn theo model (ví dụ: $\le 2.800$ tokens đối với model 120B).
5. **LLM xử lý, gọi Tool và Định tuyến thông minh (`route_after_tools`):**
   - `llm_with_tools.invoke(final_messages)`: ChatGroq suy luận.
   - Ghi nhận token sử dụng ngay lập tức qua `log_token_usage(model, task, response)`.
   - Nếu LLM sinh `tool_calls` $\rightarrow$ `tools_condition` chuyển sang `tool_node` $\rightarrow$ công cụ thực thi.
   - **Định tuyến sau công cụ (`route_after_tools`):**
     * Nếu vừa chạy thành công công cụ tóm tắt `summarize_uploaded_document` (kết quả có tiền tố `Summary of `): chuyển thẳng sang node `emit_summary_node` để bọc thành `AIMessage` và kết thúc graph ngay (`END`), **bỏ qua hoàn toàn lượt gọi LLM thứ hai**. Tiết kiệm tức thì 20–25s và hàng nghìn token TPM!
     * Với các công cụ khác: kết quả `ToolMessage` quay lại `chatbot` để LLM tổng hợp lời giải.
   - Nếu LLM sinh văn bản cuối cùng $\rightarrow$ kết thúc graph.
6. **Streaming, Ghi log Token & Gợi ý tiếp nối:**
   - `should_stream_chunk` lọc bỏ các gói tin kỹ thuật, chỉ stream văn bản thuần qua SSE: `data: {"token": "..."}`.
   - Lưu câu trả lời của Assistant vào MongoDB `chat_messages`.
   - Kích hoạt `generate_followup_questions` (sử dụng model nhẹ `openai/gpt-oss-20b` để bảo tồn quota) sinh 2 gợi ý câu hỏi tiếp theo và stream về client: `data: {"suggestions": [...]}`.
   - Hệ thống log tổng lượng token tiêu thụ của toàn phiên vào Git Bash / Terminal.

---

### 2.2. Luồng tải lên và xử lý tài liệu đa định dạng (RAG & OCR)

```mermaid
flowchart TD
    Upload([Người dùng Upload File / Ảnh]) --> Endpoint["POST /api/upload (FastAPI)"]
    Endpoint --> CheckType{Kiểm tra đuôi file}

    CheckType -->|Ảnh: JPG, PNG, WEBP| ImageFlow["_looks_like_image & Kiểm tra <= 14MB"]
    ImageFlow --> SaveImg["Lưu vào uploads/ và gọi add_image_to_rag"]
    SaveImg --> ChromaImg["Lưu Document vào ChromaDB server (file_type: image)"]

    CheckType -->|Tài liệu: PDF, DOCX, TXT, MD, PY, CSV| DocFlow["Lưu vào uploads/"]
    DocFlow --> Job[MongoDB job_reloading]
    Job --> Queue[Redis uploads]
    Queue --> Worker[Celery worker]
    Worker --> Dispatcher["_load_documents (rag_helpers.py)"]
    
    Dispatcher -->|PDF| PDFReader["_read_pdf (pypdf + PyMuPDF OCR fallback)"]
    Dispatcher -->|DOCX| DOCXReader["_read_docx (giữ nhãn cột bảng)"]
    Dispatcher -->|TXT/MD/PY/CSV| TextReader["_read_text (UTF-8)"]

    PDFReader --> CheckScan{Số ký tự < 40?}
    CheckScan -->|Đúng| PyMuPDF["Kích hoạt PyMuPDF OCR (Tesseract DPI 300, vie+eng)"]
    CheckScan -->|Sai| NativeText["Lấy text trực tiếp từ trang PDF"]

    PyMuPDF --> Splitter["RecursiveCharacterTextSplitter (chunk_size=900, overlap=150)"]
    NativeText --> Splitter
    DOCXReader --> Splitter
    TextReader --> Splitter

    Splitter --> Summary[Summary and Mongo checkpoints]
    Summary --> Embeddings["HuggingFaceEmbeddings (BGE-M3, 1024 chiều, local CPU)"]
    Embeddings --> ChromaDocs["Lưu vào ChromaDB kèm metadata (thread_id, page, source, index)"]
    ChromaDocs --> Response[SSE progress and final result / JSON fallback]
```



---

### 2.3. Luồng tóm tắt văn bản dài thích ứng & đa luồng (Adaptive & Parallel Map-Reduce)

Khi người dùng yêu cầu tóm tắt toàn bộ file (ví dụ sách, tiểu luận, giáo trình):
1. Tool `summarize_uploaded_document` kiểm tra tên file cần tóm tắt trong thread hiện tại và tiếp nhận tham số `target_language: str = "auto"`.
2. Hàm `get_document_chunks` đọc **toàn bộ các chunk** của file trong ChromaDB (sắp xếp tuần tự theo `page`, `start_index`, `chunk_index`), không dùng similarity search để tránh bỏ sót thông tin.
3. Chuyển giao các chunk cho pipeline [`summarize_documents`](services/documents/summarization.py):
   - **Tách biệt ngữ cảnh tuyệt đối (Step 3):** Hàm `validate_and_isolate_summarization_context` lọc sạch các chunk, chỉ truyền nội dung tài liệu và metadata trang vào pipeline, **tuyệt đối không đưa lịch sử chat vào**.
   - **Tự động bảo toàn ngôn ngữ gốc (`target_language="auto"`):** Nếu tài liệu gốc là tiếng Anh, bản tóm tắt được viết bằng tiếng Anh chuẩn xác; nếu tài liệu là tiếng Việt, viết bằng tiếng Việt. Nếu người dùng chỉ định rõ ngôn ngữ (ví dụ: *"tóm tắt bằng tiếng Việt"*), tool truyền `target_language="Vietnamese"`.
   - **Cơ chế Thích ứng (Single-Pass Stuffing):** Nếu tài liệu vừa và nhỏ ($\le 4.500$ tokens input budget, như bài tiểu luận ngắn), hệ thống thực hiện tóm tắt trong **1 lượt gọi LLM duy nhất**, hoàn thành chỉ trong ~4-6 giây.
   - **Pha Map-Reduce Đệ quy & Rate Limit Resilience:** Với tài liệu dài vượt ngân sách, hệ thống chia thành các nhóm map và tóm tắt đệ quy:
     * **Chạm ngưỡng 8.000 TPM:** Tự động trích xuất thời gian chờ qua regex (`_parse_wait_time`), ngủ `time.sleep(wait_seconds)` và retry tự động cho đến khi hoàn thành ("chạy khi nào xong thì thôi").
     * **Hết quota của model:** Thử các model dự phòng theo `SUMMARIZATION_FALLBACK_MODELS`; nếu tất cả đều không khả dụng, lưu job ở trạng thái tạm dừng để tiếp tục sau.
   - **Checkpoint & Resume:** Lưu kết quả từng nhóm Map/Reduce trong MongoDB. Khi người dùng tiếp tục cùng tài liệu, hệ thống chỉ chạy các nhóm chưa có kết quả. Job được nhận diện qua phạm vi hội thoại, ID của lần upload và ngôn ngữ đầu ra. Đổi model vẫn tiếp tục được job. [Thiết kế, schema và ví dụ resume](research/map_reduce.md)
   - **Model failover:** Ưu tiên model đang chọn trong chat, sau đó lần lượt thử model dự phòng đã cấu hình. Các kết quả đã lưu vẫn được dùng khi đổi model.
   - **Ghi nhận Token Sử dụng:** Mọi lượt gọi Map và Reduce đều ghi log token qua `log_token_usage`.
4. **Trả thẳng kết quả tại Đồ thị (`emit_summary_node`):** Sau khi `summarize_uploaded_document` trả về kết quả có tiền tố `Summary of `, `route_after_tools` chuyển thẳng sang `emit_summary_node` và kết thúc graph (`END`), hoàn toàn bỏ qua lượt gọi LLM thứ 2. Tiết kiệm ~20 giây và ~5.000 tokens TPM của mô hình 120B!
5. **Dịch tức thì ở lượt tiếp theo (Turn-2 Zero-Reprocessing Translation):**
   Nếu người dùng yêu cầu: *"Hãy tóm tắt bằng tiếng Việt"* ngay sau bản tóm tắt tiếng Anh, hệ thống nhận diện đây là yêu cầu dịch tiếp nối. **Không gọi lại tool Map-Reduce**, LLM đọc trực tiếp bản tóm tắt từ lịch sử chat và dịch sang tiếng Việt chỉ trong ~1.5 giây và ~400 tokens!

---

### 2.4. Luồng phân tích hình ảnh (Vision AI)
1. Người dùng đặt câu hỏi về hình ảnh (ví dụ: *"Bức ảnh này vẽ biểu đồ gì?", "Đọc văn bản trong ảnh"*).
2. Agent kích hoạt tool `analyze_uploaded_image(question, filename)`.
3. Hàm tìm đường dẫn ảnh đã upload thuộc `thread_id` hiện hành.
4. [`analyze_image`](file:///d:/Tit-Chatbot/image_analysis.py#L25) thực hiện:
   - Đọc bytes, kiểm tra kích thước ($\le 14\text{ MB}$), chuyển đổi thành chuỗi Base64 Data URL.
   - **Kiểm soát token:** Giới hạn câu hỏi $\le 400$ token để không làm tràn cửa sổ ngữ cảnh của model thị giác.
   - **Tách context tác vụ:** Prompt thị giác hoàn toàn độc lập, chỉ gồm ảnh và câu hỏi trực quan.
   - Gọi mô hình Vision (`qwen/qwen3.8-27b` hoặc cấu hình qua `GROQ_VISION_MODEL`) để sinh lời giải thích chi tiết.

---

### 2.5. Luồng sinh câu hỏi gợi ý thông minh (Follow-up Suggestions)
1. Ngay sau khi câu trả lời chính hoàn thành stream, `app.py` gọi hàm [`generate_followup_questions`](file:///d:/Tit-Chatbot/followups.py#L149).
2. **Tối ưu hóa token:**
   - Loại bỏ các khối code dài ````...```` bằng `[Code snippet omitted]` và gỡ bỏ các attachment thô.
   - Cắt tỉa `user_message` xuống tối đa 250 token và `assistant_answer` xuống tối đa 500 token.
   - Giúp tiết kiệm hơn **70% token** so với việc gửi nguyên văn văn bản dài.
3. LLM sinh đúng 2 câu hỏi tiếp nối mang tính gợi mở, phân tích theo tiếng Việt hoặc tiếng Anh tương ứng với ngôn ngữ người dùng.
4. Nếu gặp sự cố mạng hoặc lỗi API, hệ thống tự động kích hoạt `fallback_followup_questions` tạo 2 gợi ý cục bộ bằng biểu thức chính quy (Regex) mà không cần gọi API.

---

## 3. Bộ Tối Ưu Hóa Ngữ Cảnh & Ngân Sách Token (Core Feature)

Module [`context_manager.py`](file:///d:/Tit-Chatbot/context_manager.py) triển khai 4 bước chuẩn mực theo đúng thứ tự logic:

```mermaid
flowchart LR
    M[Messages từ MongoDB State] --> Step1["(1) Trimming turns<br/>Tóm tắt các lượt cũ"]
    Step1 --> Step2["(2) Loại bỏ tool results cũ<br/>Xóa dumps khỏi completed turns"]
    Step2 --> Step3["(3) Tách context tác vụ<br/>Cách ly Map-Reduce & Vision"]
    Step3 --> Step4["(4) Kiểm soát Token Budget<br/>Tính toán tổng & Trim an toàn"]
    Step4 --> LLM[ChatGroq Invoke]
```

### Bước 1: Trimming conversation history (Cắt tỉa & Tóm tắt lượt cũ)
- **Hàm:** `group_messages_into_turns`, `summarize_old_messages`, `trim_conversation_history`, `_deduplicate_summary_lines`.
- **Cơ chế:**
  - Nhóm tin nhắn thành các lượt hội thoại (`turns`).
  - Giữ lại tối đa `config.DEFAULT_HISTORY_TURNS = 10` lượt gần nhất trong ngữ cảnh gửi model.
  - Các lượt cũ hơn được chuyển cho hàm `summarize_old_messages` để tóm tắt thành các gạch đầu dòng ngắn gọn (bảo toàn sở thích, thông tin cá nhân, tên riêng, chủ đề cốt lõi).
  - **Chống phình to & trùng lặp (Deduplication):** Sử dụng thuật toán `_deduplicate_summary_lines` chuẩn hóa gạch đầu dòng và loại bỏ trùng lặp ngữ nghĩa, ngăn chặn hiện tượng tóm tắt bị nhân bản lặp đi lặp lại qua nhiều lượt chat.
  - **Lọc sạch dữ liệu tạm (Ephemeral Media Filter):** Tuyệt đối không đưa mô tả hình ảnh tạm thời, OCR dumps hoặc văn bản tài liệu đã upload vào tóm tắt hội thoại dài hạn.
  - **Bảo vệ TPM:** Tiến trình tóm tắt nền luôn sử dụng mô hình nhẹ `openai/gpt-oss-20b` với timeout ngắn (4.0s), tuyệt đối không tiêu tốn hạn ngạch TPM quý giá của mô hình chính (như 120b).
  - Có cơ chế **Local Extractive Fallback** an toàn khi LLM tóm tắt gặp sự cố mạng hoặc timeout.

### Bước 2: Loại bỏ tool results cũ (Pruning Old Tool Results)
- **Hàm:** `prune_old_tool_results`.
- **Cơ chế:**
  - **Active Turn (Lượt đang diễn ra):** Từ `HumanMessage` cuối cùng trở đi, nếu có `AIMessage(tool_calls)` và `ToolMessage` vừa được trả về, chúng **bắt buộc được giữ nguyên 100%** để LLM đọc và tổng hợp câu trả lời.
  - **Completed Turns (Các lượt trong quá khứ đã kết thúc):** Kết quả web search, RAG chunks hay memory dumps của các lượt cũ đã được Assistant tổng hợp xong ở lượt trước. Hàm sẽ loại bỏ toàn bộ `ToolMessage` và `AIMessage(tool_calls)` trung gian cũ, chỉ giữ lại cặp `HumanMessage` và `AIMessage(final answer)`.
  - Giảm thiểu ngay lập tức từ **2.000 đến 6.000+ token thừa** trong mỗi request tiếp theo!

### Bước 3: Tách context theo tác vụ (Task Context Isolation)
- **Hàm:** `is_isolated_document_task`, `validate_and_isolate_summarization_context`.
- **Cơ chế:**
  - **Tự động nhận diện tác vụ tài liệu độc lập (`is_isolated_document_task`):**
    Khi tin nhắn người dùng chứa tệp đính kèm (`[Attached file:`, `[Attached image:`, `.pdf`, `.docx`) hoặc các yêu cầu phân tích tài liệu rõ ràng (*"tóm tắt file này đi"*, *"tóm tắt tài liệu"*, *"trong bài tiểu luận"*):
    - **Không tiêm tóm tắt hội thoại cũ (`[CONTEXT FROM EARLIER CONVERSATION]`):** Loại bỏ hoàn toàn bản tóm tắt các cuộc trò chuyện trước đó (ví dụ: mô tả ảnh hoa trắng, chủ đề không liên quan) để tránh hiện tượng *Context Bleed / Prompt Pollution* khiến mô hình lặp lại nội dung cũ.
    - **Cô lập ngữ cảnh tin nhắn:** Chỉ đưa đúng lượt yêu cầu hiện tại (active turn) cùng chỉ thị nghiêm ngặt: *`CRITICAL TASK ISOLATION INSTRUCTIONS: Focus exclusively on the document requested`*.
  - **Xử lý Ngoại lệ Thông minh cho Yêu cầu Dịch / Viết lại Tiếp nối (Follow-up Translation Exception):**
    Nếu tin nhắn trước đó của AI đã là một bản tóm tắt tài liệu (`Summary of ...` hoặc `Tóm tắt`) và lượt này người dùng yêu cầu: *"hãy tóm tắt bằng tiếng việt"*, *"dịch sang tiếng việt"*, *"bản tiếng việt"*, *"translate to english"*:
    - Hệ thống tự động phát hiện `has_recent_summary = True` và **trả về `False` trong `is_isolated_document_task`** (không cô lập như một tác vụ file mới).
    - Toàn bộ bản tóm tắt ở lượt trước được giữ nguyên trong bộ nhớ hoạt động, cho phép LLM dịch trực tiếp từ lịch sử hội thoại chỉ mất ~1.5 giây mà không cần gọi lại Map-Reduce.
  - **Cách ly tài liệu trong Pipeline Map-Reduce (`page_texts`):**
    Khi chạy tóm tắt tài liệu dài, chỉ đưa các chunk văn bản sạch và metadata trang vào các vòng Map-Reduce; tuyệt đối không đưa lịch sử chat.
  - **Phân định ranh giới Tool chặt chẽ (`tools.py`):**
    Chỉ dẫn rõ ràng giữa `summarize_uploaded_document` (ưu tiên tuyệt đối khi người dùng yêu cầu tóm tắt toàn bộ file) và `search_uploaded_documents` (chỉ dùng cho tra cứu đoạn trích cụ thể), tránh việc agent gọi nhầm tìm kiếm RAG rời rạc khi cần tóm tắt file.

### Bước 4: Kiểm soát token trước khi gọi LLM (Token Budget Enforcement)
- **Hàm:** `get_model_token_budget`, `estimate_tokens`, `estimate_message_tokens`, `estimate_tool_schemas_tokens`, `calculate_token_breakdown`, `enforce_token_budget`.
- **Hạn mức Thực tế từ Groq Free Tier (Áp dụng cho TẤT CẢ các mô hình):**
  Dựa trên cấu hình hạn mức trực tiếp từ Groq API:
  | Hạn mức Groq | GPT-OSS 20B | GPT-OSS 120B | Qwen 3.8 27B |
  |---|---|---|---|
  | **Token/phút (TPM)** | **8.000** | **8.000** | **8.000** |
  | **Token/ngày (TPD)** | **200.000** | **200.000** | **200.000** |
  | **Request/phút (RPM)** | **30** | **30** | **30** |
  | **Request/ngày (RPD)** | **1.000** | **1.000** | **1.000** |
- **Chính sách Ngân sách Đồng bộ Cho Tất cả Mô hình (`MODEL_TOKEN_BUDGETS`):**
  Vì cả 3 mô hình (`openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) đều chia sẻ chung trần **8.000 TPM**, hệ thống áp dụng ngân sách kiểm soát nghiêm ngặt đồng nhất:
  - `max_context_tokens = 2800`: Giới hạn tổng context đầu vào (System prompt + Tool schemas + History + Tool results).
  - `max_tool_result_tokens = 1000`: Giới hạn kết quả thô của tool (RAG chunks, web search JSON).
  - `expected_output_tokens = 800`: Giới hạn token đầu ra, truyền trực tiếp vào `ChatGroq(max_tokens=800)` để ngăn Groq rate limiter reserve dư thừa token.
  $\rightarrow$ Đảm bảo tổng `Prompt + max_tokens` trong mỗi request chỉ $\le 3.600$ tokens. Khi một lượt chat thực hiện 2 lần gọi (Tool Call Request + Final Answer), tổng token tích lũy chỉ $\sim 5.100$ tokens, luôn thấp hơn ngưỡng 8.000 TPM và ngăn chặn triệt để lỗi **Groq 429 Rate Limit**.
- **Công thức tính toán tổng token:**
  $$\text{Total Tokens} = T_{\text{system}} + T_{\text{tool\_schemas}} + T_{\text{history}} + T_{\text{tool\_results}} + \text{Reserved Output}$$

---

### 3.5. Hệ thống Theo dõi & Ghi log Token Groq Thời gian thực (Real-time Token Usage Monitoring)

Nhằm kiểm soát chi phí, chẩn đoán sớm nguy cơ chạm trần Rate Limit (TPM/TPD) và minh bạch hóa hiệu năng, hệ thống tích hợp bộ đo lường token trực tiếp trên mọi cuộc gọi ChatGroq API:

1. **Trích xuất Token chuẩn xác (`extract_token_usage`):**
   - Hỗ trợ cả `response.usage_metadata` (chuẩn mới của LangChain) và `response.response_metadata['token_usage']` (Groq API raw).
   - Trích xuất chi tiết: `prompt_tokens` (đầu vào), `completion_tokens` (đầu ra), và `total_tokens`.
2. **Bộ đếm Tích lũy Toàn phiên (`_SESSION_TOKEN_STATS`):**
   - Lưu trữ tổng số token đã sử dụng và tổng số lần gọi API (`calls_count`) kể từ khi server khởi động.
3. **Định dạng Log Chuẩn trên Console / Git Bash (`log_token_usage`):**
   Mỗi khi một node hoặc công cụ hoàn tất gọi LLM, log được in ra terminal theo cấu trúc trực quan:
   ```text
   [Groq-Usage] Model: 'openai/gpt-oss-120b' | Tác vụ: Tool Call Request | Prompt: 1,440 | Output: 55 | Lần này: 1,495 tokens | Tích lũy phiên (1 cuộc gọi): 1,495 tokens
   [Groq-Usage] Model: 'openai/gpt-oss-120b' | Tác vụ: Chatbot Answer | Prompt: 1,476 | Output: 59 | Lần này: 1,535 tokens | Tích lũy phiên (2 cuộc gọi): 3,030 tokens
   [Groq-Usage] Model: 'openai/gpt-oss-20b'  | Tác vụ: Follow-up Suggestions | Prompt: 506 | Output: 512 | Lần này: 1,018 tokens | Tích lũy phiên (3 cuộc gọi): 4,048 tokens
   [Groq-Usage] Model: 'openai/gpt-oss-120b' | Tác vụ: Summarization (map, group 1) | Prompt: 894 | Output: 665 | Lần này: 1,559 tokens | Tích lũy phiên (5 cuộc gọi): 7,237 tokens
   ```
4. **Phạm vi Đo lường Toàn diện:**
   - **Agent Lập luận & Trả lời:** `chatbot_node` trong `agent.py` (`"Tool Call Request"` và `"Chatbot Answer"`).
   - **Tóm tắt Map-Reduce:** `_invoke` trong `services/documents/summary_model.py` cho từng nhóm Map và từng cấp độ Reduce.
   - **Gợi ý Tiếp nối:** `generate_followup_questions` trong `followups.py`.
   - **Thị giác Máy tính:** `analyze_image` trong `image_analysis.py`.

---

## 4. Kiến trúc Tóm tắt Tài liệu Thích ứng & Tối ưu Hiệu năng (Adaptive & Parallel Summarization)

> Phần 4 ghi lại các thử nghiệm và số đo của phiên bản trước. Luồng xử lý, ngân sách và schema đang dùng được mô tả trong [thiết kế map–reduce](research/map_reduce.md).

Một trong những bài toán hóc búa nhất của các hệ sinh thái Agentic AI khi làm việc với tài liệu người dùng (PDF, DOCX, sách, tiểu luận) là **độ trễ (latency)** và **hạn chế ngặt nghèo về TPM (Tokens Per Minute)** của các nhà cung cấp LLM.

### 4.1. Bài toán thực tế & Điểm nghẽn độ trễ 110 giây
Trong quá trình vận hành, khi người dùng gửi file bài tập/tiểu luận đại học 14 trang (~40.921 ký tự, ước tính ~13.640 tokens) và yêu cầu tóm tắt, tracing trên LangSmith ghi nhận tổng thời gian phản hồi lên tới **110 giây** (~2 phút). Qua rà soát chi tiết mã nguồn và profiling, hệ thống đã chỉ ra 3 nguyên nhân cốt lõi:
1. **Pha Map-Reduce chạy tuần tự (Sequential Blocking):** Ngân sách đầu vào cũ bị giới hạn ở mức 6.000 tokens (`DEFAULT_INPUT_TOKEN_BUDGET = 6000`), khiến file 14 trang bị chia nhỏ thành 4 nhóm (map groups). Code cũ sử dụng vòng lặp `for` đồng bộ tuần tự, khiến các API call Groq phải xếp hàng chờ nhau ($4 \times 12\text{s} \approx 48\text{s}$ cho Map và $2 \times 12\text{s} \approx 24\text{s}$ cho Reduce).
2. **Hiện tượng "Tóm tắt hai lần" (Double Re-generation):** Khi tool `summarize_uploaded_document` đã tạo ra bản tóm tắt hoàn chỉnh, chỉ thị chung trong System Prompt của Agent (*"summarize the result clearly"*) khiến mô hình chính (nhất là `openai/gpt-oss-120b`) đọc lại toàn bộ kết quả và sinh lại một lần nữa, tiêu tốn thêm 20–25 giây và hàng ngàn tokens output không cần thiết.
3. **Độ trễ tích lũy từ mạng & Tracing:** Mỗi cuộc gọi LLM đều gửi telemetry HTTP lên LangSmith, việc thực hiện 6–7 lượt gọi LLM liên tiếp làm tích lũy độ trễ mạng và tăng nguy cơ chạm trần 8.000 TPM của mô hình 120B.

---

### 4.2. Kiến trúc giải pháp tối ưu 3 tầng (3-Tier Performance Architecture)

Hệ thống đã được tái cấu trúc toàn diện theo kiến trúc thích ứng (Adaptive Multi-strategy Pipeline):

```mermaid
flowchart TD
    Doc["Tài liệu người dùng tải lên (PDF/DOCX/TXT)"] --> Clean["validate_and_isolate_summarization_context<br/>(Lọc chunk sạch, cô lập 100% ngữ cảnh hội thoại)"]
    Clean --> Calc["Tính toán tổng token ước tính (total_tokens)"]
    
    Calc --> Decision{"total_tokens <= effective_chunk_budget?<br/>(Mặc định <= 16.650 tokens)"}
    
    Decision -->|Đúng (Tài liệu vừa & nhỏ: <= 15-20 trang)| SinglePass["Chiến lược Single-Pass (Adaptive Stuffing)<br/>• 1 API call duy nhất lên Groq LLM<br/>• Bảo toàn cấu trúc, số liệu, luận điểm cốt lõi<br/>• Thời gian hoàn thành: ~8 - 10 giây"]
    
    Decision -->|Sai (Tài liệu rất lớn: sách, báo cáo > 30 trang)| ParallelMap["Chiến lược Parallel Map-Reduce<br/>(Xử lý Đa luồng Song song)"]
    
    ParallelMap --> Workers["ThreadPoolExecutor (max_workers=4)<br/>Thực thi song song tất cả các nhóm Map cùng lúc"]
    Workers --> MapResults["Thu thập kết quả Map theo đúng thứ tự trang (sort by index)"]
    MapResults --> ReduceLoop["Vòng lặp Reduce song song đa tầng (Level 1, Level 2...)<br/>Đúc kết đệ quy cho đến khi còn 1 bản tóm tắt duy nhất"]
    
    SinglePass --> Result["Bản tóm tắt hoàn chỉnh (Full Document Summary)"]
    ReduceLoop --> Result
    
    Result --> AgentDirect["Agent System Prompt Direct Presentation<br/>Trình bày trực tiếp kết quả với lời dẫn ngắn gọn<br/>Không viết lại / re-summarize, tiết kiệm 20s & token 120B"]
```

#### Tầng 1: Cơ chế Tự thích ứng (Single-Pass Stuffing cho file ngắn)
- Tận dụng cửa sổ ngữ cảnh và ngân sách đầu vào `DEFAULT_INPUT_TOKEN_BUDGET = 4500` (được hiệu chuẩn an toàn theo ngưỡng 8.000 TPM của Groq Free Tier).
- Với các tài liệu vừa và nhỏ ($\le 4.500$ tokens $\approx 5-7$ trang): Toàn bộ tài liệu được đóng gói vào **1 nhóm Map duy nhất**. Hệ thống tóm tắt tài liệu trong **1 lần gọi API duy nhất**, loại bỏ hoàn toàn các vòng lặp Reduce trung gian.
- **Thời gian xử lý giảm ngoạn mục:** hoàn thành chỉ trong **~4 – 6 giây**.

#### Tầng 2: Xử lý Map-Reduce Đệ quy Kiểm soát Quota (Rate Limit Resilient Pipeline)
- Khi xử lý tài liệu lớn (vượt quá 4.500 tokens), hệ thống tự động kích hoạt pipeline Map-Reduce tuần tự có kiểm soát token:
  * **Pha Map:** Chia nhỏ tài liệu thành các nhóm an toàn ($< 3.500$ tokens/nhóm) để mỗi cuộc gọi kèm prompt overhead không vượt quá giới hạn 8.000 TPM.
  * **Pha Reduce:** Gom các bản tóm tắt trung gian và đúc kết đệ quy đa tầng (`level 1`, `level 2`...) cho đến khi thu được 1 bản tóm tắt hoàn chỉnh duy nhất.
  * **Truyền bá lỗi toàn vẹn (Exception Propagation):** Nếu bất kỳ bước nào gặp lỗi không thể phục hồi, ngoại lệ `RuntimeError` lập tức được ném ra để dừng tiến trình, tuyệt đối không trả về bản tóm tắt khuyết thiếu.

#### Tầng 3: Trả thẳng Kết quả tại Đồ thị LangGraph (`emit_summary_node`)
- Hệ thống áp dụng cơ chế **Graph-level Direct Return** thông qua điều kiện `route_after_tools`:
  * Khi `summarize_uploaded_document` hoàn thành thành công và trả về chuỗi bắt đầu bằng `Summary of `, graph rẽ nhánh sang node `emit_summary_node` thay vì quay về node `chatbot`.
  * Node `emit_summary_node` đóng gói kết quả trực tiếp thành `AIMessage` và kết thúc graph (`END`).
- **Triệt tiêu hoàn toàn độ trễ 20–25 giây** và hàng nghìn token TPM thừa thãi mà mô hình 120B từng phải tiêu tốn để chép lại bản tóm tắt.

---

### 4.3. Bảng so sánh hiệu năng trước và sau tối ưu

| Tiêu chí đánh giá | Phiên bản cũ (Legacy Map-Reduce) | Phiên bản mới (Adaptive & Resilient Pipeline) | Mức độ cải thiện |
| :--- | :--- | :--- | :--- |
| **Thời gian tóm tắt (File ngắn $\le 4.500$ tokens)** | ~45 – 60 giây (nhiều pass) | **~4 – 6 giây (1 pass duy nhất)** | **Nhanh hơn ~10 lần (~1000%)** |
| **Bảo vệ Hạn ngạch 8.000 TPM** | Dễ văng lỗi 429 do gửi chunk quá to | Tự động chunking $\le 4.500$ token & sleep retry | **Hoàn toàn tự phục hồi** |
| **Hiện tượng "Tóm tắt 2 lần"** | LLM 120B đọc lại và tóm tắt lần 2 | `emit_summary_node` trả thẳng kết quả | **Tiết kiệm 100% token output lượt 2** |
| **Dịch tiếp nối ở Turn 2** | Gọi lại Map-Reduce từ đầu (tốn thêm 2-4 phút) | Dịch trực tiếp từ History (~1.5s, ~400 token) | **Nhanh hơn 80 lần** |
| **Ngôn ngữ bản tóm tắt** | Luôn ép sang tiếng Việt hoặc cứng nhắc | `target_language="auto"` giữ nguyên ngôn ngữ gốc | **Chuẩn ngữ cảnh tài liệu** |

---

### 4.4. Xử lý Rate Limit Thông minh (8.000 TPM vs 200.000 TPD Resilience)

Trong môi trường Groq Free Tier, các mô hình lớn như `openai/gpt-oss-120b` áp dụng 2 ngưỡng giới hạn độc lập:

1. **Giới hạn 8.000 TPM (Tokens Per Minute) — Giới hạn tốc độ theo phút:**
   - **Bản chất:** Là giới hạn thông lượng tức thời (Throughput). Nếu gửi một tài liệu 15.000 token vào 1 prompt duy nhất, API sẽ từ chối ngay lập tức với lỗi `429 - tokens per minute (TPM) limit exceeded`.
   - **Giải pháp của hệ thống:**
     * Bắt buộc sử dụng Map-Reduce chia nhỏ tài liệu thành từng nhóm $\le 4.500$ tokens.
     * Hàm `_invoke` bắt lỗi 429, dùng biểu thức chính quy `_parse_wait_time` bóc tách thời gian cooldown chính xác do Groq trả về (ví dụ: `try again in 7.42s`).
     * Thực hiện `time.sleep(wait_seconds)` và thử lại tự động trong vòng lặp `while True` cho đến khi tác vụ hoàn thành ("chạy khi nào xong thì thôi").

2. **Giới hạn 200.000 TPD (Tokens Per Day) — Giới hạn tổng hạn ngạch theo ngày:**
   - **Bản chất:** Được tính toán theo **cửa sổ trượt 24 giờ (24-hour rolling window)**. Hạn mức sẽ không hồi phục toàn bộ cùng một lúc sau 24h, mà các token đã tiêu thụ sẽ được hoàn lại dần dần khi từng request tương ứng trôi qua mốc 24 giờ.
   - **Chính sách failover:** Khi model hiện tại hết quota ngày hoặc không khả dụng, `_invoke` thử lần lượt các model trong `SUMMARIZATION_FALLBACK_MODELS`. Nếu không model nào xử lý được, tác vụ được lưu ở trạng thái tạm dừng cùng checkpoint để tiếp tục sau.

---

### 4.5. Tóm tắt Đa ngôn ngữ & Dịch tức thì không gọi lại Tool (Zero-Reprocessing Translation)

Một điểm cải tiến vượt bậc trong trải nghiệm người dùng là xử lý đa ngôn ngữ thông minh:

1. **Bảo toàn Ngôn ngữ Gốc (`target_language="auto"`):**
   - Mặc định, công cụ `summarize_uploaded_document` hoạt động với `target_language="auto"`.
   - Tài liệu tiếng Anh (CV, bài báo, tài liệu kỹ thuật) sẽ được tóm tắt bằng tiếng Anh chuẩn xác, giữ nguyên thuật ngữ chuyên ngành.
   - Tài liệu tiếng Việt sẽ được tóm tắt bằng tiếng Việt tự nhiên, mạch lạc.

2. **Dịch tức thì từ Lịch sử (Turn-2 Zero-Reprocessing Translation):**
   - **Vấn đề thực tế:** Người dùng thường tải lên tài liệu tiếng Anh, nhận bản tóm tắt tiếng Anh, sau đó hỏi tiếp: *"Hãy tóm tắt bằng tiếng Việt"*, *"Dịch sang tiếng Việt giúp tôi"*, *"Bản tiếng Việt đâu?"*.
   - **Giải pháp tối ưu:**
     * Trong `agent.py`: `SYSTEM_PROMPT` quy định rõ: Nếu bản tóm tắt đã tồn tại trong lịch sử gần đây, **tuyệt đối KHÔNG gọi lại `summarize_uploaded_document`**. Thay vào đó, AI trực tiếp dịch và định dạng lại bản tóm tắt từ tin nhắn trước.
     * Trong `context_manager.py`: `is_isolated_document_task` kiểm tra nếu `has_recent_summary = True` và tin nhắn chứa các từ khóa dịch/chuyển ngữ (`tiếng việt`, `dịch`, `translate`, `english`...), hàm sẽ trả về `False` để **giữ nguyên toàn bộ nội dung tóm tắt vừa tạo trong context**.
     * **Kết quả:** AI hoàn thành câu trả lời chỉ trong **~1.5 giây** và tiêu tốn **~400 tokens**, thay vì mất 2-4 phút và tiêu tốn hơn 20.000 tokens nếu chạy lại toàn bộ pipeline Map-Reduce!

---

### 4.6. Trả thẳng Bản tóm tắt tại Đồ thị LangGraph (Bypass LLM Re-run via `emit_summary_node`)

Trong các kiến trúc Agentic thông thường, khi công cụ trả về kết quả qua `ToolMessage`, đồ thị mặc định quay lại node `chatbot` để mô hình lớn tổng hợp lời giải. Với một bản tóm tắt dài (800 – 1.200 tokens), việc mô hình 120B sinh lại văn bản này gây lãng phí nghiêm trọng.

Tit Chatbot giải quyết triệt để thông qua hàm định tuyến tùy biến:

```python
def route_after_tools(state: AgentState) -> str:
    # Nếu vừa chạy đúng 1 tool tóm tắt và thành công:
    if (
        len(recent) == 1
        and getattr(recent[0], "name", None) == "summarize_uploaded_document"
        and recent[0].content.startswith("Summary of ")
    ):
        return "emit_summary"
    return "chatbot"
```

- Node `emit_summary_node` nhận chuỗi kết quả và tạo ngay `AIMessage(content=...)`, sau đó chuyển thẳng tới `END`.
- Trình duyệt nhận token qua SSE mượt mà như một câu trả lời hoàn chỉnh.
- Lịch sử chat và MongoDB checkpoint vẫn lưu đầy đủ bản tóm tắt để phục vụ các câu hỏi tiếp theo.
- Bật/tắt bằng `SUMMARY_DIRECT_RETURN = True/False` trong [config.py](config.py).

---

## 5. Kiến trúc Quản lý Người dùng & Cô lập Dữ liệu (User Management & Data Isolation)

Nhằm đảm bảo an toàn, quyền riêng tư và khả năng mở rộng phục vụ nhiều người dùng đồng thời (Multi-tenancy), Tit Chatbot tích hợp hệ thống xác thực và cô lập dữ liệu 3 tầng chặt chẽ từ tầng cơ sở dữ liệu MongoDB, Vectorstore ChromaDB, Tầng API Gateway FastAPI đến Giao diện người dùng Web.

```mermaid
sequenceDiagram
    autonumber
    actor User as Người dùng Trình duyệt
    participant UI as Web Frontend (index.html)
    participant API as FastAPI Auth Middleware (app.py)
    participant DAL as MongoDB DAL (database.py)
    participant Chroma as Vectorstore (rag.py)

    User->>UI: Điền form Sign Up / Sign In
    UI->>API: POST /auth/signin hoặc /auth/signup
    API->>DAL: authenticate_user(identifier, password) [bcrypt verify]
    DAL-->>API: User Record (id, username, email)
    API->>DAL: create_session(user_id, expires_in_days=30)
    DAL-->>API: session_id (token_urlsafe 32 bytes)
    API-->>UI: Set-Cookie: session_id (HttpOnly, SameSite=Lax) + User JSON

    Note over UI, API: Các phiên làm việc tiếp theo tự động gửi kèm Cookie session_id

    User->>UI: Gửi câu hỏi / Tải file / Truy vấn lịch sử
    UI->>API: GET /conversations hoặc POST /chat/stream
    API->>DAL: get_session(session_id) -> user_id
    API->>DAL: list_conversations(user_id) [Lọc riêng biệt]
    API->>Chroma: search_rag(query, thread_id, user_id)
    Note over Chroma: Filter: {"$and": [{"thread_id": ...}, {"user_id": ...}]}
    Chroma-->>API: Chỉ trả về chunks thuộc về user_id
    API-->>UI: Stream SSE câu trả lời cô lập an toàn
```

### 5.1. Cơ chế Xác thực & Quản lý Phiên (Session-based Cookie Auth)
- **Mã hóa Mật khẩu an toàn (Password Hashing):** Sử dụng thuật toán tiêu chuẩn công nghiệp `bcrypt` với 12 salt rounds (`bcrypt.gensalt(12)`). Mật khẩu thô không bao giờ được lưu trữ vào cơ sở dữ liệu.
- **Quản lý Phiên (Session Management):**
  - Tạo mã phiên ngẫu nhiên an toàn bằng `secrets.token_urlsafe(32)`.
  - Phiên làm việc được lưu trong collection `sessions` của MongoDB và thiết lập **TTL Index tự động hết hạn sau 30 ngày** (`expireAfterSeconds: 0` trên trường `expires_at`).
  - Cookie `session_id` được gán cờ bảo mật `HttpOnly=True` (ngăn chặn tấn công XSS) và `SameSite="lax"`.
- **Hỗ trợ Chế độ Ẩn danh (Guest Mode fallback):**
  - Nếu người dùng chưa đăng nhập, hệ thống vẫn cho phép trò chuyện trải nghiệm mà không bị chặn.
  - Khi người dùng đăng ký hoặc đăng nhập tài khoản, toàn bộ phiên làm việc, lịch sử và tài liệu sẽ được gán và bảo vệ tuyệt đối theo `user_id` định danh.

---

### 5.2. Mô hình Cô lập Dữ liệu 3 Tầng & Ký ức Dài hạn Toàn diện (Cross-Chat Long-Term Memory)

| Tầng cô lập | Cơ chế hiện thực | Hành vi bảo vệ & Phạm vi hoạt động |
|---|---|---|
| **Tầng 1: Lịch sử Cuộc trò chuyện & Tin nhắn (Conversations & Chat History)** | Gán trường `user_id` vào document `conversations` và `chat_messages` trong MongoDB Atlas. Endpoint `/conversations` chỉ hiển thị danh sách chat của chính user. Endpoint `/history/{thread_id}` và `/conversations/{thread_id}` [DELETE] kiểm tra quyền sở hữu nghiêm ngặt. | Trả về `403 Forbidden: You do not have permission to access/delete this conversation` nếu truy cập trái phép. Người dùng A hoàn toàn không thể xem hoặc can thiệp hội thoại của người dùng B. |
| **Tầng 2: Tài liệu & Hình ảnh Upload (RAG Vectorstore & Image Catalog)** | `search_rag`, `get_document_chunks`, `list_text_uploads`, `list_uploaded_images` áp dụng scope cá nhân theo user/chat hoặc scope project đã xác thực. | File cá nhân của An không xuất hiện trong scope cá nhân của Bình, kể cả cùng thread. File project được chia sẻ theo quyền thành viên. |
| **Tầng 3: Ký ức Dài hạn Toàn diện (Cross-Chat Long-term Memory with User Isolation)** | Công cụ `remember_this` và `recall_memory` liên kết ký ức trực tiếp với `user_id` (nếu không có sẵn, tự động tra cứu chủ sở hữu cuộc trò chuyện từ `get_conversation(thread_id)`). Ký ức được lưu và tìm kiếm trên **toàn bộ các cuộc trò chuyện của User đó** (`{"user_id": str(user_id)}`). | **Nhớ xuyên suốt mọi cuộc trò chuyện:** Khi người dùng nói *"Nhớ rằng tôi tên là Sơn"* ở Chat 1, sang Chat 2 hỏi *"Tôi tên là gì?"*, AI vẫn nhớ và trả lời chính xác. Tuyệt đối cô lập giữa các user khác nhau. |

#### Chi tiết Cơ chế Ký ức Dài hạn Xuyên Cuộc trò chuyện (Cross-Chat Memory Mechanism)
- **Lưu trữ theo scope (`save_memory`):** Memory cá nhân được lưu trong `long_term_memory` kèm `user_id`; memory dùng chung trong Project lưu cùng collection nhưng lọc bằng `project_id` và có `created_by`. Hai scope dùng chung embedding, tìm kiếm semantic, version và xóa mềm, nhưng không đọc chéo nhau.
- **Tìm kiếm Linh hoạt & Xử lý Ngôn ngữ Tự nhiên (`search_memory`):**
  * **Truy vấn tổng quát (`generic query`):** Khi người dùng hỏi *"bạn nhớ gì về tôi"*, *"thông tin của tôi"*, *"tất cả"* hoặc để chuỗi rỗng `""`, hệ thống tự động trả về toàn bộ danh sách ký ức đã lưu của chính người dùng đó.
  * **Truy vấn cụ thể (`specific query`):** Khi người dùng hỏi *"tôi tên là gì?"*, *"tôi học trường nào?"*, thuật toán tự động loại bỏ các stop-words tiếng Việt/tiếng Anh (`là`, `gì`, `của`, `tôi`, `what`, `is`, `my`...) và dùng biểu thức chính quy `$regex` không phân biệt hoa thường (`$options: "i"`) để tìm kiếm chính xác các sự kiện tương ứng.
  * **Bảo vệ Đa người dùng:** Không bao giờ truy xuất hoặc để lộ ký ức của User A sang phiên chat của User B.

---

### 5.3. Sơ đồ Luồng Xác thực & Bảo mật (Mermaid Sequence)
Luồng xác thực và kiểm soát quyền truy cập trên từng Request được tóm tắt qua sơ đồ bên trên, đảm bảo kiểm tra danh tính thông suốt từ lúc nhận Cookie cho đến khi hoàn thành truy vấn cơ sở dữ liệu.

---

### 5.4. Tối ưu Lazy-Loading Embedding Vectorstore
Trong quá trình triển khai hệ thống xác thực và cô lập tài liệu, module `rag.py` trước đây import `torch` và `transformers` (thông qua `HuggingFaceEmbeddings` và `Chroma`) ngay tại top-level, gây ra độ trễ khởi động/import module lên tới **~25 - 30 giây**.

Hệ thống đã được tái cấu trúc theo mô hình **Lazy Singleton (PEP 562 `__getattr__`)**:
- Trì hoãn việc load mô hình nặng cho đến khi phát sinh tác vụ embedding đầu tiên thông qua `get_embeddings()` và `get_vectorstore()`.
- Tốc độ import module `rag.py` và khởi động ứng dụng giảm từ **30 giây xuống dưới 0.8 giây** (nhanh hơn **~35 lần**), giúp các request xác thực và tải trang web phản hồi tức thì.

---

## 6. Chi tiết các Module & Thành phần trong Codebase

### 6.1. Web Server & API Gateway (`app.py`)
- Khởi tạo FastAPI application, cấu hình Jinja2 templates (`templates/index.html`).
- Tạo các thư mục cần thiết: `uploads/`, `uploads/avatars/`, `data/`.
- Xác thực & Quản lý người dùng:
  - Middleware `get_current_user`: đọc cookie `tit_session`, Bearer Token hoặc Query Param và giải mã ra người dùng hiện tại (`user_id`).
  - Các API xác thực: `POST /auth/signup`, `POST /auth/signin`, `POST /auth/signout`, `GET /auth/me`.
  - Quản lý hồ sơ: `PUT /auth/profile` (cập nhật tên hiển thị, email, mật khẩu), `POST /auth/avatar` (upload ảnh đại diện).
- Quản lý các endpoint RESTful với cơ chế bảo vệ quyền sở hữu:
  - `POST /upload`: Lưu file đính kèm với `thread_id` và gán `user_id` vào RAG.
  - `GET /conversations`: Lọc danh sách hội thoại theo `user_id` hiện tại (có trường `is_pinned` để ghim lên đầu).
  - `PUT /conversations/{thread_id}/pin`: Ghim hoặc bỏ ghim cuộc trò chuyện quan trọng.
  - `GET /history/{thread_id}`: Trả về lịch sử tin nhắn; chặn 403 nếu truy cập trái phép.
  - `DELETE /conversations/{thread_id}`: Xóa cuộc trò chuyện; chặn 403 nếu không phải chủ sở hữu.
- Stream Server-Sent Events qua endpoint `/chat/stream`:
  - `should_stream_chunk`: Ngăn chặn rò rỉ metadata, tên node, ToolMessage hay tool_calls lên màn hình.
  - `extract_text_from_chunk`: Trích xuất chuỗi văn bản từ cấu trúc chuỗi hoặc danh sách text chunk của LangChain.
  - Tự động bắt lỗi Rate Limit 429 và thông báo thân thiện.
  - Tự động kích hoạt luồng sinh câu hỏi gợi ý sau khi stream câu trả lời xong (luôn dùng model nhẹ `openai/gpt-oss-20b`).

### 6.2. LangGraph Agent Orchestrator (`agent.py`)
- Quản lý danh sách đúng 3 mô hình cho phép: `openai/gpt-oss-20b` (mặc định), `openai/gpt-oss-120b`, và `qwen/qwen3.8-27b`.
- Hàm `normalize_model_name`: Chuẩn hóa và fallback về model mặc định (`openai/gpt-oss-20b`) nếu người dùng truyền model không hợp lệ hoặc nằm ngoài danh sách 3 model trên.
- Cấu trúc trạng thái mở rộng:
  ```python
  class AgentState(TypedDict, total=False):
      messages: Annotated[list[BaseMessage], add_messages]
      conversation_summary: str
  ```
- Node `chatbot_node`: Gọi `prepare_context_for_llm` trước khi gọi mô hình ChatGroq đã được gắn danh sách công cụ từ `tools.py` bằng `bind_tools`. Tích hợp `log_token_usage` cho cả câu trả lời và yêu cầu gọi công cụ.
- Cơ chế Định tuyến Sau Công cụ (`route_after_tools` & `emit_summary_node`):
  * Nếu vừa thực thi thành công tool tóm tắt tài liệu (`summarize_uploaded_document`), rẽ nhánh sang `emit_summary_node` để đóng gói `AIMessage` và kết thúc graph ngay (`END`), hoàn toàn bỏ qua lượt gọi LLM thứ 2.
- Cấu hình `MongoDBSaver`: Lưu checkpoint của graph vào database MongoDB Atlas (`tit_chatbot_checkpoints`), duy trì bộ nhớ đa phiên.
- Hệ thống Caching `_AGENT_CACHE`: Đảm bảo mỗi model chỉ biên dịch StateGraph một lần duy nhất.

### 6.3. Quản lý Ngữ cảnh & Token (`context_manager.py`)
- Cung cấp toàn bộ các hàm cốt lõi cho 4 bước tối ưu hóa ngữ cảnh và ngân sách token:
  * `group_messages_into_turns`, `summarize_old_messages`, `trim_conversation_history`, `_deduplicate_summary_lines`.
  * `prune_old_tool_results`: Giữ nguyên active turn, dọn sạch tool dumps của các lượt cũ.
  * `is_isolated_document_task`: Tách biệt ngữ cảnh tài liệu, tích hợp ngoại lệ giữ nguyên bản tóm tắt cũ khi người dùng yêu cầu dịch sang tiếng Việt.
  * `get_model_token_budget` & `enforce_token_budget`: Giới hạn ngân sách token động theo model (ngăn chặn triệt để 8.000 TPM limit của model 120B).
- Hệ thống Giám sát Token Thời gian thực: `extract_token_usage`, `log_token_usage`, `_SESSION_TOKEN_STATS`.

### 6.4. Hệ thống Công cụ Agent (`tools.py`)
- Quản lý biến ngữ cảnh `CURRENT_THREAD_ID` và `CURRENT_USER_ID` cùng các hàm setter.
- Danh sách 14 công cụ mặc định hỗ trợ Function Calling:
  1. `search_uploaded_documents`: Truy vấn RAG tài liệu trong scope của người dùng/project.
  2. `summarize_uploaded_document`: Tóm tắt trọn vẹn một tài liệu đã tải lên.
  3. `analyze_uploaded_image`: Phân tích ảnh tải lên bằng Vision model.
  4. `generate_image`: Tạo ảnh mới.
  5. `edit_uploaded_image`: Chỉnh sửa ảnh tải lên hoặc ảnh đã tạo.
  6. `remember_this`: Lưu thông tin vào bộ nhớ cá nhân dài hạn.
  7. `get_user_memories`: Truy xuất bộ nhớ cá nhân.
  8. `update_memory_entry`: Cập nhật bộ nhớ cá nhân theo ID và version.
  9. `forget_memory_entry`: Xóa mềm bộ nhớ cá nhân theo ID và version.
  10. `forget_project_fact`: Xóa mềm fact của project.
  11. `remember_project_fact`: Lưu fact dùng chung của project.
  12. `search_project_facts`: Truy xuất fact của project.
  13. `update_project_fact`: Cập nhật fact của project.
  14. `web_search`: Tìm kiếm web thời gian thực qua Tavily Search API.
- Plugins dùng connect/disconnect theo tài khoản trên mọi chat; có thể nối đồng thời Notion và Google Calendar. Notion hỗ trợ tìm/đọc và chuẩn bị ghi trang. Calendar hỗ trợ xem lịch trong khoảng ngày và chuẩn bị một sự kiện có nhắc lịch; ghi cần duyệt trong Plugins. Chi tiết code, OAuth, biến môi trường và kiểm tra: [Công cụ Agent](research/agent-tools.md), [Notion MCP](research/mcp_notion.md), [Google Calendar MCP](research/google-calendar-mcp.md).

Notion và Calendar dùng chung [MCP client](plugins/mcp_client.py) qua `mcp==2.4.0` và giao thức `2026-07-28`; SDK xử lý request và phản hồi JSON/SSE. [OAuth chung](services/integrations/plugin_auth.py) quản lý cấu hình, state/PKCE, begin/finish, token và disconnect; adapter giữ discovery/DCR của Notion hoặc tài khoản/scopes của Google. Disconnect hủy các yêu cầu đang chờ thuộc đúng kết nối vừa ngắt. Khi nâng cấp, chạy `python -m pip install -r requirements.txt` trong môi trường Tit trước khi khởi động lại ứng dụng. Token, dữ liệu và callback URL hiện có tiếp tục dùng được, không cần migration DB hoặc kết nối lại chỉ vì refactor.

### 6.5. Xử lý Tài liệu, OCR & Vector Store (`rag.py`)
- Khởi tạo BGE-M3 chạy trên CPU theo cơ chế lazy singleton, ưu tiên cache local; mỗi vector có 1.024 chiều và đầu vào được kiểm tra bằng tokenizer thật.
- Quản lý ChromaDB vectorstore tại thư mục `chroma_db_hf`.
- Đọc tài liệu:
  - `_read_pdf`: Trích xuất text từng trang; tự động kích hoạt PyMuPDF + Tesseract OCR khi số ký tự $< 40$ (hỗ trợ song ngữ `vie+eng` ở độ phân giải 300 DPI).
  - `_read_docx`: Giữ nhãn cột cạnh giá trị bảng, dùng `docx2txt` cho nội dung chữ; file không bảng giữ reader cũ. Xem [reader DOCX](research/docx-table-extraction.md).
  - `_read_text`: Đọc file UTF-8 (`.txt`, `.md`, `.py`, `.csv`).
- Chunking: `RecursiveCharacterTextSplitter` với `chunk_size=900`, `chunk_overlap=150` ký tự, giữ trang và vị trí bắt đầu để đọc lại đúng thứ tự.
- Upload tự gọi nguyên `summarize_documents()` cùng prompt, map-reduce, checkpoint và cache đang dùng cho tool tóm tắt. Hết quota thì giữ file/tiến độ; yêu cầu tóm tắt lại sẽ làm tiếp phần thiếu. Chỉ dùng summary hoàn tất để tìm kiếm.
- Truy xuất hai tầng bằng cosine threshold: mặc định `0.45` cho tóm tắt và `0.50` cho chunk; lấy mọi chunk đạt ngưỡng, không dùng top-k cố định. RAG và memory MongoDB dùng chung loader BGE-M3 1.024 chiều, cache trên ổ đĩa và một model trong RAM cho mỗi process. Chi tiết: [BGE-M3 dùng chung](research/shared-embedding-model.md).
- Các hàm tra cứu theo scope: `search_rag`, `get_document_chunks`, `list_text_uploads`, `list_uploaded_images`.
- `rag.py` giữ luồng upload, quản lý, retrieve và chuẩn bị context; `rag_helpers.py` chứa reader, chia chunk, phân trang Chroma, cosine và xử lý nhãn nguồn; `rag_embeddings.py` load model dùng chung. `search_rag()` vẫn chứa trọn luồng lọc summary/chunk và fallback; các helper được import trực tiếp.

[Luồng triển khai, schema metadata, cấu hình, phân quyền và kiểm tra RAG hai tầng](research/document-summary-rag.md).

### 6.6. Tóm tắt đệ quy thích ứng & đa luồng (`summarization.py`)

Pipeline đọc các chunk đã được kiểm tra quyền. File vừa một lần gọi dùng `single`. File dài chạy map với số worker giới hạn, ghi MongoDB sau từng nhóm và reduce theo thứ tự. Nếu hết quota, lượt tiếp tục dùng lại các checkpoint của job. [Sơ đồ xử lý, schema MongoDB và ví dụ code](research/map_reduce.md)

Map ưu tiên ranh giới điều khoản/heading, giữ điều kiện cùng nội dung và nhãn nguồn. Output gửi mức tối đa theo model trong `config.py`, không chia budget output theo stage; vẫn nhận nguyên text, không kiểm tra `length` hay tự viết tiếp. [Ngân sách và kiểm chứng](research/summary-token-budget.md)

### 6.7. Thị giác máy tính (`image_analysis.py`)
- Giới hạn kích thước ảnh: $\le 14\text{ MB}$.
- Hỗ trợ các định dạng: `.jpg`, `.jpeg`, `.png`, `.webp`.
- Hàm `analyze_image`:
  - Kiểm soát token câu hỏi trực quan: $\le 350$ token.
  - Đóng gói ảnh thành chuỗi Base64 Data URL.
  - Gọi ChatGroq Vision model (`qwen/qwen3.8-27b`) với `max_tokens=800` (hiệu chuẩn theo hạn mức 8.000 TPM của Qwen).
  - Ghi nhận token sử dụng qua `log_token_usage`.

### 6.8. Sinh gợi ý prompt tiếp nối (`followups.py`)
- Hàm `generate_followup_questions`:
  - Lọc code blocks và dữ liệu thừa bằng `_clean_content_for_followup`.
  - Giới hạn token đầu vào nghiêm ngặt (user $\le 150$, assistant $\le 250$) và `max_tokens=128`.
  - System prompt định hướng tạo **User Prompt** (câu lệnh / yêu cầu từ góc nhìn người dùng gửi tới AI), tuyệt đối loại bỏ các đại từ và câu hỏi từ phía trợ lý.
  - Hàm `_clean_prompt_suggestion`: Bộ lọc hậu xử lý Regex tự động chuyển đổi mọi câu hỏi kiểu trợ lý còn sót thành câu lệnh hành động trực tiếp của người dùng.
  - Ghi log token tiêu thụ qua `log_token_usage`.
- Hàm `fallback_followup_questions`: Thuật toán sinh gợi ý prompt người dùng cục bộ hỗ trợ tiếng Việt và tiếng Anh khi model offline.
- Hàm `fallback_followup_questions`: Thuật toán sinh gợi ý prompt người dùng cục bộ hỗ trợ tiếng Việt và tiếng Anh khi model offline.

### 6.9. Cơ sở dữ liệu MongoDB DAL (`database.py` & `mongo_client.py`)
- Singleton Client trong `mongo_client.py` sử dụng chứng chỉ an toàn `certifi` và Google DNS (`8.8.8.8`) cho truy vấn SRV.
- Tạo index tự động:
  - `users`: index duy nhất trên `username` và `email`.
  - `sessions`: index duy nhất trên `session_id` và TTL index tự động hủy trên `expires_at`.
  - `conversations`: index duy nhất trên `thread_id`, index trên `user_id`, index giảm dần trên `updated_at`.
  - `chat_messages`: index kép trên `thread_id` và `created_at`, index trên `user_id`.
  - `long_term_memory`: compound index theo `user_id` hoặc `project_id`, `is_deleted`, `created_at`; index `thread_id` và Text Index trên trường `memory`.
- Các hàm DAL người dùng & phiên: `create_user`, `authenticate_user`, `get_user_by_id`, `get_user_by_username`, `update_user_profile`, `create_session`, `get_session`, `delete_session`.
- Các hàm nghiệp vụ trò chuyện hỗ trợ `user_id`: `create_or_update_conversation`, `list_conversations`, `toggle_pin_conversation`, `save_chat_message`, `get_chat_history`, `save_memory`, `search_memory`, `delete_conversation`.

### 6.10. Giao diện người dùng Web (`templates/index.html`)

HTML nằm trong `templates/`; stylesheet và logic giao diện được tách sang `static/css/chat.css` và `static/js/chat.js`. Trang admin sử dụng `static/css/admin.css` và `static/js/admin.js` theo cùng cách tổ chức.

- Giao diện hiện đại tông màu tối (Dark Theme), tương thích mọi kích thước màn hình và thiết bị di động.
- Tích hợp Marked.js phân tích cú pháp Markdown và Highlight.js tô màu cú pháp code.
- Các tính năng vượt trội:
  - **Quản lý Hồ sơ Người dùng (Profile Modal):** Cập nhật họ tên, email, đổi mật khẩu và xem thông tin cá nhân.
  - **Upload Avatar:** Tải lên ảnh đại diện cá nhân, lưu trữ và hiển thị trực tiếp trên giao diện.
  - **Ghim Cuộc trò chuyện (Pinning Chats):** Ghim các cuộc hội thoại quan trọng lên vị trí đầu sidebar (`togglePinConversation`).
  - **Tìm kiếm Cuộc trò chuyện (Chat Search):** Thanh tìm kiếm thời gian thực lọc nhanh các cuộc trò chuyện theo tiêu đề.
  - **Phân nhóm Thời gian:** Tự động chia danh sách chat thành: "Đã ghim", "Hôm nay", "7 ngày qua", và "Cũ hơn".
  - **Xuất Lịch sử Trò chuyện (Export Chats):** Tải về cuộc trò chuyện dưới dạng file Markdown (`.md`) hoặc JSON (`.json`).
  - **Bộ chọn Mô hình Tinh gọn (Model Selector):** Cung cấp danh sách đúng 3 mô hình tối ưu nhất trên Groq: GPT-OSS 20B (mặc định), Qwen 3.8 27B (Vision/Chat), và GPT-OSS 120B (Lập luận sâu).
  - **Voice Input:** Nhập liệu bằng giọng nói (Speech-to-Text / Voice Dictation qua Web Speech API).
  - **File Attachment:** Kéo-thả hoặc đính kèm tài liệu đa định dạng và hình ảnh.
  - **Tool Progress:** Hiển thị thanh tiến trình trực quan khi AI gọi công cụ (`addToolProgress`).
  - **Follow-up Pills:** Hiển thị danh sách 2 câu hỏi gợi ý dưới dạng clickable pills.

---

## 7. Bảng công nghệ & Thư viện sử dụng

| Tên thư viện | Phiên bản | Mục đích sử dụng |
|---|---|---|
| `fastapi` | 0.136.3 | Framework xây dựng RESTful API tốc độ cao |
| `uvicorn` | 0.48.0 | ASGI web server chạy ứng dụng FastAPI |
| `bcrypt` | >= 4.0.0 | Băm mật khẩu an toàn chuẩn công nghiệp với salt 12 rounds |
| `jinja2` | 3.1.6 | Template engine render trang HTML |
| `python-multipart` | 0.0.29 | Xử lý dữ liệu form và file upload |
| `python-dotenv` | 1.2.2 | Quản lý biến môi trường từ file `.env` |
| `langchain` | 1.3.2 | Framework xây dựng ứng dụng LLM |
| `langchain-core` | >= 1.7.0 | Định nghĩa Messages, Tools, Runnable |
| `langgraph` | 1.2.2 | Điều phối workflow dạng đồ thị trạng thái Agentic |
| `langchain-groq` | Mới nhất | Tích hợp các mô hình suy luận tốc độ cao của Groq |
| `langgraph-checkpoint-mongodb` | >= 0.5.1 | Lưu trữ trạng thái phiên chat vào MongoDB |
| `pymongo` | >= 4.18.2 | Trình điều khiển kết nối MongoDB chính thức |
| `langchain-chroma` | 1.1.0 | Vectorstore lưu trữ và tìm kiếm vector tương đồng |
| `chromadb` | 1.5.9 | Cơ sở dữ liệu vector mã nguồn mở |
| `langchain-huggingface` | Mới nhất | Mô hình Sentence Transformers embeddings local |
| `pypdf` | 6.12.2 | Trích xuất văn bản từ tài liệu PDF |
| `pymupdf` | >= 1.24 | Mở PDF và xử lý OCR nâng cao |
| `docx2txt` | 0.9 | Trích xuất văn bản từ tài liệu Microsoft Word (.docx) |
| `langchain-tavily` | 0.2.18 | Công cụ tìm kiếm web thời gian thực qua Tavily API |
| `certifi` | Mới nhất | Cung cấp chứng chỉ SSL/TLS CA chuẩn |

---

## 8. Project structure

```text
Tit-Chatbot/
├── app.py
├── agent.py
├── tools.py
├── prompts/
│   ├── agent.py
│   ├── followups.py
│   └── summarization.py
├── services/
│   ├── __init__.py
│   ├── accounts/
│   │   ├── authentication.py
│   │   └── personalization_memory.py
│   ├── chat/
│   │   ├── context_manager.py
│   │   ├── followups.py
│   │   └── project_context.py
│   ├── documents/
│   │   ├── rag.py
│   │   ├── rag_helpers.py
│   │   ├── summarization.py
│   │   ├── summary_jobs.py
│   │   ├── summary_model.py
│   │   └── summary_planning.py
│   ├── images/
│   │   ├── image_analysis.py
│   │   └── image_generation.py
│   ├── integrations/
│   │   ├── gg_calendar_auth.py
│   │   ├── notion_auth.py
│   │   └── plugin_actions.py
│   ├── notifications/
│   │   ├── email_service.py
│   │   ├── project_events.py
│   │   └── realtime.py
│   ├── llm/
│   │   ├── rag_embeddings.py
│   │   ├── token_limit_handler.py
│   │   └── prompt_context.py
│   └── localization/
│       ├── i18n.py
│       └── language.py
├── storage/
│   ├── database.py
│   └── mongo_client.py
├── utils/
│   ├── token_utils.py
│   └── usage_logging.py
├── evaluation/
├── tests/
├── templates/
├── uploads/
└── requirements.txt
```
## 9. Các API Endpoints

### 9.1. Xác thực & Quản lý Hồ sơ Người dùng
- **`POST /auth/signup`**:
  - **Body JSON:** `{"username": "...", "email": "...", "password": "...", "full_name": "..."}`
  - **Phản hồi:** Trả về thông tin User đã tạo, đồng thời set Cookie `tit_session` (`HttpOnly`, `SameSite=Lax`, thời hạn 7 ngày).
- **`POST /auth/signin`**:
  - **Body JSON:** `{"identifier": "...", "password": "..."}`
  - **Phản hồi:** Xác thực qua `bcrypt`, tạo phiên mới và set Cookie `tit_session`.
- **`POST /auth/signout`**:
  - Hủy phiên làm việc trong database MongoDB và xóa Cookie `tit_session` trên trình duyệt.
- **`GET /auth/me`**:
  - Trả về thông tin hồ sơ của người dùng hiện tại đang đăng nhập. Nếu là khách (guest), trả về `401 Unauthorized`.
- **`PUT /auth/profile`**:
  - **Body JSON:** `{"full_name": "...", "email": "...", "current_password": "...", "new_password": "..."}`
  - **Chức năng:** Cập nhật thông tin cá nhân, kiểm tra mật khẩu hiện tại trước khi đổi mật khẩu mới.
- **`POST /auth/avatar`**:
  - **Form Data:** `avatar` (File ảnh `.jpg`, `.jpeg`, `.png`, `.webp`, dung lượng $\le 5\text{MB}$).
  - **Chức năng:** Lưu ảnh vào `uploads/avatars/`, cập nhật đường dẫn `avatar_url` cho user.

### 9.2. Giao diện & Lịch sử Hội thoại (User-Isolated)
- **`GET /`**: Trả về giao diện web chính (`index.html`).
- **`GET /conversations`**: Lấy danh sách các cuộc trò chuyện thuộc về người dùng hiện tại (kèm cờ `is_pinned` và phân nhóm thời gian).
- **`PUT /conversations/{thread_id}/pin`**:
  - **Chức năng:** Ghim hoặc bỏ ghim cuộc trò chuyện quan trọng lên vị trí ưu tiên đầu sidebar.
- **`GET /history/{thread_id}`**: Lấy toàn bộ lịch sử tin nhắn đã lưu của một cuộc trò chuyện cụ thể. Trả về `403 Forbidden` nếu người dùng không sở hữu cuộc trò chuyện này.
- **`DELETE /conversations/{thread_id}`**: Xóa cuộc trò chuyện và toàn bộ tin nhắn liên quan. Trả về `403 Forbidden` nếu người dùng không có quyền xóa.

### 9.3. Tải lên tài liệu & Hình ảnh (User-Isolated)
- **`POST /upload`**:
  - **Nhiều tệp trong một lượt:** Chọn đồng thời nhiều ảnh/tài liệu, bỏ riêng từng tệp trước khi gửi. Frontend upload lần lượt bằng các request riêng và gửi một câu hỏi chung sau khi tất cả completed; lỗi/partial dừng lượt, giữ câu hỏi và các tệp đã hoàn tất. Xem [luồng và giới hạn nhiều tệp đính kèm](research/multi-file-attachments.md).
  - **Form Data:** `file` (File), `thread_id` (str).
  - **Xử lý:** Kiểm tra định dạng (PDF, DOCX, TXT, MD, PY, CSV, JPG, PNG, WEBP). Lưu file vào `uploads/`. Tự động gắn nhãn `user_id` vào metadata của vectorstore và bộ nhớ ảnh.
  - Frontend nhận tiến trình SSE qua `Accept: text/event-stream`. Worker gửi mốc qua Redis Streams, API phát SSE và kết quả cuối. File đã completed trả JSON kết quả cũ. Client dùng JSON có thể nhận `202` khi còn chờ. Xem [luồng Celery, tiến trình, cấu hình, schema Mongo và migration](research/celery-upload.md).

### 9.4. Trò chuyện thời gian thực (SSE Stream)
- **`POST /chat/stream`**:
  - **Body JSON:**
    ```json
    {
      "message": "Nội dung câu hỏi của người dùng",
      "thread_id": "session-id-123",
      "model": "openai/gpt-oss-20b"
    }
    ```
  - **Kiểm soát bảo mật:** Xác thực quyền truy cập đối với `thread_id` (trả về 403 nếu cuộc trò chuyện thuộc về user khác).
  - **Phản hồi:** Server-Sent Events (`text/event-stream`):
    - `data: {"token": "Xin chào"}`
    - `data: {"suggestions_pending": true}`
    - `data: {"suggestions": ["Gợi ý 1?", "Gợi ý 2?"]}`
    - `data: {"done": true}`
  - **Tự động Phục hồi:** Khi gặp lỗi Rate Limit 429 trên mô hình 120B, hệ thống gửi thông báo lỗi thân thiện mà không làm sập luồng SSE.

---

## 10. Hướng dẫn cài đặt và khởi chạy

### 10.1. Cài đặt môi trường Python
Khuyến nghị tạo môi trường ảo Python 3.12+:
```bash
# Tạo virtual environment
python -m venv venv

# Kích hoạt trên Windows:
venv\Scripts\activate

# Hoặc kích hoạt trên Linux/macOS:
source venv/bin/activate
```

### 10.2. Cài đặt các thư viện phụ thuộc
```bash
pip install -r requirements.txt
```

### Bản dịch giao diện

Giao diện mặc định dùng tiếng Việt. Bộ chọn ngôn ngữ trên trang chat và admin lưu lựa chọn vào cookie. Tùy chọn **Theo trình duyệt** dùng thứ tự ưu tiên trong `Accept-Language`. Ngôn ngữ phản hồi AI và tóm tắt tài liệu được quyết định theo luồng xử lý nội dung.

Các câu giao diện viết bằng tiếng Anh và đánh dấu bằng `gettext()` trong Python, Jinja và JS. Khi thay đổi các câu đó, cập nhật danh mục tiếng Việt bằng Babel:

```bash
pybabel extract -F babel.cfg -k translate -o locales/messages.pot .
pybabel update -i locales/messages.pot -d locales -l vi
```

Điền các mục mới trong `locales/vi/LC_MESSAGES/messages.po` và giữ nguyên tên tham số như `%(name)s`. Giữ các dòng tham chiếu `#:` do Babel tạo để backend biết câu nào cần gửi cho JavaScript. Ứng dụng biên dịch danh mục trong bộ nhớ và lưu theo locale, nên khởi động lại server sau khi sửa file `.po`.

### 10.3. Cài đặt Tesseract OCR (Tùy chọn, dùng cho PDF scan)
- **Windows:** Tải bộ cài từ [UB Mannheim Tesseract](https://github.com/UB-Mannheim/tesseract/wiki). Đảm bảo tích chọn gói ngôn ngữ **Vietnamese** và **English**. Thêm thư mục cài đặt vào `PATH`.
- **Linux:**
  ```bash
  sudo apt-get update
  sudo apt-get install tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng
  ```

### 10.4. Khởi chạy Server
```bash
python app.py
```
Ứng dụng sẽ hoạt động tại địa chỉ: `http://localhost:8080`.

---

## 11. Cấu hình biến môi trường (`.env`)

Tạo file `.env` tại thư mục gốc với các thông số cấu hình:

```dotenv
# ===========================================================================
# LLM Providers & Models (Groq API)
# ===========================================================================
GROQ_API_KEY=gsk_your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-20b
GROQ_VISION_MODEL=qwen/qwen3.8-27b
# Used when no chat model is available to the summarization tool
SUMMARIZATION_MODEL=openai/gpt-oss-120b
# Comma-separated backup models used when the active summarization model fails
SUMMARIZATION_FALLBACK_MODELS=qwen/qwen3.8-27b,openai/gpt-oss-20b

# ===========================================================================
# Web Search Tool (Tavily Search API)
# ===========================================================================
TAVILY_API_KEY=tvly-your_tavily_api_key_here

# ===========================================================================
# MongoDB Database (Atlas hoặc Local)
# ===========================================================================
MONGODB_URI=mongodb+srv://<username>:<password>@cluster0.mongodb.net/?retryWrites=true&w=majority
MONGODB_DB_NAME=tit_chatbot
MONGODB_CHECKPOINT_DB=tit_chatbot_checkpoints

# Email OTP (SMTP; port 587 uses STARTTLS, port 465 uses implicit SSL)
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_EMAIL=your_email@example.com
SMTP_PASSWORD=your_smtp_password
# Optional; defaults to SMTP_EMAIL
# SMTP_FROM=no-reply@example.com
# Set true when using SMTP port 465
SMTP_USE_SSL=false

# ===========================================================================
# Context Optimization & Token Budgeting (context_manager.py)
# ===========================================================================
# Số lượt chat được cấu hình trong config.py: DEFAULT_HISTORY_TURNS = 10

# Ngân sách token tối đa cho mỗi lượt gọi LLM (hiệu chuẩn an toàn cho ngưỡng 8.000 TPM)
MAX_CONTEXT_TOKENS=2800

# Token dự kiến dành riêng cho LLM sinh câu trả lời (mặc định: 800 tokens)
EXPECTED_OUTPUT_TOKENS=800

# Ngưỡng token tối đa cho kết quả công cụ active (mặc định: 1000 tokens)
MAX_TOOL_RESULT_TOKENS=1000

# ===========================================================================
# Tóm tắt tài liệu Thích ứng & Đa luồng (summarization.py & agent.py)
# ===========================================================================
# Ngân sách đầu vào ước lượng mỗi lần gọi tóm tắt (không gồm output, không bảo đảm TPM)
SUMMARIZATION_MAX_INPUT_TOKENS=7500
SUMMARIZATION_REDUCE_INPUT_TOKENS=7500

# Cấu hình trong config.py: SUMMARY_DIRECT_RETURN = True,
# SUMMARY_WORKERS = 1, SUMMARY_STAGGER_SECONDS = 0.3
# Single/map/reduce/final: max_completion_tokens theo SUMMARY_MODEL_MAX_COMPLETION_TOKENS.
# GPT-OSS 20B/120B: 65536; Qwen 3.8 27B: 16384. Safety margin đầu vào: 512.
# Nhận text API trả về; không kiểm tra length, không tự viết tiếp theo finish_reason.
# RAG_EVIDENCE_OUTPUT_TOKENS = 1024 chỉ dành cho trích bằng chứng hỏi đáp RAG.

# ===========================================================================
# Cấu hình OCR PDF Scan (rag.py)
# ===========================================================================
PDF_OCR_LANGUAGES=vie+eng
PDF_OCR_DPI=300
PDF_OCR_TRIGGER_CHARS=40
# TESSDATA_PREFIX=C:\Program Files\Tesseract-OCR\tessdata
```

---

## 12. Automated tests

Upload tài liệu dùng [job và checkpoint trong luồng Celery](research/celery-upload.md) để dùng lại ID và kết quả khi người dùng gửi lại file.

Run the focused regression suite with:

```bash
python -B -m unittest discover -s tests -v
```

The suite covers context pruning, LangGraph summary routing, SSE, upload idempotency, file/image resolution, conversation ownership, projects, localization and token limits.

## 13. Từ điển thuật ngữ

| Thuật ngữ | Định nghĩa trong dự án |
|---|---|
| **Multi-tenancy / User Isolation** | Cơ chế phân vùng dữ liệu nghiêm ngặt giữa các tài khoản: đảm bảo người dùng chỉ xem, sửa, xóa các cuộc hội thoại, tài liệu RAG, hình ảnh và ký ức dài hạn thuộc quyền sở hữu của chính họ. |
| **Session Cookie** | Cookie nhận diện phiên làm việc (`session_id`) lưu trên trình duyệt với cờ `HttpOnly` và `SameSite=Lax`, tự động gia hạn và hết hạn qua TTL Index của cơ sở dữ liệu MongoDB. |
| **Bcrypt Hashing** | Giải thuật băm mật khẩu bảo mật một chiều kết hợp muối ngẫu nhiên (salt 12 rounds), chống lại các cuộc tấn công vét cạn (brute-force) và bảng cầu vồng (rainbow tables). |
| **Turn (Lượt hội thoại)** | Một lượt trao đổi hoàn chỉnh gồm 1 câu hỏi từ người dùng (`HumanMessage`) và chuỗi phản hồi tương ứng của trợ lý (có thể gồm các bước gọi công cụ và câu trả lời kết luận). |
| **Active Turn** | Lượt hội thoại đang diễn ra: công cụ vừa thực thi xong và Agent đang chuẩn bị tổng hợp câu trả lời cho người dùng. Kết quả công cụ của lượt này luôn được giữ nguyên. |
| **Completed Turn** | Lượt hội thoại trong quá khứ đã có câu trả lời hoàn tất. Các kết quả công cụ thô (như JSON search hay RAG chunk) sẽ bị loại bỏ khỏi context của các lượt tiếp theo. |
| **Token Budget** | Ngân sách token tối đa cho phép cho một request, giúp đảm bảo không bao giờ vượt quá context window hay rate limits (TPM) của nhà cung cấp LLM. |
| **Adaptive Stuffing** | Kỹ thuật tự động nhận diện dung lượng tài liệu để quyết định gom toàn bộ vào một lượt gọi LLM duy nhất nếu nằm trong ngưỡng ngân sách an toàn, tránh overhead của Map-Reduce. |
| **Map-Reduce Đa luồng** | Chiến lược chia để trị xử lý tài liệu siêu dài: chia nhỏ thành các nhóm để tóm tắt song song qua các worker threads (Map), sau đó gộp dần các bản tóm tắt trung gian lại (Reduce) cho đến khi ra kết quả tổng thể. |
| **RAG** | Retrieval-Augmented Generation: kỹ thuật truy xuất các đoạn văn bản có độ tương đồng ngữ nghĩa cao nhất từ kho vector để hỗ trợ mô hình trả lời chính xác, tránh hiện tượng ảo giác (hallucination). |
| **SSE** | Server-Sent Events: giao thức truyền thông một chiều từ server về client qua HTTP, giúp đẩy từng token câu trả lời về giao diện người dùng theo thời gian thực. |
| **Checkpointer** | Cơ chế lưu trữ trạng thái của LangGraph vào cơ sở dữ liệu (MongoDB), cho phép tạm dừng, khôi phục và tiếp tục phiên làm việc của Agent một cách bền vững. |
