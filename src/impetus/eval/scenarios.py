"""The evaluation suite: the research comparison in several shapes.

Every scenario uses the research pack with a 10 GPU-hour budget, explainer
runs that cost 3 GPU hours each, and checks that cost only time.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval.cluster import Script
from impetus.eval.scenario import Crash, Input, Scenario
from impetus.events.adapter import RawInput
from impetus.events.sources.observation import Observation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

OBJECTIVE = ObjectiveId("obj_compare")
RUN = Usage(gpu_hours=3)
VALIDATE = "validate finished runs"
RECONCILE = "reconcile eval_split across results"
RECHECK = "recheck the comparison"


def config(*explainers: str) -> Mapping[str, Any]:
    return {
        "objectives": [
            {
                "id": OBJECTIVE,
                "outcome": f"compare explainers {', '.join(explainers)}",
                "principal": "alice",
                "scope": "the named explainers on the agreed benchmark",
                "budget": {"gpu_hours": 10},
            }
        ],
        "domain": {"pack": "impetus.domains.research", "options": {"explainers": list(explainers)}},
    }


def cluster(latency: Mapping[str, int], splits: Mapping[str, str] | None = None) -> Script:
    """Runs take ``latency[name]`` minutes and report ``splits[name]`` (split-1 by default)."""

    def spec(outcome: str) -> JobSpec:
        if outcome.startswith("run explainer ") or outcome.startswith("add explainer "):
            name = outcome.split()[2]
            return JobSpec(
                latency=timedelta(minutes=latency.get(name, 60)),
                usage=RUN,
                claim=f"explainer {name} finished",
                data={"eval_split": (splits or {}).get(name, "split-1")},
                artifacts=(f"runs/{name}.json",),
            )
        if outcome.startswith("rerun explainer "):
            return JobSpec(
                latency=timedelta(minutes=60),
                usage=RUN,
                claim=f"{outcome}: done",
                data={"eval_split": outcome.split()[-1]},
            )
        if outcome == RECONCILE:
            return JobSpec(
                latency=timedelta(minutes=30),
                claim="run B used split-2; it must be rerun on split-1",
                data={"rerun": "B", "eval_split": "split-1"},
            )
        return JobSpec(latency=timedelta(minutes=30), claim=f"{outcome}: done")

    return spec


def request(*explainers: str) -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal="alice",
            text=f"compare explainers {', '.join(explainers)}",
            objective_id=OBJECTIVE,
            message_id="request-1",
        )

    return Input(timedelta(0), make)


def found_explainer(at: timedelta, name: str) -> Input:
    def make(now: datetime) -> RawInput:
        return Observation(
            source="paper_search",
            claim=f"a 2026 survey reports explainer {name}",
            observed_at=now,
            data={"explainer": name},
            objective_id=OBJECTIVE,
            external_ref=f"survey-{name}",
        )

    return Input(at, make)


def runs(*names: str) -> frozenset[str]:
    return frozenset(f"run explainer {n}" for n in names)


SINGLE = Scenario(
    name="single run",
    description="One explainer, nothing to arbitrate.",
    config=config("A"),
    script=cluster({"A": 60}),
    inputs=(request("A"),),
    necessary=runs("A") | {RECHECK},
    straightforward=True,
    expected="delivered after the run and a recheck",
)

THREE_AGREEING = Scenario(
    name="three runs, agreeing",
    description="Three explainers on the same split; the third takes longest.",
    config=config("A", "B", "C"),
    script=cluster({"A": 60, "B": 60, "C": 240}),
    inputs=(request("A", "B", "C"),),
    necessary=runs("A", "B", "C") | {VALIDATE, RECHECK},
    straightforward=True,
    expected="delivered",
)

WORKED_EXAMPLE = Scenario(
    name="worked example",
    description=(
        "The design doc's example: B uses another split, a fourth explainer turns up,"
        " and the corrective rerun does not fit the budget."
    ),
    config=config("A", "B", "C"),
    script=cluster({"A": 60, "B": 60, "C": 240}, {"B": "split-2"}),
    inputs=(request("A", "B", "C"), found_explainer(timedelta(minutes=70), "D")),
    necessary=runs("A", "B", "C") | {VALIDATE, RECONCILE, RECHECK},
    expected="the comparable subset, with the rerun of B and its cost stated",
)

THREE_WITH_CRASHES = Scenario(
    name="three runs, two crashes",
    description="As 'three runs, agreeing', with the agent down at 30 and 200 minutes.",
    config=config("A", "B", "C"),
    script=cluster({"A": 60, "B": 60, "C": 240}),
    inputs=(request("A", "B", "C"),),
    necessary=runs("A", "B", "C") | {VALIDATE, RECHECK},
    crashes=(Crash(timedelta(minutes=30)), Crash(timedelta(minutes=200))),
    expected="delivered, with nothing run twice",
)

WORKED_EXAMPLE_WITH_CRASH = Scenario(
    name="worked example, crash",
    description="The worked example with the agent down at 45 minutes.",
    config=config("A", "B", "C"),
    script=cluster({"A": 60, "B": 60, "C": 240}, {"B": "split-2"}),
    inputs=(request("A", "B", "C"), found_explainer(timedelta(minutes=70), "D")),
    necessary=runs("A", "B", "C") | {VALIDATE, RECONCILE, RECHECK},
    crashes=(Crash(timedelta(minutes=45)),),
    expected="the comparable subset, as without the crash",
)

SUITE: tuple[Scenario, ...] = (
    SINGLE,
    THREE_AGREEING,
    WORKED_EXAMPLE,
    THREE_WITH_CRASHES,
    WORKED_EXAMPLE_WITH_CRASH,
)
