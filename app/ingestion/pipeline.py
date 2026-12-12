from app.ingestion.chunking import chunk_text
from app.ingestion.embeddings import Embedder
from app.ingestion.store import Chunk, KnowledgeStore


def ingest_text(
    text: str,
    source_type: str,
    embedder: Embedder,
    store: KnowledgeStore,
    metadata: dict | None = None,
    chunk_size: int = 1000,
    chunk_overlap: int = 150,
) -> int:
    """Divide, vectoriza y guarda `text`. Devuelve cuántos chunks nuevos se insertaron."""
    pieces = chunk_text(text, chunk_size, chunk_overlap)
    if not pieces:
        return 0
    vectors = embedder.embed(pieces)
    chunks = [
        Chunk(p, v, source_type, metadata or {}) for p, v in zip(pieces, vectors, strict=True)
    ]
    return store.add(chunks)
