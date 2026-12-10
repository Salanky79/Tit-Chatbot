"""Adapt the public LangChain selector hook to the existing custom LangGraph."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from langchain.agents.middleware import LLMToolSelectorMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import HumanMessage
from langchain_groq import ChatGroq

import config as cfg
from prompts.tool_selection import TOOL_SELECTION_PROMPT
from services.agent_policy import ToolPolicy, TurnRuntime, eligible_tools, with_dependencies


class ToolSelectionError(RuntimeError):
    """No main-model execution is allowed after a failed selection."""


class SelectorChatGroq(ChatGroq):
    """Use Groq's JSON-schema transport instead of a forced synthetic function call."""

    def with_structured_output(self, schema: dict[str, Any], **kwargs: Any):
        # The middleware supplies a TypedDict schema. Groq strict mode requires a
        # closed object; preserve its tool-name enum and per-tool descriptions.
        closed_schema = deepcopy(schema)
        closed_schema["additionalProperties"] = False
        closed_schema["required"] = list(closed_schema.get("properties", {}))
        return super().with_structured_output(
            closed_schema, method="json_schema", strict=True, **kwargs,
        )


def select_turn_tools(turn: TurnRuntime, tools: list, model_name: str) -> ToolPolicy:
    """One isolated selector call; capture its public filtered request without calling the main LLM."""
    try:
        candidates = eligible_tools(tools, turn)
        if not candidates:
            return ToolPolicy(frozenset())
        # Keep internal selection output out of SSE; provider retries cannot open tools.
        model = SelectorChatGroq(
            model=model_name, temperature=0, streaming=False,
            timeout=cfg.TOOL_SELECTOR_TIMEOUT_SECONDS, max_retries=0,
        )
        selector = LLMToolSelectorMiddleware(
            model=model, system_prompt=TOOL_SELECTION_PROMPT, max_tools=None, always_include=[],
        )
        captured: list[str] | None = None

        def capture(request: ModelRequest) -> ModelResponse:
            nonlocal captured
            captured = [tool.name for tool in request.tools]
            return ModelResponse(result=[])

        selector.wrap_model_call(ModelRequest(
            model=model, messages=[HumanMessage(content=turn.user_message)], tools=candidates,
        ), capture)
        if captured is None:
            raise ValueError("Selector did not return a filtered request")
        allowed = with_dependencies(set(captured), {tool.name for tool in candidates})
        return ToolPolicy(allowed)
    except Exception as exc:
        # Do not echo malformed provider output: it may contain user/source text.
        raise ToolSelectionError("Tool selection failed") from exc
