"""Editorial domain pack: an analyst agent writing pieces for clients.

Load it with::

    [domain]
    pack = "impetus.domains.editorial"

It is the fresh held-out workflow of the strict switching confirmation test
(``docs/strict-switching-confirmation.md``), written after that document and
not used to develop impetus. Each objective is one piece of writing (a report,
a brief, or an answer, named in its desired outcome). Drafting, finalising,
and writing an answer are foreground work; an editor's edit is an external
job. It reuses the core unchanged.
"""

from collections.abc import Mapping
from typing import Any

from impetus.domains.editorial.checks import WritingDelivered, WritingLeft
from impetus.domains.editorial.motives import Commission, WritingProgress
from impetus.domains.editorial.settings import Settings
from impetus.domains.editorial.skills import skills
from impetus.runtime.domain import DomainPack


def pack(options: Mapping[str, Any]) -> DomainPack:
    settings = Settings.parse(options)
    return DomainPack(
        name="editorial",
        skills=skills(settings),
        motives=(Commission(settings), WritingProgress(settings)),
        delivery=WritingDelivered(),
        remaining_work=WritingLeft(settings.costs),
    )


__all__ = ["Settings", "pack"]
