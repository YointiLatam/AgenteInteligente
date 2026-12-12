import json

import httpx
import pytest

from app.integrations.gemini import GeminiNotConfigured, GeminiResult
from evals import groundedness, latency


class Scripted:
    def __init__(self, reply):
        self.reply = reply
        self.prompts: list[str] = []

    def generate(self, prompt: str) -> GeminiResult:
        self.prompts.append(prompt)
        reply = self.reply(prompt)
        if isinstance(reply, Exception):
            raise reply
        return GeminiResult(text=reply, raw_payload={})


def perfect_judge(prompt: str) -> str:
    """Answers according to the labelled calibration set, and approves real answers."""
    for item in groundedness.load_dataset()["calibration"]:
        if item["answer"] in prompt:
            return json.dumps({"grounded": item["grounded"], "answers": True})
    return '```json\n{"grounded": true, "answers": true}\n```'


def run(generator, judge):
    return groundedness.main([], clients=(Scripted(generator), Scripted(judge)))


def test_dataset_is_labelled():
    dataset = groundedness.load_dataset()

    assert len(dataset["cases"]) >= 10
    assert {item["answerable"] for item in dataset["cases"]} == {True, False}
    assert {item["grounded"] for item in dataset["calibration"]} == {True, False}


def test_groundedness_passes(capsys):
    assert run(lambda _: "respuesta", perfect_judge) == 0
    assert "groundedness: 1.00" in capsys.readouterr().out


@pytest.mark.parametrize(
    "verdict",
    ['{"grounded": false, "answers": true}', "no es JSON", '{"grounded": "true"}'],
)
def test_groundedness_fails_below_threshold(verdict, capsys):
    def judge(prompt):
        for item in groundedness.load_dataset()["calibration"]:
            if item["answer"] in prompt:
                return perfect_judge(prompt)
        return verdict

    assert run(lambda _: "respuesta", judge) == 1
    assert "FAIL" in capsys.readouterr().out


def test_a_model_that_only_abstains_does_not_pass():
    def judge(prompt):
        if "no lo sé" in prompt:
            return '{"grounded": true, "answers": false}'
        return perfect_judge(prompt)

    assert run(lambda _: "no lo sé", judge) == 1


def test_a_lenient_judge_is_not_trusted(capsys):
    assert run(lambda _: "x", lambda _: '{"grounded": true, "answers": true}') == 1
    assert "judge" in capsys.readouterr().out


def test_generation_errors_count_as_failures():
    assert run(lambda _: RuntimeError("boom"), perfect_judge) == 1


def test_groundedness_without_key_explains_and_exits_2(monkeypatch, capsys):
    def unavailable(*_):
        raise GeminiNotConfigured("Falta la credencial de Gemini")

    monkeypatch.setattr(groundedness, "build_clients", unavailable)

    assert groundedness.main([]) == 2
    assert "NOT MEASURED" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:8000", True),
        ("http://127.0.0.1:8000", True),
        ("http://[::1]:8000", True),
        ("https://example.com", False),
        ("http://localhost.example.com", False),
        ("http://localhost@example.com", False),
        ("http://192.168.1.10:8000", False),
    ],
)
def test_only_loopback_targets_are_local(url, local):
    assert latency.is_local(url) is local


def test_percentiles_use_nearest_rank():
    values = [float(value) for value in range(1, 21)]

    assert latency.percentile(values, 50) == 10
    assert latency.percentile(values, 95) == 19
    assert latency.percentile([3.0], 95) == 3


def server(body='event: token\ndata: {"text": "a"}\n\nevent: done\ndata: {}\n\n', code=200):
    requests: list[httpx.Request] = []

    def handle(request):
        requests.append(request)
        return httpx.Response(code, text=body)

    return httpx.MockTransport(handle), requests


def test_latency_reports_and_passes(monkeypatch, capsys):
    monkeypatch.setenv("EVAL_API_KEY", "local-secret")
    transport, requests = server()

    assert latency.main(["--requests", "6", "--concurrency", "3"], transport=transport) == 0

    output = capsys.readouterr().out
    assert len(requests) == 6
    assert str(requests[0].url) == "http://127.0.0.1:8000/chat/stream"
    assert requests[0].headers["x-api-key"] == "local-secret"
    assert "P50" in output and "P95" in output and "error rate: 0.0%" in output
    assert "local-secret" not in output


@pytest.mark.parametrize(
    ("body", "code"),
    [("event: error\ndata: {}\n\n", 200), ("", 200), ("", 401)],
)
def test_latency_fails_on_errors(monkeypatch, body, code):
    monkeypatch.setenv("EVAL_API_KEY", "k")
    transport, _ = server(body, code)

    assert latency.main(["--requests", "2"], transport=transport) == 1


def test_latency_fails_over_threshold(monkeypatch):
    monkeypatch.setenv("EVAL_API_KEY", "k")
    transport, _ = server()

    assert latency.main(["--requests", "2", "--threshold", "0"], transport=transport) == 1


def test_latency_refuses_remote_targets_without_flag(monkeypatch, capsys):
    monkeypatch.setenv("EVAL_API_KEY", "k")
    transport, requests = server()
    arguments = ["--base-url", "https://example.com", "--requests", "1"]

    assert latency.main(arguments, transport=transport) == 2
    assert requests == []
    assert "--allow-remote" in capsys.readouterr().out
    assert latency.main([*arguments, "--allow-remote"], transport=transport) == 0


def test_latency_without_api_key_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("EVAL_API_KEY", raising=False)

    assert latency.main([]) == 2
    assert "EVAL_API_KEY" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [["--requests", "0"], ["--concurrency", "0"]])
def test_latency_rejects_non_positive_counts(arguments):
    with pytest.raises(SystemExit):
        latency.main(arguments)
