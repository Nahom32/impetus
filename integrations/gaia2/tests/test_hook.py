"""The hook that puts a controller in charge of ARE's agent.

Run with the adapter's environment, from the repository root::

    PYTHONPATH=integrations/gaia2 \
        integrations/gaia2/.venv/bin/python -m pytest integrations/gaia2/tests

The end-to-end test uses ARE's ``mock`` model provider (no model calls, no
cost) on the first execution scenario, from a folder ``prepare_split.py``
wrote, named by ``GAIA2_LOCAL``; without it, that test is skipped::

    GAIA2_LOCAL=local-gaia2 PYTHONPATH=integrations/gaia2 \
        integrations/gaia2/.venv/bin/python -m pytest integrations/gaia2/tests
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from are.simulation.agents.default_agent.tools.json_action_executor import (
    parse_json_tool_call,
)
from are.simulation.agents.llm.types import MessageRole
from impetus_are.hook import (
    CONTINUE,
    NOTE_PREFIX,
    WAIT_TOOL,
    AgentView,
    ControlledEngine,
    Decision,
    Kind,
    view_of,
    wait_action,
)

GAIA2 = Path(__file__).resolve().parents[1]
LOCAL = os.environ.get("GAIA2_LOCAL")


@dataclass
class FakeLog:
    kind: str
    content: str = ""
    tool_name: str = ""

    def get_type(self) -> str:
        return self.kind


@dataclass
class FakeAgent:
    logs: list[FakeLog] = field(default_factory=list)
    now: float = 1000.0

    def get_agent_logs(self) -> list[FakeLog]:
        return self.logs

    def make_timestamp(self) -> float:
        return self.now


@dataclass
class Fixed:
    decision: Decision
    seen: list[AgentView] = field(default_factory=list)

    def decide(self, view: AgentView) -> Decision:
        self.seen.append(view)
        return self.decision


@dataclass
class Inner:
    calls: list[list[dict[str, Any]]] = field(default_factory=list)
    model_name: str = "inner-model"

    def __call__(
        self, messages: list[dict[str, Any]], stop_sequences: Any = None, **kw: Any
    ) -> Any:
        self.calls.append(messages)
        return "Thought: ok", {"prompt_tokens": 1}


MESSAGES = [{"role": MessageRole.USER, "content": "do the task"}]


def test_the_wait_action_is_what_are_parses_as_a_wait() -> None:
    text = wait_action(300, "Waiting for the email.")
    tool, arguments = parse_json_tool_call(text.split("Action:", 1)[1])
    assert (tool, arguments) == (WAIT_TOOL, {"timeout": 300})
    assert text.startswith("Thought: Waiting for the email.")


def test_continue_calls_the_model_with_the_prompt_unchanged() -> None:
    inner = Inner()
    engine = ControlledEngine(inner, Fixed(CONTINUE), FakeAgent())
    assert engine(MESSAGES) == ("Thought: ok", {"prompt_tokens": 1})
    assert inner.calls == [MESSAGES]
    assert engine.decisions == {"continue": 1}


def test_wait_makes_no_model_call() -> None:
    inner = Inner()
    engine = ControlledEngine(inner, Fixed(Decision(Kind.WAIT, timeout=60)), FakeAgent())
    text, meta = engine(MESSAGES)
    assert inner.calls == []
    assert WAIT_TOOL in text
    assert meta is not None
    assert meta["prompt_tokens"] == 0


def test_act_adds_one_marked_note_as_a_user_message() -> None:
    inner = Inner()
    engine = ControlledEngine(
        inner, Fixed(Decision(Kind.ACT, note="The email arrived.")), FakeAgent()
    )
    engine(MESSAGES)
    [sent] = inner.calls
    assert sent[:-1] == MESSAGES
    assert sent[-1] == {"role": MessageRole.USER, "content": NOTE_PREFIX + "The email arrived."}


def test_the_engine_passes_other_attributes_through() -> None:
    assert ControlledEngine(Inner(), Fixed(CONTINUE)).model_name == "inner-model"


def test_the_view_holds_only_what_the_agent_sees() -> None:
    agent = FakeAgent(
        logs=[
            FakeLog("system_prompt", "you are an agent"),
            FakeLog("task", "forward the pdf Greg will send"),
            FakeLog("tool_call", tool_name="Emails__list_emails"),
            FakeLog("observation", "no emails"),
            FakeLog("environment_notifications", "New email from Greg"),
            FakeLog("llm_input", "the whole prompt"),
        ],
        now=1234.5,
    )
    assert view_of(agent) == AgentView(
        now=1234.5,
        tasks=("forward the pdf Greg will send",),
        notifications=("New email from Greg",),
        tool_calls=("Emails__list_emails",),
        observations=("no emails",),
    )


def run_system(tmp: Path, system: str, controller: str = "continue") -> dict[str, Any]:
    totals = tmp / f"{system}-{controller}.json"
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "impetus_are.run",
            "--system",
            system,
            "--controller",
            controller,
            "--totals",
            str(totals),
            "--",
            "run",
            "-d",
            str(LOCAL),
            "--config",
            "execution",
            "--split",
            "validation",
            "--limit",
            "1",
            "--num_runs",
            "1",
            "--executor_type",
            "thread",
            "-a",
            "default",
            "-mp",
            "mock",
            "-m",
            "mock",
            "--output_dir",
            str(tmp / f"out-{system}-{controller}"),
        ],
        check=True,
        capture_output=True,
        env={"PYTHONPATH": str(GAIA2), "HF_HUB_OFFLINE": "1", "PATH": "/usr/bin:/bin"},
        timeout=300,
    )
    assert done.returncode == 0
    [trace] = (tmp / f"out-{system}-{controller}" / "hf").glob("*.json")
    completed = json.loads(trace.read_text())["completed_events"]
    agent_actions = [e["event_id"] for e in completed if e.get("event_type") == "AGENT"]
    return json.loads(totals.read_text()) | {"agent_actions": agent_actions}


@pytest.mark.skipif(
    not (LOCAL and (Path(LOCAL) / "execution" / "validation").is_dir()),
    reason="set GAIA2_LOCAL to a folder prepare_split.py wrote, with the execution split",
)
def test_with_a_controller_that_always_continues_b_is_a(tmp_path: Path) -> None:
    a, b = run_system(tmp_path, "A"), run_system(tmp_path, "B")
    assert b["agents"] == 1
    assert b["decisions"] == {"continue": b["calls"]}
    for key in ("calls", "failed_calls", "prompt_tokens", "completion_tokens"):
        assert a[key] == b[key], key


@pytest.mark.skipif(
    not (LOCAL and (Path(LOCAL) / "execution" / "validation").is_dir()),
    reason="set GAIA2_LOCAL to a folder prepare_split.py wrote, with the execution split",
)
def test_a_wait_decision_runs_as_are_s_own_wait_with_no_model_call(tmp_path: Path) -> None:
    a, b = run_system(tmp_path, "A"), run_system(tmp_path, "B", "wait-once")
    assert b["decisions"]["wait"] == 1
    waits_b = [e for e in b["agent_actions"] if "SystemApp.wait_for_notification" in e]
    waits_a = [e for e in a["agent_actions"] if "SystemApp.wait_for_notification" in e]
    assert (len(waits_b), len(waits_a)) == (1, 0)  # ARE ran it as the agent's own action
    # The mock agent runs to its step limit; the wait took one step in place of a model call.
    assert b["calls"] == a["calls"] - 1


@pytest.mark.skipif(
    not (LOCAL and (Path(LOCAL) / "execution" / "validation").is_dir()),
    reason="set GAIA2_LOCAL to a folder prepare_split.py wrote, with the execution split",
)
def test_the_impetus_controller_runs_inside_are_end_to_end(tmp_path: Path) -> None:
    a, b = run_system(tmp_path, "A"), run_system(tmp_path, "B", "impetus")
    # The mock model's reply is no plan, so impetus waits for nothing: one model
    # call to read the task, then every step goes ahead as in A.
    assert b["calls"] == a["calls"] + 1
    assert b["decisions"] == {"continue": a["calls"]}


@pytest.mark.filterwarnings("ignore::DeprecationWarning")  # ARE's judge modules, on import
def test_the_judge_reads_a_lowercase_verdict_as_the_verdict() -> None:
    from are.simulation.validation.prompts import SIGNATURE_CHECKER_TEMPLATES
    from are.simulation.validation.utils.llm_utils import LLMChecker
    from impetus_are.run import read_verdicts_in_any_case

    def judge(answer: str) -> LLMChecker:
        def engine(messages: Any, **kw: Any) -> tuple[str, None]:
            return f"- Reasoning: ...\n- Evaluation: {answer}", None

        return LLMChecker(engine, SIGNATURE_CHECKER_TEMPLATES, 1, "[[True]]", "[[False]]")

    args = {"agent_action_call": "content: Hi\n\nAurélien", "user_name": "Aurélien LaFleur"}
    read_verdicts_in_any_case()
    assert judge("[[true]]")(args) is True  # Gemini 3.8 Flash's form
    assert judge("[[True]]")(args) is True
    assert judge("[[false]]")(args) is False
    assert judge("no verdict")(args) is None
