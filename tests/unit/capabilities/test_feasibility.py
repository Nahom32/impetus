from typing import Any

from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Precondition, Skill, SkillContext
from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import CapabilityKind, Infeasibility, Objective
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, goal, objective, proposal


def snapshot(*objectives: Objective) -> Snapshot:
    return Snapshot(taken_at=NOW, objectives=objectives or (objective(),), goals=[])


def skill(**overrides: Any) -> Skill:
    fields: dict[str, Any] = {
        "name": "validate",
        "kind": CapabilityKind.FUNCTION,
        "description": "Validate finished runs",
        "estimated_cost": Usage(gpu_hours=1),
    }
    return Skill(**(fields | overrides))


def test_feasible_with_published_estimate() -> None:
    result = SkillRegistry([skill()]).assess(proposal(), snapshot())
    assert result.feasible
    assert result.capability == "validate"
    assert result.estimated_cost == Usage(gpu_hours=1)


def test_goal_can_be_assessed_too() -> None:
    result = SkillRegistry([skill()]).assess(goal("g", GoalState.READY), snapshot())
    assert result.feasible


def test_estimator_sees_the_candidate_and_objective() -> None:
    def per_hour_of_budget(ctx: SkillContext) -> Usage:
        return Usage(gpu_hours=ctx.objective.budget.limit["gpu_hours"] / 10)

    result = SkillRegistry([skill(estimator=per_hour_of_budget)]).assess(proposal(), snapshot())
    assert result.estimated_cost == Usage(gpu_hours=1)


def test_grants_can_depend_on_the_objective() -> None:
    gated = skill(permissions=frozenset({"gpu"}))

    def grants(obj: Objective) -> frozenset[str]:
        return frozenset({"gpu"}) if obj.priority > 1 else frozenset()

    registry = SkillRegistry([gated], grants=grants)
    assert not registry.assess(proposal(), snapshot(objective(priority=1))).feasible
    assert registry.assess(proposal(), snapshot(objective(priority=2))).feasible


def test_precondition_sees_the_snapshot() -> None:
    def has_open_goal(ctx: SkillContext) -> bool:
        return bool(ctx.snapshot.open_goals())

    needs_goal = skill(preconditions=(Precondition("a goal is open", has_open_goal),))
    registry = SkillRegistry([needs_goal])
    assert not registry.assess(proposal(), snapshot()).feasible
    with_goal = Snapshot(taken_at=NOW, objectives=[objective()], goals=[goal("g")])
    assert registry.assess(proposal(), with_goal).feasible


def test_precondition_that_raises_counts_as_unmet() -> None:
    def broken(_: SkillContext) -> bool:
        raise RuntimeError("cluster unreachable")

    result = SkillRegistry([skill(preconditions=(Precondition("GPUs free", broken),))]).assess(
        proposal(), snapshot()
    )
    [problem] = result.problems
    assert problem.kind is Infeasibility.PRECONDITION_UNMET
    assert problem.detail == "could not check: GPUs free (RuntimeError: cluster unreachable)"


def test_unknown_objective() -> None:
    other = objective(id=ObjectiveId("obj_other"))
    result = SkillRegistry([skill()]).assess(proposal(), snapshot(other))
    assert result.has(Infeasibility.UNKNOWN_OBJECTIVE)
    assert result.estimated_cost == Usage(gpu_hours=1)


def test_unknown_capability_has_no_estimate() -> None:
    result = SkillRegistry().assess(proposal(), snapshot())
    assert [p.kind for p in result.problems] == [Infeasibility.UNKNOWN_CAPABILITY]
    assert result.estimated_cost is None
