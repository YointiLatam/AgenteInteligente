"""Uso: python -m app.ingestion ruta.txt --source-type faq"""

import argparse
from pathlib import Path

import psycopg

from app.ingestion.embeddings import GeminiEmbedder
from app.ingestion.pipeline import ingest_text
from app.ingestion.settings import get_ingestion_settings
from app.ingestion.store import PgKnowledgeStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingesta un documento en la base vectorial")
    parser.add_argument("path", type=Path)
    parser.add_argument("--source-type", required=True, help="faq, policy_doc, product_catalog...")
    args = parser.parse_args()

    settings = get_ingestion_settings()
    if settings.gemini_api_key is None:
        parser.error("Falta GEMINI_API_KEY en el entorno o en .env")

    embedder = GeminiEmbedder(
        settings.gemini_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_dimensions,
    )
    with psycopg.connect(settings.database_url) as connection:
        inserted = ingest_text(
            args.path.read_text(encoding="utf-8"),
            args.source_type,
            embedder,
            PgKnowledgeStore(connection),
            metadata={"file": args.path.name},
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
        )
    print(f"{inserted} chunks nuevos guardados desde {args.path.name}")


if __name__ == "__main__":
    main()
