"""What resolving a support ticket involves, and the names its work goes by.

Goals are identified by the outcomes the pack proposes, so motives and checks
agree on what each goal is for without extra fields in the core records.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Evidence, Goal
from impetus.runtime.config import Table

FIRST_RESPONSE = "first response"
RESOLUTION = "resolution"
"""The deliverables: a useful reply soon, and the problem fixed."""

REQUEST_LOGS = "request diagnostic logs"
SEARCH = "search known issues"
DIAGNOSE = "diagnose the problem from the logs"
REPRODUCE = "reproduce the problem in a sandbox"
WORKAROUND = "send the workaround for "
FIX = "send the fix: "
FEATURE = "file a feature request: "


@dataclass(frozen=True, slots=True)
class Settings:
    request_cost: Usage = field(default_factory=lambda: Usage(credits=1, minutes=5))
    search_cost: Usage = field(default_factory=lambda: Usage(credits=1, minutes=10))
    reply_cost: Usage = field(default_factory=lambda: Usage(credits=1, minutes=15))
    diagnose_cost: Usage = field(default_factory=lambda: Usage(credits=4, minutes=60))
    reproduce_cost: Usage = field(default_factory=lambda: Usage(credits=15, minutes=120))
    feature_cost: Usage = field(default_factory=lambda: Usage(credits=1, minutes=10))
    approval: str = "product_approval"
    """Permission needed to file feature requests on the customer's behalf."""
    foreground: bool = False
    """Whether the agent's own work (searching, replying, diagnosing,
    reproducing) holds its single foreground, so that switching away pauses
    it. Off by default: every job runs alongside the others, as if the agent
    had unlimited attention."""

    @classmethod
    def parse(cls, options: Mapping[str, Any]) -> "Settings":
        t = Table(options, "domain.options")
        default = cls()

        def cost(key: str, fallback: Usage) -> Usage:
            return t.usage(key) if key in t.raw else fallback

        made = cls(
            request_cost=cost("request_cost", default.request_cost),
            search_cost=cost("search_cost", default.search_cost),
            reply_cost=cost("reply_cost", default.reply_cost),
            diagnose_cost=cost("diagnose_cost", default.diagnose_cost),
            reproduce_cost=cost("reproduce_cost", default.reproduce_cost),
            feature_cost=cost("feature_cost", default.feature_cost),
            approval=t.text("approval", default.approval),
            foreground=t.flag("foreground", default.foreground),
        )
        t.done()
        return made


def finding(goal: Goal, key: str) -> Evidence | None:
    """The goal's latest evidence that records ``key``."""
    return next((e for e in reversed(goal.evidence) if key in e.data), None)
