"""MetaMo's five principles, checked on impetus (``eval.principles``).

Principles 1, 2, and 5 must hold on every decision of every scenario; 3 and 4
are measured and reported, and the detection behind them is tested here.
"""

from datetime import timedelta

import pytest

from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Decision, DecisionAction
from impetus.eval import principles
from impetus.eval.principles import Checked, Result, render, switch_backs
from tests.factories import NOW, goal, snapshot


@pytest.fixture(scope="module")
def results() -> list[Result]:
    return principles.evaluate()


def test_every_scenario_is_checked(results: list[Result]) -> None:
    assert len(results) == 31
    assert {r.case.workflow for r in results} == {
        "main suite",
        "ops (H)",
        "editorial (G)",
        "casework (C)",
        "research and support (R, S)",
    }
    assert all(r.checked for r in results)


def test_principle_2_every_decision_replays_from_its_recorded_snapshot(
    results: list[Result],
) -> None:
    for r in results:
        for c in r.checked:
            assert c.recorded_matches, (r.name, c.decision.rationale)
            assert c.replays, (r.name, c.detail)


def test_principle_1_no_decision_depends_on_the_order_of_proposals(
    results: list[Result],
) -> None:
    for r in results:
        for c in r.checked:
            assert c.order_free, (r.name, c.detail)


def test_principle_5_no_priority_changes_without_authority(results: list[Result]) -> None:
    assert [(r.name, r.priority_changes) for r in results if r.priority_changes] == []


def test_principle_3_every_multi_objective_scenario_is_run_alone(results: list[Result]) -> None:
    multi = [r for r in results if len(r.case.scenario.objective_ids) > 1]
    assert multi
    for r in multi:
        assert r.separable, r.name
        assert {a.objective for a in r.alone} == set(r.case.scenario.objective_ids)


def test_the_report_has_every_principle(results: list[Result]) -> None:
    text = render(results)
    assert text.startswith("# MetaMo's principles in impetus: conformance")
    for n in range(1, 6):
        assert f"| {n}. " in text


# ------------------------------------------------------- switch-back detection


def _decided(n: int, goal_id: str) -> Decision:
    return Decision(
        id=DecisionId(f"dec_{n}"),
        trigger=EventId(f"evt_{n}"),
        action=DecisionAction.DISPATCH,
        rationale=f"switch to {goal_id}",
        decided_at=NOW + timedelta(minutes=n),
        budgets={},
        goal_id=GoalId(goal_id),
    )


def _at(n: int, active: str, suspended: str) -> Checked:
    """Decision ``n`` dispatches the goal that was not active."""
    seen = snapshot(goal(active, GoalState.ACTIVE), goal(suspended, GoalState.SUSPENDED))
    return Checked(_decided(n, suspended), seen, True, True, True)


def test_a_return_while_the_interrupting_goal_is_unfinished_is_a_switch_back() -> None:
    sequence = [
        _at(0, "goal_a", "goal_b"),  # a active: switch to b, a is suspended
        _at(1, "goal_b", "goal_a"),  # b active: back to a, b is suspended
        _at(2, "goal_a", "goal_b"),
    ]
    switches, backs = switch_backs(sequence)
    assert switches == 2
    assert [(b.left, b.to) for b in backs] == [(GoalId("goal_b"), GoalId("goal_a"))]


def test_resuming_after_the_interrupting_goal_finished_is_not_a_switch_back() -> None:
    done = snapshot(goal("goal_a", GoalState.SUSPENDED), goal("goal_b", GoalState.SATISFIED))
    resumed = Checked(_decided(1, "goal_a"), done, True, True, True)
    after = Checked(
        _decided(2, "goal_a"),
        snapshot(goal("goal_a", GoalState.ACTIVE), goal("goal_b", GoalState.SATISFIED)),
        True,
        True,
        True,
    )
    switches, backs = switch_backs([_at(0, "goal_a", "goal_b"), resumed, after])
    assert (switches, backs) == (1, [])
