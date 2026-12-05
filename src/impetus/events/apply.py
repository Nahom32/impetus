"""Applies an event to the goal store.

Applying an event updates evidence and actual usage, then wakes goals whose wake
conditions it satisfies. It never chooses what to do next: adopting, starting,
suspending, and closing goals belong to the arbiter and commitment manager,
which see the event after it is applied.

Accounting: a goal's allowance is capacity reserved from its objective's budget.
Executors report cumulative usage per attempt; it is settled once, when the
attempt's final outcome arrives. Until then the reservation covers it. On
settlement the used part of the allowance becomes spend, the rest stays
reserved for the goal, and any overrun is recorded as spend as reported.

An observation may report what producing it cost in ``data["usage"]`` (an
interpreter's model calls, for example). That is charged as spend to the
observation's objective, once, because the event is applied once.

A goal that is already Satisfied or Closed keeps its reservation while its jobs
run. A late final outcome for it is settled the same way, without reopening the
goal, and once no jobs remain its unused allowance goes back to the budget.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from impetus.core.budget import Allowance, Usage
from impetus.core.ids import GoalId, ObjectiveId, attempt_id
from impetus.core.lifecycle import TERMINAL_STATES, GoalState
from impetus.core.protocols import Clock, GoalStore, UnitOfWork
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Objective,
    Outcome,
    OutcomeStatus,
    observed_evidence,
)
from impetus.core.snapshot import Snapshot
from impetus.events.adapter import EventAdapter, RawInput
from impetus.events.dedup import Applied, apply_once
from impetus.events.wake import WAKEABLE_STATES, is_met, wake


@dataclass(frozen=True, slots=True, kw_only=True)
class Effects:
    """What applying one event changed."""

    updated: frozenset[GoalId] = frozenset()
    """Goals the event changed, including any it woke."""
    settled: Usage | None = None
    """Usage recorded as spend, if the event settled an attempt."""
    woken: tuple[GoalId, ...] = ()
    """Goals moved back to Ready, in the order they woke."""
    notes: tuple[str, ...] = ()
    """Why parts of the event were ignored."""


@dataclass(slots=True)
class _Changes:
    snapshot: Snapshot
    goals: dict[GoalId, Goal] = field(default_factory=dict)
    objectives: dict[ObjectiveId, Objective] = field(default_factory=dict)
    settled: Usage | None = None
    woken: list[GoalId] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def goal(self, goal_id: GoalId) -> Goal | None:
        return self.goals.get(goal_id) or self.snapshot.goals.get(goal_id)

    def objective(self, objective_id: ObjectiveId) -> Objective:
        return self.objectives.get(objective_id) or self.snapshot.objective(objective_id)

    def all_goals(self) -> dict[GoalId, Goal]:
        return {**self.snapshot.goals, **self.goals}

    def effects(self) -> Effects:
        return Effects(
            updated=frozenset(self.goals),
            settled=self.settled,
            woken=tuple(self.woken),
            notes=tuple(self.notes),
        )


def apply_event(uow: UnitOfWork, event: Event) -> Effects:
    """Apply an event that has just been recorded in ``uow``."""
    changes = _Changes(uow.snapshot())
    match event.kind:
        case EventKind.OUTCOME:
            assert event.outcome is not None
            _apply_outcome(uow, changes, event, event.outcome)
        case EventKind.OBSERVATION:
            evidence = observed_evidence(event)
            if event.goal_id is not None:
                _attach(changes, event.goal_id, (evidence,))
            if "usage" in evidence.data:
                _charge(changes, event, evidence.data["usage"])
        case _:
            pass
    _wake_goals(changes, event)
    for objective in changes.objectives.values():
        uow.save_objective(objective)
    for goal in changes.goals.values():
        uow.save_goal(goal)
    return changes.effects()


def _charge(changes: _Changes, event: Event, reported: object) -> None:
    """Record what producing an observation cost, e.g. an interpreter's model calls."""
    goal = None if event.goal_id is None else changes.goal(event.goal_id)
    objective_id = event.objective_id or (None if goal is None else goal.objective_id)
    if objective_id is None or objective_id not in changes.snapshot.objectives:
        changes.notes.append(f"usage reported by {event.id} has no known objective to charge")
        return
    try:
        if not isinstance(reported, Mapping):
            raise TypeError(f"expected a mapping, got {type(reported).__name__}")
        usage = Usage({str(k): float(v) for k, v in reported.items()})
    except (TypeError, ValueError) as exc:
        changes.notes.append(f"usage reported by {event.id} is malformed: {exc}")
        return
    if usage.is_zero:
        return
    objective = changes.objective(objective_id)
    changes.objectives[objective_id] = replace(
        objective, budget=replace(objective.budget, spent=objective.budget.spent + usage)
    )
    changes.settled = usage if changes.settled is None else changes.settled + usage


def _attach(changes: _Changes, goal_id: GoalId, evidence: tuple[Evidence, ...]) -> None:
    goal = changes.goal(goal_id)
    if goal is None:
        changes.notes.append(f"evidence for unknown goal {goal_id} was not attached")
        return
    new = tuple(e for e in evidence if e not in goal.evidence)
    if new:
        changes.goals[goal_id] = replace(goal, evidence=goal.evidence + new)


def _apply_outcome(uow: UnitOfWork, changes: _Changes, event: Event, outcome: Outcome) -> None:
    goal = changes.goal(outcome.goal_id)
    if goal is None:
        changes.notes.append(f"outcome for unknown goal {outcome.goal_id} was recorded only")
        return
    earlier = [e for e in uow.outcomes_for(outcome.attempt_id) if e.id != event.id]
    final = next((e.outcome for e in earlier if e.outcome and e.outcome.is_final), None)
    if final is not None:
        changes.notes.append(
            f"attempt {outcome.attempt_id} already reported {final.status};"
            f" this {outcome.status} report was recorded only"
        )
        return
    finished = goal.state in TERMINAL_STATES
    if finished and not outcome.is_final:
        changes.notes.append(f"progress for {goal.state} goal {goal.id} was recorded only")
        return

    _attach(changes, goal.id, outcome.evidence + _report_evidence(event, outcome))
    goal = changes.goal(goal.id)
    assert goal is not None
    if finished:
        # A late callback: settle what the job cost, but never reopen the goal.
        goal = _release_if_idle(changes, _settle(changes, goal, outcome))
        changes.notes.append(f"settled a late outcome for {goal.state} goal {goal.id}")
    elif outcome.is_final:
        goal = _record_pause(_settle(changes, goal, outcome), outcome)
    elif outcome.job_id is not None and outcome.job_id not in goal.outstanding_jobs:
        owner = changes.snapshot.goal_for_job(outcome.job_id)
        if owner is None:
            goal = replace(goal, outstanding_jobs=goal.outstanding_jobs | {outcome.job_id})
        else:
            changes.notes.append(f"job {outcome.job_id} is already outstanding on {owner.id}")
    if goal != changes.goal(goal.id):
        changes.goals[goal.id] = goal


def _record_pause(goal: Goal, outcome: Outcome) -> Goal:
    """When paused work's stopped attempt reports, note how far it got.

    The checkpoint of a goal paused by an interruption names the attempt that
    was stopped; its ``cancelled`` report says how much of the work was done
    (``progress``, if the executor knows), so the resumed attempt is briefed to
    continue from there.
    """
    checkpoint = goal.checkpoint
    if goal.state is not GoalState.SUSPENDED or checkpoint is None:
        return goal
    paused = checkpoint.data.get("paused_attempt")
    if (
        not isinstance(paused, int)
        or outcome.status is not OutcomeStatus.CANCELLED
        or outcome.attempt_id != attempt_id(goal.id, paused)
    ):
        return goal
    progress = next(
        (e.data["progress"] for e in outcome.evidence if isinstance(e.data.get("progress"), float)),
        None,
    )
    if progress is None:
        return goal
    return replace(
        goal,
        checkpoint=replace(
            checkpoint,
            summary=f"{checkpoint.summary}; {progress:.0%} of the work was done",
            data={**checkpoint.data, "progress": progress},
        ),
    )


def _report_evidence(event: Event, outcome: Outcome) -> tuple[Evidence, ...]:
    """Evidence of a final result and the artifacts it produced."""
    if not outcome.is_final:
        return ()
    return (
        Evidence(
            source=event.provenance.source,
            claim=f"attempt {outcome.attempt_id} {outcome.status}",
            observed_at=event.occurred_at,
            refs=outcome.artifacts,
        ),
    )


def _settle(changes: _Changes, goal: Goal, outcome: Outcome) -> Goal:
    """Record the attempt's final usage against the goal's allowance and objective."""
    held = Usage() if goal.allowance is None else goal.allowance.amount
    left = held.saturating_sub(outcome.usage)
    objective = changes.objective(goal.objective_id)
    changes.objectives[objective.id] = replace(
        objective, budget=objective.budget.settle(reserved=held - left, actual=outcome.usage)
    )
    changes.settled = outcome.usage
    jobs = goal.outstanding_jobs - {outcome.job_id} if outcome.job_id else goal.outstanding_jobs
    allowance = None if goal.allowance is None else Allowance(goal_id=goal.id, amount=left)
    return replace(goal, allowance=allowance, outstanding_jobs=jobs)


def _release_if_idle(changes: _Changes, goal: Goal) -> Goal:
    """Return a finished goal's unused allowance once none of its jobs are running."""
    if goal.outstanding_jobs or goal.allowance is None:
        return goal
    objective = changes.objective(goal.objective_id)
    changes.objectives[objective.id] = replace(
        objective, budget=objective.budget.release(goal.allowance.amount)
    )
    return replace(goal, allowance=None)


def _wake_goals(changes: _Changes, event: Event) -> None:
    """Wake goals until no further wake condition is met.

    Waking a goal changes its state, which can satisfy another goal's
    ``WakeOnGoal`` condition, so this repeats until nothing more wakes.
    """
    before = dict(changes.snapshot.goals)
    while True:
        after = changes.all_goals()
        ready = [
            goal
            for goal in after.values()
            if goal.state in WAKEABLE_STATES
            and any(
                is_met(c, goal, event, before=before, after=after) for c in goal.wake_conditions
            )
        ]
        if not ready:
            return
        for goal in sorted(ready, key=lambda g: g.id):
            changes.goals[goal.id] = wake(goal)
            changes.woken.append(goal.id)


class EventProcessor:
    """Normalizes raw inputs and applies each resulting event exactly once."""

    def __init__(self, store: GoalStore, clock: Clock) -> None:
        self._store = store
        self._adapter = EventAdapter(clock)

    def ingest(self, raw: RawInput) -> Applied[Effects]:
        return self.apply(self._adapter.normalize(raw))

    def apply(self, event: Event) -> Applied[Effects]:
        return apply_once(self._store, event, apply_event)
