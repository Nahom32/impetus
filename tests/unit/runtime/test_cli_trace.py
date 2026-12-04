from pathlib import Path

import pytest

from impetus.core.budget import Budget, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Alternative, Decision, DecisionAction
from impetus.runtime.cli import main
from impetus.store.sqlite.store import SQLiteGoalStore
from tests.factories import NOW, OBJ, goal, seed

G = GoalId("g")


@pytest.fixture
def db(tmp_path: Path, clock: ManualClock) -> Path:
    path = tmp_path / "impetus.db"
    with SQLiteGoalStore(path, clock=clock) as store:
        seed(store, goal("g", GoalState.READY, target_outcome="validate runs"), reserved=Usage())
        with store.transaction() as uow:
            snapshot_id = uow.record_snapshot(uow.snapshot())
            uow.record_decision(
                Decision(
                    id=DecisionId("dec_1"),
                    trigger=EventId("evt_1"),
                    action=DecisionAction.DISPATCH,
                    rationale="start 'validate runs': the highest-ranked admitted work",
                    decided_at=NOW,
                    budgets={OBJ: Budget(limit=Usage(gpu_hours=10))},
                    goal_id=G,
                    objective_id=OBJ,
                    alternatives=(Alternative(subject=G, selected=True, reason="best"),),
                    snapshot_id=snapshot_id,
                )
            )
    return path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_goal_history(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "trace", "--db", str(db), "goal", "g")
    assert code == 0
    assert out.startswith(
        "Goal g: 'validate runs'\n  objective obj_compare; now ready; 0 attempt(s)"
    )
    assert "  2026-01-01 12:00 UTC  decision dec_1: dispatch g\n" in out
    assert "                        was ready\n" in out


def test_one_decision_in_full(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "trace", "--db", str(db), "decision", "dec_1")
    assert code == 0
    assert out.startswith("Decision dec_1: dispatch g\n")
    assert "  [chosen]       g ('validate runs')\n" in out
    assert "    gpu_hours: 0 spent, 0 reserved of 10 (10 left)\n" in out


def test_every_decision(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(capsys, "trace", "--db", str(db), "decisions")
    assert code == 0
    assert out == (
        "dec_1  2026-01-01 12:00 UTC  dispatch g:"
        " start 'validate runs': the highest-ranked admitted work\n"
    )


@pytest.mark.parametrize(
    ("view", "message"),
    [(("goal", "ghost"), "no goal ghost"), (("decision", "dec_9"), "no decision dec_9")],
)
def test_unknown_records(
    db: Path, capsys: pytest.CaptureFixture[str], view: tuple[str, str], message: str
) -> None:
    code, out, err = run(capsys, "trace", "--db", str(db), *view)
    assert (code, out) == (1, "")
    assert message in err


def test_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "nope.db"
    code, _, err = run(capsys, "trace", "--db", str(missing), "decisions")
    assert code == 2
    assert "no goal store at" in err
    assert not missing.exists()


def test_a_view_is_required(db: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["trace", "--db", str(db)])
    assert exc.value.code == 2
