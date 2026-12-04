"""The host contract fails hosts that break it."""

from collections.abc import Sequence

import pytest

from impetus.execution.host import StubHost
from impetus.plugin import AttemptId, Brief, Clock, Host, HostJob, JobId, Usage
from impetus.testing.host_contract import HostContract


class Forgetful(StubHost):
    """Starts a new job every time, even for an attempt it already has."""

    def submit(self, brief: Brief) -> JobId:
        self._jobs.pop(brief.attempt_id, None)
        return super().submit(brief)


class Amnesiac(StubHost):
    """Loses its jobs when the adapter restarts."""


class Chatty(StubHost):
    """Reports the same change twice."""

    def updates(self) -> Sequence[HostJob]:
        changed = list(super().updates())
        return changed + changed


class Contract(HostContract):
    host_type: type[StubHost] = StubHost

    def make_host(self, clock: Clock) -> Host:
        return self.host_type(clock)

    def finish_job(self, host: Host, attempt: AttemptId, usage: Usage) -> None:
        assert isinstance(host, StubHost)
        host.finish(attempt, usage=usage)


def test_a_host_that_starts_a_second_job_fails() -> None:
    contract = Contract()
    contract.host_type = Forgetful
    with pytest.raises(AssertionError):
        contract.test_submitting_the_same_attempt_twice_starts_one_job()


def test_a_host_that_forgets_its_jobs_on_restart_fails() -> None:
    class Restarting(Contract):
        def reopen(self, host: Host, clock: Clock) -> Host:
            return Amnesiac(clock)

    with pytest.raises(AssertionError):
        Restarting().test_lookup_finds_a_job_by_attempt_including_after_a_restart()


def test_a_host_that_repeats_updates_fails() -> None:
    contract = Contract()
    contract.host_type = Chatty
    with pytest.raises(AssertionError, match="unique"):
        contract.test_updates_have_stable_ids_cumulative_usage_and_one_final()
