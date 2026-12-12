import hashlib
from dataclasses import dataclass, field
from typing import Protocol

from psycopg import Connection
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Chunk:
    content: str
    embedding: list[float]
    source_type: str
    metadata: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.content.encode()).hexdigest()


class KnowledgeStore(Protocol):
    def add(self, chunks: list[Chunk]) -> int: ...


def to_vector_literal(embedding: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in embedding) + "]"


class PgKnowledgeStore:
    """Guarda chunks en `knowledge_embeddings`; los repetidos (mismo hash) se ignoran."""

    _INSERT = """
        INSERT INTO knowledge_embeddings
            (content_chunk, content_hash, embedding, source_type, metadata)
        VALUES (%s, %s, %s::vector, %s, %s)
        ON CONFLICT (source_type, content_hash) DO NOTHING
    """

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add(self, chunks: list[Chunk]) -> int:
        rows = [
            (
                c.content,
                c.content_hash,
                to_vector_literal(c.embedding),
                c.source_type,
                Jsonb(c.metadata),
            )
            for c in chunks
        ]
        with self._connection.cursor() as cursor:
            cursor.executemany(self._INSERT, rows, returning=False)
            inserted = cursor.rowcount
        self._connection.commit()
        return inserted
