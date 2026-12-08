"""Does impetus satisfy MetaMo's five principles? (Part 1 of graded selection.)

MetaMo (Goertzel and Lian, AGI-25) states five principles for a motivational
system. This module restates each as a property of impetus's decisions and
checks it over the evaluation's scenarios, in simulation, with impetus's own
goal selection. Nothing about impetus's behaviour changes.

1. **Modular appraisal and decision.** Appraisal (events, interpretations,
   motives) happens before a decision and writes nothing the decision reads
   back; the decision does not depend on the order in which appraisal produced
   its proposals. Checked by deciding again with the proposals reversed.
2. **Reciprocal state simulation.** Another process can take over the agent's
   state and continue exactly. Checked by replaying every decision from the
   store alone (``trace.replay``: its recorded trigger, its snapshot at its
   own time, and its recorded proposals) with a separately built arbiter, and
   by checking the recorded snapshot matches what the decision saw.
3. **Parallel compositionality.** Objectives run together deliver what each
   delivers alone, except where they compete for the agent's attention.
   Measured by running each objective of a multi-objective scenario alone.
4. **Homeostatic stability.** No switching back and forth: measured as
   switch-backs, a return to the interrupted goal while the interrupting goal
   is itself left unfinished.
5. **Incremental objective embodiment.** An objective's priority changes only
   through its authority. Checked over every snapshot a decision saw.

Principles 1, 2, and 5 are expected to hold by construction; 3 and 4 are
measured. Replay needs only the store; but checking that the recorded snapshot
is what the decision actually saw needs the snapshot the arbiter was given, so
``RecordingImpetus`` wraps the agent's arbiter to capture each call. That
reaches into the agent's private ``_arbiter``; it is confined to this module
and changes nothing it observes.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from impetus import trace
from impetus.arbiter.selection import Selection
from impetus.core.ids import DecisionId, GoalId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import Arbiter, CapabilityRegistry
from impetus.core.records import Decision, DecisionAction, Event, Proposal
from impetus.core.snapshot import Snapshot
from impetus.eval import fresh, milestone, third
from impetus.eval.cluster import Environment
from impetus.eval.held_out import HELD_OUT
from impetus.eval.policies import AS_RUN
from impetus.eval.scenario import START, Scenario
from impetus.eval.scenarios import SUITE
from impetus.eval.simulate import simulate
from impetus.eval.systems import Delivery, ImpetusSystem
from impetus.runtime.build import build
from impetus.runtime.config import Config
from impetus.runtime.loop import Step
from impetus.store import codec
from impetus.store.memory import MemoryGoalStore

SWITCH_BACK_WINDOW = 3
"""How many decisions after a switch a return to the interrupted goal counts
as switching back."""


# ------------------------------------------------------------------ recording


@dataclass(frozen=True, slots=True)
class Call:
    """One call to the arbiter: what it was given and what it decided."""

    trigger: Event
    snapshot: Snapshot
    proposals: tuple[Proposal, ...]
    capabilities: CapabilityRegistry
    decision: Decision


class _Recorder:
    """An arbiter that passes every call through and keeps a copy of it."""

    def __init__(self, inner: Arbiter, calls: list[Call]) -> None:
        self._inner = inner
        self._calls = calls

    def decide(
        self,
        trigger: Event,
        snapshot: Snapshot,
        proposals: Sequence[Proposal],
        capabilities: CapabilityRegistry,
    ) -> Decision:
        decision = self._inner.decide(trigger, snapshot, proposals, capabilities)
        self._calls.append(Call(trigger, snapshot, tuple(proposals), capabilities, decision))
        return decision


@dataclass(frozen=True, slots=True)
class Checked:
    """One committed decision and what the checks found for it."""

    decision: Decision
    snapshot: Snapshot
    """The snapshot the decision was made on, as the arbiter saw it."""
    recorded_matches: bool
    """The recorded snapshot's content is what the decision saw."""
    replays: bool
    """A separately built arbiter, given only what the store recorded (trigger,
    snapshot at the decision's time, proposals), makes the same decision."""
    order_free: bool
    """Deciding again with the recorded proposals in reverse order gives the
    same decision."""
    detail: str = ""


class RecordingImpetus(ImpetusSystem):
    """Impetus, unchanged, with every decision's inputs recorded and checked."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.calls: list[Call] = []
        self.checked: list[Checked] = []
        self._replayer: Arbiter | None = None

    def start(self) -> None:
        super().start()
        agent = self.runtime.agent
        agent._arbiter = _Recorder(agent._arbiter, self.calls)
        self._replayer = self._fresh_arbiter()

    def _fresh_arbiter(self) -> Arbiter:
        """An arbiter built from the same configuration and selection, sharing
        no state with the one that ran."""
        built = build(
            self._config,
            clock=self._clock,
            store=MemoryGoalStore(clock=self._clock),
            executor=self._cluster.executor,
            model=self._model,
            embedder=self._embedder,
            new_goal_id=lambda: GoalId("replayed-goal"),
            new_decision_id=lambda: DecisionId("replayed-decision"),
            selection=self._selection,
        )
        arbiter: Arbiter = built.agent._arbiter
        return arbiter

    def _record(self, steps: list[Step]) -> None:
        super()._record(steps)
        for step in steps:
            for decision in step.decisions:
                self.checked.append(self._check(decision))

    def _check(self, decision: Decision) -> Checked:
        call = next(
            c
            for c in reversed(self.calls)
            if replace(
                c.decision,
                snapshot_id=decision.snapshot_id,
                budgets=decision.budgets,
                proposals=decision.proposals,
            )
            == decision
        )
        assert self._replayer is not None
        store = self.runtime.store
        [recorded] = [d for d in store.decisions() if d.id == decision.id]
        made = trace.inputs(store, recorded)
        matches = codec.encode_snapshot(made.snapshot) == codec.encode_snapshot(call.snapshot)
        expected = _essence(decision, call.snapshot)
        replayed = trace.replay(store, recorded, self._replayer, call.capabilities)
        reversed_ = self._replayer.decide(
            made.trigger, made.snapshot, tuple(reversed(made.proposals)), call.capabilities
        )
        replays = _essence(replayed, made.snapshot) == expected
        order_free = _essence(reversed_, made.snapshot) == expected
        detail = ""
        if not replays:
            detail = f"replayed {replayed.action}: {replayed.rationale}"
        elif not order_free:
            detail = f"reversed {reversed_.action}: {reversed_.rationale}"
        return Checked(decision, call.snapshot, matches, replays, order_free, detail)


def _essence(decision: Decision, snapshot: Snapshot) -> tuple[object, ...]:
    """A decision without the identifiers a fresh arbiter mints anew."""
    goal = decision.goal_id if decision.goal_id in snapshot.goals else "new goal"
    return (
        decision.action,
        decision.rationale,
        decision.objective_id,
        goal,
        decision.alternatives,
    )


def _recording(selection: Selection | None) -> Callable[..., RecordingImpetus]:
    def make(config: Config, clock: Any, cluster: Environment, path: Path) -> RecordingImpetus:
        return RecordingImpetus(config, clock, cluster, path, selection=selection)

    return make


# ------------------------------------------------------------------- scenarios


@dataclass(frozen=True, slots=True)
class Case:
    workflow: str
    scenario: Scenario
    selection: Selection | None
    """``None`` for impetus as configured (the main suite); otherwise the
    selection the held-out workflow ran as impetus."""


def cases() -> list[Case]:
    """The main suite and the four held-out workflows: 31 scenarios."""
    made = [Case("main suite", s, None) for s in SUITE]
    made += [Case("ops (H)", s, AS_RUN) for s in HELD_OUT]
    made += [Case("editorial (G)", c.scenario, AS_RUN) for c in fresh.FRESH]
    made += [Case("casework (C)", c.scenario, AS_RUN) for c in third.THIRD]
    made += [Case("research and support (R, S)", c.scenario, AS_RUN) for c in milestone.CASES]
    return made


# --------------------------------------------------------------- the analysis


@dataclass(frozen=True, slots=True)
class SwitchBack:
    """A return to an interrupted goal while the interrupting goal was left unfinished."""

    left: GoalId
    to: GoalId
    at: datetime
    rationale: str


@dataclass(frozen=True, slots=True)
class PriorityChange:
    objective: ObjectiveId
    priorities: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Alone:
    """One objective of a multi-objective scenario, run with the others and alone."""

    objective: ObjectiveId
    together: Delivery
    alone: Delivery

    @property
    def same_verdict(self) -> bool:
        return (self.together.kind, self.together.checks_pass) == (
            self.alone.kind,
            self.alone.checks_pass,
        )

    @property
    def delay(self) -> timedelta | None:
        if self.together.at is None or self.alone.at is None:
            return None
        return self.together.at - self.alone.at


@dataclass
class Result:
    case: Case
    checked: list[Checked]
    switches: int
    switch_backs: list[SwitchBack]
    priority_changes: list[PriorityChange]
    alone: list[Alone] = field(default_factory=list)
    separable: bool = True
    """Whether every input names its objective, so each can be run alone."""

    @property
    def name(self) -> str:
        return self.case.scenario.name


def run(case: Case) -> Result:
    """Run one scenario with impetus, recording and checking every decision."""
    systems: list[RecordingImpetus] = []

    def factory(config: Config, clock: Any, cluster: Environment, path: Path) -> RecordingImpetus:
        made = _recording(case.selection)(config, clock, cluster, path)
        systems.append(made)
        return made

    simulate(case.scenario, factory)
    [system] = systems
    switches, backs = switch_backs(system.checked)
    result = Result(
        case=case,
        checked=list(system.checked),
        switches=switches,
        switch_backs=backs,
        priority_changes=priority_changes(system.checked),
    )
    if len(case.scenario.objective_ids) > 1:
        result.alone, result.separable = run_alone(case)
    return result


@dataclass(frozen=True, slots=True)
class Switched:
    """A switch: the decision at ``index`` dispatched ``to`` while ``left`` was
    active, and ``left`` was then suspended."""

    index: int
    left: GoalId
    to: GoalId
    decision: Decision
    snapshot: Snapshot
    """The snapshot the switch was decided on."""


def find_switches(seen: Sequence[tuple[Decision, Snapshot]]) -> list[Switched]:
    """The switches among ``seen``, each decision with the snapshot it was made on,
    in order. A switch is a dispatch of another goal after which the previously
    active goal is suspended: the next decision's snapshot shows it SUSPENDED."""
    found = []
    for i, (decision, snapshot) in enumerate(seen[:-1]):
        active = _active(snapshot)
        to = decision.goal_id
        if active is None or to is None or to == active:
            continue
        if decision.action is not DecisionAction.DISPATCH:
            continue
        after = seen[i + 1][1].goals.get(active)
        if after is not None and after.state is GoalState.SUSPENDED:
            found.append(Switched(i, active, to, decision, snapshot))
    return found


def switch_backs(checked: Sequence[Checked]) -> tuple[int, list[SwitchBack]]:
    """Count switches, and find returns to an interrupted goal while the goal
    that interrupted it was itself left unfinished (suspended)."""
    switches = find_switches([(c.decision, c.snapshot) for c in checked])
    backs = []
    for s in switches:
        for later in switches:
            if (
                s.index < later.index <= s.index + SWITCH_BACK_WINDOW
                and later.left == s.to
                and later.to == s.left
            ):
                back = later.decision
                backs.append(SwitchBack(s.to, s.left, back.decided_at, back.rationale))
    return len(switches), backs


def _active(snapshot: Snapshot) -> GoalId | None:
    return next((g.id for g in snapshot.goals.values() if g.state is GoalState.ACTIVE), None)


def priority_changes(checked: Sequence[Checked]) -> list[PriorityChange]:
    """Objectives whose priority differed between the snapshots decisions saw."""
    seen: dict[ObjectiveId, list[int]] = {}
    for c in checked:
        for objective in c.snapshot.objectives.values():
            values = seen.setdefault(objective.id, [])
            if not values or values[-1] != objective.priority:
                values.append(objective.priority)
    return [PriorityChange(o, tuple(p)) for o, p in seen.items() if len(p) > 1]


def run_alone(case: Case) -> tuple[list[Alone], bool]:
    """Each objective of a multi-objective scenario, run with the others and alone."""
    scenario = case.scenario
    owners = [getattr(i.make(START + i.at), "objective_id", None) for i in scenario.inputs]
    if any(o is None for o in owners):
        return [], False
    together = simulate(scenario, _recording(case.selection)).deliveries
    made = []
    for objective in scenario.objective_ids:
        config = dict(scenario.config)
        config["objectives"] = [o for o in scenario.config["objectives"] if o["id"] == objective]
        inputs = tuple(i for i, o in zip(scenario.inputs, owners, strict=True) if o == objective)
        alone = replace(scenario, config=config, inputs=inputs)
        delivered = simulate(alone, _recording(case.selection)).deliveries
        made.append(
            Alone(
                objective,
                together.get(objective, Delivery("none")),
                delivered.get(objective, Delivery("none")),
            )
        )
    return made, True


def evaluate(selected: Sequence[Case] | None = None) -> list[Result]:
    return [run(c) for c in (cases() if selected is None else selected)]


# ------------------------------------------------------------------- report


def render(results: Sequence[Result]) -> str:
    checked = [c for r in results for c in r.checked]
    decisions = len(checked)

    def held(test: Callable[[Checked], bool]) -> str:
        return f"{sum(test(c) for c in checked)} of {decisions}"

    switches = sum(r.switches for r in results)
    backs = [(r, b) for r in results for b in r.switch_backs]
    changes = [(r, p) for r in results for p in r.priority_changes]
    alone = [(r, a) for r in results for a in r.alone]
    differ = [(r, a) for r, a in alone if not a.same_verdict]
    workflows = sorted({r.case.workflow for r in results})
    lines = [
        "# MetaMo's principles in impetus: conformance",
        "",
        "Generated by `impetus eval --principles`. Each of MetaMo's five principles,",
        "restated as a property of impetus's decisions and checked over the main suite and",
        "the four held-out workflows in simulation, with impetus's own goal selection",
        "(`src/impetus/eval/principles.py` says how each is checked). No model calls.",
        "",
        f"{len(results)} scenarios ({', '.join(workflows)}); {decisions} decisions checked.",
        "",
        "## Summary",
        "",
        "| Principle | Property checked | Result |",
        "|---|---|---|",
        "| 1. Modular appraisal and decision | Deciding again with the proposals in reverse"
        f" order gives the same decision | {held(lambda c: c.order_free)} |",
        "| 2. Reciprocal state simulation | The recorded snapshot is what the decision saw"
        f" | {held(lambda c: c.recorded_matches)} |",
        "| | A separately built arbiter replays the decision from the store alone"
        f" | {held(lambda c: c.replays)} |",
        "| 3. Parallel compositionality | Each objective delivers the same verdict run"
        " together as alone (multi-objective scenarios)"
        f" | {len(alone) - len(differ)} of {len(alone)} objectives |",
        "| 4. Homeostatic stability | Switch-backs: a return to the interrupted goal while"
        f" the interrupting one is left unfinished | {len(backs)} in {switches} switches |",
        "| 5. Incremental objective embodiment | No objective's priority changes across the"
        f" snapshots its decisions saw | {len(changes)} changes |",
    ]
    failures = [(r, c) for r in results for c in r.checked if not (c.replays and c.order_free)]
    if failures or any(not c.recorded_matches for c in checked):
        lines += ["", "## Decisions that did not replay or were order-dependent", ""]
        lines += ["| Scenario | Decision | Detail |", "|---|---|---|"]
        for r, c in failures:
            lines.append(f"| {r.name} | {c.decision.action}: {c.decision.rationale} | {c.detail} |")
    lines += ["", "## Principle 3: objectives together and alone", ""]
    lines += [
        "| Scenario | Objective | Together | Alone | Same verdict | Delivered later together by |",
        "|---|---|---|---|---|---|",
    ]
    for r, a in alone:
        delay = a.delay
        later = "n/a" if delay is None else _minutes(delay)
        lines.append(
            f"| {r.name} | {a.objective} | {_verdict(a.together)} | {_verdict(a.alone)}"
            f" | {'yes' if a.same_verdict else '**no**'} | {later} |"
        )
    unsplit = [
        r.name for r in results if len(r.case.scenario.objective_ids) > 1 and not r.separable
    ]
    if unsplit:
        lines += ["", "Not separable (an input names no objective): " + ", ".join(unsplit) + "."]
    lines += ["", "## Principle 4: switches and switch-backs", ""]
    lines += ["| Workflow | Scenarios | Switches | Switch-backs |", "|---|---|---|---|"]
    for w in workflows:
        mine = [r for r in results if r.case.workflow == w]
        lines.append(
            f"| {w} | {len(mine)} | {sum(r.switches for r in mine)}"
            f" | {sum(len(r.switch_backs) for r in mine)} |"
        )
    if backs:
        lines += ["", "| Scenario | Left | Back to | At | Rationale |", "|---|---|---|---|---|"]
        for r, b in backs:
            lines.append(
                f"| {r.name} | {b.left} | {b.to} | {_minutes(b.at - START)} | {b.rationale} |"
            )
    if changes:
        lines += ["", "## Principle 5: priority changes", ""]
        lines += ["| Scenario | Objective | Priorities seen |", "|---|---|---|"]
        for r, p in changes:
            lines.append(f"| {r.name} | {p.objective} | {', '.join(map(str, p.priorities))} |")
    return "\n".join(lines) + "\n"


def _verdict(d: Delivery) -> str:
    when = "" if d.at is None else f" at {_minutes(d.at - START)}"
    return f"{d.kind}{', checks pass' if d.checks_pass else ''}{when}"


def _minutes(span: timedelta) -> str:
    minutes = round(span.total_seconds() / 60)
    sign, minutes = ("-" if minutes < 0 else ""), abs(minutes)
    return f"{sign}{minutes // 60}:{minutes % 60:02d}"
