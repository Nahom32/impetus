"""Skill definitions: what a capability does, who may use it, when, and at what cost.

A ``Skill`` is the full, executable definition held by the registry. Its
``capability`` property is the read-only ``core.Capability`` view that other
modules see.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Capability, CapabilityKind, Goal, Objective, Proposal
from impetus.core.snapshot import Snapshot

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
"""Names that every common function-calling API accepts."""

EMPTY_PARAMETERS: Mapping[str, Any] = MappingProxyType({"type": "object", "properties": {}})


@dataclass(frozen=True, slots=True, kw_only=True)
class SkillContext:
    """What a precondition or cost estimate can look at."""

    candidate: Proposal | Goal
    """The proposal or goal that would use the skill."""
    objective: Objective
    snapshot: Snapshot


@dataclass(frozen=True, slots=True)
class Precondition:
    """A condition that must hold before the skill can run."""

    description: str
    """Stated positively, e.g. "the evaluation dataset is downloaded"."""
    check: Callable[[SkillContext], bool]

    def __post_init__(self) -> None:
        if not self.description.strip():
            raise ValueError("a precondition needs a description")


type CostEstimator = Callable[[SkillContext], Usage]


@dataclass(frozen=True, slots=True, kw_only=True)
class Skill:
    """A function the planner can call, or an instruction workflow it can follow.

    ``estimated_cost`` is the typical cost, published with the capability.
    ``estimator``, if given, refines it for a particular candidate.
    """

    name: str
    kind: CapabilityKind
    description: str
    estimated_cost: Usage
    permissions: frozenset[str] = frozenset()
    """Permissions the agent must be granted to use the skill."""
    preconditions: tuple[Precondition, ...] = ()
    estimator: CostEstimator | None = None
    parameters: Mapping[str, Any] = field(default=EMPTY_PARAMETERS, hash=False)
    """JSON Schema of a function skill's arguments."""
    instructions: str = ""
    """The workflow an instruction skill's planner follows."""
    foreground: bool = False
    """Work the agent does itself: it holds the agent's single foreground while
    it runs, and switching away pauses it. Otherwise the work is an external job
    that frees the foreground while it runs."""

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise ValueError(
                f"skill name {self.name!r} must start with a letter and use only"
                " letters, digits, '_' or '-' (at most 64 characters)"
            )
        if not self.description.strip():
            raise ValueError(f"skill {self.name} needs a description")
        if self.kind is CapabilityKind.INSTRUCTION and not self.instructions.strip():
            raise ValueError(f"instruction skill {self.name} needs instructions")
        if self.kind is CapabilityKind.FUNCTION and self.parameters.get("type") != "object":
            raise ValueError(f"function skill {self.name} parameters must be an object schema")
        object.__setattr__(self, "parameters", _frozen_json(self.name, self.parameters))

    @property
    def capability(self) -> Capability:
        return Capability(
            name=self.name,
            kind=self.kind,
            description=self.description,
            estimated_cost=self.estimated_cost,
            permissions=self.permissions,
            preconditions=tuple(p.description for p in self.preconditions),
            foreground=self.foreground,
        )

    def estimate(self, context: SkillContext) -> Usage:
        """The expected cost for this candidate."""
        return self.estimated_cost if self.estimator is None else self.estimator(context)


def _frozen_json(name: str, value: Mapping[str, Any]) -> Mapping[str, Any]:
    """A read-only deep copy, checking the value is plain JSON."""
    try:
        copied = json.loads(json.dumps(value, allow_nan=False, default=_plain))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"skill {name} parameters must be JSON: {exc}") from exc
    return MappingProxyType(copied)


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"{type(value).__name__} is not JSON-serializable")
