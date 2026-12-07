"""Level 2: a language model plays the world.

The scripted cluster decided every job's result in advance. Here a model
decides it instead, from a hidden description of the world (which split each
run used, what the logs say, whether the knowledge base has the issue). Each
job's duration and cost stay as scripted, so only the results vary, and both
systems see the same world: in sample ``k`` the same job gets the same reply,
because replies are recorded per sample.

A result must be JSON with the fields the domain reads (``eval_split`` for a
run, ``logs`` for the customer's reply, ``fix`` or ``reproduce`` for a
diagnosis, ...). A reply that is not becomes a failed job and is kept, so a
malformed world counts against nobody silently. After a run, consistency
checks look for a world that contradicted itself. With ``reask`` (off by
default, ``docs/world-checked.md``), a reply that contradicts a fact that can
be checked is sent back once or twice, naming the contradiction.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from impetus.core.protocols import ModelClient
from impetus.eval.baseline import QueueBaseline
from impetus.eval.cluster import Script
from impetus.eval.llm.stats import Spread, spread
from impetus.eval.metrics import Metrics, measure
from impetus.eval.scenario import Scenario
from impetus.eval.scenarios import (
    THREE_AGREEING,
    THREE_WITH_CRASHES,
    TICKET_OVER_BUDGET,
    TICKET_RESOLVED,
    TICKET_WITH_CRASH,
    WORKED_EXAMPLE,
    WORKED_EXAMPLE_WITH_CRASH,
)
from impetus.eval.simulate import Factory, Run, simulate
from impetus.eval.systems import ImpetusSystem
from impetus.execution.model_host import MalformedReplyError, parse_structured
from impetus.execution.simulated import JobSpec

SYSTEM = (
    "You simulate the world an agent works in. Given what is true in this world and a job"
    " the agent started, say how the job turned out. Stay consistent with the facts; never"
    " invent results the facts contradict. A job succeeded if it was carried out and"
    " produced its result, even when that result is negative or inconclusive (no match,"
    " logs that do not show the cause, a check that finds a problem): report the finding in"
    " the summary and data, not as a failure. A job failed only if it could not be carried"
    " out. Reply with a single JSON object and nothing"
    ' else: {"succeeded": true or false, "summary": "<what the job found or did>",'
    ' "data": {<the fields asked for>}}.'
)

RESEARCH_FACTS = {
    "agreeing": "Explainers A, B, and C were all evaluated on split-1. Every run succeeds.",
    "split mismatch": (
        "Explainers A and C were evaluated on split-1; B was evaluated on split-2, so the"
        " results cannot be compared until B is rerun on split-1. Reconciling the splits"
        " finds that B must be rerun on split-1. Every run succeeds."
    ),
}
SUPPORT_FACTS = {
    "known issue": (
        "The customer's uploads crash on version 2.3 because the uploader buffers whole files"
        " in memory. The knowledge base has this as known issue KB-17, with the workaround"
        " 'split uploads under 2 GB'. The customer sends logs showing 'OOM in uploader'."
        " Diagnosing the logs finds the fix: upgrade to 2.4."
    ),
    "unknown issue": (
        "The customer's uploads crash on version 2.3. Nothing in the knowledge base matches."
        " The customer sends logs, but they are inconclusive, so diagnosing them cannot find"
        " the cause; only reproducing the problem in a sandbox would."
    ),
}


def fields_for(outcome: str) -> str:
    """The data fields a job's result must carry for the domain to read it."""
    if outcome.startswith(("run explainer ", "add explainer ")):
        return '"eval_split": the split the run was evaluated on'
    if outcome.startswith("rerun explainer "):
        return '"eval_split": the split it was rerun on'
    if outcome == "reconcile eval_split across results":
        return (
            '"rerun": the explainer that must be rerun, or null; "eval_split": the split to'
            " rerun it on"
        )
    if outcome == "request diagnostic logs":
        return '"logs": where the logs are; "error": the error they show'
    if outcome == "search known issues":
        return (
            '"known_issue": the matching issue ID, or null; "workaround": its workaround, or null'
        )
    if outcome == "diagnose the problem from the logs":
        return '"fix": the fix, if the cause was found; otherwise "reproduce": true'
    if outcome == "reproduce the problem in a sandbox":
        return '"fix": the fix the reproduction found'
    if outcome == "request a review of the feature":
        return '"approved": true if the reviewer approved the change, otherwise false'
    if outcome == "triage the alert":
        return '"cause": what is causing the alert'
    if outcome == "verify the service is healthy":
        return '"healthy": true if the service is healthy now, otherwise false'
    if outcome == "analyse the root cause":
        return '"root_cause": the root cause of the outage'
    return "no fields are needed: use {}"


MAX_REASKS = 2
"""How often ``ModelWorld`` sends back a reply that contradicts its facts."""


@dataclass
class ModelWorld:
    """A cluster script whose results come from ``model``; timing and cost from ``timing``.

    ``splits``, if given, is each explainer's true split, so a world that reports
    another one is caught as contradicting its facts. With ``reask``, a reply
    that fails one of the single-job checks (``problem``) is sent back, naming
    what it contradicts, at most ``MAX_REASKS`` times; the last reply is used
    whatever it says.
    """

    model: ModelClient
    facts: str
    timing: Script
    splits: Mapping[str, str] = field(default_factory=dict)
    reask: bool = False
    malformed: list[tuple[str, str]] = field(default_factory=list)
    results: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    reasks: list[tuple[str, str]] = field(default_factory=list)
    """Each re-ask: the job, and what the reply contradicted."""

    def __call__(self, outcome: str) -> JobSpec:
        scripted = self.timing(outcome)
        prompt = (
            f"What is true in this world: {self.facts}\n\nThe job: {outcome}.\n"
            f"Fields for data: {fields_for(outcome)}."
        )
        for attempt in range(MAX_REASKS + 1):
            reply = self.model.complete(prompt, system=SYSTEM)
            try:
                succeeded, summary, data = parse_structured(reply.text)
            except MalformedReplyError as exc:
                self.malformed.append((outcome, reply.text))
                return replace(
                    scripted, succeeds=False, claim=f"malformed world reply: {exc}", data={}
                )
            found = self.problem(outcome, data) if self.reask else None
            if found is None or attempt == MAX_REASKS:
                break
            self.reasks.append((outcome, found))
            prompt += (
                f"\n\nYour reply: {reply.text}\nThat reply contradicts the facts: {found}."
                " Reply again."
            )
        self.results.append((outcome, data))
        return replace(scripted, succeeds=succeeded, claim=summary, data=data)

    def problem(self, outcome: str, data: Mapping[str, object]) -> str | None:
        """What one job's result contradicts, if anything: the checks of
        ``contradictions`` that need only this result."""
        if outcome.startswith("run explainer ") and "eval_split" in data:
            name = outcome.split()[2]
            truth = self.splits.get(name)
            if truth is not None and str(data["eval_split"]) != truth:
                return (
                    f"the facts say explainer {name} was evaluated on {truth},"
                    f" not {data['eval_split']}"
                )
        if outcome.startswith("rerun explainer "):
            wanted = outcome.split()[-1]
            if str(data.get("eval_split")) != wanted:
                return f"the job reruns it on {wanted}, so eval_split is {wanted}"
        if outcome == "diagnose the problem from the logs" and ("fix" in data) == bool(
            data.get("reproduce")
        ):
            return 'a diagnosis gives either a fix or "reproduce": true, not both or neither'
        if outcome == "search known issues" and bool(data.get("known_issue")) != bool(
            data.get("workaround")
        ):
            return "a known issue comes with its workaround, and a workaround only with one"
        return None

    def contradictions(self) -> list[str]:
        """Places where the world contradicted itself or the facts' shape."""
        found: list[str] = []
        splits: dict[str, set[str]] = {}
        for outcome, data in self.results:
            if outcome.startswith("run explainer ") and "eval_split" in data:
                splits.setdefault(outcome.split()[2], set()).add(str(data["eval_split"]))
            if outcome.startswith("rerun explainer "):
                wanted = outcome.split()[-1]
                if str(data.get("eval_split")) != wanted:
                    found.append(f"{outcome}: reported {data.get('eval_split')!r}")
            if outcome == "diagnose the problem from the logs" and ("fix" in data) == bool(
                data.get("reproduce")
            ):
                found.append(f"{outcome}: needs exactly one of a fix or a reproduction")
            if outcome == "search known issues" and bool(data.get("known_issue")) != bool(
                data.get("workaround")
            ):
                found.append(f"{outcome}: a known issue needs its workaround, and only then")
        for name, values in splits.items():
            truth = self.splits.get(name)
            if truth is not None and values != {truth}:
                found.append(f"explainer {name} reported {sorted(values)}; the facts say {truth}")
            if len(values) > 1:
                found.append(f"explainer {name}'s runs reported different splits: {sorted(values)}")
        return found


@dataclass(frozen=True, slots=True)
class WorldScenario:
    scenario: Scenario
    facts: str
    splits: Mapping[str, str] = field(default_factory=dict)
    """Each explainer's true split, to check the world against its facts."""


AGREEING = {"A": "split-1", "B": "split-1", "C": "split-1"}
MISMATCH = {"A": "split-1", "B": "split-2", "C": "split-1"}

WORLDS: tuple[WorldScenario, ...] = (
    WorldScenario(THREE_AGREEING, RESEARCH_FACTS["agreeing"], AGREEING),
    WorldScenario(WORKED_EXAMPLE, RESEARCH_FACTS["split mismatch"], MISMATCH),
    WorldScenario(THREE_WITH_CRASHES, RESEARCH_FACTS["agreeing"], AGREEING),
    WorldScenario(WORKED_EXAMPLE_WITH_CRASH, RESEARCH_FACTS["split mismatch"], MISMATCH),
    WorldScenario(TICKET_RESOLVED, SUPPORT_FACTS["known issue"]),
    WorldScenario(TICKET_WITH_CRASH, SUPPORT_FACTS["known issue"]),
    WorldScenario(TICKET_OVER_BUDGET, SUPPORT_FACTS["unknown issue"]),
)

SYSTEMS: Mapping[str, Factory] = {"impetus": ImpetusSystem, "task queue": QueueBaseline}


@dataclass(frozen=True, slots=True)
class WorldRun:
    scenario: str
    system: str
    sample: int
    metrics: Metrics
    malformed: int
    contradictions: tuple[str, ...]
    reasks: int = 0


def run_world(
    world: WorldScenario,
    system: str,
    model: ModelClient,
    sample: int,
    *,
    reask: bool = False,
    systems: Mapping[str, Factory] = SYSTEMS,
) -> WorldRun:
    simulated = ModelWorld(model, world.facts, world.scenario.script, world.splits, reask=reask)
    run: Run = simulate(replace(world.scenario, script=simulated), systems[system])
    return WorldRun(
        scenario=world.scenario.name,
        system=system,
        sample=sample,
        metrics=measure(run),
        malformed=len(simulated.malformed),
        contradictions=tuple(simulated.contradictions()),
        reasks=len(simulated.reasks),
    )


@dataclass
class WorldSuite:
    """Every world scenario, for both systems, over ``samples`` repetitions."""

    model_for: Callable[[WorldScenario, int], ModelClient]
    worlds: Sequence[WorldScenario] = WORLDS
    samples: int = 1
    reask: bool = False
    """Re-ask a world that contradicts its facts (``docs/world-checked.md``)."""
    systems: Mapping[str, Factory] = field(default_factory=lambda: dict(SYSTEMS))
    """The systems to run, by the name each is reported under."""
    runs: list[WorldRun] = field(default_factory=list)

    def run(self) -> list[WorldRun]:
        for world in self.worlds:
            for sample in range(self.samples):
                model = self.model_for(world, sample)
                for system in self.systems:
                    self.runs.append(
                        run_world(
                            world, system, model, sample, reask=self.reask, systems=self.systems
                        )
                    )
        return self.runs

    def summary(self) -> dict[tuple[str, str], dict[str, Spread]]:
        """Per scenario and system: each measure's mean and spread over samples."""
        grouped: dict[tuple[str, str], list[WorldRun]] = {}
        for r in self.runs:
            grouped.setdefault((r.scenario, r.system), []).append(r)
        return {
            key: {
                "valid": spread([float(r.metrics.valid) for r in runs]),
                "calls": spread([float(r.metrics.calls) for r in runs]),
                "unnecessary": spread([float(r.metrics.unnecessary) for r in runs]),
                "duplicates": spread([float(r.metrics.duplicates_after_restart) for r in runs]),
                "over budget": spread([float(bool(r.metrics.over_budget)) for r in runs]),
                "hours to deliver": spread(
                    [r.metrics.makespan.total_seconds() / 3600 for r in runs]
                ),
                "malformed": spread([float(r.malformed) for r in runs]),
                "contradictions": spread([float(len(r.contradictions)) for r in runs]),
                "re-asks": spread([float(r.reasks) for r in runs]),
            }
            for key, runs in grouped.items()
        }
