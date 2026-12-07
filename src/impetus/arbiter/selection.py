"""Goal selection: the part of the arbiter that differs between policies.

Everything else the arbiter does is shared by every policy: gathering
candidates, admission (scope, permissions, prerequisites, and budget after
what running jobs may still need), urgency estimates, and the decision trace.
So are the commitment manager and the executor behind them, with their
reservations, concurrency, and exactly-once dispatch. A ``Selection`` decides
only:

- ``ranker``: which admitted work is best;
- ``switching``: whether the best work should interrupt the active goal;
- ``stopping``: when to deliver, and what to do when nothing admitted can run.

``Selection()`` is impetus's own rules. Another policy (a first-in-first-out
queue, a preemptive deadline scheduler) replaces these parts and runs on
everything else unchanged, so comparing policies compares goal selection alone.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

from impetus.arbiter.candidates import Waiting
from impetus.arbiter.ranking import Assessed, Ranker, RuleRanker
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import DecisionAction, Event
from impetus.core.snapshot import Snapshot


@runtime_checkable
class Switching(Protocol):
    """Whether a challenger that outranks the active goal should replace it."""

    def decide(self, active: Assessed, challenger: Assessed) -> Switch: ...


@dataclass(frozen=True, slots=True)
class SwitchContext:
    """What a switching rule may weigh beyond the two candidates.

    ``others`` is every admitted candidate this round (for, e.g., how pressed
    the other objectives are); ``progress`` is how far the active goal's
    current step has got (see ``progress``), or ``None`` if unknown.
    """

    now: datetime
    others: Sequence[Assessed]
    progress: float | None


@runtime_checkable
class ContextualSwitching(Switching, Protocol):
    """A switching rule that also weighs the round's context. The arbiter calls
    ``decide_in`` when a rule has it, and ``decide`` otherwise."""

    def decide_in(self, active: Assessed, challenger: Assessed, ctx: SwitchContext) -> Switch: ...


def progress(active: Assessed, snapshot: Snapshot) -> float | None:
    """How far the active goal's current step has got: the time since its
    attempt was dispatched over the step's estimated duration, at most 1.

    ``None`` when the snapshot records no start for it or the step has no
    estimated duration.
    """
    goal = active.candidate.goal
    started = None if goal is None else snapshot.started_at(goal.id)
    step = active.urgency.step
    if started is None or step <= timedelta(0):
        return None
    return min(1.0, max(0.0, (snapshot.taken_at - started) / step))


@dataclass(frozen=True, slots=True)
class Stop:
    """A decision that starts no work: wait, deliver, or deliver partially."""

    action: DecisionAction
    rationale: str
    objective_id: ObjectiveId | None = None


@runtime_checkable
class Stopping(Protocol):
    """When an objective is delivered, and what happens when nothing can run."""

    def ready(
        self,
        trigger: Event,
        snapshot: Snapshot,
        delivery: DeliveryCheck | None,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop | None:
        """Conclude an objective before any work is chosen, or ``None``.

        ``assessed`` and ``waiting`` are this round's candidates and waiting
        goals, so one objective can be concluded while others still have work.
        """
        ...

    def idle(
        self,
        trigger: Event,
        snapshot: Snapshot,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop:
        """Nothing admitted can run: wait, deliver partially, or deliver."""
        ...


class RuleStopping:
    """Impetus's stopping rule.

    - Deliver an objective as soon as its own checks pass, the trigger's
      objective first, so optional extras never hold up a result.
    - Deliver an objective partially as soon as none of its own work can run
      or is running, and every remaining path exceeds the budget, or a goal
      failed after some work succeeded, stating each gap; other objectives'
      work does not hold it open.
    - With nothing admitted to run at all: wait while a job or wake condition
      can still enable progress; deliver partially as above; otherwise deliver
      once some goal is done.

    Work the objective can never run here (a capability it does not permit) is
    not a remaining path, so it never holds up delivery.
    """

    def ready(
        self,
        trigger: Event,
        snapshot: Snapshot,
        delivery: DeliveryCheck | None,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop | None:
        focus = objective_of(trigger, snapshot)
        ordered = sorted(
            (o for o in snapshot.objectives.values() if not o.concluded),
            key=lambda o: (o.id != focus, -o.priority, o.id),
        )
        if delivery is not None:
            for objective in ordered:
                reason = delivery.ready(objective, snapshot)
                if reason:
                    return Stop(
                        DecisionAction.DELIVER,
                        f"{objective.id} is ready to deliver: {reason}",
                        objective.id,
                    )
        for objective in ordered:
            if has_work(objective.id, snapshot, assessed, waiting):
                continue
            if (partial := _partial(objective.id, snapshot, assessed)) is not None:
                return partial
        return None

    def idle(
        self,
        trigger: Event,
        snapshot: Snapshot,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop:
        focus = objective_of(trigger, snapshot)
        objectives = (
            [snapshot.objective(focus)]
            if focus is not None
            else sorted(snapshot.objectives.values(), key=lambda o: (-o.priority, o.id))
        )
        for objective in objectives:
            if objective.concluded:
                continue
            goals = snapshot.goals_for(objective.id)
            pending = [w for w in waiting if w.goal.objective_id == objective.id]
            running = [g for g in goals if g.outstanding_jobs]
            if pending or running:
                names = sorted({g.id for g in running} | {w.goal.id for w in pending})
                return Stop(
                    DecisionAction.WAIT,
                    f"nothing can run now; waiting on {', '.join(names)} to make progress",
                    objective.id,
                )
            if (partial := _partial(objective.id, snapshot, assessed)) is not None:
                return partial
            excluded = _excluded(objective.id, assessed)
            done = any(g.state is GoalState.SATISFIED for g in goals)
            if done and not excluded:
                return Stop(
                    DecisionAction.DELIVER,
                    f"every goal of {objective.id} is finished; delivering",
                    objective.id,
                )
        return Stop(DecisionAction.WAIT, "nothing is runnable", focus)


def _excluded(objective_id: ObjectiveId, assessed: Sequence[Assessed]) -> list[Assessed]:
    """The objective's candidates that were not admitted for reasons that may
    change (budget, prerequisites), as opposed to work it can never run here."""
    return [
        a
        for a in assessed
        if a.candidate.objective.id == objective_id
        and not a.verdict.admitted
        and not a.verdict.out_of_scope
    ]


def has_work(
    objective_id: ObjectiveId,
    snapshot: Snapshot,
    assessed: Sequence[Assessed],
    waiting: Sequence[Waiting],
) -> bool:
    """Whether the objective has work that can run now, is running, or waits to
    be woken."""
    return (
        any(a.candidate.objective.id == objective_id and a.verdict.admitted for a in assessed)
        or any(w.goal.objective_id == objective_id for w in waiting)
        or any(g.outstanding_jobs for g in snapshot.goals_for(objective_id))
    )


def _partial(
    objective_id: ObjectiveId, snapshot: Snapshot, assessed: Sequence[Assessed]
) -> Stop | None:
    """A partial delivery for an objective with nothing left it can do: every
    remaining path exceeds the budget, or a goal failed after some work was
    done. ``None`` otherwise."""
    excluded = _excluded(objective_id, assessed)
    if excluded and all(over_budget(a) for a in excluded):
        outcomes = ", ".join(repr(a.candidate.outcome) for a in excluded)
        return Stop(
            DecisionAction.DELIVER_PARTIAL,
            f"every remaining path exceeds the budget ({outcomes});"
            " delivering the useful partial result",
            objective_id,
        )
    goals = snapshot.goals_for(objective_id)
    done = any(g.state is GoalState.SATISFIED for g in goals)
    failed = [g for g in goals if g.closure_reason is ClosureReason.FAILED]
    if done and not excluded and failed:
        outcomes = ", ".join(repr(g.target_outcome) for g in failed)
        return Stop(
            DecisionAction.DELIVER_PARTIAL,
            f"{outcomes} failed and nothing else can run;"
            " delivering what was done, with what failed",
            objective_id,
        )
    return None


@dataclass(frozen=True, slots=True)
class Selection:
    """A goal-selection policy: how work is ranked, interrupted, and stopped.

    The default is impetus's own rules.
    """

    ranker: Ranker = field(default_factory=RuleRanker)
    switching: Switching = field(default_factory=SwitchingPolicy)
    stopping: Stopping = field(default_factory=RuleStopping)
    lookahead: bool = False
    """Judge urgency on an objective's remaining work, where the domain pack
    estimates it, and reconsider when an objective becomes threatened, rather
    than on the next step alone and 30 minutes before the deadline."""


def over_budget(assessed: Assessed) -> bool:
    """Whether the budget is the only thing keeping this work from running."""
    reasons = assessed.verdict.reasons
    return bool(reasons) and all(r.startswith("over budget") for r in reasons)


def objective_of(trigger: Event, snapshot: Snapshot) -> ObjectiveId | None:
    """The objective an event concerns, through its goal or directly."""
    if trigger.goal_id is not None and trigger.goal_id in snapshot.goals:
        return snapshot.goal(trigger.goal_id).objective_id
    if trigger.objective_id is not None and trigger.objective_id in snapshot.objectives:
        return trigger.objective_id
    return None
