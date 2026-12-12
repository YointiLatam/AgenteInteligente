"""Ordering and idempotency of the schema runner, without a real database."""

import hashlib
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.db.bootstrap import (
    BootstrapError,
    apply_pending,
    plan_steps,
    require_loopback,
)
from app.db.demo import ensure_env_file, read_env_values

ROOT = Path(__file__).resolve().parents[1]


def _tree(root: Path) -> Path:
    (root / "migrations").mkdir()
    (root / "db" / "init").mkdir(parents=True)
    for name in ("20261114_b.sql", "20261105_a.sql"):
        (root / "migrations" / name).write_text(f"-- {name}")
    for name in ("001_other.sql", "003_orders.sql", "002_audit.sql"):
        (root / "db" / "init" / name).write_text(f"-- {name}")
    (root / "db" / "init" / "002_tool_audit_log.sql").write_text("-- audit")
    (root / "db" / "init" / "003_orders.sql").write_text("-- orders")
    return root


class FakeLedger:
    def __init__(self) -> None:
        self.applied: dict[str, str] = {}
        self.executed: list[str] = []
        self.fail_on: str | None = None

    def applied_steps(self) -> dict[str, str]:
        return dict(self.applied)

    def apply(self, name: str, checksum: str, sql: str) -> None:
        if name == self.fail_on:
            raise RuntimeError("boom")
        self.executed.append(name)
        self.applied[name] = checksum


def test_local_plan_runs_migrations_by_name_then_the_two_init_files():
    names = [step.name for step in plan_steps(ROOT, "local")]

    migrations = sorted(f"migrations/{path.name}" for path in (ROOT / "migrations").glob("*.sql"))
    assert names == [*migrations, "db/init/002_tool_audit_log.sql", "db/init/003_orders.sql"]
    assert names[0] == "migrations/20261105_knowledge_base.sql"


def test_deploy_plan_leaves_out_the_development_orders_role():
    names = [step.name for step in plan_steps(ROOT, "deploy")]

    assert "db/init/002_tool_audit_log.sql" in names
    assert "db/init/003_orders.sql" not in names
    assert "migrations/20261115_orders.sql" in names
    assert all("001_" not in name for name in names)


def test_a_missing_required_file_fails_instead_of_being_skipped(tmp_path):
    root = _tree(tmp_path)
    (root / "db" / "init" / "002_tool_audit_log.sql").unlink()

    with pytest.raises(BootstrapError, match="002_tool_audit_log"):
        plan_steps(root, "deploy")


def test_an_image_without_migrations_fails(tmp_path):
    with pytest.raises(BootstrapError, match="migrations"):
        plan_steps(tmp_path, "deploy")


def test_second_run_applies_nothing(tmp_path):
    steps = plan_steps(_tree(tmp_path), "local")
    ledger = FakeLedger()

    first = apply_pending(steps, ledger)
    second = apply_pending(steps, ledger)

    assert first == [step.name for step in steps] == ledger.executed
    assert second == []


def test_a_failed_step_stops_the_run_and_is_retried_next_time(tmp_path):
    steps = plan_steps(_tree(tmp_path), "local")
    ledger = FakeLedger()
    ledger.fail_on = steps[1].name

    with pytest.raises(RuntimeError):
        apply_pending(steps, ledger)
    assert ledger.executed == [steps[0].name]

    ledger.fail_on = None
    assert apply_pending(steps, ledger) == [step.name for step in steps[1:]]


def test_an_edited_applied_file_is_rejected_before_anything_runs(tmp_path):
    steps = plan_steps(_tree(tmp_path), "local")
    ledger = FakeLedger()
    ledger.applied[steps[-1].name] = hashlib.sha256(b"older").hexdigest()

    with pytest.raises(BootstrapError, match="changed"):
        apply_pending(steps, ledger)
    assert ledger.executed == []


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://agente@127.0.0.1:5433/agente",
        "postgresql://agente@localhost:5433/agente",
    ],
)
def test_loopback_urls_are_accepted(url):
    require_loopback(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://agente@db.example.com:5432/agente",
        "postgresql://agente@db:5432/agente",
        "postgresql://agente@localhost:5433/agente?hostaddr=10.0.0.5",
        "postgresql://agente@localhost,db.example.com/agente",
        "postgresql:///agente?service=prod",
        "postgresql:///agente",
    ],
)
def test_local_profile_refuses_anything_that_may_be_remote(url):
    with pytest.raises(BootstrapError):
        require_loopback(url)


def test_env_file_is_generated_with_a_hashed_demo_key(tmp_path):
    path = tmp_path / ".env"

    assert ensure_env_file(path) is True

    values = read_env_values(path)
    key_hash = hashlib.sha256(values["DEMO_API_KEY"].encode()).hexdigest()
    assert values["AUTH_API_KEYS"] == f'{{"demo": "{key_hash}"}}'
    assert len(values["AUTH_JWT_SECRET"]) >= 32
    Fernet(values["TOKEN_ENCRYPTION_KEY"])
    assert values["DATABASE_URL"] == "postgresql://agente@127.0.0.1:5433/agente"
    assert values["ORDERS_DATABASE_URL"].endswith("@127.0.0.1:5433/agente")
    assert values["CORS_ALLOWED_ORIGINS"] == "http://localhost:5500,http://127.0.0.1:5500"
    assert values["INTEGRATIONS_SANDBOX"] == "true"
    assert values["ENVIRONMENT"] == "local"
    # Left commented: the app treats an empty string as a configured key and fails with it.
    assert "GEMINI_API_KEY" not in values
    assert "\n# GEMINI_API_KEY=\n" in path.read_text()
    assert path.stat().st_mode & 0o777 == 0o600


def test_an_existing_env_file_is_never_overwritten(tmp_path):
    path = tmp_path / ".env"
    path.write_text("GEMINI_API_KEY=mine\n")

    assert ensure_env_file(path) is False
    assert path.read_text() == "GEMINI_API_KEY=mine\n"
