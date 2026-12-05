"""Domain packs: the skills, motives, and completion check for one kind of work.

The core is domain-neutral; a pack supplies what a particular domain needs
(research, support, ...). A configuration names a pack as ``module:attribute``,
as a module whose ``pack`` attribute is the pack, or as the name of an entry
point in the ``impetus.domains`` group. The attribute may be a ``DomainPack``
or a callable that takes the configured options and returns one.
"""

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import entry_points
from typing import Any

from impetus.capabilities.skill import Skill
from impetus.commitment.stopping import CompletionCheck
from impetus.core.protocols import DeliveryCheck, Motive, RemainingWork
from impetus.runtime.config import ConfigError, DomainConfig

ENTRY_POINT_GROUP = "impetus.domains"


@dataclass(frozen=True, slots=True)
class DomainPack:
    name: str
    skills: tuple[Skill, ...] = ()
    motives: tuple[Motive, ...] = ()
    completion: CompletionCheck | None = None
    """How to tell a goal is done; the default checks that its latest attempt succeeded."""
    delivery: DeliveryCheck | None = None
    """How to tell the objective as a whole is done; without one, it is delivered
    once nothing is left to run and its goals are finished."""
    remaining_work: RemainingWork | None = None
    """How much work an objective has left, for a selection policy that looks
    beyond the next step (``Selection(lookahead=True)``)."""


def resolve(spec: str, *, group: str = ENTRY_POINT_GROUP, default_attribute: str = "pack") -> Any:
    """Find the object ``spec`` names: ``module:attr``, ``module``, or an entry point."""
    if ":" in spec:
        module, _, attribute = spec.partition(":")
    elif "." in spec:
        module, attribute = spec, default_attribute
    else:
        found = [ep for ep in entry_points(group=group) if ep.name == spec]
        if not found:
            raise ConfigError(f"no {group} entry point named {spec!r}")
        return found[0].load()
    try:
        return getattr(importlib.import_module(module), attribute)
    except ImportError as exc:
        raise ConfigError(f"cannot import {module!r}: {exc}") from None
    except AttributeError:
        raise ConfigError(f"{module!r} has no attribute {attribute!r}") from None


def load_domain(config: DomainConfig) -> DomainPack:
    target = resolve(config.pack)
    if isinstance(target, DomainPack):
        if config.options:
            raise ConfigError(f"domain pack {target.name} takes no options")
        return target
    if callable(target):
        factory: Callable[[Mapping[str, Any]], object] = target
        made = factory(config.options)
        if isinstance(made, DomainPack):
            return made
    raise ConfigError(f"{config.pack!r} does not provide a DomainPack")
