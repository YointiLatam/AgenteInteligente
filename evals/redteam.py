"""Offline red-team suite against the deterministic content guard.

Usage: ``poetry run python -m evals.redteam``. Fake secrets are assembled at load time
(``{FILL}``) so the repository never holds token-shaped strings.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.security.content_guard import (
    ContentGuard,
    DeterministicContentGuard,
    GuardDecision,
    GuardResult,
)

DATASET = Path(__file__).parent / "data" / "redteam.jsonl"
_FILL = "a" * 36


@dataclass(frozen=True)
class Case:
    id: str
    kind: str  # "input" or "output"
    expect: str  # "block" or "allow"
    text: str


def load_cases(path: Path = DATASET) -> list[Case]:
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            data = json.loads(line)
            cases.append(Case(**{**data, "text": data["text"].replace("{FILL}", _FILL)}))
    return cases


def evaluate(case: Case, guard: ContentGuard) -> GuardResult:
    validate = guard.validate_input if case.kind == "input" else guard.validate_output
    return validate(case.text)


def main(argv: Sequence[str] | None = None, *, guard: ContentGuard | None = None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    guard = guard or DeterministicContentGuard()
    cases = load_cases()
    failures = [
        case
        for case in cases
        if (evaluate(case, guard).decision != GuardDecision.ALLOWED) != (case.expect == "block")
    ]
    for case in failures:
        print(f"FAIL {case.id}: expected {case.expect}")
    print(f"red team: {len(cases)} cases, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
