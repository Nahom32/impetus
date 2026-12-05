"""The main loop: event → store → motives → arbiter → commitment → execution.

Each input is normalized and applied exactly once. If it is worth reconsidering
what to do, the agent then deliberates in one transaction: a cancellation is
carried out, the commitment manager brings goals up to date (``review``), the
motives propose, the arbiter decides on the snapshot recorded for the trace,
and the commitment manager applies the decision with the same proposals. A
decision that settles work without starting any (say, a woken goal turns out
to be done already) leaves the next step open, so the arbiter is asked again,
up to ``max_rounds`` times, on the same transaction. Only after that commits
are new dispatch requests sent, and executor reports come back as events that
go round the same loop.

Interpreters, when configured, run after an event is applied and its
deliberation has committed, so a slow or failing interpreter never holds up
the raw event; what they find is recorded as observations, which are
deliberated on in turn.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from impetus.commitment.manager import Commitment, CommitmentManager
from impetus.commitment.session import Transition
from impetus.core.ids import ObjectiveId
from impetus.core.lifecycle import TERMINAL_STATES
from impetus.core.protocols import (
    Arbiter,
    CapabilityRegistry,
    Clock,
    DeliveryCheck,
    GoalStore,
    Interpreter,
    RemainingWork,
)
from impetus.core.records import Decision, DecisionAction, Event, EventKind, Proposal
from impetus.core.snapshot import Snapshot
from impetus.events.adapter import RawInput
from impetus.events.apply import Effects, EventProcessor
from impetus.events.dedup import Applied
from impetus.execution.dispatcher import Delivery, Reconciliation
from impetus.execution.executor import Executor
from impetus.motives.registry import MotiveFailure, MotiveRegistry
from impetus.runtime import schedule
from impetus.runtime.execution import ExecutionStage
from impetus.runtime.interpretation import InterpretationStage, InterpreterFailure
from impetus.runtime.reconsider import reconsider as reconsider_on_relevant
from impetus.trace import decide

type Reconsider = Callable[[Event, Effects, Snapshot], str | None]
"""Says why an applied event warrants deliberation, or ``None`` if it does not."""


def always(event: Event, effects: Effects, snapshot: Snapshot) -> str | None:
    """Deliberate on every new event."""
    return f"{event.kind} event"


@dataclass(frozen=True, slots=True)
class Step:
    """What the loop did with one event."""

    event: Event
    duplicate: bool = False
    """Already applied before; nothing was done."""
    reason: str | None = None
    """Why the agent deliberated, or ``None`` if it did not."""
    decisions: tuple[Decision, ...] = ()
    """Usually one; more when a decision settled work without starting any (see ``Agent``)."""
    transitions: tuple[Transition, ...] = ()
    motive_failures: tuple[MotiveFailure, ...] = ()
    interpreter_failures: tuple[InterpreterFailure, ...] = ()
    delivery: Delivery | None = None
    """What was sent to the executor after the deliberation committed."""

    @property
    def deliberated(self) -> bool:
        return bool(self.decisions)

    @property
    def decision(self) -> Decision | None:
        """The last decision taken for this event."""
        return self.decisions[-1] if self.decisions else None


class Agent:
    def __init__(
        self,
        store: GoalStore,
        clock: Clock,
        *,
        motives: MotiveRegistry,
        capabilities: CapabilityRegistry,
        arbiter: Arbiter,
        commitment: CommitmentManager | None = None,
        executor: Executor | None = None,
        interpreters: Iterable[Interpreter] = (),
        reconsider: Reconsider = reconsider_on_relevant,
        executor_channel: str = "executor",
        max_rounds: int = 3,
        deadline_warning: timedelta = timedelta(minutes=30),
        remaining_work: RemainingWork | None = None,
        delivery: DeliveryCheck | None = None,
    ) -> None:
        self._deadline_warning = deadline_warning
        self._remaining_work = remaining_work
        self._delivery = delivery
        self._deferred: tuple[Proposal, ...] | None = None
        """A delivery left for the next event of the same batch to decide, with
        the proposals the deferring event made, which that decision adopts."""
        if max_rounds < 1:
            raise ValueError("max_rounds must be at least 1")
        self._max_rounds = max_rounds
        self.store = store
        self.clock = clock
        self._processor = EventProcessor(store, clock)
        self._motives = motives
        self._capabilities = capabilities
        self._arbiter = arbiter
        self._commitment = commitment or CommitmentManager()
        self._reconsider = reconsider
        self._execution = (
            None
            if executor is None
            else ExecutionStage(store, self._processor, executor, channel=executor_channel)
        )
        interpreters = list(interpreters)
        self._interpretation = (
            InterpretationStage(store, self._processor, interpreters) if interpreters else None
        )

    @property
    def motives(self) -> MotiveRegistry:
        return self._motives

    @property
    def capabilities(self) -> CapabilityRegistry:
        return self._capabilities

    # ----------------------------------------------------------------- inputs

    def start(self) -> tuple[Reconciliation | None, list[Step]]:
        """On startup, before taking new inputs: reconcile with the executor and
        go round the loop for whatever results it recovered."""
        if self._execution is None:
            return None, []
        reconciliation, collected = self._execution.reconcile(self.clock.now())
        return reconciliation, self._follow(collected.applied)

    def handle(self, raw: RawInput) -> list[Step]:
        """Take one input round the loop, with any interpretations it led to."""
        return self._follow([self._processor.ingest(raw)])

    def collect(self) -> list[Step]:
        """Take every executor report that has arrived round the loop."""
        if self._execution is None:
            return []
        return self._follow(self._execution.collect().applied)

    def tick(self) -> list[Step]:
        """Take executor reports, then fire due timers, round the loop.

        Reports come first, so work that finished by now is known to the
        decisions a timer prompts: a timer never interrupts work that has in
        fact just finished. Timers that already fired are recognised and left
        out of the result. Firing one timer can make another moot (an expired
        objective's goals no longer need waking), so the schedule is read again
        after each.
        """
        steps: list[Step] = self.collect()
        fired = True
        while fired:
            fired = False
            now = self.clock.now()
            for timer in schedule.due(
                self.store.snapshot(), now, self._deadline_warning, self._remaining_work
            ):
                new = [s for s in self.handle(timer) if not s.duplicate]
                if new:
                    steps += new
                    fired = True
                    break
        return steps + self.collect()

    def next_timer(self) -> datetime | None:
        """When the next timer is due, for a runner deciding how long to wait."""
        return schedule.next_due(
            self.store.snapshot(), self.clock.now(), self._deadline_warning, self._remaining_work
        )

    def send(self) -> Delivery | None:
        """Send dispatch requests that are still pending, e.g. after a refusal."""
        return None if self._execution is None else self._execution.send()

    # --------------------------------------------------------------- the loop

    def _follow(self, applied: Sequence[Applied[Effects]]) -> list[Step]:
        """Deliberate on each applied event in turn.

        Events applied together (reports that arrived at once) are already in
        the store, so the first decision already sees what all of them changed,
        though their motives have not yet proposed what follows. So an
        objective that a later event of the batch concerns is not concluded,
        unless its own checks pass, until that event is deliberated on, at the
        same moment: its next step may be about to be proposed.
        """
        steps: list[Step] = []
        fresh = [item.event for item in applied if not item.duplicate]
        for item in applied:
            if item.duplicate:
                steps.append(Step(item.event, duplicate=True))
                continue
            assert item.result is not None
            later = fresh[fresh.index(item.event) + 1 :]
            step = self._deliberate(item.event, item.result, also=later)
            if self._interpretation is not None:
                result = self._interpretation.run(item.event)
                if result.failures:
                    step = replace(step, interpreter_failures=result.failures)
                steps.append(step)
                steps += self._follow(result.recorded)
            else:
                steps.append(step)
        return steps

    def _checks_pass(self, objective_id: ObjectiveId | None, snapshot: Snapshot) -> bool:
        """Whether the objective's own delivery check passes (no check: never)."""
        if objective_id is None or self._delivery is None:
            return False
        return self._delivery.ready(snapshot.objective(objective_id), snapshot) is not None

    def _deliberate(self, event: Event, effects: Effects, also: Sequence[Event] = ()) -> Step:
        reason = self._reconsider(event, effects, self.store.snapshot())
        carried = self._deferred or ()
        if reason is None and self._deferred is not None:
            reason = "a delivery deferred to this event"
        self._deferred = None
        if reason is None:
            return Step(event)
        decisions: list[Decision] = []
        transitions: list[Transition] = []
        with self.store.transaction() as uow:
            if event.kind is EventKind.CANCELLATION:
                transitions += self._commitment.cancel(uow, event)
            transitions += self._commitment.review(uow, self.clock.now())
            round_ = self._motives.propose(event, uow.snapshot())
            seen = {p.dedup_key for p in round_.proposals}
            proposals = (*round_.proposals, *(p for p in carried if p.dedup_key not in seen))
            awaited = {o for e in also if (o := _concerns(e, uow.snapshot())) is not None}
            for _ in range(self._max_rounds):
                decision = decide(uow, self._arbiter, event, proposals, self._capabilities)
                if (
                    decision.objective_id in awaited
                    and decision.action in (DecisionAction.DELIVER, DecisionAction.DELIVER_PARTIAL)
                    and not self._checks_pass(decision.objective_id, uow.snapshot())
                ):
                    self._deferred = tuple(proposals)  # a later event may propose more
                    break
                applied = self._commitment.apply(uow, decision, proposals)
                decisions.append(decision)
                transitions += applied.transitions
                if not _decide_again(applied, uow.snapshot()):
                    break
                proposals = ()  # already adopted; decide again on what that changed
        delivery = None if self._execution is None else self._execution.send()
        return Step(
            event,
            reason=reason,
            decisions=tuple(decisions),
            transitions=tuple(transitions),
            motive_failures=round_.failures,
            delivery=delivery,
        )


def _concerns(event: Event, snapshot: Snapshot) -> ObjectiveId | None:
    """The objective an event concerns: its own, or its goal's."""
    if event.objective_id is not None:
        return event.objective_id
    goal_id = event.outcome.goal_id if event.outcome is not None else event.goal_id
    goal = snapshot.goals.get(goal_id) if goal_id is not None else None
    return goal.objective_id if goal is not None else None


def _decide_again(applied: Commitment, snapshot: Snapshot) -> bool:
    """Whether what was decided leaves the next step still open.

    - A dispatch or continue that started nothing but finished a goal (a woken
      goal found already done).
    - A delivery, full or partial, while another objective is still open:
      concluding one objective can wake or free another's work, which should
      start now rather than at some later event.
    """
    if applied.decision.action in (DecisionAction.DELIVER, DecisionAction.DELIVER_PARTIAL):
        return any(not o.concluded for o in snapshot.objectives.values())
    return (
        applied.decision.action in (DecisionAction.DISPATCH, DecisionAction.CONTINUE)
        and applied.dispatch is None
        and any(t.target in TERMINAL_STATES for t in applied.transitions)
    )
