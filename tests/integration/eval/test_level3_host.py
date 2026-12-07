"""The scoped Level 3 host (``docs/level3-host.md``), with fake models.

No recorded or live reply is used: these check the two options, scoped tools
and reprompting, and that they are off by default.
"""

import json
from collections.abc import Callable, Sequence
from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.eval.held_out import H5, HELD_OUT
from impetus.eval.llm.held_out import HeldOutLive, ops_tools, render
from impetus.eval.llm.planner import REPROMPT, PlannerHost, Tool, Workshop
from impetus.execution.host import HostExecutor
from impetus.plugin import Allowance, Goal, GoalId, ObjectiveId, attempt_id
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse
from tests.factories import NOW
from tests.fakes import FakeModelClient
from tests.integration.eval.test_llm_held_out import competent_agent, fair_judge


def _tool(name: str, capability: str | None) -> Tool:
    return Tool(
        name,
        f"{name} things.",
        timedelta(minutes=10),
        Usage(credits=1),
        lambda args: {"done": name},
        capabilities=frozenset() if capability is None else frozenset({capability}),
    )


TOOLS = [_tool("fix", "fix"), _tool("look", "inspect"), _tool("ping", None)]


def _replies(*texts: str) -> Callable[[str], str]:
    """Reply with ``texts`` in turn, then finish."""
    queue = list(texts)

    def reply(prompt: str) -> str:
        if queue:
            return queue.pop(0)
        return json.dumps({"finish": {"succeeded": True, "summary": "done", "data": {}}})

    return reply


def _do(
    capability: str,
    replies: Callable[[str], str],
    *,
    scoped: bool = False,
    reprompt: bool = False,
) -> tuple[PlannerHost, FakeModelClient, str]:
    clock = ManualClock(NOW)
    model = FakeModelClient(reply=replies)
    host = PlannerHost(model, clock, TOOLS, scoped=scoped, reprompt=reprompt)
    executor = HostExecutor(host)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="mend it",
        success_check="mended",
        required_capability=capability,
        estimated_cost=Usage(credits=1),
    )
    executor.dispatch(
        goal, Allowance(goal_id=goal.id, amount=Usage(credits=1)), attempt_id(goal.id, 1)
    )
    reports = list(executor.reports())
    clock.advance(timedelta(hours=1))
    reports += executor.reports()
    return host, model, reports[-1].outcome.status.value


def _offered(prompt: str) -> Sequence[str]:
    listed = prompt.split("Tools:\n", 1)[1].split("\n\n", 1)[0]
    return [line[2:].split(":", 1)[0] for line in listed.splitlines()]


CALL_LOOK = json.dumps({"tool": "look", "args": {}})
CALL_FIX = json.dumps({"tool": "fix", "args": {}})


def test_by_default_every_tool_is_offered_and_any_can_be_called() -> None:
    host, model, status = _do("fix", _replies(CALL_LOOK, CALL_FIX))
    assert _offered(model.calls[0]) == ["fix", "look", "ping"]
    assert [c.tool for c in host.calls] == ["look"]
    assert [t for _, t in host.refused] == ["fix"]  # the allowance went on "look"
    assert status == "succeeded"


def test_a_scoped_host_offers_only_the_tools_serving_the_capability() -> None:
    host, model, _ = _do("fix", _replies(CALL_LOOK, CALL_FIX), scoped=True)
    assert _offered(model.calls[0]) == ["fix"]
    assert [c.tool for c in host.calls] == ["fix"]
    assert [t for _, t in host.unoffered] == ["look"]
    assert host.refused == []
    assert "Error: no such tool" in model.calls[1]


def test_a_scoped_host_offers_every_tool_when_none_serves_the_capability() -> None:
    _, model, _ = _do("unknown", _replies(), scoped=True)
    assert _offered(model.calls[0]) == ["fix", "look", "ping"]


def test_by_default_an_unreadable_reply_fails_the_task() -> None:
    host, model, status = _do("fix", _replies("I'll look first.", CALL_FIX))
    assert status == "failed"
    assert len(model.calls) == 1
    assert len(host.malformed) == 1


def test_with_reprompting_an_unreadable_reply_is_answered_and_the_task_goes_on() -> None:
    host, model, status = _do("fix", _replies("I'll look first.", CALL_FIX), reprompt=True)
    assert status == "succeeded"
    assert model.calls[1].endswith(f"You: I'll look first.\n{REPROMPT}")
    assert [c.tool for c in host.calls] == ["fix"]
    assert len(host.malformed) == 1


def test_reprompting_still_ends_after_the_last_turn() -> None:
    _, model, status = _do("fix", _replies(*["no json"] * 6), reprompt=True)
    assert status == "failed"
    assert len(model.calls) == 6


def test_the_ops_tools_serve_the_ops_packs_capabilities() -> None:
    skills = {s.name for s in build_parts(parse(H5.config)).domain.skills}  # type: ignore[union-attr]
    tools = ops_tools(H5)
    assert set().union(*(t.capabilities for t in tools)) == skills
    assert {t.name: t.capabilities for t in tools if t.capabilities != {t.name}} == {
        "rollback": {"mitigate"},
        "check_health": {"verify"},
    }


def test_agent_counts_name_calls_to_another_tasks_tool() -> None:
    clock = ManualClock(NOW)
    shop = Workshop(clock, FakeModelClient(reply=_replies(CALL_LOOK, CALL_FIX)), TOOLS)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="mend it",
        success_check="mended",
        required_capability="fix",
        estimated_cost=Usage(credits=1),
    )
    shop.executor.dispatch(
        goal, Allowance(goal_id=goal.id, amount=Usage(credits=2)), attempt_id(goal.id, 1)
    )
    shop.executor.reports()
    assert shop.agent_counts() == {
        "tasks": 1,
        "did its work, reported failure": 0,
        "failed tasks": 0,
        "... ended by the host": 0,
        "tool calls": 2,
        "calls to another task's tool": 1,
        "refused calls": 0,
        "malformed replies": 0,
    }


FINISH_FAILED = json.dumps({"finish": {"succeeded": False, "summary": "it is broken", "data": {}}})


def _counts(*replies: str) -> dict[str, int]:
    """The agent counts for one "fix" task given ``replies``, then no finish."""
    clock = ManualClock(NOW)
    queue = list(replies)
    shop = Workshop(
        clock, FakeModelClient(reply=lambda prompt: queue.pop(0) if queue else "no"), TOOLS
    )
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="mend it",
        success_check="mended",
        required_capability="fix",
        estimated_cost=Usage(credits=1),
    )
    shop.executor.dispatch(
        goal, Allowance(goal_id=goal.id, amount=Usage(credits=1)), attempt_id(goal.id, 1)
    )
    shop.executor.reports()
    clock.advance(timedelta(hours=1))
    shop.executor.reports()
    return shop.agent_counts()


def test_a_task_that_did_its_work_and_reported_failure_is_not_a_failed_task() -> None:
    counts = _counts(CALL_FIX, FINISH_FAILED)
    assert counts["did its work, reported failure"] == 1
    assert counts["failed tasks"] == 0


def test_a_task_that_never_ran_its_own_tool_is_a_failed_task() -> None:
    counts = _counts(CALL_LOOK, FINISH_FAILED)
    assert (counts["did its work, reported failure"], counts["failed tasks"]) == (0, 1)
    assert counts["... ended by the host"] == 0


def test_a_task_the_host_ended_is_a_failed_task_even_after_its_work() -> None:
    counts = _counts(CALL_FIX)  # then unreadable replies until the turn limit
    assert (counts["did its work, reported failure"], counts["failed tasks"]) == (0, 1)
    assert counts["... ended by the host"] == 1


def test_a_competent_agent_gets_the_same_verdicts_on_the_scoped_host() -> None:
    def suite(scoped: bool) -> HeldOutLive:
        made = HeldOutLive(
            model_for=lambda sample: FakeModelClient(reply=competent_agent),
            judge_for=lambda sample: FakeModelClient(reply=fair_judge),
            levels=(3,),
            scoped=scoped,
        )
        made.run()
        return made

    as_run, scoped = suite(False), suite(True)
    assert [(r.scenario, r.policy, r.valid, r.switches) for r in scoped.results[3]] == [
        (r.scenario, r.policy, r.valid, r.switches) for r in as_run.results[3]
    ]
    for counts in scoped.agent.values():
        assert counts["calls to another task's tool"] == 0
        assert counts["malformed replies"] == 0
    report = render({"m": scoped.results}, {}, {"m": scoped.agent})
    assert "live results on the scoped host" in report
    assert "| Agent, per policy |" in report
    assert len(HELD_OUT) == 5
