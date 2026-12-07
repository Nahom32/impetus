from typing import Any

import pytest

from impetus.capabilities.registry import SkillRegistry
from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import DeliveryCheck
from impetus.core.records import Outcome, OutcomeStatus
from impetus.domains.support import Settings, pack
from impetus.domains.support.checks import LogsReceived, TicketResolved
from impetus.domains.support.settings import REQUEST_LOGS
from impetus.domains.support.skills import skills
from impetus.runtime.build import build
from impetus.runtime.config import ConfigError, parse
from impetus.store.memory import MemoryGoalStore
from tests.factories import proposal
from tests.unit.domains.support.helpers import found, state, work


def test_loads_from_configuration() -> None:
    runtime = build(parse({"domain": {"pack": "impetus.domains.support"}}), store=MemoryGoalStore())
    assert runtime.domain is not None
    assert runtime.domain.name == "support"
    assert [c.name for c in runtime.agent.capabilities.available()] == [
        "analyze_logs",
        "file_feature_request",
        "kb_search",
        "reply_customer",
        "reproduce_issue",
        "request_logs",
    ]
    assert sorted(m.name for m in runtime.agent.motives) == [
        "diagnose_from_logs",
        "feature_request",
        "offer_workaround",
        "resolve_ticket",
        "triage_ticket",
    ]


def test_settings() -> None:
    assert Settings.parse({}) == Settings()
    assert Settings.parse({"reproduce_cost": {"credits": 8}}).reproduce_cost == Usage(credits=8)
    with pytest.raises(ConfigError, match=r"unknown key\(s\) in domain.options"):
        pack({"tickets": 3})


def test_filing_a_feature_request_needs_approval() -> None:
    request = proposal(
        "file a feature request: dark mode", required_capability="file_feature_request"
    )
    denied = SkillRegistry(skills(Settings())).assess(request, state())
    assert [p.detail for p in denied.problems] == ["file_feature_request needs product_approval"]


def outcome(status: OutcomeStatus = OutcomeStatus.SUCCEEDED, **data: Any) -> Outcome:
    evidence = (found("result", **data),) if data else ()
    return Outcome(
        goal_id=GoalId("g"), attempt_id=AttemptId("g/attempt-1"), status=status, evidence=evidence
    )


def test_asking_for_logs_is_done_only_when_they_arrive() -> None:
    check = LogsReceived()
    asking = work("l", REQUEST_LOGS, GoalState.BLOCKED)
    assert check.passed(asking, outcome(logs="logs/upload.log"), state())
    assert not check.passed(asking, outcome(), state())  # the request went out; no logs yet
    assert not check.passed(asking, outcome(OutcomeStatus.FAILED, logs="x"), state())
    assert check.passed(work("s", "search known issues", GoalState.READY), outcome(), state())


def test_the_ticket_is_resolved_once_the_fix_is_sent() -> None:
    check = TicketResolved()
    assert isinstance(check, DeliveryCheck)
    snap = state(work("f", "send the fix: upgrade to 2.4"))
    objective = next(iter(snap.objectives.values()))
    assert check.ready(objective, snap) == "the customer has the fix (upgrade to 2.4)"
    pending = state(work("f", "send the fix: upgrade to 2.4", GoalState.READY))
    assert check.ready(objective, pending) is None
    assert check.ready(objective, state(work("w", "send the workaround for KB-17"))) is None


def test_the_agents_own_work_holds_the_foreground_only_when_asked() -> None:
    def foreground(settings: Settings) -> list[str]:
        return sorted(s.name for s in skills(settings) if s.foreground)

    assert foreground(Settings()) == []
    assert foreground(Settings.parse({"foreground": True})) == [
        "analyze_logs",
        "kb_search",
        "reply_customer",
        "reproduce_issue",
    ]
    with pytest.raises(ConfigError, match="must be true or false"):
        pack({"foreground": 1})
