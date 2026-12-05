"""The paper's figures are drawn from results on file, without model calls."""

import json
from pathlib import Path

import pytest

from impetus.eval.report import evaluate
from impetus.eval.scenarios import SUITE
from impetus.runtime.cli import main

pytest.importorskip("matplotlib")

from impetus.eval.plots import write_figures

RUNS = Path("docs/llm-evaluation-runs.json")


def _is_pdf(path: Path) -> bool:
    return path.read_bytes().startswith(b"%PDF")


def test_every_figure_is_drawn_from_the_runs_file(tmp_path: Path) -> None:
    paths = write_figures(RUNS, tmp_path, simulated=evaluate(SUITE[:2]))
    assert [p.name for p in paths] == [
        "simulation.pdf",
        "interpretation.pdf",
        "planner-success.pdf",
        "planner-cost.pdf",
    ]
    assert all(_is_pdf(p) for p in paths)


def test_figures_need_only_the_runs_they_draw(tmp_path: Path) -> None:
    # one model, one scenario per level, as a minimal runs file would hold
    row = {"scenario": "worked example", "sample": 0, "hours": 4.5, "model_tokens": 900.0}
    runs = {
        "fake/model": {
            "interpretation": [
                {
                    "setup": "model only",
                    "variant": v,
                    "precision": 1.0,
                    "recall": 0.5,
                    "agrees": True,
                }
                for v in ("original", "paraphrase", "noisy", "misleading")
            ],
            "planner": [
                row | {"system": "impetus", "success": True},
                row | {"system": "task queue", "success": False, "hours": 7.0},
            ],
        }
    }
    path = tmp_path / "runs.json"
    path.write_text(json.dumps(runs))
    assert all(_is_pdf(p) for p in write_figures(path, tmp_path, simulated=evaluate(SUITE[:1])))


def test_the_command_draws_into_the_directory_given(tmp_path: Path) -> None:
    assert main(["eval", "--plots", str(tmp_path), "--runs", str(RUNS)]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "c1-lookahead.pdf",
        "g4-lookahead.pdf",
        "goal-selection.pdf",
        "h2-strict-switching.pdf",
        "h4-timeline.pdf",
        "interpretation.pdf",
        "planner-cost.pdf",
        "planner-success.pdf",
        "simulation.pdf",
    ]


def test_the_goal_selection_figures_are_drawn_from_the_live_runs(tmp_path: Path) -> None:
    live = Path("docs/goal-selection-live-runs.json")
    paths = write_figures(RUNS, tmp_path, simulated=evaluate(SUITE[:1]), live_runs=live)
    assert [p.name for p in paths][-5:] == [
        "goal-selection.pdf",
        "h4-timeline.pdf",
        "h2-strict-switching.pdf",
        "g4-lookahead.pdf",
        "c1-lookahead.pdf",
    ]
    assert all(_is_pdf(p) for p in paths)


def test_the_command_needs_a_runs_file(tmp_path: Path) -> None:
    assert main(["eval", "--plots", str(tmp_path), "--runs", str(tmp_path / "none.json")]) == 2
