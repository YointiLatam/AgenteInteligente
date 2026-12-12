def _split_long(paragraph: str, size: int) -> list[str]:
    """Parte un párrafo que no cabe en un chunk, cortando en límites de palabra."""
    pieces, current = [], ""
    for word in paragraph.split():
        if current and len(current) + 1 + len(word) > size:
            pieces.append(current)
            current = ""
        current = f"{current} {word}".strip()
    return [*pieces, current] if current else pieces


def _tail(chunk: str, overlap: int) -> str:
    """Últimos `overlap` caracteres del chunk, sin cortar una palabra por la mitad."""
    if overlap == 0 or len(chunk) <= overlap:
        return chunk if overlap else ""
    tail = chunk[-overlap:]
    return tail.split(" ", 1)[1] if " " in tail else tail


def chunk_text(text: str, size: int = 1000, overlap: int = 150) -> list[str]:
    """Divide `text` en chunks de hasta `size` caracteres respetando párrafos.

    Cada chunk repite el final del anterior (`overlap`) para no perder contexto en los cortes.
    """
    if overlap >= size:
        raise ValueError("overlap debe ser menor que size")

    units: list[str] = []
    for paragraph in (p.strip() for p in text.split("\n\n")):
        if paragraph:
            units.extend(_split_long(paragraph, size) if len(paragraph) > size else [paragraph])

    chunks: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}\n\n{unit}" if current else unit
        if current and len(candidate) > size:
            chunks.append(current)
            current = f"{_tail(current, overlap)} {unit}".strip()
            if len(current) > size:  # el solapamiento no cabe junto a la unidad
                current = unit
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks
