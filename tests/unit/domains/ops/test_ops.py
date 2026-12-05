"""The ops pack's motives, delivery check, and skills, on fixture snapshots."""

from datetime import timedelta
from typing import Any

from impetus.core.budget import Budget, Usage
from impetus.core.ids import AttemptId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Outcome,
    OutcomeStatus,
    Provenance,
)
from impetus.core.snapshot import Snapshot
from impetus.domains.ops import pack
from impetus.domains.ops.checks import OpsDelivered
from impetus.domains.ops.motives import (
    FeatureProgress,
    HealthReport,
    IncidentProgress,
    RespondToAlert,
    ShipFeature,
)
from impetus.domains.ops.settings import (
    DEPLOY,
    IMPLEMENT,
    MITIGATE,
    REVIEW,
    ROOT_CAUSE,
    TESTS,
    TRIAGE,
    VERIFY,
    Settings,
)
from tests.factories import NOW, OBJ, goal, objective

SETTINGS = Settings()


def found(claim: str, **data: Any) -> Evidence:
    return Evidence(source="executor", claim=claim, observed_at=NOW, data=data)


def work(
    name: str, outcome: str, state: GoalState = GoalState.SATISFIED, *evidence: Evidence
) -> Goal:
    return goal(name, state, target_outcome=outcome, evidence=evidence)


def snap(*goals: Goal) -> Snapshot:
    return Snapshot(
        taken_at=NOW, objectives=[objective(budget=Budget(limit=Usage(credits=6)))], goals=goals
    )


def finished(goal_id: str) -> Event:
    return Event(
        id=EventId(f"evt_{goal_id}"),
        kind=EventKind.OUTCOME,
        occurred_at=NOW,
        provenance=Provenance(source="executor", received_at=NOW),
        outcome=Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=OutcomeStatus.SUCCEEDED,
        ),
    )


def request() -> Event:
    return Event(
        id=EventId("evt_request"),
        kind=EventKind.USER_REQUEST,
        occurred_at=NOW,
        provenance=Provenance(source="pm", received_at=NOW),
        objective_id=OBJ,
        payload={"principal": "pm", "text": "ship feature F"},
    )


def observed(claim: str, *, minutes: int = 0, **data: Any) -> Event:
    return Event(
        id=EventId(f"evt_obs_{minutes}"),
        kind=EventKind.OBSERVATION,
        occurred_at=NOW + timedelta(minutes=minutes),
        provenance=Provenance(source="monitoring", received_at=NOW),
        objective_id=OBJ,
        payload={"claim": claim, "refs": [], "data": data},
    )


ALERT: dict[str, Any] = {"alert": "SEV-1", "service": "checkout"}


def test_the_pack_marks_its_own_work_as_foreground() -> None:
    made = pack({})
    foreground = {s.name for s in made.skills if s.foreground}
    assert foreground == {"implement", "write_tests", "triage", "verify", "analyse_root_cause"}
    assert {s.name for s in made.skills} - foreground == {"request_review", "deploy", "mitigate"}
    assert [m.name for m in made.motives] == [
        "ship_feature",
        "feature_progress",
        "respond_to_alert",
        "incident_progress",
        "health_report",
    ]


def test_a_request_proposes_implementing_once() -> None:
    [implement] = ShipFeature(SETTINGS).propose(request(), snap())
    assert (implement.target_outcome, implement.required_capability) == (IMPLEMENT, "implement")
    assert implement.estimated_cost == Usage(credits=1, minutes=240)
    assert (
        ShipFeature(SETTINGS).propose(request(), snap(work("i", IMPLEMENT, GoalState.ACTIVE))) == []
    )


def test_the_feature_moves_step_by_step_and_ships_only_if_approved() -> None:
    progress = FeatureProgress(SETTINGS)
    [tests] = progress.propose(finished("i"), snap(work("i", IMPLEMENT)))
    assert tests.target_outcome == TESTS
    [review] = progress.propose(finished("t"), snap(work("i", IMPLEMENT), work("t", TESTS)))
    assert review.target_outcome == REVIEW
    rejected = snap(
        work("i", IMPLEMENT), work("t", TESTS), work("r", REVIEW, GoalState.SATISFIED, found("no"))
    )
    assert progress.propose(finished("r"), rejected) == []
    approved = snap(
        work("i", IMPLEMENT),
        work("t", TESTS),
        work("r", REVIEW, GoalState.SATISFIED, found("lgtm", approved=True)),
    )
    [deploy] = progress.propose(finished("r"), approved)
    assert (deploy.target_outcome, deploy.required_capability) == (DEPLOY, "deploy")


def test_an_alert_proposes_a_triage_and_a_repeat_page_folds_into_it() -> None:
    respond = RespondToAlert(SETTINGS)
    [triage] = respond.propose(observed("checkout is down", **ALERT), snap())
    assert (triage.target_outcome, triage.required_capability) == (TRIAGE, "triage")
    # a duplicate page while triaging proposes the same outcome, which folds into it
    [again] = respond.propose(
        observed("checkout is down", minutes=20, **ALERT),
        snap(work("tr", TRIAGE, GoalState.ACTIVE)),
    )
    assert again.dedup_key == triage.dedup_key
    # once triaged, a later page changes nothing
    assert (
        respond.propose(observed("still down", minutes=40, **ALERT), snap(work("tr", TRIAGE))) == []
    )
    assert respond.propose(observed("all quiet"), snap()) == []


def test_an_incident_moves_from_triage_to_a_verified_service() -> None:
    progress = IncidentProgress(SETTINGS)
    [mitigate] = progress.propose(finished("tr"), snap(work("tr", TRIAGE)))
    assert (mitigate.target_outcome, mitigate.required_capability) == (MITIGATE, "mitigate")
    [verify] = progress.propose(finished("m"), snap(work("tr", TRIAGE), work("m", MITIGATE)))
    assert verify.target_outcome == VERIFY
    done = snap(work("tr", TRIAGE), work("m", MITIGATE), work("v", VERIFY))
    assert progress.propose(finished("v"), done) == []  # not a repeat outage


def test_a_repeat_outage_needs_its_root_cause_and_keeps_asking() -> None:
    repeat = found("checkout down again", alert="SEV-1", repeat=True)
    goals = (
        work("tr", TRIAGE, GoalState.SATISFIED, repeat),
        work("m", MITIGATE),
        work("v", VERIFY),
    )
    progress = IncidentProgress(SETTINGS)
    [root] = progress.propose(finished("v"), snap(*goals))
    assert (root.target_outcome, root.estimated_cost) == (
        ROOT_CAUSE,
        Usage(credits=3.5, minutes=180),
    )
    # raised again on later outcomes while it is not done, so stopping can see it
    [again] = progress.propose(finished("m"), snap(*goals))
    assert again.target_outcome == ROOT_CAUSE


def test_a_health_report_proposes_verifying_an_open_incident() -> None:
    report = HealthReport(SETTINGS)
    healthy = observed("checkout is healthy again", minutes=40, healthy=True)
    [verify] = report.propose(
        healthy, snap(work("tr", TRIAGE), work("m", MITIGATE, GoalState.BLOCKED))
    )
    assert verify.target_outcome == VERIFY
    assert report.propose(healthy, snap()) == []  # no incident to close
    assert (
        report.propose(healthy, snap(work("tr", TRIAGE), work("v", VERIFY, GoalState.ACTIVE))) == []
    )


def test_each_objective_is_delivered_by_its_own_check() -> None:
    check = OpsDelivered()
    obj = objective(budget=Budget(limit=Usage(credits=6)))
    assert check.ready(obj, snap()) is None
    assert (
        check.ready(obj, snap(work("i", IMPLEMENT), work("d", DEPLOY, GoalState.BLOCKED))) is None
    )
    assert (
        check.ready(obj, snap(work("i", IMPLEMENT), work("d", DEPLOY))) == "the feature is deployed"
    )
    assert (
        check.ready(obj, snap(work("tr", TRIAGE), work("m", MITIGATE, GoalState.BLOCKED))) is None
    )
    healthy = check.ready(obj, snap(work("tr", TRIAGE), work("v", VERIFY)))
    assert healthy == "the service is verified healthy"
    repeat = found("again", alert="SEV-1", repeat=True)
    unexplained = snap(work("tr", TRIAGE, GoalState.SATISFIED, repeat), work("v", VERIFY))
    assert check.ready(obj, unexplained) is None
    explained = snap(
        work("tr", TRIAGE, GoalState.SATISFIED, repeat), work("v", VERIFY), work("rc", ROOT_CAUSE)
    )
    assert check.ready(obj, explained) == "the service is verified healthy"


def test_what_is_left_of_a_feature_and_of_an_incident() -> None:
    from impetus.core.lifecycle import GoalState
    from impetus.domains.ops.checks import OpsLeft
    from impetus.domains.ops.settings import IMPLEMENT, TRIAGE, Settings
    from tests.factories import OBJ, goal, objective, snapshot

    left = OpsLeft(Settings())
    obj = objective()
    assert left.minutes(obj, snapshot(objectives=(obj,))) is None  # no work yet
    implementing = goal("g", GoalState.ACTIVE, objective_id=OBJ, target_outcome=IMPLEMENT)
    feature = snapshot(implementing, objectives=(obj,))
    assert left.minutes(obj, feature) == 240 + 60 + 120 + 30
    triaged = goal("g", GoalState.SATISFIED, objective_id=OBJ, target_outcome=TRIAGE)
    incident = snapshot(triaged, objectives=(obj,))
    assert left.minutes(obj, incident) == 20 + 15
