"""Goal-selection policies that compete with impetus on the shared executor.

Each policy is a ``Selection`` (a ranker, a switching rule, and a stopping
rule), listed in ``POLICIES`` with impetus's own rules, and runs through
``eval.systems.on_shared_executor`` (``systems()`` makes all three), so every
policy has
the same admission, budget reservations, concurrency, and exactly-once
dispatch. They differ only in which goal they select, when they switch, and
when they stop.

- **FIFO**: work in the order it arrived, never interrupt the goal in hand, and
  deliver an objective once the queue is drained. This is the persistent task
  queue's policy, on the shared executor.
- **Deadline scheduler**: work on the objective with the highest priority, then
  the nearest deadline, and preempt the goal in hand the moment something is
  strictly better on either; deliver once the queue is drained. It sees the same
  motives and evidence as impetus, so it is the strongest simple competitor:
  it reacts to every change in priority or deadline, with no notion of the cost
  of switching, of deferring work, or of a partial delivery.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from impetus.arbiter.candidates import Candidate, Waiting
from impetus.arbiter.graded import DiscreteInformed, GradedScorer, GradedSwitching, Guarded
from impetus.arbiter.ranking import Assessed, ScoreRanker
from impetus.arbiter.selection import Selection, Stop, has_work
from impetus.arbiter.switching import Switch, SwitchingPolicy
from impetus.core.clock import ManualClock
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import DecisionAction, Event
from impetus.core.snapshot import Snapshot
from impetus.eval.cluster import Environment
from impetus.eval.systems import ImpetusSystem, on_shared_executor
from impetus.runtime.config import Config

LATEST = datetime.max.replace(tzinfo=UTC)
"""Work with no evidence sorts after everything that has some."""


def arrival(candidate: Candidate) -> datetime | None:
    """When the work first arrived: its earliest supporting evidence."""
    times = [e.observed_at for e in candidate.work.evidence]
    return min(times) if times else None


def _arrival_key(assessed: Assessed) -> datetime:
    return arrival(assessed.candidate) or LATEST


class ArrivalOrder:
    """Oldest work first; work that arrived together keeps the order it was
    proposed in, as a queue keeps the order tasks were appended."""

    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]:
        return sorted(assessed, key=_arrival_key)

    def explain(self, better: Assessed, worse: Assessed) -> str:
        return f"queued after {better.candidate.outcome!r}"


class NeverInterrupt:
    """The goal in hand runs until it is done or waits on its own jobs."""

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        return Switch(
            False,
            f"keeping {active.candidate.outcome!r}: work is never interrupted;"
            f" {challenger.candidate.outcome!r} waits its turn",
        )


class WhenDrained:
    """Deliver each objective once its own work is drained.

    An objective is drained when none of its work can run, is running, or waits
    to be woken; other objectives' work does not hold it open. There is no
    delivery check and no partial delivery: whatever was done is delivered.
    Work the budget cannot cover, or that needs an approval the agent lacks, is
    skipped by the shared admission and so never holds an objective open.
    """

    def ready(
        self,
        trigger: Event,
        snapshot: Snapshot,
        delivery: DeliveryCheck | None,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop | None:
        for objective in sorted(snapshot.objectives.values(), key=lambda o: o.id):
            if (
                not objective.concluded
                and snapshot.goals_for(objective.id)
                and not has_work(objective.id, snapshot, assessed, waiting)
            ):
                return Stop(
                    DecisionAction.DELIVER,
                    f"{objective.id}'s work is drained; delivering it",
                    objective.id,
                )
        return None

    def idle(
        self,
        trigger: Event,
        snapshot: Snapshot,
        assessed: Sequence[Assessed],
        waiting: Sequence[Waiting],
    ) -> Stop:
        running = sorted(g.id for g in snapshot.open_goals() if g.outstanding_jobs)
        pending = sorted(w.goal.id for w in waiting)
        if running or pending:
            names = ", ".join(sorted({*running, *pending}))
            return Stop(DecisionAction.WAIT, f"the queue is not drained; waiting on {names}")
        for objective in sorted(snapshot.objectives.values(), key=lambda o: o.id):
            if not objective.concluded and snapshot.goals_for(objective.id):
                return Stop(
                    DecisionAction.DELIVER,
                    f"the queue is drained; delivering {objective.id}",
                    objective.id,
                )
        return Stop(DecisionAction.WAIT, "nothing is queued")


FIFO = Selection(
    ranker=ArrivalOrder(), switching=NeverInterrupt(), stopping=WhenDrained(), lookahead=False
)


def _urgency_key(assessed: Assessed) -> tuple[int, datetime]:
    """Higher priority first, then the nearer deadline; no deadline sorts last."""
    objective = assessed.candidate.objective
    return (-objective.priority, objective.deadline or LATEST)


class DeadlineOrder:
    """Highest objective priority first, then the nearest deadline, then arrival."""

    def rank(self, assessed: Sequence[Assessed]) -> list[Assessed]:
        return sorted(assessed, key=lambda a: (_urgency_key(a), _arrival_key(a)))

    def explain(self, better: Assessed, worse: Assessed) -> str:
        b, w = better.candidate.objective, worse.candidate.objective
        if b.priority != w.priority:
            return f"priority {w.priority} is below {b.priority} for {better.candidate.outcome!r}"
        if _urgency_key(better) != _urgency_key(worse):
            due = b.deadline.isoformat() if b.deadline else "none"
            return f"{better.candidate.outcome!r} is due sooner ({due})"
        return f"queued after {better.candidate.outcome!r}"


class PreemptOnUrgency:
    """Switch the moment a challenger is strictly better on priority or deadline.

    Arrival order alone never interrupts: work that is merely older waits.
    """

    def decide(self, active: Assessed, challenger: Assessed) -> Switch:
        name, other = active.candidate.outcome, challenger.candidate.outcome
        if _urgency_key(challenger) < _urgency_key(active):
            return Switch(
                True, f"preempting {name!r}: {other!r} has a higher priority or a nearer deadline"
            )
        return Switch(False, f"keeping {name!r}: {other!r} is no more urgent")


DEADLINE_SCHEDULER = Selection(
    ranker=DeadlineOrder(), switching=PreemptOnUrgency(), stopping=WhenDrained(), lookahead=False
)


AS_RUN = Selection(switching=SwitchingPolicy(slack_alone_interrupts=True), lookahead=False)
"""Impetus as the experiment ran it: switching on the deadline tier whenever the
challenger has less slack, judged on the next step. Impetus's default
(``Selection()``) again, after strict switching with lookahead missed
deadlines on a third workflow (``docs/lookahead-third-workflow.md``)."""

POLICIES: Mapping[str, Selection] = {
    "impetus": AS_RUN,
    "fifo": FIFO,
    "deadline scheduler": DEADLINE_SCHEDULER,
}
"""The goal-selection policies the experiment compares, by the name each is
reported under. ``AS_RUN`` is impetus's full arbitration as the experiment ran
it: admission, urgency, deliverables unlocked, switching hysteresis, checkpoint
and resume, and honest partial delivery."""


STRICT_SWITCHING = Selection(
    switching=SwitchingPolicy(slack_alone_interrupts=False), lookahead=False
)
"""Impetus, interrupting on the deadline tier only for a threatened deadline,
judged on the next step: the first declared variant
(``docs/goal-selection-experiment.md``), not confirmed on the fresh workflow."""

LOOKAHEAD = Selection(switching=SwitchingPolicy(slack_alone_interrupts=False), lookahead=True)
"""Strict switching with lookahead: urgency judged on an objective's remaining
work, and a decision when an objective becomes threatened
(``docs/strict-switching-confirmation.md``). Not confirmed on a third
workflow (``docs/lookahead-third-workflow.md``); an option, not the default."""

VARIANTS: Mapping[str, Selection] = {"impetus (strict switching)": STRICT_SWITCHING}
"""Declared variants of impetus, tested after the main experiment and reported
beside it (``docs/goal-selection-experiment.md``), never in place of it."""


# ---------------------------------------------------------- graded selection

AS_RUN_GUARDED = Selection(
    switching=Guarded(SwitchingPolicy(slack_alone_interrupts=True)), lookahead=False
)
"""Discrete form, current inputs: impetus's own ranking and switching (less
slack alone interrupts), with the deadline guard (``docs/graded-selection.md``)."""

DISCRETE_INFORMED = Selection(switching=DiscreteInformed(), lookahead=False)
"""Discrete form, plus progress and arousal: a two-level switching threshold
(strict late in a step when nothing else is threatened, eager otherwise)."""

GRADED_URGENCY = Selection(
    ranker=ScoreRanker(GradedScorer()),
    switching=Guarded(SwitchingPolicy(slack_alone_interrupts=True)),
    lookahead=False,
)
"""Graded form, current inputs: ranking by graded value within priority;
switching as ``AS_RUN_GUARDED``."""

GRADED_FULL = Selection(
    ranker=ScoreRanker(GradedScorer()), switching=GradedSwitching(), lookahead=False
)
"""Graded form, plus progress and arousal: ranking by graded value, and a
continuous switching threshold."""

SWITCH_MARGIN_ZERO = Selection(
    switching=SwitchingPolicy(slack_alone_interrupts=True, wait_margin=timedelta(0)),
    lookahead=False,
)
"""Impetus with the switch margin at zero: less slack alone interrupts only if
waiting for the active step would leave the challenger no slack."""

GRADED_CELLS: Mapping[str, Selection] = {
    "discrete, current inputs": AS_RUN_GUARDED,
    "discrete, informed": DISCRETE_INFORMED,
    "graded, current inputs": GRADED_URGENCY,
    "graded, informed": GRADED_FULL,
}
"""The four cells of the pre-registered comparison (``docs/graded-selection.md``):
form (discrete, graded) by information (current inputs; plus progress and
arousal). All have the deadline guard and no lookahead."""

GRADED_REFERENCES: Mapping[str, Selection] = {
    "impetus as it is": AS_RUN,
    "strict switching": STRICT_SWITCHING,
    "lookahead": LOOKAHEAD,
    "switch margin 0": SWITCH_MARGIN_ZERO,
}
"""Reported beside the cells, not part of the comparison's bar."""

GRADED_POLICIES: Mapping[str, Selection] = {**GRADED_CELLS, **GRADED_REFERENCES}
"""Everything the graded-selection test runs; never part of ``POLICIES``."""


def systems(
    policies: Mapping[str, Selection] = POLICIES,
) -> dict[str, Callable[[Config, ManualClock, Environment, Path], ImpetusSystem]]:
    """A system factory for every policy, each on the shared executor."""
    return {name: on_shared_executor(name, policy) for name, policy in policies.items()}
