"""The pilot runner: the declared scenarios, outages, verdicts, and the analysis."""

import json
import os
import re
from pathlib import Path

import pytest
from impetus_are.pilot import RUNS, SPLITS, bootstrap, outage, scenarios, verdicts

REPO = Path(__file__).resolve().parents[3]
LOCAL = os.environ.get("GAIA2_LOCAL")


def test_the_declared_settings() -> None:
    assert SPLITS == ("adaptability", "time")
    assert RUNS == {"smoke": 1, "pilot": 3, "timing-smoke": 1, "timing": 5}


@pytest.mark.skipif(
    not (LOCAL and all((Path(LOCAL) / s / "validation").is_dir() for s in SPLITS)),
    reason="set GAIA2_LOCAL to a folder prepare_split.py wrote, with adaptability and time",
)
def test_it_runs_exactly_the_scenarios_the_pre_registration_lists_in_its_order() -> None:
    doc = (REPO / "docs" / "gaia2-pilot.md").read_text()
    listed = doc.split("## The scenarios", 1)[1].split("## Reproducibility", 1)[0]
    for split in SPLITS:
        section = listed.split(f"**{split.capitalize()}**", 1)[1]
        for phase, label in (("smoke", "Smoke test"), ("pilot", "Pilot")):
            line = next(x for x in section.splitlines() if x.startswith(f"- {label}:"))
            declared = re.findall(r"`(scenario_[0-9a-z_]+)`", line)
            assert scenarios(Path(str(LOCAL)), phase)[split] == declared, (split, phase)


def test_an_outage_is_every_call_failing() -> None:
    assert outage({"calls": 0, "failed_calls": 12})
    assert not outage({"calls": 3, "failed_calls": 2})
    assert not outage({"calls": 0, "failed_calls": 0})


def test_verdicts_are_read_from_are_s_output(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "output.jsonl").write_text(
        json.dumps({"score": 1.0}) + "\n" + json.dumps({"score": 0.0}) + "\n"
    )
    assert verdicts(tmp_path) == [True, False]


def test_the_bootstrap_interval() -> None:
    assert bootstrap([0.5] * 20) == (0.5, 0.5)
    low, high = bootstrap([1.0] * 10 + [-1.0] * 10)
    assert low < 0 < high
    assert bootstrap([]) == (0.0, 0.0)


def test_a_scenario_read_before_the_runs_is_reported_apart(tmp_path: Path) -> None:
    from argparse import Namespace

    from impetus_are.pilot import report

    root = tmp_path / "pilot"
    root.mkdir()
    base = {"split": "time", "model": "minimax", "outage": False, "total_tokens": 10}
    rows = [
        base | {"scenario": s, "system": x, "verdicts": v}
        for s, x, v in (
            ("scenario_a", "A", [False]),
            ("scenario_a", "B", [True]),
            ("scenario_universe_27_daamy9", "A", [True]),
            ("scenario_universe_27_daamy9", "B", [False]),
        )
    ]
    (root / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    report(Namespace(out=tmp_path, phase="pilot"))
    text = (root / "report.md").read_text()
    table, apart = text.split("## Reported apart from the analysis")
    assert "| time | MiniMax M3.1 Flash | 1 | 0% | 100% |" in table
    assert "scenario_universe_27_daamy9" in apart
