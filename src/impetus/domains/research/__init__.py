"""Research domain pack: compare explainers under a fixed compute budget.

Load it with::

    [domain]
    pack = "impetus.domains.research"
    options = { explainers = ["A", "B", "C"], attribute = "eval_split" }

It contributes skills (run, rerun, validate, paper search, and extending the
comparison, which needs approval), motives that plan the runs, validate while
waiting, recheck, defer extra explainers, and propose corrective reruns, the
built-in check that results agree on the evaluation split, and completion
checks for runs and for the comparison as a whole.
"""

from collections.abc import Mapping
from typing import Any

from impetus.domains.research.checks import ComparisonReady, ResultRecorded
from impetus.domains.research.motives import (
    ComparisonProgress,
    CorrectiveRerun,
    ExplainerDiscovery,
    PlanComparison,
)
from impetus.domains.research.settings import Settings
from impetus.domains.research.skills import skills
from impetus.motives.builtin.evidence_check import EvidenceCheck
from impetus.runtime.domain import DomainPack


def pack(options: Mapping[str, Any]) -> DomainPack:
    settings = Settings.parse(options)
    return DomainPack(
        name="research",
        skills=skills(settings),
        motives=(
            PlanComparison(settings),
            ComparisonProgress(settings),
            ExplainerDiscovery(settings),
            CorrectiveRerun(settings),
            EvidenceCheck(
                attributes=frozenset({settings.attribute}),
                capability="validate",
                estimated_cost=settings.validate_cost,
            ),
        ),
        completion=ResultRecorded(settings),
        delivery=ComparisonReady(settings),
    )


__all__ = ["Settings", "pack"]
