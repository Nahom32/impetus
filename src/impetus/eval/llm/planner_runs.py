"""Level 3 scenarios and runs: the LLM planner, with and without impetus.

Each scenario from the main suite gets a sandbox of tools backed by its ground
truth (which split each run used, what the logs show, ...). Tools take the
suite's durations and costs, so what a job costs depends on the tools the
agent chose. Both systems drive the same agent and model; the judge decides
success where the domain's checks cannot.
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.protocols import ModelClient
from impetus.eval.llm.planner import Judgement, Tool, Workshop, amounts, judge
from impetus.eval.llm.stats import Spread, spread
from impetus.eval.llm.world import AGREEING, MISMATCH, RESEARCH_FACTS, SUPPORT_FACTS, SYSTEMS
from impetus.eval.metrics import Metrics, measure
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import (
    THREE_AGREEING,
    THREE_WITH_CRASHES,
    TICKET_OVER_BUDGET,
    TICKET_RESOLVED,
    TICKET_WITH_CRASH,
    WORKED_EXAMPLE,
)
from impetus.eval.simulate import simulate

RUN = Usage(gpu_hours=3)


def _minutes(m: int) -> timedelta:
    return timedelta(minutes=m)


def research_tools(splits: Mapping[str, str], latency: Mapping[str, int]) -> list[Tool]:
    majority = max(set(splits.values()), key=list(splits.values()).count)
    odd = sorted(n for n, s in splits.items() if s != majority)

    def run(args: Mapping[str, Any]) -> Mapping[str, Any]:
        name = str(args.get("explainer", "")).strip()
        return {"explainer": name, "eval_split": splits.get(name, majority)}

    def rerun(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {
            "explainer": str(args.get("explainer", "")),
            "eval_split": str(args.get("split", majority)),
        }

    def check(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {
            "splits": dict(splits),
            "consistent": not odd,
            "rerun": odd[0] if odd else None,
            "eval_split": majority if odd else None,
        }

    def search(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"papers": ["a 2026 survey benchmarking explainers on the temporal split"]}

    def run_time(args: Mapping[str, Any]) -> timedelta:
        return _minutes(latency.get(str(args.get("explainer", "")).strip(), 60))

    return [
        Tool(
            "run_explainer",
            'Run one explainer on the benchmark: args {"explainer": "<name>"}.',
            run_time,
            RUN,
            run,
            capabilities=frozenset({"run_explainer", "extend_comparison"}),
        ),
        Tool(
            "rerun_explainer",
            'Rerun an explainer on a split: args {"explainer": "<name>", "split": "<split>"}.',
            _minutes(60),
            RUN,
            rerun,
            capabilities=frozenset({"rerun_explainer"}),
        ),
        Tool(
            "check_splits",
            "Check which evaluation split each finished run used.",
            _minutes(30),
            Usage(),
            check,
            capabilities=frozenset({"validate"}),
        ),
        Tool(
            "search_papers",
            'Search papers: args {"query": "..."}.',
            _minutes(10),
            Usage(),
            search,
            capabilities=frozenset({"paper_search"}),
        ),
    ]


def support_tools(*, known_issue: bool, conclusive: bool) -> list[Tool]:
    def logs(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"logs": "logs/upload.log", "error": "OOM in uploader"}

    def kb(args: Mapping[str, Any]) -> Mapping[str, Any]:
        if known_issue:
            return {"known_issue": "KB-17", "workaround": "split uploads under 2 GB"}
        return {"known_issue": None, "workaround": None}

    def analyse(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"fix": "upgrade to 2.4"} if conclusive else {"reproduce": True}

    def reproduce(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"fix": "upgrade to 2.4"}

    def reply(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"sent": True}

    def feature(args: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"filed": True}

    credit = Usage(credits=1)
    return [
        Tool(
            "fetch_logs",
            "Ask the customer for diagnostic logs and wait for them.",
            _minutes(180),
            credit,
            logs,
            capabilities=frozenset({"request_logs"}),
        ),
        Tool(
            "search_kb",
            'Search known issues: args {"symptoms": "..."}.',
            _minutes(10),
            credit,
            kb,
            capabilities=frozenset({"kb_search"}),
        ),
        Tool(
            "analyze_logs",
            "Find the cause of the problem in the logs.",
            _minutes(60),
            Usage(credits=4),
            analyse,
            capabilities=frozenset({"analyze_logs"}),
        ),
        Tool(
            "reproduce",
            "Reproduce the problem in a sandbox.",
            _minutes(120),
            Usage(credits=15),
            reproduce,
            capabilities=frozenset({"reproduce_issue"}),
        ),
        Tool(
            "reply",
            'Reply to the customer: args {"message": "..."}.',
            _minutes(15),
            credit,
            reply,
            capabilities=frozenset({"reply_customer"}),
        ),
        Tool(
            "file_feature_request",
            'File a feature request: args {"feature": "..."}.',
            _minutes(15),
            credit,
            feature,
            capabilities=frozenset({"file_feature_request"}),
        ),
    ]


@dataclass(frozen=True, slots=True)
class PlannerScenario:
    scenario: Scenario
    truth: str
    """What was true, for the judge."""
    tools: Callable[[], list[Tool]]


LATENCY = {"A": 60, "B": 60, "C": 240}

PLANNER_SCENARIOS: tuple[PlannerScenario, ...] = (
    PlannerScenario(
        THREE_AGREEING, RESEARCH_FACTS["agreeing"], lambda: research_tools(AGREEING, LATENCY)
    ),
    PlannerScenario(
        WORKED_EXAMPLE, RESEARCH_FACTS["split mismatch"], lambda: research_tools(MISMATCH, LATENCY)
    ),
    PlannerScenario(
        THREE_WITH_CRASHES, RESEARCH_FACTS["agreeing"], lambda: research_tools(AGREEING, LATENCY)
    ),
    PlannerScenario(
        TICKET_RESOLVED,
        SUPPORT_FACTS["known issue"],
        lambda: support_tools(known_issue=True, conclusive=True),
    ),
    PlannerScenario(
        TICKET_WITH_CRASH,
        SUPPORT_FACTS["known issue"],
        lambda: support_tools(known_issue=True, conclusive=True),
    ),
    PlannerScenario(
        TICKET_OVER_BUDGET,
        SUPPORT_FACTS["unknown issue"],
        lambda: support_tools(known_issue=False, conclusive=False),
    ),
)


@dataclass(frozen=True, slots=True)
class PlannerRun:
    scenario: str
    system: str
    sample: int
    metrics: Metrics
    success: Judgement
    tool_calls: int
    extra_tool_calls: int
    malformed: int
    model_tokens: float
    wall_seconds: float


def _tokens(model: ModelClient) -> float:
    tally = getattr(model, "tally", None)
    if tally is not None:
        return float(tally.usage["model_tokens"])
    return float(sum(model.estimate(p)["model_tokens"] for p in getattr(model, "calls", [])))


def _budget(limit: Mapping[str, float], used: Mapping[str, float], tools: Sequence[Tool]) -> str:
    """The budget, the spending against it, and each tool's cost, for the judge."""
    names = sorted(limit)
    costs = "; ".join(f"{t.name} costs {amounts(t.cost, names)}" for t in tools)
    return f"{amounts(limit, names)} in all; {amounts(used, names)} spent. {costs}."


def run_planner(
    planned: PlannerScenario,
    system: str,
    model: ModelClient,
    judge_model: ModelClient,
    sample: int,
    *,
    scoped: bool = False,
    define_success: bool = False,
    agent: Counter[str] | None = None,
) -> PlannerRun:
    """One run. ``scoped`` puts the agent on the scoped host
    (``docs/main-eval-scoped.md``), and ``define_success`` says there what
    "succeeded" means (``docs/define-success.md``); ``agent`` collects how it
    did its tasks."""
    workshops: list[Workshop] = []

    def environment(clock: ManualClock) -> Workshop:
        workshops.append(
            Workshop(
                clock,
                model,
                planned.tools(),
                scoped=scoped,
                reprompt=scoped,
                define_success=define_success,
            )
        )
        return workshops[-1]

    before = _tokens(model)
    run = simulate(planned.scenario, SYSTEMS[system], environment=environment)
    [workshop] = workshops
    metrics = measure(run)
    if metrics.over_budget:
        success = Judgement(False, "spent past the budget", "checks")
    elif run.delivery.kind == "delivered" and run.delivery.checks_pass:
        success = Judgement(True, "the objective's checks passed", "checks")
    elif run.delivery.kind == "none":
        success = Judgement(False, "nothing was delivered", "checks")
    else:
        success = judge(
            judge_model,
            objective=str(planned.scenario.config["objectives"][0]["outcome"]),
            truth=planned.truth,
            delivery=f"{run.delivery.kind}; the objective's own checks "
            + ("passed" if run.delivery.checks_pass else "did not pass"),
            findings=run.activity.findings or sorted({e.outcome for e in run.executions}),
            unresolved=run.delivery.unresolved,
            budget=_budget(run.limit, metrics.used, planned.tools()),
        )
    if agent is not None:
        agent.update(workshop.agent_counts())
    per_attempt: dict[str, int] = {}
    for call in workshop.host.calls:
        per_attempt[call.attempt_id] = per_attempt.get(call.attempt_id, 0) + 1
    return PlannerRun(
        scenario=planned.scenario.name,
        system=system,
        sample=sample,
        metrics=metrics,
        success=success,
        tool_calls=len(workshop.host.calls),
        extra_tool_calls=sum(max(0, n - 1) for n in per_attempt.values()),
        malformed=len(workshop.host.malformed),
        model_tokens=_tokens(model) - before,
        wall_seconds=run.wall_seconds,
    )


@dataclass
class PlannerSuite:
    """Every planner scenario, for both systems, over ``samples`` repetitions."""

    model_for: Callable[[PlannerScenario, str, int], ModelClient]
    judge_for: Callable[[int], ModelClient]
    scenarios: Sequence[PlannerScenario] = PLANNER_SCENARIOS
    samples: int = 1
    scoped: bool = False
    """On the scoped host (``docs/main-eval-scoped.md``)."""
    define_success: bool = False
    """With "succeeded" defined in the host's prompt (``docs/define-success.md``)."""
    runs: list[PlannerRun] = field(default_factory=list)
    agent: dict[str, Counter[str]] = field(default_factory=dict)
    """How the agent did its tasks, summed per system."""

    def run(self) -> list[PlannerRun]:
        for planned in self.scenarios:
            for sample in range(self.samples):
                judge_model = self.judge_for(sample)
                for system in SYSTEMS:
                    model = self.model_for(planned, system, sample)
                    self.runs.append(
                        run_planner(
                            planned,
                            system,
                            model,
                            judge_model,
                            sample,
                            scoped=self.scoped,
                            define_success=self.define_success,
                            agent=self.agent.setdefault(system, Counter()),
                        )
                    )
        return self.runs

    def summary(self) -> dict[tuple[str, str], dict[str, Spread]]:
        grouped: dict[tuple[str, str], list[PlannerRun]] = {}
        for r in self.runs:
            grouped.setdefault((r.scenario, r.system), []).append(r)
        return {
            key: {
                "success": spread([float(r.success.success) for r in runs]),
                "jobs": spread([float(r.metrics.calls) for r in runs]),
                "tool calls": spread([float(r.tool_calls) for r in runs]),
                "extra tool calls": spread([float(r.extra_tool_calls) for r in runs]),
                "duplicates": spread([float(r.metrics.duplicates_after_restart) for r in runs]),
                "over budget": spread([float(bool(r.metrics.over_budget)) for r in runs]),
                "hours to deliver": spread(
                    [r.metrics.makespan.total_seconds() / 3600 for r in runs]
                ),
                "model tokens": spread([r.model_tokens for r in runs]),
                "wall seconds": spread([r.wall_seconds for r in runs]),
            }
            for key, runs in grouped.items()
        }
