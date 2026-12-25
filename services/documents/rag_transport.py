"""Authentication and transport settings shared by the two local processes."""

import os
import secrets
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile

import config as cfg


@lru_cache(maxsize=1)
def service_token() -> str:
    configured = os.getenv("RAG_SERVICE_TOKEN")
    if configured:
        return configured
    path = cfg.PROJECT_DIR / ".cache" / "rag-service.token"
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(secrets.token_hex(32).encode("ascii"))
        try:
            # Atomic creation, including simultaneous first starts on Windows.
            os.link(temporary, path)
        except FileExistsError:
            pass
        finally:
            temporary.unlink(missing_ok=True)
    return path.read_text(encoding="ascii").strip()


class RagUnavailable(RuntimeError):
    """The independent service could not confirm a result."""
