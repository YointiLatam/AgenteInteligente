"""Ordered, idempotent schema runner.

Order: extensions and schema, ``migrations/*.sql`` by file name, the selected ``db/init`` files,
then the LangGraph checkpoint tables. Each SQL file is recorded with its checksum in
``inmobiliaria_pruebas.schema_migrations``, so it runs once.

Profiles:

- ``deploy``: production and staging. No development roles or demo rows.
- ``local``: adds ``db/init/003_orders.sql`` (demo orders and the ``agente_ro`` role with a
  development password), so it only runs against a loopback server.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import psycopg
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "inmobiliaria_pruebas"
INIT_FILES = {
    "deploy": ("db/init/002_tool_audit_log.sql",),
    "local": ("db/init/002_tool_audit_log.sql", "db/init/003_orders.sql"),
}
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_LOCK_KEY = "agente:schema-bootstrap"

_PRELUDE = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE SCHEMA IF NOT EXISTS {SCHEMA};
CREATE TABLE IF NOT EXISTS {SCHEMA}.schema_migrations (
    name text PRIMARY KEY,
    checksum text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class BootstrapError(RuntimeError):
    """The schema cannot be applied safely."""


@dataclass(frozen=True)
class Step:
    name: str
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


class Ledger(Protocol):
    def applied_steps(self) -> dict[str, str]: ...

    def apply(self, name: str, checksum: str, sql: str) -> None: ...


def plan_steps(root: Path, profile: str) -> list[Step]:
    """SQL files to run, in order. A missing file is an error, never a silent skip."""
    if profile not in INIT_FILES:
        raise BootstrapError(f"Unknown profile: {profile}")
    migrations = sorted((root / "migrations").glob("*.sql"), key=lambda path: path.name)
    if not migrations:
        raise BootstrapError(f"No migrations found under {root / 'migrations'}")
    paths = [*migrations, *(root / name for name in INIT_FILES[profile])]
    steps = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        if not path.is_file():
            raise BootstrapError(f"Missing schema file: {name}")
        steps.append(Step(name=name, sql=path.read_text(encoding="utf-8")))
    return steps


def apply_pending(steps: list[Step], ledger: Ledger) -> list[str]:
    """Apply the steps not yet recorded and return their names."""
    applied = ledger.applied_steps()
    changed = [s.name for s in steps if s.name in applied and applied[s.name] != s.checksum]
    if changed:
        raise BootstrapError(
            f"Already applied files changed: {', '.join(changed)}. Add a new migration instead."
        )
    pending = [step for step in steps if step.name not in applied]
    for step in pending:
        ledger.apply(step.name, step.checksum, step.sql)
    return [step.name for step in pending]


def require_loopback(database_url: str) -> None:
    """Reject any connection string that could reach a server other than this machine."""
    try:
        params = conninfo_to_dict(database_url)
    except psycopg.ProgrammingError:
        raise BootstrapError("Invalid database URL") from None
    hostaddr = params.get("hostaddr")
    if (
        params.get("host") not in _LOOPBACK
        or (hostaddr is not None and hostaddr not in _LOOPBACK)
        or params.get("service")
    ):
        raise BootstrapError("The local profile only runs against 127.0.0.1 or localhost")


class PostgresLedger:
    def __init__(self, connection: psycopg.Connection) -> None:
        self._connection = connection

    def applied_steps(self) -> dict[str, str]:
        rows = self._connection.execute(
            f"SELECT name, checksum FROM {SCHEMA}.schema_migrations"
        ).fetchall()
        return dict(rows)

    def apply(self, name: str, checksum: str, sql: str) -> None:
        # No parameters: psycopg sends the whole file, including its own BEGIN/COMMIT blocks.
        self._connection.execute(sql)
        self._connection.execute(
            f"INSERT INTO {SCHEMA}.schema_migrations (name, checksum) VALUES (%s, %s)",
            (name, checksum),
        )


def _lock(connection: psycopg.Connection, tries: int = 120) -> None:
    # Polling instead of a blocking lock: a session waiting inside a statement would stall the
    # CREATE INDEX CONCURRENTLY run by the checkpoint setup of the session holding the lock.
    for _ in range(tries):
        if connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (_LOCK_KEY,)
        ).fetchone()[0]:
            return
        time.sleep(1)
    raise BootstrapError("Another schema bootstrap holds the lock")


def bootstrap(database_url: str, profile: str, root: Path = ROOT) -> list[str]:
    """Bring the database up to date; returns the SQL files applied by this run."""
    # Imported here so that planning does not require the application stack.
    from app.agent.checkpointer import setup_postgres_checkpointer
    from app.knowledge.settings import KnowledgeSettings

    if profile == "local":
        require_loopback(database_url)
    steps = plan_steps(root, profile)
    with psycopg.connect(database_url, autocommit=True) as connection:
        _lock(connection)
        connection.execute(_PRELUDE)
        applied = apply_pending(steps, PostgresLedger(connection))
        setup_postgres_checkpointer(KnowledgeSettings(_env_file=None, database_url=database_url))
    return applied
