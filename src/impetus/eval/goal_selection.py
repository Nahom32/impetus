"""The goal-selection experiment: three policies on the held-out scenarios.

Runs FIFO, the deadline scheduler, and impetus (``eval.policies``) on H1 to
H5 (``eval.held_out``), all on the same executor, and measures what
``docs/goal-selection-experiment.md`` pre-registers, from what the executor
actually ran:

- **valid**: every objective delivered within budget, its checks passing or,
  for a partial delivery, its gaps stated;
- **credits**: what the run's jobs cost, and the cost per valid run;
- **switches**: foreground work paused so other work could run;
- **unwarranted switches**: any switch in H2, where the incident had hours of
  slack; in H3, an interruption at the duplicate page, or incident work run
  twice;
- **alert to switch**: how long after the alert the first switch came;
- **resumed from checkpoint**: whether paused work continued where it stopped
  rather than starting over;
- **spent after worthless** (H4): credits the rollback used after the incident
  was verified healthy at 1:55.

The run is deterministic: scripted outcomes, no model calls.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from impetus.arbiter.selection import Selection
from impetus.eval.held_out import ALERT_AT, HELD_OUT, MITIGATE, TRIAGE
from impetus.eval.metrics import measure
from impetus.eval.policies import POLICIES, systems
from impetus.eval.scenario import START, Scenario
from impetus.eval.simulate import Run, simulate

DUPLICATE_PAGE = ALERT_AT + timedelta(minutes=20)
VERIFIED_HEALTHY = ALERT_AT + timedelta(minutes=55)
"""In H4, when ``verify`` (1:40 to 1:55) confirms the service healthy."""


@dataclass(frozen=True, slots=True)
class Result:
    scenario: str
    policy: str
    valid: bool
    verdicts: dict[str, str]
    """Each objective's verdict."""
    delivered: dict[str, datetime | None]
    """When each objective was concluded."""
    credits: float
    switches: int
    unwarranted: int
    alert_to_switch: timedelta | None
    resumed_from_checkpoint: bool | None
    """``None`` when nothing was paused."""
    spent_after_worthless: float
    sample: int = 0
    """Which sample of a repeated (live) run; 0 in simulation."""


def _pauses(run: Run) -> list[tuple[str, datetime]]:
    """Attempts stopped and then resumed by a later attempt of the same goal,
    with when each was stopped."""
    paused = [
        (e.attempt_id, run.stopped[e.attempt_id])
        for e in run.executions
        if e.attempt_id in run.stopped
        and any(o.goal_id == e.goal_id and o.started_at > e.started_at for o in run.executions)
    ]
    return sorted(paused, key=lambda p: p[1])


def _resumed_from_checkpoint(
    run: Run, scenario: Scenario, pauses: Sequence[tuple[str, datetime]]
) -> bool | None:
    """Whether every paused goal's work was done once: all its attempts together
    cost the whole work plus one re-ramp per resumption, and no more, as they
    would not if a resumed attempt had started over. ``None`` if nothing was
    paused."""
    paused = {e.goal_id for e in run.executions if e.attempt_id in dict(pauses)}
    if not paused:
        return None
    ramp = scenario.resume_usage["credits"]
    for goal in paused:
        attempts = [e for e in run.executions if e.goal_id == goal]
        whole = scenario.script(attempts[0].outcome).usage["credits"]
        spent = sum(e.usage["credits"] for e in attempts)
        if spent > whole + ramp * (len(attempts) - 1) + 1e-9:
            return False
    return True


def _spent_after_worthless(run: Run, scenario: Scenario) -> float:
    if not scenario.name.startswith("H4"):
        return 0.0
    rollback = next((e for e in run.executions if e.outcome == MITIGATE), None)
    if rollback is None:
        return 0.0  # never started
    spec = scenario.script(MITIGATE)
    ended = run.stopped.get(rollback.attempt_id, rollback.started_at + spec.latency)
    worthless_from = START + VERIFIED_HEALTHY
    if ended <= worthless_from:
        return 0.0
    share = (ended - worthless_from) / spec.latency
    return spec.usage["credits"] * share


def _unwarranted(run: Run, scenario: Scenario, pauses: Sequence[tuple[str, datetime]]) -> int:
    if scenario.name.startswith("H2"):
        return len(pauses)
    if scenario.name.startswith("H3"):
        at_duplicate = sum(1 for _, at in pauses if at == START + DUPLICATE_PAGE)
        extra_triage = max(0, sum(1 for e in run.executions if e.outcome == TRIAGE) - 1)
        return at_duplicate + extra_triage
    return 0


def result_of(
    scenario: Scenario,
    policy: str,
    run: Run,
    *,
    verdicts: Mapping[str, tuple[str, bool]] | None = None,
) -> Result:
    """Measure one run. ``verdicts`` overrides each objective's verdict and
    validity (a judge's, say); by default they are the evaluation's own."""
    metrics = measure(run)
    judged = dict(verdicts) if verdicts is not None else dict(metrics.objectives)
    pauses = _pauses(run)
    first = pauses[0][1] - (START + ALERT_AT) if pauses else None
    return Result(
        scenario=scenario.name.split(":")[0],
        policy=policy,
        valid=all(ok for _, ok in judged.values()),
        verdicts={o: verdict for o, (verdict, _) in judged.items()},
        delivered={str(o): d.at for o, d in run.deliveries.items()},
        credits=metrics.used.get("credits", 0.0),
        switches=len(pauses),
        unwarranted=_unwarranted(run, scenario, pauses),
        alert_to_switch=first,
        resumed_from_checkpoint=_resumed_from_checkpoint(run, scenario, pauses),
        spent_after_worthless=_spent_after_worthless(run, scenario),
    )


def evaluate(
    scenarios: Sequence[Scenario] = HELD_OUT, policies: Mapping[str, Selection] = POLICIES
) -> list[Result]:
    """Every policy on every scenario, in simulation."""
    made = systems(policies)
    return [
        result_of(scenario, policy, simulate(scenario, made[policy]))
        for scenario in scenarios
        for policy in policies
    ]


# ------------------------------------------------------------------- report


def _clock(at: datetime | None) -> str:
    if at is None:
        return "-"
    minutes = round((at - START).total_seconds() / 60)
    return f"{minutes // 60}:{minutes % 60:02d}"


def _verdict(result: Result) -> str:
    feature, incident = result.verdicts["obj_feature"], result.verdicts["obj_incident"]
    mark = "valid" if result.valid else "**invalid**"
    return f"{mark}: feature {feature}, incident {incident}"


INTRO = (
    "Generated by `impetus eval --goal-selection`. Three goal-selection policies on the\n"
    "held-out scenarios of `docs/goal-selection-experiment.md`, all on the same executor;\n"
    "scripted outcomes, no model calls. A run is valid if both objectives are."
)


VARIANTS_INTRO = (
    "Generated by `impetus eval --goal-selection --variants`. Impetus beside its declared\n"
    "variants (`docs/goal-selection-experiment.md`) on the held-out scenarios, on the same\n"
    "executor; scripted outcomes, no model calls. A run is valid if both objectives are."
)


def render(
    results: Sequence[Result],
    *,
    title: str = "# Goal-selection experiment: results",
    intro: str = INTRO,
    heading: str = "##",
) -> str:
    policies = list(dict.fromkeys(r.policy for r in results))
    scenarios = list(dict.fromkeys(r.scenario for r in results))
    by = {(r.scenario, r.policy): r for r in results}
    lines = [
        title,
        "",
        *([intro, ""] if intro else []),
        f"{heading} Validity",
        "",
        "| | " + " | ".join(policies) + " |",
        "|---|" + "---|" * len(policies),
    ]
    for s in scenarios:
        lines.append(f"| {s} | " + " | ".join(_verdict(by[(s, p)]) for p in policies) + " |")
    lines += [
        "",
        f"{heading} Totals",
        "",
        "| Policy | Valid runs | Credits | Credits per valid run | Switches"
        " | Unwarranted switches |",
        "|---|---|---|---|---|---|",
    ]
    for p in policies:
        mine = [r for r in results if r.policy == p]
        valid = sum(r.valid for r in mine)
        credits = sum(r.credits for r in mine)
        per = f"{credits / valid:.2f}" if valid else "n/a (none valid)"
        switches = sum(r.switches for r in mine)
        unwarranted = sum(r.unwarranted for r in mine)
        lines.append(
            f"| {p} | {valid} of {len(mine)} | {credits:.2f} | {per} | {switches} | {unwarranted} |"
        )
    lines += [
        "",
        f"{heading} Per run",
        "",
        "| Scenario | Policy | Feature delivered | Incident concluded | Credits | Switches"
        " | Unwarranted | Alert to first switch | Resumed from checkpoint |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for s in scenarios:
        for p in policies:
            r = by[(s, p)]
            switch = "-" if r.alert_to_switch is None else _minutes(r.alert_to_switch)
            resumed = {None: "-", True: "yes", False: "**no**"}[r.resumed_from_checkpoint]
            lines.append(
                f"| {s} | {p} | {_clock(r.delivered['obj_feature'])}"
                f" | {_clock(r.delivered['obj_incident'])} | {r.credits:.2f} | {r.switches}"
                f" | {r.unwarranted} | {switch} | {resumed} |"
            )
    h4 = [by[("H4", p)] for p in policies if ("H4", p) in by]
    if h4:
        lines += [
            "",
            f"{heading} H4: work spent after it became worthless",
            "",
            "Credits the rollback used after the incident was verified healthy at 1:55.",
            "",
            "| Policy | Spent after worthless |",
            "|---|---|",
            *(f"| {r.policy} | {r.spent_after_worthless:.2f} |" for r in h4),
        ]
    return "\n".join(lines) + "\n"


def _minutes(span: timedelta) -> str:
    return f"{round(span.total_seconds() / 60)} min"
