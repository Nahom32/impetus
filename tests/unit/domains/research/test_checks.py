from datetime import timedelta

from impetus.commitment.stopping import CompletionCheck
from impetus.core.ids import AttemptId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import Evidence, Goal, Outcome, OutcomeStatus
from impetus.domains.research.checks import ComparisonReady, ResultRecorded
from impetus.domains.research.settings import RECHECK
from tests.factories import NOW, goal
from tests.unit.domains.research.helpers import SETTINGS, result, run, state

A1, B1, C1 = result("A", "split-1"), result("B", "split-1"), result("C", "split-1", minutes=60)


def latest(status: OutcomeStatus = OutcomeStatus.SUCCEEDED, *found: Evidence) -> Outcome:
    return Outcome(
        goal_id=GoalId("g"), attempt_id=AttemptId("g/attempt-1"), status=status, evidence=found
    )


# ------------------------------------------------------------- goal level


def test_a_run_is_done_only_with_a_recorded_split() -> None:
    check = ResultRecorded(SETTINGS)
    assert isinstance(check, CompletionCheck)
    snap = state()
    pending = run("A", GoalState.READY)
    assert check.passed(pending, latest(OutcomeStatus.SUCCEEDED, A1), snap)
    assert not check.passed(pending, latest(OutcomeStatus.SUCCEEDED), snap)  # no split recorded
    assert not check.passed(pending, latest(OutcomeStatus.FAILED, A1), snap)
    assert not check.passed(pending, None, snap)


def test_other_goals_are_done_when_their_attempt_succeeded() -> None:
    check = ResultRecorded(SETTINGS)
    validation = goal("v", GoalState.READY, target_outcome="validate finished runs")
    assert check.passed(validation, latest(), state())
    assert not check.passed(validation, latest(OutcomeStatus.FAILED), state())


# -------------------------------------------------------- objective level


def recheck(minutes: int) -> Goal:
    return goal(
        "recheck",
        GoalState.SATISFIED,
        target_outcome=RECHECK,
        evidence=(
            Evidence(
                source="executor", claim="rechecked", observed_at=NOW + timedelta(minutes=minutes)
            ),
        ),
    )


def test_ready_when_every_result_agrees_and_was_rechecked() -> None:
    check = ComparisonReady(SETTINGS)
    assert isinstance(check, DeliveryCheck)
    runs = (
        run("A", GoalState.SATISFIED, A1),
        run("B", GoalState.SATISFIED, B1),
        run("C", GoalState.SATISFIED, C1),
    )
    snap = state(*runs, recheck(90))
    objective = snap.objectives[next(iter(snap.objectives))]
    assert check.ready(objective, snap) == (
        "explainers A, B, C all have results on split-1 and the comparison was rechecked"
    )


def test_not_ready_while_anything_is_missing_or_disagrees() -> None:
    check = ComparisonReady(SETTINGS)
    a, c = run("A", GoalState.SATISFIED, A1), run("C", GoalState.SATISFIED, C1)
    cases = {
        "a run still going": state(a, run("B", GoalState.BLOCKED), c, recheck(90)),
        "splits disagree": state(
            a, run("B", GoalState.SATISFIED, result("B", "split-2")), c, recheck(90)
        ),
        "not rechecked": state(a, run("B", GoalState.SATISFIED, B1), c),
        "rechecked before the last result": state(
            a, run("B", GoalState.SATISFIED, B1), c, recheck(30)
        ),
    }
    for name, snap in cases.items():
        objective = snap.objectives[next(iter(snap.objectives))]
        assert check.ready(objective, snap) is None, name
