"""impetus serve: inputs and job updates over HTTP, applied once, surviving restarts."""

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from impetus.core.clock import ManualClock
from impetus.core.records import OutcomeStatus
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.build import build
from impetus.runtime.config import parse
from impetus.runtime.server import Server, parse_report
from tests.factories import NOW, OBJ
from tests.unit.execution.helpers import RecordingExecutor

TOKEN = "s3cret"
SPEC = JobSpec(latency=timedelta(minutes=30))


def config(tmp_path: Path) -> Any:
    return parse(
        {
            "agent": {"store": str(tmp_path / "impetus.db")},
            "objectives": [
                {"id": OBJ, "outcome": "compare", "principal": "alice", "budget": {"gpu_hours": 10}}
            ],
            "domain": {"pack": "tests.integration.runtime.sample_domain:pack"},
        }
    )


class Client:
    def __init__(self, server: Server, token: str | None = TOKEN) -> None:
        host, port = server.address
        self.base = f"http://{host}:{port}"
        self.token = token

    def call(self, method: str, path: str, body: object = None) -> tuple[int, dict[str, Any]]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        if self.token is not None:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)


def ask(message_id: str = "m1") -> dict[str, Any]:
    return {
        "type": "user_request",
        "principal": "alice",
        "text": "validate runs",
        "objective_id": OBJ,
        "message_id": message_id,
    }


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(NOW)


def serving(tmp_path: Path, clock: ManualClock, executor: object) -> Server:
    settings = config(tmp_path)
    server = Server(
        lambda: build(settings, clock=clock, executor=executor),  # type: ignore[arg-type]
        token=TOKEN,
        port=0,
        poll=timedelta(0),
    )
    server.start()
    return server


@pytest.fixture
def executor(clock: ManualClock) -> SimulatedExecutor:
    return SimulatedExecutor(clock, SPEC)


@pytest.fixture
def server(tmp_path: Path, clock: ManualClock, executor: SimulatedExecutor) -> Iterator[Server]:
    running = serving(tmp_path, clock, executor)
    yield running
    running.stop()


def test_health_needs_no_token(server: Server) -> None:
    status, body = Client(server, token=None).call("GET", "/v1/health")
    assert status == 200
    assert body == {"status": "ok", "objectives": 1, "open_goals": 0, "pending_dispatches": 0}


def test_posts_need_the_token(server: Server) -> None:
    assert Client(server, token=None).call("POST", "/v1/inputs", ask())[0] == 401
    assert Client(server, token="wrong").call("POST", "/v1/inputs", ask())[0] == 401


def test_an_input_is_applied_and_decided(server: Server, executor: SimulatedExecutor) -> None:
    status, body = Client(server).call("POST", "/v1/inputs", ask())
    assert status == 200
    [step] = body["steps"]
    assert step["kind"] == "user_request"
    assert not step["duplicate"]
    [decision] = step["decisions"]
    assert decision["action"] == "dispatch"
    assert len(executor.started) == 1  # sent once the decision committed


def test_a_redelivered_post_is_applied_once(server: Server, executor: SimulatedExecutor) -> None:
    client = Client(server)
    first = client.call("POST", "/v1/inputs", ask())[1]["steps"][0]
    again = client.call("POST", "/v1/inputs", ask())[1]["steps"][0]
    assert again["event_id"] == first["event_id"]
    assert again["duplicate"]
    assert again["decisions"] == []
    assert len(executor.started) == 1


@pytest.mark.parametrize(
    ("path", "body", "status", "message"),
    [
        ("/v1/inputs", {"type": "email"}, 400, "type must be"),
        ("/v1/inputs", [1, 2], 400, "JSON object"),
        (
            "/v1/reports",
            {"attempt_id": "nope", "status": "succeeded"},
            400,
            "not an impetus attempt",
        ),
        ("/v1/reports", {"attempt_id": "g/attempt-1", "status": "done"}, 400, "status must be"),
        ("/v1/elsewhere", {}, 404, "no such endpoint"),
    ],
)
def test_bad_requests_say_why(
    server: Server, path: str, body: object, status: int, message: str
) -> None:
    code, reply = Client(server).call("POST", path, body)
    assert code == status
    assert message in reply["error"]


def test_a_harness_can_push_job_updates(tmp_path: Path, clock: ManualClock) -> None:
    harness = RecordingExecutor()  # takes dispatches; reports nothing on its own
    server = serving(tmp_path, clock, harness)
    try:
        client = Client(server)
        decision = client.call("POST", "/v1/inputs", ask())[1]["steps"][0]["decisions"][0]
        attempt = f"{decision['goal_id']}/attempt-1"
        assert [call[2] for call in harness.calls] == [attempt]

        done = {
            "attempt_id": attempt,
            "status": "succeeded",
            "report_id": "harness-1",
            "usage": {"gpu_hours": 1},
            "evidence": [{"claim": "runs validated", "data": {"checked": 2}}],
        }
        steps = client.call("POST", "/v1/reports", done)[1]["steps"]
        assert [s["decisions"][-1]["action"] for s in steps] == ["deliver"]
        assert client.call("POST", "/v1/reports", done)[1]["steps"][0]["duplicate"]
        status, health = client.call("GET", "/v1/health")
        assert (status, health["open_goals"]) == (200, 0)
    finally:
        server.stop()


def test_a_restart_mid_run_reconciles_without_running_anything_twice(
    tmp_path: Path, clock: ManualClock, executor: SimulatedExecutor
) -> None:
    first = serving(tmp_path, clock, executor)
    Client(first).call("POST", "/v1/inputs", ask())
    first.stop()  # the job keeps running on the cluster
    clock.advance(timedelta(minutes=40))

    second = serving(tmp_path, clock, executor)
    try:
        second.tick()
        status, health = Client(second).call("GET", "/v1/health")
        assert (status, health["open_goals"]) == (200, 0)
        assert len(executor.started) == 1
    finally:
        second.stop()


def test_after_stopping_nothing_is_served(tmp_path: Path, clock: ManualClock) -> None:
    server = serving(tmp_path, clock, SimulatedExecutor(clock, SPEC))
    client = Client(server)
    server.stop()
    with pytest.raises(urllib.error.URLError):
        client.call("GET", "/v1/health")


def test_parse_report_reads_every_field() -> None:
    callback = parse_report(
        {
            "attempt_id": "goal_1/attempt-2",
            "status": "progress",
            "sequence": 3,
            "job_id": "j-9",
            "usage": {"gpu_hours": 0.5},
            "artifacts": ["out.json"],
            "channel": "myharness",
        },
        now=NOW,
    )
    assert (callback.goal_id, callback.attempt_id) == ("goal_1", "goal_1/attempt-2")
    assert callback.status is OutcomeStatus.PROGRESS
    assert (callback.sequence, callback.job_id, callback.channel) == (3, "j-9", "myharness")
    assert callback.reported_at == NOW
