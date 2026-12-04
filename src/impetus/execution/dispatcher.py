"""Sends pending dispatch requests to the executor.

The commitment manager writes each request in the same transaction as the
decision behind it; nothing is sent until that has committed. The dispatcher
then hands each pending request to the executor and marks it sent in a
transaction of its own. A crash between the two leaves the request pending, so
it is sent again under the same attempt ID, which the executor treats as the
same attempt.
"""

from dataclasses import dataclass

from impetus.core.ids import AttemptId
from impetus.core.protocols import GoalStore
from impetus.execution.executor import Executor


@dataclass(frozen=True, slots=True)
class DispatchFailure:
    attempt_id: AttemptId
    reason: str


@dataclass(frozen=True, slots=True)
class Delivery:
    """What one pass over the pending requests did."""

    sent: tuple[AttemptId, ...] = ()
    failures: tuple[DispatchFailure, ...] = ()
    """Requests the executor refused; they stay pending and are tried again."""


class Dispatcher:
    def __init__(self, store: GoalStore, executor: Executor) -> None:
        self._store = store
        self._executor = executor

    def send_pending(self) -> Delivery:
        """Send every pending request, oldest first."""
        sent: list[AttemptId] = []
        failures: list[DispatchFailure] = []
        pending = self._store.pending_dispatches()
        if not pending:
            return Delivery()
        goals = self._store.snapshot().goals
        for request in pending:
            try:
                self._executor.dispatch(
                    goals[request.goal_id], request.allowance, request.attempt_id
                )
            except Exception as exc:
                failures.append(DispatchFailure(request.attempt_id, f"{type(exc).__name__}: {exc}"))
                continue
            with self._store.transaction() as uow:
                uow.mark_dispatched(request.attempt_id)
            sent.append(request.attempt_id)
        return Delivery(tuple(sent), tuple(failures))
