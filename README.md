# Agente Inteligente

Agente autónomo basado en la **Arquitectura 2** (LangGraph + PostgreSQL + integraciones).
Este repositorio contiene el API Gateway (FastAPI) y las herramientas de integración.

## Requisitos

- Python 3.12 a 3.15 y [Poetry](https://python-poetry.org/) 2.x
- Docker y Docker Compose

## Desarrollo local

```bash
poetry install
poetry run uvicorn app.main:app --reload
poetry run pytest
poetry run ruff check .
```

## Demo local con un solo comando

Requiere PostgreSQL 18 con pgvector (`brew install postgresql@18 pgvector`), Node y `poetry install`.
Usa un clúster propio en `.localdb/` (puerto 5433, base `agente`); no toca otro PostgreSQL.

```bash
scripts/demo.sh setup   # base, esquema, datos de demo y .env (se puede repetir)
scripts/demo.sh start   # además levanta la API (:8000) y la página del widget (:5500)
scripts/demo.sh stop
```

`start` imprime la página de demo (http://localhost:5500), el panel
(http://localhost:8000/admin/ui) y la API key de demo.

- Si no existe `.env`, se genera con secretos aleatorios. Nunca se sobrescribe y no se versiona.
- Con `GEMINI_API_KEY` (en `.env` o en el entorno de la terminal), `setup` y `start` ejecutan la
  ingesta de conocimiento, que **llama a la API de Gemini**. Para evitarlo:
  `GEMINI_API_KEY= scripts/demo.sh start`.
- La demo fuerza `DATABASE_URL` a `127.0.0.1:5433` aunque `.env` diga otra cosa.
- Para otra ruta de PostgreSQL: `PGBIN=/ruta/bin scripts/demo.sh setup`.
- Para empezar de cero: `scripts/demo.sh stop` y borra `.localdb/`.

El esquema por sí solo se aplica con `python -m app.db` sobre `DATABASE_URL` (ver
[deploy/README.md](deploy/README.md)).

## Con Docker

```bash
docker compose up --build
curl http://localhost:8000/health
```

## Convenciones

- Cada archivo de `app/api/routes/` que exponga un `router` se registra automáticamente.
- Commits en español con [Conventional Commits](https://www.conventionalcommits.org/es/).
- Pull requests pequeños (menos de 400 líneas) y encadenados.

## Documentación

- [Referencia técnica de la API](guias/api.md)
- [Guía de integración del widget](guias/integracion-widget.md)
