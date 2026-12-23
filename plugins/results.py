"""Read MCP content once while preserving structured data and extra text."""
import json
import hashlib


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def payload(result):
    texts = "\n".join(block.get("text", "") for block in result.get("content", []) if block.get("type") == "text").strip()
    try:
        parsed = json.loads(texts)
    except ValueError:
        parsed = texts
    structured = result.get("structuredContent")
    if structured is None or structured == parsed:
        return parsed
    return {"data": structured, "text": parsed} if texts else structured
