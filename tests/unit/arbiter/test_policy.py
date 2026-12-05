from datetime import timedelta
from typing import Any

import pytest

from impetus.arbiter.policy import RuleArbiter
from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import DecisionId, EventId, GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import Arbiter
from impetus.core.records import (
    Conclusion,
    ConclusionKind,
    Decision,
    DecisionAction,
    Event,
    EventKind,
    Goal,
    Objective,
    Proposal,
    Provenance,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, OBJ, goal, objective, proposal, snapshot
from tests.unit.arbiter.helpers import registry, skill

TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "x"},
)
BUDGET = Budget(limit=Usage(gpu_hours=10), spent=Usage(gpu_hours=2))
NEW_GOAL = GoalId("goal_new")
ARBITER = RuleArbiter(new_decision_id=lambda: DecisionId("dec_1"), new_goal_id=lambda: NEW_GOAL)
SKILLS = registry(skill("validate"), skill("search"), skill("rerun"))


def obj(**overrides: Any) -> Objective:
    return objective(**({"budget": BUDGET} | overrides))


def active(goal_id: str = "cur", **overrides: Any) -> Goal:
    gid = GoalId(goal_id)
    fields: dict[str, Any] = {
        "target_outcome": f"work on {goal_id}",
        "allowance": Allowance(goal_id=gid, amount=Usage(gpu_hours=1)),
    }
    return goal(goal_id, GoalState.ACTIVE, **(fields | overrides))


def decide(snap: Snapshot, *proposals: Proposal, trigger: Event = TRIGGER) -> Decision:
    return ARBITER.decide(trigger, snap, proposals, SKILLS)


def alternatives(decision: Decision) -> dict[str, tuple[bool, bool, str]]:
    return {str(a.subject): (a.selected, a.eligible, a.reason) for a in decision.alternatives}


def test_is_an_arbiter() -> None:
    assert isinstance(ARBITER, Arbiter)


# -------------------------------------------------------------------- dispatch


def test_dispatches_the_best_new_proposal_under_a_fresh_goal_id() -> None:
    best = proposal("validate runs", unlocks=frozenset({"table"}))
    other = proposal("search papers", required_capability="search")
    decision = decide(snapshot(objectives=(obj(),)), other, best)
    assert decision.action is DecisionAction.DISPATCH
    assert decision.goal_id == NEW_GOAL
    assert decision.objective_id == OBJ
    assert decision.id == DecisionId("dec_1")
    assert decision.trigger == TRIGGER.id
    assert decision.decided_at == NOW
    assert decision.rationale == "start 'validate runs': the highest-ranked admitted work"
    alts = alternatives(decision)
    assert alts[best.dedup_key] == (True, True, decision.rationale)
    assert alts[other.dedup_key] == (
        False,
        True,
        "ranked lower: unlocks 0 deliverable(s) against 1 for 'validate runs'",
    )


def test_dispatches_an_existing_goal_by_its_id() -> None:
    ready = goal("ready", GoalState.READY, target_outcome="validate runs", unlocks=frozenset({"t"}))
    decision = decide(
        snapshot(ready, objectives=(obj(),)),
        proposal("search papers", required_capability="search"),
    )
    assert decision.action is DecisionAction.DISPATCH
    assert decision.goal_id == GoalId("ready")


def test_rationale_names_the_deadline_consequence() -> None:
    due = obj(deadline=NOW + timedelta(minutes=60))
    urgent = proposal("validate runs", estimated_cost=Usage(minutes=45))
    decision = decide(snapshot(objectives=(due,)), urgent)
    assert decision.rationale == (
        "start 'validate runs': it takes 45 min and the deadline is in 1 h;"
        " delaying it by more than 15 min jeopardizes delivery"
    )


def test_each_alternative_keeps_the_consequence_of_delaying_it() -> None:
    due = obj(deadline=NOW + timedelta(minutes=60))
    urgent = proposal("validate runs", estimated_cost=Usage(minutes=45))
    relaxed = proposal("tidy logs", estimated_cost=Usage(minutes=5))
    unbounded = obj(id=ObjectiveId("obj_other"))
    elsewhere = proposal("search papers", required_capability="search", objective_id=unbounded.id)
    decision = decide(snapshot(objectives=(due, unbounded)), urgent, relaxed, elsewhere)
    urgency = {str(a.subject): a.urgency for a in decision.alternatives}
    assert urgency == {
        urgent.dedup_key: "takes 45 min and the deadline is in 1 h;"
        " delaying it by more than 15 min jeopardizes delivery",
        relaxed.dedup_key: "takes 5 min, 1 h to the deadline",
        elsewhere.dedup_key: "",  # no deadline, so nothing to lose by waiting
    }


def test_budgets_at_decision_time_are_recorded() -> None:
    decision = decide(snapshot(objectives=(obj(),)), proposal())
    assert dict(decision.budgets) == {OBJ: BUDGET}


# -------------------------------------------------------------- continue/switch


def test_continues_the_active_goal_when_it_ranks_first() -> None:
    decision = decide(
        snapshot(active(unlocks=frozenset({"t"})), objectives=(obj(),)),
        proposal("search papers", required_capability="search"),
    )
    assert decision.action is DecisionAction.CONTINUE
    assert decision.goal_id == GoalId("cur")
    assert decision.rationale == "continue 'work on cur': the highest-ranked admitted work"


def test_keeps_the_active_goal_against_a_small_advantage() -> None:
    challenger = proposal("validate runs", unlocks=frozenset({"table"}))
    decision = decide(snapshot(active(), objectives=(obj(),)), challenger)
    assert decision.action is DecisionAction.CONTINUE
    assert decision.goal_id == GoalId("cur")
    assert decision.rationale.startswith("keeping 'work on cur': 'validate runs' unlocks 1 more")
    selected, eligible, reason = alternatives(decision)[challenger.dedup_key]
    assert (selected, eligible) == (False, True)
    assert reason == decision.rationale


def test_switches_for_a_more_important_objective() -> None:
    urgent_obj = obj(id=ObjectiveId("obj_urgent"), priority=5)
    challenger = proposal("fix outage", objective_id=urgent_obj.id)
    decision = decide(snapshot(active(), objectives=(obj(), urgent_obj)), challenger)
    assert decision.action is DecisionAction.DISPATCH
    assert decision.goal_id == NEW_GOAL
    assert decision.objective_id == urgent_obj.id
    assert decision.rationale == (
        "switching from 'work on cur' to 'fix outage'"
        " (objective priority 1 is below 5 for 'fix outage')"
    )
    _, _, reason = alternatives(decision)["cur"]
    assert reason == "ranked lower: objective priority 1 is below 5 for 'fix outage'"


# ------------------------------------------------------------------- exclusions


def test_excluded_and_waiting_work_is_explained() -> None:
    blocked = goal("blocked", GoalState.BLOCKED, wake_conditions=(WakeOnJob(JobId("j")),))
    missing = proposal("teleport", required_capability="teleport")
    fine = proposal("validate runs")
    decision = decide(snapshot(blocked, objectives=(obj(),)), missing, fine)
    alts = alternatives(decision)
    assert alts[missing.dedup_key] == (False, False, "no capability named teleport")
    assert alts["blocked"] == (False, False, "blocked; waiting to be woken")
    assert alts[fine.dedup_key][0]


# ---------------------------------------------------------------- stopping rule


def test_waits_while_a_job_can_still_enable_progress() -> None:
    blocked = goal(
        "run_c",
        GoalState.BLOCKED,
        wake_conditions=(WakeOnJob(JobId("j")),),
        outstanding_jobs=frozenset({JobId("j")}),
    )
    decision = decide(snapshot(blocked, objectives=(obj(),)))
    assert decision.action is DecisionAction.WAIT
    assert decision.goal_id is None
    assert decision.objective_id == OBJ
    assert decision.rationale == "nothing can run now; waiting on run_c to make progress"


def test_waiting_beats_partial_delivery() -> None:
    blocked = goal("run_c", GoalState.BLOCKED, wake_conditions=(WakeOnJob(JobId("j")),))
    decision = decide(
        snapshot(blocked, objectives=(obj(),)), proposal(estimated_cost=Usage(gpu_hours=50))
    )
    assert decision.action is DecisionAction.WAIT


def test_partial_delivery_when_every_path_exceeds_the_budget() -> None:
    done = goal("run_a", GoalState.SATISFIED)
    rerun = proposal(
        "rerun explainer C", required_capability="rerun", estimated_cost=Usage(gpu_hours=9)
    )
    decision = decide(snapshot(done, objectives=(obj(),)), rerun)
    assert decision.action is DecisionAction.DELIVER_PARTIAL
    assert decision.objective_id == OBJ
    assert decision.rationale == (
        "every remaining path exceeds the budget ('rerun explainer C');"
        " delivering the useful partial result"
    )
    assert alternatives(decision)[rerun.dedup_key] == (
        False,
        False,
        "over budget: 9 gpu_hours needed, 8 left",
    )


def test_delivers_when_every_goal_is_finished() -> None:
    decision = decide(
        snapshot(
            goal("a", GoalState.SATISFIED), goal("b", GoalState.SATISFIED), objectives=(obj(),)
        )
    )
    assert decision.action is DecisionAction.DELIVER
    assert decision.objective_id == OBJ


def test_a_failed_goal_makes_the_delivery_partial() -> None:
    failed = goal(
        "b",
        GoalState.CLOSED,
        target_outcome="diagnose the problem",
        closure_reason=ClosureReason.FAILED,
    )
    decision = decide(snapshot(goal("a", GoalState.SATISFIED), failed, objectives=(obj(),)))
    assert decision.action is DecisionAction.DELIVER_PARTIAL
    assert decision.objective_id == OBJ
    assert "'diagnose the problem' failed" in decision.rationale


def test_a_goal_closed_for_another_reason_does_not() -> None:
    cancelled = goal("b", GoalState.CLOSED, closure_reason=ClosureReason.CANCELLED)
    decision = decide(snapshot(goal("a", GoalState.SATISFIED), cancelled, objectives=(obj(),)))
    assert decision.action is DecisionAction.DELIVER


def test_work_that_can_never_run_here_does_not_hold_back_partial_delivery() -> None:
    blocked_by_scope = proposal("teleport", required_capability="teleport")
    too_big = proposal("rerun", required_capability="rerun", estimated_cost=Usage(gpu_hours=50))
    decision = decide(
        snapshot(goal("a", GoalState.SATISFIED), objectives=(obj(),)), blocked_by_scope, too_big
    )
    assert decision.action is DecisionAction.DELIVER_PARTIAL
    excluded = {str(a.subject): a.reason for a in decision.alternatives if not a.eligible}
    assert excluded[blocked_by_scope.dedup_key] == "no capability named teleport"


def test_one_objective_is_delivered_partially_while_another_has_work() -> None:
    other = ObjectiveId("obj_other")
    busy = goal("b", GoalState.READY, objective_id=other, required_capability="validate")
    too_big = proposal("rerun", required_capability="rerun", estimated_cost=Usage(gpu_hours=50))
    snap = snapshot(goal("a", GoalState.SATISFIED), busy, objectives=(obj(), obj(id=other)))
    decision = decide(snap, too_big)
    # the stuck objective is concluded at once, rather than waiting for the other to finish
    assert (decision.action, decision.objective_id) == (DecisionAction.DELIVER_PARTIAL, OBJ)
    assert "every remaining path exceeds the budget ('rerun')" in decision.rationale


def test_an_objective_with_work_left_is_not_delivered_partially() -> None:
    queued = goal("q", GoalState.READY, required_capability="validate")
    too_big = proposal("rerun", required_capability="rerun", estimated_cost=Usage(gpu_hours=50))
    snap = snapshot(goal("a", GoalState.SATISFIED), queued, objectives=(obj(),))
    assert decide(snap, too_big).action is DecisionAction.DISPATCH


def test_mixed_exclusions_that_may_change_do_not_deliver_partially() -> None:
    prerequisite = goal("p", GoalState.READY, required_capability="search")
    waiting = goal("w", GoalState.READY, dependencies=frozenset({GoalId("p")}))
    too_big = proposal("rerun", required_capability="rerun", estimated_cost=Usage(gpu_hours=50))
    snap = snapshot(goal("a", GoalState.SATISFIED), prerequisite, waiting, objectives=(obj(),))
    decision = decide(snap, too_big)
    assert decision.action is DecisionAction.DISPATCH  # the prerequisite can still run


def test_work_not_permitted_does_not_block_delivery() -> None:
    scoped = obj(permitted_capabilities=frozenset({"validate"}))
    extra = proposal("search for more", required_capability="search")
    decision = decide(snapshot(goal("a", GoalState.SATISFIED), objectives=(scoped,)), extra)
    assert decision.action is DecisionAction.DELIVER
    [alternative] = decision.alternatives
    assert not alternative.eligible
    assert alternative.reason == f"objective {OBJ} does not allow search"


class Ready:
    """A delivery check that passes once ``goal_id`` is satisfied."""

    def __init__(self, goal_id: str) -> None:
        self.goal_id = GoalId(goal_id)

    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        goal = snapshot.goals.get(self.goal_id)
        if goal is not None and goal.state is GoalState.SATISFIED:
            return f"{self.goal_id} passed its checks"
        return None


def test_a_delivery_check_delivers_ahead_of_optional_work() -> None:
    arbiter = RuleArbiter(
        new_decision_id=lambda: DecisionId("dec_1"),
        new_goal_id=lambda: NEW_GOAL,
        delivery=Ready("a"),
    )
    extra = proposal("run a fourth explainer")
    snap = snapshot(goal("a", GoalState.SATISFIED), objectives=(obj(),))
    decision = arbiter.decide(TRIGGER, snap, [extra], SKILLS)
    assert decision.action is DecisionAction.DELIVER
    assert decision.objective_id == OBJ
    assert decision.rationale == f"{OBJ} is ready to deliver: a passed its checks"
    [alternative] = decision.alternatives
    assert (alternative.selected, alternative.eligible) == (False, True)
    assert alternative.reason == f"not needed: {OBJ} is delivered without it"

    not_yet = arbiter.decide(
        TRIGGER, snapshot(goal("a", GoalState.READY), objectives=(obj(),)), [], SKILLS
    )
    assert not_yet.action is DecisionAction.DISPATCH

    done = obj(conclusion=Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="x"))
    again = arbiter.decide(
        TRIGGER, snapshot(goal("a", GoalState.SATISFIED), objectives=(done,)), [], SKILLS
    )
    assert again.action is DecisionAction.WAIT


def test_nothing_at_all_waits() -> None:
    decision = decide(snapshot(objectives=(obj(),)))
    assert decision.action is DecisionAction.WAIT
    assert decision.alternatives == ()


@pytest.mark.parametrize("trigger_objective", [None, ObjectiveId("obj_unknown")])
def test_stopping_rule_without_a_known_trigger_objective(
    trigger_objective: ObjectiveId | None,
) -> None:
    trigger = Event(
        id=EventId("evt_t"),
        kind=EventKind.TIMER,
        occurred_at=NOW,
        provenance=Provenance(source="timer", received_at=NOW),
        objective_id=trigger_objective,
    )
    decision = decide(
        snapshot(goal("a", GoalState.SATISFIED), objectives=(obj(),)), trigger=trigger
    )
    assert decision.action is DecisionAction.DELIVER
    assert decision.objective_id == OBJ


# ------------------------------------------------------------ concluded objectives


def test_concluded_objectives_take_no_more_work() -> None:
    done = obj(conclusion=Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="delivered"))
    ready = goal("ready", GoalState.READY)
    decision = decide(
        snapshot(ready, goal("a", GoalState.SATISFIED), objectives=(done,)), proposal()
    )
    assert decision.action is DecisionAction.WAIT
    assert decision.alternatives == ()
