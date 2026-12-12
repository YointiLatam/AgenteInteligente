-- Base de conocimiento vectorial (RAG interno). Se ejecuta al crear el volumen de Postgres.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS knowledge_embeddings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    content_chunk TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,          -- sha256 del chunk: hace idempotente la ingestión
    embedding vector(768) NOT NULL,          -- dimensión fijada por EMBEDDING_DIMENSIONS
    source_type VARCHAR(100) NOT NULL,       -- 'product_catalog', 'faq', 'policy_doc'
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (source_type, content_hash)
);

-- Índice HNSW para similitud de coseno
CREATE INDEX IF NOT EXISTS idx_knowledge_embeddings_hnsw
    ON knowledge_embeddings USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
