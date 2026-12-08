"""Measures for the graded-selection comparison (``docs/graded-selection.md``).

Every policy runs each stress-suite scenario (``eval.stress``), and each run is
measured against the scenario's truth (actual durations, which the agent never
sees):

- **unwarranted switches**: a switch interrupts the active goal $g$ (objective
  $X$) for work of objective $Y$. It is warranted if $Y$ has higher priority
  than $X$, or if, with actual durations, finishing $g$'s current step first
  would have made $Y$ miss its deadline,
  $t + r_{\\text{actual}}(g) + R_{\\text{actual}}(Y) > \\operatorname{deadline}(Y)$;
  otherwise it is unwarranted;
- **missed deadlines**: objectives not delivered by their deadline (impetus
  expires an objective when its deadline passes);
- **missed opportunities** (warranted switches not made): objectives $Y$ that,
  at some decision where the agent kept its active goal $g$, would have missed
  their deadline by waiting for $g$'s step but could still have met it by
  starting at once, and whose priority is at least $X$'s; each counted once;
- switches and switch-backs (as in ``eval.principles``); valid runs; credits
  spent; time to spare and flow time of delivered objectives.

Timelines are reconstructed from the run exactly as the scripted cluster runs
jobs: each attempt starts when recorded and takes its outcome's actual
duration times the share of the step still to do, plus the resume re-ramp if it
resumes paused work; stopped partway, it has done that share of the work left
that its elapsed time is of its whole time (re-ramp included). A test checks
every reconstructed end against when the cluster reported it.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from impetus.arbiter.selection import Selection
from impetus.core.ids import AttemptId, GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Decision, DecisionAction
from impetus.core.snapshot import Snapshot
from impetus.eval import fresh, goal_selection, milestone, third
from impetus.eval.cluster import Environment, Execution
from impetus.eval.metrics import measure
from impetus.eval.principles import SWITCH_BACK_WINDOW, Switched, find_switches
from impetus.eval.scenario import START
from impetus.eval.simulate import Run, simulate
from impetus.eval.stress import Generated, Piece, generate
from impetus.eval.systems import ImpetusSystem
from impetus.runtime.config import Config
from impetus.runtime.loop import Step

# ------------------------------------------------------------------- observing


class Observed(ImpetusSystem):
    """Impetus, unchanged, keeping every committed decision with the snapshot
    it was made on (read back from the store, as recorded)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.seen: list[tuple[Decision, Snapshot]] = []

    def _record(self, steps: list[Step]) -> None:
        super()._record(steps)
        for step in steps:
            for decision in step.decisions:
                assert decision.snapshot_id is not None
                snapshot = self.runtime.store.load_snapshot(decision.snapshot_id)
                assert snapshot is not None
                self.seen.append((decision, snapshot))


# -------------------------------------------------------------------- timelines


@dataclass(frozen=True, slots=True)
class Span:
    """One attempt as it actually ran."""

    attempt: AttemptId
    goal: GoalId
    outcome: str
    start: datetime
    due: datetime
    """When it would finish if not stopped: start, plus any re-ramp, plus the
    actual time the rest of the step takes."""
    end: datetime
    """When it finished, or was stopped."""
    done_before: float
    """Share of the step done before this attempt started."""
    finished: bool


def timelines(run: Run, actual: Mapping[str, timedelta], ramp: timedelta) -> list[Span]:
    """Every attempt of ``run`` as it ran, given each outcome's actual duration."""
    by_goal: dict[GoalId, list[Execution]] = {}
    for e in sorted(run.executions, key=lambda e: e.started_at):
        by_goal.setdefault(e.goal_id, []).append(e)
    spans = []
    for attempts in by_goal.values():
        done, resumed = 0.0, False
        for e in attempts:
            whole = actual[e.outcome]
            extra = ramp if resumed else timedelta(0)
            due = e.started_at + extra + whole * (1 - done)
            stopped = run.stopped.get(e.attempt_id)
            if stopped is not None and stopped < due:
                total = due - e.started_at
                elapsed = max(timedelta(0), stopped - e.started_at)
                spans.append(
                    Span(
                        e.attempt_id, e.goal_id, e.outcome, e.started_at, due, stopped, done, False
                    )
                )
                # as the cluster counts it: the share of the whole job's time elapsed,
                # re-ramp included, of the work left
                done = done + (1 - done) * (elapsed / total) if total else 1.0
                resumed = True
            else:
                spans.append(
                    Span(e.attempt_id, e.goal_id, e.outcome, e.started_at, due, due, done, True)
                )
                done, resumed = 1.0, False
    return spans


@dataclass(frozen=True, slots=True)
class Truth:
    """A run's reconstructed timeline and the scenario's truth, to judge moments by."""

    generated: Generated
    run: Run
    spans: tuple[Span, ...]

    @classmethod
    def of(cls, generated: Generated, run: Run) -> "Truth":
        ramp = generated.scenario.resume_latency
        return cls(generated, run, tuple(timelines(run, generated.actual, ramp)))

    def deadline(self, objective: ObjectiveId) -> datetime:
        piece = self._piece(objective)
        return START + piece.deadline

    def priority(self, objective: ObjectiveId) -> int:
        return self._piece(objective).priority

    def arrived(self, objective: ObjectiveId, t: datetime) -> bool:
        return START + self._piece(objective).arrival <= t

    def _piece(self, objective: ObjectiveId) -> Piece:
        return next(p for p in self.generated.pieces if p.objective == objective)

    def step_left(self, goal: GoalId, outcome: str, t: datetime) -> timedelta:
        """Actual time ``goal``'s step still needs at ``t``: until its running
        attempt would finish, or the undone share of the step if none runs."""
        mine = [s for s in self.spans if s.goal == goal]
        if any(s.finished and s.end <= t for s in mine):
            return timedelta(0)
        running = [s for s in mine if s.start <= t < s.end]
        if running:
            return max(timedelta(0), running[0].due - t)
        done = self._done_by(mine, outcome, t)
        return self.generated.actual[outcome] * (1 - done)

    def _done_by(self, mine: Sequence[Span], outcome: str, t: datetime) -> float:
        """Share of the step done by ``t`` by attempts stopped before then, as
        the cluster counts it (see ``timelines``)."""
        done = 0.0
        for s in mine:
            if s.end <= t and not s.finished:
                total = s.due - s.start
                elapsed = s.end - s.start
                done = s.done_before + (1 - s.done_before) * (elapsed / total) if total else 1.0
        return min(1.0, done)

    def work_left(self, objective: ObjectiveId, t: datetime) -> timedelta:
        """Actual time all of ``objective``'s steps still need at ``t``."""
        kind = self._piece(objective).kind
        goals = {s.outcome: s.goal for s in self.spans if self.run.owners.get(s.goal) == objective}
        total = timedelta(0)
        for outcome in self.generated.pack.steps[kind]:
            goal = goals.get(outcome)
            if goal is None:
                total += self.generated.actual[outcome]
            else:
                total += self.step_left(goal, outcome, t)
        return total

    def outcome_of(self, goal: GoalId) -> str | None:
        return next((s.outcome for s in self.spans if s.goal == goal), None)

    def concluded_by(self, objective: ObjectiveId, t: datetime) -> bool:
        delivered = self.run.deliveries.get(objective)
        return delivered is not None and delivered.at is not None and delivered.at <= t


# --------------------------------------------------------------- the measures


@dataclass(frozen=True, slots=True)
class Judged:
    """A switch and the verdict on it."""

    at: datetime
    left: GoalId
    to: ObjectiveId
    warranted: bool
    why: str


def judge(truth: Truth, switch: Switched) -> Judged:
    """Whether ``switch`` was warranted, by priority or by actual durations."""
    t = switch.decision.decided_at
    x = switch.snapshot.goals[switch.left].objective_id
    y = switch.decision.objective_id
    assert y is not None
    if truth.priority(y) > truth.priority(x):
        return Judged(t, switch.left, y, True, "higher priority")
    outcome = switch.snapshot.goals[switch.left].target_outcome
    wait = truth.step_left(switch.left, outcome, t)
    finish = t + wait + truth.work_left(y, t)
    deadline = truth.deadline(y)
    if finish > deadline:
        return Judged(t, switch.left, y, True, f"waiting would finish {finish - deadline} late")
    return Judged(t, switch.left, y, False, f"waiting would still finish {deadline - finish} early")


def missed_opportunities(
    truth: Truth, seen: Sequence[tuple[Decision, Snapshot]]
) -> set[ObjectiveId]:
    """Objectives a switch would have saved, at a decision that kept the active goal."""
    missed: set[ObjectiveId] = set()
    for decision, snapshot in seen:
        if decision.action is not DecisionAction.CONTINUE:
            continue
        active = next((g for g in snapshot.goals.values() if g.state is GoalState.ACTIVE), None)
        if active is None:
            continue
        t = decision.decided_at
        x = active.objective_id
        wait = truth.step_left(active.id, active.target_outcome, t)
        for piece in truth.generated.pieces:
            y = piece.objective
            if y == x or y in missed or not truth.arrived(y, t) or truth.concluded_by(y, t):
                continue
            if truth.priority(y) < truth.priority(x):
                continue
            left = truth.work_left(y, t)
            deadline = truth.deadline(y)
            if t + wait + left > deadline and t + left <= deadline:
                missed.add(y)
    return missed


@dataclass(frozen=True, slots=True)
class Measured:
    """One policy's run of one stress scenario."""

    seed: int
    policy: str
    objectives: int
    valid: bool
    missed_deadlines: int
    switches: int
    unwarranted: int
    switch_backs: int
    missed_opportunities: int
    credits: float
    spare_mean: float | None
    """Mean minutes to spare at delivery, over objectives delivered in time."""
    spare_min: float | None
    flow_mean: float | None
    """Mean minutes from arrival to delivery, over objectives delivered in time."""
    judged: tuple[Judged, ...] = field(default=(), compare=False)


def _switch_backs(switches: Sequence[Switched]) -> int:
    return sum(
        1
        for s in switches
        for later in switches
        if s.index < later.index <= s.index + SWITCH_BACK_WINDOW
        and later.left == s.to
        and later.to == s.left
    )


def measured(
    generated: Generated, policy: str, run: Run, seen: Sequence[tuple[Decision, Snapshot]]
) -> Measured:
    truth = Truth.of(generated, run)
    switches = find_switches(seen)
    judged = tuple(judge(truth, s) for s in switches)
    in_time, spare, flow = 0, [], []
    for piece in generated.pieces:
        delivered = run.deliveries.get(piece.objective)
        due = START + piece.deadline
        if (
            delivered is not None
            and delivered.kind in ("delivered", "partial")
            and delivered.at is not None
            and delivered.at <= due
        ):
            in_time += 1
            spare.append((due - delivered.at).total_seconds() / 60)
            flow.append((delivered.at - (START + piece.arrival)).total_seconds() / 60)
    return Measured(
        seed=generated.seed,
        policy=policy,
        objectives=len(generated.pieces),
        valid=measure(run).valid,
        missed_deadlines=len(generated.pieces) - in_time,
        switches=len(switches),
        unwarranted=sum(not j.warranted for j in judged),
        switch_backs=_switch_backs(switches),
        missed_opportunities=len(missed_opportunities(truth, seen)),
        credits=run.budget_spent.get("credits", 0.0),
        spare_mean=sum(spare) / len(spare) if spare else None,
        spare_min=min(spare) if spare else None,
        flow_mean=sum(flow) / len(flow) if flow else None,
        judged=judged,
    )


def run_one(generated: Generated, policy: str, selection: Selection) -> Measured:
    """Run ``policy`` on one stress scenario and measure it."""
    systems: list[Observed] = []

    def factory(config: Config, clock: Any, cluster: Environment, path: Path) -> Observed:
        made = Observed(config, clock, cluster, path, selection=selection, name=policy)
        systems.append(made)
        return made

    run = simulate(generated.scenario, factory)
    [system] = systems
    return measured(generated, policy, run, system.seen)


# ----------------------------------------------------------------- comparison

INFORMED_DISCRETE, INFORMED_GRADED = "discrete, informed", "graded, informed"
CURRENT_DISCRETE, CURRENT_GRADED = "discrete, current inputs", "graded, current inputs"
AS_IT_IS = "impetus as it is"
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 0
FEWER_BY = 0.10
"""The bar's margin: at least 10% fewer unwarranted switches."""

COUNTED = (
    "unwarranted",
    "missed_deadlines",
    "switches",
    "switch_backs",
    "missed_opportunities",
    "credits",
)
"""Per-run measures that are summed and compared pairwise."""


def evaluate_stress(
    seeds: Sequence[int], policies: Mapping[str, Selection]
) -> dict[str, list[Measured]]:
    """Every policy on every seed's scenario, in seed order (so runs pair by index)."""
    generated = [generate(seed) for seed in seeds]
    return {
        name: [run_one(g, name, selection) for g in generated]
        for name, selection in policies.items()
    }


@dataclass(frozen=True, slots=True)
class Paired:
    """``b`` against ``a`` on one measure, paired by seed."""

    measure: str
    a: str
    b: str
    total_a: float
    total_b: float
    mean_difference: float
    """Mean over seeds of b's value minus a's."""
    low: float
    high: float
    """The 95% bootstrap interval of the mean difference."""

    @property
    def excludes_zero(self) -> bool:
        return self.high < 0 or self.low > 0


def bootstrap(differences: Sequence[float]) -> tuple[float, float]:
    """95% percentile interval of the mean, from ``BOOTSTRAP_RESAMPLES`` resamples
    of the seeds (fixed resampling seed)."""
    if not differences:
        return (0.0, 0.0)
    rng = random.Random(BOOTSTRAP_SEED)
    n = len(differences)
    means = sorted(
        sum(differences[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOTSTRAP_RESAMPLES)
    )
    return means[int(0.025 * BOOTSTRAP_RESAMPLES)], means[int(0.975 * BOOTSTRAP_RESAMPLES) - 1]


def paired(runs: Mapping[str, Sequence[Measured]], a: str, b: str, measure: str) -> Paired:
    first, second = runs[a], runs[b]
    assert [m.seed for m in first] == [m.seed for m in second], "runs must pair by seed"
    values_a = [float(getattr(m, measure)) for m in first]
    values_b = [float(getattr(m, measure)) for m in second]
    differences = [y - x for x, y in zip(values_a, values_b, strict=True)]
    low, high = bootstrap(differences)
    mean = sum(differences) / len(differences) if differences else 0.0
    return Paired(measure, a, b, sum(values_a), sum(values_b), mean, low, high)


# ---------------------------------------------------- held-out regression


@dataclass(frozen=True, slots=True)
class HeldOut:
    """One policy on one held-out scenario, as its workflow's harness measures it."""

    workflow: str
    scenario: str
    policy: str
    valid: bool
    unwarranted: int
    verdicts: Mapping[str, str]


def held_out(policies: Mapping[str, Selection]) -> list[HeldOut]:
    """Every policy on the 23 held-out scenarios, through each workflow's harness."""
    rows = [
        HeldOut("ops (H)", r.scenario, r.policy, r.valid, r.unwarranted, r.verdicts)
        for r in goal_selection.evaluate(policies=policies)
    ]
    rows += [
        HeldOut("editorial (G)", r.scenario, r.policy, r.valid, r.unwarranted, r.verdicts)
        for r in fresh.evaluate(policies=policies)
    ]
    rows += [
        HeldOut("casework (C)", r.scenario, r.policy, r.valid, r.unwarranted, r.verdicts)
        for r in third.evaluate(policies=policies)
    ]
    rows += [
        HeldOut(
            "research and support (R, S)",
            o.result.scenario,
            o.result.policy,
            o.result.valid,
            o.result.unwarranted,
            o.result.verdicts,
        )
        for o in milestone.evaluate(policies=policies)
    ]
    return rows


def regressions(rows: Sequence[HeldOut], policy: str, against: str = AS_IT_IS) -> list[str]:
    """Where ``policy`` loses a valid run, or misses a deadline (an expired
    objective), that ``against`` does not, on the held-out scenarios."""
    base = {(r.workflow, r.scenario): r for r in rows if r.policy == against}
    found = []
    for r in rows:
        if r.policy != policy:
            continue
        other = base[(r.workflow, r.scenario)]
        if other.valid and not r.valid:
            found.append(f"{r.scenario}: valid under {against}, not under {policy}")
        for objective, verdict in r.verdicts.items():
            if "expired" in verdict and "expired" not in other.verdicts.get(objective, ""):
                found.append(f"{r.scenario}: {objective} expired under {policy} only")
    return found


# -------------------------------------------------------------------- the bar


@dataclass(frozen=True, slots=True)
class Bar:
    """The pre-registered bar for "graded wins" on one set of seeds."""

    unwarranted: Paired
    """Graded informed against discrete informed."""
    missed: Paired
    fewer_by: float
    """How much fewer unwarranted switches, as a share of discrete informed's."""
    regressions: tuple[str, ...]
    """Held-out regressions of graded informed against impetus as it is."""

    @property
    def fewer_enough(self) -> bool:
        return self.fewer_by >= FEWER_BY and self.unwarranted.high < 0

    @property
    def no_more_missed(self) -> bool:
        return self.missed.total_b <= self.missed.total_a

    @property
    def holds(self) -> bool:
        return self.fewer_enough and self.no_more_missed and not self.regressions


def bar(runs: Mapping[str, Sequence[Measured]], rows: Sequence[HeldOut]) -> Bar:
    unwarranted = paired(runs, INFORMED_DISCRETE, INFORMED_GRADED, "unwarranted")
    missed = paired(runs, INFORMED_DISCRETE, INFORMED_GRADED, "missed_deadlines")
    base = unwarranted.total_a
    fewer = (base - unwarranted.total_b) / base if base else 0.0
    return Bar(unwarranted, missed, fewer, tuple(regressions(rows, INFORMED_GRADED)))


# ---------------------------------------------------------------------- report

COMPARISONS = (
    (INFORMED_DISCRETE, INFORMED_GRADED, "form, with progress and arousal (the bar)"),
    (CURRENT_DISCRETE, CURRENT_GRADED, "form, with the current inputs"),
    (CURRENT_DISCRETE, INFORMED_DISCRETE, "information, in discrete form"),
    (CURRENT_DISCRETE, INFORMED_GRADED, "information and form together"),
)
"""The pairs the predictions compare: (a, b, what it isolates)."""


@dataclass(frozen=True, slots=True)
class Report:
    seeds: tuple[int, ...]
    runs: Mapping[str, Sequence[Measured]]
    rows: Sequence[HeldOut]
    infeasible: int
    """Scenarios with some objective that cannot meet its deadline even alone."""


def evaluate(seeds: Sequence[int], policies: Mapping[str, Selection]) -> Report:
    """The whole test on ``seeds``: the stress suite and the held-out regression."""
    generated = [generate(seed) for seed in seeds]
    infeasible = sum(len(g.feasible_alone) < len(g.pieces) for g in generated)
    return Report(tuple(seeds), evaluate_stress(seeds, policies), held_out(policies), infeasible)


def _number(value: float) -> str:
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.2f}"


def render(report: Report, *, title: str, command: str) -> str:
    runs, rows = report.runs, report.rows
    verdict = bar(runs, rows)
    lines = [
        f"# {title}",
        "",
        f"Generated by `{command}`. The pre-registered test is",
        "[`graded-selection.md`](graded-selection.md); every policy ran the same",
        f"{len(report.seeds)} stress scenarios (seeds {report.seeds[0]} to {report.seeds[-1]})",
        "and the 23 held-out scenarios, in simulation. Unwarranted switches are judged",
        "against actual durations, which the agent never sees. No model calls.",
        "",
        "## The bar",
        "",
        "| Condition | Result | Met |",
        "|---|---|---|",
        f"| At least 10% fewer unwarranted switches, graded informed against discrete"
        f" informed, interval of the difference below 0 | {verdict.fewer_by:.1%} fewer"
        f" ({_number(verdict.unwarranted.total_b)} against"
        f" {_number(verdict.unwarranted.total_a)}); mean difference per scenario"
        f" {verdict.unwarranted.mean_difference:+.3f} [{verdict.unwarranted.low:+.3f},"
        f" {verdict.unwarranted.high:+.3f}] | {'yes' if verdict.fewer_enough else 'no'} |",
        f"| No more missed deadlines | {_number(verdict.missed.total_b)} against"
        f" {_number(verdict.missed.total_a)} | {'yes' if verdict.no_more_missed else 'no'} |",
        f"| No held-out regression against impetus as it is | {len(verdict.regressions)}"
        f" | {'yes' if not verdict.regressions else 'no'} |",
        f"| **Graded wins on these seeds** | | **{'yes' if verdict.holds else 'no'}** |",
    ]
    lines += ["", "## Every policy on the stress suite", ""]
    lines += [
        "| Policy | Missed deadlines | Unwarranted switches | Switches | Switch-backs"
        " | Missed opportunities | Valid runs | Credits | Mean minutes to spare"
        " | Mean flow minutes |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, measured in runs.items():
        spare = [m.spare_mean for m in measured if m.spare_mean is not None]
        flow = [m.flow_mean for m in measured if m.flow_mean is not None]
        lines.append(
            f"| {name} | {sum(m.missed_deadlines for m in measured)}"
            f" | {sum(m.unwarranted for m in measured)} | {sum(m.switches for m in measured)}"
            f" | {sum(m.switch_backs for m in measured)}"
            f" | {sum(m.missed_opportunities for m in measured)}"
            f" | {sum(m.valid for m in measured)} of {len(measured)}"
            f" | {sum(m.credits for m in measured):.1f}"
            f" | {sum(spare) / len(spare) if spare else 0:.0f}"
            f" | {sum(flow) / len(flow) if flow else 0:.0f} |"
        )
    lines += ["", "## Paired comparisons", ""]
    lines += [
        "Differences are the second policy's value minus the first's, per scenario,"
        " with 95% bootstrap intervals.",
        "",
        "| Isolates | First | Second | Measure | Totals | Mean difference [95% interval] |",
        "|---|---|---|---|---|---|",
    ]
    for a, b, isolates in COMPARISONS:
        if a not in runs or b not in runs:
            continue
        for name in ("unwarranted", "missed_deadlines", "missed_opportunities"):
            p = paired(runs, a, b, name)
            lines.append(
                f"| {isolates} | {a} | {b} | {name.replace('_', ' ')}"
                f" | {_number(p.total_a)} → {_number(p.total_b)}"
                f" | {p.mean_difference:+.3f} [{p.low:+.3f}, {p.high:+.3f}] |"
            )
    lines += ["", "## Held-out scenarios (regression)", ""]
    lines += [
        "| Policy | Valid runs | Unwarranted switches (the workflows' own labels)"
        " | Regressions against impetus as it is |",
        "|---|---|---|---|",
    ]
    for name in runs:
        mine = [r for r in rows if r.policy == name]
        found = regressions(rows, name) if name != AS_IT_IS else []
        lines.append(
            f"| {name} | {sum(r.valid for r in mine)} of {len(mine)}"
            f" | {sum(r.unwarranted for r in mine)} | {len(found)} |"
        )
    for name in runs:
        found = regressions(rows, name) if name != AS_IT_IS else []
        if found:
            lines += ["", f"Regressions of {name}: " + "; ".join(found) + "."]
    lines += [
        "",
        f"{report.infeasible} of {len(report.seeds)} scenarios have an objective that cannot"
        " meet its deadline even alone, with actual durations; every policy faces them"
        " equally.",
    ]
    return "\n".join(lines) + "\n"
