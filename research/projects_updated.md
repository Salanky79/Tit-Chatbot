## 1. Bản đồ File Toàn hệ thống

| Tầng | File Path | Vai trò chính trong luồng Projects |
| :--- | :--- | :--- |
| **App Entry** | [`app.py`](../app.py#L136) | Mount routers `projects`, `conversations`, `chat`, `documents` và khởi tạo Mongo indexes. |
| **Storage Core** | [`storage/projects.py`](../storage/projects.py) | CRUD Project, RBAC (`get_membership`, `can_edit_project`), cascade `delete_project`, mời/duyệt token SHA-256, `project_event_audience`, `project_files`, `project_memory`. |
| **Storage Indexes** | [`storage/mongo_client.py`](../storage/mongo_client.py#L148-L189) | Định nghĩa toàn bộ indexes cho `projects`, `project_members`, `project_files`, `conversations`, `chat_messages`, `long_term_memory`. |
| **Storage Chat** | [`storage/conversations.py`](../storage/conversations.py#L29-L655) | Phân tách chat cá nhân/Project, giữ `user_id` là creator gốc + `last_actor_id`, gán `sender_id`, `assign_conversation_to_project`, `search_user_conversations`. |
| **Storage Memory** | [`storage/memories.py`](../storage/memories.py#L47-L373) | `_memory_scope_filter` tách biệt `project_id` vs `user_id`; `clear_user_memories` bảo toàn memory của Project. |
| **Storage Users** | [`storage/users.py`](../storage/users.py#L260-L304) | Xóa tài khoản chỉ xóa hội thoại cá nhân, giữ lại hội thoại user đã tạo trong Project của người khác. |
| **API Projects** | [`api/projects.py`](../api/projects.py) | 18 REST endpoints quản lý Project, lời mời, thành viên và files dùng chung. |
| **API Chat** | [`api/chat.py`](../api/chat.py#L247-L529) | Validate membership, chặn temporary chat trong Project, dựng `project_context`, bind `ContextVar` vào `stream_ctx`. |
| **API Conversations** | [`api/conversations.py`](../api/conversations.py#L49-L315) | Kiểm tra quyền quản lý hội thoại (`_can_manage_project_conversation`), resolve `sender_name` khi tải lịch sử, chuyển chat vào Project, tìm kiếm liên Project. |
| **API Documents** | [`api/documents.py`](../api/documents.py#L57-L170) | Kiểm tra quyền `owner`/`editor` khi upload vào Project, đánh index vector theo `project_id` và ghi `project_files`. |
| **Service Project events** | [`services/project_events.py`](../services/project_events.py) | Phát event sau thay đổi Project; Socket.IO runtime tại [services/realtime.py](../services/realtime.py). |
| **Service Context** | [`services/project_context.py`](../services/project_context.py#L1-L79) | Tổng hợp ngữ cảnh tối đa 9,000 ký tự từ các thread cùng Project và top 5 Project Memories. |
| **Service RAG** | [`services/rag.py`](../services/rag.py#L263-L897) | Filter RAG/Image theo `project_id` và `current_chat_only`, xóa file Project, migrate chunks từ chat cá nhân sang Project. |
| **Service Email** | [`services/email_service.py`](../services/email_service.py#L67-L121) | Gửi email HTML + text lời mời Project qua SMTP với link `#project-invite=...`. |
| **Service Summary** | [`services/summary_jobs.py`](../services/summary_jobs.py#L54) | Lưu `project_id` vào context của các tác vụ tóm tắt tài liệu dài (`summary_jobs`). |
| **Agent & Tools** | [`agent.py`](../agent.py#L200-L285) | Inject `[Instructions for this project]` + `[Relevant context from this project only]`, tắt Personalization cá nhân. |
| **Agent Context & Tools** | [`agent_tools/context.py`](../agent_tools/context.py#L1-L113)<br>[`agent_tools/project_memory.py`](../agent_tools/project_memory.py#L1-L155)<br>[`agent_tools/memory.py`](../agent_tools/memory.py#L33-L34)<br>[`agent_tools/documents.py`](../agent_tools/documents.py#L55-L239) | Truyền `ContextVar` xuống tools; cung cấp `remember_project_fact`, `search_project_facts`, `update_project_fact`, `forget_project_fact`; khóa/mở personal memory theo `memory_mode`. |
| **Frontend UI** | [`templates/index.html`](../templates/index.html) | Sidebar Project, Workspace bar, Files panel, Socket.IO client, chuông Thông báo, Invitation modal, Members modal, Add-to-Project modal. |

---

## 2. Thiết kế Dữ liệu (MongoDB, ChromaDB & Local Disk)

### 2.1. Sơ đồ Quan hệ Thực thể (MongoDB ER Diagram)

```mermaid
erDiagram
    USERS ||--o{ PROJECTS : "owns (owner_id)"
    USERS ||--o{ PROJECT_MEMBERS : "has membership (user_id)"
    USERS ||--o{ PROJECT_MEMBERS : "invites (invited_by)"
    PROJECTS ||--o{ PROJECT_MEMBERS : "contains (project_id)"
    PROJECTS ||--o{ CONVERSATIONS : "groups (project_id)"
    PROJECTS ||--o{ CHAT_MESSAGES : "scopes (project_id)"
    PROJECTS ||--o{ PROJECT_FILES : "shares (project_id)"
    PROJECTS ||--o{ LONG_TERM_MEMORY : "stores facts (project_id)"
    CONVERSATIONS ||--o{ CHAT_MESSAGES : "has (thread_id)"
    CONVERSATIONS ||--o{ SUMMARY_JOBS : "runs (thread_id)"
    SUMMARY_JOBS ||--o{ SUMMARY_JOB_CHECKPOINTS : "checkpoints (job_id)"

    PROJECTS {
        ObjectId _id PK
        ObjectId owner_id FK
        string name "max 100 chars"
        string description "max 500 chars"
        string instructions "max 8000 chars"
        string memory_mode "project_only | project_and_personal | current_chat_only"
        datetime created_at
        datetime updated_at
    }

    PROJECT_MEMBERS {
        ObjectId _id PK
        ObjectId project_id FK
        ObjectId user_id FK
        ObjectId invited_by FK
        string role "editor | chat_only"
        string status "invited | accepted | declined"
        string invitation_token_hash "SHA-256 hex, unset on respond"
        int expiry_days "1 | 3 | 7 | 14 | 30"
        datetime expires_at
        datetime created_at
        datetime accepted_at
    }

    CONVERSATIONS {
        ObjectId _id PK
        string thread_id UK
        ObjectId user_id "Original creator"
        ObjectId last_actor_id "Last user interacting"
        ObjectId project_id FK "Nullable, null/absent for personal"
        string title
        bool is_pinned
        bool is_temporary "Always false in project"
        datetime updated_at
    }

    CHAT_MESSAGES {
        ObjectId _id PK
        string thread_id FK
        ObjectId user_id
        ObjectId sender_id "Author of user turn in project"
        ObjectId project_id FK
        string role "user | assistant"
        string content
        datetime created_at
    }

    PROJECT_FILES {
        ObjectId _id PK
        ObjectId project_id FK
        string document_id "Unique per project"
        string thread_id
        string filename
        string path
        string file_type
        ObjectId uploaded_by FK
        datetime created_at
    }

    LONG_TERM_MEMORY {
        ObjectId _id PK
        ObjectId project_id FK "Set for project fact"
        ObjectId user_id FK "Set for personal fact"
        string thread_id
        string memory
        array embedding
        bool is_deleted
        int version
        ObjectId updated_by
        ObjectId deleted_by
    }
```

### 2.2. MongoDB Indexes ([`storage/mongo_client.py#L148-L189`](../storage/mongo_client.py#L148-L189))

| Collection | Key Indexes | Ghi chú thiết kế |
| :--- | :--- | :--- |
| `projects` | `(owner_id ASC, updated_at DESC)` | Truy vấn nhanh danh sách Project do user sở hữu, sắp xếp mới nhất. |
| `project_members` | `(project_id ASC, user_id ASC)` **[UNIQUE]**<br>`(user_id ASC, status ASC)`<br>`(invitation_token_hash ASC)` **[UNIQUE, SPARSE]**<br>`(user_id ASC, status ASC, expires_at ASC)` | **Cố ý KHÔNG tạo TTL index** trên `expires_at` ([L155](../storage/mongo_client.py#L155)) vì thành viên đã `accepted` phải tồn tại vĩnh viễn sau khi hạn lời mời qua đi; `sparse=True` cho phép nhiều row `accepted`/`declined` cùng thiếu `invitation_token_hash` (đã `$unset`). |
| `project_files` | `(project_id ASC, document_id ASC)` **[UNIQUE]**<br>`(project_id ASC, created_at DESC)` | Ngăn trùng `document_id` khi đăng ký file lúc upload hoặc migrate chat cá nhân. |
| `conversations` | `(project_id ASC, updated_at DESC)` | Liệt kê sidebar hội thoại và gom nhóm sibling threads trong `build_project_context`. |
| `chat_messages` | `(project_id ASC, created_at ASC)` | Truy vấn lịch sử tin nhắn thuộc Project theo thời gian. |
| `long_term_memory` | `(user_id ASC, is_deleted ASC, created_at DESC)`<br>`(project_id ASC, is_deleted ASC, created_at DESC)`<br>`(thread_id ASC)`<br>`("memory", "text")` | Tách hoàn toàn truy vấn memory cá nhân và memory Project, kết hợp text + vector search. |

### 2.3. ChromaDB & File hệ thống (`uploads/`)

- **Metadata vector chunks trong [`services/rag.py`](../services/rag.py#L286-L287), [`services/rag.py#L564`](../services/rag.py#L564)**:
  - Khi upload vào Project, mọi chunk tài liệu và ảnh đều gắn `project_id: str(project_id)`, `scope: "project"`, `document_id`, `thread_id`, `file_path` / `image_path`.
  - Khi lọc trong Project ([`services/rag.py#L340-L347`](../services/rag.py#L340-L347), [`services/rag.py#L499-L505`](../services/rag.py#L499-L505)):
    - Nếu `current_chat_only=True`: lọc `$and: [{"project_id": project_id}, {"thread_id": thread_id}]`.
    - Nếu không: lọc theo `{"project_id": project_id}` trên toàn Project.
    - Không fallback về lọc cá nhân `user_id` khi `project_id` tồn tại, tránh rò rỉ tài liệu riêng tư của thành viên vào Project.
- **Bảo vệ Path Traversal khi tải hoặc xóa file vật lý**:
  - Endpoint download [`api/projects.py`](../api/projects.py) và hàm xóa [`storage/projects.py`](../storage/projects.py) luôn `.resolve()` đường dẫn và kiểm tra `file_path.is_relative_to(upload_root)` (nằm trong thư mục `uploads/`).
  - Hàm `delete_project_document` ([`services/rag.py#L712-L730`](../services/rag.py#L712-L730)) xóa file vật lý trên đĩa **trước**, nếu thất bại sẽ raise `RuntimeError` và giữ nguyên vector chunks trong ChromaDB để tránh mất liên kết đồng bộ.

---

## 3. Mô hình Phân quyền (RBAC) & Cô lập Dữ liệu

### 3.1. Ma trận Phân quyền theo Vai trò

Hệ thống định nghĩa 3 vai trò thực tế tại [`storage/projects.py`](../storage/projects.py) và [`storage/projects.py`](../storage/projects.py):

- `owner`: Xác định động bằng `project.owner_id == user_oid` (không lưu trong `project_members`).
- `editor`: Bản ghi `project_members` có `status="accepted"`, `role="editor"`.
- `chat_only`: Bản ghi `project_members` có `status="accepted"`, `role="chat_only"`.

| Hành động / API | `owner` | `editor` | `chat_only` | Người ngoài / `invited` | Ghi chú nguồn |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Xem thông tin Project, danh sách chat, lịch sử chat | Có | Có | Có | Không (`404`) | [`api/projects.py`](../api/projects.py) |
| Xem danh sách thành viên (`GET /members`) | Đầy đủ + pending + expired | Chỉ thành viên `accepted` | Chỉ thành viên `accepted` | Không (`404`) | [`storage/projects.py`](../storage/projects.py) |
| Chỉnh sửa tên, mô tả, Instructions, `memory_mode` | Có | Có | Không (`403`) | Không (`404`) | [`storage/projects.py`](../storage/projects.py) |
| Xóa vĩnh viễn Project (`DELETE /projects/{id}`) | Có | Không (`403`) | Không (`403`) | Không | [`storage/projects.py`](../storage/projects.py) |
| Mời thành viên, đổi role, xóa thành viên | Có | Không (`403`) | Không (`403`) | Không | [`api/projects.py`](../api/projects.py) |
| Gửi tin nhắn chat trong Project (`/chat/stream`) | Có | Có | Có | Không (`404`) | [`api/chat.py#L470-L481`](../api/chat.py#L470-L481) |
| Ghim / Đổi tên / Xóa một conversation trong Project | Mọi chat | Mọi chat | **Chỉ chat do chính mình tạo** (`conv.user_id == user.id`) | Không (`403`) | [`api/conversations.py#L49-L62`](../api/conversations.py#L49-L62) |
| Chuyển chat cá nhân vào Project (`POST /conversations/{id}/project`) | Có | Có | Không (`403`) | Không | [`api/conversations.py#L268-L315`](../api/conversations.py#L268-L315) |
| Upload file vào Project / Xóa file Project | Có | Có | Không (`403`) | Không | [`api/documents.py#L57-L170`](../api/documents.py#L57-L170), [`api/projects.py`](../api/projects.py) |
| Tải xuống & Hỏi đáp RAG trên Project files | Có | Có | Có | Không | [`api/projects.py`](../api/projects.py) |
| Tìm kiếm (`search_project_facts`) | Có | Có | Có | Không | [`agent_tools/project_memory.py#L81-L92`](../agent_tools/project_memory.py#L81-L92) |
| Lưu / Sửa / Xóa Project fact (`remember`/`update`/`forget`) | Có | Có | Không (trả thông báo từ chối) | Không | [`agent_tools/project_memory.py#L58-L155`](../agent_tools/project_memory.py#L58-L155) |

Code kiểm tra quyền thao tác conversation tại [`api/conversations.py#L49-L62`](../api/conversations.py#L49-L62):
```python
def _can_manage_project_conversation(conv: dict, user: dict | None) -> bool:
    """Allow the creator, project owner, or project editor to modify/delete a project chat."""
    if not conv or not user:
        return False
    if str(conv.get("user_id") or "") == str(user.get("id") or ""):
        return True
    project_id = conv.get("project_id")
    if not project_id:
        return False
    return can_edit_project(str(project_id), user["id"])
```

### 3.2. Bảo toàn dữ liệu chung khi User xóa dữ liệu cá nhân

- **Khi user xóa toàn bộ bộ nhớ cá nhân (`clear_user_memories`)**: [`storage/memories.py#L365-L372`](../storage/memories.py#L365-L372) chỉ đánh dấu `is_deleted=True` cho các bản ghi thỏa mãn `{"$or": [{"project_id": {"$exists": False}}, {"project_id": None}]}` -> Project memories vẫn nguyên vẹn.
- **Khi user xóa tài khoản (`delete_user_account`)**: [`storage/users.py#L264-L275`](../storage/users.py#L264-L275) chỉ xóa các `conversations` và `chat_messages` cá nhân (`project_id` rỗng hoặc không tồn tại) để không làm mất lịch sử thảo luận chung trong Project của người khác.

---

## 4. Luồng 1: Vòng đời Project (Tạo, Cập nhật & Cascade Delete)

1. **Tạo Project ([`storage/projects.py`](../storage/projects.py))**: Giới hạn `name[:100]` (bắt buộc không rỗng), `description[:500]`, mặc định `instructions=""` và `memory_mode="project_only"`.
2. **Cập nhật Project ([`storage/projects.py`](../storage/projects.py))**: Kiểm tra `can_edit_project(project_id, user_id)`. Chỉ chấp nhận `name[:100]`, `description[:500]`, `instructions[:8000]`, `memory_mode` thuộc `{"project_only", "project_and_personal", "current_chat_only"}`.
3. **Xóa Project Cascade ([`storage/projects.py`](../storage/projects.py))**: Chỉ `owner` mới được phép xóa. Hệ thống dọn sạch đồng bộ toàn bộ 9 loại tài nguyên liên quan theo trình tự:

```mermaid
flowchart TD
    Start["DELETE /api/projects/{project_id}"] --> CheckOwner{"projects.owner_id == user_oid?"}
    CheckOwner -- No --> Forbidden["Trả về None -> HTTP 403/404"]
    CheckOwner -- Yes --> CollectThreads["Lấy toàn bộ thread_id thuộc project_id"]
    CollectThreads --> DelCheckpoints["delete_user_checkpoints(thread_ids) (LangGraph)"]
    DelCheckpoints --> DelMessages["chat_messages.delete_many(project_id | thread_id)"]
    DelMessages --> DelConvs["conversations.delete_many(project_id)"]
    DelConvs --> DelSummary["Tìm summary_jobs theo thread_id hoặc context.project_id -> xóa summary_job_checkpoints & summary_jobs"]
    DelSummary --> DelThreadRAG["Vòng lặp delete_thread_documents(tid) trên Chroma"]
    DelThreadRAG --> DelProjRAG["delete_project_documents(project_id) trên Chroma"]
    DelProjRAG --> DelDisk["Duyệt project_files: kiểm tra path.is_relative_to(upload_root) -> unlink file vật lý"]
    DelDisk --> DelMongoRest["Xóa project_files, long_term_memory, project_members, projects"]
    DelMongoRest --> ReturnCounts["Trả thống kê số lượng đã xóa"]
```

---

## 5. Luồng 2: Mời Thành viên khác vào Nhóm & Vòng đời Token Lời mời

### 5.1. Máy trạng thái Thành viên (`project_members`)

Trạng thái thực tế trong DB chỉ lưu 3 giá trị (`invited`, `accepted`, `declined`). Riêng trạng thái `expired` không lưu cứng trong DB mà được [`_member_public()`](../storage/projects.py) tính động khi đọc nếu `status == "invited"` và `expires_at <= now` (giúp membership đã `accepted` không bao giờ bị xóa nhầm bởi TTL index).

```mermaid
stateDiagram-v2
    [*] --> invited: Owner goi invite_project_member tao token SHA-256
    invited --> accepted: User chap nhan qua in-app hoac token link (unset token)
    invited --> declined: User tu choi qua in-app hoac token link (unset token)
    invited --> expired: Qua han expires_at (tinh dong trong _member_public)
    expired --> invited: Owner moi lai tao token moi va gia han expires_at
    declined --> invited: Owner moi lai tao token moi va gia han expires_at
    invited --> [*]: Owner thu hoi loi moi qua remove_project_member
    accepted --> [*]: Owner xoa thanh vien qua remove_project_member
```

### 5.2. Sơ đồ Tuần tự Toàn bộ Quá trình Mời & Tiếp nhận (Link + In-app)

```mermaid
sequenceDiagram
    actor Owner
    participant UI_Owner as "UI Owner (templates/index.html)"
    participant API as "api/projects.py"
    participant Storage as "storage/projects.py"
    participant SMTP as "services/email_service.py"
    actor Guest as "Nguoi duoc moi"
    participant UI_Guest as "UI Guest"

    Owner->>UI_Owner: Nhap email/username, chon role va expiry_days (1,3,7,14,30)
    UI_Owner->>API: POST /api/projects/{id}/members
    API->>API: _invitation_url(request, "") kiem tra PUBLIC_APP_URL
    API->>Storage: invite_project_member()
    Note over Storage: Kiem tra owner, user active, chua accepted
    Note over Storage: Sinh token 32B, bam SHA-256 va upsert atomic
    Storage-->>API: member_public + raw invitation_token (chi tra 1 lan)
    API->>API: _invitation_url() tao {base}/#project-invite={token}
    API->>SMTP: send_project_invitation(email, ..., url)
    SMTP-->>API: email_sent = true hoac false (van giu loi moi in-app)
    API-->>UI_Owner: 201 Created {invitation, invitation_url, email_sent}

    Note over Guest,UI_Guest: Kenh A - Guest mo link tu email hoac link Owner copy
    Guest->>UI_Guest: Truy cap /#project-invite={token}
    UI_Guest->>UI_Guest: captureProjectInvitationLink() luu sessionStorage va xoa hash URL
    alt Guest chua dang nhap
        UI_Guest-->>Guest: Hien thi nut dang nhap va giu token trong sessionStorage
    end
    UI_Guest->>API: POST /api/projects/invitations/preview {token}
    API->>Storage: preview_project_invitation(token, current_user.id)
    alt Token khong khop user dang dang nhap hoac khong ton tai
        Storage-->>API: None, API tra ve HTTP 404
    else Da qua han expires_at
        Storage-->>API: raise ValueError, API tra ve HTTP 410 Gone
    else Hop le
        Storage-->>API: project_name, role, inviter_name, expires_at
        API-->>UI_Guest: Mo #projectInvitationModal hien chi tiet loi moi
    end

    Guest->>UI_Guest: Nhan Chap nhan hoac Tu choi
    UI_Guest->>API: POST /api/projects/invitations/respond {token, accept}
    API->>Storage: respond_to_invitation_token()
    Note over Storage: Atomic update_one(status="invited", token_hash, con han)
    Note over Storage: $set status & $unset invitation_token_hash
    API-->>UI_Guest: {success: true, project_id}
    UI_Guest->>UI_Guest: queueProjectRefresh(true) va selectProject(project_id)

    Note over Guest,UI_Guest: Kenh B - Guest mo chuong Thong bao trong app
    UI_Guest->>API: GET /api/projects/invitations (tai trang hoac nhan event)
    API->>Storage: list_pending_invitations(user_id)
    Guest->>UI_Guest: Nhan Accept/Decline trong Thong bao
    UI_Guest->>API: POST /api/projects/invitations/{invitation_id}/accept
    API->>Storage: respond_to_invitation() cung $unset invitation_token_hash
```

### 5.3. Diễn giải Từng Bước & Code Chi tiết

#### Bước 1: Owner gửi lời mời từ Modal Thành viên ([`static/js/chat.js`](../static/js/chat.js))
- Khi Owner mở `#projectMembersModal` và submit form `#projectInviteForm`, hàm `submitProjectInvitation()` đọc `identifier` (email hoặc username), `role` (`"editor"` hoặc `"chat_only"`), và `expiry_days` (`1`, `3`, `7`, `14`, `30`).
- Hàm gọi `runProjectMemberAction(state, "", "POST", {identifier, role, expiry_days}, ...)` gửi tới `POST /api/projects/{project_id}/members`.
- Sau khi thành công:
  - Reset form và bật khung `#projectInvitationLinkBox` chứa `data.invitation_url` kèm nút **Sao chép** (`copyProjectInvitationLink()`).
  - Hiển thị phản hồi rõ gửi email thành công hay thất bại (nếu SMTP lỗi vẫn báo Owner copy link hoặc nhắc Guest xem trong app).
  - Tự động nhắc: *"Gửi lại sẽ vô hiệu hóa link cũ"* vì mỗi lần mời mới sẽ ghi đè `invitation_token_hash`.

#### Bước 2: Route API validate URL & gửi Email fallback ([`api/projects.py`](../api/projects.py), [`api/projects.py`](../api/projects.py))
1. **Kiểm tra cấu hình URL trước khi ghi DB**: Gọi `_invitation_url(request, "")` ngay đầu request để đảm bảo `PUBLIC_APP_URL` hợp lệ (`http`/`https`, không chứa query/fragment/userinfo) trước khi tạo token.
2. **Đưa token vào URL Hash Fragment (`#project-invite=`)**:
```python
def _invitation_url(request: Request, token: str) -> str:
    base = (os.getenv("PUBLIC_APP_URL") or str(request.base_url)).rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("PUBLIC_APP_URL must be an absolute HTTP(S) application URL without query or fragment.")
    # Fragments are kept out of server access logs and Referer headers.
    return f"{base}/#project-invite={token}"
```

3. **Tách biệt tạo lời mời DB và gửi email SMTP**: Nếu `send_project_invitation()` ([`services/email_service.py#L67-L90`](../services/email_service.py#L67-L90)) ném exception (do chưa cấu hình SMTP hoặc lỗi mạng), API chỉ log warning và **vẫn trả `201 Created`** kèm `invitation_url` và `email_sent: False` để lời mời không bị mất.

#### Bước 3: Lưu DB an toàn, băm SHA-256 & chống Race Condition ([`storage/projects.py`](../storage/projects.py), [`storage/projects.py`](../storage/projects.py))
- Validate theo thứ tự: Project tồn tại & `owner_id == inviter_oid` -> `role in {"editor", "chat_only"}` -> `expiry_days in {1, 3, 7, 14, 30}` -> tìm user active theo `email` hoặc `username` (lowercase) -> chặn tự mời chính mình -> chặn người đã là `accepted`.
- Sinh `token = secrets.token_urlsafe(32)` (256-bit entropy) nhưng **chỉ lưu bản băm SHA-256** (`invitation_token_hash`) qua `_token_hash()`, token gốc chỉ trả về một lần trong dictionary kết quả rồi bị `member.pop("invitation_token")` ở tầng API.
- Dùng `find_one_and_update(..., filter={"project_id": project_oid, "user_id": target_oid, "status": {"$ne": "accepted"}}, upsert=True)`:
  - Cho phép Owner **gửi lại/mời lại** nếu lời mời trước đang `invited`, `declined`, hoặc `expired`, tự động ghi đè token hash mới và `expires_at` mới.
  - Nếu có race condition (Guest vừa bấm Accept đúng tích tắc Owner bấm Invite) làm đụng unique index `(project_id, user_id)` và ném `DuplicateKeyError`, code bắt ngoại lệ và báo lỗi user đã là thành viên ([`storage/projects.py`](../storage/projects.py)):
```python
    token = secrets.token_urlsafe(32)
    try:
        doc = members.find_one_and_update(
            {"project_id": project_oid, "user_id": target_oid, "status": {"$ne": "accepted"}},
            {"$set": {"role": role, "status": "invited", "invited_by": inviter_oid,
                      "created_at": now, "expires_at": now + timedelta(days=expiry_days),
                      "accepted_at": None, "invitation_token_hash": _token_hash(token)},
             "$setOnInsert": {"project_id": project_oid, "user_id": target_oid}},
            upsert=True, return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        # An invitation may have been accepted between the read and the write.
        raise ValueError("This user is already a project member.") from exc
```

#### Bước 4: Guest mở Link Mời & Xác thực Preview ([`static/js/chat.js`](../static/js/chat.js), [`api/projects.py`](../api/projects.py), [`storage/projects.py`](../storage/projects.py))
1. Ngay khi load trang, `captureProjectInvitationLink()` đọc `project-invite` từ `location.hash`, cất vào `pendingProjectInvitationToken` và `sessionStorage("pending_project_invitation")`, rồi xóa tham số này khỏi URL bằng `history.replaceState` để không lộ token trên thanh địa chỉ hoặc khi reload.
2. `showProjectInvitationLink()` mở `#projectInvitationModal`:
   - Nếu chưa đăng nhập: giữ token trong `sessionStorage`, yêu cầu đăng nhập đúng tài khoản được mời.
   - Sau khi có `currentUser`: gọi `POST /api/projects/invitations/preview`.
3. Backend [`preview_project_invitation()`](../storage/projects.py) băm SHA-256 token gửi lên và truy vấn **ràng buộc theo cả `invitation_token_hash` lẫn `user_id == current_user` và `status == "invited"`**:
   - Nếu người đăng nhập là tài khoản khác -> trả `None` -> API trả `404` (không để lộ tên Project hay bất kỳ thông tin nào cho tài khoản sai).
   - Nếu đã quá hạn `_invitation_expiry(row) <= _now()` -> `raise ValueError` -> API trả `410 Gone`.

#### Bước 5: Chấp nhận / Từ chối & Hủy Token Atomic ([`storage/projects.py`](../storage/projects.py), [`api/projects.py`](../api/projects.py))
- **Qua Link (`respond_to_invitation_token`)** ([`storage/projects.py`](../storage/projects.py)):
```python
def respond_to_invitation_token(token: str, user_id: str, accept: bool) -> str | None:
    invitation = preview_project_invitation(token, user_id)
    if not invitation:
        return None
    now = _now()
    result = get_collection("project_members").update_one(
        {"_id": _oid(invitation["_id"]), "user_id": _oid(user_id), "status": "invited",
         "invitation_token_hash": _token_hash(token), **_valid_invitation(now)},
        {"$set": {"status": "accepted" if accept else "declined", "accepted_at": now if accept else None},
         "$unset": {"invitation_token_hash": ""}},
    )
    return invitation["project_id"] if result.modified_count == 1 else None
```

- **Qua danh sách chờ trong ứng dụng (`respond_to_invitation`)** ([`storage/projects.py`](../storage/projects.py)):
  - Khi user đang mở sẵn app, [`list_pending_invitations()`](../storage/projects.py) trả về các lời mời còn hạn; user bấm Accept/Decline trong panel Thông báo (`respondProjectInvite()` tại [`static/js/chat.js`](../static/js/chat.js)) gọi `POST /api/projects/invitations/{invitation_id}/accept` hoặc `/decline`.
  - Cả hai hàm `respond_to_invitation` và `respond_to_invitation_token` đều dùng bộ lọc `status == "invited"` + `**_valid_invitation(now)` và thực hiện **`$unset: {"invitation_token_hash": ""}`** trong cùng một lệnh `update_one` -> đảm bảo token chỉ dùng được **đúng 1 lần**, không thể replay link email sau khi đã xử lý trong app hoặc ngược lại.
- Sau khi `respondProjectInvitationLink(accept)` thành công ([`static/js/chat.js`](../static/js/chat.js)), UI đóng modal, xóa `sessionStorage`, gọi `queueProjectRefresh(true)`, và nếu `accept == true` thì gọi `selectProject(data.project_id)` mở thẳng vào Project mới.

#### Bước 6: Quản lý Thành viên sau khi mời ([`static/js/chat.js`](../static/js/chat.js), [`api/projects.py`](../api/projects.py))
- **Danh sách hiển thị**: `GET /api/projects/{project_id}/members` trả danh sách owner + toàn bộ `project_members`.
- **Đổi quyền (`PATCH /members/{member_id}`)**: Chỉ `owner` được phép chuyển giữa `chat_only` <-> `editor` khi thành viên đang ở trạng thái `accepted`.
- **Gửi lại / Mời lại**: Nút **Gửi lại** (`invited`) hoặc **Mời lại** (`declined`/`expired`) trên UI tự điền sẵn email/username và role lên form để Owner phát sinh token mới.
- **Thu hồi lời mời / Xóa thành viên (`DELETE /members/{member_id}`)**: Gọi `remove_project_member()`, xóa bản ghi trong `project_members`; qua Socket.IO (Mục 6), tab của người bị xóa sẽ nhận `projects_changed` và tự thoát khỏi Project nếu đang mở.

---

## 6. Luồng 3: Đồng bộ Project và Thông báo qua Socket.IO

Backend phát event ngay sau thay đổi dữ liệu thành công, dùng room theo tài khoản.
Không còn endpoint SSE Project, vòng hash trạng thái hoặc polling DB/API định kỳ.
Thiết kế hiện hỗ trợ **một tiến trình backend**.

```mermaid
sequenceDiagram
    participant A as Owner A
    participant API as API Project
    participant Mongo as MongoDB
    participant Socket as Socket.IO
    participant B as Các tab của B
    B->>Socket: Kết nối với session cookie
    Socket->>Socket: Xác thực và vào room user:B
    A->>API: POST /api/projects/{id}/members
    API->>Mongo: Lưu lời mời
    API->>Socket: publish_project_change(reason=invited)
    Socket-->>B: project_invitation_changed
    B->>API: GET /api/projects/invitations
    API-->>B: Danh sách lời mời hiện tại
    B->>B: Cập nhật chuông và badge
```

- [`RealtimeHub`](../services/realtime.py) xác thực kết nối bằng cookie, gán room
  `user:{id}`, kiểm tra session khi gửi event, hẹn hết phiên và ngắt socket khi thu hồi.
- [`publish_project_change()`](../services/project_events.py) gửi `projects_changed`
  tới owner/thành viên accepted và `project_invitation_changed` tới người có lời mời
  bị ảnh hưởng. Thu hồi/xóa dùng snapshot người nhận trước khi xóa dữ liệu.
- [`ProjectNotifications`](../static/js/notifications.js) quản lý chuông trên topbar,
  danh sách, badge số lời mời chờ, lỗi/thử lại và timer UI theo hạn lời mời.
- [`syncProjectEvents()`](../static/js/chat.js) đăng ký listener một lần cho mỗi
  kết nối; reconnect, mở app/panel và quay lại tab tải lại dữ liệu qua HTTP API.
  `queueProjectRefresh()` và `refreshProjectMembersWhenSafe()` bảo vệ form đang sửa.
- Socket.IO tự quản lý heartbeat; heartbeat không query DB. Event không lưu vào
  DB để phát lại. B offline vẫn lấy được lời mời khi mở app vì membership đã lưu.

Chi tiết event/API, ví dụ hai tài khoản, DB, cấu hình, kiểm tra và giới hạn:
[Thông báo lời mời Project](project-notifications.md).

---

## 7. Luồng 4: Chat trong Project, 3 Chế độ `memory_mode` & Cách ly Personalization

### 7.1. Sơ đồ Luồng Xử lý Request `/chat/stream`

```mermaid
flowchart TD
    Req["POST /chat/stream {message, thread_id, project_id, model, is_temporary}"] --> AuthConv["_can_access_conversation(conv, user)"]
    AuthConv -- Fail --> E403a["403 Forbidden"]
    AuthConv -- OK --> CheckLink{"conv đã có project_id?"}
    CheckLink -- "Khác project_id gửi lên" --> E403b["403 Conversation linked to another project"]
    CheckLink -- "Trùng hoặc thread mới" --> HasProj{"Có project_id?"}

    HasProj -- "Yes" --> CheckUser{"user đã đăng nhập?"}
    CheckUser -- No --> E401["401 Sign in required"]
    CheckUser -- Yes --> CheckMem{"get_membership() & get_project()"}
    CheckMem -- None --> E404["404 Project not found or access denied"]
    CheckMem -- OK --> CheckUnlinked{"conv tồn tại nhưng conv.project_id rỗng?"}
    CheckUnlinked -- Yes --> E403c["403 Personal chat cannot stream as project"]
    CheckUnlinked -- No --> CheckTemp{"is_temporary == true?"}
    CheckTemp -- Yes --> E400["400 Temporary chat unavailable inside project"]
    CheckTemp -- No --> BuildCtx["build_project_context(project_id, thread_id, msg, memory_mode)"]

    HasProj -- "No (Personal)" --> SaveDB["create_or_update_conversation + save_chat_message"]
    BuildCtx --> SaveDB
    SaveDB --> ApplyCtx["_apply_chat_context() thiết lập 10 ContextVars"]
    ApplyCtx --> CopyCtx["stream_ctx = contextvars.copy_context()"]
    CopyCtx --> RunAgent["agent.stream() chạy trong stream_ctx -> chatbot_node()"]
```

### 7.2. Ma trận hành vi của 3 `memory_mode`

| Thành phần bị chi phối | `project_only` *(Mặc định)* | `project_and_personal` | `current_chat_only` | Nguồn kiểm tra |
| :--- | :--- | :--- | :--- | :--- |
| **Lịch sử chat anh em (`sibling threads`)** | Đọc tối đa 12 thread khác trong Project, 24 message mới nhất | Giống `project_only` | **Tắt hoàn toàn** (trả về `""`) | [`services/project_context.py#L26-L73`](../services/project_context.py#L26-L73) |
| **Project Long-term Memory** (`remember/search/update/forget_project_fact`) | Bật (tự chèn top 5 vào prompt + agent gọi tool) | Bật | **Tắt hoàn toàn** (`_project_memory_enabled() == False`) | [`services/project_context.py#L74-L78`](../services/project_context.py#L74-L78), [`agent_tools/project_memory.py#L30-L32`](../agent_tools/project_memory.py#L30-L32) |
| **Personal Long-term Memory** (`agent_tools/memory.py`) | **Khóa hoàn toàn** | **Mở** (`_allow_personal_memory() == True`) | **Khóa hoàn toàn** | [`agent_tools/memory.py#L33-L34`](../agent_tools/memory.py#L33-L34) |
| **Phạm vi RAG & Hình ảnh** | Toàn bộ tài liệu/ảnh của Project | Toàn bộ tài liệu/ảnh của Project | **Chỉ tài liệu/ảnh thuộc `thread_id` hiện tại** | [`agent_tools/documents.py#L55-L239`](../agent_tools/documents.py#L55-L239), [`services/rag.py#L340-L347`](../services/rag.py#L340-L347) |
| **Personalization (Style & Custom Instructions)** | **Tắt hoàn toàn** | **Tắt hoàn toàn** | **Tắt hoàn toàn** | [`agent.py`](../agent.py#L235-L285) |

### 7.3. Chi tiết Context Builder, Prompt Isolation & Quyền sở hữu Tin nhắn

1. **Giới hạn ngữ cảnh Project ([`services/project_context.py#L11-L79`](../services/project_context.py#L11-L79))**:
   - `MAX_PROJECT_CONTEXT_CHARS = 9000`.
   - Truy vấn tối đa 12 `conversations` khác trong Project (`thread_id != current_thread_id`, sắp xếp `updated_at DESC`), lấy tối đa 24 `chat_messages` mới nhất trên các thread đó rồi đảo ngược về đúng thứ tự thời gian.
   - Ánh xạ `sender_id || user_id` sang tên thành viên để LLM biết ai nói câu nào (`"User (<tên>): ..."`), nối thêm top 5 `search_project_memories(project_id, query, limit=5)`, và cắt giữ **9,000 ký tự cuối cùng** (`text[-MAX_PROJECT_CONTEXT_CHARS:]`) nếu vượt ngưỡng.

2. **Cách ly Personalization trong [`agent.py`](../agent.py#L200-L285)**:
   - Hàm `chatbot_node()` kiểm tra `if is_project_chat():` (dựa vào `get_current_project_chat_enabled()` & `get_current_project_id()`):
     - **Trong Project**: chỉ ghép `[Instructions for this project]` và `[Relevant context from this project only]`, tuyệt đối không gọi `build_personalization_prompt_suffix`.
     - **Chat cá nhân**: mới áp dụng style và custom instructions từ `user.personalization`.

3. **Turn Guard cho Project Memory Tools ([`agent_tools/project_memory.py#L35-L155`](../agent_tools/project_memory.py#L35-L155))**:
   - `_current_turn_project_memory_results(state)` duyệt ngược `state["messages"]` tới `HumanMessage` gần nhất để kiểm tra LLM đã gọi `search_project_facts` trong chính lượt hiện tại chưa.
   - `update_project_fact` và `forget_project_fact` chỉ chấp nhận `memory_id` nằm trong danh sách vừa tìm được ở lượt đó (tránh LLM bịa ID hoặc xóa nhầm fact cũ) và kiểm tra `can_edit_project(project_id, user_id)` (từ chối `chat_only`).

4. **Theo dõi Tác giả Tin nhắn & Người tạo Hội thoại ([`storage/conversations.py#L29-L475`](../storage/conversations.py#L29-L475), [`api/conversations.py#L203-L234`](../api/conversations.py#L203-L234))**:
   - Trong `create_or_update_conversation`: khi cuộc trò chuyện thuộc Project, trường `user_id` của bản ghi `conversations` **luôn giữ nguyên là người tạo ban đầu** (giúp `chat_only` vẫn giữ quyền sửa/xóa thread mình mở), còn `last_actor_id` ghi nhận người vừa nhắn tin mới nhất.
   - Trong `save_chat_message`: mọi message vai trò `"user"` trong Project đều lưu thêm `sender_id` và `project_id`, đồng thời chạm `projects.updated_at`. Khi load lại lịch sử (`GET /history/{thread_id}`), API resolve `sender_id || user_id` sang `sender_name` để UI hiển thị tên thành viên trên bong bóng chat.

5. **Giữ `ContextVar` qua `StreamingResponse` ([`api/chat.py#L275-L340`](../api/chat.py#L275-L340))**:
   - Vì FastAPI/Starlette chạy generator đồng bộ bên trong `iterate_in_threadpool`, việc set `ContextVar` ở coroutine ngoài sẽ không tự truyền sang từng bước `next()` nếu chỉ gọi trực tiếp. Do đó `_chat_event_generator()` sao chép `stream_ctx = contextvars.copy_context()` sau `_apply_chat_context(...)` và chạy từng bước `stream_ctx.run(next, iterator, ...)` để mọi tool call (`project_memory`, `documents`, `memory`) đọc đúng ngữ cảnh Project đang chat.

---

## 8. Luồng 5: Tài liệu dùng chung (RAG), Summary Jobs & Chuyển Chat Cá nhân vào Project

### 8.1. Upload & Khai thác Tài liệu / Ảnh trong Project

- **Upload ([`api/documents.py#L57-L170`](../api/documents.py#L57-L170))**:
  - Khi request `/upload-document` có `project_id`, API kiểm tra đăng nhập (`401`), sự tồn tại Project (`404`) và quyền chỉnh sửa `can_edit_project(project_id, user_id)` (`403` nếu là `chat_only`).
  - Vector chunks (tài liệu qua `add_document_to_rag` hoặc ảnh qua `add_image_to_rag`) được gắn `project_id`, `scope="project"`, `document_id`.
  - Đồng thời lưu metadata bản ghi vào Mongo collection `project_files` qua `register_project_file()` ([`storage/projects.py`](../storage/projects.py)).
- **Truy vấn RAG & Tóm tắt ([`agent_tools/documents.py#L55-L239`](../agent_tools/documents.py#L55-L239), [`services/summary_jobs.py#L54`](../services/summary_jobs.py#L54))**:
  - Cả 3 tools `search_uploaded_documents`, `summarize_uploaded_document`, và `analyze_uploaded_image` đều đọc `project_id = get_current_project_id() or None` và `current_chat_only = get_current_project_memory_mode() == "current_chat_only"` rồi chuyển xuống [`services/rag.py`](../services/rag.py#L314-L929).
  - Với tài liệu dài cần tóm tắt nhiều bước (`summary_jobs`), `project_id` được lưu vào `job["context"]["project_id"]` ([`services/summary_jobs.py#L54`](../services/summary_jobs.py#L54)) để khi xóa Project hay chuyển thread vào Project, các checkpoint tóm tắt được dọn dẹp hoặc gán đúng ngữ cảnh.

### 8.2. Chuyển Chat Cá nhân vào Project (`Add to Project`)

```mermaid
flowchart LR
    U["Owner / Editor chọn 'Thêm vào Project' trên sidebar"] --> API["POST /api/conversations/{thread_id}/project"]
    API --> CheckPerm{"conv thuộc user & user là owner/editor của target project_id?"}
    CheckPerm -- "No / Đã thuộc Project khác / Đang là Temporary" --> Err["400 / 403 / 404"]
    CheckPerm -- Yes --> Step1["assign_conversation_to_project()"]
    Step1 --> Step1Detail["MongoDB: gắn project_id cho conversations & chat_messages, backfill sender_id, update summary_jobs.context.project_id, chạm projects.updated_at"]
    Step1Detail --> Step2["migrate_thread_documents_to_project()"]
    Step2 --> Step2Detail["ChromaDB: tìm toàn bộ chunk where thread_id, cập nhật project_id, scope='project', document_id"]
    Step2Detail --> Step3["register_project_file() cho từng document_id duy nhất"]
    Step3 --> UI["UI gọi loadConversation(thread_id, targetProjectId) hoặc refresh Files panel"]
```

Code API điều phối quá trình migrate tại [`api/conversations.py#L268-L315`](../api/conversations.py#L268-L315) và hàm migrate Chroma tại [`services/rag.py#L830-L884`](../services/rag.py#L830-L884). Lưu ý đặc thù thiết kế:

- Một cuộc trò chuyện **đã thuộc Project khác** (`conv.project_id` đã có giá trị khác) hoặc là **Temporary Chat** (`is_temporary=True`) đều bị từ chối chuyển để tránh trộn chéo dữ liệu giữa hai Project.

---

## 9. Bảng Tổng hợp API Endpoints (`/api/projects*` & Liên quan)

| Method & Path | Quyền yêu cầu | Trạng thái / Output chính | Định nghĩa tại |
| :--- | :--- | :--- | :--- |
| `GET /api/projects` | User đăng nhập | `{projects, invitations}` | [`api/projects.py`](../api/projects.py) |
| `POST /api/projects` | User đăng nhập | `201 Created` `{project}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/invitations` | User đăng nhập | `{invitations}` (chỉ lời mời còn hạn) | [`api/projects.py`](../api/projects.py) |
| `Socket.IO /socket.io/` | Session cookie hợp lệ | `projects_changed`, `project_invitation_changed`, `session_expired` | [app.py](../app.py), [RealtimeHub](../services/realtime.py) |
| `POST /api/projects/invitations/preview` | Đúng user được mời | `{invitation}` / `404` / `410 Gone` | [`api/projects.py`](../api/projects.py) |
| `POST /api/projects/invitations/respond` | Đúng user được mời | `{success, accepted, project_id}` / `410` | [`api/projects.py`](../api/projects.py) |
| `POST /api/projects/invitations/{id}/accept` | Đúng user được mời | `{success: true}` | [`api/projects.py`](../api/projects.py) |
| `POST /api/projects/invitations/{id}/decline` | Đúng user được mời | `{success: true}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/{project_id}` | Member `accepted` | `{project}` | [`api/projects.py`](../api/projects.py) |
| `PATCH /api/projects/{project_id}` | `owner` hoặc `editor` | `{project}` / `400` / `403` | [`api/projects.py`](../api/projects.py) |
| `DELETE /api/projects/{project_id}` | Chỉ `owner` | `{success, cleanup}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/{project_id}/conversations` | Member `accepted` | `{conversations}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/{project_id}/members` | Member `accepted` | `{members}` (owner và các bản ghi membership hiện có) | [`api/projects.py`](../api/projects.py) |
| `POST /api/projects/{project_id}/members` | Chỉ `owner` | `201` `{invitation, invitation_url, email_sent, email_error}` | [`api/projects.py`](../api/projects.py) |
| `PATCH /api/projects/{project_id}/members/{member_id}` | Chỉ `owner` | `{success: true}` | [`api/projects.py`](../api/projects.py) |
| `DELETE /api/projects/{project_id}/members/{member_id}` | Chỉ `owner` | `{success: true}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/{project_id}/files` | Member `accepted` | `{files}` | [`api/projects.py`](../api/projects.py) |
| `GET /api/projects/{project_id}/files/{doc_id}/download` | Member `accepted` | `FileResponse` (kiểm tra `is_relative_to(uploads)`) | [`api/projects.py`](../api/projects.py) |
| `DELETE /api/projects/{project_id}/files/{doc_id}` | `owner` hoặc `editor` | `{success, deleted}` (disk + Chroma + Mongo) | [`api/projects.py`](../api/projects.py) |
| `POST /api/conversations/{thread_id}/project` | `owner` hoặc `editor` của Project đích + sở hữu chat nguồn | `{success, conversation, migrated_files}` | [`api/conversations.py#L268-L315`](../api/conversations.py#L268-L315) |
| `GET /api/conversations/search` | User đăng nhập | `{conversations, ...}` (cá nhân + Project) | [`api/conversations.py#L94-L103`](../api/conversations.py#L94-L103) |
| `POST /chat/stream` | Member `accepted` (nếu có `project_id`) | SSE stream câu trả lời | [`api/chat.py#L425-L529`](../api/chat.py#L425-L529) |
| `POST /upload-document` | `owner` hoặc `editor` (nếu có `project_id`) | Chunk & vectorize vào scope Project | [`api/documents.py#L57-L170`](../api/documents.py#L57-L170) |

---

## 10. Ràng buộc Kỹ thuật & Lưu ý Vận hành

1. **Socket.IO một tiến trình**: Event được phát ngay sau thao tác, không polling DB. Nhiều worker/replica cần cơ chế chuyển event giữa các tiến trình trước khi sử dụng. Không có hàng đợi phát lại event; FE khôi phục từ API khi đồng bộ. Xem [giới hạn và cấu hình](project-notifications.md).
2. **Kiểm tra Quyền theo Request (Per-request Authorization)**: Quyền thành viên (`get_membership`) được kiểm tra ở đầu mỗi HTTP request/SSE turn. Nếu Owner thu hồi quyền hoặc xóa một thành viên **trong khi** phiên `/chat/stream` của người đó đang chạy dở, stream hiện tại sẽ hoàn tất nốt lượt đó và request tiếp theo mới bị chặn `404`.
3. **Tính nguyên tử giữa MongoDB, ChromaDB & Disk**: Vì ba hệ lưu trữ tách rời, `delete_project` và `migrate_thread_documents_to_project` không nằm trong một distributed transaction duy nhất; hệ thống ưu tiên xóa/cập nhật file vật lý và Chroma trước hoặc theo thứ tự an toàn để hạn chế bản ghi mồ côi.
4. **Giới hạn ngữ cảnh tĩnh 9,000 ký tự**: `build_project_context()` ([`services/project_context.py#L11-L79`](../services/project_context.py#L11-L79)) ghép tối đa 24 tin nhắn mới nhất từ tối đa 12 thread anh em thay vì semantic search trên toàn bộ lịch sử chat Project; các hội thoại cũ hơn vẫn có thể được lưu dưới dạng Project Facts thông qua `remember_project_fact` để duy trì dài hạn.
