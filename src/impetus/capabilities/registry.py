"""The registry of skills the agent can use.

``SkillRegistry`` satisfies ``core.CapabilityRegistry``: other modules see
read-only ``Capability`` views, while the registry keeps the full skills.
"""

from collections.abc import Iterable, Iterator, Sequence

from impetus.capabilities.feasibility import Grants, assess, granted
from impetus.capabilities.skill import Skill
from impetus.core.records import Capability, Feasibility, Goal, Objective, Proposal
from impetus.core.snapshot import Snapshot


class DuplicateSkillError(ValueError):
    """A skill with this name is already registered."""


class UnknownSkillError(LookupError):
    """No skill with this name is registered."""


class SkillRegistry:
    """Skills by name, and the permissions the agent holds to use them."""

    def __init__(self, skills: Iterable[Skill] = (), *, grants: Grants = frozenset()) -> None:
        self._skills: dict[str, Skill] = {}
        self._grants = grants
        self.register_all(skills)

    # ---------------------------------------------------------- registration

    def register(self, skill: Skill, *, replace: bool = False) -> None:
        """Add a skill. Raises ``DuplicateSkillError`` if the name is taken,
        unless ``replace`` is set (e.g. to install a new version)."""
        if not replace and skill.name in self._skills:
            raise DuplicateSkillError(f"skill {skill.name} is already registered")
        self._skills[skill.name] = skill

    def register_all(self, skills: Iterable[Skill]) -> None:
        """Add several skills, all or none."""
        batch = list(skills)
        names = [s.name for s in batch]
        if repeated := sorted({n for n in names if names.count(n) > 1}):
            raise DuplicateSkillError(f"skills {repeated} appear more than once")
        if taken := sorted(n for n in names if n in self._skills):
            raise DuplicateSkillError(f"skills {taken} are already registered")
        for skill in batch:
            self._skills[skill.name] = skill

    def unregister(self, name: str) -> Skill:
        try:
            return self._skills.pop(name)
        except KeyError:
            raise UnknownSkillError(f"no skill named {name}") from None

    # ---------------------------------------------------------------- lookup

    def skill(self, name: str) -> Skill | None:
        return self._skills.get(name)

    def require(self, name: str) -> Skill:
        skill = self._skills.get(name)
        if skill is None:
            raise UnknownSkillError(f"no skill named {name}")
        return skill

    def get(self, name: str) -> Capability | None:
        skill = self._skills.get(name)
        return None if skill is None else skill.capability

    def available(self) -> Sequence[Capability]:
        """Every registered capability, by name."""
        return [skill.capability for skill in self]

    def usable_for(self, objective: Objective) -> list[Skill]:
        """Skills the objective allows and the agent holds every permission for.

        Preconditions are not checked: they depend on the candidate.
        """
        held = granted(self._grants, objective)
        return [s for s in self if objective.permits(s.name) and s.permissions <= held]

    def assess(self, candidate: Proposal | Goal, snapshot: Snapshot) -> Feasibility:
        return assess(
            self._skills.get(candidate.required_capability), candidate, snapshot, self._grants
        )

    def __contains__(self, name: object) -> bool:
        return name in self._skills

    def __len__(self) -> int:
        return len(self._skills)

    def __iter__(self) -> Iterator[Skill]:
        return iter(sorted(self._skills.values(), key=lambda s: s.name))
