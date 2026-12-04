"""Support domain pack: resolve a customer's ticket within a budget of credits.

Load it with::

    [domain]
    pack = "impetus.domains.support"

It contributes skills (request logs, search known issues, reply, analyse
logs, reproduce in a sandbox, and file a feature request, which needs product
approval), motives that triage a ticket, send a known workaround while the
customer gathers logs, diagnose once the logs arrive, and resolve or escalate
to a reproduction, and completion checks for the logs and the ticket. It
reuses the core unchanged: the same arbiter, lifecycle, store, and accounting
as the research pack.
"""

from collections.abc import Mapping
from typing import Any

from impetus.domains.support.checks import LogsReceived, TicketResolved
from impetus.domains.support.motives import (
    DiagnoseFromLogs,
    FeatureRequest,
    OfferWorkaround,
    ResolveTicket,
    TriageTicket,
)
from impetus.domains.support.settings import Settings
from impetus.domains.support.skills import skills
from impetus.runtime.domain import DomainPack


def pack(options: Mapping[str, Any]) -> DomainPack:
    settings = Settings.parse(options)
    return DomainPack(
        name="support",
        skills=skills(settings),
        motives=(
            TriageTicket(settings),
            OfferWorkaround(settings),
            DiagnoseFromLogs(settings),
            ResolveTicket(settings),
            FeatureRequest(settings),
        ),
        completion=LogsReceived(),
        delivery=TicketResolved(),
    )


__all__ = ["Settings", "pack"]
