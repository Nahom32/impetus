"""Runs a built agent: startup reconciliation, inputs, and waiting for work to finish.

``run_until_idle`` keeps collecting executor reports and firing timers until
nothing is in flight: no dispatch request waiting to be sent, no job
outstanding, and no attempt still to report its result. On a
simulated clock it skips straight to the next report or timer instead of
waiting; on the wall clock it polls.
"""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable

from impetus.core.clock import ManualClock
from impetus.core.ids import attempt_id
from impetus.core.lifecycle import OPEN_STATES
from impetus.events.adapter import RawInput
from impetus.execution.dispatcher import Reconciliation
from impetus.runtime.build import Runtime
from impetus.runtime.loop import Step
from impetus.trace.render import when


@runtime_checkable
class Paced(Protocol):
    """An executor that can say when its next report is due (e.g. the simulator)."""

    def next_report_at(self) -> datetime | None: ...


@dataclass
class Runner:
    runtime: Runtime
    poll: timedelta = timedelta(seconds=5)
    sleep: Callable[[float], None] = time.sleep
    steps: list[Step] = field(default_factory=list)

    def start(self) -> Reconciliation | None:
        reconciliation, steps = self.runtime.agent.start()
        self.steps += steps
        return reconciliation

    def feed(self, inputs: Iterable[RawInput]) -> None:
        for raw in inputs:
            self.steps += self.runtime.agent.handle(raw)

    def idle(self) -> bool:
        """No request is waiting to be sent, no job is outstanding, and no open
        goal's latest attempt is still to report a final outcome."""
        store = self.runtime.store
        if store.pending_dispatches():
            return False
        with store.transaction() as uow:  # read-only; outcomes are read through it
            for goal in uow.snapshot().goals.values():
                if goal.outstanding_jobs:
                    return False
                if goal.state in OPEN_STATES and goal.attempts:
                    reports = uow.outcomes_for(attempt_id(goal.id, goal.attempts))
                    if not any(e.outcome and e.outcome.is_final for e in reports):
                        return False
        return True

    def run_until_idle(self, max_wait: timedelta) -> bool:
        """Returns True if the agent went idle within ``max_wait``."""
        agent, clock = self.runtime.agent, self.runtime.clock
        give_up = clock.now() + max_wait
        while True:
            agent.send()
            self.steps += agent.tick()
            if self.idle():
                return True
            if clock.now() >= give_up:
                return False
            if isinstance(clock, ManualClock):
                due = [t for t in (self._next_report(), agent.next_timer()) if t is not None]
                if not due:
                    return False  # nothing will ever arrive
                soonest = min(due)
                if soonest > clock.now():  # otherwise it is due now: go round again
                    clock.advance(min(soonest, give_up) - clock.now())
            else:
                self.sleep(self.poll.total_seconds())

    def _next_report(self) -> datetime | None:
        executor = self.runtime.executor
        return executor.next_report_at() if isinstance(executor, Paced) else None


def describe(step: Step) -> str:
    """One line per step: when, what arrived, and what was decided."""
    event = step.event
    head = f"{when(event.occurred_at)}  {event.kind}"
    if event.outcome is not None:
        head += f" {event.outcome.attempt_id} {event.outcome.status}"
    elif (
        text := event.payload.get("text") or event.payload.get("claim") or event.payload.get("name")
    ):
        head += f" {text!r}"
    if step.duplicate:
        return f"{head}  (already applied)"
    if not step.decisions:
        return f"{head}  (no decision needed)"
    decided = "; ".join(
        f"{d.action.value} {d.goal_id or d.objective_id or ''}".rstrip() + f": {d.rationale}"
        for d in step.decisions
    )
    return f"{head}  -> {decided}"
