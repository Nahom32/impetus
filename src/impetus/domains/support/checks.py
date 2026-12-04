"""When work on a ticket is done.

- ``LogsReceived`` (per goal): asking for logs is done only once the customer
  has actually sent them; other goals are done when their attempt succeeded.
- ``TicketResolved`` (per objective): the fix has been sent to the customer.
  A deferred feature request does not hold the resolution back.
"""

from dataclasses import dataclass

from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective, Outcome, OutcomeStatus
from impetus.core.snapshot import Snapshot
from impetus.domains.support.settings import FIX, REQUEST_LOGS


@dataclass(frozen=True, slots=True)
class LogsReceived:
    def passed(self, goal: Goal, latest: Outcome | None, snapshot: Snapshot) -> bool:
        if latest is None or latest.status is not OutcomeStatus.SUCCEEDED:
            return False
        if goal.target_outcome != REQUEST_LOGS:
            return True
        return any("logs" in e.data for e in (*latest.evidence, *goal.evidence))


@dataclass(frozen=True, slots=True)
class TicketResolved:
    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        sent = sorted(
            g.target_outcome.removeprefix(FIX)
            for g in snapshot.goals_for(objective.id)
            if g.target_outcome.startswith(FIX) and g.state is GoalState.SATISFIED
        )
        return f"the customer has the fix ({sent[0]})" if sent else None
