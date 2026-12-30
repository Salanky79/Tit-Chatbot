"""Hằng số và giá trị mặc định của Tit Chatbot.

Các tùy chọn đọc theo request (model, OCR, ngân sách summary, SMTP) dùng các
mặc định ở đây khi biến môi trường vắng mặt. FRONTEND chỉ chứa dữ liệu công khai.
"""

import math
import os
from datetime import timedelta
from pathlib import Path
from string import ascii_letters, digits

from dotenv import load_dotenv


def N_(message: str) -> str:
    """Đánh dấu văn bản cấu hình để dịch khi render."""
    return message

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env", override=False)


def _env_int(name: str, default: int, minimum: int, *, clamp: bool = False) -> int:
    try:
        value = int(os.environ.get(name, default))
    except ValueError:
        return default
    if clamp:
        return max(minimum, value)
    return value if value >= minimum else default


def _env_float(name: str, default: float, minimum: float, *, finite: bool = False) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    if finite and not math.isfinite(value):
        return default
    return value if value >= minimum else default


# Máy chủ, thư mục và kết nối MongoDB
SERVER_HOST = "0.0.0.0"
SERVER_PORT = 8080
TEMPLATES_DIR = "templates"
STATIC_DIR = "static"
UPLOAD_DIR = os.getenv("UPLOAD_DIR", "uploads")
AVATAR_DIR = "uploads/avatars"
MONGO_DATABASE = "tit_chatbot"
CHECKPOINT_DATABASE = "tit_chatbot_checkpoints"
MONGO_SERVER_TIMEOUT_MS = 10_000
MONGO_DNS_SERVERS = ("8.8.8.8", "8.8.4.4")


# Model và hội thoại. Thứ tự MODEL_OPTIONS cũng là thứ tự hiển thị trên giao diện.
CHAT_MODEL = "openai/gpt-oss-20b"
VISION_MODEL = "qwen/qwen3.8-27b"
MODEL_OPTIONS = {
    CHAT_MODEL: "GPT-OSS 20B (Default)",
    VISION_MODEL: "Qwen 3.8 27B",
    "openai/gpt-oss-120b": "GPT-OSS 120B",
}
ALLOWED_MODELS = frozenset(MODEL_OPTIONS)
DEFAULT_MODEL = os.getenv("GROQ_MODEL", CHAT_MODEL)
CHAT_TEMPERATURE = 0.3
DEFAULT_HISTORY_TURNS = 10
DEFAULT_THREAD_ID = "default"
DEFAULT_LANGUAGE = "vi"

# Ngôn ngữ giao diện. Nội dung AI có quy tắc ngôn ngữ riêng.
DEFAULT_UI_LOCALE = "vi"
SOURCE_UI_LOCALE = "en"
UI_LOCALES = {"vi": "Tiếng Việt", "en": "English"}
UI_LOCALE_COOKIE = "tit_locale"
UI_LOCALE_COOKIE_SECONDS = 365 * 24 * 60 * 60
LOCALES_DIR = PROJECT_DIR / "locales"
DEFAULT_REASONING_FORMAT = "parsed"
CHAT_RATE_LIMIT_MAX_RETRIES = _env_int("CHAT_RATE_LIMIT_MAX_RETRIES", 3, 0, clamp=True)
CONTEXT_TOKENS = 128_000
TOOL_RESULT_TOKENS = 8_000
EXPECTED_REPLY_TOKENS = 2_048


# Ước lượng token, cắt ngữ cảnh và xử lý rate limit
CHARS_PER_TOKEN = _env_float("TOKEN_ESTIMATE_CHARS_PER_TOKEN", 2.5, 0.5)
PROMPT_CHARS_PER_TOKEN = _env_float("TOKEN_ESTIMATE_PROMPT_CHARS_PER_TOKEN", 4.0, 0.5)
MESSAGE_OVERHEAD_TOKENS = 4
TOOL_MESSAGE_OVERHEAD_TOKENS = 2
TOOL_SCHEMA_OVERHEAD_TOKENS = 12
TRUNCATION_HEAD_RATIO = 0.7
TRUNCATION_MARKER = "\n[…đã rút gọn…]\n"
MAX_RATE_LIMIT_WAIT_SECONDS = _env_float("MAX_RATE_LIMIT_WAIT_SECONDS", 60.0, 1.0, finite=True)
RATE_LIMIT_BACKOFF_BASE_SECONDS = _env_float("RATE_LIMIT_BACKOFF_BASE_SECONDS", 1.0, 0.1, finite=True)
RATE_LIMIT_BACKOFF_JITTER_SECONDS = _env_float("RATE_LIMIT_BACKOFF_JITTER_SECONDS", 0.5, 0.0, finite=True)
MIN_RETRY_WAIT_SECONDS = 0.25
MAX_BACKOFF_EXPONENT = 20


# Map–reduce. Ngân sách đầu vào riêng; output dùng mức tối đa provider công bố cho model.
# Khoảng cách gửi tác vụ tính theo giây. RAG evidence giữ ngân sách riêng.
DEFAULT_INPUT_TOKEN_BUDGET = 7500
REDUCE_INPUT_TOKEN_BUDGET = 7500
RAG_EVIDENCE_OUTPUT_TOKENS = 1024
MIN_SUMMARY_BUDGET = 256
SUMMARY_FRAMING_TOKENS = 512
SUMMARY_REASONING_EFFORT = "low"
# Groq model limits, verified 18/12/2026; no separate output budget by stage.
SUMMARY_MODEL_MAX_COMPLETION_TOKENS = {
    "openai/gpt-oss-20b": 65_536,
    "openai/gpt-oss-120b": 65_536,
    "qwen/qwen3.8-27b": 16_384,
}
SUMMARY_WORKERS = 1
SUMMARY_STAGGER_SECONDS = 0.3
SUMMARY_TEMPERATURE = 0.1
SUMMARY_LANGUAGE = "auto"
SUMMARY_FALLBACK_MODELS = ",".join(MODEL_OPTIONS)
SUMMARY_DIRECT_RETURN = True
SUMMARY_TOOL_NAME = "summarize_uploaded_document"
SUMMARY_RESULT_PREFIX = "Summary of "
SUMMARY_RESULT_PREFIX_VI = "Bản tóm tắt của "
SUMMARY_ERROR_PREFIX = "Không thể tóm tắt tài liệu "
JOBS = "summary_jobs"
CHECKPOINTS = "summary_job_checkpoints"
SCOPE_FIELDS = ("thread_id", "user_id", "project_id")
JOB_FIELDS = tuple(f"context.{name}" for name in SCOPE_FIELDS) + ("document_id", "target_language")


# Tài liệu, ChromaDB, OCR và tra cứu
EMBEDDING_MODEL = "BAAI/bge-m3"
EMBEDDING_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
EMBEDDING_DEVICE = "cpu"
EMBEDDING_CACHE_DIR = os.getenv("EMBEDDING_CACHE_DIR", str(PROJECT_DIR / ".cache" / "huggingface" / "hub"))
EMBEDDING_BATCH_SIZE = _env_int("EMBEDDING_BATCH_SIZE", 2, 1)
EMBEDDING_MAX_INPUT_TOKENS = 8192
CHROMA_DIR = os.getenv("CHROMA_DIR", "chroma_db_hf")
CHROMA_HOST = os.getenv("CHROMA_HOST", "localhost")
CHROMA_PORT = _env_int("CHROMA_PORT", 8000, 1)
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
UPLOAD_WAIT_SECONDS = _env_int("UPLOAD_WAIT_SECONDS", 120, 1)
RAG_UPLOAD_CONCURRENCY = _env_int("RAG_UPLOAD_CONCURRENCY", 1, 1)
UPLOAD_WAIT_THREADS = _env_int("UPLOAD_WAIT_THREADS", 8, 1)
UPLOAD_RECOVERY_SECONDS = _env_int("UPLOAD_RECOVERY_SECONDS", 30, 5)
RAG_UPLOAD_STAGE_PERCENT = {
    "queued": 0, "saving": 0, "extracting": 10, "chunking": 25,
    "summarizing": 30, "indexing": 75, "registering": 95, "publishing": 98,
}
UPLOAD_PROGRESS_INTERVAL_MS = 500
UPLOAD_PROGRESS_TIME_SECONDS = 45
RAG_MUTATION_LOCK = os.getenv("RAG_MUTATION_LOCK", str(PROJECT_DIR / "data" / "rag-mutation.lock"))
CHROMA_COLLECTION = os.getenv("CHROMA_COLLECTION", "agentic_chatbot_docs_hf")
DOCUMENT_EXTENSIONS = (".pdf", ".docx", ".txt", ".md", ".py", ".csv")
TEXT_EXTENSIONS = (".txt", ".md", ".py", ".csv")
RAG_CHUNK_CHARS = 900
RAG_OVERLAP_CHARS = 150
RAG_DOCUMENT_THRESHOLD = _env_float("RAG_DOCUMENT_THRESHOLD", 0.45, -1.0, finite=True)
RAG_CHUNK_THRESHOLD = _env_float("RAG_CHUNK_THRESHOLD", 0.50, -1.0, finite=True)
RAG_SCAN_BATCH_SIZE = _env_int("RAG_SCAN_BATCH_SIZE", 256, 1)
OCR_MIN_TEXT_CHARS = 40
OCR_DPI = 300
OCR_LANGUAGES = "vie+eng"
WEB_SEARCH_RESULTS = 5
WEB_SEARCH_TOPIC = "general"
WEB_SEARCH_DEPTH = "advanced"


# Ảnh tài liệu và ảnh đại diện
SUPPORTED_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
AVATAR_TYPES = {**SUPPORTED_IMAGE_TYPES, ".gif": "image/gif"}
MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_IMAGE_BYTES = 14 * 1024 * 1024
MAX_IMAGE_QUESTION_TOKENS = 350
VISION_OUTPUT_TOKENS = 800
VISION_TEMPERATURE = 0.2
VISION_RATE_LIMIT_MAX_RETRIES = _env_int("VISION_RATE_LIMIT_MAX_RETRIES", 3, 0, clamp=True)

# Tạo/sửa ảnh: chỉ thông tin xác thực nằm trong .env.
IMAGE_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
IMAGE_DEFAULT_WIDTH = 1024
IMAGE_DEFAULT_HEIGHT = 1024
IMAGE_MIN_EDGE = 256
IMAGE_MAX_EDGE = 1920
IMAGE_RATIO_PIXEL_STEP = 16  # Lưới ứng dụng dùng khi chuyển tỷ lệ thành pixel.
IMAGE_RATIO_MAX_CHARS = 32
IMAGE_REFERENCE_MAX_EDGE = 496
IMAGE_TIMEOUT_SECONDS = 300
IMAGE_MAX_PROMPT_CHARS = 8000
IMAGE_PROGRESS_INTERVAL_MS = 500
IMAGE_PROGRESS_TIME_SECONDS = 45
IMAGE_PROGRESS_PREPARING = 5
IMAGE_PROGRESS_PROCESSING = 15
IMAGE_PROGRESS_WAIT_MAX = 85
IMAGE_PROGRESS_SAVING = 90
IMAGE_TOOL_NAMES = frozenset({"generate_image", "edit_uploaded_image"})


# Gợi ý sau câu trả lời
FOLLOWUPS_ENABLED = os.getenv("FOLLOWUPS_ENABLED", "true").strip().lower() not in {"0", "false", "no", "off"}
FOLLOWUP_MODEL = (os.getenv("FOLLOWUP_MODEL") or CHAT_MODEL).strip() or CHAT_MODEL
FOLLOWUP_TIMEOUT_SECONDS = _env_float("FOLLOWUP_TIMEOUT_SECONDS", 5.0, 0.1)
FOLLOWUP_MAX_USER_TOKENS = _env_int("FOLLOWUP_MAX_USER_TOKENS", 150, 1)
FOLLOWUP_MAX_ANSWER_TOKENS = _env_int("FOLLOWUP_MAX_ANSWER_TOKENS", 300, 1)
FOLLOWUP_OUTPUT_TOKENS = _env_int("FOLLOWUP_OUTPUT_TOKENS", 500, 1)
FOLLOWUP_RATE_LIMIT_MAX_RETRIES = _env_int("FOLLOWUP_RATE_LIMIT_MAX_RETRIES", 2, 0)
FOLLOWUP_MAX_PROMPT_CHARS = _env_int("FOLLOWUP_MAX_PROMPT_CHARS", 180, 1)
FOLLOWUP_TEMPERATURE = 0.2
FOLLOWUP_COUNT = 2


# Tài khoản, xác thực, cookie và email
DEFAULT_BASE_STYLE = "default"
VALID_BASE_STYLES = (DEFAULT_BASE_STYLE, "professional", "friendly", "efficient", "creative")
MAX_CUSTOM_INSTRUCTIONS_LEN = 1500
MIN_USERNAME_CHARS = 3
MIN_PASSWORD_CHARS = 6
ALLOWED_USERNAME_CHARS = frozenset(ascii_letters + digits + "_.-")
SESSION_COOKIE = "tit_session"
AUTH_CHALLENGE_COOKIE = "tit_auth_challenge"
SESSION_DAYS = 7
CHALLENGE_COOKIE_SECONDS = 15 * 60
CHALLENGE_RETENTION_SECONDS = 3600
SECRET_TOKEN_BYTES = 32
OTP_DIGITS = 6
OTP_TTL = timedelta(minutes=5)
RESEND_INTERVAL = timedelta(seconds=60)
MAX_ATTEMPTS = 5
MAX_RESENDS = 5
SMTP_PORT = 587
SMTP_TIMEOUT_SECONDS = 15
SMTP_SSL_DEFAULT = "false"


# Lịch sử chat, tìm kiếm và phân trang quản trị
TEMPORARY_CHAT_DAYS = 30
GUEST_CHAT_HOURS = 24
AUTO_TITLE_CHARS = 40
MAX_TITLE_CHARS = 100
CONVERSATION_LIST_LIMIT = 100
CHAT_HISTORY_LIMIT = 200
FIRST_PAGE = 1
ADMIN_PAGE_SIZE = 25
CONVERSATION_PAGE_SIZE = 20
MESSAGE_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
ADMIN_SEARCH_CHARS = 100
SEARCH_LIMIT = 25
MAX_SEARCH_LIMIT = 50
SEARCH_QUERY_CHARS = 120
SEARCH_SNIPPET_CHARS = 120
SEARCH_SNIPPET_MARGIN = 20
SEARCH_CANDIDATES = 250
SEARCH_OVERFETCH = 4


# Project và bộ nhớ
VALID_MEMBER_ROLES = frozenset({"editor", "chat_only"})
DEFAULT_INVITE_ROLE = "chat_only"
INVITATION_DURATIONS = (1, 3, 7, 14, 30)
DEFAULT_INVITATION_DAYS = 7
PROJECT_NAME_CHARS = 100
PROJECT_DESCRIPTION_CHARS = 500
PROJECT_INSTRUCTION_CHARS = 8000
PROJECT_MEMORY_CHARS = 2000
MAX_PROJECT_CONTEXT_CHARS = 9000
PROJECT_CONTEXT_THREADS = 12
PROJECT_CONTEXT_MESSAGES = 24
MEMORY_TOP_K = 5
MEMORY_SIMILARITY_THRESHOLD = 0.38
MEMORY_TEMPERATURE = 0.2
MEMORY_SUMMARY_TOKENS = 700
MEMORY_UPDATE_TOKENS = 800
# Socket.IO delivery currently requires one backend process.
SOCKET_IO_PATH = "/socket.io"


# Đánh giá RAG. Prompt của từng metric và các case mẫu nằm trong evaluation/rag_eval.
DATASET_NAME = "tit-rag-small-v1"
DATASET_DESCRIPTION = "Small, hand-authored Vietnamese RAG evaluation set (v1)."
DATASET_VERSION = "v1"
MAX_CASES_PER_RUN = 20
EVAL_JUDGE_TOKENS = 700
EVAL_GENERATION_TOKENS = 512
EVAL_TEMPERATURE = 0
EVAL_ATTEMPTS = 8
EVAL_MAX_WAIT_SECONDS = 65.0
EVAL_RETRY_MARGIN_SECONDS = 0.5
EVAL_MAX_SCORE = 4
EVAL_SCORE_PRECISION = 4
