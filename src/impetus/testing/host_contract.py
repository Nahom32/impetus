"""The contract every ``Host`` must keep, as a reusable test suite.

Subclass ``HostContract`` in a test module (the subclass's name must start with
``Test`` for pytest to collect it) and implement ``make_host`` and
``finish_job``; override ``reopen`` if your host can be restarted over the same
backing store::

    from impetus.testing.host_contract import HostContract

    class TestMyHarnessHost(HostContract):
        def make_host(self, clock):
            return MyHarnessHost(...)

        def finish_job(self, host, attempt_id, usage):
            ...  # make the job finish, e.g. through the harness's test double

The suite uses only ``impetus.plugin`` names and plain ``assert``s, so it runs
under pytest without fixtures.
"""

from datetime import UTC, datetime
from itertools import pairwise

from impetus.core.clock import ManualClock
from impetus.plugin import (
    Allowance,
    AttemptId,
    Brief,
    Clock,
    Goal,
    GoalId,
    Host,
    HostExecutor,
    ObjectiveId,
    Usage,
    attempt_id,
)

START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
COST = Usage(model_tokens=500)


def _goal(name: str = "g") -> Goal:
    return Goal(
        id=GoalId(name),
        objective_id=ObjectiveId("obj"),
        target_outcome=f"do {name}",
        success_check="it is done",
        required_capability="work",
        estimated_cost=COST,
    )


class HostContract:
    """What impetus relies on from every host. See docs/plugins.md."""

    # ------------------------------------------------------------ to implement

    def make_host(self, clock: Clock) -> Host:
        raise NotImplementedError

    def finish_job(self, host: Host, attempt: AttemptId, usage: Usage) -> None:
        """Make the job for ``attempt`` finish successfully, using ``usage``."""
        raise NotImplementedError

    def reopen(self, host: Host, clock: Clock) -> Host:
        """A host as it would be after the adapter restarts, over the same backing store.

        The default returns the same object; override it if your host can be
        recreated from durable state.
        """
        return host

    # ----------------------------------------------------------------- helpers

    def _start(self) -> tuple[ManualClock, Host, HostExecutor, AttemptId, Goal]:
        clock = ManualClock(START)
        host = self.make_host(clock)
        goal = _goal()
        attempt = attempt_id(goal.id, 1)
        return clock, host, HostExecutor(host), attempt, goal

    # ------------------------------------------------------------------- tests

    def test_submitting_the_same_attempt_twice_starts_one_job(self) -> None:
        _, host, executor, attempt, goal = self._start()
        allowance = Allowance(goal_id=goal.id, amount=COST)
        executor.dispatch(goal, allowance, attempt)
        executor.dispatch(goal, allowance, attempt)
        first = host.lookup(attempt)
        assert first is not None
        assert host.submit(Brief.for_attempt(goal, allowance, attempt)) == first.job_id
        revisions = [u.revision for u in host.updates() if u.attempt_id == attempt]
        assert revisions == sorted(set(revisions)), "a second job was started for the attempt"

        other = attempt_id(goal.id, 2)
        executor.dispatch(goal, allowance, other)
        second = host.lookup(other)
        assert second is not None
        assert second.job_id != first.job_id

    def test_lookup_finds_a_job_by_attempt_including_after_a_restart(self) -> None:
        clock, host, executor, attempt, goal = self._start()
        assert host.lookup(attempt) is None
        executor.dispatch(goal, Allowance(goal_id=goal.id, amount=COST), attempt)
        job = host.lookup(attempt)
        assert job is not None
        assert (job.attempt_id, job.goal_id) == (attempt, goal.id)

        reopened = self.reopen(host, clock)
        found = HostExecutor(reopened).job(attempt)
        assert found is not None
        assert found.job_id == job.job_id

    def test_updates_have_stable_ids_cumulative_usage_and_one_final(self) -> None:
        _, host, executor, attempt, goal = self._start()
        executor.dispatch(goal, Allowance(goal_id=goal.id, amount=COST), attempt)
        self.finish_job(host, attempt, COST)
        reports = list(executor.reports()) + list(executor.reports())

        ids = [r.report_id for r in reports]
        assert len(ids) == len(set(ids)), "report IDs must be unique per change"
        sequences = [r.sequence for r in reports if r.sequence is not None]
        assert sequences == sorted(sequences), "revisions must increase"
        for earlier, later in pairwise(reports):
            assert earlier.outcome.usage.fits_within(later.outcome.usage), "usage is cumulative"
        finals = [r for r in reports if r.outcome.is_final]
        assert len(finals) == 1, "exactly one final report per attempt"
        assert finals[0].outcome.attempt_id == attempt

    def test_a_finished_job_record_carries_its_final_report(self) -> None:
        _, host, executor, attempt, goal = self._start()
        executor.dispatch(goal, Allowance(goal_id=goal.id, amount=COST), attempt)
        self.finish_job(host, attempt, COST)
        list(executor.reports())
        record = executor.job(attempt)
        assert record is not None
        assert record.status.is_finished
        assert record.final is not None
        assert record.final.outcome.is_final
        assert record.final.outcome.attempt_id == attempt

    def test_cancelling_is_idempotent_and_finished_jobs_stay_finished(self) -> None:
        """Only for hosts that offer ``cancel``; others are skipped."""
        _, host, executor, attempt, goal = self._start()
        if not executor.cancellable:
            import pytest

            pytest.skip("this host does not offer cancel")
        allowance = Allowance(goal_id=goal.id, amount=COST)
        executor.dispatch(goal, allowance, attempt)
        assert executor.cancel(attempt, "no longer needed")
        assert not executor.cancel(attempt, "again"), "cancelling twice changes nothing"
        record = executor.job(attempt)
        assert record is not None
        assert record.final is not None
        assert record.final.outcome.status.value == "cancelled"
        finals = [r for r in executor.reports() if r.outcome.is_final]
        assert len(finals) == 1, "a cancelled job reports one final outcome"

        done = attempt_id(goal.id, 2)
        executor.dispatch(goal, allowance, done)
        self.finish_job(host, done, COST)
        list(executor.reports())
        assert not executor.cancel(done, "too late")
        finished = executor.job(done)
        assert finished is not None
        assert finished.final is not None
        assert finished.final.outcome.status.value == "succeeded", "a finished job stays finished"
