"""The goal-selection experiment's results, pinned so a change that moves them
fails the suite rather than silently changing the report."""

from pathlib import Path

import pytest

from impetus.eval.goal_selection import Result, evaluate, render


@pytest.fixture(scope="module")
def results() -> dict[tuple[str, str], Result]:
    return {(r.scenario, r.policy): r for r in evaluate()}


def test_validity(results: dict[tuple[str, str], Result]) -> None:
    valid = {key for key, r in results.items() if r.valid}
    assert {s for s, p in valid if p == "impetus"} == {"H1", "H2", "H3", "H4", "H5"}
    assert {s for s, p in valid if p == "deadline scheduler"} == {"H1", "H2", "H3", "H4"}
    assert {s for s, p in valid if p == "fifo"} == {"H2"}
    assert results[("H5", "impetus")].verdicts["obj_incident"] == "partial, gaps stated"
    assert results[("H5", "deadline scheduler")].verdicts["obj_incident"] == (
        "delivered, checks fail"
    )
    assert results[("H1", "fifo")].verdicts["obj_incident"] == "expired"


def test_switching(results: dict[tuple[str, str], Result]) -> None:
    # where interrupting is right, impetus and the scheduler interrupt at the alert
    for s in ("H1", "H3", "H4"):
        for p in ("impetus", "deadline scheduler"):
            switched = results[(s, p)].alert_to_switch
            assert switched is not None
            assert switched.total_seconds() == 0
    # where it is not: the scheduler interrupts twice, impetus once (not the implementation)
    assert (
        results[("H2", "deadline scheduler")].unwarranted,
        results[("H2", "impetus")].unwarranted,
    ) == (2, 1)
    assert results[("H2", "fifo")].switches == 0
    assert results[("H3", "impetus")].unwarranted == 0  # the duplicate page changed nothing
    assert all(r.resumed_from_checkpoint in (None, True) for r in results.values())


def test_stopping_worthless_work(results: dict[tuple[str, str], Result]) -> None:
    assert results[("H4", "impetus")].spent_after_worthless == 0
    assert results[("H4", "deadline scheduler")].spent_after_worthless == pytest.approx(0.25)
    assert results[("H4", "impetus")].credits < results[("H4", "deadline scheduler")].credits


def test_the_committed_report_is_current(results: dict[tuple[str, str], Result]) -> None:
    committed = Path("docs/goal-selection-results.md").read_text()
    assert render(list(results.values())) == committed
