"""The stopping rule, and the other ways goals and objectives end.

- Deliver when the objective's checks pass: every goal is finished.
- Wait while an outstanding job can still enable progress (the arbiter decides
  WAIT; the manager blocks the active goal on its jobs).
- Deliver partially when every remaining path exceeds the budget: close the
  open goals, and record the unresolved conditions with the objective.
- A goal is Satisfied when observable evidence passes its completion check;
  it is Closed as failed after ``max_attempts`` attempts that didn't pass.
- Objectives whose deadline passes expire; cancellations close what they name.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol, runtime_checkable

from impetus.commitment.session import Session
from impetus.core.ids import ObjectiveId, attempt_id
from impetus.core.lifecycle import OPEN_STATES, ClosureReason, GoalState
from impetus.core.records import (
    Conclusion,
    ConclusionKind,
    Goal,
    Objective,
    Outcome,
    OutcomeStatus,
)
from impetus.core.snapshot import Snapshot


@runtime_checkable
class CompletionCheck(Protocol):
    """Decides whether observable evidence shows a goal is done.

    Domain packs supply checks that read artifacts and evidence; ``latest`` is
    the goal's most recent final outcome, if any.
    """

    def passed(self, goal: Goal, latest: Outcome | None, snapshot: Snapshot) -> bool: ...


@dataclass(frozen=True, slots=True)
class LatestAttemptSucceeded:
    """The default check: the executor reported the latest attempt as succeeded."""

    def passed(self, goal: Goal, latest: Outcome | None, snapshot: Snapshot) -> bool:
        return latest is not None and latest.status is OutcomeStatus.SUCCEEDED


def latest_final(session: Session, goal: Goal) -> Outcome | None:
    """The final outcome of the goal's latest attempt, if it has reported one."""
    if goal.attempts == 0:
        return None
    for event in session.uow.outcomes_for(attempt_id(goal.id, goal.attempts)):
        if event.outcome is not None and event.outcome.is_final:
            return event.outcome
    return None


def conclude(
    session: Session,
    objective_id: ObjectiveId,
    kind: ConclusionKind,
    *,
    at: datetime,
    note: str,
    unresolved: tuple[str, ...] = (),
) -> Objective:
    concluded = replace(
        session.objective(objective_id),
        conclusion=Conclusion(kind=kind, at=at, note=note, unresolved=unresolved),
    )
    session.uow.save_objective(concluded)
    return concluded


def close_open_goals(
    session: Session,
    objective_id: ObjectiveId,
    reason: ClosureReason,
    notes: Mapping[str, str] | None = None,
    default_note: str = "",
) -> None:
    """Close every open goal of the objective; ``notes`` gives per-goal notes by ID."""
    for goal in session.uow.snapshot().goals_for(objective_id):
        if goal.state in OPEN_STATES:
            note = (notes or {}).get(goal.id, default_note)
            session.finish(goal, GoalState.CLOSED, reason=reason, note=note)


def expire_overdue(session: Session, now: datetime) -> list[ObjectiveId]:
    """Expire objectives whose deadline has passed: close their open goals."""
    expired = []
    for objective in session.uow.snapshot().objectives.values():
        if objective.concluded or objective.deadline is None or objective.deadline > now:
            continue
        close_open_goals(
            session, objective.id, ClosureReason.EXPIRED, default_note="deadline passed"
        )
        conclude(session, objective.id, ConclusionKind.EXPIRED, at=now, note="the deadline passed")
        expired.append(objective.id)
    return expired
