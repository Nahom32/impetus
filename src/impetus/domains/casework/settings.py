"""What a paralegal agent's work involves, and the names it goes by.

Every objective is one piece of legal work, of one kind, named in its desired
outcome: a filing (researched, drafted, reviewed by a partner, and filed with
the court), a motion (drafted, reviewed, and filed), or a letter (written in
one step). Each cost carries ``credits`` (the budget) and ``minutes`` (how long
the work takes, which deadline urgency reads).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Objective
from impetus.runtime.config import Table

FILING, MOTION, LETTER = "filing", "motion", "letter"
KINDS = (FILING, MOTION, LETTER)

DONE = "the matter is handled"
"""The deliverable every step serves."""

EXTERNAL = ("review", "file")
"""Steps someone else carries out: a partner's review, the court's filing."""

STEPS: Mapping[str, tuple[str, ...]] = {
    FILING: ("research", "draft", "review", "file"),
    MOTION: ("draft", "review", "file"),
    LETTER: ("write",),
}


def outcome(kind: str, step: str) -> str:
    """What a step of a piece of this kind is called, e.g. "draft the motion"."""
    if step == "review":
        return f"have the {kind} reviewed"
    if step == "file":
        return f"file the {kind}"
    return f"{step} the {kind}"


def steps(kind: str) -> tuple[str, ...]:
    """The outcomes a piece of this kind goes through, in order."""
    return tuple(outcome(kind, step) for step in STEPS[kind])


def kind_of(objective: Objective) -> str | None:
    """Which kind of piece an objective is for, from its desired outcome."""
    words = objective.desired_outcome.lower().split()
    return next((k for k in KINDS if k in words), None)


def _costs() -> dict[str, Usage]:
    table = {
        FILING: {
            "research": (1.0, 180),
            "draft": (1.0, 120),
            "review": (0.25, 60),
            "file": (0.25, 15),
        },
        MOTION: {"draft": (0.4, 45), "review": (0.2, 45), "file": (0.1, 15)},
        LETTER: {"write": (0.3, 30)},
    }
    return {
        outcome(kind, step): Usage(credits=credits, minutes=minutes)
        for kind, rows in table.items()
        for step, (credits, minutes) in rows.items()
    }


@dataclass(frozen=True, slots=True)
class Settings:
    costs: Mapping[str, Usage] = field(default_factory=_costs)
    """Each outcome's estimated cost."""

    @classmethod
    def parse(cls, options: Mapping[str, Any]) -> "Settings":
        Table(options, "domain.options").done()
        return cls()


__all__ = [
    "DONE",
    "EXTERNAL",
    "FILING",
    "KINDS",
    "LETTER",
    "MOTION",
    "STEPS",
    "Settings",
    "kind_of",
    "outcome",
    "steps",
]
