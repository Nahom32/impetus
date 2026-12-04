from datetime import timedelta
from pathlib import Path

import pytest

from impetus.eval.report import duration, evaluate, render
from impetus.eval.scenarios import SINGLE, WORKED_EXAMPLE
from impetus.runtime.cli import main


def test_the_report_tabulates_both_systems_per_scenario() -> None:
    report = render(evaluate([SINGLE, WORKED_EXAMPLE]))
    assert report.startswith("# Evaluation: impetus against a persistent task queue")
    assert "| impetus | 2 of 2 | 0 | 0 | 0 |" in report
    assert "| task queue | 1 of 2 | 1 | 0 | 1 |" in report
    assert "## worked example (research)" in report
    assert (
        "| impetus | partial, gaps stated | yes | 6 | 0 | 9 gpu_hours of 10 gpu_hours | 0 | n/a"
        " | 4 h 30 min | 14 |"
    ) in report
    assert (
        "| task queue | delivered, over budget | **no** | 4 | 1 | 12 gpu_hours of 10 gpu_hours"
        in report
    )
    assert "Wall time" not in report
    assert "Wall time" in render(evaluate([SINGLE]), timings=True)


def test_the_report_is_reproducible() -> None:
    assert render(evaluate([WORKED_EXAMPLE])) == render(evaluate([WORKED_EXAMPLE]))


def test_durations() -> None:
    assert duration(None) == "n/a"
    assert duration(timedelta(minutes=45)) == "45 min"
    assert duration(timedelta(hours=4, minutes=5)) == "4 h 05 min"


def test_impetus_eval_writes_the_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "docs" / "evaluation.md"
    assert main(["eval", "--output", str(target)]) == 0
    assert capsys.readouterr().out == f"wrote {target}\n"
    text = target.read_text()
    assert "## three runs, two crashes (research)" in text
    assert "The agent process is down at 30 min for 10 min, at 3 h 20 min for 10 min." in text
