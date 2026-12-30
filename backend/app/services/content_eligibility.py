"""Shared safeguards for excluding synthetic and non-institutional content."""

import re
from typing import Any


_SYNTHETIC_MARKERS = re.compile(
    r"(?:\bsynthetic\b|(?:^|[^a-z0-9])e2e(?:[^a-z0-9]|$)|\btest\s+(?:document|fixture|data|record)\b|"
    r"production\s+e2e\s+verification|smart[_ -]upload[_ -]test)",
    re.IGNORECASE,
)


def is_synthetic_content(*values: Any) -> bool:
    """Return true for explicitly labelled test data, avoiding generic 'test' matches."""
    return any(_SYNTHETIC_MARKERS.search(str(value or "")) for value in values)


def is_chunk_retrieval_eligible(chunk: Any) -> bool:
    """Require an active published/approved chunk with no synthetic or stale flags."""
    metadata = chunk.chunk_metadata or {}
    if metadata.get("retrieval_eligible") is False or metadata.get("is_synthetic") is True:
        return False
    if metadata.get("is_stale") is True or metadata.get("superseded") is True:
        return False
    return not is_synthetic_content(
        chunk.chunk_text,
        chunk.heading,
        metadata.get("original_filename"),
        metadata.get("document_title"),
        metadata.get("classification"),
        metadata.get("content_classification"),
    )
