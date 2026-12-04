import json
from datetime import timedelta

import pytest

from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from impetus.runtime.config import ConfigError
from impetus.runtime.inputs import read_inputs
from tests.factories import NOW, OBJ

LINES = [
    "# requests for the comparison",
    json.dumps(
        {
            "type": "user_request",
            "principal": "alice",
            "text": "validate",
            "objective_id": "obj_compare",
            "message_id": "m1",
        }
    ),
    "",
    json.dumps(
        {
            "type": "observation",
            "source": "monitor",
            "claim": "run C is queued",
            "data": {"run": "C"},
            "goal_id": "g",
        }
    ),
    json.dumps(
        {
            "type": "cancellation",
            "principal": "alice",
            "reason": "done",
            "objective_id": "obj_compare",
        }
    ),
    json.dumps({"type": "timer", "name": "recheck", "fire_at": "2026-01-01T13:00:00+00:00"}),
]


def test_every_input_type() -> None:
    request, observation, cancellation, timer = read_inputs(LINES, now=NOW)
    assert request == UserRequest(
        principal="alice", text="validate", objective_id=OBJ, message_id="m1"
    )
    assert isinstance(observation, Observation)
    assert observation.observed_at == NOW  # defaults to now
    assert dict(observation.data) == {"run": "C"}
    assert observation.goal_id == "g"
    assert isinstance(cancellation, Cancellation)
    assert cancellation.objective_id == OBJ
    assert isinstance(timer, Timer)
    assert timer.fire_at == NOW + timedelta(hours=1)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("{not json", "line 1: not JSON"),
        ('{"type": "email"}', "line 1.type must be"),
        ('{"type": "user_request", "text": "x"}', "line 1.principal is required"),
        (
            '{"type": "cancellation", "principal": "a", "reason": "r"}',
            "must name an objective or a goal",
        ),
        ('{"type": "timer", "name": "t", "colour": 1}', r"unknown key\(s\) in line 1"),
    ],
)
def test_bad_lines_name_the_line(line: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        list(read_inputs([line], now=NOW))
