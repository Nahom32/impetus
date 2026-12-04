"""Builds a running agent from its configuration.

This is the composition root: it opens the store, records configured
objectives the store does not have yet, and wires skills, motives, the
arbiter, the commitment manager, and the executor into an ``Agent``.
Objectives already in the store keep their recorded state (budget spent,
conclusion); the configuration only introduces new ones.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from impetus.arbiter.policy import RuleArbiter
from impetus.arbiter.urgency import UrgencyEstimator
from impetus.capabilities.registry import SkillRegistry
from impetus.capabilities.skill import Skill
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Budget
from impetus.core.clock import ManualClock, SystemClock
from impetus.core.ids import ObjectiveId
from impetus.core.protocols import Clock, GoalStore, Motive
from impetus.core.records import Authority, CapabilityKind, Objective
from impetus.execution.executor import Executor
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.motives.builtin.evidence_check import EvidenceCheck
from impetus.motives.builtin.resolve_blocker import ResolveBlocker
from impetus.motives.registry import MotiveRegistry
from impetus.runtime.config import Config, ConfigError, ObjectiveConfig, SkillConfig, Table
from impetus.runtime.domain import DomainPack, load_domain, resolve
from impetus.runtime.loop import Agent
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
) -> Runtime:
    """Wire an agent from ``config``. Passing ``clock``, ``store``, or
    ``executor`` overrides what the configuration would build."""
    if clock is None:
        clock = ManualClock(config.simulated_time) if config.simulated_time else SystemClock()
    closers: list[Callable[[], None]] = []
    if store is None:
        sqlite = SQLiteGoalStore(config.store, clock=clock)
        closers.append(sqlite.close)
        store = sqlite
    domain = None if config.domain is None else load_domain(config.domain)

    skills = [_skill(s) for s in config.skills] + list(domain.skills if domain else ())
    capabilities = SkillRegistry(skills, grants=config.grants)
    motives = MotiveRegistry([*builtin_motives(config), *(domain.motives if domain else ())])
    if config.motives.discover:
        motives.discover()
    if executor is None:
        executor = build_executor(config, clock)

    _introduce_objectives(store, config.objectives, clock)
    agent = Agent(
        store,
        clock,
        motives=motives,
        capabilities=capabilities,
        arbiter=RuleArbiter(urgency=UrgencyEstimator(margin=config.deadline_warning)),
        commitment=CommitmentManager(
            completion=domain.completion if domain else None, max_attempts=config.max_attempts
        ),
        executor=executor,
        max_rounds=config.max_rounds,
        deadline_warning=config.deadline_warning,
    )
    return Runtime(agent, store, clock, executor, domain, closers)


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


def build_executor(config: Config, clock: Clock) -> Executor | None:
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
        case other:
            raise ConfigError(f"executor kind {other!r} needs semantic configuration")


def _introduce_objectives(
    store: GoalStore, objectives: tuple[ObjectiveConfig, ...], clock: Clock
) -> None:
    known = store.snapshot().objectives
    new = [o for o in objectives if ObjectiveId(o.id) not in known]
    if not new:
        return
    with store.transaction() as uow:
        for o in new:
            uow.save_objective(
                Objective(
                    id=ObjectiveId(o.id),
                    authority=Authority(kind=o.authority, principal=o.principal),
                    desired_outcome=o.outcome,
                    scope=o.scope,
                    priority=o.priority,
                    budget=Budget(limit=o.budget),
                    created_at=clock.now(),
                    deadline=o.deadline,
                    permitted_capabilities=o.permitted_capabilities,
                )
            )
