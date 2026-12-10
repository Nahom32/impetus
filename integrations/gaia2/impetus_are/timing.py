"""The timing pilot's declared scenarios and analysis (``docs/gaia2-timing-pilot.md``).

The eight scenarios ``tools/build_timing.py`` writes are frozen by their
SHA-256: the runner refuses files that differ. The analysis adds what the
Gaia2 pilot's does not need: an exact sign-flip test over the eight
per-scenario differences (too few for a bootstrap), and whether the agent
ended its turn early (told the user it was done before the turn's last
expected action was due).
"""

import hashlib
import itertools
import json
from pathlib import Path
from typing import Any

CONFIG = "timing"
ORDER = (
    "scenario_timing_wait_for_email",
    "scenario_timing_act_at_a_time",
    "scenario_timing_give_up_on_a_reply",
    "scenario_timing_ignore_unrelated_mail",
    "scenario_timing_wait_for_two_replies",
    "scenario_timing_act_at_two_times",
    "scenario_timing_change_after_done",
    "scenario_timing_act_on_what_it_says",
)
"""Run in this order (the order they are built and listed)."""
SMOKE = ("scenario_timing_wait_for_email", "scenario_timing_act_at_a_time")
COUNTED = tuple(s for s in ORDER if s not in SMOKE)
"""The scenarios the bar is judged on: the smoke scenarios are run but not counted, since
the controller was changed after seeing one of them fail (deviation 3)."""
DIGESTS = """
9bfe56c062ba4b524fdfc244cc45196519b1bf6cdc0f36a7b7a97ae3e1e4135e  act_at_a_time
b0dd8736026fd5a0b1292627870be056455f24bab6c669b4c2f8a3ade0cbd269  act_at_two_times
5667398207022c3fdd2d537eb980361f6547eecbfd2dc155bdd5cf3bfe16ac04  act_on_what_it_says
c66240369891d3ad9269f5d102da357ac71382fc1d35d37b5c0c91e458e5b00e  change_after_done
07a5b2965d36ebe86a02e47f051e7619cb0f2bef31c81c6732010c2293178c0d  give_up_on_a_reply
c1c501c13c30bbeba1d4d5111852bb1502a72c07d27af90a3643b3dbf3a60b48  ignore_unrelated_mail
69bf8277990035d235589b3c0847732697278733f42ec7063ab9f96f17201462  wait_for_email
ec04163f6a40d524430b9fc354beb4d64594641fca9133eb9ff5c35b70296f2f  wait_for_two_replies
"""
"""``shasum -a 256`` of each built file (``scenario_timing_<name>.json``), at dataset revision
``78ea3bdbdeec2bdcd6afa5420915d8a22f23ed99``."""
SHA256 = {
    f"scenario_timing_{name}": digest
    for digest, name in (line.split() for line in DIGESTS.strip().splitlines())
}
EARLY_SLACK = 10.0
"""Seconds early ARE's judge allows an action; a report earlier than that is early."""


def path(local: Path, scenario: str) -> Path:
    return local / CONFIG / "validation" / f"{scenario}.json"


def verify(local: Path) -> None:
    """Raise unless every declared scenario file is exactly the one declared."""
    for scenario, digest in SHA256.items():
        found = path(local, scenario)
        if not found.exists():
            raise SystemExit(f"{found} missing: run tools/build_timing.py --out {local}")
        if hashlib.sha256(found.read_bytes()).hexdigest() != digest:
            raise SystemExit(f"{found} is not the declared scenario (SHA-256 differs)")


def due_times(events: list[dict[str, Any]]) -> dict[str, float]:
    """Each event's time after the task, if every event it follows happens on time."""
    by_id = {e["event_id"]: e for e in events}
    times: dict[str, float] = {}

    def at(event_id: str) -> float:
        if event_id not in times:
            event = by_id[event_id]
            parents = [at(p) for p in event["dependencies"]]
            times[event_id] = max(parents, default=0.0) + event["event_relative_time"]
        return times[event_id]

    return {e["event_id"]: at(e["event_id"]) for e in events}


def first_report_due(scenario_file: Path) -> float:
    """When the expected first message to the user is due, after the task."""
    events = json.loads(scenario_file.read_text())["events"]
    times = due_times(events)
    return min(
        times[e["event_id"]]
        for e in events
        if e["class_name"] == "OracleEvent" and e["action"]["function"] == "send_message_to_user"
    )


def ended_early(trace: dict[str, Any], due: float) -> bool | None:
    """Whether the agent first told the user it was done before ``due`` (less the slack).

    ``None`` if it never told the user.
    """
    start = trace["metadata"]["definition"]["start_time"]
    reports = [
        e["event_time"] - start
        for e in trace["completed_events"]
        if e.get("event_type") == "AGENT"
        and (e.get("action") or {}).get("function") == "send_message_to_user"
    ]
    return min(reports) < due - EARLY_SLACK if reports else None


def ended_early_per_run(are_out: Path, scenario_file: Path) -> list[bool | None]:
    """``ended_early`` for each of ARE's traces of one scenario, in file order."""
    due = first_report_due(scenario_file)
    return [ended_early(json.loads(p.read_text()), due) for p in sorted(are_out.rglob("hf/*.json"))]


def sign_flip(differences: list[float]) -> float:
    """Two-sided exact p-value of the mean difference, flipping each scenario's sign."""
    if not differences or all(d == 0 for d in differences):
        return 1.0
    observed = abs(sum(differences))
    flips = list(itertools.product((1, -1), repeat=len(differences)))
    extreme = sum(
        1
        for signs in flips
        if abs(sum(s * d for s, d in zip(signs, differences, strict=True))) >= observed - 1e-12
    )
    return extreme / len(flips)


def verdict(diff: float, p: float, ratio: float) -> str:
    """The declared bar, for one model."""
    if diff >= 0.20 and p <= 0.05 and ratio <= 1.5:
        return "promising"
    if diff < -0.10 or ratio > 1.5:
        return "harm"
    return "not promising"
