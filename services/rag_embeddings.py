"""Shared BGE-M3 loader and input validation for RAG and long-term memory."""

from langchain_core.embeddings import Embeddings
from threading import RLock

import config as cfg

_embeddings = None
_model_lock = RLock()


def get_embeddings() -> "CheckedEmbeddings":
    """Load one encoder per process, using the persistent local cache first."""
    global _embeddings
    with _model_lock:
        if _embeddings is None:
            from langchain_huggingface import HuggingFaceEmbeddings
            options = dict(model_name=cfg.EMBEDDING_MODEL, cache_folder=cfg.EMBEDDING_CACHE_DIR,
                           encode_kwargs={"normalize_embeddings": True, "batch_size": cfg.EMBEDDING_BATCH_SIZE})
            model_options = {"device": cfg.EMBEDDING_DEVICE, "revision": cfg.EMBEDDING_REVISION}
            try:
                backend = HuggingFaceEmbeddings(**options, model_kwargs={**model_options, "local_files_only": True})
            except OSError:
                backend = HuggingFaceEmbeddings(**options, model_kwargs=model_options)
            _embeddings = CheckedEmbeddings(backend)
    return _embeddings


class CheckedEmbeddings(Embeddings):
    """Keep the tokenizer and encoder together for documents and queries."""

    def __init__(self, backend):
        self.backend = backend

    def validate(self, texts: list[str]) -> None:
        model = self.backend._client
        limit = min(cfg.EMBEDDING_MAX_INPUT_TOKENS, model.max_seq_length)
        for text in texts:
            count = len(model.tokenizer.encode(text, add_special_tokens=True, truncation=False))
            if count > limit:
                raise ValueError(
                    f"Embedding input has {count} tokens; the limit is {limit}. "
                    "Shorten the input before embedding; no text was truncated."
                )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.validate(texts)
        return self.backend.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        self.validate([text])
        return self.backend.embed_query(text)
