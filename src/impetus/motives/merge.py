"""Merges proposals for the same outcome under the same objective.

Two proposals are the same when their dedup keys match: same objective, same
normalized outcome. The merged proposal keeps every piece of evidence, so the
arbiter and the decision trace see all the reasons the outcome was proposed.
"""

from collections.abc import Iterable
from dataclasses import replace

from impetus.core.budget import Usage
from impetus.core.ids import DedupKey
from impetus.core.records import Proposal


def merge(proposals: Iterable[Proposal]) -> list[Proposal]:
    """One proposal per dedup key, in order of first appearance."""
    groups: dict[DedupKey, list[Proposal]] = {}
    for proposal in proposals:
        groups.setdefault(proposal.dedup_key, []).append(proposal)
    return [combine(group) for group in groups.values()]


def combine(group: list[Proposal]) -> Proposal:
    """Fold proposals for one outcome into the first.

    The first proposal's wording, success check, and capability are kept.
    Evidence and unlocked deliverables are combined, the cost estimate is the
    largest per resource (the cautious choice), and every motive is credited.
    """
    first, *rest = group
    if not rest:
        return first
    if len({p.dedup_key for p in group}) != 1:
        raise ValueError("can only combine proposals with the same dedup key")
    return replace(
        first,
        proposed_by=", ".join(_unique(p.proposed_by for p in group)),
        evidence=tuple(_unique(e for p in group for e in p.evidence)),
        expected_benefit="; ".join(
            _unique(p.expected_benefit for p in group if p.expected_benefit)
        ),
        estimated_cost=_largest(p.estimated_cost for p in group),
        unlocks=frozenset().union(*(p.unlocks for p in group)),
    )


def _unique[T](items: Iterable[T]) -> list[T]:
    seen: list[T] = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return seen


def _largest(costs: Iterable[Usage]) -> Usage:
    largest: dict[str, float] = {}
    for cost in costs:
        for name, amount in cost:
            largest[name] = max(largest.get(name, 0.0), amount)
    return Usage(largest)
