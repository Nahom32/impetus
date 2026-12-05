"""What the paralegal agent can do.

Researching, drafting, and writing are the agent's own foreground work: they
hold its attention, and switching away pauses them. A partner's review and a
court filing are external jobs that free the agent meanwhile.
"""

from impetus.capabilities.skill import Skill
from impetus.core.records import CapabilityKind
from impetus.domains.casework.settings import EXTERNAL, STEPS, Settings, outcome


def capability(name: str) -> str:
    """The skill that produces an outcome: its words joined by underscores."""
    return name.replace(" ", "_")


def skills(settings: Settings) -> tuple[Skill, ...]:
    made = []
    for kind, names in STEPS.items():
        for step in names:
            produced = outcome(kind, step)
            made.append(
                Skill(
                    name=capability(produced),
                    kind=CapabilityKind.FUNCTION,
                    description=produced[0].upper() + produced[1:] + ".",
                    estimated_cost=settings.costs[produced],
                    foreground=step not in EXTERNAL,
                    parameters={"type": "object", "properties": {}},
                )
            )
    return tuple(made)
