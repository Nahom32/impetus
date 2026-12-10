"""Run the Gaia2 pilot as ``docs/gaia2-pilot.md`` declares, and report it.

    PYTHONPATH=integrations/gaia2 integrations/gaia2/.venv/bin/python -m impetus_are.pilot \\
        run --phase smoke --local local-gaia2 --out pilot-out
    ... run --phase pilot --local local-gaia2 --out pilot-out
    ... report --out pilot-out

``run`` takes the declared scenarios (drawn by ``tools/select_scenarios.py``)
in their drawn order. For each, it runs system A and system B back to back,
alternating which goes first, with each declared model: 1 run per system for
the smoke test, 3 for the pilot. Each run goes through ``impetus_are.run``
(token counting; for B, the impetus controller) and ARE's ``are-benchmark
run`` on a folder holding just that scenario. A run whose model calls all
failed (a provider outage) is redone once. Totals are checked after each
scenario against ``--token-cap``; the pilot stops when it is reached.
Results go to ``<out>/<phase>/runs.jsonl``, one line per scenario run, and
ARE's own outputs alongside. It resumes: runs already recorded are skipped.

``report`` reads ``runs.jsonl`` and writes the analysis the pre-registration
declares (success rates, the paired difference with a 95% bootstrap interval,
token ratio, the bar) to ``<out>/<phase>/report.md``.

The timing pilot (``docs/gaia2-timing-pilot.md``) runs the same way, with
``--phase timing-smoke`` and ``--phase timing``: the eight scenarios of
``tools/build_timing.py`` in declared order (checked against their SHA-256),
5 runs each, with whether each run ended early recorded; its ``report`` adds a
per-scenario table and an exact sign-flip test (``impetus_are.timing``).

Keys: ``OPENAI_API_KEY`` holding the ASI:Cloud key (for MiniMax) and
``GEMINI_API_KEY`` (for Gemini and the judge), in the environment.
"""

import argparse
import json
import os
import random
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from select_scenarios import draw

from impetus_are import timing

SPLITS = ("adaptability", "time")
JUDGE = ["--judge_model", "gemini/gemini-3.8-flash", "--judge_provider", "local"]
ASI = "https://inference.asicloud.cudos.org/v1"


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    args: tuple[str, ...]


MODELS = {
    "minimax": Model(
        "MiniMax M3.1 Flash",
        ("-mp", "local", "-m", "openai/minimax/minimax-m3.1-flash", "--endpoint", ASI),
    ),
    "gemini": Model("Gemini 3.8 Flash", ("-mp", "local", "-m", "gemini/gemini-3.8-flash")),
    "mock": Model("ARE's mock model (testing only)", ("-mp", "mock", "-m", "mock")),
}
RUNS = {"smoke": 1, "pilot": 3, "timing-smoke": 1, "timing": 5}
"""Runs per scenario, system and model; the timing phases are ``docs/gaia2-timing-pilot.md``'s."""
TOKEN_CAP = 1_000_000_000
"""Tokens in all (both models, both systems, the judge), as declared."""
EXCLUDED = {
    "scenario_universe_27_daamy9": "its task was read before the runs (see Deviations)",
}
"""Run as drawn, but reported apart from the analysis (``docs/gaia2-pilot.md``, Deviations)."""


def scenarios(local: Path, phase: str, splits: tuple[str, ...] = SPLITS) -> dict[str, list[str]]:
    """The declared scenarios of ``phase`` per split, in drawn (or declared) order."""
    if phase.startswith("timing"):
        timing.verify(local)
        return {timing.CONFIG: list(timing.SMOKE if phase == "timing-smoke" else timing.ORDER)}
    return {
        split: draw([p.stem for p in (local / split / "validation").glob("*.json")])[phase]
        for split in splits
    }


def one_scenario_folder(local: Path, split: str, scenario: str, work: Path) -> Path:
    """A folder ARE's local loader reads as holding just ``scenario``."""
    folder = work / "data" / scenario
    target = folder / split / "validation"
    target.mkdir(parents=True, exist_ok=True)
    link = target / f"{scenario}.json"
    if not link.exists():
        link.symlink_to((local / split / "validation" / f"{scenario}.json").resolve())
    return folder


def run_once(
    system: str, model: Model, runs: int, data: Path, split: str, out: Path, judge: list[str]
) -> dict[str, Any]:
    """One system on one scenario, ``runs`` times; returns totals and verdicts."""
    out.mkdir(parents=True, exist_ok=True)
    totals = out / "totals.json"
    command = [
        sys.executable,
        "-m",
        "impetus_are.run",
        "--system",
        system,
        "--controller",
        "impetus",
        "--totals",
        str(totals),
        "--",
        "run",
        "-d",
        str(data),
        "--config",
        split,
        "--split",
        "validation",
        "--limit",
        "1",
        "--num_runs",
        str(runs),
        "--executor_type",
        "thread",
        "-a",
        "default",
        *model.args,
        *judge,
        "--simulated_generation_time_mode",
        "fixed",
        "--output_dir",
        str(out / "are"),
    ]
    env = os.environ | {
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
        "HF_HUB_OFFLINE": "1",
    }
    with (out / "log.txt").open("w") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)
    result = json.loads(totals.read_text()) if totals.exists() else {"calls": 0, "failed_calls": 0}
    result["verdicts"] = verdicts(out / "are")
    return result


def verdicts(are_out: Path) -> list[bool]:
    """ARE's success verdict for each run, from its ``output.jsonl``."""
    found = []
    for path in sorted(are_out.rglob("output.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                found.append(json.loads(line).get("score", 0) == 1)
    return found


def outage(result: dict[str, Any]) -> bool:
    """Every model call failed: a provider problem, not either system's."""
    return result.get("failed_calls", 0) > 0 and result.get("calls", 0) == 0


def run(args: argparse.Namespace) -> int:
    root = args.out / args.phase
    root.mkdir(parents=True, exist_ok=True)
    ledger = root / "runs.jsonl"
    done = set()
    spent = 0
    if ledger.exists():
        for line in ledger.read_text().splitlines():
            row = json.loads(line)
            done.add((row["split"], row["scenario"], row["model"], row["system"]))
            spent += row.get("total_tokens", 0)
    judge = [] if args.models == ["mock"] else JUDGE
    for split, ids in scenarios(args.local, args.phase, tuple(args.splits)).items():
        for index, scenario in enumerate(ids):
            if spent >= args.token_cap:
                print(f"token cap reached ({spent:,} tokens): stopping, as declared")
                return 0
            data = one_scenario_folder(args.local, split, scenario, root)
            order = ("A", "B") if index % 2 == 0 else ("B", "A")
            for key in args.models:
                for system in order:
                    if (split, scenario, key, system) in done:
                        continue
                    out = root / split / scenario / key / system
                    result = run_once(
                        system, MODELS[key], RUNS[args.phase], data, split, out, judge
                    )
                    redone = False
                    if outage(result):
                        result = run_once(
                            system, MODELS[key], RUNS[args.phase], data, split, out, judge
                        )
                        redone = True
                    early = (
                        timing.ended_early_per_run(out / "are", timing.path(args.local, scenario))
                        if args.phase.startswith("timing")
                        else None
                    )
                    row = {
                        "split": split,
                        "scenario": scenario,
                        "model": key,
                        "system": system,
                        "verdicts": result["verdicts"],
                        "redone": redone,
                        "outage": outage(result),
                        **{
                            k: result.get(k, 0)
                            for k in (
                                "calls",
                                "failed_calls",
                                "prompt_tokens",
                                "completion_tokens",
                                "total_tokens",
                            )
                        },
                        "decisions": result.get("decisions", {}),
                        **({"ended_early": early} if early is not None else {}),
                        "wall_seconds": result.get("wall_seconds"),
                    }
                    with ledger.open("a") as f:
                        f.write(json.dumps(row) + "\n")
                    spent += row["total_tokens"]
                    print(
                        f"{split} {scenario} {key} {system}: {row['verdicts']}, "
                        f"{row['total_tokens']:,} tokens"
                    )
    return 0


def bootstrap(
    differences: list[float], resamples: int = 10_000, seed: int = 0
) -> tuple[float, float]:
    """95% percentile interval of the mean difference, resampling scenarios."""
    if not differences:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(differences)
    means = sorted(
        sum(differences[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples)
    )
    return means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1]


def report(args: argparse.Namespace) -> int:
    if args.phase.startswith("timing"):
        return report_timing(args)
    root = args.out / args.phase
    rows = [
        json.loads(line) for line in (root / "runs.jsonl").read_text().splitlines() if line.strip()
    ]
    rows = [r for r in rows if not r["outage"]]
    apart = [r for r in rows if r["scenario"] in EXCLUDED]
    rows = [r for r in rows if r["scenario"] not in EXCLUDED]
    lines = [
        f"# Gaia2 pilot: {args.phase} results",
        "",
        "Generated by `impetus_are.pilot report`, "
        "against [`docs/gaia2-pilot.md`](../../docs/gaia2-pilot.md). Runs left out as provider "
        "outages are not counted for either system.",
        "",
    ]
    by: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        by[(r["split"], r["model"])][r["scenario"]][r["system"]] = r
    lines += [
        "| Split | Model | Scenarios | A success | B success "
        "| B - A (95% interval) | Tokens B/A | Bar |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for (split, model), per in sorted(by.items()):
        paired = {
            s: v
            for s, v in per.items()
            if "A" in v and "B" in v and v["A"]["verdicts"] and v["B"]["verdicts"]
        }
        rate = {
            x: [sum(v[x]["verdicts"]) / len(v[x]["verdicts"]) for v in paired.values()]
            for x in "AB"
        }
        diffs = [b - a for a, b in zip(rate["A"], rate["B"], strict=True)]
        a_rate = sum(rate["A"]) / len(paired) if paired else 0.0
        b_rate = sum(rate["B"]) / len(paired) if paired else 0.0
        low, high = bootstrap(diffs)
        tokens = {x: sum(v[x]["total_tokens"] for v in paired.values()) for x in "AB"}
        ratio = tokens["B"] / tokens["A"] if tokens["A"] else float("nan")
        diff = b_rate - a_rate
        verdict = (
            "promising"
            if diff >= 0.10 and low > 0
            else "harm"
            if diff < -0.05 or ratio > 1.5
            else "not promising"
        )
        lines.append(
            f"| {split} | {MODELS[model].name} | {len(paired)} | {a_rate:.0%} | {b_rate:.0%} "
            f"| {diff:+.0%} [{low:+.0%}, {high:+.0%}] | {ratio:.2f} | {verdict} |"
        )
    lines += [
        "",
        "Promising: B at least 10 points above A with the interval above zero. "
        "Harm: B more than 5 points below A, or more than 1.5 times A's tokens.",
    ]
    if apart:
        lines += ["", "## Reported apart from the analysis", ""]
        lines += [
            f"- {r['split']} `{r['scenario']}`, {MODELS[r['model']].name}, {r['system']}: "
            f"{r['verdicts']} ({EXCLUDED[r['scenario']]})"
            for r in apart
        ]
    (root / "report.md").write_text("\n".join(lines) + "\n")
    print(f"wrote {root / 'report.md'}")
    return 0


def report_timing(args: argparse.Namespace) -> int:
    """The timing pilot's analysis: per scenario, then per model against the bar."""
    root = args.out / args.phase
    rows = [
        json.loads(line) for line in (root / "runs.jsonl").read_text().splitlines() if line.strip()
    ]
    rows = [r for r in rows if not r["outage"]]
    by: dict[str, dict[str, dict[str, Any]]] = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        by[r["model"]][r["scenario"]][r["system"]] = r
    lines = [
        f"# Timing pilot: {args.phase} results",
        "",
        "Generated by `impetus_are.pilot report`, against "
        "[`docs/gaia2-timing-pilot.md`](../../docs/gaia2-timing-pilot.md). Runs left out as "
        "provider outages are not counted for either system. Ended early: runs where the agent "
        "told the user it was done before the turn's last expected action was due. "
        "The bar is over the counted scenarios only (deviation 3).",
    ]
    summary = [
        "",
        "## Against the bar",
        "",
        "| Model | Scenarios | A success | B success | B - A | Sign-flip p | Tokens B/A | Bar |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for model, per in sorted(by.items()):
        lines += [
            "",
            f"## {MODELS[model].name}",
            "",
            "| Scenario | A success | B success | A ended early | B ended early |",
            "|---|---|---|---|---|",
        ]
        paired = [
            (s, per[s])
            for s in timing.ORDER
            if s in per and all(per[s].get(x, {}).get("verdicts") for x in "AB")
        ]

        def rate(v: list[bool]) -> float:
            return sum(v) / len(v)

        def early(r: dict[str, Any]) -> str:
            flags = r.get("ended_early", [])
            return f"{sum(1 for f in flags if f)}/{len(flags)}"

        for s, v in paired:
            mark = "" if s in timing.COUNTED else " (not counted)"
            lines.append(
                f"| `{s.removeprefix('scenario_timing_')}`{mark} | {rate(v['A']['verdicts']):.0%} "
                f"| {rate(v['B']['verdicts']):.0%} | {early(v['A'])} | {early(v['B'])} |"
            )
        if args.phase == "timing":  # the bar is over the counted scenarios only
            paired = [(s, v) for s, v in paired if s in timing.COUNTED]
        a = [rate(v["A"]["verdicts"]) for _, v in paired]
        b = [rate(v["B"]["verdicts"]) for _, v in paired]
        diffs = [y - x for x, y in zip(a, b, strict=True)]
        diff = sum(diffs) / len(diffs) if diffs else 0.0
        p = timing.sign_flip(diffs)
        tokens = {x: sum(v[x]["total_tokens"] for _, v in paired) for x in "AB"}
        ratio = tokens["B"] / tokens["A"] if tokens["A"] else float("nan")
        summary.append(
            f"| {MODELS[model].name} | {len(paired)} | {sum(a) / max(len(a), 1):.0%} "
            f"| {sum(b) / max(len(b), 1):.0%} | {diff:+.0%} | {p:.3f} | {ratio:.2f} "
            f"| {timing.verdict(diff, p, ratio)} |"
        )
    lines += [
        *summary,
        "",
        "Promising: B at least 20 points above A, sign-flip p at most 0.05, and at most 1.5 "
        "times A's tokens. Harm: B more than 10 points below A, or more than 1.5 times A's tokens.",
    ]
    (root / "report.md").write_text("\n".join(lines) + "\n")
    print(f"wrote {root / 'report.md'}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    go = commands.add_parser("run", help="run the smoke test or the pilot")
    go.add_argument("--phase", choices=sorted(RUNS), required=True)
    go.add_argument("--local", type=Path, required=True, help="folder prepare_split.py wrote")
    go.add_argument("--out", type=Path, required=True)
    go.add_argument("--models", nargs="+", choices=sorted(MODELS), default=["minimax", "gemini"])
    go.add_argument("--token-cap", type=int, default=TOKEN_CAP)
    go.add_argument(
        "--splits",
        nargs="+",
        default=list(SPLITS),
        help="the declared two; others for testing only",
    )
    show = commands.add_parser("report", help="write the analysis of a phase")
    show.add_argument("--phase", choices=sorted(RUNS), default="pilot")
    show.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    return run(args) if args.command == "run" else report(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
