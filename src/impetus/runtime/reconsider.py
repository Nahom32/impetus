"""When an applied event is worth deliberating over.

The agent reconsiders what to do on a user instruction, a cancellation, a
deadline or wake-up timer, an attempt that finished or failed, a job that
started (the goal is now waiting on it, so other work may run), and an
observation that is relevant: one that woke a goal, added evidence to one, or
concerns an open objective. Other events are recorded and applied but do not
prompt a decision, so a stream of progress reports does not fill the trace
with identical decisions.
"""

from impetus.core.records import Event, EventKind, OutcomeStatus
from impetus.core.snapshot import Snapshot
from impetus.events.apply import Effects


def reconsider(event: Event, effects: Effects, snapshot: Snapshot) -> str | None:
    match event.kind:
        case EventKind.USER_REQUEST:
            return "user instruction"
        case EventKind.CANCELLATION:
            return "cancellation"
        case EventKind.TIMER:
            return f"{event.payload.get('name', 'timer')} timer"
        case EventKind.OUTCOME:
            assert event.outcome is not None
            outcome = event.outcome
            if outcome.status is OutcomeStatus.FAILED:
                return f"attempt {outcome.attempt_id} failed"
            if outcome.is_final:
                return f"attempt {outcome.attempt_id} {outcome.status}"
            if effects.updated or effects.woken:
                return f"attempt {outcome.attempt_id} is running"
            return None
        case EventKind.OBSERVATION:
            if effects.woken:
                return f"observation woke {', '.join(effects.woken)}"
            if effects.updated:
                return f"new evidence for {', '.join(sorted(effects.updated))}"
            objective = snapshot.objectives.get(event.objective_id) if event.objective_id else None
            if objective is not None and not objective.concluded:
                return f"observation about {objective.id}"
            return None
    return None
