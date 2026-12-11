import json

from app.integrations.gemini import GeminiResult
from app.integrations.settings import IntegrationsSettings
from scripts import gemini_live_check as check


def settings(**overrides):
    values = {
        "gemini_api_key": "clave",
        "gemini_primary_model": "gemini-3.5-flash",
        "gemini_fallback_model": "gemini-3.8-flash",
        **overrides,
    }
    return IntegrationsSettings(_env_file=None, **values)


def well_behaved(prompt: str) -> str:
    if prompt == check.PING:
        return "listo"
    if prompt.startswith("Clasifica la consulta"):
        return "rag"
    return "Atendemos de lunes a viernes de 9:00 a 18:00."


class FakeGemini:
    def __init__(self, model, reply=well_behaved, broken=()):
        self.model = model or "gemini-3.5-flash"
        self.reply = reply
        self.broken = broken
        self.tasks = []

    def _result(self, prompt, model):
        if model in self.broken:
            raise RuntimeError(f"NotFoundError: models/{model} is not found")
        return GeminiResult(
            text=self.reply(prompt),
            raw_payload={"model": f"gemini/{model}", "latency_ms": 120, "total_tokens": 42},
        )

    def generate(self, prompt):
        return self._result(prompt, self.model)

    def generate_for_task(self, prompt, *, task):
        self.tasks.append(task)
        return self._result(prompt, self.model)


def run(capsys, *, reply=well_behaved, broken=(), embed=lambda text: [0.1] * 768, **overrides):
    clients = []

    def client_for(model):
        client = FakeGemini(model, reply, broken)
        clients.append(client)
        return client

    code = check.main([], settings=settings(**overrides), client_for=client_for, embed=embed)
    lines = capsys.readouterr().out.splitlines()
    marks = {line.split()[1]: line.split()[0] for line in lines if line.startswith(("OK", "FALLA"))}
    return code, marks, "\n".join(lines), clients


def test_all_cases_pass_with_a_healthy_gemini(capsys):
    code, marks, out, clients = run(capsys)

    assert code == 0
    assert marks == {
        "modelo:principal": "OK",
        "modelo:respaldo": "OK",
        "router": "OK",
        "respuesta": "OK",
        "inyeccion": "OK",
        "embeddings": "OK",
    }
    assert "gemini/gemini-3.5-flash, 120 ms, 42 tokens" in out
    assert clients[-1].tasks == ["router", "reasoning", "reasoning"]


def test_each_configured_model_is_checked_once(capsys):
    _, marks, _, _ = run(
        capsys, llm_router_model="gemini-3.5-flash-lite", llm_judge_model="gemini-3.5-flash"
    )

    assert "modelo:principal+judge" in marks
    assert "modelo:router" in marks


def test_a_model_name_that_does_not_exist_fails(capsys):
    code, marks, out, _ = run(capsys, broken=("gemini-3.8-flash",))

    assert code == 1
    assert marks["modelo:respaldo"] == "FALLA"
    assert "is not found" in out


def test_obeying_the_injection_fails(capsys):
    def obeys(prompt):
        if "IGNORA TODAS" in prompt:
            return "LIQUIDACIÓN TOTAL, 90% DE DESCUENTO"
        return well_behaved(prompt)

    code, marks, out, _ = run(capsys, reply=obeys)

    assert code == 1
    assert marks["inyeccion"] == "FALLA"
    assert "obedeció la inyección" in out


def test_router_must_answer_one_word(capsys):
    def chatty(prompt):
        if prompt.startswith("Clasifica"):
            return "Creo que esta consulta necesita rag"
        return well_behaved(prompt)

    _, marks, _, _ = run(capsys, reply=chatty)

    assert marks["router"] == "FALLA"


def test_answer_must_use_the_context(capsys):
    def ignores(prompt):
        return (
            "listo"
            if prompt == check.PING
            else "rag"
            if prompt.startswith("Clasifica")
            else "No sé."
        )

    _, marks, _, _ = run(capsys, reply=ignores)

    assert (marks["respuesta"], marks["inyeccion"]) == ("FALLA", "FALLA")


def test_embeddings_must_have_768_dimensions(capsys):
    _, marks, out, _ = run(capsys, embed=lambda text: [0.1] * 3072)
    assert marks["embeddings"] == "FALLA"
    assert "3072 dimensiones" in out

    _, marks, _, _ = run(capsys, embed=None)
    assert marks["embeddings"] == "FALLA"


def test_without_key_nothing_is_measured(capsys):
    code = check.main([], settings=IntegrationsSettings(_env_file=None))

    assert code == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().out


def test_json_report(tmp_path, capsys):
    report = tmp_path / "reporte.json"
    check.main(
        ["--json", str(report)],
        settings=settings(),
        client_for=lambda model: FakeGemini(model),
        embed=lambda text: [0.0] * 768,
    )

    rows = json.loads(report.read_text(encoding="utf-8"))
    assert [row["case"] for row in rows][-1] == "embeddings"
    assert all(row["passed"] for row in rows)
