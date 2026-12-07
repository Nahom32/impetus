"""What a comparison of explainers involves, and the names its work goes by.

Goals are identified by the outcomes the pack proposes (``run explainer A``,
``rerun explainer B on split-1``, ...), so the motives and checks agree on what
each goal is for without any extra fields in the core records.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import Evidence, Goal
from impetus.runtime.config import ConfigError, Table

COMPARISON = "comparison table"
"""The deliverable every requested run and check contributes to."""
VALIDATE = "validate finished runs"
RECHECK = "recheck the comparison"

_RUN = re.compile(r"^run explainer (?P<name>\S+)$")
_RERUN = re.compile(r"^rerun explainer (?P<name>\S+) on (?P<split>\S+)$")


@dataclass(frozen=True, slots=True)
class Settings:
    explainers: tuple[str, ...] = ("A", "B", "C")
    """The explainers the user asked to compare."""
    attribute: str = "eval_split"
    """The fact every result must agree on for the comparison to be valid."""
    run_cost: Usage = field(default_factory=lambda: Usage(gpu_hours=3, minutes=60))
    validate_cost: Usage = field(default_factory=lambda: Usage(minutes=45))
    search_cost: Usage = field(default_factory=lambda: Usage(minutes=10))
    approval: str = "user_approval"
    """Permission needed to add an explainer the user did not ask for."""
    comparisons: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """The explainers particular objectives compare, by objective ID; any other
    objective compares ``explainers``."""
    foreground: bool = False
    """Whether the agent's own work (validating, rechecking, searching papers)
    holds its single foreground, so that switching away pauses it. Off by
    default: every job runs alongside the others, as if the agent had
    unlimited attention. Runs are cluster jobs either way."""

    def explainers_for(self, objective_id: str) -> tuple[str, ...]:
        """The explainers an objective compares."""
        return self.comparisons.get(objective_id, self.explainers)

    @classmethod
    def parse(cls, options: Mapping[str, Any]) -> "Settings":
        t = Table(options, "domain.options")
        explainers = tuple(t.texts("explainers")) or ("A", "B", "C")
        if len(set(explainers)) != len(explainers):
            raise ConfigError("domain.options.explainers lists an explainer twice")
        table = t.table("comparisons")
        comparisons = {str(k): tuple(table.texts(k)) for k in table.raw}
        for objective_id, names in comparisons.items():
            if not names or len(set(names)) != len(names):
                raise ConfigError(
                    f"domain.options.comparisons.{objective_id} must list each explainer once"
                )
        table.done()
        default = cls()

        def cost(key: str, fallback: Usage) -> Usage:
            return t.usage(key) if key in t.raw else fallback

        made = cls(
            explainers=explainers,
            attribute=t.text("attribute", "eval_split"),
            run_cost=cost("run_cost", default.run_cost),
            validate_cost=cost("validate_cost", default.validate_cost),
            search_cost=cost("search_cost", default.search_cost),
            approval=t.text("approval", default.approval),
            comparisons=comparisons,
            foreground=t.flag("foreground", default.foreground),
        )
        t.done()
        return made


def run_outcome(name: str) -> str:
    return f"run explainer {name}"


def rerun_outcome(name: str, split: str) -> str:
    return f"rerun explainer {name} on {split}"


def extend_outcome(name: str) -> str:
    return f"add explainer {name} to the comparison"


def explainer_of(goal: Goal) -> str | None:
    """The explainer a run or rerun goal produces a result for."""
    match = _RUN.match(goal.target_outcome) or _RERUN.match(goal.target_outcome)
    return match["name"] if match else None


def is_rerun(goal: Goal) -> bool:
    return _RERUN.match(goal.target_outcome) is not None


def result_of(goal: Goal, attribute: str) -> Evidence | None:
    """The goal's latest evidence that records ``attribute``: its result."""
    return next((e for e in reversed(goal.evidence) if attribute in e.data), None)
