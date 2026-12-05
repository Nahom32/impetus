"""What a scenario sets up: configuration, cluster behaviour, inputs, crashes."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval.cluster import Script
from impetus.events.adapter import RawInput

START = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class Crash:
    """The agent process dies at ``at`` and is back ``downtime`` later.

    The cluster keeps running jobs while the agent is down.
    """

    at: timedelta
    downtime: timedelta = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class Input:
    at: timedelta
    make: Callable[[datetime], RawInput]
    """Builds the input at the moment it arrives."""


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    description: str
    config: Mapping[str, Any]
    """Parsed as an agent configuration and given to both systems."""
    script: Script
    inputs: tuple[Input, ...]
    necessary: frozenset[str]
    """Outcomes the task needs done; any other execution is unnecessary."""
    crashes: tuple[Crash, ...] = ()
    straightforward: bool = False
    """A plain task with nothing to arbitrate, to expose overhead."""
    horizon: timedelta = timedelta(days=2)
    """Stop here even if a system has not finished."""
    expected: str = ""
    """What a good run should end with, for the report."""
    resume_latency: timedelta = timedelta(0)
    """The re-ramp for resuming paused foreground work: extra time..."""
    resume_usage: Usage = field(default_factory=Usage)
    """...and extra cost, charged to the resumed work."""
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def objective_id(self) -> ObjectiveId:
        """The objective of a scenario that has exactly one."""
        [objective] = self.config["objectives"]
        return ObjectiveId(objective["id"])

    @property
    def objective_ids(self) -> tuple[ObjectiveId, ...]:
        """Every objective, in the order the configuration gives them."""
        return tuple(ObjectiveId(o["id"]) for o in self.config["objectives"])
