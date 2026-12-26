"""Output budgets for already retrieved query rows."""

import json

from .sdk import BromError, encode


def bounded_preview(rows, *, max_rows=100, max_bytes=64000):
    """Return a JSON object whose compact UTF-8 encoding fits the byte budget."""
    if max_rows < 0 or max_bytes < 1:
        raise BromError("INVALID_LIMIT", "Row limit must be nonnegative and byte limit positive")

    def envelope(count):
        return {
            "returned_rows": count, "total_rows": len(rows),
            "truncated": count < len(rows), "server_limit_applied": False,
            "rows": [],
        }

    def size(value):
        return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))

    if size(envelope(0)) > max_bytes:
        raise BromError("INVALID_LIMIT", "Byte limit is too small for the result summary")
    selected = []
    row_bytes = 0
    for row in rows[:max_rows]:
        encoded = encode(row)
        candidate_bytes = row_bytes + size(encoded) + bool(selected)
        if size(envelope(len(selected) + 1)) + candidate_bytes > max_bytes:
            break
        selected.append(encoded)
        row_bytes = candidate_bytes
    result = envelope(len(selected))
    result["rows"] = selected
    return result
