"""Level 3 with a scripted planner: it calls the tool each task names and
reports what the tool returned, so the plumbing (sandbox timing and cost,
both systems, crashes, judging) is checked without live calls."""

import json
import re
from collections.abc import Callable
from datetime import timedelta

from impetus.core.budget import Usage
from impetus.core.clock import ManualClock
from impetus.eval.llm.planner import PlannerHost
from impetus.eval.llm.planner_runs import (
    PLANNER_SCENARIOS,
    PlannerScenario,
    PlannerSuite,
    run_planner,
    support_tools,
)
from impetus.execution.host import HostExecutor
from impetus.plugin import Allowance, Goal, GoalId, ObjectiveId, attempt_id
from tests.factories import NOW
from tests.fakes import FakeModelClient

Action = Callable[[re.Match[str]], tuple[str, dict[str, str]]]

TOOL_FOR: list[tuple[str, Action]] = [
    (r"^run explainer (\S+)", lambda m: ("run_explainer", {"explainer": m[1]})),
    (r"^add explainer (\S+)", lambda m: ("run_explainer", {"explainer": m[1]})),
    (
        r"^rerun explainer (\S+) on (\S+)",
        lambda m: ("rerun_explainer", {"explainer": m[1], "split": m[2]}),
    ),
    (r"^(validate|recheck|reconcile)", lambda m: ("check_splits", {})),
    (r"^request diagnostic logs", lambda m: ("fetch_logs", {})),
    (r"^search known issues", lambda m: ("search_kb", {"symptoms": "crash"})),
    (r"^diagnose", lambda m: ("analyze_logs", {})),
    (r"^reproduce", lambda m: ("reproduce", {})),
    (r"^send ", lambda m: ("reply", {"message": "here you go"})),
    (r"^file a feature request: (.+)", lambda m: ("file_feature_request", {"feature": m[1]})),
]


def planner(prompt: str) -> str:
    """Call the task's tool once, then finish with what it returned."""
    goal = prompt.split("Goal: ", 1)[1].split("\n", 1)[0]
    results = re.findall(r"Result of \S+: (\{.*\})", prompt)
    if results:
        data = json.loads(results[-1])
        if goal.startswith(("validate", "recheck")):
            data = {k: v for k, v in data.items() if k not in ("rerun", "eval_split")}
        return json.dumps({"finish": {"succeeded": True, "summary": f"{goal}: done", "data": data}})
    for pattern, action in TOOL_FOR:
        match = re.match(pattern, goal)
        if match:
            tool, args = action(match)
            return json.dumps({"tool": tool, "args": args})
    return json.dumps({"finish": {"succeeded": False, "summary": "no tool for this", "data": {}}})


def fair_judge(prompt: str) -> str:
    stated = "- nothing" not in prompt.split("Stated as unresolved:", 1)[1]
    return json.dumps({"success": stated, "reason": "gaps stated" if stated else "gaps hidden"})


def by_name(name: str) -> PlannerScenario:
    [planned] = [p for p in PLANNER_SCENARIOS if p.scenario.name == name]
    return planned


def test_tools_take_their_time_and_cost() -> None:
    clock = ManualClock(NOW)
    host = PlannerHost(
        FakeModelClient(reply=planner), clock, support_tools(known_issue=True, conclusive=True)
    )
    executor = HostExecutor(host)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="request diagnostic logs",
        success_check="logs arrived",
        required_capability="request_logs",
        estimated_cost=Usage(credits=1),
    )
    executor.dispatch(
        goal, Allowance(goal_id=goal.id, amount=Usage(credits=1)), attempt_id(goal.id, 1)
    )
    statuses = [r.outcome.status.value for r in executor.reports()]
    assert statuses == ["progress", "progress"]  # accepted, then worked: logs take 3 hours
    assert host.next_finish() == NOW + timedelta(hours=3)
    clock.advance(timedelta(hours=3))
    [done] = executor.reports()
    assert done.outcome.status.value == "succeeded"
    assert dict(done.outcome.evidence[0].data) == {
        "logs": "logs/upload.log",
        "error": "OOM in uploader",
    }
    assert done.outcome.usage["credits"] == 1
    assert [c.tool for c in host.calls] == ["fetch_logs"]


def test_a_careful_planner_succeeds_under_impetus_and_the_queue_overspends() -> None:
    model = FakeModelClient(reply=planner)
    judge = FakeModelClient(reply=fair_judge)
    worked = by_name("worked example")
    impetus = run_planner(worked, "impetus", model, judge, 0)
    queue = run_planner(worked, "task queue", model, judge, 0)
    assert impetus.metrics.delivery == "partial, gaps stated"
    assert (impetus.success.success, impetus.success.by) == (True, "judge")
    assert impetus.metrics.over_budget == {}
    assert impetus.extra_tool_calls == 0
    assert queue.metrics.over_budget  # it ran the extra explainer as well
    assert (queue.success.success, queue.success.reason) == (False, "spent past the budget")


def test_support_with_a_planner_resolves_the_ticket() -> None:
    run = run_planner(
        by_name("ticket resolved"),
        "impetus",
        FakeModelClient(reply=planner),
        FakeModelClient(reply=fair_judge),
        0,
    )
    assert run.metrics.delivery == "delivered"
    assert (run.success.success, run.success.by) == (True, "checks")
    assert run.model_tokens > 0


def test_crashes_with_a_planner_run_nothing_twice() -> None:
    run = run_planner(
        by_name("three runs, two crashes"),
        "impetus",
        FakeModelClient(reply=planner),
        FakeModelClient(reply=fair_judge),
        0,
    )
    assert run.metrics.duplicates_after_restart == 0
    assert run.success.success


def test_a_planner_that_rambles_or_breaks_format_is_counted() -> None:
    def rambling(prompt: str) -> str:
        return "I think I should run the explainer now."

    run = run_planner(
        by_name("three runs, agreeing"),
        "impetus",
        FakeModelClient(reply=rambling),
        FakeModelClient(reply=fair_judge),
        0,
    )
    assert run.malformed > 0
    assert not run.success.success


def test_the_planner_suite_summarises_both_systems() -> None:
    level = PlannerSuite(
        model_for=lambda planned, system, sample: FakeModelClient(reply=planner),
        judge_for=lambda sample: FakeModelClient(reply=fair_judge),
        scenarios=[by_name("three runs, agreeing")],
        samples=2,
    )
    assert len(level.run()) == 4
    summary = level.summary()
    assert summary[("three runs, agreeing", "impetus")]["success"].mean == 1.0
    assert summary[("three runs, agreeing", "task queue")]["hours to deliver"].mean > (
        summary[("three runs, agreeing", "impetus")]["hours to deliver"].mean
    )


def test_an_action_after_a_sentence_or_before_a_tag_still_counts() -> None:
    from impetus.eval.llm.planner import _action

    assert _action(
        'I\'ll start by running explainer A.{"tool": "run_explainer", "args": {"explainer": "A"}}'
    ) == {
        "tool": "run_explainer",
        "args": {"explainer": "A"},
    }
    assert _action('{"tool": "analyze_logs", "args": {}}\n</tool_call>') == {
        "tool": "analyze_logs",
        "args": {},
    }
    assert (
        _action(
            'Thinking {not json} then {"finish": {"succeeded": true, "summary": "ok", "data": {}}}'
        )
        is not None
    )
    assert _action("I'll run it now.") is None
    assert _action('{"unrelated": 1}') is None


def test_the_judge_is_shown_what_the_jobs_found() -> None:
    prompts: list[str] = []

    def recording_judge(prompt: str) -> str:
        prompts.append(prompt)
        return fair_judge(prompt)

    run_planner(
        by_name("worked example"),
        "impetus",
        FakeModelClient(reply=planner),
        FakeModelClient(reply=recording_judge),
        0,
    )
    [prompt] = prompts
    assert "'eval_split': 'split-2'" in prompt  # run B's result, not only its name
    # the budget, so a stated budget limit can be checked rather than guessed at
    assert "Budget: 10 gpu_hours in all; " in prompt
    assert "rerun_explainer costs 3 gpu_hours" in prompt


def test_a_reply_missing_its_opening_brace_is_repaired() -> None:
    from impetus.eval.llm.planner import _action

    assert _action('tool": "check_splits", "args": {}}') == {"tool": "check_splits", "args": {}}
    assert _action('finish": {"succeeded": true, "summary": "ok", "data": {}}}') is not None


def test_a_task_cannot_spend_past_its_allowance() -> None:
    def greedy(prompt: str) -> str:
        if prompt.count("Result of run_explainer") >= 3 or "Error:" in prompt:
            return json.dumps(
                {
                    "finish": {
                        "succeeded": True,
                        "summary": "done",
                        "data": {"eval_split": "split-1"},
                    }
                }
            )
        return json.dumps({"tool": "run_explainer", "args": {"explainer": "A"}})

    clock = ManualClock(NOW)
    from impetus.eval.llm.planner_runs import research_tools

    host = PlannerHost(
        FakeModelClient(reply=greedy), clock, research_tools({"A": "split-1"}, {"A": 60})
    )
    executor = HostExecutor(host)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="run explainer A",
        success_check="results",
        required_capability="run_explainer",
        estimated_cost=Usage(gpu_hours=3),
    )
    executor.dispatch(
        goal, Allowance(goal_id=goal.id, amount=Usage(gpu_hours=3)), attempt_id(goal.id, 1)
    )
    executor.reports()
    assert [c.tool for c in host.calls] == ["run_explainer"]  # the second would exceed 3 GPU hours
    assert host.refused == [(attempt_id(goal.id, 1), "run_explainer")]


def test_runs_send_the_model_exactly_the_same_prompts() -> None:
    """Prompts must not carry random IDs, or recorded replies could not be replayed."""
    seen = []
    for _ in range(2):
        model = FakeModelClient(reply=planner)
        run_planner(
            by_name("three runs, two crashes"),
            "impetus",
            model,
            FakeModelClient(reply=fair_judge),
            0,
        )
        seen.append(model.calls)
    assert seen[0] == seen[1]


def test_numbered_ids_continue_after_a_restart() -> None:
    from impetus.eval.systems import _Numbered

    ids = _Numbered("goal", ["goal_2", "goal_7", "other", "goal_x"])
    assert (ids.next(), ids.next()) == ("goal_8", "goal_9")
    assert _Numbered("dec", []).next() == "dec_1"


def test_a_stopped_task_is_resumed_from_where_it_stopped() -> None:
    from impetus.eval.llm.planner import Tool

    implement = Tool(
        "implement", "write the code", timedelta(hours=4), Usage(credits=1), lambda args: {}
    )

    def agent(prompt: str) -> str:
        if "Result of implement" in prompt:
            return json.dumps({"finish": {"succeeded": True, "summary": "done", "data": {}}})
        return json.dumps({"tool": "implement", "args": {}})

    clock = ManualClock(NOW)
    host = PlannerHost(
        FakeModelClient(reply=agent),
        clock,
        [implement],
        resume_latency=timedelta(minutes=15),
        resume_usage=Usage(credits=0.1),
    )
    executor = HostExecutor(host)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="implement the feature",
        success_check="written",
        required_capability="implement",
        estimated_cost=Usage(credits=1),
    )
    allowance = Allowance(goal_id=goal.id, amount=Usage(credits=2))
    first, second = attempt_id(goal.id, 1), attempt_id(goal.id, 2)
    executor.dispatch(goal, allowance, first)
    executor.reports()
    clock.advance(timedelta(hours=1))
    assert host.cancel(first, "paused")
    [stopped] = executor.reports()
    assert stopped.outcome.status.value == "cancelled"
    assert stopped.outcome.usage["credits"] == 0.25  # a quarter of the tool work
    assert stopped.outcome.usage["model_tokens"] > 0  # the agent's replies stay spent
    assert dict(stopped.outcome.evidence[0].data) == {"progress": 0.25}
    assert host.stopped_at == {first: NOW + timedelta(hours=1)}

    executor.dispatch(goal, allowance, second)
    executor.reports()
    # three hours remain, plus a fifteen-minute re-ramp
    assert host.next_finish() == NOW + timedelta(hours=4, minutes=15)
    clock.advance(timedelta(hours=3, minutes=15))
    [done] = [r for r in executor.reports() if r.outcome.is_final]
    assert done.outcome.status.value == "succeeded"
    assert done.outcome.usage["credits"] == 0.85  # 0.75 remaining + 0.1 re-ramp


def test_time_on_another_tool_is_not_progress_on_this_one() -> None:
    from impetus.eval.llm.planner import Tool

    tools = [
        Tool("implement", "write the code", timedelta(hours=4), Usage(credits=1), lambda a: {}),
        Tool("check_health", "look", timedelta(hours=1), Usage(credits=0.1), lambda a: {}),
    ]

    def wanders(prompt: str) -> str:
        if "Result of implement" in prompt:
            return json.dumps({"finish": {"succeeded": True, "summary": "done", "data": {}}})
        if "Result of check_health" in prompt or "Resuming" in prompt:
            return json.dumps({"tool": "implement", "args": {}})
        return json.dumps({"tool": "check_health", "args": {}})

    clock = ManualClock(NOW)
    host = PlannerHost(FakeModelClient(reply=wanders), clock, tools)
    executor = HostExecutor(host)
    goal = Goal(
        id=GoalId("g"),
        objective_id=ObjectiveId("obj"),
        target_outcome="implement the feature",
        success_check="written",
        required_capability="implement",
        estimated_cost=Usage(credits=2),
    )
    allowance = Allowance(goal_id=goal.id, amount=Usage(credits=2))
    executor.dispatch(goal, allowance, attempt_id(goal.id, 1))
    executor.reports()
    clock.advance(timedelta(hours=2))  # an hour of checking, then an hour of implementing
    host.cancel(attempt_id(goal.id, 1), "paused")
    [stopped] = executor.reports()
    assert dict(stopped.outcome.evidence[0].data) == {"progress": 0.25}  # of implement only
    assert stopped.outcome.usage["credits"] == 0.1 + 0.25

    executor.dispatch(goal, allowance, attempt_id(goal.id, 2))
    executor.reports()
    assert host.next_finish() == NOW + timedelta(hours=5)  # the three remaining hours
