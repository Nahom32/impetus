"""The plugin surface: everything an external adapter or domain pack needs.

Adapters for agent harnesses, executors, model providers, embedders, and
domain packs live in their own packages and import only from this module. It
re-exports names from inside impetus and defines nothing of its own, so the
internal layout can change without breaking plugins.

Compatibility: ``API_VERSION`` follows semantic versioning. A minor release
may add names; a name is removed or changed incompatibly only in a major
release, after a minor release that announced the deprecation. See
docs/plugins.md for the entry-point groups and factory signatures.
"""

from impetus.capabilities.skill import Precondition, Skill, SkillContext
from impetus.commitment.stopping import CompletionCheck
from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.ids import AttemptId, GoalId, JobId, ObjectiveId, attempt_id
from impetus.core.protocols import (
    Clock,
    DeliveryCheck,
    Embedder,
    Interpreter,
    ModelClient,
    Motive,
)
from impetus.core.records import (
    CapabilityKind,
    Event,
    EventKind,
    Evidence,
    Goal,
    ModelReply,
    Objective,
    Outcome,
    OutcomeStatus,
    Proposal,
)
from impetus.core.snapshot import Snapshot
from impetus.events.sources.callback import Callback
from impetus.events.sources.cancellation import Cancellation
from impetus.events.sources.observation import Observation
from impetus.events.sources.timer import Timer
from impetus.events.sources.user import UserRequest
from impetus.execution.executor import Cancellable, Executor, JobRecord, JobStatus, Report
from impetus.execution.host import Brief, Host, HostExecutor, HostJob
from impetus.runtime.domain import DomainPack
from impetus.runtime.providers import ModelRefusedError, ModelSettings
from impetus.version import API_VERSION

__all__ = [
    "API_VERSION",
    "Allowance",
    "AttemptId",
    "Brief",
    "Budget",
    "Callback",
    "Cancellable",
    "Cancellation",
    "CapabilityKind",
    "Clock",
    "CompletionCheck",
    "DeliveryCheck",
    "DomainPack",
    "Embedder",
    "Event",
    "EventKind",
    "Evidence",
    "Executor",
    "Goal",
    "GoalId",
    "Host",
    "HostExecutor",
    "HostJob",
    "Interpreter",
    "JobId",
    "JobRecord",
    "JobStatus",
    "ModelClient",
    "ModelRefusedError",
    "ModelReply",
    "ModelSettings",
    "Motive",
    "Objective",
    "ObjectiveId",
    "Observation",
    "Outcome",
    "OutcomeStatus",
    "Precondition",
    "Proposal",
    "Report",
    "Skill",
    "SkillContext",
    "Snapshot",
    "Timer",
    "Usage",
    "UserRequest",
    "attempt_id",
]
