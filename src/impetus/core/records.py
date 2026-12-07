"""Core records shared by every module.

All records are frozen dataclasses. Free-form mapping fields (``data``,
``payload``) are deep-frozen on construction: nested mappings become read-only
proxies and lists become tuples, so a record handed to a plugin cannot be
mutated through anything it contains.
Timestamps must be timezone-aware.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import (
    AttemptId,
    DecisionId,
    DedupKey,
    EventId,
    GoalId,
    JobId,
    ObjectiveId,
    SnapshotId,
    dedup_key,
)
from impetus.core.lifecycle import (
    ClosureReason,
    GoalState,
    check_closure_reason,
    check_transition,
)


def deep_freeze(value: object) -> object:
    """A read-only copy: mappings become proxies, lists and tuples become tuples,
    sets become frozensets, recursively. Other values are returned as is."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(deep_freeze(item) for item in value)
    if isinstance(value, set | frozenset):
        return frozenset(deep_freeze(item) for item in value)
    return value


def _freeze(record: object, name: str, value: Mapping[str, object]) -> None:
    """Store a free-form mapping field as a deeply read-only copy, so nothing
    reachable from a record can be changed in place."""
    object.__setattr__(record, name, deep_freeze(value))


def _require_aware(name: str, value: datetime | None) -> None:
    if value is not None and value.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_text(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError(f"{name} must not be empty")


# --------------------------------------------------------------------- evidence


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    """An observation that supports a proposal, decision, or completion check."""

    source: str
    """What produced it: a tool, motive, executor, or the user."""
    claim: str
    """Human-readable statement, e.g. "runs A and B use different eval splits"."""
    observed_at: datetime
    refs: tuple[str, ...] = ()
    """Identifiers the claim is about: artifact IDs, split IDs, URLs."""
    data: Mapping[str, object] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        _require_text("source", self.source)
        _require_text("claim", self.claim)
        _require_aware("observed_at", self.observed_at)
        _freeze(self, "data", self.data)


# ----------------------------------------------------------------------- events


class EventKind(StrEnum):
    USER_REQUEST = "user_request"
    OBSERVATION = "observation"
    OUTCOME = "outcome"
    """Progress or a result reported by the executor for a dispatched attempt."""
    TIMER = "timer"
    CANCELLATION = "cancellation"


class OutcomeStatus(StrEnum):
    PROGRESS = "progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True, kw_only=True)
class Provenance:
    source: str
    """The adapter or channel the event arrived through."""
    received_at: datetime
    external_ref: str | None = None
    """ID of the raw message in its source system, if any."""

    def __post_init__(self) -> None:
        _require_text("source", self.source)
        _require_aware("received_at", self.received_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class Outcome:
    """What the executor reported about one dispatched attempt."""

    goal_id: GoalId
    attempt_id: AttemptId
    status: OutcomeStatus
    job_id: JobId | None = None
    evidence: tuple[Evidence, ...] = ()
    artifacts: tuple[str, ...] = ()
    usage: Usage = field(default_factory=Usage)
    """Cumulative usage of the attempt so far; on a final outcome, its total."""

    @property
    def is_final(self) -> bool:
        return self.status is not OutcomeStatus.PROGRESS


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """A normalized input. Events are applied exactly once, keyed by ``id``."""

    id: EventId
    kind: EventKind
    occurred_at: datetime
    provenance: Provenance
    objective_id: ObjectiveId | None = None
    goal_id: GoalId | None = None
    outcome: Outcome | None = None
    """Present exactly when ``kind`` is ``OUTCOME``."""
    payload: Mapping[str, object] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        _require_aware("occurred_at", self.occurred_at)
        if (self.kind is EventKind.OUTCOME) != (self.outcome is not None):
            raise ValueError("an outcome is required for, and only for, OUTCOME events")
        if self.outcome is not None:
            if self.goal_id is None:
                object.__setattr__(self, "goal_id", self.outcome.goal_id)
            elif self.goal_id != self.outcome.goal_id:
                raise ValueError("event goal_id does not match its outcome")
        _freeze(self, "payload", self.payload)


def observed_evidence(event: Event) -> Evidence:
    """The evidence an ``OBSERVATION`` event carries in its payload.

    The payload holds ``claim`` and optionally ``refs`` and ``data``; the source
    and time come from the event.
    """
    if event.kind is not EventKind.OBSERVATION:
        raise ValueError(f"{event.id} is a {event.kind} event, not an observation")
    payload = event.payload
    refs = payload.get("refs", ())
    data = payload.get("data", {})
    if not isinstance(refs, list | tuple) or not isinstance(data, Mapping):
        raise ValueError(f"{event.id} has a malformed observation payload")
    return Evidence(
        source=event.provenance.source,
        claim=str(payload["claim"]),
        observed_at=event.occurred_at,
        refs=tuple(str(ref) for ref in refs),
        data=data,
    )


def observed_findings(event: Event, *, minimum_confidence: float = 0.5) -> tuple[Evidence, ...]:
    """An observation's evidence, followed by each finding an interpreter made.

    An interpreter records what it read as an observation whose ``data`` holds
    ``findings``; each becomes evidence of its own (its claim, refs, and data),
    so motives reading facts from data see what was read from free text as
    well as what was reported directly. Findings less confident than
    ``minimum_confidence`` are left out.
    """
    summary = observed_evidence(event)
    findings = summary.data.get("findings")
    if not isinstance(findings, list | tuple):
        return (summary,)
    read: list[Evidence] = [summary]
    for finding in findings:
        if not isinstance(finding, Mapping):
            continue
        confidence = finding.get("confidence", 1.0)
        claim, data, refs = finding.get("claim"), finding.get("data", {}), finding.get("refs", ())
        if (
            not isinstance(confidence, int | float)
            or confidence < minimum_confidence
            or not isinstance(claim, str)
            or not claim.strip()
            or not isinstance(data, Mapping)
            or not isinstance(refs, list | tuple)
        ):
            continue
        read.append(
            Evidence(
                source=summary.source,
                claim=claim,
                observed_at=summary.observed_at,
                refs=tuple(str(r) for r in refs),
                data=data,
            )
        )
    return tuple(read)


# ------------------------------------------------------------------- objectives


class AuthorityKind(StrEnum):
    USER = "user"
    POLICY = "policy"


@dataclass(frozen=True, slots=True, kw_only=True)
class Authority:
    """Who authorized an objective."""

    kind: AuthorityKind
    principal: str

    def __post_init__(self) -> None:
        _require_text("principal", self.principal)


class ConclusionKind(StrEnum):
    DELIVERED = "delivered"
    """The objective's checks passed and the result was delivered."""
    PARTIAL = "partial"
    """Every remaining path exceeded the budget, or a goal failed; the useful partial result
    was delivered, with what is unresolved."""
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    """The deadline passed first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Conclusion:
    """How and when an objective ended. A concluded objective takes no more work."""

    kind: ConclusionKind
    at: datetime
    note: str
    unresolved: tuple[str, ...] = ()
    """For a partial delivery: what was left out and what resolving it would take."""

    def __post_init__(self) -> None:
        _require_aware("at", self.at)
        _require_text("note", self.note)


@dataclass(frozen=True, slots=True, kw_only=True)
class Objective:
    """An authorized outcome that goals serve, with its budget and priority."""

    id: ObjectiveId
    authority: Authority
    desired_outcome: str
    scope: str
    """What is in bounds, in plain language."""
    priority: int
    """Higher is more important."""
    budget: Budget
    created_at: datetime
    deadline: datetime | None = None
    permitted_capabilities: frozenset[str] | None = None
    """Capabilities goals under this objective may use; ``None`` permits any."""
    conclusion: Conclusion | None = None
    """Set once the objective is delivered, cancelled, or expired."""

    def __post_init__(self) -> None:
        _require_text("desired_outcome", self.desired_outcome)
        _require_aware("created_at", self.created_at)
        _require_aware("deadline", self.deadline)

    def permits(self, capability: str) -> bool:
        return self.permitted_capabilities is None or capability in self.permitted_capabilities

    @property
    def concluded(self) -> bool:
        return self.conclusion is not None


# -------------------------------------------------------------------- proposals


@dataclass(frozen=True, slots=True, kw_only=True)
class Proposal:
    """A motive's suggestion that some outcome is worth pursuing."""

    objective_id: ObjectiveId
    target_outcome: str
    proposed_by: str
    """Name of the motive that made the proposal."""
    evidence: tuple[Evidence, ...]
    """The evidence that triggered it."""
    success_check: str
    """How completion will be observed."""
    expected_benefit: str
    required_capability: str
    estimated_cost: Usage
    unlocks: frozenset[str] = frozenset()
    """Deliverables of the objective this outcome would unblock."""

    def __post_init__(self) -> None:
        _require_text("target_outcome", self.target_outcome)
        _require_text("success_check", self.success_check)
        _require_text("required_capability", self.required_capability)
        if not self.evidence:
            raise ValueError("a proposal must cite the evidence that triggered it")

    @property
    def dedup_key(self) -> DedupKey:
        return dedup_key(self.objective_id, self.target_outcome)


# ------------------------------------------------------------------------ goals


@dataclass(frozen=True, slots=True, kw_only=True)
class Checkpoint:
    """Enough state to resume a suspended goal."""

    summary: str
    saved_at: datetime
    data: Mapping[str, object] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        _require_aware("saved_at", self.saved_at)
        _freeze(self, "data", self.data)


@dataclass(frozen=True, slots=True)
class WakeOnJob:
    job_id: JobId


@dataclass(frozen=True, slots=True)
class WakeOnGoal:
    """Wake when the named dependency changes state."""

    goal_id: GoalId


@dataclass(frozen=True, slots=True)
class WakeAt:
    at: datetime

    def __post_init__(self) -> None:
        _require_aware("at", self.at)


@dataclass(frozen=True, slots=True)
class WakeOnAttempt:
    """Wake when this attempt reports its final outcome: an external job
    started alongside foreground work, before its job is known."""

    attempt_id: AttemptId


@dataclass(frozen=True, slots=True)
class WakeOnEvent:
    """Wake on any event of this kind, e.g. a user instruction."""

    kind: EventKind


type WakeCondition = WakeOnJob | WakeOnAttempt | WakeOnGoal | WakeAt | WakeOnEvent


@dataclass(frozen=True, slots=True, kw_only=True)
class Goal:
    """An adopted proposal moving through the lifecycle.

    Invariants, checked on construction:

    - a closure reason is present exactly when the goal is Closed;
    - an Active goal holds an allowance;
    - a Suspended goal has a checkpoint and at least one wake condition;
    - a Blocked goal has at least one wake condition;
    - an allowance, if any, belongs to this goal.
    """

    id: GoalId
    objective_id: ObjectiveId
    target_outcome: str
    success_check: str
    required_capability: str
    estimated_cost: Usage
    state: GoalState = GoalState.CANDIDATE
    dependencies: frozenset[GoalId] = frozenset()
    evidence: tuple[Evidence, ...] = ()
    unlocks: frozenset[str] = frozenset()
    allowance: Allowance | None = None
    checkpoint: Checkpoint | None = None
    wake_conditions: tuple[WakeCondition, ...] = ()
    outstanding_jobs: frozenset[JobId] = frozenset()
    attempts: int = 0
    closure_reason: ClosureReason | None = None
    closure_note: str = ""

    def __post_init__(self) -> None:
        _require_text("target_outcome", self.target_outcome)
        check_closure_reason(self.state, self.closure_reason)
        if self.id in self.dependencies:
            raise ValueError("a goal cannot depend on itself")
        if self.attempts < 0:
            raise ValueError("attempts must be non-negative")
        if self.allowance is not None and self.allowance.goal_id != self.id:
            raise ValueError("allowance belongs to a different goal")
        if self.state is GoalState.ACTIVE and self.allowance is None:
            raise ValueError("an active goal must hold an allowance")
        if self.state is GoalState.SUSPENDED and (
            self.checkpoint is None or not self.wake_conditions
        ):
            raise ValueError("a suspended goal needs a checkpoint and a wake condition")
        if self.state is GoalState.BLOCKED and not self.wake_conditions:
            raise ValueError("a blocked goal needs a wake condition")

    @property
    def dedup_key(self) -> DedupKey:
        return dedup_key(self.objective_id, self.target_outcome)

    @classmethod
    def from_proposal(cls, goal_id: GoalId, proposal: Proposal) -> "Goal":
        """Adopt a proposal as a new Candidate goal."""
        return cls(
            id=goal_id,
            objective_id=proposal.objective_id,
            target_outcome=proposal.target_outcome,
            success_check=proposal.success_check,
            required_capability=proposal.required_capability,
            estimated_cost=proposal.estimated_cost,
            evidence=proposal.evidence,
            unlocks=proposal.unlocks,
        )

    def transition(
        self,
        target: GoalState,
        /,
        *,
        closure_reason: ClosureReason | None = None,
        **changes: Any,
    ) -> "Goal":
        """Return a copy in ``target`` state, with any other fields replaced.

        Raises ``LifecycleError`` for an illegal move, and ``ValueError`` if the
        result breaks a goal invariant (e.g. activating without an allowance).
        """
        check_transition(self.state, target, closure_reason)
        return replace(self, state=target, closure_reason=closure_reason, **changes)


# ------------------------------------------------------------------- dispatches


@dataclass(frozen=True, slots=True, kw_only=True)
class DispatchRequest:
    """A durable request to hand a goal to the executor.

    Written in the same transaction as the decision and goal transition that
    caused it, so a crash can never leave one without the other. ``sent_at`` is
    set once the execution adapter has accepted the request.
    """

    attempt_id: AttemptId
    goal_id: GoalId
    decision_id: DecisionId
    allowance: Allowance
    requested_at: datetime
    sent_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_aware("requested_at", self.requested_at)
        _require_aware("sent_at", self.sent_at)
        if self.allowance.goal_id != self.goal_id:
            raise ValueError("allowance belongs to a different goal")

    @property
    def is_pending(self) -> bool:
        return self.sent_at is None


@dataclass(frozen=True, slots=True, kw_only=True)
class CancelRequest:
    """A durable request to stop a running attempt.

    Written in the same transaction as the transition that made the attempt
    unwanted (its goal closed), and sent to the executor only after that
    commits, like a dispatch request. ``sent_at`` is set once it was sent.
    """

    attempt_id: AttemptId
    goal_id: GoalId
    reason: str
    requested_at: datetime
    sent_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_text("reason", self.reason)
        _require_aware("requested_at", self.requested_at)
        _require_aware("sent_at", self.sent_at)

    @property
    def is_pending(self) -> bool:
        return self.sent_at is None


# --------------------------------------------------------------------- capabilities


class CapabilityKind(StrEnum):
    FUNCTION = "function"
    """A callable tool."""
    INSTRUCTION = "instruction"
    """A written workflow the planner follows."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Capability:
    """A registered way for the agent to act."""

    name: str
    kind: CapabilityKind
    description: str
    estimated_cost: Usage
    permissions: frozenset[str] = frozenset()
    """Permissions the caller must hold."""
    preconditions: tuple[str, ...] = ()
    foreground: bool = False
    """Work the agent does itself, which holds its single foreground while it
    runs, rather than an external job that frees it (a deploy, a reviewer)."""

    def __post_init__(self) -> None:
        _require_text("name", self.name)


class Infeasibility(StrEnum):
    """Why a candidate cannot use the capability it requires."""

    UNKNOWN_CAPABILITY = "unknown_capability"
    """No capability with that name is registered."""
    UNKNOWN_OBJECTIVE = "unknown_objective"
    NOT_PERMITTED = "not_permitted"
    """The candidate's objective does not allow this capability."""
    PERMISSION_DENIED = "permission_denied"
    """The agent lacks a permission the capability requires."""
    PRECONDITION_UNMET = "precondition_unmet"


@dataclass(frozen=True, slots=True, kw_only=True)
class FeasibilityProblem:
    kind: Infeasibility
    detail: str

    def __post_init__(self) -> None:
        _require_text("detail", self.detail)


@dataclass(frozen=True, slots=True, kw_only=True)
class Feasibility:
    """Whether a candidate can use its required capability, and at what cost.

    Every problem found is listed, so a decision can explain an exclusion in
    full. ``estimated_cost`` is known whenever the capability exists.
    """

    capability: str
    estimated_cost: Usage | None
    problems: tuple[FeasibilityProblem, ...] = ()

    def __post_init__(self) -> None:
        unknown = any(p.kind is Infeasibility.UNKNOWN_CAPABILITY for p in self.problems)
        if unknown != (self.estimated_cost is None):
            raise ValueError("an estimated cost is required exactly when the capability exists")

    @property
    def feasible(self) -> bool:
        return not self.problems

    def has(self, kind: Infeasibility) -> bool:
        return any(p.kind is kind for p in self.problems)


# -------------------------------------------------------------------- decisions


class DecisionAction(StrEnum):
    DISPATCH = "dispatch"
    """Start or resume a goal, suspending the current one if needed."""
    CONTINUE = "continue"
    """Keep the active goal; switching is not worth the interruption."""
    WAIT = "wait"
    """Nothing runnable now; an outstanding job or event can enable progress."""
    DELIVER = "deliver"
    """The objective's checks pass."""
    DELIVER_PARTIAL = "deliver_partial"
    """Every remaining path exceeds the budget; deliver what is useful."""


_ACTIONS_NEEDING_GOAL = frozenset({DecisionAction.DISPATCH, DecisionAction.CONTINUE})
_ACTIONS_NEEDING_OBJECTIVE = frozenset({DecisionAction.DELIVER, DecisionAction.DELIVER_PARTIAL})


@dataclass(frozen=True, slots=True, kw_only=True)
class Alternative:
    """A goal or proposal the arbiter considered, and why it was or wasn't chosen."""

    subject: GoalId | DedupKey
    """A goal's ID, or a not-yet-adopted proposal's dedup key."""
    selected: bool
    reason: str
    eligible: bool = True
    """Whether it passed admission; an eligible alternative was ranked lower."""
    urgency: str = ""
    """The consequence of delaying it, from the urgency estimate; empty without a deadline."""

    def __post_init__(self) -> None:
        _require_text("reason", self.reason)
        if self.selected and not self.eligible:
            raise ValueError("an excluded alternative cannot be selected")


@dataclass(frozen=True, slots=True, kw_only=True)
class Decision:
    """The arbiter's choice and the reasoning behind it."""

    id: DecisionId
    trigger: EventId
    action: DecisionAction
    rationale: str
    decided_at: datetime
    budgets: Mapping[ObjectiveId, Budget] = field(hash=False)
    """Each relevant objective's budget at decision time."""
    goal_id: GoalId | None = None
    objective_id: ObjectiveId | None = None
    alternatives: tuple[Alternative, ...] = ()
    snapshot_id: SnapshotId | None = None
    """The recorded state the decision was made from."""
    proposals: tuple[Proposal, ...] = ()
    """The proposals the decision was made from, as the motives made them.
    With the snapshot and the trigger, everything needed to replay it."""

    def __post_init__(self) -> None:
        _require_text("rationale", self.rationale)
        _require_aware("decided_at", self.decided_at)
        if self.action in _ACTIONS_NEEDING_GOAL and self.goal_id is None:
            raise ValueError(f"a {self.action} decision must name a goal")
        if self.action in _ACTIONS_NEEDING_OBJECTIVE and self.objective_id is None:
            raise ValueError(f"a {self.action} decision must name an objective")
        if sum(alt.selected for alt in self.alternatives) > 1:
            raise ValueError("at most one alternative can be selected")
        object.__setattr__(self, "budgets", MappingProxyType(dict(self.budgets)))


# ----------------------------------------------------------------------- models


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelReply:
    """What a language model returned, and what the call cost."""

    text: str
    model: str
    usage: Usage = field(default_factory=Usage)


# --------------------------------------------------------------- interpretation


@dataclass(frozen=True, slots=True, kw_only=True)
class Finding:
    """One thing an interpreter concluded from an event."""

    claim: str
    refs: tuple[str, ...] = ()
    data: Mapping[str, object] = field(default_factory=dict, hash=False)
    confidence: float = 1.0
    """How sure the interpreter is, from 0 to 1."""

    def __post_init__(self) -> None:
        _require_text("claim", self.claim)
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be between 0 and 1, got {self.confidence}")
        _freeze(self, "data", self.data)


@dataclass(frozen=True, slots=True, kw_only=True)
class Interpretation:
    """What an interpreter made of one event, and what that cost.

    An interpretation with no findings is still worth recording: it says the
    event was examined, so replays don't pay to examine it again.
    """

    interpreter: str
    version: str
    findings: tuple[Finding, ...] = ()
    usage: Usage = field(default_factory=Usage)
    model: str | None = None
    """The model consulted, if any."""
    notes: tuple[str, ...] = ()
    """E.g. which layer answered, or why a model reply was rejected."""

    def __post_init__(self) -> None:
        _require_text("interpreter", self.interpreter)
        _require_text("version", self.version)

    @property
    def confidence(self) -> float:
        """The most confident finding's confidence, or 0 without findings."""
        return max((f.confidence for f in self.findings), default=0.0)
