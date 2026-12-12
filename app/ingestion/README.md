# Pipeline de ingestión

```bash
docker compose -f docker-compose.yml -f db/compose.yml up -d db
poetry run python -m app.ingestion manual.txt --source-type faq
```

Flujo: texto → `chunk_text` (párrafos, 1000 caracteres, solape de 150) → `GeminiEmbedder`
(lotes de 100) → `PgKnowledgeStore` (tabla `knowledge_embeddings`, índice HNSW por coseno).

## Decisiones

- **`gemini-embedding-001` en lugar de `text-embedding-004`**: Google retiró el segundo. Se pide
  `outputDimensionality=768` para conservar la columna `vector(768)` del diseño original. El
  modelo y la dimensión son configurables (`EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`); si cambia
  la dimensión hay que migrar la columna y re-vectorizar todo el corpus.
- **Ingestión idempotente**: `content_hash` (SHA-256) + `UNIQUE (source_type, content_hash)`;
  volver a ingerir un documento no duplica filas.
- **`gen_random_uuid()`** (nativo desde Postgres 13) en lugar de la extensión `uuid-ossp`.
- Los textos se vectorizan con `taskType=RETRIEVAL_DOCUMENT`; las consultas del nodo RAG
  (Sprint 2) deben usar `RETRIEVAL_QUERY`.
- El almacenamiento SQL se probará contra Postgres real cuando exista el CI del Sprint 5; hoy
  las pruebas usan dobles para embedder y store.
