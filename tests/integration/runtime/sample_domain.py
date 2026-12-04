"""A domain pack for runtime tests."""

from collections.abc import Mapping
from typing import Any

from impetus.capabilities.skill import Skill
from impetus.core.budget import Usage
from impetus.core.records import CapabilityKind
from impetus.runtime.domain import DomainPack
from tests.integration.runtime.helpers import Requests

pack = DomainPack(
    name="sample",
    skills=(
        Skill(
            name="validate",
            kind=CapabilityKind.FUNCTION,
            description="check results",
            estimated_cost=Usage(gpu_hours=1),
            parameters={"type": "object", "properties": {}},
        ),
    ),
    motives=(Requests(),),
)


def configured(options: Mapping[str, Any]) -> DomainPack:
    return DomainPack(name=f"sample-{options['flavour']}", skills=pack.skills, motives=pack.motives)


not_a_pack = 42
