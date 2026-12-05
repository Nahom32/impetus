"""The competing goal-selection policies, on fixture snapshots."""

from datetime import timedelta
from typing import Any

from impetus.arbiter.admission import Verdict
from impetus.arbiter.candidates import Candidate, Waiting
from impetus.arbiter.ranking import Assessed
from impetus.arbiter.urgency import Threat, Urgency
from impetus.core.budget import Usage
from impetus.core.ids import EventId, JobId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Conclusion,
    ConclusionKind,
    DecisionAction,
    Event,
    EventKind,
    Provenance,
)
from impetus.eval.policies import (
    DEADLINE_SCHEDULER,
    FIFO,
    ArrivalOrder,
    DeadlineOrder,
    NeverInterrupt,
    PreemptOnUrgency,
    WhenDrained,
    arrival,
)
from tests.factories import NOW, OBJ, evidence, goal, objective, proposal, snapshot

TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "x"},
)


def work(outcome: str, minutes: int, **objective_fields: Any) -> Assessed:
    """Work proposed ``minutes`` after NOW, under its own objective."""
    obj = objective(id=ObjectiveId(f"obj_{outcome}"), **objective_fields)
    found = evidence(observed_at=NOW + timedelta(minutes=minutes))
    item = proposal(outcome, objective_id=obj.id, evidence=(found,))
    return Assessed(
        Verdict(Candidate(obj, proposal=item), Usage(gpu_hours=1)),
        Urgency(Threat.NONE, None, "no deadline"),
    )


# ------------------------------------------------------------------- FIFO


def test_fifo_works_in_arrival_order() -> None:
    first, second, third = work("a", 0), work("b", 5), work("c", 10)
    assert ArrivalOrder().rank([third, first, second]) == [first, second, third]
    assert arrival(second.candidate) == NOW + timedelta(minutes=5)
    assert ArrivalOrder().explain(first, second) == "queued after 'a'"


def test_work_that_arrived_together_keeps_its_proposed_order() -> None:
    x, y = work("y", 0), work("x", 0)
    assert ArrivalOrder().rank([x, y]) == [x, y]


def test_fifo_never_interrupts_the_goal_in_hand() -> None:
    switch = NeverInterrupt().decide(work("a", 0), work("urgent", 0, priority=9))
    assert not switch.switch
    assert "'urgent' waits its turn" in switch.reason


def test_fifo_waits_until_the_queue_is_drained() -> None:
    busy = goal("a", GoalState.BLOCKED, outstanding_jobs=frozenset({JobId("j")}))
    stop = WhenDrained().idle(TRIGGER, snapshot(busy), [], [])
    assert (stop.action, stop.rationale) == (
        DecisionAction.WAIT,
        "the queue is not drained; waiting on a",
    )
    asleep = goal("b", GoalState.SUSPENDED)
    stop = WhenDrained().idle(TRIGGER, snapshot(asleep), [], [Waiting(asleep, "suspended")])
    assert stop.action is DecisionAction.WAIT


def test_fifo_delivers_whatever_was_done_once_drained() -> None:
    done = goal("a", GoalState.SATISFIED)
    stop = WhenDrained().idle(TRIGGER, snapshot(done), [], [])
    assert (stop.action, stop.objective_id) == (DecisionAction.DELIVER, OBJ)


def test_fifo_delivers_an_objective_once_its_own_work_is_drained() -> None:
    other = ObjectiveId("obj_b")
    busy_elsewhere = snapshot(
        goal("a", GoalState.SATISFIED),
        goal("b", GoalState.BLOCKED, objective_id=other, outstanding_jobs=frozenset({JobId("j")})),
        objectives=(objective(), objective(id=other)),
    )
    stop = WhenDrained().ready(TRIGGER, busy_elsewhere, None, [], [])
    assert stop is not None
    assert (stop.action, stop.objective_id) == (DecisionAction.DELIVER, OBJ)
    # its own work still to run holds it open, whatever its checks say
    queued = work("validate", 0)
    mine = queued.candidate.objective
    still = snapshot(goal("a", GoalState.SATISFIED, objective_id=mine.id), objectives=(mine,))
    assert WhenDrained().ready(TRIGGER, still, None, [queued], []) is None
    running = goal("a", GoalState.BLOCKED, outstanding_jobs=frozenset({JobId("j")}))
    assert WhenDrained().ready(TRIGGER, snapshot(running), None, [], []) is None


def test_fifo_delivers_each_objective_in_turn_and_waits_with_nothing_queued() -> None:
    other = ObjectiveId("obj_b")
    delivered = objective(conclusion=Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="done"))
    snap = snapshot(
        goal("a", GoalState.SATISFIED),
        goal("b", GoalState.SATISFIED, objective_id=other),
        objectives=(delivered, objective(id=other)),
    )
    stop = WhenDrained().idle(TRIGGER, snap, [], [])
    assert (stop.action, stop.objective_id) == (DecisionAction.DELIVER, other)
    assert WhenDrained().idle(TRIGGER, snapshot(), [], []).action is DecisionAction.WAIT


def test_the_fifo_policy_bundles_its_parts() -> None:
    assert isinstance(FIFO.ranker, ArrivalOrder)
    assert isinstance(FIFO.switching, NeverInterrupt)
    assert isinstance(FIFO.stopping, WhenDrained)


# ------------------------------------------------------- deadline scheduler


def test_the_scheduler_ranks_priority_then_deadline_then_arrival() -> None:
    soon = NOW + timedelta(hours=1)
    later = NOW + timedelta(hours=5)
    important = work("important", 30, priority=3)
    due_soon = work("due soon", 20, deadline=soon)
    due_later = work("due later", 0, deadline=later)
    no_deadline_old = work("old", 0)
    no_deadline_new = work("new", 10)
    ranked = DeadlineOrder().rank(
        [no_deadline_new, due_later, no_deadline_old, important, due_soon]
    )
    assert ranked == [important, due_soon, due_later, no_deadline_old, no_deadline_new]
    order = DeadlineOrder()
    assert order.explain(important, due_soon) == "priority 1 is below 3 for 'important'"
    assert order.explain(due_soon, due_later).startswith("'due soon' is due sooner")
    assert order.explain(no_deadline_old, no_deadline_new) == "queued after 'old'"


def test_the_scheduler_preempts_only_for_something_more_urgent() -> None:
    active = work("a", 0)
    assert PreemptOnUrgency().decide(active, work("b", 5, priority=2)).switch
    assert PreemptOnUrgency().decide(active, work("c", 5, deadline=NOW)).switch
    older = PreemptOnUrgency().decide(work("a", 10), work("older", 0))
    assert not older.switch
    assert older.reason == "keeping 'a': 'older' is no more urgent"


def test_the_scheduler_policy_bundles_its_parts() -> None:
    assert isinstance(DEADLINE_SCHEDULER.ranker, DeadlineOrder)
    assert isinstance(DEADLINE_SCHEDULER.switching, PreemptOnUrgency)
    assert isinstance(DEADLINE_SCHEDULER.stopping, WhenDrained)


def test_the_experiment_keeps_the_rule_it_ran_with() -> None:
    from impetus.arbiter.switching import SwitchingPolicy
    from impetus.eval.policies import POLICIES, STRICT_SWITCHING

    assert POLICIES["impetus"].switching == SwitchingPolicy(slack_alone_interrupts=True)
    assert not POLICIES["impetus"].lookahead
    assert STRICT_SWITCHING.switching == SwitchingPolicy(slack_alone_interrupts=False)
    assert not STRICT_SWITCHING.lookahead


def test_the_default_is_the_rule_the_experiments_ran_with() -> None:
    from impetus.arbiter.selection import Selection
    from impetus.eval.policies import AS_RUN, LOOKAHEAD

    default = Selection()
    assert (default.switching, default.lookahead) == (AS_RUN.switching, False)
    assert LOOKAHEAD.lookahead  # an option, pinned explicitly
    for pinned in (FIFO, DEADLINE_SCHEDULER):
        assert not pinned.lookahead
