"""Builds a running agent from its configuration.

This is the composition root: it opens the store, records configured
objectives the store does not have yet, and wires skills, motives, the
arbiter, the commitment manager, and the executor into an ``Agent``.
Objectives already in the store keep their recorded state (budget spent,
conclusion); the configuration only introduces new ones.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from impetus.arbiter.policy import RuleArbiter
from impetus.arbiter.selection import Selection
from impetus.arbiter.switching import SwitchingPolicy
from impetus.arbiter.urgency import UrgencyEstimator
from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Skill
from impetus.commitment.manager import CommitmentManager
from impetus.core import ids
from impetus.core.budget import Budget
from impetus.core.clock import ManualClock, SystemClock
from impetus.core.ids import DecisionId, GoalId, ObjectiveId
from impetus.core.protocols import Clock, Embedder, GoalStore, ModelClient, Motive
from impetus.core.records import Authority, CapabilityKind, Objective
from impetus.execution.executor import Executor
from impetus.execution.host import HostExecutor
from impetus.execution.model_host import ModelHost
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.motives.builtin.evidence_check import EvidenceCheck
from impetus.motives.builtin.resolve_blocker import ResolveBlocker
from impetus.motives.registry import MotiveRegistry
from impetus.runtime.config import Config, ConfigError, ObjectiveConfig, SkillConfig, Table
from impetus.runtime.domain import DomainPack, load_domain, resolve
from impetus.runtime.loop import Agent
from impetus.runtime.providers import build_embedder, build_model
from impetus.runtime.semantic import Semantics, build_semantics, parse_semantic
from impetus.store.sqlite.store import SQLiteGoalStore

_OPEN_SCHEMA: Mapping[str, Any] = {"type": "object", "properties": {}}


@dataclass
class Runtime:
    """A built agent and the resources it holds."""

    agent: Agent
    store: GoalStore
    clock: Clock
    executor: Executor | None
    domain: DomainPack | None = None
    _close: list[Callable[[], None]] = field(default_factory=list)
    semantics: Semantics = field(default_factory=Semantics)
    built_providers: list[str] = field(default_factory=list)
    """Which of "model" and "embedder" were constructed from the configuration."""

    def close(self) -> None:
        for close in self._close:
            close()
        self._close.clear()


def build(
    config: Config,
    *,
    clock: Clock | None = None,
    store: GoalStore | None = None,
    executor: Executor | None = None,
    model: ModelClient | None = None,
    embedder: Embedder | None = None,
    new_goal_id: Callable[[], GoalId] | None = None,
    new_decision_id: Callable[[], DecisionId] | None = None,
    selection: Selection | None = None,
) -> Runtime:
    """Wire an agent from ``config``. Passing ``clock``, ``store``, ``executor``,
    ``model``, or ``embedder`` overrides what the configuration would build.

    The model and embedder are built from ``[model]`` and ``[embedder]`` only
    if something enabled needs them. ``new_goal_id`` and ``new_decision_id``
    replace the random IDs, e.g. for reproducible evaluation runs. ``selection``
    replaces impetus's goal-selection rules (ranking, switching, stopping) with
    another policy, which then runs on everything else unchanged.
    """
    policy = _with_switch_margin(selection or Selection(), config)
    if clock is None:
        clock = ManualClock(config.simulated_time) if config.simulated_time else SystemClock()
    closers: list[Callable[[], None]] = []
    if store is None:
        sqlite = SQLiteGoalStore(config.store, clock=clock)
        closers.append(sqlite.close)
        store = sqlite
    parts = build_parts(config, model=model, embedder=embedder)
    domain, providers, semantics = parts.domain, parts.providers, parts.semantics
    capabilities, motives = parts.capabilities, parts.motives
    if executor is None:
        executor = build_executor(config, clock, providers.model)

    _introduce_objectives(store, config.objectives, clock)
    remaining = domain.remaining_work if (domain and policy.lookahead) else None
    agent = Agent(
        store,
        clock,
        motives=motives,
        capabilities=capabilities,
        arbiter=RuleArbiter(
            ranker=policy.ranker,
            switching=policy.switching,
            stopping=policy.stopping,
            urgency=UrgencyEstimator(margin=config.deadline_warning),
            remaining=remaining,
            delivery=domain.delivery if domain else None,
            new_goal_id=new_goal_id or ids.new_goal_id,
            new_decision_id=new_decision_id or ids.new_decision_id,
        ),
        commitment=CommitmentManager(
            completion=domain.completion if domain else None,
            max_attempts=config.max_attempts,
            new_goal_id=new_goal_id or ids.new_goal_id,
            foreground=_foreground(capabilities),
        ),
        executor=executor,
        interpreters=semantics.interpreters,
        max_rounds=config.max_rounds,
        deadline_warning=config.deadline_warning,
        remaining_work=remaining,
        delivery=domain.delivery if domain else None,
    )
    return Runtime(agent, store, clock, executor, domain, closers, semantics, providers.built)


@dataclass
class Parts:
    """What an agent works with, apart from its store, clock, and executor.

    Built once from the configuration, so anything else that needs the same
    skills, motives, and checks (an evaluation baseline, say) gets exactly them.
    """

    capabilities: SkillRegistry
    motives: MotiveRegistry
    domain: DomainPack | None
    semantics: Semantics
    providers: "_Providers"


def build_parts(
    config: Config, *, model: ModelClient | None = None, embedder: Embedder | None = None
) -> Parts:
    domain = None if config.domain is None else load_domain(config.domain)
    providers = _Providers(config, model, embedder)
    semantics = build_semantics(
        parse_semantic(config.interpretation), model=providers.model, embedder=providers.embedder
    )
    skills = [_skill(s) for s in config.skills] + list(domain.skills if domain else ())
    capabilities = SkillRegistry(skills, grants=config.grants)
    motives = MotiveRegistry(
        [*builtin_motives(config), *(domain.motives if domain else ()), *semantics.motives],
        matcher=semantics.matcher,
    )
    if config.motives.discover:
        motives.discover()
    return Parts(capabilities, motives, domain, semantics, providers)


class _Providers:
    """Builds the model and embedder on first use, at most once each."""

    def __init__(
        self, config: Config, model: ModelClient | None, embedder: Embedder | None
    ) -> None:
        self._config = config
        self._model = model
        self._embedder = embedder
        self.built: list[str] = []

    def model(self) -> ModelClient:
        if self._model is None:
            if self._config.model is None:
                raise ConfigError("a model is needed but no [model] table is configured")
            self._model = build_model(self._config.model)
            self.built.append("model")
        return self._model

    def embedder(self) -> Embedder:
        if self._embedder is None:
            if self._config.embedder is None:
                raise ConfigError("an embedder is needed but no [embedder] table is configured")
            self._embedder = build_embedder(self._config.embedder)
            self.built.append("embedder")
        return self._embedder


def _foreground(capabilities: SkillRegistry) -> Callable[[str], bool]:
    """Whether a capability is foreground work, as the commitment manager asks."""

    def foreground(name: str) -> bool:
        capability = capabilities.get(name)
        return capability is not None and capability.foreground

    return foreground


def _skill(config: SkillConfig) -> Skill:
    parameters = config.parameters
    if parameters is None:
        parameters = _OPEN_SCHEMA if config.kind is CapabilityKind.FUNCTION else {}
    try:
        return Skill(
            name=config.name,
            kind=config.kind,
            description=config.description,
            estimated_cost=config.cost,
            permissions=config.permissions,
            instructions=config.instructions,
            parameters=parameters,
            foreground=config.foreground,
        )
    except ValueError as exc:
        raise ConfigError(f"skill {config.name}: {exc}") from None


def builtin_motives(config: Config) -> list[Motive]:
    made: list[Motive] = []
    for name in config.motives.enabled:
        options = Table(config.motives.options.get(name, {}), f"motives.{name}")
        match name:
            case "resolve_blocker":
                made.append(
                    ResolveBlocker(
                        capability=options.text("capability", "diagnose"),
                        estimated_cost=options.usage("cost", required=False),
                    )
                )
            case "evidence_check":
                attributes = options.texts("attributes")
                if not attributes:
                    raise ConfigError("motives.evidence_check.attributes must name at least one")
                made.append(
                    EvidenceCheck(
                        attributes=frozenset(attributes),
                        capability=options.text("capability", "validate"),
                        estimated_cost=options.usage("cost", required=False),
                    )
                )
            case "model_suggestions":
                continue  # registered with semantic interpretation, when that is enabled
            case _:
                raise ConfigError(f"unknown built-in motive {name!r} in motives.enabled")
        options.done()
    return made


def build_executor(
    config: Config, clock: Clock, model: Callable[[], ModelClient] | None = None
) -> Executor | None:
    options = Table(config.executor.options, "executor")
    match config.executor.kind:
        case "none":
            options.done()
            return None
        case "simulated":
            spec = JobSpec(
                latency=timedelta(minutes=options.number("latency_minutes", 10)),
                usage=options.usage("cost", required=False),
                progress_reports=options.integer("progress_reports", 1, minimum=1),
            )
            made = SimulatedExecutor(
                clock,
                spec,
                failure_rate=options.number("failure_rate", 0),
                jitter=timedelta(minutes=options.number("jitter_minutes", 0)),
                reorder=options.flag("reorder", False),
                redeliver_rate=options.number("redeliver_rate", 0),
                seed=options.integer("seed", 0),
            )
            options.done()
            return made
        case "factory":
            target = resolve(options.text("target"), group="impetus.executors")
            settings = {k: v for k, v in options.raw.items() if k != "target"}
            built = target(clock, settings)
            if not isinstance(built, Executor):
                raise ConfigError(
                    f"executor factory {options.raw['target']!r} returned no Executor"
                )
            return built
        case "model":
            if model is None:
                raise ConfigError("the model executor needs a [model] table")
            options.done()
            return HostExecutor(ModelHost(model(), clock), name="model")
        case other:
            raise ConfigError(f"unknown executor kind {other!r}")


def make_objective(config: ObjectiveConfig, created_at: datetime) -> Objective:
    """The objective a configuration describes, as first recorded."""
    return Objective(
        id=ObjectiveId(config.id),
        authority=Authority(kind=config.authority, principal=config.principal),
        desired_outcome=config.outcome,
        scope=config.scope,
        priority=config.priority,
        budget=Budget(limit=config.budget),
        created_at=created_at,
        deadline=config.deadline,
        permitted_capabilities=config.permitted_capabilities,
    )


def _with_switch_margin(policy: Selection, config: Config) -> Selection:
    """``policy`` with the configured switch margin, if one is configured."""
    if config.switch_margin is None:
        return policy
    if not isinstance(policy.switching, SwitchingPolicy):
        raise ConfigError(
            "agent.switch_margin_minutes applies only to impetus's own switching policy"
        )
    return replace(policy, switching=replace(policy.switching, wait_margin=config.switch_margin))


def _introduce_objectives(
    store: GoalStore, objectives: tuple[ObjectiveConfig, ...], clock: Clock
) -> None:
    known = store.snapshot().objectives
    new = [o for o in objectives if ObjectiveId(o.id) not in known]
    if not new:
        return
    with store.transaction() as uow:
        for o in new:
            uow.save_objective(make_objective(o, clock.now()))
