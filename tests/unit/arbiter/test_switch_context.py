"""A switching rule can weigh the round's context: every admitted candidate, and
how far the active step has got (``SwitchContext``, ``ContextualSwitching``)."""

from dataclasses import dataclass, field, replace
from datetime import timedelta

from impetus.arbiter.policy import RuleArbiter
from impetus.arbiter.ranking import Assessed
from impetus.arbiter.selection import (
    ContextualSwitching,
    SwitchContext,
    Switching,
    progress,
)
from impetus.arbiter.switching import Switch
from impetus.core.budget import Budget, Usage
from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Decision, DecisionAction, Event, EventKind, Goal, Provenance
from impetus.core.snapshot import Snapshot
from tests.factories import NOW, OBJ, goal, objective, proposal
from tests.unit.arbiter.helpers import registry, skill

TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "x"},
)
HOUR_OF_WORK = Usage(gpu_hours=1, minutes=60)


@dataclass
class Weighs:
    """Records the context it is given, and never switches."""

    seen: list[SwitchContext] = field(default_factory=list)
    plain_calls: int = 0

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        self.plain_calls += 1
        return Switch(False, "decided without context")

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch:
        self.seen.append(ctx)
        return Switch(False, "weighed the context")


@dataclass
class Plain:
    calls: int = 0

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        self.calls += 1
        return Switch(False, "plain rule")


def _round(switching: Switching, *, started_minutes_ago: float | None) -> Decision:
    busy = goal("cur", GoalState.ACTIVE, target_outcome="work on cur", estimated_cost=HOUR_OF_WORK)
    started = (
        {}
        if started_minutes_ago is None
        else {busy.id: NOW - timedelta(minutes=started_minutes_ago)}
    )
    seen = Snapshot(
        taken_at=NOW,
        objectives=(objective(budget=Budget(limit=Usage(gpu_hours=10))),),
        goals=(busy,),
        started=started,
    )
    arbiter = RuleArbiter(
        switching=switching,
        new_decision_id=lambda: DecisionId("dec_1"),
        new_goal_id=lambda: GoalId("goal_new"),
    )
    challenger = proposal("validate runs", unlocks=frozenset({"a", "b", "c", "d"}))
    return arbiter.decide(TRIGGER, seen, [challenger], registry(skill("validate")))


def test_a_contextual_rule_is_given_the_round_and_the_progress() -> None:
    rule = Weighs()
    assert isinstance(rule, ContextualSwitching)
    decision = _round(rule, started_minutes_ago=30)
    assert decision.action is DecisionAction.CONTINUE
    assert decision.rationale == "weighed the context"
    [ctx] = rule.seen
    assert ctx.now == NOW
    assert ctx.progress == 0.5
    assert {a.candidate.outcome for a in ctx.others} == {"work on cur", "validate runs"}
    assert rule.plain_calls == 0


def test_a_plain_rule_is_still_asked_without_context() -> None:
    rule = Plain()
    assert not isinstance(rule, ContextualSwitching)
    decision = _round(rule, started_minutes_ago=30)
    assert decision.rationale == "plain rule"
    assert rule.calls == 1


def test_progress_is_unknown_without_a_recorded_start() -> None:
    rule = Weighs()
    _round(rule, started_minutes_ago=None)
    assert rule.seen[0].progress is None


# --------------------------------------------------------------------- progress


def _assessed(work: Goal, *, started_minutes_ago: float | None) -> tuple[Assessed, Snapshot]:
    """The active candidate as the arbiter assessed it, and a snapshot recording
    its start ``started_minutes_ago`` (or none)."""
    rule = Weighs()
    _round(rule, started_minutes_ago=0)
    [active] = [a for a in rule.seen[0].others if a.candidate.is_active]
    started = (
        {}
        if started_minutes_ago is None
        else {work.id: NOW - timedelta(minutes=started_minutes_ago)}
    )
    return active, Snapshot(taken_at=NOW, objectives=(objective(),), goals=(work,), started=started)


def test_progress_is_elapsed_time_over_the_step_capped_at_one() -> None:
    busy = goal("cur", GoalState.ACTIVE, estimated_cost=HOUR_OF_WORK)
    for minutes, expected in ((0, 0.0), (15, 0.25), (60, 1.0), (90, 1.0)):
        active, seen = _assessed(busy, started_minutes_ago=minutes)
        assert progress(active, seen) == expected


def test_progress_is_unknown_without_a_start_or_a_duration() -> None:
    busy = goal("cur", GoalState.ACTIVE, estimated_cost=HOUR_OF_WORK)
    active, seen = _assessed(busy, started_minutes_ago=None)
    assert progress(active, seen) is None
    untimed = Snapshot(
        taken_at=NOW,
        objectives=(objective(),),
        goals=(busy,),
        started={busy.id: NOW - timedelta(minutes=30)},
    )
    no_step = Assessed(active.verdict, replace(active.urgency, step=timedelta(0)))
    assert progress(no_step, untimed) is None
