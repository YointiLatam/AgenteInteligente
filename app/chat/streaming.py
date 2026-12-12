"""Troceado de una respuesta ya validada para enviarla en fragmentos."""

import re

_CHUNK = re.compile(r"\S+\s*|\s+")


def chunk_text(text: str) -> list[str]:
    """Fragmentos por palabra que, concatenados, reproducen el texto exacto."""
    return _CHUNK.findall(text)
