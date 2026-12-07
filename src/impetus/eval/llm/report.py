"""Runs the LLM evaluation and renders its report.

Every model reply goes through a cassette per model. Replaying (the default)
needs the replies on file and makes no live calls; recording (``--record``)
makes the live calls that are missing and saves them. The report lists each
model's results level by level, with means and spreads over the samples, and
the raw runs are written alongside as JSON.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impetus.core.protocols import Embedder, ModelClient
from impetus.eval.llm.cassette import (
    Cassette,
    LiveLimit,
    Mode,
    RecordedEmbedder,
    RecordedModel,
    Tally,
)
from impetus.eval.llm.interpretation import SETUPS, InterpretationSuite
from impetus.eval.llm.planner import AGENT_MEASURES, agent_row
from impetus.eval.llm.planner_runs import PlannerSuite
from impetus.eval.llm.stats import Spread, spread
from impetus.eval.llm.world import WorldSuite
from impetus.runtime.providers import build_embedder, build_model


@dataclass(frozen=True, slots=True)
class ModelName:
    provider: str
    model: str

    @classmethod
    def parse(cls, text: str) -> "ModelName":
        provider, sep, model = text.partition("/")
        if not sep or not provider or not model:
            raise ValueError(f"expected PROVIDER/MODEL, got {text!r}")
        return cls(provider, model)

    @property
    def slug(self) -> str:
        return f"{self.provider}__{self.model}".replace("/", "_").replace(":", "_")

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


@dataclass
class Models:
    """Recorded clients over one cassette per model."""

    folder: Path
    mode: Mode
    cassettes: dict[str, Cassette] = field(default_factory=dict)
    tallies: dict[str, list[Tally]] = field(default_factory=dict)
    limits: dict[str, LiveLimit] = field(default_factory=dict)
    """Tokens live calls to each model (by ``PROVIDER/MODEL``) may use in all."""
    _live: dict[str, ModelClient] = field(default_factory=dict)

    def _cassette(self, name: str) -> Cassette:
        if name not in self.cassettes:
            self.cassettes[name] = Cassette.open(self.folder / f"{name}.json")
        return self.cassettes[name]

    def model(self, name: ModelName, sample: int) -> RecordedModel:
        live = None
        if self.mode is Mode.RECORD:
            if name.slug not in self._live:
                self._live[name.slug] = build_model(
                    {"provider": name.provider, "model": name.model}
                )
            live = self._live[name.slug]
        recorded = RecordedModel(
            self._cassette(name.slug),
            provider=name.provider,
            model=name.model,
            live=live,
            mode=self.mode,
            sample=sample,
            limit=self.limits.get(str(name)),
        )
        self.tallies.setdefault(str(name), []).append(recorded.tally)
        return recorded

    def embedder(self, name: ModelName) -> RecordedEmbedder:
        live: Embedder | None = None
        if self.mode is Mode.RECORD:
            live = build_embedder({"provider": name.provider, "model": name.model})
        recorded = RecordedEmbedder(
            self._cassette(f"embeddings__{name.slug}"), model=name.model, live=live, mode=self.mode
        )
        self.tallies.setdefault(f"{name} (embeddings)", []).append(recorded.tally)
        return recorded

    def save(self) -> None:
        for cassette in self.cassettes.values():
            cassette.save()

    def prune(self) -> int:
        """After a complete recording, drop replies nothing asked for."""
        dropped = sum(c.prune() for c in self.cassettes.values())
        self.save()
        return dropped

    def misses(self) -> int:
        return sum(t.misses for tallies in self.tallies.values() for t in tallies)

    def usage(self) -> dict[str, dict[str, float]]:
        out: dict[str, dict[str, float]] = {}
        for name, tallies in self.tallies.items():
            out[name] = {
                "calls": float(sum(t.calls for t in tallies)),
                "live calls": float(sum(t.live_calls for t in tallies)),
                "model tokens": float(sum(t.usage["model_tokens"] for t in tallies)),
            }
        return out


@dataclass
class Results:
    model: ModelName
    interpretation: InterpretationSuite | None = None
    world: WorldSuite | None = None
    planner: PlannerSuite | None = None


def evaluate(
    models: Sequence[ModelName],
    *,
    judge: ModelName,
    embedder: ModelName | None,
    store: Models,
    samples: int,
    levels: Sequence[int] = (1, 2, 3),
    scoped: bool = False,
    define_success: bool = False,
    world_checked: bool = False,
) -> list[Results]:
    """Every requested level for every model; ``scoped`` runs Level 3 on the
    scoped host (``docs/main-eval-scoped.md``), and ``define_success`` with
    "succeeded" defined in its prompt (``docs/define-success.md``);
    ``world_checked`` re-asks a Level 2 world that contradicts its facts
    (``docs/world-checked.md``)."""
    results = []
    for name in models:
        result = Results(name)

        def model(sample: int, name: ModelName = name) -> RecordedModel:
            return store.model(name, sample)

        if 1 in levels:
            result.interpretation = InterpretationSuite(
                model_for=lambda case, setup, sample: model(sample),
                embedder_for=lambda case: None if embedder is None else store.embedder(embedder),
                samples=samples,
                setups=[s for s in SETUPS if embedder is not None or "similarity" not in s.layers],
            )
            result.interpretation.run()
        if 2 in levels:
            result.world = WorldSuite(
                model_for=lambda world, sample: model(sample),
                samples=samples,
                reask=world_checked,
            )
            result.world.run()
        if 3 in levels:
            result.planner = PlannerSuite(
                model_for=lambda planned, system, sample: model(sample),
                judge_for=lambda sample: store.model(judge, sample),
                samples=samples,
                scoped=scoped,
                define_success=define_success,
            )
            result.planner.run()
        results.append(result)
        store.save()
    return results


# --------------------------------------------------------------------- render


def _s(value: Spread) -> str:
    return str(value)


def render(
    results: Sequence[Results],
    usage: dict[str, dict[str, float]],
    samples: int,
    *,
    scoped: bool = False,
    define_success: bool = False,
    world_checked: bool = False,
) -> str:
    if scoped:
        return _render_scoped(results, usage, samples, define_success=define_success)
    if world_checked:
        return _render_world_checked(results, usage, samples)
    lines = [
        "# LLM-based evaluation",
        "",
        "Generated by `impetus eval --llm`. Real model replies, recorded once and replayed,",
        "take the place of the simulation's scripts at three depths. Each figure is the mean",
        f"± standard deviation over {samples} sample(s); see `docs/evaluation-method.md` for",
        "the simulated suite these levels build on.",
        "",
        "1. **Interpreter**: free-text messages must be read into the facts the motives act",
        "   on. Scored by extraction precision and recall against gold labels, and by",
        "   whether the run ends exactly like a twin given the gold facts as data.",
        "2. **World**: the model decides each job's result from a hidden description of",
        "   the world; durations and costs stay scripted. Both systems face the same world",
        "   in each sample.",
        "3. **Planner**: an LLM agent does the work with sandboxed tools, either on a task",
        "   queue or with impetus choosing what it works on. Success is the domain's checks,",
        "   or a judge model where the checks cannot decide.",
    ]
    for r in results:
        lines += ["", f"## {r.model}"]
        if r.interpretation is not None:
            lines += ["", "### Level 1: interpreter", ""]
            lines += [
                "| Setup | Variant | Precision | Recall | Decision agreement | Model calls"
                " | Tokens |",
                "|---|---|---|---|---|---|---|",
            ]
            groups: dict[tuple[str, str], list[Any]] = {}
            for c in r.interpretation.results:
                groups.setdefault((c.setup, c.case.variant), []).append(c)
            for (setup, variant), cs in sorted(groups.items()):
                lines.append(
                    f"| {setup} | {variant} | {_s(spread([c.extraction.precision for c in cs]))}"
                    f" | {_s(spread([c.extraction.recall for c in cs]))}"
                    f" | {_s(spread([float(c.agrees) for c in cs]))}"
                    f" | {_s(spread([float(c.model_calls) for c in cs]))}"
                    f" | {_s(spread([c.model_tokens for c in cs]))} |"
                )
        for title, suite, columns in (
            (
                "Level 2: world",
                r.world,
                (
                    "valid",
                    "unnecessary",
                    "duplicates",
                    "over budget",
                    "hours to deliver",
                    "malformed",
                    "contradictions",
                ),
            ),
            (
                "Level 3: planner",
                r.planner,
                (
                    "success",
                    "tool calls",
                    "extra tool calls",
                    "duplicates",
                    "over budget",
                    "hours to deliver",
                    "model tokens",
                ),
            ),
        ):
            if suite is None:
                continue
            lines += ["", f"### {title}", ""]
            header = " | ".join(c.capitalize() for c in columns)
            lines += [f"| Scenario | System | {header} |"]
            lines += ["|" + "---|" * (len(columns) + 2)]
            for (scenario, system), measures in suite.summary().items():
                cells = " | ".join(_s(measures[c]) for c in columns)
                lines.append(f"| {scenario} | {system} | {cells} |")
    lines += ["", "## Model use", ""]
    lines += ["| Model | Calls | Live calls | Model tokens |", "|---|---|---|---|"]
    for name, u in usage.items():
        lines.append(
            f"| {name} | {u['calls']:.0f} | {u['live calls']:.0f} | {u['model tokens']:.0f} |"
        )
    lines += [
        "",
        "## Limits",
        "",
        "- Replies are recorded once per sample; replaying them shows those samples, not",
        "  the model's full range. Record more samples for tighter spreads.",
        "- The world (level 2) and the tools (level 3) are simulated from short",
        "  descriptions of what is true; real tools are messier.",
        "- The judge is a model too, and is only asked where the domain's checks cannot",
        "  decide (a partial delivery, say).",
        "- The baseline queue is the same reconstruction as in the simulated suite.",
        "- The agent host keeps each task within its allowance (a tool call that would",
        "  exceed it is refused) and accepts an action after a sentence or before a stray",
        '  tag, or missing only its opening `{"`, as some providers return reasoning',
        "  models' answers. Both systems get exactly the same host.",
        "",
    ]
    return "\n".join(lines)


PLANNER_COLUMNS = (
    "success",
    "tool calls",
    "extra tool calls",
    "duplicates",
    "over budget",
    "hours to deliver",
    "model tokens",
)


def _render_scoped(
    results: Sequence[Results],
    usage: dict[str, dict[str, float]],
    samples: int,
    *,
    define_success: bool = False,
) -> str:
    """Level 3 on the scoped host: the planner table as in the main report, the
    runs succeeded per scenario, and how the agent did its tasks."""
    if define_success:
        intro = [
            '# LLM-based evaluation: Level 3 with "succeeded" defined',
            "",
            "Generated by `impetus eval --llm --host scoped-defined --levels 3`. As",
            '`docs/llm-evaluation-scoped.md`, but the host\'s prompt also says what "succeeded"',
            "means: that the agent did the task, even if what it found is a problem",
            "(`docs/define-success.md`). Both systems get exactly the same host. Each figure is",
            f"the mean ± standard deviation over {samples} sample(s).",
        ]
    else:
        intro = [
            "# LLM-based evaluation: Level 3 on the scoped host",
            "",
            "Generated by `impetus eval --llm --host scoped --levels 3`. As Level 3 of",
            "`docs/llm-evaluation.md`, but each task is offered only the tools serving its",
            "capability, and an unreadable reply is answered with a request for one JSON action",
            "instead of failing the task (`docs/main-eval-scoped.md`). Both systems get exactly",
            f"the same host. Each figure is the mean ± standard deviation over {samples}"
            " sample(s).",
        ]
    lines = intro
    for r in results:
        if r.planner is None:
            continue
        lines += ["", f"## {r.model}", "", "| Runs succeeded | impetus | task queue |"]
        lines += ["|---|---|---|"]
        totals: dict[str, list[int]] = {}
        by_scenario: dict[str, dict[str, list[bool]]] = {}
        for run in r.planner.runs:
            by_scenario.setdefault(run.scenario, {}).setdefault(run.system, []).append(
                run.success.success
            )
        for scenario, systems in by_scenario.items():
            cells = []
            for system in ("impetus", "task queue"):
                done = systems.get(system, [])
                totals.setdefault(system, [0, 0])
                totals[system][0] += sum(done)
                totals[system][1] += len(done)
                cells.append(f"{sum(done)} of {len(done)}")
            lines.append(f"| {scenario} | " + " | ".join(cells) + " |")
        lines.append(
            "| **All** | "
            + " | ".join(f"**{t[0]} of {t[1]}**" for t in (totals["impetus"], totals["task queue"]))
            + " |"
        )
        header = " | ".join(c.capitalize() for c in PLANNER_COLUMNS)
        lines += ["", f"| Scenario | System | {header} |"]
        lines += ["|" + "---|" * (len(PLANNER_COLUMNS) + 2)]
        for (scenario, system), measures in r.planner.summary().items():
            row = " | ".join(_s(measures[c]) for c in PLANNER_COLUMNS)
            lines.append(f"| {scenario} | {system} | {row} |")
        lines += [
            "",
            "| Agent, per system | " + " | ".join(m.capitalize() for m in AGENT_MEASURES) + " |",
            "|---|" + "---|" * len(AGENT_MEASURES),
        ]
        for system, counts in r.planner.agent.items():
            lines.append(f"| {system} | {agent_row(counts)} |")
    lines += ["", "## Model use", ""]
    lines += ["| Model | Calls | Live calls | Model tokens |", "|---|---|---|---|"]
    for name, u in usage.items():
        lines.append(
            f"| {name} | {u['calls']:.0f} | {u['live calls']:.0f} | {u['model tokens']:.0f} |"
        )
    return "\n".join(lines) + "\n"


WORLD_CHECKED_COLUMNS = (
    "valid",
    "calls",
    "unnecessary",
    "duplicates",
    "over budget",
    "hours to deliver",
    "malformed",
    "contradictions",
    "re-asks",
)


def _render_world_checked(
    results: Sequence[Results], usage: dict[str, dict[str, float]], samples: int
) -> str:
    """Level 2 with a world that is re-asked when it contradicts its facts: the
    measures per scenario and system, and how each run delivered."""
    lines = [
        "# LLM-based evaluation: Level 2 with the world re-asked",
        "",
        "Generated by `impetus eval --llm --world checked --levels 2`. As Level 2 of",
        "`docs/llm-evaluation.md`, but a world reply that contradicts a fact that can be",
        "checked is sent back, naming the contradiction, at most twice",
        "(`docs/world-checked.md`). Both systems face the same world. Each figure is the",
        f"mean ± standard deviation over {samples} sample(s).",
    ]
    for r in results:
        if r.world is None:
            continue
        header = " | ".join(c.capitalize() for c in WORLD_CHECKED_COLUMNS)
        lines += ["", f"## {r.model}", "", f"| Scenario | System | {header} |"]
        lines += ["|" + "---|" * (len(WORLD_CHECKED_COLUMNS) + 2)]
        for (scenario, system), measures in r.world.summary().items():
            row = " | ".join(_s(measures[c]) for c in WORLD_CHECKED_COLUMNS)
            lines.append(f"| {scenario} | {system} | {row} |")
        lines += ["", "| Deliveries | impetus | task queue |", "|---|---|---|"]
        deliveries: dict[str, dict[str, list[str]]] = {}
        for w in r.world.runs:
            deliveries.setdefault(w.scenario, {}).setdefault(w.system, []).append(
                w.metrics.delivery
            )
        for scenario, systems in deliveries.items():
            cells = []
            for system in ("impetus", "task queue"):
                made = systems.get(system, [])
                cells.append(
                    ", ".join(f"{made.count(d)} {d}" for d in sorted(set(made), key=made.index))
                )
            lines.append(f"| {scenario} | " + " | ".join(cells) + " |")
    lines += ["", "## Model use", ""]
    lines += ["| Model | Calls | Live calls | Model tokens |", "|---|---|---|---|"]
    for name, u in usage.items():
        lines.append(
            f"| {name} | {u['calls']:.0f} | {u['live calls']:.0f} | {u['model tokens']:.0f} |"
        )
    return "\n".join(lines) + "\n"


def raw(results: Sequence[Results], *, world_checked: bool = False) -> dict[str, Any]:
    """Every run, for anyone who wants to recompute the tables."""
    out: dict[str, Any] = {}
    for r in results:
        entry: dict[str, Any] = {}
        if r.interpretation is not None:
            entry["interpretation"] = [
                {
                    "case": c.case.name,
                    "variant": c.case.variant,
                    "setup": c.setup,
                    "sample": c.sample,
                    "precision": c.extraction.precision,
                    "recall": c.extraction.recall,
                    "agrees": c.agrees,
                    "model_calls": c.model_calls,
                    "model_tokens": c.model_tokens,
                }
                for c in r.interpretation.results
            ]
        if r.world is not None:
            entry["world"] = [
                {
                    "scenario": w.scenario,
                    "system": w.system,
                    "sample": w.sample,
                    "delivery": w.metrics.delivery,
                    "valid": w.metrics.valid,
                    "calls": w.metrics.calls,
                    "unnecessary": w.metrics.unnecessary,
                    "duplicates": w.metrics.duplicates_after_restart,
                    "over_budget": w.metrics.over_budget,
                    "hours": w.metrics.makespan.total_seconds() / 3600,
                    "malformed": w.malformed,
                    "contradictions": list(w.contradictions),
                    **({"reasks": w.reasks} if world_checked else {}),
                }
                for w in r.world.runs
            ]
        if r.planner is not None:
            entry["planner"] = [
                {
                    "scenario": p.scenario,
                    "system": p.system,
                    "sample": p.sample,
                    "delivery": p.metrics.delivery,
                    "success": p.success.success,
                    "judged_by": p.success.by,
                    "reason": p.success.reason,
                    "tool_calls": p.tool_calls,
                    "extra_tool_calls": p.extra_tool_calls,
                    "malformed": p.malformed,
                    "model_tokens": p.model_tokens,
                    "over_budget": p.metrics.over_budget,
                    "duplicates": p.metrics.duplicates_after_restart,
                    "hours": p.metrics.makespan.total_seconds() / 3600,
                }
                for p in r.planner.runs
            ]
        out[str(r.model)] = entry
    return out


def write(
    results: Sequence[Results],
    usage: dict[str, dict[str, float]],
    samples: int,
    output: Path,
    *,
    scoped: bool = False,
    define_success: bool = False,
    world_checked: bool = False,
) -> Path:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        render(
            results,
            usage,
            samples,
            scoped=scoped,
            define_success=define_success,
            world_checked=world_checked,
        )
    )
    runs = output.with_name(output.stem + "-runs.json")
    runs.write_text(
        json.dumps(raw(results, world_checked=world_checked), indent=1, sort_keys=True) + "\n"
    )
    return runs
