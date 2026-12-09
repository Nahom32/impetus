"""Attach a controller to ARE's default agent, through its model engine.

ARE's agent works one step at a time: each step builds a prompt from its logs
and calls its model engine. Wrapping that engine gives one place, before every
step, where a controller can decide (``docs/gaia2-pilot.md``, Systems):

- **continue**: the call goes to the model unchanged;
- **wait**: no model call; the engine returns the action an agent would write to
  call ``SystemApp__wait_for_notification``, so ARE's own machinery pauses the
  agent until a notification or user message arrives, or the timeout passes;
- **act**: one short note is added to the prompt, then the model is called.

The controller is given an ``AgentView`` built from the agent's own logs, of the
kinds its prompt is made from: the tasks, the notifications, its tool calls and
what they returned, and the simulated time. Nothing else from the scenario is
passed, so the controller sees only what the agent sees.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

WAIT_TOOL = "SystemApp__wait_for_notification"
NOTE_PREFIX = "[Scheduler note] "
"""How an ``act`` note starts in the agent's prompt, so it is never mistaken for
the user or the environment."""


class Kind(StrEnum):
    CONTINUE = "continue"
    WAIT = "wait"
    ACT = "act"


@dataclass(frozen=True, slots=True)
class Decision:
    kind: Kind
    timeout: int = 0
    """For ``wait``: the most seconds to wait; 0 waits for the next notification."""
    note: str = ""
    """For ``act`` (and the thought of a ``wait``): what the agent is told."""


CONTINUE = Decision(Kind.CONTINUE)


@dataclass(frozen=True, slots=True)
class AgentView:
    """What the agent has seen so far, from its own logs, oldest first."""

    now: float
    """The simulated time, in seconds since the epoch."""
    tasks: tuple[str, ...] = ()
    """The user's messages: the task, and any that follow."""
    notifications: tuple[str, ...] = ()
    """Environment notifications as delivered to the agent."""
    tool_calls: tuple[str, ...] = ()
    """The tools the agent has called, by name."""
    observations: tuple[str, ...] = ()
    """What those tool calls returned."""


class Controller(Protocol):
    def decide(self, view: AgentView) -> Decision: ...


class AlwaysContinue:
    """A controller that never intervenes: system B behaves exactly as system A."""

    def decide(self, view: AgentView) -> Decision:
        return CONTINUE


class WaitOnce:
    """For testing the wait path: wait at the first step, then always continue."""

    def __init__(self, timeout: int = 1) -> None:
        self.timeout = timeout
        self.waited = False

    def decide(self, view: AgentView) -> Decision:
        if self.waited:
            return CONTINUE
        self.waited = True
        return Decision(Kind.WAIT, timeout=self.timeout, note="Testing the wait path.")


_VIEW_FIELDS = {
    "task": "tasks",
    "agent_user_interface": "tasks",
    "environment_notifications": "notifications",
    "observation": "observations",
}


def view_of(agent: Any) -> AgentView:
    """The ``AgentView`` of an ARE ``BaseAgent``, from its logs."""
    parts: dict[str, list[str]] = {"tasks": [], "notifications": [], "observations": []}
    calls: list[str] = []
    for log in agent.get_agent_logs():
        kind = log.get_type()
        if kind in _VIEW_FIELDS:
            parts[_VIEW_FIELDS[kind]].append(str(getattr(log, "content", "")))
        elif kind == "tool_call":
            calls.append(str(getattr(log, "tool_name", "")))
    return AgentView(
        now=float(agent.make_timestamp()),
        tasks=tuple(parts["tasks"]),
        notifications=tuple(parts["notifications"]),
        tool_calls=tuple(calls),
        observations=tuple(parts["observations"]),
    )


def wait_action(timeout: int, thought: str) -> str:
    """The text a model would write to call the wait tool, in ARE's JSON format."""
    action = {"action": WAIT_TOOL, "action_input": {"timeout": int(timeout)}}
    return f"Thought: {thought}\n\nAction:\n{json.dumps(action, indent=2)}"


@dataclass
class ControlledEngine:
    """ARE's model engine, with a controller deciding before every call."""

    inner: Any
    controller: Controller
    agent: Any = None
    """The ``BaseAgent`` this engine serves, set by ``attach``."""
    decisions: Counter[str] = field(default_factory=Counter)

    def __call__(
        self, messages: list[dict[str, Any]], stop_sequences: list[str] | None = None, **kwargs: Any
    ) -> tuple[str, dict[str, Any] | None]:
        decision = self.controller.decide(view_of(self.agent))
        self.decisions[decision.kind] += 1
        if decision.kind is Kind.WAIT:
            text = wait_action(
                decision.timeout, decision.note or "Waiting for what this task needs."
            )
            return text, {"completion_duration": 0, "prompt_tokens": 0, "completion_tokens": 0}
        if decision.kind is Kind.ACT and decision.note:
            role = messages[-1]["role"] if messages else "user"
            user = type(role)("user") if not isinstance(role, str) else "user"
            messages = [*messages, {"role": user, "content": NOTE_PREFIX + decision.note}]
        return self.inner(messages, stop_sequences, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def attach(agent: Any, controller: Controller) -> ControlledEngine:
    """Put ``controller`` in charge of ``agent`` (an ARE ``BaseAgent``)."""
    engine = ControlledEngine(agent.llm_engine, controller, agent)
    bind = getattr(controller, "bind", None)
    if callable(bind):
        bind(engine.inner)  # a controller may use the agent's own model
    agent.llm_engine = engine
    return engine
