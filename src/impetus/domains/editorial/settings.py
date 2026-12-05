"""What an analyst agent's writing involves, and the names it goes by.

Every objective is one piece of writing, of one kind, named in its desired
outcome: a report, a brief, or an answer. A report or a brief is drafted,
edited by an editor, and finalised; an answer is written in one step. Each
cost carries ``credits`` (the budget) and ``minutes`` (how long the work
takes, which deadline urgency reads).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Objective
from impetus.runtime.config import Table

REPORT, BRIEF, ANSWER = "report", "brief", "answer"
KINDS = (REPORT, BRIEF, ANSWER)

WRITTEN = "the writing is delivered"
"""The deliverable every step serves."""


def draft(kind: str) -> str:
    return f"write the {kind}" if kind == ANSWER else f"draft the {kind}"


def edit(kind: str) -> str:
    return f"edit the {kind}"


def finalise(kind: str) -> str:
    return f"finalise the {kind}"


def steps(kind: str) -> tuple[str, ...]:
    """The outcomes a piece of this kind goes through, in order."""
    return (draft(kind),) if kind == ANSWER else (draft(kind), edit(kind), finalise(kind))


def kind_of(objective: Objective) -> str | None:
    """Which kind of piece an objective is for, from its desired outcome."""
    words = objective.desired_outcome.lower().split()
    return next((k for k in KINDS if k in words), None)


def _costs() -> dict[str, Usage]:
    return {
        draft(REPORT): Usage(credits=1, minutes=240),
        edit(REPORT): Usage(credits=0.25, minutes=60),
        finalise(REPORT): Usage(credits=0.25, minutes=30),
        draft(BRIEF): Usage(credits=0.5, minutes=60),
        edit(BRIEF): Usage(credits=0.25, minutes=30),
        finalise(BRIEF): Usage(credits=0.1, minutes=15),
        draft(ANSWER): Usage(credits=0.5, minutes=60),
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
    "ANSWER",
    "BRIEF",
    "KINDS",
    "REPORT",
    "WRITTEN",
    "Settings",
    "draft",
    "edit",
    "finalise",
    "kind_of",
    "steps",
]
