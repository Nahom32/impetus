import pytest

from impetus.commitment.reservations import release_if_idle, reserve
from impetus.core.budget import Allowance, Budget, BudgetExceededError, Usage
from impetus.core.ids import GoalId, JobId
from impetus.core.lifecycle import GoalState
from tests.factories import goal, objective

G = GoalId("g")


def budget(reserved: float = 0, spent: float = 0) -> Budget:
    return Budget(
        limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=spent), reserved=Usage(gpu_hours=reserved)
    )


def test_reserves_the_estimated_cost() -> None:
    obj, allowance = reserve(
        objective(budget=budget()), goal("g", estimated_cost=Usage(gpu_hours=3))
    )
    assert allowance == Allowance(goal_id=G, amount=Usage(gpu_hours=3))
    assert obj.budget.reserved == Usage(gpu_hours=3)


def test_tops_up_an_allowance_already_held() -> None:
    holding = goal(
        "g",
        GoalState.READY,
        estimated_cost=Usage(gpu_hours=3),
        allowance=Allowance(goal_id=G, amount=Usage(gpu_hours=1)),
    )
    obj, allowance = reserve(objective(budget=budget(reserved=1)), holding)
    assert allowance.amount == Usage(gpu_hours=3)
    assert obj.budget.reserved == Usage(gpu_hours=3)


def test_holding_more_than_needed_reserves_nothing_more() -> None:
    holding = goal(
        "g",
        GoalState.READY,
        estimated_cost=Usage(gpu_hours=1),
        allowance=Allowance(goal_id=G, amount=Usage(gpu_hours=2)),
    )
    obj, allowance = reserve(objective(budget=budget(reserved=2)), holding)
    assert allowance.amount == Usage(gpu_hours=2)
    assert obj.budget.reserved == Usage(gpu_hours=2)


def test_unaffordable_reservation_is_refused() -> None:
    with pytest.raises(BudgetExceededError):
        reserve(objective(budget=budget(spent=9)), goal("g", estimated_cost=Usage(gpu_hours=3)))


def test_idle_goal_releases_its_allowance() -> None:
    idle = goal("g", GoalState.SUSPENDED, allowance=Allowance(goal_id=G, amount=Usage(gpu_hours=2)))
    obj, released = release_if_idle(objective(budget=budget(reserved=2)), idle)
    assert released.allowance is None
    assert obj.budget.reserved == Usage()


def test_running_job_keeps_the_allowance() -> None:
    busy = goal(
        "g",
        GoalState.BLOCKED,
        allowance=Allowance(goal_id=G, amount=Usage(gpu_hours=2)),
        outstanding_jobs=frozenset({JobId("j")}),
    )
    obj, kept = release_if_idle(objective(budget=budget(reserved=2)), busy)
    assert kept is busy
    assert obj.budget.reserved == Usage(gpu_hours=2)


def test_goal_without_allowance_is_unchanged() -> None:
    plain = goal("g", GoalState.READY)
    obj = objective(budget=budget())
    assert release_if_idle(obj, plain) == (obj, plain)
