"""Admin metrics: aggregation, configured prices, role rules and parameterized SQL."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.admin.repository import ADMIN_SCHEMA, AdminStoreError, PostgresAdminStore
from app.api.routes.metrics import get_model_prices
from app.observability.metrics import (
    ModelPrice,
    PriceBook,
    build_cost,
    build_tokens,
    build_tools,
    load_price_book,
)
from tests.test_admin_audit import RecordingConnection
from tests.test_admin_rbac import FakeStore, install_store, token_for
from tests.test_admin_rbac import client as _client_fixture

client = _client_fixture


def _usage(model, input_tokens, output_tokens, **extra):
    return {
        "provider": "gemini",
        "model": model,
        "requested_model": model,
        "calls": 1,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens + extra.get("thinking_tokens", 0),
        "thinking_tokens": 0,
        **extra,
    }


USAGE = [
    _usage("model-a", 1_000_000, 500_000, thinking_tokens=500_000),
    _usage("model-b", 2_000_000, 1_000_000, provider="openai", thinking_tokens=900_000),
    {**_usage("x", 0, 0), "provider": None, "model": None, "requested_model": None, "calls": 3},
]


def _book(**prices):
    return PriceBook(
        "configured", {k.replace("_", "-"): ModelPrice(**v) for k, v in prices.items()}
    )


def test_tokens_are_totalled_and_payloads_without_usage_counted_apart():
    tokens = build_tokens(USAGE)
    assert (tokens["input"], tokens["output"], tokens["model_calls"]) == (3_000_000, 1_500_000, 2)
    assert tokens["total"] == 2_000_000 + 3_900_000
    assert tokens["messages_without_usage"] == 3
    assert [m["model"] for m in tokens["by_model"]] == ["model-a", "model-b"]


def test_cost_uses_only_configured_prices():
    book = _book(model_a={"input": 1.0, "output": 4.0}, model_b={"input": 0.5, "output": 2.0})
    cost = build_cost(USAGE, book)
    # Gemini bills thinking tokens as output; other providers already include them.
    assert cost["by_model"] == [
        {"model": "model-a", "cost": 5.0},
        {"model": "model-b", "cost": 3.0},
    ]
    assert (cost["status"], cost["total"], cost["currency"]) == ("complete", 8.0, "USD")
    assert cost["unpriced_models"] == []


def test_cost_is_partial_when_a_used_model_has_no_price():
    cost = build_cost(USAGE, _book(model_a={"input": 1.0, "output": 4.0}))
    assert (cost["status"], cost["total"]) == ("partial", 5.0)
    assert cost["unpriced_models"] == ["model-b"]


def test_cost_falls_back_to_the_requested_model_price():
    rows = [{**_usage("model-a-001", 1_000_000, 0), "requested_model": "model-a"}]
    assert build_cost(rows, _book(model_a={"input": 2.0, "output": 1.0}))["total"] == 2.0


def test_attempts_without_tokens_do_not_make_cost_partial():
    rows = [_usage("model-a", 10, 10), _usage("broken", 0, 0)]
    assert build_cost(rows, _book(model_a={"input": 1, "output": 1}))["status"] == "complete"


@pytest.mark.parametrize("raw", [None, "", "  ", "{}"])
def test_without_prices_cost_is_not_configured(monkeypatch, raw):
    monkeypatch.setenv("METRICS_MODEL_PRICES", raw or "")
    book = load_price_book()
    assert book.status == "not_configured"
    cost = build_cost(USAGE, book)
    assert cost == {
        "status": "not_configured",
        "currency": "USD",
        "total": None,
        "by_model": [],
        "unpriced_models": [],
    }


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        '{"m": {"input": 1}}',
        '{"m": {"input": -1, "output": 1}}',
        '{"m": {"input": 1e999, "output": 1}}',
        "[1]",
    ],
)
def test_invalid_prices_are_reported_and_never_guessed(monkeypatch, raw):
    monkeypatch.setenv("METRICS_MODEL_PRICES", raw)
    book = load_price_book()
    assert book.status == "invalid_configuration"
    assert build_cost(USAGE, book)["total"] is None


def test_prices_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("METRICS_MODEL_PRICES", '{"m": {"input": 0.1, "output": 0.2}}')
    book = load_price_book()
    assert book.status == "configured" and book.prices["m"] == ModelPrice(input=0.1, output=0.2)


def test_tool_success_rates_ignore_pending_and_rejected():
    audit = [
        {"tool_name": "a", "status": "executed", "total": 3},
        {"tool_name": "a", "status": "failed", "total": 1},
        {"tool_name": "a", "status": "pending_approval", "total": 5},
        {"tool_name": "b", "status": "rejected", "total": 2},
    ]
    decisions = [
        {"decision": "approved", "status": "completed", "total": 1},
        {"decision": "approved", "status": "failed", "total": 1},
        {"decision": "approved", "status": "processing", "total": 4},
        {"decision": "rejected", "status": "completed", "total": 7},
    ]
    tools = build_tools(audit, decisions)
    log = tools["audit_log"]
    assert (log["executed"], log["failed"], log["rejected"], log["pending_approval"]) == (
        3,
        1,
        2,
        5,
    )
    assert log["success_rate"] == 0.75
    assert [(t["tool_name"], t["success_rate"]) for t in log["by_tool"]] == [
        ("a", 0.75),
        ("b", None),
    ]
    assert tools["human_decisions"] == {
        "approved_completed": 1,
        "approved_failed": 1,
        "approved_processing": 4,
        "rejected": 7,
        "success_rate": 0.5,
    }


def test_empty_window_has_no_rates():
    tools = build_tools([], [])
    assert tools["audit_log"]["success_rate"] is None
    assert tools["human_decisions"]["success_rate"] is None


class MetricsStore(FakeStore):
    def usage_by_model(self, since, until):
        self._check()
        self.calls.append(("usage_by_model", since, until))
        return USAGE

    def response_latency(self, since, until):
        return {"count": 4, "p50_ms": 1200.4, "p95_ms": 2400.6}

    def model_latency(self, since, until):
        return {"count": 0, "p50_ms": None, "p95_ms": None}

    def tool_audit_counts(self, since, until):
        return [{"tool_name": "a", "status": "executed", "total": 1}]

    def tool_decision_counts(self, since, until):
        return []


def _use_book(client, book):
    client.app.dependency_overrides[get_model_prices] = lambda: book


@pytest.mark.parametrize("role,expected", [("admin", 200), ("operator", 403), ("end_user", 403)])
def test_metrics_are_admin_only(client, role, expected):
    store = MetricsStore({"demo": role})
    install_store(store)
    _use_book(client, _book())
    assert client.get("/admin/metrics", headers=token_for("demo")).status_code == expected
    if expected == 403:
        assert store.calls == []


def test_metrics_require_a_token(client):
    install_store(MetricsStore({"demo": "admin"}))
    assert client.get("/admin/metrics").status_code == 401


def test_metrics_response_for_the_default_window(client):
    store = MetricsStore({"demo": "admin"})
    install_store(store)
    _use_book(client, PriceBook("not_configured", {}))
    body = client.get("/admin/metrics", headers=token_for("demo")).json()
    assert body["window"]["key"] == "24h"
    assert body["tokens"]["input"] == 3_000_000
    assert body["latency"] == {
        "response": {"count": 4, "p50_ms": 1200, "p95_ms": 2401},
        "model": {"count": 0, "p50_ms": None, "p95_ms": None},
    }
    assert body["tools"]["audit_log"]["success_rate"] == 1.0
    assert body["cost"]["status"] == "not_configured" and body["cost"]["total"] is None


@pytest.mark.parametrize(
    "key,span",
    [
        ("1h", timedelta(hours=1)),
        ("24h", timedelta(hours=24)),
        ("7d", timedelta(days=7)),
        ("30d", timedelta(days=30)),
    ],
)
def test_the_window_is_selectable(client, key, span):
    store = MetricsStore({"demo": "admin"})
    install_store(store)
    _use_book(client, _book())
    before = datetime.now(UTC)
    body = client.get(f"/admin/metrics?window={key}", headers=token_for("demo")).json()
    (_, since, until) = store.calls[-1]
    assert until - since == span and before <= until <= datetime.now(UTC)
    assert datetime.fromisoformat(body["window"]["since"]) == since


@pytest.mark.parametrize("window", ["", "2h", "24h; DROP TABLE messages"])
def test_unknown_window_is_422(client, window):
    install_store(MetricsStore({"demo": "admin"}))
    response = client.get("/admin/metrics", params={"window": window}, headers=token_for("demo"))
    assert response.status_code == 422


def test_store_failure_is_503_without_internals(client):
    class Broken(MetricsStore):
        def usage_by_model(self, since, until):
            raise AdminStoreError("boom: postgres://user:secret@host/db")

    install_store(Broken({"demo": "admin"}))
    _use_book(client, _book())
    response = client.get("/admin/metrics", headers=token_for("demo"))
    assert response.status_code == 503
    assert "secret" not in response.text


def test_metric_queries_are_parameterized_and_never_read_content():
    connection = RecordingConnection()
    store = PostgresAdminStore(connection)
    until = datetime(2026, 12, 3, tzinfo=UTC)
    since = until - timedelta(days=1)
    store.usage_by_model(since, until)
    store.response_latency(since, until)
    store.model_latency(since, until)
    store.tool_audit_counts(since, until)
    store.tool_decision_counts(since, until)
    assert len(connection.statements) == 5
    for sql, params in connection.statements:
        assert params == (since, until)
        assert sql.count("%s") == 2 and "2026" not in sql
        assert "content" not in sql and "parameters" not in sql and "result" not in sql
    statements = [sql for sql, _ in connection.statements]
    assert all(f"{ADMIN_SCHEMA}.messages" in sql for sql in statements[:3])
    assert "tool_audit_log" in statements[3]
    assert f"{ADMIN_SCHEMA}.tool_executions" in statements[4]
    assert "percentile_cont(0.95)" in statements[1]
    assert json.dumps(statements)
