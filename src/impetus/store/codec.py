"""JSON encoding of core records for persistence.

Encoders return JSON-native values (dicts, lists, strings, numbers); ``dumps``
turns them into canonical text. Decoders invert them exactly, so
``decode_x(encode_x(r)) == r`` for every record whose free-form ``data`` and
``payload`` mappings hold only JSON-native values (records deep-freeze those
mappings, so lists and tuples compare equal after a round trip). Anything that
is not JSON-serializable is refused.
"""

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import (
    AttemptId,
    DedupKey,
    EventId,
    GoalId,
    JobId,
    ObjectiveId,
    SnapshotId,
)
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import (
    Alternative,
    Authority,
    AuthorityKind,
    Checkpoint,
    Conclusion,
    ConclusionKind,
    Event,
    EventKind,
    Evidence,
    Goal,
    Objective,
    Outcome,
    OutcomeStatus,
    Proposal,
    Provenance,
    WakeAt,
    WakeCondition,
    WakeOnAttempt,
    WakeOnEvent,
    WakeOnGoal,
    WakeOnJob,
)
from impetus.core.snapshot import Snapshot

type JSON = dict[str, Any]


class CodecError(ValueError):
    """A value cannot be encoded or decoded."""


def dumps(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CodecError(f"value is not JSON-serializable: {exc}") from exc


def loads(text: str) -> Any:
    return json.loads(text)


def encode_time(value: datetime) -> str:
    return value.isoformat()


def decode_time(text: str) -> datetime:
    return datetime.fromisoformat(text)


def encode_optional_time(value: datetime | None) -> str | None:
    return None if value is None else encode_time(value)


def decode_optional_time(text: str | None) -> datetime | None:
    return None if text is None else decode_time(text)


def encode_mapping(value: Mapping[str, object]) -> JSON:
    """Copy a free-form mapping as plain JSON values, checking it is JSON-native.

    Records hold these mappings deep-frozen; this turns proxies back into dicts
    and tuples into lists.
    """
    plain = _thaw(value)
    assert isinstance(plain, dict)
    dumps(plain)
    return plain


def _thaw(value: object) -> object:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_thaw(item) for item in value]
    return value


# ----------------------------------------------------------------------- budget


def encode_usage(usage: Usage) -> JSON:
    return usage.as_dict()


def decode_usage(data: Mapping[str, float]) -> Usage:
    return Usage(data)


def encode_budget(budget: Budget) -> JSON:
    return {
        "limit": encode_usage(budget.limit),
        "spent": encode_usage(budget.spent),
        "reserved": encode_usage(budget.reserved),
    }


def decode_budget(data: JSON) -> Budget:
    return Budget(
        limit=decode_usage(data["limit"]),
        spent=decode_usage(data["spent"]),
        reserved=decode_usage(data["reserved"]),
    )


def encode_allowance(allowance: Allowance) -> JSON:
    return {"goal_id": allowance.goal_id, "amount": encode_usage(allowance.amount)}


def decode_allowance(data: JSON) -> Allowance:
    return Allowance(goal_id=GoalId(data["goal_id"]), amount=decode_usage(data["amount"]))


# --------------------------------------------------------------------- evidence


def encode_evidence(evidence: Evidence) -> JSON:
    return {
        "source": evidence.source,
        "claim": evidence.claim,
        "observed_at": encode_time(evidence.observed_at),
        "refs": list(evidence.refs),
        "data": encode_mapping(evidence.data),
    }


def decode_evidence(data: JSON) -> Evidence:
    return Evidence(
        source=data["source"],
        claim=data["claim"],
        observed_at=decode_time(data["observed_at"]),
        refs=tuple(data["refs"]),
        data=data["data"],
    )


# ----------------------------------------------------------------------- events


def _encode_outcome(outcome: Outcome) -> JSON:
    return {
        "goal_id": outcome.goal_id,
        "attempt_id": outcome.attempt_id,
        "status": outcome.status.value,
        "job_id": outcome.job_id,
        "evidence": [encode_evidence(e) for e in outcome.evidence],
        "artifacts": list(outcome.artifacts),
        "usage": encode_usage(outcome.usage),
    }


def _decode_outcome(data: JSON) -> Outcome:
    job_id = data["job_id"]
    return Outcome(
        goal_id=GoalId(data["goal_id"]),
        attempt_id=AttemptId(data["attempt_id"]),
        status=OutcomeStatus(data["status"]),
        job_id=None if job_id is None else JobId(job_id),
        evidence=tuple(decode_evidence(e) for e in data["evidence"]),
        artifacts=tuple(data["artifacts"]),
        usage=decode_usage(data["usage"]),
    )


def encode_event(event: Event) -> JSON:
    provenance = event.provenance
    return {
        "id": event.id,
        "kind": event.kind.value,
        "occurred_at": encode_time(event.occurred_at),
        "provenance": {
            "source": provenance.source,
            "received_at": encode_time(provenance.received_at),
            "external_ref": provenance.external_ref,
        },
        "objective_id": event.objective_id,
        "goal_id": event.goal_id,
        "outcome": None if event.outcome is None else _encode_outcome(event.outcome),
        "payload": encode_mapping(event.payload),
    }


def decode_event(data: JSON) -> Event:
    provenance = data["provenance"]
    objective_id, goal_id, outcome = data["objective_id"], data["goal_id"], data["outcome"]
    return Event(
        id=EventId(data["id"]),
        kind=EventKind(data["kind"]),
        occurred_at=decode_time(data["occurred_at"]),
        provenance=Provenance(
            source=provenance["source"],
            received_at=decode_time(provenance["received_at"]),
            external_ref=provenance["external_ref"],
        ),
        objective_id=None if objective_id is None else ObjectiveId(objective_id),
        goal_id=None if goal_id is None else GoalId(goal_id),
        outcome=None if outcome is None else _decode_outcome(outcome),
        payload=data["payload"],
    )


# ------------------------------------------------------------------- objectives


def encode_objective(objective: Objective) -> JSON:
    permitted = objective.permitted_capabilities
    return {
        "id": objective.id,
        "authority": {
            "kind": objective.authority.kind.value,
            "principal": objective.authority.principal,
        },
        "desired_outcome": objective.desired_outcome,
        "scope": objective.scope,
        "priority": objective.priority,
        "budget": encode_budget(objective.budget),
        "created_at": encode_time(objective.created_at),
        "deadline": encode_optional_time(objective.deadline),
        "permitted_capabilities": None if permitted is None else sorted(permitted),
        "conclusion": _encode_conclusion(objective.conclusion),
    }


def decode_objective(data: JSON) -> Objective:
    permitted = data["permitted_capabilities"]
    return Objective(
        id=ObjectiveId(data["id"]),
        authority=Authority(
            kind=AuthorityKind(data["authority"]["kind"]),
            principal=data["authority"]["principal"],
        ),
        desired_outcome=data["desired_outcome"],
        scope=data["scope"],
        priority=data["priority"],
        budget=decode_budget(data["budget"]),
        created_at=decode_time(data["created_at"]),
        deadline=decode_optional_time(data["deadline"]),
        permitted_capabilities=None if permitted is None else frozenset(permitted),
        conclusion=_decode_conclusion(data.get("conclusion")),
    )


def _encode_conclusion(conclusion: Conclusion | None) -> JSON | None:
    if conclusion is None:
        return None
    return {
        "kind": conclusion.kind.value,
        "at": encode_time(conclusion.at),
        "note": conclusion.note,
        "unresolved": list(conclusion.unresolved),
    }


def _decode_conclusion(data: JSON | None) -> Conclusion | None:
    if data is None:
        return None
    return Conclusion(
        kind=ConclusionKind(data["kind"]),
        at=decode_time(data["at"]),
        note=data["note"],
        unresolved=tuple(data["unresolved"]),
    )


# ------------------------------------------------------------------ wake/goals


def encode_wake_condition(condition: WakeCondition) -> JSON:
    match condition:
        case WakeOnJob(job_id):
            return {"type": "job", "job_id": job_id}
        case WakeOnAttempt(attempt):
            return {"type": "attempt", "attempt_id": attempt}
        case WakeOnGoal(goal_id):
            return {"type": "goal", "goal_id": goal_id}
        case WakeAt(at):
            return {"type": "at", "at": encode_time(at)}
        case WakeOnEvent(kind):
            return {"type": "event", "kind": kind.value}


def decode_wake_condition(data: JSON) -> WakeCondition:
    match data["type"]:
        case "job":
            return WakeOnJob(JobId(data["job_id"]))
        case "attempt":
            return WakeOnAttempt(AttemptId(data["attempt_id"]))
        case "goal":
            return WakeOnGoal(GoalId(data["goal_id"]))
        case "at":
            return WakeAt(decode_time(data["at"]))
        case "event":
            return WakeOnEvent(EventKind(data["kind"]))
        case other:
            raise CodecError(f"unknown wake condition type {other!r}")


# -------------------------------------------------------------------- decisions


def encode_budgets(budgets: Mapping[ObjectiveId, Budget]) -> JSON:
    return {objective_id: encode_budget(b) for objective_id, b in budgets.items()}


def decode_budgets(data: JSON) -> dict[ObjectiveId, Budget]:
    return {ObjectiveId(k): decode_budget(v) for k, v in data.items()}


def encode_proposal(proposal: Proposal) -> JSON:
    return {
        "objective_id": proposal.objective_id,
        "target_outcome": proposal.target_outcome,
        "proposed_by": proposal.proposed_by,
        "evidence": [encode_evidence(e) for e in proposal.evidence],
        "success_check": proposal.success_check,
        "expected_benefit": proposal.expected_benefit,
        "required_capability": proposal.required_capability,
        "estimated_cost": encode_usage(proposal.estimated_cost),
        "unlocks": sorted(proposal.unlocks),
    }


def decode_proposal(data: JSON) -> Proposal:
    return Proposal(
        objective_id=ObjectiveId(data["objective_id"]),
        target_outcome=data["target_outcome"],
        proposed_by=data["proposed_by"],
        evidence=tuple(decode_evidence(e) for e in data["evidence"]),
        success_check=data["success_check"],
        expected_benefit=data["expected_benefit"],
        required_capability=data["required_capability"],
        estimated_cost=decode_usage(data["estimated_cost"]),
        unlocks=frozenset(data["unlocks"]),
    )


def encode_alternative(alternative: Alternative) -> JSON:
    return {
        "subject": alternative.subject,
        "selected": alternative.selected,
        "reason": alternative.reason,
        "eligible": alternative.eligible,
        "urgency": alternative.urgency,
    }


def decode_alternative(data: JSON) -> Alternative:
    subject = cast(GoalId | DedupKey, data["subject"])
    return Alternative(
        subject=subject,
        selected=data["selected"],
        reason=data["reason"],
        eligible=data.get("eligible", True),
        urgency=data.get("urgency", ""),
    )


# ------------------------------------------------------------------------ goals


def encode_checkpoint(checkpoint: Checkpoint) -> JSON:
    return {
        "summary": checkpoint.summary,
        "saved_at": encode_time(checkpoint.saved_at),
        "data": encode_mapping(checkpoint.data),
    }


def decode_checkpoint(data: JSON) -> Checkpoint:
    return Checkpoint(
        summary=data["summary"], saved_at=decode_time(data["saved_at"]), data=data["data"]
    )


def encode_goal(goal: Goal) -> JSON:
    return {
        "id": goal.id,
        "objective_id": goal.objective_id,
        "target_outcome": goal.target_outcome,
        "success_check": goal.success_check,
        "required_capability": goal.required_capability,
        "estimated_cost": encode_usage(goal.estimated_cost),
        "state": goal.state.value,
        "dependencies": sorted(goal.dependencies),
        "evidence": [encode_evidence(e) for e in goal.evidence],
        "unlocks": sorted(goal.unlocks),
        "allowance": None if goal.allowance is None else encode_usage(goal.allowance.amount),
        "checkpoint": None if goal.checkpoint is None else encode_checkpoint(goal.checkpoint),
        "wake_conditions": [encode_wake_condition(w) for w in goal.wake_conditions],
        "outstanding_jobs": sorted(goal.outstanding_jobs),
        "attempts": goal.attempts,
        "closure_reason": None if goal.closure_reason is None else goal.closure_reason.value,
        "closure_note": goal.closure_note,
    }


def decode_goal(data: JSON) -> Goal:
    goal_id = GoalId(data["id"])
    allowance, checkpoint, reason = data["allowance"], data["checkpoint"], data["closure_reason"]
    return Goal(
        id=goal_id,
        objective_id=ObjectiveId(data["objective_id"]),
        target_outcome=data["target_outcome"],
        success_check=data["success_check"],
        required_capability=data["required_capability"],
        estimated_cost=decode_usage(data["estimated_cost"]),
        state=GoalState(data["state"]),
        dependencies=frozenset(GoalId(d) for d in data["dependencies"]),
        evidence=tuple(decode_evidence(e) for e in data["evidence"]),
        unlocks=frozenset(data["unlocks"]),
        allowance=None
        if allowance is None
        else Allowance(goal_id=goal_id, amount=decode_usage(allowance)),
        checkpoint=None if checkpoint is None else decode_checkpoint(checkpoint),
        wake_conditions=tuple(decode_wake_condition(w) for w in data["wake_conditions"]),
        outstanding_jobs=frozenset(JobId(j) for j in data["outstanding_jobs"]),
        attempts=data["attempts"],
        closure_reason=None if reason is None else ClosureReason(reason),
        closure_note=data["closure_note"],
    )


# -------------------------------------------------------------------- snapshots


def encode_snapshot(snapshot: Snapshot) -> JSON:
    """The snapshot's records, without ``taken_at``: equal states encode equally.

    Attempt starts are included only when there are some, so a snapshot without
    them encodes (and is identified) exactly as before they were recorded.
    """
    encoded: JSON = {
        "objectives": [
            encode_objective(o) for o in sorted(snapshot.objectives.values(), key=lambda o: o.id)
        ],
        "goals": [encode_goal(g) for g in sorted(snapshot.goals.values(), key=lambda g: g.id)],
    }
    if snapshot.started:
        encoded["started"] = {g: encode_time(at) for g, at in sorted(snapshot.started.items())}
    return encoded


def decode_snapshot(data: JSON, *, taken_at: datetime) -> Snapshot:
    return Snapshot(
        taken_at=taken_at,
        objectives=[decode_objective(o) for o in data["objectives"]],
        goals=[decode_goal(g) for g in data["goals"]],
        started={GoalId(g): decode_time(at) for g, at in data.get("started", {}).items()},
    )


def snapshot_id(encoded: JSON) -> SnapshotId:
    """A content ID for an encoded snapshot."""
    return SnapshotId("snap_" + hashlib.sha256(dumps(encoded).encode()).hexdigest()[:32])
