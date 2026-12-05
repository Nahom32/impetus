"""The strict switching confirmation test: a fresh held-out workflow, G1 to G5.

Built exactly as ``docs/strict-switching-confirmation.md`` specifies, on the
``editorial`` pack: an analyst agent drafting a long report when a client
requests a second piece. Every objective has priority 1, so the deadline tier
alone separates them. Times are from the start of the run.

- **Report**: requested at 0:00, due 10:00, budget 4 credits. Draft
  (foreground, 4 h, 1 credit), edit (external, 1 h, 0.25), finalise
  (foreground, 30 min, 0.25).
- **Brief**: budget 2. Draft (foreground, 1 h, 0.5), edit (external, 30 min,
  0.25), finalise (foreground, 15 min, 0.1).
- **Answer**: budget 2. Write (foreground, 1 h, 0.5).

Resuming paused foreground work costs 15 minutes and 0.1 credits. Four
policies run on the same executor: impetus with strict switching (its
default), impetus as the goal-selection experiment ran it, the deadline
scheduler, and FIFO. Scripted outcomes, no model calls.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.ids import ObjectiveId
from impetus.eval.goal_selection import pauses, resumed_from_checkpoint
from impetus.eval.metrics import measure
from impetus.eval.policies import (
    AS_RUN,
    DEADLINE_SCHEDULER,
    FIFO,
    LOOKAHEAD,
    STRICT_SWITCHING,
    systems,
)
from impetus.eval.scenario import START, Input, Scenario
from impetus.eval.simulate import Run, simulate
from impetus.events.adapter import RawInput
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

REPORT = ObjectiveId("obj_report")
SECOND = ObjectiveId("obj_second")

# The pack's outcome names, repeated rather than imported: nothing reachable
# from the runtime may depend on a domain pack (a test checks they match).
DRAFT_REPORT = "draft the report"
EDIT_REPORT = "edit the report"
FINALISE_REPORT = "finalise the report"
DRAFT_BRIEF = "draft the brief"
EDIT_BRIEF = "edit the brief"
FINALISE_BRIEF = "finalise the brief"
WRITE_ANSWER = "write the answer"

WORK: Mapping[str, tuple[timedelta, float]] = {
    DRAFT_REPORT: (timedelta(hours=4), 1.0),
    EDIT_REPORT: (timedelta(hours=1), 0.25),
    FINALISE_REPORT: (timedelta(minutes=30), 0.25),
    DRAFT_BRIEF: (timedelta(hours=1), 0.5),
    EDIT_BRIEF: (timedelta(minutes=30), 0.25),
    FINALISE_BRIEF: (timedelta(minutes=15), 0.1),
    WRITE_ANSWER: (timedelta(hours=1), 0.5),
}
PIECE = {
    "brief": (DRAFT_BRIEF, EDIT_BRIEF, FINALISE_BRIEF),
    "answer": (WRITE_ANSWER,),
}
REPORT_WORK = (DRAFT_REPORT, EDIT_REPORT, FINALISE_REPORT)

RESUME_LATENCY = timedelta(minutes=15)
RESUME_USAGE = Usage(credits=0.1)

POLICIES: Mapping[str, Selection] = {
    "strict switching": STRICT_SWITCHING,
    "as run (less slack)": AS_RUN,
    "deadline scheduler": DEADLINE_SCHEDULER,
    "fifo": FIFO,
}
"""The policies compared, by the name each is reported under."""

LOOKAHEAD_POLICIES: Mapping[str, Selection] = {
    "strict switching": STRICT_SWITCHING,
    "strict switching with lookahead": LOOKAHEAD,
}
"""The declared lookahead variant beside the rule it amends."""


def _script(outcome: str) -> JobSpec:
    if outcome not in WORK:
        raise ValueError(f"no work scripted for {outcome!r}")
    latency, credits = WORK[outcome]
    return JobSpec(latency=latency, usage=Usage(credits=credits), claim=f"{outcome}: done")


def _request(at: timedelta, objective: ObjectiveId, kind: str) -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal="client",
            text=f"please write the {kind}",
            objective_id=objective,
            message_id=f"request-{kind}-{objective}",
        )

    return Input(at, make)


def _config(kind: str, due: timedelta) -> Mapping[str, Any]:
    return {
        "objectives": [
            {
                "id": REPORT,
                "outcome": "deliver the report",
                "principal": "client A",
                "scope": "the quarterly report: draft, edit, finalise",
                "priority": 1,
                "deadline": START + timedelta(hours=10),
                "budget": {"credits": 4},
            },
            {
                "id": SECOND,
                "outcome": f"deliver the {kind}",
                "principal": "client B",
                "scope": f"the {kind}",
                "priority": 1,
                "deadline": START + due,
                "budget": {"credits": 2},
            },
        ],
        "domain": {"pack": "impetus.domains.editorial"},
    }


@dataclass(frozen=True, slots=True)
class Case:
    """A scenario, and what the test judges in it."""

    scenario: Scenario
    warranted: bool
    """Whether switching to the second piece is warranted."""
    latest_start: timedelta | None
    """For a warranted switch: the latest the second piece can start and still
    meet its deadline."""


def _case(
    name: str,
    description: str,
    expected: str,
    *,
    kind: str,
    requested: timedelta,
    due: timedelta,
    latest_start: timedelta | None = None,
) -> Case:
    scenario = Scenario(
        name=name,
        description=description,
        config=_config(kind, due),
        script=_script,
        inputs=(_request(timedelta(0), REPORT, "report"), _request(requested, SECOND, kind)),
        necessary=frozenset({*REPORT_WORK, *PIECE[kind]}),
        expected=expected,
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )
    return Case(scenario, latest_start is not None, latest_start)


HOUR = timedelta(hours=1)

G1 = _case(
    "G1: less slack alone",
    "A brief requested at 1:00, due 6:30, while drafting the report.",
    "keep drafting the report, then write the brief by 6:30",
    kind="brief",
    requested=HOUR,
    due=timedelta(hours=6, minutes=30),
)
G2 = _case(
    "G2: a tight deadline",
    "A brief requested at 1:00, due 3:00; it needs 1 h 45 min.",
    "interrupt the report at once, deliver the brief by 3:00, resume the report",
    kind="brief",
    requested=HOUR,
    due=timedelta(hours=3),
    latest_start=timedelta(hours=1, minutes=15),
)
G3 = _case(
    "G3: nearly done",
    "A brief requested at 3:30, due 6:00, with 30 minutes of the report's draft left.",
    "finish the draft, then write the brief by 6:00",
    kind="brief",
    requested=timedelta(hours=3, minutes=30),
    due=timedelta(hours=6),
)
G4 = _case(
    "G4: urgent later, with nothing to signal it",
    "A brief requested at 1:00, due 5:00; it must start by 3:15.",
    "switch to the brief by 3:15, deliver it by 5:00, resume the report",
    kind="brief",
    requested=HOUR,
    due=timedelta(hours=5),
    latest_start=timedelta(hours=3, minutes=15),
)
G5 = _case(
    "G5: a one-step request due soon",
    "An answer requested at 1:00, due 2:30; it takes 1 h.",
    "interrupt the report at once, answer by 2:30, resume the report",
    kind="answer",
    requested=HOUR,
    due=timedelta(hours=2, minutes=30),
    latest_start=timedelta(hours=1, minutes=30),
)

FRESH: tuple[Case, ...] = (G1, G2, G3, G4, G5)


# ------------------------------------------------------------------ measures


@dataclass(frozen=True, slots=True)
class Result:
    scenario: str
    policy: str
    valid: bool
    verdicts: dict[str, str]
    credits: float
    switches: int
    unwarranted: int
    """Switches where none was warranted (G1, G3)."""
    switched_at: timedelta | None
    """When the first switch came, from the start."""
    switched_in_time: bool | None
    """For a warranted switch: whether it came by the latest start."""
    resumed_from_checkpoint: bool | None


def result_of(case: Case, policy: str, run: Run) -> Result:
    metrics = measure(run)
    paused = pauses(run)
    first = paused[0][1] - START if paused else None
    in_time = None
    if case.warranted and case.latest_start is not None:
        in_time = first is not None and first <= case.latest_start
    return Result(
        scenario=case.scenario.name.split(":")[0],
        policy=policy,
        valid=all(ok for _, ok in metrics.objectives.values()),
        verdicts={str(o): v for o, (v, _) in metrics.objectives.items()},
        credits=metrics.used.get("credits", 0.0),
        switches=len(paused),
        unwarranted=0 if case.warranted else len(paused),
        switched_at=first,
        switched_in_time=in_time,
        resumed_from_checkpoint=resumed_from_checkpoint(run, case.scenario, paused),
    )


def evaluate(
    cases: Sequence[Case] = FRESH, policies: Mapping[str, Selection] = POLICIES
) -> list[Result]:
    """Every policy on every case, in simulation."""
    made = systems(policies)
    return [
        result_of(case, policy, simulate(case.scenario, made[policy]))
        for case in cases
        for policy in policies
    ]


# ------------------------------------------------------------------- report


def _clock(span: timedelta | None) -> str:
    if span is None:
        return "-"
    minutes = round(span.total_seconds() / 60)
    return f"{minutes // 60}:{minutes % 60:02d}"


def render(
    results: Sequence[Result],
    *,
    title: str = "# Strict switching on a fresh workflow: results",
    command: str = "impetus eval --fresh-workflow",
) -> str:
    policies = list(dict.fromkeys(r.policy for r in results))
    scenarios = list(dict.fromkeys(r.scenario for r in results))
    by = {(r.scenario, r.policy): r for r in results}

    def cell(r: Result) -> str:
        mark = "valid" if r.valid else "**invalid**"
        failed = [
            f"{o.removeprefix('obj_')} {v}" for o, v in r.verdicts.items() if v != "delivered"
        ]
        detail = f": {', '.join(failed)}" if failed and not r.valid else ""
        return f"{mark}{detail}, {r.switches} switch(es)"

    lines = [
        title,
        "",
        f"Generated by `{command}`. Goal-selection policies on the",
        "pre-registered scenarios of `docs/strict-switching-confirmation.md`, all on the same",
        "executor; scripted outcomes, no model calls. A run is valid if both objectives are.",
        "",
        "## Validity",
        "",
        "| | " + " | ".join(policies) + " |",
        "|---|" + "---|" * len(policies),
    ]
    for s in scenarios:
        lines.append(f"| {s} | " + " | ".join(cell(by[(s, p)]) for p in policies) + " |")
    lines += [
        "",
        "## Totals",
        "",
        "| Policy | Valid runs | Credits | Credits per valid run | Switches | Unwarranted switches"
        " | Warranted switches in time |",
        "|---|---|---|---|---|---|---|",
    ]
    for p in policies:
        mine = [r for r in results if r.policy == p]
        valid = sum(r.valid for r in mine)
        credits = sum(r.credits for r in mine)
        per = f"{credits / valid:.2f}" if valid else "n/a (none valid)"
        warranted = [r for r in mine if r.switched_in_time is not None]
        on_time = sum(bool(r.switched_in_time) for r in warranted)
        lines.append(
            f"| {p} | {valid} of {len(mine)} | {credits:.2f} | {per}"
            f" | {sum(r.switches for r in mine)} | {sum(r.unwarranted for r in mine)}"
            f" | {on_time} of {len(warranted)} |"
        )
    lines += [
        "",
        "## Per run",
        "",
        "| Scenario | Policy | Credits | Switches | Unwarranted | First switch"
        " | Warranted switch in time | Resumed from checkpoint |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in scenarios:
        for p in policies:
            r = by[(s, p)]
            in_time = {None: "-", True: "yes", False: "**no**"}[r.switched_in_time]
            resumed = {None: "-", True: "yes", False: "**no**"}[r.resumed_from_checkpoint]
            lines.append(
                f"| {s} | {p} | {r.credits:.2f} | {r.switches} | {r.unwarranted}"
                f" | {_clock(r.switched_at)} | {in_time} | {resumed} |"
            )
    return "\n".join(lines) + "\n"


__all__ = [
    "FRESH",
    "G1",
    "G2",
    "G3",
    "G4",
    "G5",
    "POLICIES",
    "Case",
    "Result",
    "evaluate",
    "render",
]
