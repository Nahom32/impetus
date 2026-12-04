"""Resource accounting value types.

``Usage`` is a bag of named, non-negative resource amounts (``usd``, ``gpu_hours``,
``tool_calls`` ...). ``Budget`` tracks an objective's limit together with what has
been spent and what is reserved for running work. ``Allowance`` is the slice of a
budget reserved for one goal.

All types are immutable; operations return new values.
"""

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Final, NoReturn

from impetus.core.ids import GoalId

EPSILON: Final = 1e-9
"""Tolerance for float comparisons, so 0.1 + 0.2 fits within 0.3."""


class BudgetExceededError(Exception):
    """Raised when a reservation would exceed the remaining budget."""


class Usage:
    """Non-negative amounts of named resources. A missing resource means zero."""

    __slots__ = ("_amounts",)
    _amounts: Mapping[str, float]

    def __init__(self, amounts: Mapping[str, float] | None = None, /, **kwargs: float) -> None:
        merged = {**(amounts or {}), **kwargs}
        for name, value in merged.items():
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"usage of {name!r} must be finite and non-negative, got {value}")
        normalized = {name: float(value) for name, value in merged.items() if value != 0}
        object.__setattr__(self, "_amounts", MappingProxyType(normalized))

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(f"{type(self).__name__} is immutable")

    def __getitem__(self, resource: str) -> float:
        return self._amounts.get(resource, 0.0)

    def __iter__(self) -> Iterator[tuple[str, float]]:
        return iter(sorted(self._amounts.items()))

    @property
    def resources(self) -> frozenset[str]:
        return frozenset(self._amounts)

    @property
    def is_zero(self) -> bool:
        return not self._amounts

    def as_dict(self) -> dict[str, float]:
        return dict(self._amounts)

    def __add__(self, other: "Usage") -> "Usage":
        names = self.resources | other.resources
        return Usage({name: self[name] + other[name] for name in names})

    def __sub__(self, other: "Usage") -> "Usage":
        """Subtract, raising ``ValueError`` if any resource would go negative."""
        result: dict[str, float] = {}
        for name in self.resources | other.resources:
            value = self[name] - other[name]
            if value < -EPSILON:
                raise ValueError(f"cannot subtract {other[name]} {name} from {self[name]}")
            result[name] = max(value, 0.0)
        return Usage(result)

    def saturating_sub(self, other: "Usage") -> "Usage":
        """Subtract, clamping each resource at zero."""
        return Usage({name: max(value - other[name], 0.0) for name, value in self})

    def fits_within(self, limit: "Usage") -> bool:
        """True if every resource here is at most the same resource in ``limit``."""
        return all(value <= limit[name] + EPSILON for name, value in self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Usage):
            return NotImplemented
        return self._amounts == other._amounts

    def __hash__(self) -> int:
        return hash(frozenset(self._amounts.items()))

    def __repr__(self) -> str:
        inner = ", ".join(f"{name}={value:g}" for name, value in self)
        return f"Usage({inner})"


@dataclass(frozen=True, slots=True)
class Allowance:
    """Capacity reserved from an objective's budget for one goal."""

    goal_id: GoalId
    amount: Usage


@dataclass(frozen=True, slots=True)
class Budget:
    """An objective's limit, spend, and outstanding reservations.

    Only resources named in ``limit`` are constrained; anything else is unlimited.
    ``spent`` may exceed ``limit`` because actual usage is recorded as reported,
    even when a job overruns its allowance.
    """

    limit: Usage
    spent: Usage = field(default_factory=Usage)
    reserved: Usage = field(default_factory=Usage)

    @property
    def committed(self) -> Usage:
        return self.spent + self.reserved

    @property
    def remaining(self) -> Usage:
        """Unreserved, unspent capacity of each constrained resource."""
        return self.limit.saturating_sub(self.committed)

    @property
    def overrun(self) -> Usage:
        """How far spend plus reservations exceed the limit, per constrained resource."""
        committed = self.committed
        return Usage(
            {
                name: committed[name] - self.limit[name]
                for name in self.limit.resources
                if committed[name] > self.limit[name] + EPSILON
            }
        )

    @property
    def is_exhausted(self) -> bool:
        """True if any constrained resource has no capacity left."""
        remaining = self.remaining
        return any(remaining[name] <= EPSILON for name in self.limit.resources)

    def can_afford(self, cost: Usage) -> bool:
        remaining = self.remaining
        return all(cost[name] <= remaining[name] + EPSILON for name in self.limit.resources)

    def reserve(self, amount: Usage) -> "Budget":
        if not self.can_afford(amount):
            raise BudgetExceededError(f"cannot reserve {amount}; remaining {self.remaining}")
        return replace(self, reserved=self.reserved + amount)

    def release(self, amount: Usage) -> "Budget":
        """Return an unused reservation. Raises ``ValueError`` if more than reserved."""
        return replace(self, reserved=self.reserved - amount)

    def settle(self, reserved: Usage, actual: Usage) -> "Budget":
        """Release a finished job's reservation and record what it actually used."""
        return replace(self, reserved=self.reserved - reserved, spent=self.spent + actual)
