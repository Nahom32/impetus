"""Casework domain pack: a paralegal agent handling legal matters.

Load it with::

    [domain]
    pack = "impetus.domains.casework"

It is the third held-out workflow, for testing the lookahead switching rule
(``docs/lookahead-third-workflow.md``), written after that document and not
used to develop impetus. Each objective is one piece of work (a filing, a
motion, or a letter, named in its desired outcome). Researching, drafting,
and writing are foreground work; a partner's review and a court filing are
external jobs. It reuses the core unchanged.
"""

from collections.abc import Mapping
from typing import Any

from impetus.domains.casework.checks import MatterHandled, WorkLeft
from impetus.domains.casework.motives import CaseProgress, Request
from impetus.domains.casework.settings import Settings
from impetus.domains.casework.skills import skills
from impetus.runtime.domain import DomainPack


def pack(options: Mapping[str, Any]) -> DomainPack:
    settings = Settings.parse(options)
    return DomainPack(
        name="casework",
        skills=skills(settings),
        motives=(Request(settings), CaseProgress(settings)),
        delivery=MatterHandled(),
        remaining_work=WorkLeft(settings.costs),
    )


__all__ = ["Settings", "pack"]
