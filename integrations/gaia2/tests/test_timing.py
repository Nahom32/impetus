"""The timing scenarios' events, and the timing pilot's analysis.

The events: well formed, and timed as ``docs/gaia2-timing.md`` says.

Built offline from ``build_timing.SCENARIOS`` (no universe, no ARE run, no
model calls). That ARE runs them, and its oracle passes all eight with these
timings, was checked with ``are-benchmark run --oracle``, as the doc records.
"""

import json
import re
import sys
from pathlib import Path

import pytest
from impetus_are import timing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from build_timing import SCENARIOS, Builder

REFERENCE = re.compile(r"^\{\{(.+)\}\}$")

# For each scenario: when each of the agent's expected writes is due, in seconds
# after the task, following the dependency chain (Gaia2 judges each write's time
# against its parents', with 10 s of slack before and 25 s after).
DUE = {
    "wait_for_email": {"add": 152, "reply": 152},
    "act_at_a_time": {"send": 180},
    "give_up_on_a_reply": {"delete": 180, "send": 181},
    "ignore_unrelated_mail": {"reply": 172},
    "wait_for_two_replies": {"add": 202},
    "act_at_two_times": {"kaia": 120, "nalani": 300},
    "change_after_done": {"add": 1, "invite": 1, "delete": 34, "moved": 34, "reply": 34},
    "act_on_what_it_says": {"delete": 122},
}


def built(name: str) -> Builder:
    b = Builder(f"scenario_timing_{name}")
    SCENARIOS[name](b)
    return b


def due_times(b: Builder) -> dict[str, float]:
    """Each event's time after the task, assuming every parent happens on time."""
    by_id = {e["event_id"]: e for e in b.events}
    times: dict[str, float] = {}

    def at(event_id: str) -> float:
        if event_id not in times:
            event = by_id[event_id]
            parents = [at(p) for p in event["dependencies"]]
            times[event_id] = max(parents, default=0.0) + event["event_relative_time"]
        return times[event_id]

    return {e["event_id"]: at(e["event_id"]) for e in b.events}


def test_there_are_eight_one_per_timing_behaviour() -> None:
    assert list(SCENARIOS) == list(DUE)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_every_dependency_and_reference_points_at_an_event_in_the_scenario(name: str) -> None:
    b = built(name)
    ids = {e["event_id"] for e in b.events}
    assert len(ids) == len(b.events)
    for event in b.events:
        assert set(event["dependencies"]) <= ids
        for a in event["action"]["args"]:
            found = REFERENCE.match(a["value"])
            if found:
                assert found.group(1) in ids


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_one_task_and_the_turn_ends_with_a_message_to_the_user(name: str) -> None:
    b = built(name)
    assert [e["event_type"] for e in b.events].count("USER") == 1
    assert any(e["action"]["function"] == "send_message_to_user" for e in b.events)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_expected_writes_are_due_when_the_design_says(name: str) -> None:
    b = built(name)
    times = due_times(b)
    assert {key: times[b._id("OracleEvent-AGENT", key)] for key in DUE[name]} == DUE[name]


def test_ids_are_the_same_every_build() -> None:
    assert [e["event_id"] for e in built("wait_for_email").events] == [
        e["event_id"] for e in built("wait_for_email").events
    ]


# The timing pilot's analysis (impetus_are.timing).


def test_the_declared_order_is_the_built_order_and_every_file_has_a_hash() -> None:
    assert tuple(f"scenario_timing_{n}" for n in SCENARIOS) == timing.ORDER
    assert set(timing.SHA256) == set(timing.ORDER)
    assert set(timing.SMOKE) <= set(timing.ORDER)


def test_a_scenario_file_that_differs_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="missing"):
        timing.verify(tmp_path)
    folder = tmp_path / "timing" / "validation"
    folder.mkdir(parents=True)
    for s in timing.ORDER:
        (folder / f"{s}.json").write_text("{}")
    with pytest.raises(SystemExit, match="SHA-256 differs"):
        timing.verify(tmp_path)


def test_the_first_report_is_due_after_the_turn_s_last_expected_action(tmp_path: Path) -> None:
    due = {"wait_for_email": 153, "act_at_two_times": 301, "change_after_done": 2}
    for name, seconds in due.items():
        f = tmp_path / f"{name}.json"
        f.write_text(json.dumps({"events": built(name).events}))
        assert timing.first_report_due(f) == seconds


def trace(*report_times: float) -> dict[str, object]:
    start = 1_728_975_600.0
    return {
        "metadata": {"definition": {"start_time": start}},
        "completed_events": [
            {
                "event_type": "AGENT",
                "event_time": start + t,
                "action": {"function": "send_message_to_user"},
            }
            for t in report_times
        ],
    }


def test_ending_early_is_reporting_before_the_due_time_less_the_judge_s_slack() -> None:
    assert timing.ended_early(trace(5.0, 200.0), due=153) is True
    assert timing.ended_early(trace(145.0), due=153) is False
    assert timing.ended_early(trace(), due=153) is None


def test_the_sign_flip_test() -> None:
    assert timing.sign_flip([1.0] * 8) == 2 / 256
    assert timing.sign_flip([0.0] * 8) == 1.0
    assert timing.sign_flip([1.0, -1.0]) == 1.0
    assert timing.sign_flip([0.4, 0.2, 0.0]) == 0.5


def test_the_bar() -> None:
    assert timing.verdict(0.25, 0.01, 1.2) == "promising"
    assert timing.verdict(0.25, 0.01, 1.6) == "harm"
    assert timing.verdict(0.25, 0.20, 1.2) == "not promising"
    assert timing.verdict(-0.15, 1.0, 1.0) == "harm"
    assert timing.verdict(0.0, 1.0, 1.0) == "not promising"


def test_the_bar_is_over_the_six_scenarios_not_used_in_the_smoke_test(tmp_path: Path) -> None:
    from argparse import Namespace

    from impetus_are.pilot import report

    assert len(timing.COUNTED) == 6
    assert not set(timing.COUNTED) & set(timing.SMOKE)
    root = tmp_path / "timing"
    root.mkdir()
    rows = [
        {
            "split": "timing",
            "scenario": s,
            "model": "minimax",
            "system": x,
            # B wins every counted scenario; the smoke scenarios go the other way.
            "verdicts": [(x == "B") == (s in timing.COUNTED)],
            "outage": False,
            "total_tokens": 10,
        }
        for s in timing.ORDER
        for x in "AB"
    ]
    (root / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    report(Namespace(out=tmp_path, phase="timing"))
    text = (root / "report.md").read_text()
    assert "`wait_for_email` (not counted)" in text
    assert "| MiniMax M3.1 Flash | 6 | 0% | 100% | +100% | 0.031 | 1.00 | promising |" in text
