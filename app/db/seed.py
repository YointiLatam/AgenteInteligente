"""Demo data for the local database. All values are fictitious."""

from __future__ import annotations

import psycopg

from app.db.bootstrap import SCHEMA, require_loopback

DEMO_USER = "demo"

_DOCUMENT_COLUMNS = (
    "cod_contribuyente",
    "cod_ficha",
    "partida_electronica",
    "zona_registral_numero",
    "zona_registral_sede",
    "file_ficha",
    "cod_luz",
    "file_luz",
    "cod_agua",
    "file_agua",
)

DEMO_DOCUMENTS = (
    ("CONT-0001", "FICHA-0001", "P-11000001", "IX", "Lima", "ficha-0001.pdf",
     "LUZ-900001", "luz-0001.pdf", "AGUA-700001", "agua-0001.pdf"),
    ("CONT-0002", "FICHA-0002", "P-11000002", "XII", "Arequipa", "ficha-0002.pdf",
     "LUZ-900002", "luz-0002.pdf", "AGUA-700002", "agua-0002.pdf"),
    ("CONT-0003", "FICHA-0003", "P-11000003", "V", "Trujillo", "ficha-0003.pdf",
     "LUZ-900003", "luz-0003.pdf", "AGUA-700003", "agua-0003.pdf"),
)


def seed_demo_data(database_url: str) -> None:
    """Idempotent: the demo admin and documents; demo orders come from db/init/003_orders.sql."""
    require_loopback(database_url)
    columns = ", ".join(_DOCUMENT_COLUMNS)
    placeholders = ", ".join(["%s"] * len(_DOCUMENT_COLUMNS))
    with psycopg.connect(database_url) as connection:
        connection.execute(
            f"INSERT INTO {SCHEMA}.users (external_id, email, role) "
            "VALUES (%s, 'demo@example.com', 'admin') "
            "ON CONFLICT (external_id) DO UPDATE SET role = EXCLUDED.role",
            (DEMO_USER,),
        )
        for document in DEMO_DOCUMENTS:
            connection.execute(
                f"INSERT INTO {SCHEMA}.documentos ({columns}) SELECT {placeholders} "
                f"WHERE NOT EXISTS (SELECT 1 FROM {SCHEMA}.documentos WHERE cod_ficha = %s)",
                (*document, document[1]),
            )
