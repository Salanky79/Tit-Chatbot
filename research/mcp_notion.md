# MongoDB ER Diagram — Notion MCP Collections

```mermaid
erDiagram
    users {
        ObjectId _id PK "Collection hiện có"
    }

    conversations {
        ObjectId _id PK "Collection hiện có"
        string thread_id UK
        datetime expires_at "TTL nếu là temporary chat"
    }

    projects {
        ObjectId _id PK "Collection hiện có"
    }

    plugin_oauth_clients {
        ObjectId _id PK
        string issuer "UK (issuer, redirect_uri) - https://mcp.notion.com"
        string redirect_uri "NOTION_MCP_REDIRECT_URI"
        string client_id "Dynamic Client Registration"
        string authorize "authorization_endpoint"
        string token "token_endpoint"
        string revoke "nullable - revocation_endpoint"
    }

    plugin_oauth_states {
        string _id PK "SHA-256 hex của state"
        ObjectId user_id FK "ref users._id"
        string plugin_id "notion"
        ObjectId client FK "ref plugin_oauth_clients._id"
        string verifier "PKCE verifier mã hóa Fernet"
        datetime expires_at "TTL expireAfterSeconds=0 (10 phút)"
    }

    plugin_connections {
        ObjectId _id PK
        ObjectId user_id FK "UK (user_id, plugin_id)"
        string plugin_id "notion"
        ObjectId client FK "ref plugin_oauth_clients._id"
        string server_url "https://mcp.notion.com/mcp"
        string connection_version "uuid4 hex"
        string account_label "Tên hoặc ID workspace Notion"
        string status "connected | reconnect"
        string encrypted_credentials "Fernet(access_token, refresh_token)"
        datetime token_expires_at "nullable"
        datetime created_at
        datetime updated_at
        string refresh_lease "optional - khóa chống refresh trùng"
        datetime lease_until "optional - TTL tạm 45 giây"
    }

    chat_plugin_settings {
        ObjectId _id PK
        ObjectId user_id FK "UK (user_id, thread_id, plugin_id)"
        string thread_id FK "ref conversations.thread_id"
        string plugin_id "notion"
        bool enabled "true (tắt thì xóa bản ghi)"
        ObjectId connection_id FK "ref plugin_connections._id"
        string connection_version
        datetime updated_at
        datetime expires_at "optional - TTL kế thừa temporary chat"
    }

    plugin_actions {
        ObjectId _id PK "action_id"
        ObjectId user_id FK "Index (user_id, thread_id, created_at desc)"
        string plugin_id "notion"
        string thread_id FK "ref conversations.thread_id"
        ObjectId project_id FK "nullable - ref projects._id"
        ObjectId connection_id FK "ref plugin_connections._id"
        string connection_version
        string tool_name "notion-create-pages | notion-update-page"
        string schema_hash "SHA-256 fingerprint inputSchema"
        object arguments "Payload đã validate cho call_tool"
        string arguments_hash "SHA-256 fingerprint arguments"
        object preview "workspace, target, title, content"
        string status "pending | cancelled | running | completed | needs_review"
        string result "nullable - URL trang Notion kết quả"
        datetime created_at
        datetime expires_at "TTL expireAfterSeconds=0 (24 giờ)"
    }

    users ||--o{ plugin_oauth_states : "tạo PKCE state"
    users ||--o| plugin_connections : "kết nối Notion"
    users ||--o{ chat_plugin_settings : "bật theo chat"
    users ||--o{ plugin_actions : "tạo draft"

    plugin_oauth_clients ||--o{ plugin_oauth_states : "dùng cho flow"
    plugin_oauth_clients ||--o{ plugin_connections : "cấp token qua"

    plugin_connections ||--o{ chat_plugin_settings : "gắn version"
    plugin_connections ||--o{ plugin_actions : "ủy quyền thực thi"

    conversations ||--o{ chat_plugin_settings : "cấu hình trong"
    conversations ||--o{ plugin_actions : "phát sinh draft"
    projects ||--o{ plugin_actions : "phạm vi Project (nếu có)"
```

