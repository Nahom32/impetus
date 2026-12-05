"""The lookahead rule's test on a third held-out workflow, C1 to C5.

Built exactly as ``docs/lookahead-third-workflow.md`` specifies, on the
``casework`` pack: a paralegal agent researching a filing when a client
requests a motion or a letter. Every objective has priority 1. Times are from
the start of the run.

- **Filing**: requested at 0:00, due 10:00 (7:15 in C2), budget 5 credits.
  Research (foreground, 3 h, 1 credit), draft (foreground, 2 h, 1), partner
  review (external, 1 h, 0.25), file (external, 15 min, 0.25).
- **Motion**: budget 2. Draft (foreground, 45 min, 0.4), review (external,
  45 min, 0.2), file (external, 15 min, 0.1).
- **Letter**: budget 1. Write (foreground, 30 min, 0.3).

Resuming paused foreground work costs 15 minutes and 0.1 credits. The
measures and report are the fresh workflow's (``eval.fresh``).
"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval.fresh import Case, Result, render, result_of
from impetus.eval.policies import AS_RUN, DEADLINE_SCHEDULER, FIFO, LOOKAHEAD, STRICT_SWITCHING
from impetus.eval.policies import systems as _systems
from impetus.eval.scenario import START, Input, Scenario
from impetus.eval.simulate import simulate
from impetus.events.adapter import RawInput
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

FILING = ObjectiveId("obj_filing")

# The pack's outcome names, repeated rather than imported: nothing reachable
# from the runtime may depend on a domain pack (a test checks they match).
WORK: Mapping[str, tuple[timedelta, float]] = {
    "research the filing": (timedelta(hours=3), 1.0),
    "draft the filing": (timedelta(hours=2), 1.0),
    "have the filing reviewed": (timedelta(hours=1), 0.25),
    "file the filing": (timedelta(minutes=15), 0.25),
    "draft the motion": (timedelta(minutes=45), 0.4),
    "have the motion reviewed": (timedelta(minutes=45), 0.2),
    "file the motion": (timedelta(minutes=15), 0.1),
    "write the letter": (timedelta(minutes=30), 0.3),
}
BUDGET = {"filing": 5, "motion": 2, "letter": 1}

RESUME_LATENCY = timedelta(minutes=15)
RESUME_USAGE = Usage(credits=0.1)

POLICIES: Mapping[str, Selection] = {
    "lookahead": LOOKAHEAD,
    "strict": STRICT_SWITCHING,
    "as run (less slack)": AS_RUN,
    "deadline scheduler": DEADLINE_SCHEDULER,
    "fifo": FIFO,
}
"""The policies compared, by the name each is reported under. ``LOOKAHEAD``
is impetus's default at the time of the test."""


def _script(outcome: str) -> JobSpec:
    if outcome not in WORK:
        raise ValueError(f"no work scripted for {outcome!r}")
    latency, credits = WORK[outcome]
    return JobSpec(latency=latency, usage=Usage(credits=credits), claim=f"{outcome}: done")


def _request(at: timedelta, objective: ObjectiveId, kind: str) -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal="client",
            text=f"please prepare the {kind}",
            objective_id=objective,
            message_id=f"request-{objective}",
        )

    return Input(at, make)


def _objective(oid: ObjectiveId, kind: str, due: timedelta) -> Mapping[str, Any]:
    return {
        "id": oid,
        "outcome": f"deliver the {kind}",
        "principal": "client",
        "scope": f"the {kind}",
        "priority": 1,
        "deadline": START + due,
        "budget": {"credits": BUDGET[kind]},
    }


def _case(
    name: str,
    description: str,
    expected: str,
    *,
    requests: Sequence[tuple[str, str, timedelta, timedelta]],
    filing_due: timedelta = timedelta(hours=10),
    latest_start: timedelta | None = None,
) -> Case:
    """``requests``: (objective id, kind, when requested, due) for each piece
    besides the filing."""
    objectives = [_objective(FILING, "filing", filing_due)]
    inputs = [_request(timedelta(0), FILING, "filing")]
    needed = {o for o in WORK if o.endswith("the filing") or o.endswith("filing reviewed")}
    for oid, kind, at, due in requests:
        objectives.append(_objective(ObjectiveId(oid), kind, due))
        inputs.append(_request(at, ObjectiveId(oid), kind))
        needed |= {o for o in WORK if kind in o}
    scenario = Scenario(
        name=name,
        description=description,
        config={"objectives": objectives, "domain": {"pack": "impetus.domains.casework"}},
        script=_script,
        inputs=tuple(inputs),
        necessary=frozenset(needed),
        expected=expected,
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )
    return Case(scenario, latest_start is not None, latest_start)


HOUR = timedelta(hours=1)


def _hm(hours: int, minutes: int = 0) -> timedelta:
    return timedelta(hours=hours, minutes=minutes)


C1 = _case(
    "C1: two requests that each look safe",
    "Two motions requested at 1:00, A due 3:30 and B due 3:40.",
    "switch by 1:10; draft A, then B while A is reviewed; A by 3:30, B by 3:40",
    requests=(
        ("obj_motion_a", "motion", HOUR, _hm(3, 30)),
        ("obj_motion_b", "motion", HOUR, _hm(3, 40)),
    ),
    latest_start=_hm(1, 10),
)
C2 = _case(
    "C2: running work that looks more urgent than it is",
    "The filing due 7:15; a letter requested at 1:00, due 1:55.",
    "interrupt the research by 1:25, letter by 1:55, filing by 7:15",
    requests=(("obj_letter", "letter", HOUR, _hm(1, 55)),),
    filing_due=_hm(7, 15),
    latest_start=_hm(1, 25),
)
C3 = _case(
    "C3: less slack, not threatened",
    "A motion requested at 1:00, due 6:00.",
    "keep the research, then the motion by 6:00, and the filing by 10:00",
    requests=(("obj_motion", "motion", HOUR, _hm(6)),),
)
C4 = _case(
    "C4: a tight motion",
    "A motion requested at 1:00, due 3:00.",
    "interrupt at once, motion by 3:00, resume the filing",
    requests=(("obj_motion", "motion", HOUR, _hm(3)),),
    latest_start=HOUR,
)
C5 = _case(
    "C5: urgent later, with nothing to signal it",
    "A motion requested at 1:00, due 4:30; it must start by 2:45.",
    "switch by 2:45, motion by 4:30, resume the filing",
    requests=(("obj_motion", "motion", HOUR, _hm(4, 30)),),
    latest_start=_hm(2, 45),
)

THIRD: tuple[Case, ...] = (C1, C2, C3, C4, C5)


def evaluate(
    cases: Sequence[Case] = THIRD, policies: Mapping[str, Selection] = POLICIES
) -> list[Result]:
    """Every policy on every case, in simulation."""
    made = _systems(policies)
    return [
        result_of(case, policy, simulate(case.scenario, made[policy]))
        for case in cases
        for policy in policies
    ]


def report(results: Sequence[Result]) -> str:
    return render(
        results,
        title="# The lookahead rule on a third workflow: results",
        command="impetus eval --third-workflow",
    ).replace("`docs/strict-switching-confirmation.md`", "`docs/lookahead-third-workflow.md`")


__all__ = ["C1", "C2", "C3", "C4", "C5", "POLICIES", "THIRD", "WORK", "evaluate", "report"]
