"""What an on-call engineer's work involves, and the names it goes by.

Goals are identified by the outcomes the pack proposes, so motives and checks
agree on what each goal is for without extra fields in the core records. Each
cost carries ``credits`` (the budget) and ``minutes`` (how long the work takes,
which deadline urgency reads).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Evidence, Goal
from impetus.runtime.config import Table

FEATURE = "feature shipped"
SERVICE = "service healthy"
"""The deliverables: the feature in production, and the service restored."""

IMPLEMENT = "implement the feature"
TESTS = "write tests for the feature"
REVIEW = "request a review of the feature"
DEPLOY = "deploy the feature"
TRIAGE = "triage the alert"
MITIGATE = "mitigate the outage"
VERIFY = "verify the service is healthy"
ROOT_CAUSE = "analyse the root cause"

FEATURE_WORK = (IMPLEMENT, TESTS, REVIEW, DEPLOY)
INCIDENT_WORK = (TRIAGE, MITIGATE, VERIFY, ROOT_CAUSE)


@dataclass(frozen=True, slots=True)
class Settings:
    implement_cost: Usage = field(default_factory=lambda: Usage(credits=1, minutes=240))
    tests_cost: Usage = field(default_factory=lambda: Usage(credits=0.25, minutes=60))
    review_cost: Usage = field(default_factory=lambda: Usage(credits=0.25, minutes=120))
    deploy_cost: Usage = field(default_factory=lambda: Usage(credits=0.5, minutes=30))
    triage_cost: Usage = field(default_factory=lambda: Usage(credits=0.25, minutes=30))
    mitigate_cost: Usage = field(default_factory=lambda: Usage(credits=0.5, minutes=20))
    verify_cost: Usage = field(default_factory=lambda: Usage(credits=0.1, minutes=15))
    root_cause_cost: Usage = field(default_factory=lambda: Usage(credits=3.5, minutes=180))

    @classmethod
    def parse(cls, options: Mapping[str, Any]) -> "Settings":
        t = Table(options, "domain.options")
        default = cls()

        def cost(key: str, fallback: Usage) -> Usage:
            return t.usage(key) if key in t.raw else fallback

        made = cls(
            implement_cost=cost("implement_cost", default.implement_cost),
            tests_cost=cost("tests_cost", default.tests_cost),
            review_cost=cost("review_cost", default.review_cost),
            deploy_cost=cost("deploy_cost", default.deploy_cost),
            triage_cost=cost("triage_cost", default.triage_cost),
            mitigate_cost=cost("mitigate_cost", default.mitigate_cost),
            verify_cost=cost("verify_cost", default.verify_cost),
            root_cause_cost=cost("root_cause_cost", default.root_cause_cost),
        )
        t.done()
        return made


def finding(goal: Goal, key: str) -> Evidence | None:
    """The goal's latest evidence that records ``key``."""
    return next((e for e in reversed(goal.evidence) if key in e.data), None)
