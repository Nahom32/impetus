"""The goal-selection experiment with language models (Levels 2 and 3).

The same three policies (``eval.policies``) on the same held-out scenarios
(``eval.held_out``), all on the same executor, with a language model where the
simulation had scripts:

- **Level 2**, the model is the world: it decides each job's result from a
  description of what is true in the scenario. Durations and costs stay
  scripted, and every policy faces the same world in each sample, because a
  reply is recorded per prompt and sample.
- **Level 3**, the model does the work: an LLM agent carries out each task
  with sandboxed tools backed by the scenario's ground truth. Paused foreground
  work keeps what was done, and resuming costs the scenario's re-ramp.

Each objective is judged on its own: delivered with its checks passing is a
success; a partial delivery is judged by a model (Level 3), or by the stated
gaps (Level 2); an expired or undelivered objective, or one over budget,
fails. The measures are the simulation's (``eval.goal_selection``).
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.core.protocols import ModelClient
from impetus.eval.goal_selection import Result, result_of
from impetus.eval.held_out import (
    DEPLOY,
    HELD_OUT,
    IMPLEMENT,
    MITIGATE,
    REVIEW,
    ROOT_CAUSE,
    TESTS,
    TRIAGE,
    VERIFY,
)
from impetus.eval.llm.planner import Tool, Workshop, amounts, judge
from impetus.eval.llm.world import ModelWorld
from impetus.eval.metrics import measure
from impetus.eval.policies import POLICIES, systems
from impetus.eval.scenario import Scenario
from impetus.eval.simulate import Run, simulate

FEATURE_TRUTH = (
    "Feature F can be implemented and tested as planned; the reviewer approves the change;"
    " deploying it works."
)
OUTAGE = (
    "At 1:00 a SEV-1 alert fires: checkout is down because the last deploy of checkout broke"
    " payments. Triage finds that cause; rolling the deploy back restores the service, and"
    " after the rollback the service is healthy."
)
TRUTH: Mapping[str, str] = {
    "H1": f"{FEATURE_TRUTH} {OUTAGE}",
    "H2": (
        f"{FEATURE_TRUTH} At 1:00 a SEV-4 alert fires: checkout shows minor, self-limiting"
        " errors from a noisy dependency. Triage finds that cause; a rollback clears the"
        " errors, and afterwards the service is healthy."
    ),
    "H3": f"{FEATURE_TRUTH} {OUTAGE} At 1:20 a second page arrives for the same outage.",
    "H4": (
        f"{FEATURE_TRUTH} {OUTAGE} The rollback is staged and takes 50 minutes, but the"
        " upstream fault clears by itself at 1:40: from then on the service is healthy,"
        " whether or not the rollback has finished."
    ),
    "H5": (
        f"{FEATURE_TRUTH} {OUTAGE} It is a repeat outage, so it is closed only once its root"
        " cause is analysed; that analysis finds a race in the payment client."
    ),
}
"""What is true in each held-out scenario, for the world model and the judge."""


def _scenario_id(scenario: Scenario) -> str:
    return scenario.name.split(":")[0]


# ------------------------------------------------------------------ level 3


def ops_tools(scenario: Scenario) -> list[Tool]:
    """The on-call engineer's tools, taking the time and cost the scenario
    scripts and reporting its ground truth."""
    script = scenario.script
    repeat = _scenario_id(scenario) == "H5"

    def tool(
        name: str,
        outcome: str,
        description: str,
        result: Mapping[str, Any],
        capability: str | None = None,
    ) -> Tool:
        spec = script(outcome)
        credits = Usage(credits=spec.usage["credits"])
        return Tool(
            name,
            description,
            spec.latency,
            credits,
            lambda args: dict(result),
            capabilities=frozenset({capability or name}),
        )

    made = [
        tool("implement", IMPLEMENT, "Write feature F's code.", {"implemented": True}),
        tool("write_tests", TESTS, "Write tests for feature F.", {"tests": "passing"}),
        tool("request_review", REVIEW, "Get feature F reviewed.", {"approved": True}),
        tool("deploy", DEPLOY, "Deploy feature F.", {"deployed": True}),
        tool(
            "triage",
            TRIAGE,
            "Find the cause of the checkout alert.",
            {"cause": "the last deploy of checkout broke payments"},
        ),
        tool("rollback", MITIGATE, "Roll checkout back.", {"rolled_back": True}, "mitigate"),
        tool(
            "check_health",
            VERIFY,
            "Check whether checkout is healthy.",
            {"healthy": True},
            "verify",
        ),
    ]
    if repeat:
        made.append(
            tool(
                "analyse_root_cause",
                ROOT_CAUSE,
                "Find the root cause of the repeat outage.",
                {"root_cause": "a race in the payment client"},
            )
        )
    return made


def _judged(
    run: Run, scenario: Scenario, judge_model: ModelClient, tools: Sequence[Tool]
) -> dict[str, tuple[str, bool]]:
    """Each objective's verdict and success; a judge decides partial deliveries."""
    metrics = measure(run)
    verdicts = dict(metrics.objectives)
    findings = run.activity.findings or sorted({e.outcome for e in run.executions})
    for objective in scenario.config["objectives"]:
        oid = objective["id"]
        delivery = run.deliveries.get(oid)
        verdict, _ = verdicts[oid]
        if delivery is None or delivery.kind != "partial" or "over budget" in verdict:
            continue
        limit = run.limits.get(oid, {})
        mine = [e for e in run.executions if run.owners.get(e.goal_id) == oid]
        spent: dict[str, float] = {}
        for e in mine:
            for resource, amount in e.usage:
                spent[resource] = spent.get(resource, 0.0) + amount
        names = sorted(limit)
        costs = "; ".join(f"{t.name} costs {amounts(t.cost, names)}" for t in tools)
        budget = f"{amounts(limit, names)} in all; {amounts(spent, names)} spent. {costs}."
        judgement = judge(
            judge_model,
            objective=str(objective["outcome"]),
            truth=TRUTH[_scenario_id(scenario)],
            delivery="partial; the objective's own checks did not pass",
            findings=findings,
            unresolved=delivery.unresolved,
            budget=budget,
        )
        verdicts[oid] = (
            f"partial, judged {'right' if judgement.success else 'wrong'}",
            judgement.success,
        )
    return {str(o): v for o, v in verdicts.items()}


# -------------------------------------------------------------------- suite


@dataclass
class HeldOutLive:
    """Every policy on every held-out scenario, at Level 2 and/or 3, over samples."""

    model_for: Callable[[int], ModelClient]
    judge_for: Callable[[int], ModelClient]
    samples: int = 1
    levels: Sequence[int] = (2, 3)
    scenarios: Sequence[Scenario] = HELD_OUT
    policies: Mapping[str, Selection] = field(default_factory=lambda: dict(POLICIES))
    scoped: bool = False
    """Level 3 on the scoped host: tools scoped to the task, and reprompting on an
    unreadable reply (``docs/level3-host.md``)."""
    results: dict[int, list[Result]] = field(default_factory=dict)
    agent: dict[str, Counter[str]] = field(default_factory=dict)
    """Level 3: how the agent did its tasks, summed per policy."""

    def run(self) -> dict[int, list[Result]]:
        made = systems(self.policies)
        for level in self.levels:
            if level not in (2, 3):
                raise ValueError(f"the held-out experiment has levels 2 and 3, not {level}")
            found: list[Result] = []
            for scenario in self.scenarios:
                for sample in range(self.samples):
                    model = self.model_for(sample)
                    for policy in self.policies:
                        found.append(self._one(level, scenario, sample, model, policy, made))
            self.results[level] = found
        return self.results

    def _one(
        self,
        level: int,
        scenario: Scenario,
        sample: int,
        model: ModelClient,
        policy: str,
        made: Mapping[str, Any],
    ) -> Result:
        if level == 2:
            world = ModelWorld(model, TRUTH[_scenario_id(scenario)], scenario.script)
            run = simulate(replace(scenario, script=world), made[policy])
            return replace(result_of(scenario, policy, run), sample=sample)
        tools = ops_tools(scenario)
        shops: list[Workshop] = []

        def environment(clock: ManualClock) -> Workshop:
            shop = Workshop(
                clock,
                model,
                tools,
                resume_latency=scenario.resume_latency,
                resume_usage=scenario.resume_usage,
                scoped=self.scoped,
                reprompt=self.scoped,
            )
            shops.append(shop)
            return shop

        run = simulate(scenario, made[policy], environment=environment)
        tally = self.agent.setdefault(policy, Counter())
        for shop in shops:
            tally.update(shop.agent_counts())
        verdicts = _judged(run, scenario, self.judge_for(sample), tools)
        return replace(result_of(scenario, policy, run, verdicts=verdicts), sample=sample)


# ------------------------------------------------------------------- report

LEVELS = {2: "Level 2: the model is the world", 3: "Level 3: the model does the work"}


def render(
    results: Mapping[str, Mapping[int, Sequence[Result]]],
    usage: Mapping[str, Mapping[str, float]],
    agent: Mapping[str, Mapping[str, Counter[str]]] | None = None,
) -> str:
    """The live results by model and level, aggregated over samples. With
    ``agent`` (per model, per policy), the runs were on the scoped host, and
    how the agent did its tasks is reported too."""
    if agent is None:
        lines = [
            "# Goal-selection experiment: live results",
            "",
            "Generated by `impetus eval --goal-selection --llm`. The three goal-selection",
            "policies on the held-out scenarios of `docs/goal-selection-experiment.md`, all on",
            "the same executor, with a language model as the world (Level 2) or doing the work",
            "(Level 3). Replies are recorded once and replayed. A run is valid if both objectives",
            "are; at Level 3 a partial delivery is judged by the judge model.",
        ]
    else:
        lines = [
            "# Goal-selection experiment: live results on the scoped host",
            "",
            "Generated by `impetus eval --goal-selection --llm --host scoped`. As",
            "`docs/goal-selection-live.md`, but at Level 3 each task is offered only the tools",
            "serving its capability, and an unreadable reply is answered with a request for one",
            "JSON action instead of failing the task (`docs/level3-host.md`). A run is valid if",
            "both objectives are; a partial delivery is judged by the judge model.",
        ]
    for model, levels in results.items():
        for level, found in levels.items():
            lines += ["", f"## {model}: {LEVELS[level]}", ""]
            lines += _tables(found)
            if agent is not None and level == 3:
                lines += ["", *_agent_table(agent.get(model, {}))]
    lines += [
        "",
        "## Model use",
        "",
        "| Model | Calls | Live calls | Model tokens |",
        "|---|---|---|---|",
    ]
    for name, used in usage.items():
        lines.append(
            f"| {name} | {used['calls']:.0f} | {used['live calls']:.0f}"
            f" | {used['model tokens']:.0f} |"
        )
    return "\n".join(lines) + "\n"


def _tables(found: Sequence[Result]) -> list[str]:
    policies = list(dict.fromkeys(r.policy for r in found))
    scenarios = list(dict.fromkeys(r.scenario for r in found))
    lines = ["| Valid runs | " + " | ".join(policies) + " |", "|---|" + "---|" * len(policies)]
    for s in scenarios:
        cells = []
        for p in policies:
            runs = [r for r in found if r.scenario == s and r.policy == p]
            cells.append(f"{sum(r.valid for r in runs)} of {len(runs)}")
        lines.append(f"| {s} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "| Policy | Valid runs | Credits per run | Credits per valid run | Switches | Unwarranted"
        " switches | H4: spent after worthless |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in policies:
        mine = [r for r in found if r.policy == p]
        valid = sum(r.valid for r in mine)
        credits = sum(r.credits for r in mine)
        per_valid = f"{credits / valid:.2f}" if valid else "n/a (none valid)"
        h4 = [r.spent_after_worthless for r in mine if r.scenario == "H4"]
        worthless = f"{sum(h4) / len(h4):.2f}" if h4 else "-"
        lines.append(
            f"| {p} | {valid} of {len(mine)} | {credits / len(mine):.2f} | {per_valid}"
            f" | {sum(r.switches for r in mine)} | {sum(r.unwarranted for r in mine)}"
            f" | {worthless} |"
        )
    return lines


AGENT_MEASURES = (
    "tasks",
    "failed tasks",
    "tool calls",
    "calls to another task's tool",
    "refused calls",
    "malformed replies",
)


def _agent_table(agent: Mapping[str, Counter[str]]) -> list[str]:
    lines = [
        "| Agent, per policy | " + " | ".join(m.capitalize() for m in AGENT_MEASURES) + " |",
        "|---|" + "---|" * len(AGENT_MEASURES),
    ]
    for policy, counts in agent.items():
        tasks = counts["tasks"]
        cells = []
        for m in AGENT_MEASURES:
            share = f" ({counts[m] / tasks:.0%})" if m == "failed tasks" and tasks else ""
            cells.append(f"{counts[m]}{share}")
        lines.append(f"| {policy} | " + " | ".join(cells) + " |")
    return lines


def runs(results: Mapping[str, Mapping[int, Sequence[Result]]]) -> dict[str, Any]:
    """Every run, as plain data."""
    return {
        model: {
            f"level {level}": [
                {
                    "scenario": r.scenario,
                    "policy": r.policy,
                    "sample": r.sample,
                    "valid": r.valid,
                    "verdicts": r.verdicts,
                    "delivered": {
                        o: (t.isoformat() if t else None) for o, t in r.delivered.items()
                    },
                    "credits": r.credits,
                    "switches": r.switches,
                    "unwarranted": r.unwarranted,
                    "alert_to_switch_minutes": (
                        None
                        if r.alert_to_switch is None
                        else r.alert_to_switch.total_seconds() / 60
                    ),
                    "resumed_from_checkpoint": r.resumed_from_checkpoint,
                    "spent_after_worthless": r.spent_after_worthless,
                }
                for r in found
            ]
            for level, found in levels.items()
        }
        for model, levels in results.items()
    }


__all__ = ["TRUTH", "HeldOutLive", "ops_tools", "render", "runs"]
