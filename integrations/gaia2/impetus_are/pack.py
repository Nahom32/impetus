"""The Gaia2 domain pack: one user task, possibly waiting on events or a time.

When the task arrives, impetus reads it (``controller.read_task``) into a plan:
the future events it depends on, and a time it must not be done before. The
pack turns the plan into work, as the support pack turns a ticket into
"request logs, then diagnose":

- **await_event** (one per awaited event) and **await_time**: external jobs,
  run alongside; the host finishes them when a matching notification arrives
  or the time comes, and fails them if it never does (``host.AREHost``);
- **do_task**: the agent's own work (foreground), proposed at once if nothing
  is awaited, otherwise once every await has finished, with what arrived as its
  evidence.

The plan comes in through the pack's options, since the pack is built for one
scenario's task (``controller.ImpetusController``). What arrived is evidence
from the host executor, named ``HOST`` so the motive can tell it apart.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from impetus.core.lifecycle import OPEN_STATES  # internal, like the embedded runtime
from impetus.plugin import (
    CapabilityKind,
    DomainPack,
    Event,
    EventKind,
    Evidence,
    ObjectiveId,
    Proposal,
    Skill,
    Snapshot,
    Usage,
)

AWAIT_EVENT = "await_event"
AWAIT_TIME = "await_time"
DO_TASK = "do_task"
HOST = "are-host"
"""The host executor's name, which its evidence carries as ``source``."""
TASK_DONE = "the user's task"
"""The deliverable every goal unlocks."""

_COST = Usage(steps=1)


@dataclass(frozen=True, slots=True)
class Plan:
    """What reading the task found."""

    wait_for: tuple[str, ...] = ()
    """The future events the task depends on, described in a few words each."""
    not_before: float | None = None
    """A simulated time (seconds since the epoch) the task must not be done before."""

    @classmethod
    def parse(cls, options: Mapping[str, Any]) -> "Plan":
        waits = tuple(str(w) for w in options.get("wait_for", ()) if str(w).strip())
        when = options.get("not_before")
        return cls(waits, float(when) if when is not None else None)

    @property
    def awaits(self) -> tuple[str, ...]:
        """The outcome of each await goal, in order."""
        timed = (f"wait until {self.not_before:.0f}",) if self.not_before is not None else ()
        return tuple(f"wait for: {w}" for w in self.wait_for) + timed


def _skill(name: str, description: str, *, foreground: bool) -> Skill:
    return Skill(
        name=name,
        kind=CapabilityKind.FUNCTION,
        description=description,
        estimated_cost=_COST,
        foreground=foreground,
        parameters={"type": "object", "properties": {}, "required": []},
    )


SKILLS = (
    _skill(AWAIT_EVENT, "Wait until a described event happens.", foreground=False),
    _skill(AWAIT_TIME, "Wait until a given time.", foreground=False),
    _skill(DO_TASK, "Do the user's task with the agent's tools.", foreground=True),
)


def _known(snapshot: Snapshot, objective_id: ObjectiveId, outcome: str) -> bool:
    return any(
        g.objective_id == objective_id and g.target_outcome == outcome
        for g in snapshot.goals.values()
    )


def _proposal(
    by: str,
    objective_id: ObjectiveId,
    outcome: str,
    capability: str,
    evidence: tuple[Evidence, ...],
) -> Proposal:
    return Proposal(
        objective_id=objective_id,
        target_outcome=outcome,
        proposed_by=by,
        evidence=evidence,
        success_check=outcome,
        expected_benefit="the task is done when what it needs is there",
        required_capability=capability,
        estimated_cost=_COST,
        unlocks=frozenset({TASK_DONE}),
    )


@dataclass(frozen=True, slots=True)
class PlanTask:
    """On the user's task: propose its awaits, or the work itself if there are none."""

    plan: Plan
    name: str = "plan_task"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.USER_REQUEST})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        objective_id = event.objective_id
        if objective_id is None or objective_id not in snapshot.objectives:
            return []
        task = Evidence(
            source=event.provenance.source,
            claim=str(event.payload.get("text", "")),
            observed_at=event.occurred_at,
        )
        if not self.plan.awaits:
            if _known(snapshot, objective_id, DO_TASK):
                return []
            return [_proposal(self.name, objective_id, DO_TASK, DO_TASK, (task,))]
        made = []
        for outcome in self.plan.awaits:
            if not _known(snapshot, objective_id, outcome):
                capability = AWAIT_TIME if outcome.startswith("wait until") else AWAIT_EVENT
                made.append(_proposal(self.name, objective_id, outcome, capability, (task,)))
        return made


@dataclass(frozen=True, slots=True)
class ProceedWhenReady:
    """When the last await finishes (arrived, or given up on), propose the work."""

    plan: Plan
    name: str = "proceed_when_ready"
    subscriptions: frozenset[EventKind] = frozenset({EventKind.OUTCOME})

    def propose(self, event: Event, snapshot: Snapshot) -> Sequence[Proposal]:
        outcome = event.outcome
        goal = snapshot.goals.get(outcome.goal_id) if outcome else None
        if outcome is None or goal is None or not outcome.is_final:
            return []
        if goal.target_outcome not in self.plan.awaits:
            return []
        objective_id = goal.objective_id
        awaits = [
            g
            for g in snapshot.goals.values()
            if g.objective_id == objective_id and g.target_outcome in self.plan.awaits
        ]
        settled = {goal.id} | {g.id for g in awaits if g.state not in OPEN_STATES}
        if len(awaits) < len(self.plan.awaits) or any(g.id not in settled for g in awaits):
            return []
        if _known(snapshot, objective_id, DO_TASK):
            return []
        arrived = tuple(e for g in awaits for e in g.evidence if e.source == HOST) + tuple(
            e for e in outcome.evidence if e.source == HOST
        )
        return [_proposal(self.name, objective_id, DO_TASK, DO_TASK, arrived)]


def pack(options: Mapping[str, Any]) -> DomainPack:
    plan = Plan.parse(options)
    return DomainPack(
        name="gaia2",
        skills=SKILLS,
        motives=(PlanTask(plan), ProceedWhenReady(plan)),
    )
