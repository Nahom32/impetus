"""A small agent for runtime tests: one objective, a motive that turns each
user request into a goal, and a simulated executor."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from impetus.arbiter.policy import RuleArbiter
from impetus.core.budget import Budget, Usage
from impetus.core.clock import ManualClock
from impetus.core.protocols import GoalStore
from impetus.core.records import Event, EventKind, Proposal
from impetus.core.snapshot import Snapshot
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.motives.registry import MotiveRegistry
from impetus.runtime.loop import Agent
from tests.factories import OBJ, objective, proposal
from tests.unit.arbiter.helpers import registry, skill

SPEC = JobSpec(latency=timedelta(minutes=30), usage=Usage(gpu_hours=1), claim="validated")


@dataclass(frozen=True)
class Requests:
    """Proposes doing whatever a user request says, under the request's objective."""

    name: str = "requests"
    subscriptions: frozenset[EventKind] = field(
        default_factory=lambda: frozenset({EventKind.USER_REQUEST})
    )

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        text = str(event.payload["text"])
        return [
            proposal(
                text,
                objective_id=event.objective_id or OBJ,
                proposed_by=self.name,
                estimated_cost=Usage(gpu_hours=1),
            )
        ]


def seed_objective(store: GoalStore, **overrides: Any) -> None:
    with store.transaction() as uow:
        uow.save_objective(objective(**({"budget": Budget(limit=Usage(gpu_hours=10))} | overrides)))


NO_EXECUTOR = object()


def agent(
    store: GoalStore,
    clock: ManualClock,
    executor: SimulatedExecutor | object | None = None,
    **kwargs: Any,
) -> Agent:
    """``executor`` defaults to a simulated one; pass ``NO_EXECUTOR`` for none."""
    if executor is None:
        executor = SimulatedExecutor(clock, SPEC)
    return Agent(
        store,
        clock,
        motives=MotiveRegistry([Requests()]),
        capabilities=registry(skill("validate")),
        arbiter=RuleArbiter(),
        executor=None if executor is NO_EXECUTOR else executor,  # type: ignore[arg-type]
        **kwargs,
    )
