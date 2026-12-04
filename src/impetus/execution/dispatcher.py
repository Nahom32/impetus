"""Sends pending dispatch requests to the executor, and reconciles after a restart.

The commitment manager writes each request in the same transaction as the
decision behind it; nothing is sent until that has committed. The dispatcher
then hands each pending request to the executor and marks it sent in a
transaction of its own. A crash between the two leaves the request pending.
Before sending a pending request, the dispatcher asks the executor whether it
already holds a job for that attempt ID; if it does, the request is marked sent
without being sent again, so no attempt ever runs twice.

``reconcile`` runs after a restart. Besides sending what is pending, it checks
every attempt that was sent but has no recorded final outcome against the
executor's job records: a finished job's final report is returned for
replaying, and an attempt the executor has no record of is reported as failed,
so the commitment manager can decide whether to try again.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from impetus.core.ids import AttemptId, attempt_id
from impetus.core.protocols import GoalStore
from impetus.core.records import Evidence, Outcome, OutcomeStatus
from impetus.execution.executor import Cancellable, Executor, Report

RECONCILIATION = "reconciliation"
"""Source of the reports reconciliation makes up for lost attempts."""


@dataclass(frozen=True, slots=True)
class DispatchFailure:
    attempt_id: AttemptId
    reason: str


@dataclass(frozen=True, slots=True)
class Delivery:
    """What one pass over the pending requests did."""

    sent: tuple[AttemptId, ...] = ()
    adopted: tuple[AttemptId, ...] = ()
    """Pending requests the executor already held a job for: marked sent, not resent."""
    failures: tuple[DispatchFailure, ...] = ()
    """Requests the executor refused; they stay pending and are tried again."""
    withdrawn: tuple[AttemptId, ...] = ()
    """Pending requests cancelled before they were sent: never sent at all."""
    cancelled: tuple[AttemptId, ...] = ()
    """Running attempts the executor stopped."""
    not_cancellable: tuple[AttemptId, ...] = ()
    """Attempts the executor cannot stop; their jobs are left to finish."""


@dataclass(frozen=True, slots=True)
class Reconciliation:
    delivery: Delivery
    replayed: tuple[Report, ...] = ()
    """Final reports of finished jobs whose results were never recorded."""
    lost: tuple[Report, ...] = ()
    """Failure reports for sent attempts the executor has no record of."""
    running: tuple[AttemptId, ...] = ()
    """Sent attempts whose jobs are still running; their reports will follow."""

    @property
    def reports(self) -> tuple[Report, ...]:
        """Everything to apply, in attempt order."""
        return tuple(sorted((*self.replayed, *self.lost), key=lambda r: r.outcome.attempt_id))


class Dispatcher:
    def __init__(self, store: GoalStore, executor: Executor) -> None:
        self._store = store
        self._executor = executor

    def send_pending(self) -> Delivery:
        """Send pending cancellations, then every pending dispatch request, oldest
        first, unless the executor already has it or it was cancelled first."""
        cancelled, not_cancellable, failures = self._send_cancels()
        sent: list[AttemptId] = []
        adopted: list[AttemptId] = []
        withdrawn: list[AttemptId] = []
        pending = self._store.pending_dispatches()
        if not pending:
            return Delivery(
                failures=tuple(failures),
                cancelled=tuple(cancelled),
                not_cancellable=tuple(not_cancellable),
            )
        goals = self._store.snapshot().goals
        for request in pending:
            if self._store.cancel_request(request.attempt_id) is not None:
                with self._store.transaction() as uow:  # withdrawn: never sent
                    uow.mark_dispatched(request.attempt_id)
                withdrawn.append(request.attempt_id)
                continue
            try:
                if self._executor.job(request.attempt_id) is not None:
                    adopted.append(request.attempt_id)  # sent before a crash
                else:
                    self._executor.dispatch(
                        goals[request.goal_id], request.allowance, request.attempt_id
                    )
                    sent.append(request.attempt_id)
            except Exception as exc:
                failures.append(DispatchFailure(request.attempt_id, f"{type(exc).__name__}: {exc}"))
                continue
            with self._store.transaction() as uow:
                uow.mark_dispatched(request.attempt_id)
        return Delivery(
            tuple(sent),
            tuple(adopted),
            tuple(failures),
            tuple(withdrawn),
            tuple(cancelled),
            tuple(not_cancellable),
        )

    def _send_cancels(
        self,
    ) -> tuple[list[AttemptId], list[AttemptId], list[DispatchFailure]]:
        cancelled: list[AttemptId] = []
        not_cancellable: list[AttemptId] = []
        failures: list[DispatchFailure] = []
        for request in self._store.pending_cancels():
            if isinstance(self._executor, Cancellable) and getattr(
                self._executor, "cancellable", True
            ):
                try:
                    if self._executor.cancel(request.attempt_id, request.reason):
                        cancelled.append(request.attempt_id)
                except Exception as exc:
                    failures.append(
                        DispatchFailure(request.attempt_id, f"cancel: {type(exc).__name__}: {exc}")
                    )
                    continue  # stays pending, tried again
            elif self._executor.job(request.attempt_id) is not None:
                not_cancellable.append(request.attempt_id)
            with self._store.transaction() as uow:
                uow.mark_cancel_sent(request.attempt_id)
        return cancelled, not_cancellable, failures

    def reconcile(self, now: datetime) -> Reconciliation:
        """Bring the store and the executor into agreement after a restart."""
        delivery = self.send_pending()
        replayed: list[Report] = []
        lost: list[Report] = []
        running: list[AttemptId] = []
        for aid in self._unfinished():
            record = self._executor.job(aid)
            if record is None:
                lost.append(self._lost(aid, now))
            elif record.final is not None:
                replayed.append(record.final)
            else:
                running.append(aid)
        return Reconciliation(delivery, tuple(replayed), tuple(lost), tuple(running))

    def _unfinished(self) -> Sequence[AttemptId]:
        """Sent attempts with no final outcome recorded, in attempt order."""
        sent = []
        for goal in self._store.snapshot().goals.values():
            for n in range(1, goal.attempts + 1):
                request = self._store.dispatch_request(attempt_id(goal.id, n))
                if request is not None and not request.is_pending:
                    sent.append(request.attempt_id)
        with self._store.transaction() as uow:  # read-only; outcomes are read through it
            return sorted(
                aid
                for aid in sent
                if not any(e.outcome and e.outcome.is_final for e in uow.outcomes_for(aid))
            )

    def _lost(self, aid: AttemptId, now: datetime) -> Report:
        request = self._store.dispatch_request(aid)
        assert request is not None
        claim = f"the executor has no record of attempt {aid}"
        return Report(
            outcome=Outcome(
                goal_id=request.goal_id,
                attempt_id=aid,
                status=OutcomeStatus.FAILED,
                evidence=(Evidence(source=RECONCILIATION, claim=claim, observed_at=now),),
            ),
            reported_at=now,
            report_id=f"{RECONCILIATION}/{aid}/lost",
        )
