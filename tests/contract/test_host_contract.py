"""The host contract, run against the hosts that ship with impetus."""

from impetus.execution.host import StubHost
from impetus.execution.model_host import ModelHost
from impetus.plugin import AttemptId, Clock, Host, Usage
from impetus.testing.host_contract import HostContract
from tests.fakes import FakeModelClient


class TestStubHost(HostContract):
    def make_host(self, clock: Clock) -> Host:
        return StubHost(clock)

    def finish_job(self, host: Host, attempt: AttemptId, usage: Usage) -> None:
        assert isinstance(host, StubHost)
        host.start(attempt, usage=Usage())
        host.finish(attempt, usage=usage, summary="done")


class TestModelHost(HostContract):
    def make_host(self, clock: Clock) -> Host:
        return ModelHost(FakeModelClient.always("done"), clock)

    def finish_job(self, host: Host, attempt: AttemptId, usage: Usage) -> None:
        pass  # the model call runs when updates are requested
