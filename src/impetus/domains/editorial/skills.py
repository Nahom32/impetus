"""What the analyst agent can do.

Drafting, finalising, and writing an answer are the agent's own foreground
work: they hold its attention, and switching away pauses them. An edit is an
external job (an editor reviews the piece) that frees the agent meanwhile.
"""

from impetus.capabilities.skill import Skill
from impetus.core.records import CapabilityKind
from impetus.domains.editorial.settings import ANSWER, KINDS, Settings, draft, edit, finalise


def capability(outcome: str) -> str:
    """The skill that produces ``outcome``: its words joined by underscores."""
    return outcome.replace(" ", "_")


def skills(settings: Settings) -> tuple[Skill, ...]:
    made = []
    for kind in KINDS:
        outcomes = [(draft(kind), True)]
        if kind != ANSWER:
            outcomes += [(edit(kind), False), (finalise(kind), True)]
        for outcome, foreground in outcomes:
            made.append(
                Skill(
                    name=capability(outcome),
                    kind=CapabilityKind.FUNCTION,
                    description=outcome[0].upper() + outcome[1:] + ".",
                    estimated_cost=settings.costs[outcome],
                    foreground=foreground,
                    parameters={"type": "object", "properties": {}},
                )
            )
    return tuple(made)
