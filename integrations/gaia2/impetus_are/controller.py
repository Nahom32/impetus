"""The controller that puts impetus in charge of when ARE's agent works.

On the first step that has a task, it asks the agent's own model to read the
task into a plan (``read_task``): the future events it depends on and a time it
must not be done before. It then builds impetus's runtime around the Gaia2 pack
(``pack.py``), an ``AREHost`` (``host.py``) and a clock set to ARE's simulated
time. On every step after, it gives the host what the agent has just seen, lets
impetus act on it (dispatch, collect, fire timers), and turns impetus's state
into a decision (``docs/gaia2-pilot.md``, Systems):

- the task's work is running (``do_task``): **continue**; the first time, with
  one note if something it waited for has arrived, its time has come, or impetus
  gave up waiting;
- something is awaited and the work has not started: **wait**, until the next
  notification or the soonest time an await is due;
- nothing for impetus to hold: **continue**.

impetus's runtime is built with internal modules (``impetus.runtime.build``),
which the plugin surface does not cover: the adapter embeds impetus inside
ARE's loop rather than serving it. It is pinned to this repository.
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from are.simulation.agents.llm.types import MessageRole

from impetus.core.clock import ManualClock
from impetus.execution.host import HostExecutor
from impetus.plugin import ObjectiveId, UserRequest
from impetus.runtime.build import Runtime, build
from impetus.runtime.config import parse
from impetus.store.memory import MemoryGoalStore
from impetus_are.hook import CONTINUE, AgentView, Decision, Kind
from impetus_are.host import AREHost
from impetus_are.pack import AWAIT_EVENT, AWAIT_TIME, DO_TASK, HOST, Plan

OBJECTIVE = ObjectiveId("obj_task")
Model = Callable[..., tuple[str, Any]]
"""ARE's model engine: ``model(messages, stop_sequences) -> (text, metadata)``."""

READ_TASK = """You plan when an assistant should act on a task. The current time is {now} (UTC).

Task:
{task}

Answer with JSON only, in this form:
{{"wait_for": ["..."], "not_before": null}}

- "wait_for": future events the task explicitly depends on and that have not happened yet
  (for example "an email from Greg with a pdf"), each in a few words; [] if none.
- "not_before": the time the task must not be done before, as "YYYY-MM-DD HH:MM:SS" (UTC),
  if the task says to act at or after a later time; otherwise null.
Do not invent waits: most tasks can be done now."""

MATCH = """Awaited event: {awaited}

Notification just received:
{notification}

Notifications are short and often leave out details (an email notification may give only
the sender's address). Could this notification be the awaited event? Answer yes if it could
be (for example, it comes from the person or source the event is expected from), even if it
does not show every detail; answer no if it is clearly something else. Answer yes or no."""
"""Asks whether a notification *could be* the awaited event, not whether it proves it.

Asking whether it shows the event has happened (the first version) let a cautious
model answer no to ``New email received from <the awaited sender>``, and impetus held
the agent for an hour (``docs/gaia2-timing-pilot.md``, Deviations). The agent, told
to check, then decides from the email itself."""


def _text(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def _ask(model: Model, prompt: str) -> str:
    text, _ = model(
        [{"role": MessageRole.USER, "content": prompt}], []
    )  # ARE iterates the stop sequences
    return str(text or "")


def read_task(model: Model, task: str, now: float) -> dict[str, Any]:
    """The plan for ``task``, as the pack's options; no waits if the reply is unusable."""
    reply = _ask(model, READ_TASK.format(now=_text(now), task=task))
    found = re.search(r"\{.*\}", reply, re.DOTALL)
    try:
        raw = json.loads(found.group(0)) if found else {}
    except json.JSONDecodeError:
        raw = {}
    waits = [str(w) for w in raw.get("wait_for") or [] if str(w).strip()]
    not_before = None
    if raw.get("not_before"):
        try:
            when = datetime.strptime(str(raw["not_before"]), "%Y-%m-%d %H:%M:%S")
            not_before = when.replace(tzinfo=UTC).timestamp()
        except ValueError:
            not_before = None
    if not_before is not None and not_before <= now:
        not_before = None  # already due: nothing to wait for
    return {"wait_for": waits, "not_before": not_before}


def says_yes(reply: str) -> bool:
    """Whether a yes/no answer is yes, allowing markdown and punctuation around it.

    MiniMax M3.1 Flash answers ``**Yes.**``; reading only a reply that starts
    with "yes" missed it in the timing smoke test, and impetus held the agent
    for an hour (``docs/gaia2-timing-pilot.md``, Deviations).
    """
    first = re.match(r"\W*(\w+)", reply)
    return bool(first) and first.group(1).lower() == "yes"


def matcher(model: Model) -> Callable[[str, str], bool]:
    def match(awaited: str, notification: str) -> bool:
        reply = _ask(model, MATCH.format(awaited=awaited, notification=notification))
        return says_yes(reply)

    return match


class ImpetusController:
    """impetus deciding, before each of the agent's steps, whether it works now."""

    def __init__(self) -> None:
        self.model: Model | None = None
        self.runtime: Runtime | None = None
        self.host: AREHost | None = None
        self.clock: ManualClock | None = None
        self.plan = Plan()
        self.seen = 0
        self.noted = False

    def bind(self, model: Model) -> None:
        """Called by ``hook.attach`` with the agent's own model engine."""
        self.model = model

    def decide(self, view: AgentView) -> Decision:
        if not view.tasks or self.model is None:
            return CONTINUE
        if self.runtime is None:
            self._start(view)
        assert self.host is not None
        assert self.clock is not None
        if view.now > self.clock.now().timestamp():
            self.clock.advance(datetime.fromtimestamp(view.now, tz=UTC) - self.clock.now())
        new = list(view.notifications[self.seen :])
        self.seen = len(view.notifications)
        self.host.observe(view.now, new, view.tool_calls)
        self._drive()
        if self.host.running(DO_TASK):
            if not self.noted:
                self.noted = True
                note = self._note(view.now)
                if note:
                    return Decision(Kind.ACT, note=note)
            return CONTINUE
        if self.host.running(AWAIT_EVENT) or self.host.running(AWAIT_TIME):
            due = self.host.next_due()
            timeout = max(1, int(due - view.now)) if due is not None else 0
            return Decision(Kind.WAIT, timeout=timeout, note=self._waiting())
        return CONTINUE

    def _start(self, view: AgentView) -> None:
        assert self.model is not None
        task = view.tasks[0]
        options = read_task(self.model, task, view.now)
        self.plan = Plan.parse(options)
        self.clock = ManualClock(datetime.fromtimestamp(view.now, tz=UTC))
        self.host = AREHost(match=matcher(self.model), now=view.now)
        config = parse(
            {
                "agent": {"store": "unused.db"},
                "objectives": [
                    {
                        "id": str(OBJECTIVE),
                        "outcome": "do the user's task",
                        "principal": "user",
                        "budget": {"steps": 100},
                    }
                ],
                "domain": {"pack": "impetus_are.pack", "options": options},
                "executor": {"kind": "none"},
            }
        )
        self.runtime = build(
            config,
            clock=self.clock,
            store=MemoryGoalStore(clock=self.clock),
            executor=HostExecutor(self.host, name=HOST),
        )
        self.runtime.agent.start()
        self.runtime.agent.handle(
            UserRequest(principal="user", text=task, objective_id=OBJECTIVE, message_id="task")
        )

    def _drive(self, rounds: int = 8) -> None:
        """Let impetus send dispatches, collect the host's reports and fire due
        timers, until nothing more happens at the current time."""
        assert self.runtime is not None
        agent = self.runtime.agent
        for _ in range(rounds):
            agent.send()
            if not agent.tick() and not self.runtime.store.pending_dispatches():
                break

    def _note(self, now: float) -> str:
        assert self.host is not None
        parts = []
        if self.host.arrived:
            parts.append(
                "What this task was waiting for may have arrived: "
                + " | ".join(self.host.arrived)
                + ". Check it; if it is what the task was waiting for, do the task now."
            )
        if self.plan.not_before is not None and now >= self.plan.not_before:
            parts.append(f"It is now {_text(now)}, the time this task is to be done.")
        if self.host.gave_up:
            parts.append(
                "This has not happened yet: "
                + "; ".join(self.host.gave_up)
                + ". Proceed with what you have."
            )
        timed = self.host.gave_up or (
            self.plan.not_before is not None and now >= self.plan.not_before
        )
        return " ".join(parts + (["Do the task now."] if timed else []))

    def _waiting(self) -> str:
        waits = [f"waiting for {w}" for w in self.plan.wait_for]
        if self.plan.not_before is not None:
            waits.append(f"waiting until {_text(self.plan.not_before)}")
        return "Nothing to do yet: " + ", ".join(waits) + "."
