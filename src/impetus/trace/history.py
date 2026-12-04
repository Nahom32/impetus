"""A goal's history: every decision that considered it, its dispatches, and
the events that named it, in time order.

Decisions record the snapshot they were made from, so the history shows the
state the goal was in when each decision was taken, not just where it is now.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

from impetus.core.ids import GoalId, attempt_id
from impetus.core.protocols import GoalStore
from impetus.core.records import Decision, DispatchRequest, Event, EventKind, Goal
from impetus.trace.render import amount, headline, when


class _Order(IntEnum):
    """Among entries at the same moment: the input that prompted a decision, the
    decision, its request, the send, and then what the executor reported."""

    EVENT = 0
    DECISION = 1
    REQUEST = 2
    SENT = 3
    REPORT = 4


@dataclass(frozen=True, slots=True)
class Entry:
    at: datetime
    summary: str
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GoalHistory:
    goal: Goal
    entries: tuple[Entry, ...]


def goal_history(store: GoalStore, goal_id: GoalId) -> GoalHistory | None:
    """The goal's history, or ``None`` if the store has no such goal."""
    goal = store.snapshot().goals.get(goal_id)
    if goal is None:
        return None
    timed: list[tuple[datetime, _Order, Entry]] = []
    for decision in store.decisions():
        entry = _decision_entry(store, goal, decision)
        if entry is not None:
            timed.append((entry.at, _Order.DECISION, entry))
    for n in range(1, goal.attempts + 1):
        request = store.dispatch_request(attempt_id(goal.id, n))
        if request is not None:
            timed += _dispatch_entries(n, request)
    timed += [
        (e.occurred_at, _Order.REPORT if e.outcome else _Order.EVENT, _event_entry(e))
        for e in store.events_for(goal.id)
    ]
    timed.sort(key=lambda t: (t[0], t[1]))  # stable: same-kind entries keep store order
    return GoalHistory(goal, tuple(entry for _, _, entry in timed))


def _decision_entry(store: GoalStore, goal: Goal, decision: Decision) -> Entry | None:
    subjects = {goal.id, goal.dedup_key}
    alternative = next((a for a in decision.alternatives if a.subject in subjects), None)
    if alternative is None and decision.goal_id != goal.id:
        return None
    details: list[str] = []
    seen = None if decision.snapshot_id is None else store.load_snapshot(decision.snapshot_id)
    if seen is not None:
        then = seen.goals.get(goal.id)
        details.append("not yet adopted" if then is None else f"was {then.state}")
    if alternative is None:
        details.append(f"named by the decision: {decision.rationale}")
    elif alternative.selected:
        details.append(f"chosen: {decision.rationale}")
    else:
        role = "ranked lower" if alternative.eligible else "not eligible"
        reason = alternative.reason.removeprefix("ranked lower: ")
        details.append(f"{role}: {reason}")
    if alternative is not None and alternative.urgency and alternative.urgency not in details[-1]:
        details.append(f"if delayed: {alternative.urgency}")
    return Entry(
        decision.decided_at, f"decision {decision.id}: {headline(decision)}", tuple(details)
    )


def _dispatch_entries(n: int, request: DispatchRequest) -> list[tuple[datetime, _Order, Entry]]:
    held = ", ".join(f"{amount(v)} {k}" for k, v in request.allowance.amount) or "nothing"
    requested = Entry(
        request.requested_at,
        f"attempt {n} requested by {request.decision_id}",
        (f"allowance {held}",) if request.sent_at else (f"allowance {held}", "not sent yet"),
    )
    entries = [(request.requested_at, _Order.REQUEST, requested)]
    if request.sent_at is not None:
        sent = Entry(request.sent_at, f"attempt {n} sent to the executor")
        entries.append((request.sent_at, _Order.SENT, sent))
    return entries


def _event_entry(event: Event) -> Entry:
    match event.kind:
        case EventKind.OUTCOME:
            assert event.outcome is not None
            outcome = event.outcome
            details = []
            if outcome.job_id:
                details.append(f"job {outcome.job_id}")
            if not outcome.usage.is_zero:
                used = ", ".join(f"{amount(v)} {k}" for k, v in outcome.usage)
                details.append(f"used {used}" + ("" if outcome.is_final else " so far"))
            if outcome.artifacts:
                details.append(f"produced {', '.join(outcome.artifacts)}")
            details += [f"evidence: {e.claim}" for e in outcome.evidence]
            return Entry(
                event.occurred_at, f"{outcome.attempt_id} {outcome.status}", tuple(details)
            )
        case EventKind.OBSERVATION:
            claim = event.payload.get("claim", "")
            return Entry(event.occurred_at, f"observed: {claim}" if claim else "observation")
        case EventKind.CANCELLATION:
            reason = event.payload.get("reason", "")
            return Entry(event.occurred_at, f"cancelled: {reason}" if reason else "cancelled")
        case _:
            return Entry(event.occurred_at, str(event.kind).replace("_", " "))


def render_history(history: GoalHistory) -> str:
    goal = history.goal
    status = f"now {goal.state}"
    if goal.closure_reason is not None:
        status += f" ({goal.closure_reason}" + (
            f": {goal.closure_note})" if goal.closure_note else ")"
        )
    lines = [
        f"Goal {goal.id}: {goal.target_outcome!r}",
        f"  objective {goal.objective_id}; {status}; {goal.attempts} attempt(s)",
    ]
    if goal.allowance is not None:
        held = ", ".join(f"{amount(v)} {k}" for k, v in goal.allowance.amount) or "nothing"
        lines.append(f"  holds {held}")
    if goal.outstanding_jobs:
        lines.append(f"  jobs running: {', '.join(sorted(goal.outstanding_jobs))}")
    if goal.checkpoint is not None:
        lines.append(f"  checkpoint: {goal.checkpoint.summary}")
    lines += ["", "History:"]
    if not history.entries:
        lines.append("  nothing recorded yet")
    pad = " " * 24
    for entry in history.entries:
        lines.append(f"  {when(entry.at)}  {entry.summary}")
        lines += [f"{pad}{detail}" for detail in entry.details]
    return "\n".join(lines)
