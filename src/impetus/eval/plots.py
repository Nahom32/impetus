"""Figures for the paper, drawn from results already on file.

Nothing here makes a model call. The simulated suite is deterministic, so it is
run again in process; the LLM-based levels are read from the runs file that
``impetus eval --llm`` writes (``docs/llm-evaluation-runs.json``), which replays
from recorded replies. The same command therefore always draws the same figures.

Each figure is a vector PDF sized for a two-column paper. Impetus and the task
queue keep the same two colours in every figure; models are told apart by
panel, except in the interpretation figure, where the models are the series.
Every bar carries its value, so no reading depends on colour alone.

Requires matplotlib (``pip install 'impetus[plots]'``).
"""

import importlib
import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from statistics import mean, stdev
from typing import Any

from impetus.eval.metrics import Metrics
from impetus.eval.scenario import Scenario

IMPETUS, QUEUE = "impetus", "task queue"
SYSTEM_COLORS = {IMPETUS: "#257de0", QUEUE: "#f47230"}
"""Categorical slots 1 and 2: blue for impetus, orange for the queue."""
MODEL_COLORS = ("#00b894", "#6a4ce2")
"""Aqua and violet, for the two models in the interpretation figure."""
TEXT, MUTED, GRID = "#191919", "#666666", "#e3e3e3"

SHORT = {
    "ticket resolved, crash while waiting for logs": "ticket resolved, crash",
    "ticket needing a reproduction": "ticket, reproduction",
}
MODEL_NAMES = {
    "asicloud/minimax/minimax-m3": "MiniMax M3",
    "gemini/gemini-3.8-flash": "Gemini 3.8 Flash",
}
VARIANTS = ("original", "paraphrase", "noisy", "misleading")
FULL_WIDTH, COLUMN_WIDTH = 7.0, 3.4
"""Inches: a two-column paper's text width and column width."""

type Runs = Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]]


def _pyplot_free_figure(width: float, height: float) -> Any:
    """A matplotlib ``Figure`` that needs no display or pyplot state."""
    try:
        figure = importlib.import_module("matplotlib.figure")
    except ImportError:
        raise RuntimeError(
            "drawing figures needs matplotlib: pip install 'impetus[plots]'"
        ) from None
    return figure.Figure(figsize=(width, height), layout="constrained")


def _top_down(ax: Any) -> None:
    """List categories from the top; shared axes are inverted only once."""
    if not ax.yaxis_inverted():
        ax.invert_yaxis()


def _style(ax: Any, *, x_grid: bool = True) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(MUTED)
        ax.spines[side].set_linewidth(0.6)
    ax.tick_params(colors=MUTED, labelcolor=TEXT, labelsize=7, length=2, width=0.6)
    ax.set_axisbelow(True)
    if x_grid:
        ax.xaxis.grid(True, color=GRID, linewidth=0.6)
    ax.yaxis.grid(False)


def _title(ax: Any, text: str) -> None:
    ax.set_title(text, fontsize=8, color=TEXT, loc="left", fontweight="bold")


def _label(ax: Any, text: str) -> None:
    ax.set_xlabel(text, fontsize=7, color=MUTED)


def _legend(fig: Any, labels: Sequence[str], colors: Sequence[str]) -> None:
    patches_module = importlib.import_module("matplotlib.patches")
    handles = [
        patches_module.Patch(color=c, label=label) for label, c in zip(labels, colors, strict=True)
    ]
    fig.legend(
        handles=handles,
        loc="outside upper center",
        ncols=len(handles),
        frameon=False,
        fontsize=7,
        labelcolor=TEXT,
    )


def _paired_bars(
    ax: Any,
    categories: Sequence[str],
    values: Mapping[str, Sequence[float]],
    colors: Mapping[str, str],
    fmt: Callable[[float], str],
    labels: Mapping[str, Sequence[str]] | None = None,
) -> None:
    """Horizontal bars, one group per category, top to bottom, each labelled
    (with ``labels`` where given, otherwise its value through ``fmt``)."""
    series = list(values)
    height = 0.8 / len(series)
    for i, name in enumerate(series):
        ys = [k + (i - (len(series) - 1) / 2) * height for k in range(len(categories))]
        bars = ax.barh(ys, values[name], height=height * 0.88, color=colors[name], linewidth=0)
        texts = labels[name] if labels is not None else [fmt(v) for v in values[name]]
        for bar, text in zip(bars, texts, strict=True):
            ax.annotate(
                text,
                (bar.get_width(), bar.get_y() + bar.get_height() / 2),
                xytext=(2, 0),
                textcoords="offset points",
                va="center",
                fontsize=6,
                color=TEXT,
            )
    ax.set_yticks(range(len(categories)), [SHORT.get(c, c) for c in categories])
    _top_down(ax)


# ---------------------------------------------------------------- simulation


def simulation_figure(results: Sequence[tuple[Scenario, Sequence[Metrics]]], path: Path) -> Path:
    """Budget used and unnecessary jobs per scenario, for both systems."""
    names = [scenario.name for scenario, _ in results]
    share: dict[str, list[float]] = {IMPETUS: [], QUEUE: []}
    waste: dict[str, list[float]] = {IMPETUS: [], QUEUE: []}
    for scenario, metrics in results:
        budget: Mapping[str, float] = scenario.config["objectives"][0]["budget"]
        resource, limit = next(iter(budget.items()))
        for m in metrics:
            share[m.system].append(100 * m.used.get(resource, 0.0) / limit)
            waste[m.system].append(float(m.unnecessary))
    fig = _pyplot_free_figure(FULL_WIDTH, 2.6)
    used_ax, waste_ax = fig.subplots(1, 2, sharey=True)
    _paired_bars(used_ax, names, share, SYSTEM_COLORS, lambda v: f"{v:.0f}%")
    used_ax.axvline(100, color=TEXT, linewidth=0.8, linestyle="--")
    used_ax.annotate(
        "budget", (100, -0.75), xytext=(3, 0), textcoords="offset points", fontsize=6, color=TEXT
    )
    used_ax.set_xlim(0, 260)
    _title(used_ax, "Budget used")
    _label(used_ax, "% of the objective's budget")
    _paired_bars(waste_ax, names, waste, SYSTEM_COLORS, lambda v: f"{v:.0f}")
    waste_ax.set_xlim(0, 3)
    waste_ax.set_xticks([0, 1, 2, 3])
    _title(waste_ax, "Unnecessary jobs")
    _label(waste_ax, "jobs beyond the first run of each needed outcome")
    for ax in (used_ax, waste_ax):
        _style(ax)
    _legend(fig, [IMPETUS, QUEUE], [SYSTEM_COLORS[IMPETUS], SYSTEM_COLORS[QUEUE]])
    return _save(fig, path)


# ---------------------------------------------------------------- level 1


def interpretation_figure(runs: Runs, path: Path, setup: str = "model only") -> Path:
    """Precision, recall, and decision agreement per message variant, per model."""
    models = list(runs)
    measures = (("precision", "Precision"), ("recall", "Recall"), ("agrees", "Decision agreement"))
    fig = _pyplot_free_figure(FULL_WIDTH, 2.2)
    axes = fig.subplots(1, len(measures), sharey=True)
    colors = dict(zip(models, MODEL_COLORS, strict=False))
    for ax, (key, title) in zip(axes, measures, strict=True):
        values = {
            model: [
                mean(
                    float(r[key])
                    for r in runs[model]["interpretation"]
                    if r["setup"] == setup and r["variant"] == variant
                )
                for variant in VARIANTS
            ]
            for model in models
        }
        _paired_bars(ax, VARIANTS, values, colors, lambda v: f"{v:.2f}")
        ax.set_xlim(0, 1.25)
        ax.set_xticks([0, 0.5, 1])
        _title(ax, title)
        _style(ax)
    _legend(fig, [MODEL_NAMES.get(m, m) for m in models], [colors[m] for m in models])
    return _save(fig, path)


# ---------------------------------------------------------------- level 3


def _scenarios(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    seen: list[str] = []
    for row in rows:
        if row["scenario"] not in seen:
            seen.append(row["scenario"])
    return seen


def _per_system(
    rows: Sequence[Mapping[str, Any]],
    scenarios: Sequence[str],
    value: Callable[[Mapping[str, Any]], float],
) -> dict[str, list[list[float]]]:
    return {
        system: [
            [value(r) for r in rows if r["scenario"] == s and r["system"] == system]
            for s in scenarios
        ]
        for system in (IMPETUS, QUEUE)
    }


def planner_success_figure(runs: Runs, path: Path) -> Path:
    """Successful runs out of the samples, per scenario, system, and model."""
    models = list(runs)
    fig = _pyplot_free_figure(FULL_WIDTH, 2.3)
    axes = fig.subplots(1, len(models), sharey=True, squeeze=False)[0]
    for ax, model in zip(axes, models, strict=True):
        rows = runs[model]["planner"]
        scenarios = _scenarios(rows)
        samples = _per_system(rows, scenarios, lambda r: float(bool(r["success"])))
        counts = {system: [sum(s) for s in per] for system, per in samples.items()}
        total = max(len(s) for per in samples.values() for s in per)
        _paired_bars(ax, scenarios, counts, SYSTEM_COLORS, lambda v: f"{v:.0f}")
        ax.set_xlim(0, total + 0.6)
        ax.set_xticks(range(total + 1))
        overall = {system: sum(c) for system, c in counts.items()}
        runs_total = total * len(scenarios)
        _title(
            ax,
            f"{MODEL_NAMES.get(model, model)}: impetus {overall[IMPETUS]:.0f}/{runs_total},"
            f" queue {overall[QUEUE]:.0f}/{runs_total}",
        )
        _label(ax, f"successful runs (of {total})")
        _style(ax)
    _legend(fig, [IMPETUS, QUEUE], [SYSTEM_COLORS[IMPETUS], SYSTEM_COLORS[QUEUE]])
    return _save(fig, path)


def planner_cost_figure(runs: Runs, path: Path) -> Path:
    """Hours to deliver and model tokens per run (mean and spread), per model."""
    models = list(runs)
    measures: tuple[tuple[str, str, Callable[[Mapping[str, Any]], float]], ...] = (
        ("Hours to deliver", "hours", lambda r: float(r["hours"])),
        ("Model tokens per run", "thousands of tokens", lambda r: float(r["model_tokens"]) / 1000),
    )
    fig = _pyplot_free_figure(FULL_WIDTH, 4.2)
    grid = fig.subplots(len(measures), len(models), sharey=True, squeeze=False)
    for row, (title, unit, value) in enumerate(measures):
        top = 0.0
        for col, model in enumerate(models):
            ax = grid[row][col]
            rows = runs[model]["planner"]
            scenarios = _scenarios(rows)
            samples = _per_system(rows, scenarios, value)
            for i, system in enumerate((IMPETUS, QUEUE)):
                means = [mean(s) for s in samples[system]]
                spreads = [stdev(s) if len(s) > 1 else 0.0 for s in samples[system]]
                ys = [k + (i - 0.5) * 0.32 for k in range(len(scenarios))]
                ax.errorbar(
                    means,
                    ys,
                    xerr=spreads,
                    fmt="o",
                    markersize=4,
                    color=SYSTEM_COLORS[system],
                    ecolor=SYSTEM_COLORS[system],
                    elinewidth=0.9,
                    capsize=1.5,
                    markeredgecolor="white",
                    markeredgewidth=0.6,
                )
                top = max(top, *(m + s for m, s in zip(means, spreads, strict=True)))
            ax.set_yticks(range(len(scenarios)), [SHORT.get(s, s) for s in scenarios])
            _top_down(ax)
            _title(ax, f"{title}: {MODEL_NAMES.get(model, model)}")
            _label(ax, unit)
            _style(ax)
        for col in range(len(models)):
            grid[row][col].set_xlim(0, top * 1.08)
    _legend(fig, [IMPETUS, QUEUE], [SYSTEM_COLORS[IMPETUS], SYSTEM_COLORS[QUEUE]])
    return _save(fig, path)


# ---------------------------------------------------------------- all figures


# ------------------------------------------------- goal-selection experiment

POLICY_COLORS = {"impetus": "#257de0", "fifo": "#f47230", "deadline scheduler": "#00b894"}
"""Categorical slots 1 to 3, which hold apart as a set (all pairs)."""
OBJECTIVE_COLORS = {"feature": "#6a4ce2", "incident": "#f2a600", "third": "#00b894"}
POLICY_NAMES = {
    "impetus": "impetus",
    "fifo": "FIFO",
    "deadline scheduler": "deadline scheduler",
    "impetus (strict switching)": "strict switching",
    "strict switching": "strict switching",
    "strict switching with lookahead": "with lookahead",
    "lookahead": "lookahead",
    "as run (less slack)": "less slack (default)",
}
SETTINGS = (
    ("simulation", None, None),
    ("Level 2, MiniMax M3", "asicloud/minimax/minimax-m3", "level 2"),
    ("Level 2, Gemini 3.8 Flash", "gemini/gemini-3.8-flash", "level 2"),
    ("Level 3, Gemini 3.8 Flash", "gemini/gemini-3.8-flash", "level 3"),
    ("Level 3, MiniMax M3", "asicloud/minimax/minimax-m3", "level 3"),
)


def goal_selection_figure(
    simulated: Sequence[Any],
    live: Mapping[str, Mapping[str, Sequence[Mapping[str, Any]]]],
    path: Path,
) -> Path:
    """Valid runs per policy in every setting, and credits per valid run."""
    policies = list(POLICY_COLORS)
    shares: dict[str, list[float]] = {p: [] for p in policies}
    texts: dict[str, list[str]] = {p: [] for p in policies}
    per_valid: dict[str, list[float]] = {p: [] for p in policies}
    per_text: dict[str, list[str]] = {p: [] for p in policies}
    settings = []
    for title, model, level in SETTINGS:
        rows: list[Mapping[str, Any]]
        if model is None or level is None:
            rows = [{"policy": r.policy, "valid": r.valid, "credits": r.credits} for r in simulated]
        elif model in live and level in live[model]:
            rows = list(live[model][level])
        else:
            continue
        settings.append(title)
        for p in policies:
            mine = [r for r in rows if r["policy"] == p]
            valid = sum(bool(r["valid"]) for r in mine)
            shares[p].append(100 * valid / len(mine) if mine else 0.0)
            texts[p].append(f"{valid}/{len(mine)}")
            credits = sum(float(r["credits"]) for r in mine)
            per_valid[p].append(credits / valid if valid else 0.0)
            per_text[p].append(f"{credits / valid:.2f}" if valid else "none valid")
    fig = _pyplot_free_figure(FULL_WIDTH, 2.9)
    valid_ax, cost_ax = fig.subplots(1, 2, sharey=True)
    _paired_bars(valid_ax, settings, shares, POLICY_COLORS, str, labels=texts)
    valid_ax.set_xlim(0, 125)
    valid_ax.set_xticks([0, 25, 50, 75, 100])
    _title(valid_ax, "Valid runs")
    _label(valid_ax, "% of runs with both objectives valid")
    capped = {p: [min(v, 12.0) for v in values] for p, values in per_valid.items()}
    _paired_bars(cost_ax, settings, capped, POLICY_COLORS, str, labels=per_text)
    cost_ax.set_xlim(0, 15)
    _title(cost_ax, "Credits per valid run")
    _label(cost_ax, "credits spent per valid run (bars capped at 12)")
    for ax in (valid_ax, cost_ax):
        _style(ax)
    _legend(fig, [POLICY_NAMES[p] for p in policies], [POLICY_COLORS[p] for p in policies])
    return _save(fig, path)


OPS_OBJECTIVES = {"obj_feature": "feature F", "obj_incident": "incident"}
EDITORIAL_OBJECTIVES = {"obj_report": "report", "obj_second": "brief"}
CASEWORK_OBJECTIVES = {
    "obj_filing": "filing",
    "obj_motion_a": "motion A",
    "obj_motion_b": "motion B",
}


def timeline_figure(
    runs: Mapping[str, Any],
    path: Path,
    marks: Mapping[str, float],
    objectives: Mapping[str, str] = OPS_OBJECTIVES,
) -> Path:
    """What each policy worked on, hour by hour, in one held-out scenario.

    Each policy has two lanes: the agent's own (foreground) work, and the
    external jobs running alongside it. ``marks`` are labelled moments (hours);
    ``objectives`` names the scenario's objectives (up to three), in order.
    """
    external = {
        "request a review of the feature",
        "deploy the feature",
        "mitigate the outage",
        "edit the report",
        "edit the brief",
        "have the filing reviewed",
        "file the filing",
        "have the motion reviewed",
        "file the motion",
    }
    named = list(objectives)
    first = named[0]
    colors = dict(zip(named, OBJECTIVE_COLORS.values(), strict=False))
    short = {
        "research the filing": "research",
        "draft the filing": "draft",
        "have the filing reviewed": "review",
        "file the filing": "file",
        "draft the motion": "draft",
        "have the motion reviewed": "review",
        "file the motion": "file",
        "draft the report": "draft",
        "edit the report": "edit",
        "finalise the report": "finalise",
        "draft the brief": "draft",
        "edit the brief": "edit",
        "finalise the brief": "final.",
        "implement the feature": "implement",
        "write tests for the feature": "tests",
        "request a review of the feature": "review",
        "deploy the feature": "deploy",
        "triage the alert": "triage",
        "mitigate the outage": "rollback",
        "verify the service is healthy": "verify",
        "analyse the root cause": "root cause",
    }
    policies = list(runs)
    fig = _pyplot_free_figure(FULL_WIDTH, 0.55 + 0.62 * len(policies))
    ax = fig.subplots()
    start = min(e.started_at for run in runs.values() for e in run.executions)
    ticks, names = [], []
    for row, policy in enumerate(policies):
        run = runs[policy]
        ended = {attempt: at for at, attempt in run.activity.applied}
        for execution in run.executions:
            end = ended.get(execution.attempt_id)
            if end is None:
                continue
            y = row * 2 + (0.8 if execution.outcome in external else 0.0)
            owner = run.owners.get(execution.goal_id)
            owner = owner if owner in colors else first
            left = (execution.started_at - start).total_seconds() / 3600
            width = (end - execution.started_at).total_seconds() / 3600
            stopped = execution.attempt_id in run.stopped
            ax.barh(
                y,
                width,
                left=left,
                height=0.62,
                color=colors[owner],
                edgecolor="white",
                linewidth=0.8,
                hatch="////" if stopped else None,
            )
            if width >= 0.42:
                ax.annotate(
                    short.get(execution.outcome, execution.outcome),
                    (left + width / 2, y),
                    ha="center",
                    va="center",
                    fontsize=5.5,
                    color="white",
                )
        ticks += [row * 2, row * 2 + 0.8]
        names += [f"{POLICY_NAMES[policy]}: own work", "external jobs"]
    for i, (text, hour) in enumerate(marks.items()):
        ax.axvline(hour, color=MUTED, linewidth=0.7, linestyle="--")
        ax.annotate(
            text,
            (hour, 1.0 + 0.07 * (i % 2)),
            xycoords=ax.get_xaxis_transform(),
            xytext=(2, 1),
            textcoords="offset points",
            fontsize=6,
            color=TEXT,
            annotation_clip=False,
        )
    ax.set_yticks(ticks, names)
    _top_down(ax)
    ax.set_xlim(0, 10)
    _label(ax, "hours from the start (hatched: stopped partway)")
    _style(ax)
    _legend(
        fig,
        [objectives[o] for o in named],
        [colors[o] for o in named],
    )
    return _save(fig, path)


def _save(fig: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, metadata={"CreationDate": None, "ModDate": None})
    return path


def write_figures(
    runs_file: Path,
    out_dir: Path,
    simulated: Sequence[tuple[Scenario, Sequence[Metrics]]] | None = None,
    live_runs: Path | None = None,
) -> list[Path]:
    """Draw every figure into ``out_dir`` and return their paths.

    ``simulated`` defaults to running the simulated suite, which is fast and
    deterministic; ``runs_file`` is the LLM evaluation's runs file. With
    ``live_runs`` (the goal-selection experiment's live runs file), the
    experiment's figures are drawn too, its simulation run in process.
    """
    if simulated is None:
        from impetus.eval.report import evaluate

        simulated = evaluate()
    runs: Runs = json.loads(runs_file.read_text())
    made = [
        simulation_figure(simulated, out_dir / "simulation.pdf"),
        interpretation_figure(runs, out_dir / "interpretation.pdf"),
        planner_success_figure(runs, out_dir / "planner-success.pdf"),
        planner_cost_figure(runs, out_dir / "planner-cost.pdf"),
    ]
    if live_runs is not None:
        from impetus.eval import goal_selection
        from impetus.eval.held_out import H2, H4
        from impetus.eval.policies import POLICIES, VARIANTS, systems
        from impetus.eval.simulate import simulate

        live = json.loads(live_runs.read_text())
        made.append(
            goal_selection_figure(goal_selection.evaluate(), live, out_dir / "goal-selection.pdf")
        )
        order = ("fifo", "deadline scheduler", "impetus")
        h4 = {p: simulate(H4, systems()[p]) for p in order}
        marks = {"alert": 1.0, "verified healthy": 1 + 55 / 60, "incident due": 2.5}
        made.append(timeline_figure(h4, out_dir / "h4-timeline.pdf", marks))
        variant = systems({"impetus": POLICIES["impetus"], **VARIANTS})
        h2 = {p: simulate(H2, factory) for p, factory in variant.items()}
        due = {"alert (SEV-4)": 1.0, "incident due": 7.0}
        made.append(timeline_figure(h2, out_dir / "h2-strict-switching.pdf", due))
        from impetus.eval.fresh import G4, LOOKAHEAD_POLICIES

        fresh = systems(LOOKAHEAD_POLICIES)
        g4 = {p: simulate(G4.scenario, factory) for p, factory in fresh.items()}
        g4_marks = {"brief requested": 1.0, "threatened": 2.75, "brief due": 5.0}
        made.append(
            timeline_figure(g4, out_dir / "g4-lookahead.pdf", g4_marks, EDITORIAL_OBJECTIVES)
        )
        from impetus.eval.third import C1
        from impetus.eval.third import POLICIES as THIRD

        third = systems({p: THIRD[p] for p in ("lookahead", "as run (less slack)")})
        c1 = {p: simulate(C1.scenario, factory) for p, factory in third.items()}
        c1_marks = {"motions requested": 1.0, "A due": 3.5, "B due": 3 + 40 / 60}
        made.append(
            timeline_figure(c1, out_dir / "c1-lookahead.pdf", c1_marks, CASEWORK_OBJECTIVES)
        )
    return made
