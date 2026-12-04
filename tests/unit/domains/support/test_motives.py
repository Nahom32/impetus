from impetus.core.budget import Usage
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import OutcomeStatus
from impetus.domains.support.motives import (
    DiagnoseFromLogs,
    FeatureRequest,
    OfferWorkaround,
    ResolveTicket,
    TriageTicket,
)
from impetus.domains.support.settings import (
    DIAGNOSE,
    FIRST_RESPONSE,
    REPRODUCE,
    REQUEST_LOGS,
    RESOLUTION,
    SEARCH,
)
from tests.factories import goal
from tests.unit.domains.support.helpers import (
    SETTINGS,
    finished,
    found,
    observed,
    state,
    ticket,
    work,
)

KNOWN = found("matches KB-17", known_issue="KB-17", workaround="split uploads under 2 GB")
LOGS = found("logs received", logs="logs/upload.log", error="OOM in uploader")
FIXED = found("the uploader buffers whole files", fix="upgrade to 2.4")
UNCLEAR = found("nothing conclusive in the logs", reproduce=True)


def test_a_ticket_asks_for_logs_and_searches_known_issues() -> None:
    logs, search = TriageTicket(SETTINGS).propose(ticket(), state())
    assert (logs.target_outcome, logs.required_capability) == (REQUEST_LOGS, "request_logs")
    assert logs.unlocks == {RESOLUTION}
    assert (search.target_outcome, search.required_capability) == (SEARCH, "kb_search")
    assert search.unlocks == {FIRST_RESPONSE}
    assert logs.evidence[0].claim == "uploads crash on version 2.3"
    already = state(work("l", REQUEST_LOGS, GoalState.BLOCKED), work("s", SEARCH))
    assert TriageTicket(SETTINGS).propose(ticket(), already) == []


def test_a_known_issue_is_answered_with_its_workaround_at_once() -> None:
    [reply] = OfferWorkaround(SETTINGS).propose(finished("s", KNOWN), state(work("s", SEARCH)))
    assert reply.target_outcome == "send the workaround for KB-17"
    assert reply.required_capability == "reply_customer"
    assert reply.unlocks == {FIRST_RESPONSE}
    assert (
        OfferWorkaround(SETTINGS).propose(
            finished("s", found("no match")), state(work("s", SEARCH))
        )
        == []
    )


def test_logs_lead_to_a_diagnosis() -> None:
    [diagnose] = DiagnoseFromLogs(SETTINGS).propose(
        finished("l", LOGS), state(work("l", REQUEST_LOGS))
    )
    assert (diagnose.target_outcome, diagnose.required_capability) == (DIAGNOSE, "analyze_logs")
    assert diagnose.estimated_cost == Usage(credits=4, minutes=60)
    assert diagnose.evidence == (LOGS,)
    assert DiagnoseFromLogs(SETTINGS).propose(finished("s", KNOWN), state(work("s", SEARCH))) == []


def test_a_diagnosis_with_a_fix_proposes_sending_it() -> None:
    snap = state(work("d", DIAGNOSE, GoalState.SATISFIED, FIXED))
    [fix] = ResolveTicket(SETTINGS).propose(finished("d", FIXED), snap)
    assert fix.target_outcome == "send the fix: upgrade to 2.4"
    assert fix.unlocks == {RESOLUTION}


def test_an_inconclusive_diagnosis_keeps_proposing_a_reproduction() -> None:
    snap = state(
        work("d", DIAGNOSE, GoalState.SATISFIED, UNCLEAR),
        work("w", "send the workaround for KB-17"),
    )
    [reproduce] = ResolveTicket(SETTINGS).propose(finished("w"), snap)  # any later outcome
    assert (reproduce.target_outcome, reproduce.required_capability) == (
        REPRODUCE,
        "reproduce_issue",
    )
    assert reproduce.estimated_cost == Usage(credits=15, minutes=120)
    planned = state(
        work("d", DIAGNOSE, GoalState.SATISFIED, UNCLEAR), work("r", REPRODUCE, GoalState.READY)
    )
    assert ResolveTicket(SETTINGS).propose(finished("d", UNCLEAR), planned) == []
    assert ResolveTicket(SETTINGS).propose(finished("d", status=OutcomeStatus.PROGRESS), snap) == []


def test_a_reproduction_that_failed_is_not_proposed_again() -> None:
    failed = goal(
        "r", GoalState.CLOSED, target_outcome=REPRODUCE, closure_reason=ClosureReason.FAILED
    )
    snap = state(work("d", DIAGNOSE, GoalState.SATISFIED, UNCLEAR), failed)
    assert ResolveTicket(SETTINGS).propose(finished("r"), snap) == []


def test_a_reproduction_that_finds_the_fix_resolves_too() -> None:
    snap = state(
        work("d", DIAGNOSE, GoalState.SATISFIED, UNCLEAR),
        work("r", REPRODUCE, GoalState.SATISFIED, FIXED),
    )
    [fix] = ResolveTicket(SETTINGS).propose(finished("r", FIXED), snap)
    assert fix.target_outcome == "send the fix: upgrade to 2.4"


def test_a_feature_request_needs_product_approval() -> None:
    [request] = FeatureRequest(SETTINGS).propose(
        observed("customer wants dark mode", feature="dark mode"), state()
    )
    assert request.target_outcome == "file a feature request: dark mode"
    assert request.required_capability == "file_feature_request"
    assert request.unlocks == frozenset()
    assert FeatureRequest(SETTINGS).propose(observed("thanks!"), state()) == []


def test_a_feature_read_from_a_customer_message_is_proposed_too() -> None:
    message = observed(
        "read the customer's message",
        findings=[
            {"claim": "wants dark mode", "data": {"feature": "dark mode"}, "confidence": 0.8}
        ],
    )
    [request] = FeatureRequest(SETTINGS).propose(message, state())
    assert request.target_outcome == "file a feature request: dark mode"
