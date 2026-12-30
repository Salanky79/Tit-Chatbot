"""Real OpenAI/LangChain serialization over a local, synthetic HTTP transport."""

from contextlib import contextmanager
import os
from unittest.mock import patch

import httpx

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from services.llm import client


def response_body(text: str, *, output: list | None = None) -> dict:
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 0,
        "status": "completed",
        "model": "gpt-6-luna",
        "error": None,
        "incomplete_details": None,
        "output": output if output is not None else [{
            "id": "msg_test", "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }],
        "usage": {
            "input_tokens": 30, "output_tokens": 10, "total_tokens": 40,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 5},
        },
    }


@contextmanager
def openai_transport(handler):
    """Intercept requests before any network access or real key is involved."""
    model_class = client.ChatOpenAI
    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        with patch.object(client, "ChatOpenAI", side_effect=lambda **kwargs: model_class(
            **kwargs, api_key="test-only-not-a-real-key", http_client=http,
        )):
            yield
