from datetime import timedelta
from typing import Any

from impetus.arbiter.admission import admit, outstanding_reserve
from impetus.arbiter.candidates import Candidate, gather
from impetus.capabilities.skill import Precondition
from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective
from tests.factories import NOW, evidence, goal, objective, proposal, snapshot
from tests.unit.arbiter.helpers import registry, skill

BUDGET = Budget(limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=6), reserved=Usage(gpu_hours=1))


def obj(**overrides: Any) -> Objective:
    return objective(**({"budget": BUDGET} | overrides))


# ----------------------------------------------------------------- gathering


def test_gather_runnable_goals_and_fresh_proposals() -> None:
    ready = goal("ready", GoalState.READY)
    blocked = goal("blocked", GoalState.BLOCKED)
    fresh = proposal("search papers")
    candidates, waiting = gather(snapshot(ready, blocked), [fresh])
    assert [c.subject for c in candidates] == [GoalId("ready"), fresh.dedup_key]
    assert [w.goal.id for w in waiting] == [GoalId("blocked")]
    assert "waiting to be woken" in waiting[0].reason


def test_running_foreground_work_stays_the_active_candidate() -> None:
    running = goal(
        "doing",
        GoalState.ACTIVE,
        allowance=Allowance(goal_id=GoalId("doing"), amount=Usage(gpu_hours=1)),
        outstanding_jobs=frozenset({JobId("j")}),
    )
    candidates, waiting = gather(snapshot(running), [], foreground=lambda g: True)
    assert [c.subject for c in candidates] == [GoalId("doing")]
    assert candidates[0].is_active
    assert waiting == []
    external, waiting = gather(snapshot(running), [])
    assert external == []
    assert "waiting on its running jobs" in waiting[0].reason


def test_proposal_for_an_open_goal_is_folded_into_it() -> None:
    existing = goal("v", GoalState.READY, target_outcome="validate runs")
    again = proposal("Validate  runs", unlocks=frozenset({"report"}))
    [candidate], _ = gather(snapshot(existing), [again])
    assert candidate.goal == existing
    assert candidate.proposal == again
    assert candidate.unlocks == {"report"}


def test_proposal_for_a_waiting_goal_does_not_make_it_runnable() -> None:
    blocked = goal("v", GoalState.BLOCKED, target_outcome="validate runs")
    candidates, waiting = gather(snapshot(blocked), [proposal("validate runs")])
    assert candidates == []
    assert len(waiting) == 1


def test_proposal_for_unknown_objective_is_dropped() -> None:
    stray = proposal(objective_id=ObjectiveId("obj_gone"))
    assert gather(snapshot(), [stray]) == ([], [])


# ----------------------------------------------------------------- admission


def test_admitted_with_the_larger_cost_estimate() -> None:
    candidate = Candidate(obj(), proposal=proposal(estimated_cost=Usage(gpu_hours=1, api_calls=3)))
    verdict = admit(
        candidate, snapshot(objectives=(obj(),)), registry(skill(cost=Usage(gpu_hours=2))), NOW
    )
    assert verdict.admitted
    assert verdict.cost == Usage(gpu_hours=2, api_calls=3)


def test_capability_problems_exclude() -> None:
    gated = skill(
        permissions=frozenset({"cluster"}),
        preconditions=(Precondition("GPUs free", lambda _: False),),
    )
    candidate = Candidate(obj(), proposal=proposal())
    verdict = admit(candidate, snapshot(objectives=(obj(),)), registry(gated), NOW)
    assert verdict.reasons == ("validate needs cluster", "not met: GPUs free")


def test_missing_capability_excludes() -> None:
    candidate = Candidate(obj(), proposal=proposal(required_capability="teleport"))
    verdict = admit(candidate, snapshot(objectives=(obj(),)), registry(), NOW)
    assert verdict.reasons == ("no capability named teleport",)


def test_scope_excludes() -> None:
    scoped = obj(permitted_capabilities=frozenset({"search"}))
    verdict = admit(
        Candidate(scoped, proposal=proposal()), snapshot(objectives=(scoped,)), registry(), NOW
    )
    assert verdict.reasons == ("objective obj_compare does not allow validate",)


def test_passed_deadline_excludes() -> None:
    late = obj(deadline=NOW - timedelta(minutes=1))
    verdict = admit(
        Candidate(late, proposal=proposal()), snapshot(objectives=(late,)), registry(), NOW
    )
    assert verdict.reasons == ("objective obj_compare passed its deadline",)


def test_unsatisfied_prerequisites_exclude() -> None:
    dep = goal("dep", GoalState.READY)
    waits = goal("w", GoalState.READY, dependencies=frozenset({dep.id}))
    snap = snapshot(dep, waits, objectives=(obj(),))
    verdict = admit(Candidate(obj(), waits), snap, registry(), NOW)
    assert verdict.reasons == ("waiting on prerequisites: dep",)
    done = goal("dep", GoalState.SATISFIED)
    assert admit(
        Candidate(obj(), waits), snapshot(done, waits, objectives=(obj(),)), registry(), NOW
    ).admitted


def test_over_budget_excludes() -> None:
    big = proposal(estimated_cost=Usage(gpu_hours=4))
    verdict = admit(Candidate(obj(), proposal=big), snapshot(objectives=(obj(),)), registry(), NOW)
    assert verdict.reasons == ("over budget: 4 gpu_hours needed, 3 left",)


def test_held_allowance_counts_toward_the_cost() -> None:
    holding = goal(
        "g",
        GoalState.READY,
        estimated_cost=Usage(gpu_hours=4),
        allowance=Allowance(goal_id=GoalId("g"), amount=Usage(gpu_hours=1)),
    )
    verdict = admit(
        Candidate(obj(), holding), snapshot(holding, objectives=(obj(),)), registry(), NOW
    )
    assert verdict.admitted


def test_unconstrained_resources_never_exclude() -> None:
    lots = proposal(estimated_cost=Usage(api_calls=10_000))
    verdict = admit(Candidate(obj(), proposal=lots), snapshot(objectives=(obj(),)), registry(), NOW)
    assert verdict.admitted


def test_active_goal_is_not_readmitted() -> None:
    late = obj(deadline=NOW - timedelta(minutes=1))
    running = goal("g", GoalState.ACTIVE, estimated_cost=Usage(gpu_hours=50))
    verdict = admit(
        Candidate(late, running), snapshot(running, objectives=(late,)), registry(), NOW
    )
    assert verdict.admitted
    assert verdict.cost == Usage(gpu_hours=50)


def test_every_reason_is_reported() -> None:
    late = obj(deadline=NOW, permitted_capabilities=frozenset())
    big = proposal(estimated_cost=Usage(gpu_hours=9), evidence=(evidence(),))
    verdict = admit(Candidate(late, proposal=big), snapshot(objectives=(late,)), registry(), NOW)
    assert len(verdict.reasons) == 3


# ------------------------------------------------- reserve for outstanding jobs

JOB_COST = Usage(gpu_hours=2)


def running(goal_id: str, state: GoalState, held: Usage | None) -> Goal:
    """A goal in ``state`` with one outstanding job, holding ``held`` (if any)."""
    gid = GoalId(goal_id)
    return goal(
        goal_id,
        state,
        estimated_cost=JOB_COST,
        outstanding_jobs=frozenset({JobId(f"job_{goal_id}")}),
        allowance=None if held is None else Allowance(goal_id=gid, amount=held),
    )


def test_uncovered_outstanding_job_is_reserved_first() -> None:
    finishing = running("old", GoalState.CLOSED, held=None)
    snap = snapshot(finishing, objectives=(obj(),))
    assert outstanding_reserve(obj(), snap) == JOB_COST
    verdict = admit(
        Candidate(obj(), proposal=proposal(estimated_cost=Usage(gpu_hours=2))),
        snap,
        registry(),
        NOW,
    )
    assert verdict.reasons == (
        "over budget: 2 gpu_hours needed, 1 left after keeping 2 for outstanding jobs",
    )


def test_covered_outstanding_job_needs_no_extra_reserve() -> None:
    covered = running("b", GoalState.BLOCKED, held=JOB_COST)
    snap = snapshot(covered, objectives=(obj(),))
    assert outstanding_reserve(obj(), snap) == Usage()
    assert admit(
        Candidate(obj(), proposal=proposal(estimated_cost=Usage(gpu_hours=3))),
        snap,
        registry(),
        NOW,
    ).admitted


def test_partly_covered_job_reserves_the_difference() -> None:
    partly = running("b", GoalState.BLOCKED, held=Usage(gpu_hours=0.5))
    assert outstanding_reserve(obj(), snapshot(partly, objectives=(obj(),))) == Usage(gpu_hours=1.5)


def test_goals_without_outstanding_jobs_reserve_nothing() -> None:
    idle = goal("idle", GoalState.READY, estimated_cost=JOB_COST)
    assert outstanding_reserve(obj(), snapshot(idle, objectives=(obj(),))) == Usage()
