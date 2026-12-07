"""Agent configuration, read from TOML.

A configuration names the store, the objectives the agent may pursue with
their budgets, the skills it can use, which motives are enabled, the executor,
and optionally a domain pack that contributes skills, motives, and a
completion check. Unknown keys are refused, so a typo fails loudly instead of
silently falling back to a default. Semantic interpretation is configured
under ``[interpretation]`` and is off unless enabled.

Example::

    [agent]
    store = "impetus.db"
    max_attempts = 3
    deadline_warning_minutes = 30
    switch_margin_minutes = 30  # optional; unset, less slack alone interrupts

    [[objectives]]
    id = "obj_compare"
    outcome = "compare three temporal graph explainers"
    principal = "alice"
    deadline = 2026-01-01T13:00:00Z
    budget = { gpu_hours = 10, minutes = 600 }

    [[skills]]
    name = "validate"
    description = "check finished runs for consistency"
    cost = { gpu_hours = 1, minutes = 45 }

    [motives]
    enabled = ["resolve_blocker", "evidence_check"]
    evidence_check = { attributes = ["eval_split"] }

    [executor]
    kind = "simulated"
    latency_minutes = 30
"""

import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from impetus.core.budget import Usage
from impetus.core.records import AuthorityKind, CapabilityKind


class ConfigError(ValueError):
    """The configuration is invalid; the message names the offending key."""


@dataclass(frozen=True, slots=True)
class ObjectiveConfig:
    id: str
    outcome: str
    principal: str
    budget: Usage
    scope: str = ""
    authority: AuthorityKind = AuthorityKind.USER
    priority: int = 1
    deadline: datetime | None = None
    permitted_capabilities: frozenset[str] | None = None


@dataclass(frozen=True, slots=True)
class SkillConfig:
    name: str
    description: str
    kind: CapabilityKind = CapabilityKind.FUNCTION
    cost: Usage = field(default_factory=Usage)
    permissions: frozenset[str] = frozenset()
    instructions: str = ""
    parameters: Mapping[str, Any] | None = None
    foreground: bool = False


@dataclass(frozen=True, slots=True)
class ExecutorConfig:
    kind: str = "none"
    """``none``, ``simulated``, ``model``, or ``factory``."""
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MotivesConfig:
    enabled: tuple[str, ...] = ()
    """Built-in motives to register by name."""
    options: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    """Settings for each built-in motive, by name."""
    discover: bool = False
    """Also register motives published by installed packages."""


@dataclass(frozen=True, slots=True)
class DomainConfig:
    pack: str
    """``module:attribute``, a module (its ``pack`` attribute), or an entry point name."""
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Config:
    store: Path
    objectives: tuple[ObjectiveConfig, ...] = ()
    skills: tuple[SkillConfig, ...] = ()
    motives: MotivesConfig = field(default_factory=MotivesConfig)
    executor: ExecutorConfig = field(default_factory=ExecutorConfig)
    domain: DomainConfig | None = None
    grants: frozenset[str] = frozenset()
    """Permissions the agent holds, for skills that require them."""
    max_attempts: int = 3
    max_rounds: int = 3
    deadline_warning: timedelta = timedelta(minutes=30)
    switch_margin: timedelta | None = None
    """If set, less slack alone interrupts the active goal only if waiting for
    it would leave the challenger this much slack or less (see
    ``arbiter.switching``). Unset, less slack alone interrupts."""
    simulated_time: datetime | None = None
    """If set, the agent runs on a simulated clock starting here instead of the wall clock."""
    interpretation: Mapping[str, Any] = field(default_factory=dict)
    """The ``[interpretation]`` table, read by ``runtime.semantic``."""
    model: Mapping[str, Any] | None = None
    """The ``[model]`` table, read by ``runtime.providers`` if a model is needed."""
    embedder: Mapping[str, Any] | None = None
    """The ``[embedder]`` table, read by ``runtime.providers`` if an embedder is needed."""


def load(path: str | Path) -> Config:
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"no configuration at {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from None
    return parse(data, base=path.parent)


def parse(data: Mapping[str, Any], *, base: Path = Path()) -> Config:
    """Build a configuration from parsed TOML; relative paths resolve against ``base``."""
    root = Table(data, "")
    agent = root.table("agent")
    config = Config(
        store=base / agent.text("store", "impetus.db"),
        objectives=tuple(_objective(t) for t in root.tables("objectives")),
        skills=tuple(_skill(t) for t in root.tables("skills")),
        motives=_motives(root.table("motives")),
        executor=_executor(root.table("executor")),
        domain=_domain(root.table("domain")) if "domain" in data else None,
        grants=frozenset(agent.texts("grants")),
        max_attempts=agent.integer("max_attempts", 3, minimum=1),
        max_rounds=agent.integer("max_rounds", 3, minimum=1),
        deadline_warning=timedelta(minutes=agent.number("deadline_warning_minutes", 30)),
        switch_margin=(
            timedelta(minutes=agent.number("switch_margin_minutes", 0))
            if "switch_margin_minutes" in agent.raw
            else None
        ),
        simulated_time=agent.time("simulated_time"),
        interpretation=root.table("interpretation").raw,
        model=root.table("model").raw if "model" in data else None,
        embedder=root.table("embedder").raw if "embedder" in data else None,
    )
    agent.done()
    root.done()
    ids = [o.id for o in config.objectives]
    if len(set(ids)) != len(ids):
        raise ConfigError(f"objective ids must be unique: {ids}")
    names = [s.name for s in config.skills]
    if len(set(names)) != len(names):
        raise ConfigError(f"skill names must be unique: {names}")
    return config


def _objective(t: "Table") -> ObjectiveConfig:
    permitted = t.optional_texts("permitted_capabilities")
    made = ObjectiveConfig(
        id=t.text("id"),
        outcome=t.text("outcome"),
        principal=t.text("principal"),
        budget=t.usage("budget"),
        scope=t.text("scope", ""),
        authority=t.choice("authority", AuthorityKind, AuthorityKind.USER),
        priority=t.integer("priority", 1),
        deadline=t.time("deadline"),
        permitted_capabilities=None if permitted is None else frozenset(permitted),
    )
    t.done()
    return made


def _skill(t: "Table") -> SkillConfig:
    made = SkillConfig(
        name=t.text("name"),
        description=t.text("description"),
        kind=t.choice("kind", CapabilityKind, CapabilityKind.FUNCTION),
        cost=t.usage("cost", required=False),
        permissions=frozenset(t.texts("permissions")),
        instructions=t.text("instructions", ""),
        parameters=t.table("parameters").raw if "parameters" in t.raw else None,
        foreground=t.flag("foreground", False),
    )
    t.done(allow={"parameters"})
    return made


def _motives(t: "Table") -> MotivesConfig:
    enabled = tuple(t.texts("enabled"))
    options = {name: t.table(name).raw for name in t.raw if name not in {"enabled", "discover"}}
    made = MotivesConfig(enabled=enabled, options=options, discover=t.flag("discover", False))
    t.done(allow=set(options))
    return made


def _executor(t: "Table") -> ExecutorConfig:
    kind = t.text("kind", "none")
    if kind not in {"none", "simulated", "model", "factory"}:
        raise ConfigError(f"executor.kind must be none, simulated, model, or factory, not {kind!r}")
    options = {k: v for k, v in t.raw.items() if k != "kind"}
    return ExecutorConfig(kind=kind, options=options)


def _domain(t: "Table") -> DomainConfig:
    made = DomainConfig(pack=t.text("pack"), options=t.table("options").raw)
    t.done()
    return made


class Table:
    """Typed reads from one TOML table, remembering which keys were used."""

    def __init__(self, raw: object, where: str) -> None:
        if not isinstance(raw, Mapping):
            raise ConfigError(f"{where or 'the configuration'} must be a table")
        self.raw: dict[str, Any] = dict(raw)
        self.where = where
        self._used: set[str] = set()

    def path(self, key: str) -> str:
        return f"{self.where}.{key}" if self.where else key

    def _get(self, key: str, default: object, required: bool) -> object:
        self._used.add(key)
        if key not in self.raw:
            if required:
                raise ConfigError(f"{self.path(key)} is required")
            return default
        return self.raw[key]

    def text(self, key: str, default: str | None = None) -> str:
        value = self._get(key, default, default is None)
        if not isinstance(value, str) or (default is None and not value.strip()):
            raise ConfigError(f"{self.path(key)} must be non-empty text")
        return value

    def texts(self, key: str) -> list[str]:
        return self.optional_texts(key) or []

    def optional_texts(self, key: str) -> list[str] | None:
        value = self._get(key, None, False)
        if value is None:
            return None
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ConfigError(f"{self.path(key)} must be a list of text")
        return value

    def integer(self, key: str, default: int, *, minimum: int | None = None) -> int:
        value = self._get(key, default, False)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{self.path(key)} must be a whole number")
        if minimum is not None and value < minimum:
            raise ConfigError(f"{self.path(key)} must be at least {minimum}")
        return value

    def number(self, key: str, default: float) -> float:
        value = self._get(key, default, False)
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise ConfigError(f"{self.path(key)} must be a non-negative number")
        return float(value)

    def flag(self, key: str, default: bool) -> bool:
        value = self._get(key, default, False)
        if not isinstance(value, bool):
            raise ConfigError(f"{self.path(key)} must be true or false")
        return value

    def time(self, key: str) -> datetime | None:
        value = self._get(key, None, False)
        if value is None:
            return None
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                raise ConfigError(f"{self.path(key)} must be a date and time") from None
        if not isinstance(value, datetime) or value.tzinfo is None:
            raise ConfigError(f"{self.path(key)} must be a date and time with a UTC offset")
        return value

    def usage(self, key: str, *, required: bool = True) -> Usage:
        value = self._get(key, {}, required)
        if not isinstance(value, Mapping) or not all(
            isinstance(v, int | float) and not isinstance(v, bool) and v >= 0
            for v in value.values()
        ):
            raise ConfigError(f"{self.path(key)} must map resources to non-negative numbers")
        return Usage({str(k): float(v) for k, v in value.items()})

    def choice[E: (AuthorityKind, CapabilityKind)](self, key: str, kind: type[E], default: E) -> E:
        value = self._get(key, default.value, False)
        try:
            return kind(str(value))
        except ValueError:
            options = ", ".join(e.value for e in kind)
            raise ConfigError(f"{self.path(key)} must be one of {options}") from None

    def table(self, key: str) -> "Table":
        self._used.add(key)
        return Table(self.raw.get(key, {}), self.path(key))

    def tables(self, key: str) -> list["Table"]:
        self._used.add(key)
        value = self.raw.get(key, [])
        if not isinstance(value, list):
            raise ConfigError(f"{self.path(key)} must be an array of tables")
        return [Table(v, f"{self.path(key)}[{i}]") for i, v in enumerate(value)]

    def done(self, allow: Iterable[str] = ()) -> None:
        unknown = sorted(set(self.raw) - self._used - set(allow))
        if unknown:
            raise ConfigError(f"unknown key(s) in {self.where or 'the configuration'}: {unknown}")
