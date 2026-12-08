"""Records what each decision was made from.

``decide`` is how the runtime asks for a decision: it records the snapshot the
arbiter is about to see, asks the arbiter, and returns the decision citing that
snapshot, with every objective's budget as it stood and the proposals it was
made from. The commitment manager
then records the decision in the same unit of work, so the decision, the state
behind it, and the transitions it caused commit together.
"""

from collections.abc import Sequence
from dataclasses import replace

from impetus.core.protocols import Arbiter, CapabilityRegistry, UnitOfWork
from impetus.core.records import Decision, Event, Proposal


def decide(
    uow: UnitOfWork,
    arbiter: Arbiter,
    trigger: Event,
    proposals: Sequence[Proposal],
    capabilities: CapabilityRegistry,
) -> Decision:
    """Ask ``arbiter`` to decide on the state in ``uow``, keeping a reference to that
    state and the proposals it was given."""
    snapshot = uow.snapshot()
    snapshot_id = uow.record_snapshot(snapshot)
    decision = arbiter.decide(trigger, snapshot, proposals, capabilities)
    budgets = {o.id: o.budget for o in snapshot.objectives.values()}
    return replace(decision, snapshot_id=snapshot_id, budgets=budgets, proposals=tuple(proposals))
