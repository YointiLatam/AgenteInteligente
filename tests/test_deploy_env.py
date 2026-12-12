"""The deploy workflow forwards the optional settings and leaves empty ones out of .env."""

import os
import subprocess
import textwrap
from pathlib import Path

WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/deploy.yml").read_text()
OPTIONAL = (
    "ORDERS_DATABASE_URL LLM_PROVIDER OPENAI_API_KEY OPENAI_MODEL OPENAI_FALLBACK_MODEL "
    "ANTHROPIC_API_KEY ANTHROPIC_MODEL ANTHROPIC_FALLBACK_MODEL ANTHROPIC_REFUSAL_FALLBACK "
    "METRICS_MODEL_PRICES OTEL_EXPORTER_OTLP_ENDPOINT OTEL_EXPORTER_OTLP_HEADERS "
    "OTEL_SERVICE_NAME"
).split()


def _env_file(**values: str) -> str:
    block = WORKFLOW.split("- name: Escribir .env en el servidor")[1]
    script = block.split("run: |\n")[1].split("} | ssh")[0] + "}\n"
    env = {"PATH": os.environ["PATH"], "TARGET_ENV": "staging", **values}
    done = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", textwrap.dedent(script)],
        env={**dict.fromkeys(_declared(block), ""), **env},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout


def _declared(block: str) -> list[str]:
    env = block.split("env:\n")[1].split("run: |")[0]
    return [line.split(":")[0].strip() for line in env.splitlines() if ":" in line]


def test_optional_settings_are_declared_and_written_when_set():
    declared = _declared(WORKFLOW.split("- name: Escribir .env en el servidor")[1])
    assert set(OPTIONAL) <= set(declared)
    written = _env_file(**{name: f"v-{name}" for name in OPTIONAL})
    for name in OPTIONAL:
        assert f"{name}='v-{name}'\n" in written


def test_empty_optional_settings_are_left_out():
    written = _env_file()
    assert "ENVIRONMENT='staging'" in written
    assert not [name for name in OPTIONAL if f"{name}=" in written]
