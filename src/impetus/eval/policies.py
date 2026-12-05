"""Goal-selection policies that compete with impetus on the shared executor.

Each policy is a ``Selection`` (a ranker, a switching rule, and a stopping
rule) and runs through ``eval.systems.on_shared_executor``, so every policy has
the same admission, budget reservations, concurrency, and exactly-once
dispatch. They differ only in which goal they select, when they switch, and
when they stop.

- **FIFO**: work in the order it arrived, never interrupt the goal in hand, and
  deliver an objective once the queue is drained. This is the persistent task
  queue's policy, on the shared executor.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from impetus.arbiter.candidates import Candidate, Waiting
from impetus.arbiter.ranking import Assessed
from impetus.arbiter.selection import Selection, Stop
from impetus.arbiter.switching import Switch
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import DecisionAction, Event
from impetus.core.snapshot import Snapshot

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
    """Deliver once nothing is left to run or wait for.

    There is no delivery check and no partial delivery: whatever was done is
    delivered when the queue is drained. Work the budget cannot cover, or that
    needs an approval the agent lacks, is skipped by the shared admission and
    so never holds the queue open.
    """

    def ready(
        self, trigger: Event, snapshot: Snapshot, delivery: DeliveryCheck | None
    ) -> Stop | None:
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


FIFO = Selection(ranker=ArrivalOrder(), switching=NeverInterrupt(), stopping=WhenDrained())
