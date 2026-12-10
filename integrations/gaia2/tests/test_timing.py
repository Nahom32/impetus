"""The timing scenarios' events: well formed, and timed as ``docs/gaia2-timing.md`` says.

Built offline from ``build_timing.SCENARIOS`` (no universe, no ARE run, no
model calls). That ARE runs them, and its oracle passes all eight with these
timings, was checked with ``are-benchmark run --oracle``, as the doc records.
"""

import re
import sys
from pathlib import Path

import pytest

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
