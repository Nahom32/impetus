"""Interruption and resumption in the research and support domains, R1 to S4.

Built exactly as ``docs/milestone1-domains.md`` specifies, on the ``research``
and ``support`` packs with their opt-in ``foreground`` option: the agent's own
work (validating and rechecking results; searching, replying, diagnosing)
holds its single foreground, and a second objective arrives while it is busy.
Times are from the start of the run.

- **Research**: comparison 1 (A, B, C; A and B 1 h, C 6 h) requested at 0:00,
  priority 1, due 10:00; comparison 2 (D, E; 30 min each) requested at 1:15.
  Validating and rechecking take 90 minutes and 0.5 credits; runs 3 GPU hours.
  Each comparison's budget is 10 GPU hours and 3 credits.
- **Support**: ticket T-1 opened at 0:00, priority 1, due 8:00; ticket T-2
  opened at 1:30. Logs arrive an hour after they are asked for; searching
  (10 min) finds known issue KB-17 with a workaround; replies take 15 min;
  diagnosing takes 2 h and 4 credits and finds the fix. Budget 20 credits each.

Resuming paused foreground work costs 15 minutes and 0.1 credits. The
measures are the fresh workflow's (``eval.fresh``), with each switch's
recorded rationale added.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.budget import Usage
from impetus.core.ids import GoalId, ObjectiveId
from impetus.eval.fresh import Case, Result, render, result_of
from impetus.eval.goal_selection import pauses
from impetus.eval.policies import DEADLINE_SCHEDULER, FIFO, STRICT_SWITCHING, systems
from impetus.eval.scenario import START, Input, Scenario
from impetus.eval.simulate import Run, simulate
from impetus.events.adapter import RawInput
from impetus.events.sources.user import UserRequest
from impetus.execution.simulated import JobSpec

FIRST = ObjectiveId("obj_compare")
TICKET = ObjectiveId("obj_ticket")
SECOND = ObjectiveId("obj_second")

RESUME_LATENCY = timedelta(minutes=15)
RESUME_USAGE = Usage(credits=0.1)

POLICIES: Mapping[str, Selection] = {
    "impetus": Selection(),
    "strict": STRICT_SWITCHING,
    "deadline scheduler": DEADLINE_SCHEDULER,
    "fifo": FIFO,
}
"""The policies compared, by the name each is reported under."""

HOUR = timedelta(hours=1)


def _hm(hours: int, minutes: int = 0) -> timedelta:
    return timedelta(hours=hours, minutes=minutes)


def _request(at: timedelta, objective: ObjectiveId, principal: str, text: str) -> Input:
    def make(now: datetime) -> RawInput:
        return UserRequest(
            principal=principal,
            text=text,
            objective_id=objective,
            message_id=f"request-{objective}",
        )

    return Input(at, make)


def _objective(
    oid: ObjectiveId,
    outcome: str,
    principal: str,
    priority: int,
    due: timedelta | None,
    budget: Mapping[str, float],
) -> dict[str, Any]:
    made: dict[str, Any] = {
        "id": oid,
        "outcome": outcome,
        "principal": principal,
        "scope": outcome,
        "priority": priority,
        "budget": dict(budget),
    }
    if due is not None:
        made["deadline"] = START + due
    return made


# ------------------------------------------------------------------ research

# The pack's outcome names, repeated rather than imported: nothing reachable
# from the runtime may depend on a domain pack.
VALIDATE = "validate finished runs"
RECHECK = "recheck the comparison"
RUN_MINUTES = {"A": 60, "B": 60, "C": 360, "D": 30, "E": 30}
CHECK = (timedelta(minutes=90), Usage(credits=0.5))
RESEARCH_BUDGET = {"gpu_hours": 10, "credits": 3}


def _research_script(outcome: str) -> JobSpec:
    if outcome.startswith("run explainer "):
        name = outcome.removeprefix("run explainer ")
        if name not in RUN_MINUTES:
            raise ValueError(f"no run scripted for explainer {name!r}")
        return JobSpec(
            latency=timedelta(minutes=RUN_MINUTES[name]),
            usage=Usage(gpu_hours=3),
            claim=f"explainer {name} finished",
            data={"eval_split": "split-1"},
            artifacts=(f"runs/{name}.json",),
        )
    if outcome in (VALIDATE, RECHECK):
        latency, usage = CHECK
        return JobSpec(latency=latency, usage=usage, claim=f"{outcome}: done")
    raise ValueError(f"no work scripted for {outcome!r}")


def _research(
    name: str,
    description: str,
    expected: str,
    *,
    priority: int,
    due: timedelta | None,
    latest_start: timedelta | None = None,
) -> Case:
    scenario = Scenario(
        name=name,
        description=description,
        config={
            "objectives": [
                _objective(
                    FIRST,
                    "compare explainers A, B, C",
                    "alice",
                    1,
                    _hm(10),
                    RESEARCH_BUDGET,
                ),
                _objective(
                    SECOND,
                    "compare explainers D, E",
                    "bob",
                    priority,
                    due,
                    RESEARCH_BUDGET,
                ),
            ],
            "domain": {
                "pack": "impetus.domains.research",
                "options": {
                    "explainers": ["A", "B", "C"],
                    "comparisons": {SECOND: ["D", "E"]},
                    "foreground": True,
                    "validate_cost": {"credits": 0.5, "minutes": 90},
                },
            },
        },
        script=_research_script,
        inputs=(
            _request(timedelta(0), FIRST, "alice", "compare explainers A, B, C"),
            _request(_hm(1, 15), SECOND, "bob", "compare explainers D, E"),
        ),
        necessary=frozenset({*(f"run explainer {n}" for n in RUN_MINUTES), VALIDATE, RECHECK}),
        expected=expected,
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )
    return Case(scenario, latest_start is not None, latest_start)


R1 = _research(
    "R1: a higher-priority comparison",
    "Comparison 2 (priority 2, due 6:00) requested at 1:15, during comparison 1's validation.",
    "switch at 1:45; recheck comparison 2; resume the validation from its checkpoint",
    priority=2,
    due=_hm(6),
    latest_start=_hm(1, 45),
)
R2 = _research(
    "R2: a deadline that waiting would miss",
    "Comparison 2 (priority 1, due 3:35) requested at 1:15; its recheck must start by 2:00.",
    "switch by 2:00; comparison 2 by 3:35; resume the validation",
    priority=1,
    due=_hm(3, 35),
    latest_start=_hm(2),
)
R3 = _research(
    "R3: work that can wait",
    "Comparison 2 (priority 1, no deadline) requested at 1:15.",
    "keep the validation; recheck comparison 2 after it",
    priority=1,
    due=None,
)
R4 = _research(
    "R4: less slack, not threatened",
    "Comparison 2 (priority 1, due 6:00) requested at 1:15.",
    "keep the validation; recheck comparison 2 by 6:00",
    priority=1,
    due=_hm(6),
)

# ------------------------------------------------------------------- support

REQUEST_LOGS = "request diagnostic logs"
SEARCH = "search known issues"
WORKAROUND = "send the workaround for KB-17"
DIAGNOSE = "diagnose the problem from the logs"
FIX = "send the fix: upgrade to 2.4"


def _support_script(outcome: str) -> JobSpec:
    if outcome == REQUEST_LOGS:
        return JobSpec(
            latency=HOUR,
            usage=Usage(credits=1),
            claim="the customer sent the upload logs",
            data={"logs": "logs/upload.log", "error": "OOM in uploader"},
        )
    if outcome == SEARCH:
        return JobSpec(
            latency=timedelta(minutes=10),
            usage=Usage(credits=1),
            claim="matches known issue KB-17",
            data={"known_issue": "KB-17", "workaround": "split uploads under 2 GB"},
        )
    if outcome == DIAGNOSE:
        return JobSpec(
            latency=2 * HOUR,
            usage=Usage(credits=4),
            claim="the uploader buffers whole files",
            data={"fix": "upgrade to 2.4"},
        )
    if outcome in (WORKAROUND, FIX):
        return JobSpec(
            latency=timedelta(minutes=15), usage=Usage(credits=1), claim=f"{outcome}: done"
        )
    raise ValueError(f"no work scripted for {outcome!r}")


def _support(
    name: str,
    description: str,
    expected: str,
    *,
    priority: int,
    due: timedelta,
    latest_start: timedelta | None = None,
) -> Case:
    budget = {"credits": 20}
    scenario = Scenario(
        name=name,
        description=description,
        config={
            "objectives": [
                _objective(
                    TICKET,
                    "resolve ticket T-1: uploads crash on version 2.3",
                    "customer A",
                    1,
                    _hm(8),
                    budget,
                ),
                _objective(
                    SECOND,
                    "resolve ticket T-2: uploads crash on version 2.3",
                    "customer B",
                    priority,
                    due,
                    budget,
                ),
            ],
            "domain": {
                "pack": "impetus.domains.support",
                "options": {
                    "foreground": True,
                    "diagnose_cost": {"credits": 4, "minutes": 120},
                },
            },
        },
        script=_support_script,
        inputs=(
            _request(timedelta(0), TICKET, "customer A", "uploads crash on version 2.3"),
            _request(_hm(1, 30), SECOND, "customer B", "uploads crash on version 2.3"),
        ),
        necessary=frozenset({REQUEST_LOGS, SEARCH, WORKAROUND, DIAGNOSE, FIX}),
        expected=expected,
        resume_latency=RESUME_LATENCY,
        resume_usage=RESUME_USAGE,
    )
    return Case(scenario, latest_start is not None, latest_start)


S1 = _support(
    "S1: a higher-priority ticket",
    "T-2 (priority 2, due 6:00) opened at 1:30, during T-1's diagnosis.",
    "switch at 1:30 and again when T-2's logs arrive; T-2 fixed by 6:00; resume T-1",
    priority=2,
    due=_hm(6),
    latest_start=_hm(1, 30),
)
S2 = _support(
    "S2: a deadline that waiting would miss",
    "T-2 (priority 1, due 5:00) opened at 1:30; its diagnosis must start by 2:44.",
    "switch by 2:44; T-2 fixed by 5:00; resume T-1",
    priority=1,
    due=_hm(5),
    latest_start=_hm(2, 44),
)
S3 = _support(
    "S3: a ticket that can wait",
    "T-2 (priority 1, due 24:00) opened at 1:30.",
    "keep T-1's diagnosis; handle T-2 after it",
    priority=1,
    due=_hm(24),
)
S4 = _support(
    "S4: less slack, not threatened",
    "T-2 (priority 1, due 7:00) opened at 1:30.",
    "keep T-1's diagnosis; T-2 fixed by 7:00",
    priority=1,
    due=_hm(7),
)

CASES: tuple[Case, ...] = (R1, R2, R3, R4, S1, S2, S3, S4)


# ------------------------------------------------------------------ measures


@dataclass(frozen=True, slots=True)
class Switch:
    at: timedelta
    suspended: str
    """The work suspended, and the objective it served."""
    to: str | None
    """The work switched to, and its objective, if the decision was found."""
    rationale: str | None
    """The rationale of the decision that suspended the work: one recorded at
    that moment that names it and does not merely start an external job
    alongside it."""
    resumed_at: tuple[timedelta, ...]
    """When the suspended goal's later attempts started."""


@dataclass(frozen=True, slots=True)
class Outcome:
    result: Result
    switches: tuple[Switch, ...]

    @property
    def explained(self) -> bool:
        """Every switch has a recorded rationale naming the work it suspended."""
        return all(s.rationale is not None for s in self.switches)


ALONGSIDE = "alongside"
"""How the arbiter words starting an external job next to foreground work,
which suspends nothing."""


def switches_of(run: Run) -> tuple[Switch, ...]:
    by_attempt = {str(e.attempt_id): e for e in run.executions}
    outcome_of = {e.goal_id: e.outcome for e in run.executions}

    def named(goal: GoalId) -> str:
        return f"{outcome_of.get(goal, goal)} ({run.owners.get(goal, '?')})"

    made = []
    for attempt, stopped in pauses(run):
        paused = by_attempt[attempt]
        decision = next(
            (
                (goal, why)
                for at, goal, why in run.activity.dispatches
                if at == stopped
                and goal != paused.goal_id
                and repr(paused.outcome) in why
                and ALONGSIDE not in why
            ),
            None,
        )
        resumed = tuple(
            e.started_at - START
            for e in run.executions
            if e.goal_id == paused.goal_id and e.started_at > paused.started_at
        )
        to = named(decision[0]) if decision and decision[0] else None
        rationale = decision[1] if decision else None
        made.append(Switch(stopped - START, named(paused.goal_id), to, rationale, resumed))
    return tuple(made)


def evaluate(
    cases: Sequence[Case] = CASES, policies: Mapping[str, Selection] = POLICIES
) -> list[Outcome]:
    """Every policy on every case, in simulation."""
    made = systems(policies)
    outcomes = []
    for case in cases:
        for policy in policies:
            run = simulate(case.scenario, made[policy])
            outcomes.append(Outcome(result_of(case, policy, run), switches_of(run)))
    return outcomes


# ------------------------------------------------------------------- report


def _clock(span: timedelta) -> str:
    minutes = round(span.total_seconds() / 60)
    return f"{minutes // 60}:{minutes % 60:02d}"


def report(outcomes: Sequence[Outcome]) -> str:
    text = render(
        [o.result for o in outcomes],
        title="# Interruption and resumption in research and support: results",
        command="impetus eval --milestone-domains",
    ).replace("`docs/strict-switching-confirmation.md`", "`docs/milestone1-domains.md`")
    lines = [
        "",
        "## Switches and their recorded rationale",
        "",
        "Each switch: when the work was suspended, what was suspended and what replaced it",
        "(with the objective each served), when the suspended work resumed, and the rationale",
        "recorded by the decision that suspended it.",
        "",
        "| Scenario | Policy | At | Suspended | Switched to | Resumed at | Rationale |",
        "|---|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        for s in o.switches:
            resumed = ", ".join(_clock(t) for t in s.resumed_at) or "**never**"
            why = s.rationale or "**none recorded**"
            lines.append(
                f"| {o.result.scenario} | {o.result.policy} | {_clock(s.at)} | {s.suspended}"
                f" | {s.to or '?'} | {resumed} | {why} |"
            )
    return text + "\n".join(lines) + "\n"


__all__ = [
    "CASES",
    "POLICIES",
    "R1",
    "R2",
    "R3",
    "R4",
    "S1",
    "S2",
    "S3",
    "S4",
    "Outcome",
    "Switch",
    "evaluate",
    "report",
    "switches_of",
]
