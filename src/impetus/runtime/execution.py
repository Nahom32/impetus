"""Connects the execution adapter to the event pipeline.

The execution package depends only on ``core``, so its reports are plain
records. This stage sends pending dispatch requests and feeds every report back
through the event processor as an executor callback: progress, failures,
artifacts, and actual costs are applied exactly once, like any other input,
however often or in whatever order the executor delivers them.
"""

from dataclasses import dataclass
from datetime import datetime

from impetus.core.protocols import GoalStore
from impetus.events.apply import Effects, EventProcessor
from impetus.events.dedup import Applied
from impetus.events.sources.callback import Callback
from impetus.execution.dispatcher import Delivery, Dispatcher, Reconciliation
from impetus.execution.executor import Executor, Report


def to_callback(report: Report, *, channel: str = "executor") -> Callback:
    outcome = report.outcome
    return Callback(
        goal_id=outcome.goal_id,
        attempt_id=outcome.attempt_id,
        status=outcome.status,
        reported_at=report.reported_at,
        job_id=outcome.job_id,
        evidence=outcome.evidence,
        artifacts=outcome.artifacts,
        usage=outcome.usage,
        sequence=report.sequence,
        external_ref=report.report_id,
        channel=channel,
    )


@dataclass(frozen=True, slots=True)
class Collected:
    applied: tuple[Applied[Effects], ...] = ()
    """One entry per report, including repeats that were recognised and skipped."""


class ExecutionStage:
    def __init__(
        self,
        store: GoalStore,
        processor: EventProcessor,
        executor: Executor,
        *,
        channel: str = "executor",
    ) -> None:
        self._processor = processor
        self._executor = executor
        self._dispatcher = Dispatcher(store, executor)
        self._channel = channel

    def send(self) -> Delivery:
        """Send dispatch requests that have committed but not yet been sent."""
        return self._dispatcher.send_pending()

    def collect(self) -> Collected:
        """Apply every report the executor has delivered since the last call."""
        return Collected(
            tuple(
                self._processor.ingest(to_callback(report, channel=self._channel))
                for report in self._executor.reports()
            )
        )

    def reconcile(self, now: datetime) -> tuple[Reconciliation, Collected]:
        """After a restart: match attempts against the executor's job records,
        send what is pending without repeating anything, and apply the results
        the store missed."""
        reconciliation = self._dispatcher.reconcile(now)
        replayed = tuple(
            self._processor.ingest(to_callback(report, channel=self._channel))
            for report in reconciliation.reports
        )
        return reconciliation, Collected(replayed)
