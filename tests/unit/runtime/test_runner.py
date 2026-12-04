from datetime import datetime, timedelta

from impetus.core.lifecycle import GoalState
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.build import build
from impetus.runtime.config import parse
from impetus.runtime.runner import Runner
from impetus.store.memory import MemoryGoalStore
from tests.factories import NOW, OBJ

CONFIG = parse(
    {
        "objectives": [
            {"id": OBJ, "outcome": "compare", "principal": "alice", "budget": {"gpu_hours": 10}}
        ],
        "domain": {"pack": "tests.integration.runtime.sample_domain:pack"},
    }
)


class WallClock:
    """Not a ManualClock: the runner must poll it, sleeping between checks."""

    def __init__(self) -> None:
        self.time = NOW

    def now(self) -> datetime:
        return self.time


def runner_with(clock: WallClock, latency: timedelta) -> tuple[Runner, list[float]]:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock.time += timedelta(seconds=seconds)

    executor = SimulatedExecutor(clock, JobSpec(latency=latency))
    runtime = build(CONFIG, store=MemoryGoalStore(clock=clock), clock=clock, executor=executor)
    return Runner(runtime, poll=timedelta(minutes=1), sleep=sleep), slept


def ask() -> UserRequest:
    return UserRequest(principal="alice", text="validate runs", objective_id=OBJ)


def test_on_the_wall_clock_the_runner_polls_until_idle() -> None:
    clock = WallClock()
    runner, slept = runner_with(clock, timedelta(minutes=3))
    runner.feed([ask()])
    assert not runner.idle()
    assert runner.run_until_idle(timedelta(hours=1))
    assert slept == [60.0, 60.0, 60.0]
    assert all(
        g.state is GoalState.SATISFIED for g in runner.runtime.store.snapshot().goals.values()
    )


def test_it_gives_up_after_the_wait() -> None:
    clock = WallClock()
    runner, _ = runner_with(clock, timedelta(hours=5))
    runner.feed([ask()])
    assert not runner.run_until_idle(timedelta(minutes=10))
    assert not runner.idle()


def test_on_a_simulated_clock_reports_already_due_are_collected_before_skipping_ahead() -> None:
    from impetus.core.clock import ManualClock

    clock = ManualClock(NOW)
    executor = SimulatedExecutor(clock, JobSpec(latency=timedelta(minutes=30)))
    runtime = build(CONFIG, store=MemoryGoalStore(clock=clock), clock=clock, executor=executor)
    runner = Runner(runtime)
    runner.feed([ask(), UserRequest(principal="alice", text="search papers", objective_id=OBJ)])
    assert runner.run_until_idle(timedelta(hours=2))
    assert len(executor.started) == 2  # both jobs ran, one after the other's acknowledgement
    assert clock.now() == NOW + timedelta(minutes=30)
