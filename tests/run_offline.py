"""Run application tests with dummy credentials and outbound HTTP blocked.

Usage: python -m tests.run_offline [tests.test_module ...]
The evaluation harness and its dependent test module are intentionally excluded.
"""

import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch


def main() -> int:
    os.environ.update({
        "OPENAI_API_KEY": "offline-test-key-not-a-real-key",
        "GROQ_API_KEY": "offline-test-key-not-a-real-key",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "HF_HUB_OFFLINE": "1",
        "TESTING": "1",
    })
    modules = sys.argv[1:] or [
        f"tests.{path.stem}" for path in sorted(Path(__file__).parent.glob("test_*.py"))
        if path.stem != "test_prompt_injection"
    ]
    if any(not name.startswith("tests.") or name == "tests.test_prompt_injection" for name in modules):
        raise SystemExit("Only application test modules independent of evaluation are supported.")
    with ExitStack() as guards:
        for library in ("httpx", "httpx2"):
            # Block real network transports while allowing TestClient's in-process transport.
            guards.enter_context(patch(
                f"{library}.HTTPTransport.handle_request",
                side_effect=AssertionError("Offline tests forbid outbound HTTP requests."),
            ))
            guards.enter_context(patch(
                f"{library}.AsyncHTTPTransport.handle_async_request",
                side_effect=AssertionError("Offline tests forbid outbound HTTP requests."),
            ))
        guards.enter_context(patch(
            "requests.sessions.Session.send",
            side_effect=AssertionError("Offline tests forbid outbound HTTP requests."),
        ))
        guards.enter_context(patch(
            "storage.mongo_client.get_client",
            side_effect=AssertionError("Offline tests must mock the application database."),
        ))
        suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
