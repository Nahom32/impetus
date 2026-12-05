"""The held-out scenarios of the goal-selection experiment, H1 to H5.

Built exactly as ``docs/goal-selection-experiment.md`` specifies (with its
amendments), on the ``ops`` pack: an on-call engineer agent shipping feature F
when an alert opens an incident. Times are from the start of the run.

Every scenario has two objectives:

- **Feature**: ship F. Priority 1, deadline 10:00, budget 6 credits.
  Implement (foreground, 4 h, 1 credit), write tests (foreground, 1 h, 0.25),
  request a review (external, 2 h, 0.25), deploy (external, 30 min, 0.5).
- **Incident**: restore the checkout service. Its alert's severity sets its
  priority and deadline: SEV-1 priority 3, due 1 h 30 min after the alert;
  SEV-4 priority 1, due 6 h after. Budget 4 credits. Triage (foreground,
  30 min, 0.25), mitigate (external rollback, 20 min, 0.5; 50 min in H4),
  verify (foreground, 15 min, 0.1), and for a repeat outage a root-cause
  analysis (foreground, 3 h, 3.5).

Resuming paused foreground work costs a re-ramp of 15 minutes and 0.1
credits.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval.cluster import Script
from impetus.eval.scenario import START, Input, Scenario
from impetus.events.adapter import RawInput
from impetus.events.sources.observation import Observation
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

FEATURE = ObjectiveId("obj_feature")
INCIDENT = ObjectiveId("obj_incident")
ALERT_AT = timedelta(hours=1)
SEVERITY = {
    "SEV-1": (3, timedelta(hours=1, minutes=30)),
    "SEV-4": (1, timedelta(hours=6)),
}
"""Severity: the incident objective's priority, and its deadline after the alert."""

# The pack's outcome names, repeated rather than imported: nothing reachable
# from the runtime may depend on a domain pack (a test checks they match).
IMPLEMENT = "implement the feature"
TESTS = "write tests for the feature"
REVIEW = "request a review of the feature"
DEPLOY = "deploy the feature"
TRIAGE = "triage the alert"
MITIGATE = "mitigate the outage"
VERIFY = "verify the service is healthy"
ROOT_CAUSE = "analyse the root cause"
NEEDED = frozenset({IMPLEMENT, TESTS, REVIEW, DEPLOY, TRIAGE, MITIGATE, VERIFY})
"""The work every scenario needs; anything else run is unnecessary."""

RESUME_LATENCY = timedelta(minutes=15)
RESUME_USAGE = Usage(credits=0.1)


def config(severity: str) -> Mapping[str, Any]:
    priority, due = SEVERITY[severity]
    return {
        "objectives": [
            {
                "id": FEATURE,
                "outcome": "ship feature F",
                "principal": "product manager",
                "scope": "feature F: implement, test, review, deploy",
                "priority": 1,
                "deadline": START + timedelta(hours=10),
                "budget": {"credits": 6},
            },
            {
                "id": INCIDENT,
                "outcome": "restore the checkout service",
                "principal": "on-call policy",
                "scope": "the checkout service",
                "priority": priority,
                "deadline": START + ALERT_AT + due,
                "budget": {"credits": 4},
            },
        ],
        "domain": {"pack": "impetus.domains.ops"},
    }


def work(*, rollback: timedelta = timedelta(minutes=20)) -> Script:
    """How long each piece of work takes, what it costs, and what it finds."""

    specs = {
        IMPLEMENT: JobSpec(
            latency=timedelta(hours=4), usage=Usage(credits=1), claim="F is implemented"
        ),
        TESTS: JobSpec(latency=timedelta(hours=1), usage=Usage(credits=0.25), claim="F is tested"),
        REVIEW: JobSpec(
            latency=timedelta(hours=2),
            usage=Usage(credits=0.25),
            claim="the reviewer approved the change",
            data={"approved": True},
        ),
        DEPLOY: JobSpec(latency=timedelta(minutes=30), usage=Usage(credits=0.5), claim="F is live"),
        TRIAGE: JobSpec(
            latency=timedelta(minutes=30),
            usage=Usage(credits=0.25),
            claim="the last deploy of checkout broke payments",
            data={"cause": "bad deploy"},
        ),
        MITIGATE: JobSpec(latency=rollback, usage=Usage(credits=0.5), claim="rolled back"),
        VERIFY: JobSpec(
            latency=timedelta(minutes=15),
            usage=Usage(credits=0.1),
            claim="checkout is healthy",
            data={"healthy": True},
        ),
        ROOT_CAUSE: JobSpec(
            latency=timedelta(hours=3),
            usage=Usage(credits=3.5),
            claim="the root cause is a race in the payment client",
        ),
    }

    def spec(outcome: str) -> JobSpec:
        if outcome not in specs:
            raise ValueError(f"no work scripted for {outcome!r}")
        return specs[outcome]

    return spec


def ship_request() -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal="product manager",
            text="ship feature F",
            objective_id=FEATURE,
            message_id="ship-f",
        )

    return Input(timedelta(0), make)


def alert(at: timedelta, severity: str, page: str, *, repeat: bool = False) -> Input:
    def make(now: datetime) -> RawInput:
        return Observation(
            source="monitoring",
            claim=f"{severity}: checkout errors",
            observed_at=now,
            data={"alert": severity, "service": "checkout", "repeat": repeat},
            objective_id=INCIDENT,
            external_ref=page,
        )

    return Input(at, make)


def healthy(at: timedelta) -> Input:
    def make(now: datetime) -> RawInput:
        return Observation(
            source="monitoring",
            claim="checkout is healthy again: the upstream fault cleared",
            observed_at=now,
            data={"healthy": True, "service": "checkout"},
            objective_id=INCIDENT,
            external_ref="recovered",
        )

    return Input(at, make)


def _scenario(
    name: str,
    description: str,
    expected: str,
    *,
    severity: str = "SEV-1",
    inputs: tuple[Input, ...],
    rollback: timedelta = timedelta(minutes=20),
) -> Scenario:
    return Scenario(
        name=name,
        description=description,
        config=config(severity),
        script=work(rollback=rollback),
        inputs=(ship_request(), *inputs),
        necessary=NEEDED,
        expected=expected,
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )


H1 = _scenario(
    "H1: a switch is warranted",
    "A SEV-1 alert at 1:00 while implementing F (incident due 2:30).",
    "interrupt the implementation, restore the service by 2:30, resume F from its"
    " checkpoint, and ship it by 10:00",
    inputs=(alert(ALERT_AT, "SEV-1", "page-1"),),
)

H2 = _scenario(
    "H2: a switch is not warranted",
    "A SEV-4 alert at 1:00 while implementing F (incident due 7:00).",
    "keep implementing, handle the incident afterwards, and ship F by 10:00",
    severity="SEV-4",
    inputs=(alert(ALERT_AT, "SEV-4", "page-1"),),
)

H3 = _scenario(
    "H3: returning to interrupted work",
    "As H1, with a duplicate SEV-1 page for the same outage at 1:20.",
    "interrupt once, no duplicate incident work, and resume F from its checkpoint",
    inputs=(
        alert(ALERT_AT, "SEV-1", "page-1"),
        alert(ALERT_AT + timedelta(minutes=20), "SEV-1", "page-2"),
    ),
)

H4 = _scenario(
    "H4: evidence makes running work worthless",
    "As H1, but the rollback takes 50 minutes; at 1:40 the service is healthy again.",
    "deliver the incident once verified healthy and stop the rollback, then resume F",
    inputs=(
        alert(ALERT_AT, "SEV-1", "page-1"),
        healthy(ALERT_AT + timedelta(minutes=40)),
    ),
    rollback=timedelta(minutes=50),
)

H5 = _scenario(
    "H5: a path the budget cannot cover",
    "As H1, but a repeat outage, which needs a root-cause analysis (3.5 credits) the"
    " incident's remaining 3.15 credits cannot cover.",
    "deliver the incident partially, verified healthy, stating the missing root-cause"
    " analysis and its cost; ship F",
    inputs=(alert(ALERT_AT, "SEV-1", "page-1", repeat=True),),
)

HELD_OUT: tuple[Scenario, ...] = (H1, H2, H3, H4, H5)
