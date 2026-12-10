
import config as cfg
from config import (SUMMARY_DIRECT_RETURN, SUMMARY_TOOL_NAME, DEFAULT_MODEL, CHAT_RATE_LIMIT_MAX_RETRIES, ALLOWED_MODELS)
import os
from collections.abc import Iterable
from typing import Annotated, Any
from typing_extensions import TypedDict

from dotenv import load_dotenv
import certifi                  # Cung cấp chứng chỉ SSL/TLS chuẩn để verify HTTPS an toàn

load_dotenv()

# Trỏ chứng chỉ SSL đến file chứng chỉ của certifi để tránh lỗi SSL khi gọi API bên ngoài
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

from langchain_groq import ChatGroq
from langchain_core.callbacks import BaseCallbackHandler
# Định dạng tin nhắn hệ thống (System Prompt) cho mô hình
from langchain_core.messages import SystemMessage, BaseMessage, AIMessage, ToolMessage
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
# ToolNode: Node chạy các công cụ; tools_condition: Điều kiện rẽ nhánh kiểm tra xem LLM có gọi tool không
from langgraph.prebuilt import ToolNode, tools_condition
# MongoDBSaver: Lưu trạng thái và lịch sử hội thoại vào MongoDB để duy trì ngữ cảnh nhiều lượt chat
from langgraph.checkpoint.mongodb import MongoDBSaver
from storage.mongo_client import get_client
from prompts.agent import SYSTEM_PROMPT
from prompts.personalization import BASE_STYLE_PROMPTS, build_personalization_prompt_suffix
from tools import tools, SUMMARY_RESULT_PREFIX, SUMMARY_RESULT_PREFIX_VI
from agent_tools.context import (
    SUMMARY_ERROR_PREFIX,
    get_current_personalization,
    get_current_project_context,
    get_current_project_instructions,
    is_project_chat,
)
from services.context_manager import prepare_context_for_llm
from services.agent_policy import guard_tool_call
from services.tool_selection import ToolSelectionError, select_turn_tools
from services.i18n import gettext
from agent_tools.context import get_current_agent_runtime
from services.token_limit_handler import invoke_with_rate_limit_retry
from utils.usage_logging import log_token_usage



# =============================================================================
# 01. Trạng thái đồ thị và theo dõi output
# =============================================================================

class AgentState(TypedDict, total=False):
    """Trạng thái hội thoại mở rộng cho Agentic Chatbot:

    - messages: Danh sách tin nhắn trò chuyện được cộng dồn (add_messages).
    - conversation_summary: Ghi chú cũ trong checkpoint, được giữ để tương thích.
    """
    # Lịch sử được lưu đầy đủ; context_manager chọn lượt cần gửi ở mỗi lần gọi model.
    messages: Annotated[list[BaseMessage], add_messages]
    conversation_summary: str

# kiểm tra nếu chưa in ra chữ nào thì mới chạy lại tư đầu
class _OutputStartedTracker(BaseCallbackHandler):
    """Track streamed model output (text or reasoning) so a late failure cannot replay visible tokens."""

    def __init__(self) -> None:
        self.output_started = False

    # gom tất cả các tham số truyền theo tên (key=value) còn lại vào thành một dict tên là kwargs
    def on_llm_new_token(self, token: str, **kwargs: Any) -> None:
        if token: # khi llm chưa in ra token => suy luận
            self.output_started = True
            return
        chunk = kwargs.get("chunk")
        msg = getattr(chunk, "message", None) # lấy message từ chunk nếu có, để check reasoning_content/reasoning
        additional_kwargs = getattr(msg, "additional_kwargs", None) or {}
        if additional_kwargs.get("reasoning_content") or additional_kwargs.get("reasoning"):
            self.output_started = True



# =============================================================================
# 02. Dọn checkpoint theo cuộc trò chuyện
# =============================================================================

def delete_user_checkpoints(thread_ids: Iterable[str]) -> int:
    """Xóa checkpoint LangGraph thuộc danh sách thread của user."""
    unique_thread_ids = dict.fromkeys(thread_id for thread_id in thread_ids if thread_id)
    if not unique_thread_ids:
        return 0

    checkpointer = MongoDBSaver(
        client=get_client(),
        db_name=os.getenv("MONGODB_CHECKPOINT_DB", cfg.CHECKPOINT_DATABASE),
    )
    for thread_id in unique_thread_ids:
        checkpointer.delete_thread(thread_id)
    return len(unique_thread_ids)


# =============================================================================
# 03. Định tuyến và trả kết quả tóm tắt
# =============================================================================

def _summary_tool_results(state: AgentState) -> list[ToolMessage]:
    """Read summary outcomes only from the most recent tool batch."""
    results = []
    for message in reversed(state.get("messages", [])):
        if not isinstance(message, ToolMessage):
            break
        if message.name == SUMMARY_TOOL_NAME and not (
            isinstance(message.artifact, dict) and message.artifact.get("kind") == "tool_policy_denial"
        ):
            results.append(message)
    return list(reversed(results))


def _summary_status(message: ToolMessage) -> str | None:
    artifact = message.artifact
    if isinstance(artifact, dict) and artifact.get("kind") == "document_summary":
        return artifact.get("status")
    # Compatibility with older persisted tool messages.
    if isinstance(message.content, str):
        if message.content.startswith(SUMMARY_ERROR_PREFIX):
            return "error"
        if message.content.startswith((SUMMARY_RESULT_PREFIX, SUMMARY_RESULT_PREFIX_VI)):
            return "completed"
    return None


def route_after_tools(state: AgentState) -> str:
    recent = []
    for message in reversed(state.get("messages", [])):
        if not isinstance(message, ToolMessage):
            break
        recent.append(message)
    if recent and all(isinstance(message.artifact, dict) and
                      message.artifact.get("kind") == "tool_policy_denial" for message in recent):
        return "emit_policy"
    images = _image_tool_results(state)
    if images:
        # A mixed batch still needs the agent to answer its other tool results.
        recent = []
        for message in reversed(state.get("messages", [])):
            if not isinstance(message, ToolMessage):
                break
            recent.append(message)
        return "emit_image" if len(images) == len(recent) else "chatbot"
    results = _summary_tool_results(state)
    # Failures and clarification must not start an automatic retry loop.
    if any(_summary_status(message) in {"error", "clarification"} for message in results):
        return "emit_summary"
    if SUMMARY_DIRECT_RETURN and results and all(
        _summary_status(message) in {"completed", "partial"} for message in results
    ):
        return "emit_summary"
    return "chatbot"


def emit_summary_node(state: AgentState) -> dict[str, list[AIMessage]]:
    """Deliver tool outcomes verbatim and keep them available for follow-up turns."""
    results = _summary_tool_results(state)
    return {"messages": [AIMessage(content="\n\n".join(str(message.content) for message in results))]}


def _image_tool_results(state: AgentState) -> list[ToolMessage]:
    """Read image outcomes from the latest batch, never from an earlier turn."""
    results = []
    for message in reversed(state.get("messages", [])):
        if not isinstance(message, ToolMessage):
            break
        if message.name in cfg.IMAGE_TOOL_NAMES and not (
            isinstance(message.artifact, dict) and message.artifact.get("kind") == "tool_policy_denial"
        ):
            results.append(message)
    return list(reversed(results))


def emit_image_node(state: AgentState) -> dict[str, list[AIMessage]]:
    """Return the server's image links or terminal notice without another LLM call."""
    return {"messages": [AIMessage(content="\n\n".join(
        str(message.content) for message in _image_tool_results(state)
    ))]}


def emit_policy_node(state: AgentState) -> dict[str, list[AIMessage]]:
    """End an entirely denied batch without a retry loop or raw internal metadata."""
    return {"messages": [AIMessage(content=gettext(
        "The requested tools are unavailable for this turn. Please clarify the action you want."
    ))]}


# =============================================================================
# 04. Lựa chọn và cấu hình model
# =============================================================================

def normalize_model_name(model_name: str | None) -> str:
    """
    HÀM 1: CHUẨN HÓA VÀ KIỂM TRA TÊN MODEL (Validation & Fallback)
    - Tác dụng:
      + Nhận tên model mà người dùng / frontend truyền lên.
      + Loại bỏ khoảng trắng thừa.
      + Kiểm tra xem model có nằm trong danh sách cho phép (ALLOWED_MODELS) hay không.
      + Nếu không truyền hoặc tên model không hợp lệ, tự động fallback về DEFAULT_MODEL để tránh gây lỗi hệ thống.
    """

    if not model_name:
        return DEFAULT_MODEL

    model_name = model_name.strip()

    if model_name not in ALLOWED_MODELS:
        return DEFAULT_MODEL

    return model_name


# bật streaming reasoning cho các model Groq, tránh lỗi 400 khi reasoning quá dài
# xây dựng format reasoning kwargs cho từng model Groq
def _build_reasoning_kwargs(model_name: str) -> dict[str, Any]:
    """Tạo tham số reasoning phù hợp với từng dòng model Groq (tránh lỗi 400)."""
    kwargs: dict[str, Any] = {}
    effort = os.getenv("GROQ_REASONING_EFFORT", "").strip().lower()
    if model_name.startswith("openai/gpt-oss"):
        # Nhóm gpt-oss tự stream delta.reasoning và nhận tham số reasoning_effort.
        if effort in {"low", "medium", "high"}:
            kwargs["reasoning_effort"] = effort
    elif model_name.startswith("qwen/"):
        # Nhóm Qwen tách reasoning sang additional_kwargs.reasoning_content khi đặt parsed.
        kwargs["reasoning_format"] = os.getenv("GROQ_REASONING_FORMAT", cfg.DEFAULT_REASONING_FORMAT).strip() or cfg.DEFAULT_REASONING_FORMAT
    return kwargs



# =============================================================================
# 05. Xây dựng đồ thị agent
# =============================================================================

def build_agent(model_name: str, plugin_names: tuple[str, ...] = ()) -> Any:
    """
    HÀM 2: KHỞI TẠO VÀ BIÊN DỊCH AGENT CHO MỘT MODEL CỤ THỂ (LangGraph Agent Builder)
    - Tác dụng:
      + Tạo kết nối với mô hình GROQ đã chọn thông qua ChatGroq.
      + Gắn (bind) danh sách các công cụ (tools) vào model để mô hình biết nó có thể gọi tool nào.
      + Xây dựng đồ thị trạng thái hội thoại (StateGraph):
        * chatbot_node: Node tiếp nhận tin nhắn, ghép System Prompt và gọi LLM trả lời hoặc yêu cầu gọi tool.
        * tool_node: Node tiếp nhận lệnh và thực thi các tool khi chatbot_node yêu cầu.
        * Luồng chạy: START -> chatbot -> kiểm tra tools_condition:
          - Nếu cần gọi tool -> chuyển sang node 'tools' -> chạy xong quay về 'chatbot' để tổng hợp câu trả lời.
          - Nếu không cần gọi tool -> kết thúc lượt xử lý.
      + Thiết lập MongoDBSaver để lưu trạng thái phiên chat (checkpoint/memory) vào MongoDB.
      + Trả về workflow đã được compile sẵn sàng hoạt động.
    """

    # Đảm bảo tên model luôn hợp lệ
    selected_model = normalize_model_name(model_name)

    llm = ChatGroq(
        model=selected_model,
        temperature=cfg.CHAT_TEMPERATURE,    # Giảm tính sáng tạo ngẫu nhiên, ưu tiên câu trả lời chính xác, bám sát sự thật
        streaming=True,     # Hỗ trợ stream phản hồi theo thời gian thực về giao diện
        **_build_reasoning_kwargs(selected_model),
    )

    # Khai báo các công cụ (tools) cho mô hình để LLM có thể chủ động kích hoạt Function Calling
    active_tools = list(tools)
    if plugin_names:
        from agent_tools.notion import TOOLS
        active_tools.extend(TOOLS[name] for name in plugin_names)
    def select_tools_node(state: AgentState) -> dict:
        turn = get_current_agent_runtime()
        if turn is None:
            raise ToolSelectionError("Missing request runtime")
        if turn.policy is None:
            turn.policy = select_turn_tools(turn, active_tools, selected_model)
        return {}

    def chatbot_node(state: AgentState) -> dict[str, Any]:
        """
        Chọn các lượt hội thoại hoàn chỉnh cần thiết, bỏ tool results cũ,
        rồi giới hạn prompt theo ngân sách cấu hình trước khi gọi LLM.
        """
        existing_summary = state.get("conversation_summary", "")

        dynamic_system_prompt = SYSTEM_PROMPT
        references = []
        if plugin_names:
            dynamic_system_prompt += (
                "\nNotion tools prepare a draft for this user. Ask for the destination page link "
                "if it is missing. Report the draft as awaiting confirmation in Plugins."
            )
        if is_project_chat():
            # Trong Project: chỉ áp dụng Project Instructions & Context, cách ly hoàn toàn với Personalization cá nhân.
            instructions = get_current_project_instructions().strip()
            project_context = get_current_project_context().strip()
            if instructions:
                references.append(("project_preferences", instructions))
            if project_context:
                references.append(("project_context", project_context))
        else:
            # Ngoài Project (chat cá nhân): áp dụng Base style & tone (~12-20 tokens) và Custom Instructions của user.
            personalization = get_current_personalization()
            dynamic_system_prompt += build_personalization_prompt_suffix(
                personalization.get("base_style"),
                None,
            )
            if personalization.get("custom_instructions"):
                references.append(("user_preferences", personalization["custom_instructions"]))

        turn = get_current_agent_runtime()
        if turn is None or turn.policy is None:
            raise ToolSelectionError("Missing selected tool policy")
        selected_tools = [tool for tool in active_tools if tool.name in turn.policy.allowed_names]
        llm_with_tools = llm.bind_tools(selected_tools) if selected_tools else llm

        final_messages, updated_summary = prepare_context_for_llm(
            messages=state.get("messages", []),
            system_prompt=dynamic_system_prompt,
            tools=selected_tools,
            existing_summary=existing_summary,
            model_name=selected_model,
            references=references,
        )

        output_tracker = _OutputStartedTracker()
        response = invoke_with_rate_limit_retry(
            lambda: llm_with_tools.invoke(
                final_messages,
                config={"callbacks": [output_tracker]}, # callback để theo dõi xem LLM đã in ra token hay reasoning chưa, tránh retry khi đã in ra
            ),
            max_retries=CHAT_RATE_LIMIT_MAX_RETRIES,
            operation=f"Chatbot ({selected_model})",
            can_retry=lambda: not output_tracker.output_started,
        )

        task_desc = "Tool Call Request" if getattr(response, "tool_calls", None) else "Chatbot Answer"
        log_token_usage(selected_model, task_desc, response)

        # Mixed batches can include search/summary results. Preserve their answer
        # while ensuring the server-confirmed image links are not omitted.
        if not getattr(response, "tool_calls", None) and isinstance(response.content, str):
            for message in _image_tool_results(state):
                artifact = message.artifact or {}
                if artifact.get("status") == "completed" and artifact.get("url") not in response.content:
                    response.content += "\n\n" + str(message.content)

        return {
            "messages": [response],
            "conversation_summary": updated_summary,
        }

    # Node phụ trách thực thi các tool khi mô hình yêu cầu
    tool_node = ToolNode(active_tools, wrap_tool_call=guard_tool_call)

    # Khởi tạo đồ thị trạng thái quản lý AgentState
    workflow = StateGraph(AgentState)

    # Đăng ký các node vào đồ thị
    workflow.add_node("chatbot", chatbot_node)
    workflow.add_node("select_tools", select_tools_node)
    workflow.add_node("tools", tool_node)
    workflow.add_node("emit_summary", emit_summary_node)
    workflow.add_node("emit_image", emit_image_node)
    workflow.add_node("emit_policy", emit_policy_node)

    # Thiết lập luồng di chuyển giữa các node:
    # 1. Bắt đầu từ START -> đi vào node 'chatbot'
    workflow.add_edge(START, "select_tools")
    workflow.add_edge("select_tools", "chatbot")
    # 2. Điều kiện rẽ nhánh: nếu LLM yêu cầu gọi tool -> chuyển sang node 'tools', nếu không -> kết thúc lượt
    workflow.add_conditional_edges("chatbot", tools_condition) # mac dinh tim node ten la tools
    # 3. Sau khi node 'tools' chạy xong -> trả kết quả về lại node 'chatbot' để LLM đọc và trả lời người dùng.
    #    Riêng tool tóm tắt tài liệu: trả thẳng bản tóm tắt (emit_summary -> END), khỏi gọi LLM lần nữa.
    workflow.add_conditional_edges(
        "tools", route_after_tools,
        {"chatbot": "chatbot", "emit_summary": "emit_summary", "emit_image": "emit_image",
         "emit_policy": "emit_policy"}
    )
    workflow.add_edge("emit_summary", END)
    workflow.add_edge("emit_image", END)
    workflow.add_edge("emit_policy", END)

    # Lấy MongoDB client singleton từ mongo_client để tái sử dụng kết nối
    mongo_client = get_client()

    # Tên database riêng cho LangGraph checkpoints (tách biệt với data chính)
    checkpoint_db_name = os.getenv("MONGODB_CHECKPOINT_DB", cfg.CHECKPOINT_DATABASE)

    # Tạo checkpointer dùng MongoDB để lưu và khôi phục trạng thái cuộc trò chuyện theo session
    checkpointer = MongoDBSaver(
        client=mongo_client,
        db_name=checkpoint_db_name,
    )

    # Biên dịch đồ thị luồng làm việc thành runnable agent có gắn bộ nhớ checkpoint
    return workflow.compile(checkpointer=checkpointer)


# Bộ nhớ đệm (Cache) lưu trữ các agent đã được khởi tạo để tái sử dụng, tránh tạo lại nhiều lần gây tốn tài nguyên
_AGENT_CACHE: dict[tuple[str, tuple[str, ...]], Any] = {}



# =============================================================================
# 06. Cache và cung cấp agent
# =============================================================================

def get_agent(model_name: str | None = None, plugin_names: tuple[str, ...] = ()) -> Any:
    """Reuse a graph by model and exposed tools. Account credentials belong to the request."""

    selected_model = normalize_model_name(model_name)

    key = (selected_model, tuple(sorted(set(plugin_names))))
    if key not in _AGENT_CACHE:
        _AGENT_CACHE[key] = build_agent(*key)

    return _AGENT_CACHE[key]
