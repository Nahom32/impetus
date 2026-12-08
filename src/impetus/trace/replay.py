"""Replays a recorded decision from the store alone.

A decision is made from three things the store keeps: its trigger event, the
snapshot it was made on, and the proposals the motives made that round (see
``record``). Given an arbiter configured as the agent's was, and the agent's
capabilities, those reproduce the decision exactly.

One subtlety: snapshots are stored by content, so a state seen again later
keeps the time it was first recorded, while a decision depends on its own time
(deadlines, slack). ``inputs`` therefore re-times the snapshot to the decision's
``decided_at``; anyone reading a decision's snapshot for anything time-dependent
should do the same.
"""

from dataclasses import dataclass

from impetus.core.protocols import Arbiter, CapabilityRegistry, GoalStore
from impetus.core.records import Decision, Event, Proposal
from impetus.core.snapshot import Snapshot


class ReplayError(LookupError):
    """The store lacks something a decision was made from."""


@dataclass(frozen=True, slots=True)
class Inputs:
    """What a decision was made from, as recorded."""

    trigger: Event
    snapshot: Snapshot
    """The recorded state, at the decision's own time."""
    proposals: tuple[Proposal, ...]


def inputs(store: GoalStore, decision: Decision) -> Inputs:
    """The trigger, snapshot (at ``decision.decided_at``), and proposals of ``decision``.

    Raises ``ReplayError`` if the decision cites no snapshot, or the snapshot
    or trigger is not in ``store``.
    """
    if decision.snapshot_id is None:
        raise ReplayError(f"decision {decision.id} cites no snapshot")
    recorded = store.load_snapshot(decision.snapshot_id)
    if recorded is None:
        raise ReplayError(
            f"decision {decision.id} cites unrecorded snapshot {decision.snapshot_id}"
        )
    trigger = store.event(decision.trigger)
    if trigger is None:
        raise ReplayError(f"decision {decision.id} cites unrecorded event {decision.trigger}")
    return Inputs(trigger, at_decision_time(recorded, decision), decision.proposals)


def at_decision_time(snapshot: Snapshot, decision: Decision) -> Snapshot:
    """``snapshot``'s contents as of when ``decision`` was made."""
    return Snapshot(
        taken_at=decision.decided_at,
        objectives=snapshot.objectives.values(),
        goals=snapshot.goals.values(),
        started=snapshot.started,
    )


def replay(
    store: GoalStore,
    decision: Decision,
    arbiter: Arbiter,
    capabilities: CapabilityRegistry,
) -> Decision:
    """The decision ``arbiter`` makes from ``decision``'s recorded inputs.

    With an arbiter configured as the agent's was, it matches ``decision`` in
    everything but the identifiers the arbiter mints (the decision's ID, and a
    new goal's).
    """
    made = inputs(store, decision)
    return arbiter.decide(made.trigger, made.snapshot, made.proposals, capabilities)
