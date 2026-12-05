"""Runs one scenario against one system on simulated time.

The driver delivers inputs when they are due, crashes and restarts the system
as the scenario says, ticks it to collect results and start work, and skips
ahead to the next thing that can happen: an input, a crash, a job report, or
a timer. It stops when the system has finished (delivered, or idle with
nothing left to arrive) or the scenario's horizon is reached.
"""

import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from impetus.core.clock import ManualClock
from impetus.core.ids import AttemptId, GoalId, ObjectiveId
from impetus.eval.cluster import Cluster, Environment, Execution
from impetus.eval.scenario import START, Scenario
from impetus.eval.systems import Activity, Delivery, ImpetusSystem, System
from impetus.runtime.config import Config, parse

type Factory = Callable[[Config, ManualClock, Environment, Path], System]


@dataclass(frozen=True, slots=True)
class Restart:
    crashed_at: datetime
    back_at: datetime


@dataclass
class Run:
    """Everything observed in one run; metrics are computed from it."""

    scenario: Scenario
    system: str
    delivery: Delivery
    executions: tuple[Execution, ...]
    activity: Activity
    restarts: tuple[Restart, ...]
    limit: dict[str, float]
    finished_at: datetime
    wall_seconds: float
    budget_spent: dict[str, float] = field(default_factory=dict)
    deliveries: dict[ObjectiveId, Delivery] = field(default_factory=dict)
    """What was delivered for each objective; ``delivery`` is the first one's."""
    limits: dict[ObjectiveId, dict[str, float]] = field(default_factory=dict)
    """Each objective's budget; ``limit`` is the first one's."""
    owners: dict[GoalId, ObjectiveId] = field(default_factory=dict)
    """The objective each goal served, to attribute the jobs that ran."""
    stopped: dict[AttemptId, datetime] = field(default_factory=dict)
    """When each attempt stopped before finishing was stopped (paused, or no
    longer needed), if the environment records it."""


def simulate(
    scenario: Scenario,
    factory: Factory = ImpetusSystem,
    *,
    environment: Callable[[ManualClock], Environment] | None = None,
    max_steps: int = 10_000,
) -> Run:
    """Run ``scenario`` against the system ``factory`` makes. The work happens on
    the scripted cluster unless ``environment`` provides another."""
    config = parse(scenario.config)
    clock = ManualClock(START)
    cluster: Environment = (
        Cluster(
            clock,
            scenario.script,
            resume_latency=scenario.resume_latency,
            resume_usage=scenario.resume_usage,
        )
        if environment is None
        else environment(clock)
    )
    began = time.perf_counter()
    with tempfile.TemporaryDirectory() as folder:
        system = factory(config, clock, cluster, Path(folder) / "state.db")
        system.start()
        inputs = sorted(scenario.inputs, key=lambda i: i.at)
        crashes = sorted(scenario.crashes, key=lambda c: c.at)
        restarts: list[Restart] = []
        horizon = START + scenario.horizon
        for _ in range(max_steps):
            now = clock.now()
            while inputs and START + inputs[0].at <= now:
                system.handle(inputs.pop(0).make(now))
            if crashes and START + crashes[0].at <= now:
                crash = crashes.pop(0)
                system.crash()
                clock.advance(crash.downtime)
                restarts.append(Restart(now, clock.now()))
                system.start()
                continue
            system.tick()
            if system.idle() and not inputs and _all_delivered(system):
                break
            upcoming = [
                t
                for t in (
                    START + inputs[0].at if inputs else None,
                    START + crashes[0].at if crashes else None,
                    cluster.next_report_at(),
                    system.next_wakeup(),
                )
                if t is not None
            ]
            if not upcoming:
                break
            soonest = min(upcoming)
            if soonest >= horizon:
                break
            if soonest > now:
                clock.advance(soonest - now)
        deliveries = dict(system.deliveries())
        owners = dict(system.owners())
        spent = system.spent()
        system.crash()  # release the store before the folder goes
    limits = {ObjectiveId(o.id): o.budget.as_dict() for o in config.objectives}
    first = ObjectiveId(config.objectives[0].id)
    return Run(
        scenario=scenario,
        system=system.name,
        delivery=deliveries.get(first, Delivery("none")),
        executions=tuple(cluster.executions),
        activity=system.activity,
        restarts=tuple(restarts),
        limit=limits[first],
        finished_at=clock.now(),
        wall_seconds=time.perf_counter() - began,
        budget_spent=spent.as_dict(),
        deliveries=deliveries,
        limits=limits,
        owners=owners,
        stopped=dict(getattr(cluster, "stopped", {})),
    )


def _all_delivered(system: System) -> bool:
    """Whether every objective has been delivered, partially or in full."""
    return all(d.kind != "none" for d in system.deliveries().values())
