"""Ops domain pack: an on-call engineer agent balancing a feature and incidents.

Load it with::

    [domain]
    pack = "impetus.domains.ops"

It is the held-out workflow of the goal-selection experiment
(``docs/goal-selection-experiment.md``), written after that document and not
used to develop impetus. It contributes skills, some of them foreground work
(implementing, writing tests, triaging, verifying, analysing a root cause) and
some external jobs (a review, a deploy, a rollback); motives that carry a
feature from implementation to deploy and an incident from alert to a verified
healthy service, and analyse a repeat outage's root cause; and a delivery
check for each kind of objective. It reuses the core unchanged.
"""

from collections.abc import Mapping
from typing import Any

from impetus.domains.ops.checks import OpsDelivered, OpsLeft
from impetus.domains.ops.motives import (
    FeatureProgress,
    HealthReport,
    IncidentProgress,
    RespondToAlert,
    ShipFeature,
)
from impetus.domains.ops.settings import Settings
from impetus.domains.ops.skills import skills
from impetus.runtime.domain import DomainPack


def pack(options: Mapping[str, Any]) -> DomainPack:
    settings = Settings.parse(options)
    return DomainPack(
        name="ops",
        skills=skills(settings),
        motives=(
            ShipFeature(settings),
            FeatureProgress(settings),
            RespondToAlert(settings),
            IncidentProgress(settings),
            HealthReport(settings),
        ),
        delivery=OpsDelivered(),
        remaining_work=OpsLeft(settings),
    )


__all__ = ["Settings", "pack"]
