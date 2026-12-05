"""The goal-selection experiment's live levels, with fake models.

With a world that answers exactly as the scenario's facts say, Level 2
reproduces the simulation; with an agent that uses the right tool for each
task, Level 3 reaches the same verdicts. So in a live run, differences from
the simulation come from the models, not from the harness.
"""

import json
import re

import pytest

from impetus.eval.goal_selection import Result, evaluate
from impetus.eval.held_out import H5
from impetus.eval.llm.held_out import HeldOutLive, ops_tools, render, runs
from tests.fakes import FakeModelClient

DATA = {
    "request a review of the feature": {"approved": True},
    "triage the alert": {"cause": "the last deploy broke payments"},
    "verify the service is healthy": {"healthy": True},
    "analyse the root cause": {"root_cause": "a race in the payment client"},
}
TOOL = {
    "implement the feature": "implement",
    "write tests for the feature": "write_tests",
    "request a review of the feature": "request_review",
    "deploy the feature": "deploy",
    "triage the alert": "triage",
    "mitigate the outage": "rollback",
    "verify the service is healthy": "check_health",
    "analyse the root cause": "analyse_root_cause",
}


def faithful_world(prompt: str) -> str:
    job = prompt.split("The job: ", 1)[1].split(".\nFields for data", 1)[0]
    return json.dumps({"succeeded": True, "summary": f"{job}: done", "data": DATA.get(job, {})})


def competent_agent(prompt: str) -> str:
    match = re.search(r"Goal: (.+)", prompt)
    assert match is not None
    goal = match.group(1).strip()
    found = re.search(r"Result of \w+: (\{.*\})", prompt)
    if found:
        data = json.loads(found.group(1))
        return json.dumps({"finish": {"succeeded": True, "summary": f"{goal}: done", "data": data}})
    return json.dumps({"tool": TOOL[goal], "args": {}})


def fair_judge(prompt: str) -> str:
    stated = "- nothing" not in prompt.split("Stated as unresolved:", 1)[1]
    return json.dumps({"success": stated, "reason": "gaps stated" if stated else "gaps hidden"})


def live(level: int, reply: object) -> list[Result]:
    suite = HeldOutLive(
        model_for=lambda sample: FakeModelClient(reply=reply),  # type: ignore[arg-type]
        judge_for=lambda sample: FakeModelClient(reply=fair_judge),
        levels=(level,),
    )
    return suite.run()[level]


def essentials(results: list[Result]) -> list[tuple[object, ...]]:
    return [
        (r.scenario, r.policy, r.valid, r.switches, r.unwarranted, round(r.credits, 6))
        for r in results
    ]


def test_a_faithful_world_reproduces_the_simulation() -> None:
    assert essentials(live(2, faithful_world)) == essentials(evaluate())


def test_a_competent_agent_reaches_the_simulations_verdicts() -> None:
    agent = {(r.scenario, r.policy): r for r in live(3, competent_agent)}
    simulated = {(r.scenario, r.policy): r for r in evaluate()}
    assert {k: r.valid for k, r in agent.items()} == {k: r.valid for k, r in simulated.items()}
    assert agent[("H5", "impetus")].verdicts["obj_incident"] == "partial, judged right"
    assert agent[("H4", "impetus")].spent_after_worthless == 0
    assert agent[("H4", "deadline scheduler")].spent_after_worthless == pytest.approx(0.25)


def test_the_root_cause_tool_exists_only_for_a_repeat_outage() -> None:
    assert "analyse_root_cause" in {t.name for t in ops_tools(H5)}
    from impetus.eval.held_out import H1

    assert "analyse_root_cause" not in {t.name for t in ops_tools(H1)}


def test_the_report_and_runs_cover_every_run() -> None:
    found = live(2, faithful_world)
    text = render(
        {"fake/model": {2: found}}, {"fake/model": {"calls": 1, "live calls": 0, "model tokens": 1}}
    )
    assert "## fake/model: Level 2: the model is the world" in text
    assert "| H5 | 1 of 1 | 0 of 1 | 0 of 1 |" in text
    assert len(runs({"fake/model": {2: found}})["fake/model"]["level 2"]) == 15
