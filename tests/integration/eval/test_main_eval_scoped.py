"""The main evaluation's Level 3 on the scoped host (``docs/main-eval-scoped.md``),
with fake models: the research and support tools serve their packs'
capabilities, and an agent that uses the right tool gets the same results on
either host."""

from impetus.eval.llm.planner_runs import (
    LATENCY,
    PLANNER_SCENARIOS,
    PlannerSuite,
    research_tools,
    support_tools,
)
from impetus.eval.llm.report import ModelName, Results, render
from impetus.eval.llm.world import AGREEING
from impetus.runtime.build import build_parts
from impetus.runtime.config import parse
from tests.fakes import FakeModelClient
from tests.integration.eval.test_llm_planner import fair_judge, planner


def _skills(name: str) -> set[str]:
    [planned] = [p for p in PLANNER_SCENARIOS if p.scenario.name == name]
    domain = build_parts(parse(planned.scenario.config)).domain
    assert domain is not None
    return {s.name for s in domain.skills}


def test_the_research_tools_serve_every_research_capability() -> None:
    tools = research_tools(AGREEING, LATENCY)
    assert set().union(*(t.capabilities for t in tools)) == _skills("three runs, agreeing")
    assert {t.name: t.capabilities for t in tools} == {
        "run_explainer": {"run_explainer", "extend_comparison"},
        "rerun_explainer": {"rerun_explainer"},
        "check_splits": {"validate"},
        "search_papers": {"paper_search"},
    }


def test_the_support_tools_serve_every_support_capability() -> None:
    tools = support_tools(known_issue=True, conclusive=True)
    assert set().union(*(t.capabilities for t in tools)) == _skills("ticket resolved")
    assert {t.name: t.capabilities for t in tools} == {
        "fetch_logs": {"request_logs"},
        "search_kb": {"kb_search"},
        "analyze_logs": {"analyze_logs"},
        "reproduce": {"reproduce_issue"},
        "reply": {"reply_customer"},
        "file_feature_request": {"file_feature_request"},
    }


def _suite(scoped: bool) -> PlannerSuite:
    suite = PlannerSuite(
        model_for=lambda planned, system, sample: FakeModelClient(reply=planner),
        judge_for=lambda sample: FakeModelClient(reply=fair_judge),
        scoped=scoped,
    )
    suite.run()
    return suite


def test_an_agent_using_the_right_tools_gets_the_same_results_on_either_host() -> None:
    as_run, scoped = _suite(False), _suite(True)

    def outcomes(suite: PlannerSuite) -> list[tuple[str, str, bool, int]]:
        return [(r.scenario, r.system, r.success.success, r.tool_calls) for r in suite.runs]

    assert outcomes(scoped) == outcomes(as_run)
    assert set(scoped.agent) == {"impetus", "task queue"}
    for counts in scoped.agent.values():
        assert counts["tasks"] > 0
        assert counts["calls to another task's tool"] == 0
        assert counts["malformed replies"] == 0


def test_the_scoped_report_counts_runs_and_the_agents_tasks() -> None:
    result = Results(ModelName.parse("fake/fake-model-1"), planner=_suite(True))
    report = render([result], {}, 1, scoped=True)
    assert report.startswith("# LLM-based evaluation: Level 3 on the scoped host")
    assert "| Runs succeeded | impetus | task queue |" in report
    assert "| **All** |" in report
    assert "| Agent, per system |" in report
    assert "### Level 1" not in report
