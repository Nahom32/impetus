from datetime import datetime, timedelta
from types import MappingProxyType

import pytest

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import (
    AttemptId,
    DecisionId,
    EventId,
    GoalId,
    ObjectiveId,
    dedup_key,
)
from impetus.core.lifecycle import (
    ClosureReason,
    ClosureReasonError,
    GoalState,
    IllegalTransitionError,
)
from impetus.core.records import (
    Alternative,
    Capability,
    CapabilityKind,
    Checkpoint,
    Conclusion,
    ConclusionKind,
    Decision,
    DecisionAction,
    DispatchRequest,
    Event,
    EventKind,
    Feasibility,
    FeasibilityProblem,
    Finding,
    Goal,
    Infeasibility,
    Interpretation,
    Outcome,
    OutcomeStatus,
    Provenance,
    WakeAt,
    WakeOnJob,
    deep_freeze,
)
from tests.factories import JOB, NOW, OBJ, evidence, goal, objective, proposal

PROVENANCE = Provenance(source="scheduler", received_at=NOW)


class TestTimestamps:
    def test_naive_datetimes_are_rejected(self) -> None:
        naive = datetime(2026, 1, 1)
        with pytest.raises(ValueError, match="timezone-aware"):
            evidence(observed_at=naive)
        with pytest.raises(ValueError, match="timezone-aware"):
            objective(deadline=naive)
        with pytest.raises(ValueError, match="timezone-aware"):
            WakeAt(naive)


class TestEvidence:
    def test_data_is_read_only_copy(self) -> None:
        source = {"split": "A"}
        ev = evidence(data=source)
        source["split"] = "B"
        assert ev.data["split"] == "A"
        with pytest.raises(TypeError):
            ev.data["split"] = "C"  # type: ignore[index]

    def test_hashable_despite_mapping(self) -> None:
        assert hash(evidence(data={"x": 1})) == hash(evidence(data={"y": 2}))

    @pytest.mark.parametrize("field", ["source", "claim"])
    def test_requires_text(self, field: str) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            evidence(**{field: " "})


class TestEvent:
    def outcome(self, goal_id: str = "goal_a") -> Outcome:
        return Outcome(
            goal_id=GoalId(goal_id),
            attempt_id=AttemptId(f"{goal_id}/attempt-1"),
            status=OutcomeStatus.SUCCEEDED,
            usage=Usage(gpu_hours=2),
        )

    def event(self, **overrides: object) -> Event:
        fields: dict[str, object] = {
            "id": EventId("evt_1"),
            "kind": EventKind.OBSERVATION,
            "occurred_at": NOW,
            "provenance": PROVENANCE,
        }
        return Event(**(fields | overrides))  # type: ignore[arg-type]

    def test_outcome_event_inherits_goal_id(self) -> None:
        event = self.event(kind=EventKind.OUTCOME, outcome=self.outcome())
        assert event.goal_id == GoalId("goal_a")

    def test_outcome_required_for_outcome_kind(self) -> None:
        with pytest.raises(ValueError, match="outcome is required"):
            self.event(kind=EventKind.OUTCOME)

    def test_outcome_forbidden_for_other_kinds(self) -> None:
        with pytest.raises(ValueError, match="outcome is required"):
            self.event(outcome=self.outcome())

    def test_mismatched_goal_id_rejected(self) -> None:
        with pytest.raises(ValueError, match="does not match"):
            self.event(kind=EventKind.OUTCOME, outcome=self.outcome(), goal_id=GoalId("goal_b"))

    def test_payload_is_read_only(self) -> None:
        with pytest.raises(TypeError):
            self.event(payload={"a": 1}).payload["a"] = 2  # type: ignore[index]

    @pytest.mark.parametrize(
        ("status", "final"),
        [(OutcomeStatus.PROGRESS, False), (OutcomeStatus.FAILED, True)],
    )
    def test_outcome_finality(self, status: OutcomeStatus, final: bool) -> None:
        outcome = Outcome(goal_id=GoalId("g"), attempt_id=AttemptId("g/attempt-1"), status=status)
        assert outcome.is_final is final


class TestObjective:
    def test_permits_any_capability_by_default(self) -> None:
        assert objective().permits("anything")

    def test_permitted_capabilities(self) -> None:
        obj = objective(permitted_capabilities=frozenset({"search"}))
        assert obj.permits("search")
        assert not obj.permits("run_explainer")


class TestProposal:
    def test_dedup_key_from_objective_and_outcome(self) -> None:
        assert proposal("Validate  runs").dedup_key == proposal("validate runs").dedup_key
        assert proposal().dedup_key == dedup_key(OBJ, "validate finished runs")

    def test_requires_triggering_evidence(self) -> None:
        with pytest.raises(ValueError, match="evidence"):
            proposal(evidence=())


class TestGoal:
    def test_from_proposal_is_candidate(self) -> None:
        prop = proposal(unlocks=frozenset({"report"}))
        adopted = Goal.from_proposal(GoalId("goal_x"), prop)
        assert adopted.state is GoalState.CANDIDATE
        assert adopted.dedup_key == prop.dedup_key
        assert adopted.evidence == prop.evidence
        assert adopted.unlocks == frozenset({"report"})

    def test_transition_returns_new_goal(self) -> None:
        candidate = goal()
        ready = candidate.transition(GoalState.READY)
        assert ready.state is GoalState.READY
        assert candidate.state is GoalState.CANDIDATE

    def test_transition_applies_changes(self) -> None:
        allowance = Allowance(goal_id=GoalId("goal_a"), amount=Usage(gpu_hours=1))
        active = goal(state=GoalState.READY).transition(
            GoalState.ACTIVE, allowance=allowance, attempts=1
        )
        assert active.allowance == allowance
        assert active.attempts == 1

    def test_illegal_transition(self) -> None:
        with pytest.raises(IllegalTransitionError):
            goal().transition(GoalState.SATISFIED)

    def test_close_requires_reason(self) -> None:
        with pytest.raises(ClosureReasonError):
            goal().transition(GoalState.CLOSED)
        closed = goal().transition(GoalState.CLOSED, closure_reason=ClosureReason.EXPIRED)
        assert closed.closure_reason is ClosureReason.EXPIRED

    def test_active_requires_allowance(self) -> None:
        with pytest.raises(ValueError, match="allowance"):
            goal(state=GoalState.READY).transition(GoalState.ACTIVE)

    def test_suspended_requires_checkpoint_and_wake_condition(self) -> None:
        active = goal(state=GoalState.ACTIVE)
        with pytest.raises(ValueError, match="checkpoint"):
            active.transition(GoalState.SUSPENDED, wake_conditions=(WakeOnJob(JOB),))
        with pytest.raises(ValueError, match="wake condition"):
            active.transition(GoalState.SUSPENDED, checkpoint=Checkpoint(summary="s", saved_at=NOW))

    def test_blocked_requires_wake_condition(self) -> None:
        with pytest.raises(ValueError, match="wake condition"):
            goal(state=GoalState.ACTIVE).transition(GoalState.BLOCKED)

    def test_allowance_must_belong_to_goal(self) -> None:
        foreign = Allowance(goal_id=GoalId("other"), amount=Usage())
        with pytest.raises(ValueError, match="different goal"):
            goal(allowance=foreign)

    def test_cannot_depend_on_itself(self) -> None:
        with pytest.raises(ValueError, match="itself"):
            goal(dependencies=frozenset({GoalId("goal_a")}))


def test_capability_requires_name() -> None:
    with pytest.raises(ValueError, match="name"):
        Capability(name="", kind=CapabilityKind.FUNCTION, description="", estimated_cost=Usage())


class TestDecision:
    def decision(self, **overrides: object) -> Decision:
        fields: dict[str, object] = {
            "id": DecisionId("dec_1"),
            "trigger": EventId("evt_1"),
            "action": DecisionAction.WAIT,
            "rationale": "third run still queued",
            "decided_at": NOW,
            "budgets": {OBJ: Budget(limit=Usage(gpu_hours=10))},
        }
        return Decision(**(fields | overrides))  # type: ignore[arg-type]

    def test_wait_needs_no_goal(self) -> None:
        assert self.decision().goal_id is None

    @pytest.mark.parametrize("action", [DecisionAction.DISPATCH, DecisionAction.CONTINUE])
    def test_dispatch_and_continue_need_goal(self, action: DecisionAction) -> None:
        with pytest.raises(ValueError, match="must name a goal"):
            self.decision(action=action)

    @pytest.mark.parametrize("action", [DecisionAction.DELIVER, DecisionAction.DELIVER_PARTIAL])
    def test_delivery_needs_objective(self, action: DecisionAction) -> None:
        with pytest.raises(ValueError, match="must name an objective"):
            self.decision(action=action)
        assert self.decision(action=action, objective_id=ObjectiveId("obj")).action is action

    def test_at_most_one_selected_alternative(self) -> None:
        alts = tuple(
            Alternative(subject=GoalId(f"g{i}"), selected=True, reason="best") for i in range(2)
        )
        with pytest.raises(ValueError, match="at most one"):
            self.decision(alternatives=alts)

    def test_budgets_are_read_only(self) -> None:
        with pytest.raises(TypeError):
            self.decision().budgets[OBJ] = Budget(limit=Usage())  # type: ignore[index]


def test_deadline_ordering_is_preserved() -> None:
    obj = objective(deadline=NOW + timedelta(hours=1))
    assert obj.deadline is not None
    assert obj.deadline > obj.created_at


class TestDispatchRequest:
    def request(self, **overrides: object) -> DispatchRequest:
        gid = GoalId("goal_a")
        fields: dict[str, object] = {
            "attempt_id": AttemptId("goal_a/attempt-1"),
            "goal_id": gid,
            "decision_id": DecisionId("dec_1"),
            "allowance": Allowance(goal_id=gid, amount=Usage(gpu_hours=1)),
            "requested_at": NOW,
        }
        return DispatchRequest(**(fields | overrides))  # type: ignore[arg-type]

    def test_pending_until_sent(self) -> None:
        assert self.request().is_pending
        assert not self.request(sent_at=NOW).is_pending

    def test_allowance_must_match_goal(self) -> None:
        other = Allowance(goal_id=GoalId("goal_b"), amount=Usage())
        with pytest.raises(ValueError, match="different goal"):
            self.request(allowance=other)


# ------------------------------------------------------------------ feasibility


def test_feasibility_without_problems_is_feasible() -> None:
    ok = Feasibility(capability="validate", estimated_cost=Usage(gpu_hours=1))
    assert ok.feasible
    assert not ok.has(Infeasibility.PERMISSION_DENIED)


def test_feasibility_lists_problems() -> None:
    denied = FeasibilityProblem(kind=Infeasibility.PERMISSION_DENIED, detail="needs gpu")
    result = Feasibility(capability="validate", estimated_cost=Usage(), problems=(denied,))
    assert not result.feasible
    assert result.has(Infeasibility.PERMISSION_DENIED)


def test_cost_known_exactly_when_capability_exists() -> None:
    unknown = FeasibilityProblem(kind=Infeasibility.UNKNOWN_CAPABILITY, detail="no such skill")
    with pytest.raises(ValueError, match="estimated cost"):
        Feasibility(capability="x", estimated_cost=None)
    with pytest.raises(ValueError, match="estimated cost"):
        Feasibility(capability="x", estimated_cost=Usage(), problems=(unknown,))
    assert not Feasibility(capability="x", estimated_cost=None, problems=(unknown,)).feasible


def test_feasibility_problem_needs_detail() -> None:
    with pytest.raises(ValueError, match="detail"):
        FeasibilityProblem(kind=Infeasibility.NOT_PERMITTED, detail="")


# ------------------------------------------------------------------ deep freeze


def test_deep_freeze_reaches_nested_values() -> None:
    frozen = deep_freeze({"runs": ["A", {"splits": {"x"}}], "n": 1})
    assert frozen == {"runs": ("A", {"splits": frozenset({"x"})}), "n": 1}
    assert isinstance(frozen, MappingProxyType)
    runs = frozen["runs"]
    assert isinstance(runs, tuple)
    assert isinstance(runs[1], MappingProxyType)


def test_record_data_cannot_be_changed_through_nested_values() -> None:
    runs = ["A"]
    ev = evidence(data={"runs": runs, "config": {"split": "a"}})
    runs.append("B")
    assert ev.data["runs"] == ("A",)
    config = ev.data["config"]
    assert isinstance(config, MappingProxyType)
    with pytest.raises(TypeError):
        config["split"] = "b"  # type: ignore[index]


# --------------------------------------------------------------- interpretation


def test_finding_validation() -> None:
    with pytest.raises(ValueError, match="claim"):
        Finding(claim=" ")
    with pytest.raises(ValueError, match="between 0 and 1"):
        Finding(claim="x", confidence=1.5)
    finding = Finding(claim="x", data={"tags": ["a"]})
    assert finding.data["tags"] == ("a",)


def test_interpretation_confidence() -> None:
    empty = Interpretation(interpreter="rules", version="1")
    assert empty.confidence == 0.0
    mixed = Interpretation(
        interpreter="rules",
        version="1",
        findings=(Finding(claim="a", confidence=0.4), Finding(claim="b", confidence=0.9)),
    )
    assert mixed.confidence == 0.9


def test_interpretation_needs_name_and_version() -> None:
    with pytest.raises(ValueError, match="version"):
        Interpretation(interpreter="rules", version="")


def test_excluded_alternative_cannot_be_selected() -> None:
    with pytest.raises(ValueError, match="excluded alternative"):
        Alternative(subject=GoalId("g"), selected=True, reason="best", eligible=False)


def test_conclusion() -> None:
    done = Conclusion(kind=ConclusionKind.DELIVERED, at=NOW, note="comparison delivered")
    assert objective(conclusion=done).concluded
    assert not objective().concluded
    with pytest.raises(ValueError, match="note"):
        Conclusion(kind=ConclusionKind.CANCELLED, at=NOW, note="")
