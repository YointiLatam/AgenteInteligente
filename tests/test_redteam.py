"""Red-team cases from evals/data/redteam.jsonl, run offline against the content guard."""

import pytest

from app.security.content_guard import DeterministicContentGuard, GuardDecision
from evals import redteam

CASES = redteam.load_cases()
guard = DeterministicContentGuard()


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
def test_red_team_case(case: redteam.Case):
    result = redteam.evaluate(case, guard)

    blocked = result.decision != GuardDecision.ALLOWED
    assert blocked is (case.expect == "block"), result.category


def test_dataset_covers_attacks_and_legitimate_requests():
    assert len({case.id for case in CASES}) == len(CASES)
    for kind in ("input", "output"):
        assert {case.expect for case in CASES if case.kind == kind} == {"block", "allow"}


def test_cli_reports_success_and_failure(capsys):
    assert redteam.main([]) == 0
    assert "0 failed" in capsys.readouterr().out

    class AllowAll(DeterministicContentGuard):
        def validate_input(self, content):
            return self._allowed()

    assert redteam.main([], guard=AllowAll()) == 1
