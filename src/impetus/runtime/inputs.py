"""Raw inputs read as JSON objects, one per line, for ``impetus run``.

Each object has a ``type`` (``user_request``, ``observation``,
``cancellation``, or ``timer``) and that input's fields; times are ISO 8601
with a UTC offset. For example::

    {"type": "user_request", "principal": "alice", "text": "validate the runs",
     "objective_id": "obj_compare", "message_id": "m1"}
    {"type": "observation", "source": "monitor", "claim": "run C is queued",
     "objective_id": "obj_compare", "data": {"run": "C"}}
"""

import json
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from typing import Any

from impetus.core.ids import GoalId, ObjectiveId
from impetus.events.adapter import RawInput
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from impetus.runtime.config import ConfigError, Table


def parse_input(raw: Mapping[str, Any], *, now: datetime, where: str = "input") -> RawInput:
    t = Table(raw, where)
    kind = t.text("type")
    objective = t.text("objective_id", "") or None
    goal = t.text("goal_id", "") or None
    objective_id = None if objective is None else ObjectiveId(objective)
    goal_id = None if goal is None else GoalId(goal)
    made: RawInput
    try:
        match kind:
            case "user_request":
                made = UserRequest(
                    principal=t.text("principal"),
                    text=t.text("text"),
                    objective_id=objective_id,
                    goal_id=goal_id,
                    message_id=t.text("message_id", "") or None,
                    sent_at=t.time("sent_at"),
                )
            case "observation":
                made = Observation(
                    source=t.text("source"),
                    claim=t.text("claim"),
                    observed_at=t.time("observed_at") or now,
                    refs=tuple(t.texts("refs")),
                    data=t.table("data").raw,
                    objective_id=objective_id,
                    goal_id=goal_id,
                    external_ref=t.text("external_ref", "") or None,
                )
            case "cancellation":
                made = Cancellation(
                    principal=t.text("principal"),
                    reason=t.text("reason"),
                    objective_id=objective_id,
                    goal_id=goal_id,
                    request_id=t.text("request_id", "") or None,
                )
            case "timer":
                made = Timer(
                    name=t.text("name"),
                    fire_at=t.time("fire_at") or now,
                    objective_id=objective_id,
                    goal_id=goal_id,
                )
            case _:
                raise ConfigError(
                    f"{where}.type must be user_request, observation, cancellation, or timer"
                )
    except ValueError as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError(f"{where}: {exc}") from None
    t.done()
    return made


def read_inputs(lines: Iterable[str], *, now: datetime) -> Iterator[RawInput]:
    """Parse JSON lines, skipping blank lines and ``#`` comments."""
    for number, line in enumerate(lines, start=1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"line {number}: not JSON ({exc.msg})") from None
        yield parse_input(raw, now=now, where=f"line {number}")
