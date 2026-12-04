"""Pattern rules for inputs with a known format: cheap, exact, and free."""

import re
from dataclasses import dataclass, field

from impetus.core.records import Event, EventKind, Finding, Interpretation
from impetus.core.snapshot import Snapshot
from impetus.motives.interpret.text import event_text


@dataclass(frozen=True, slots=True)
class Rule:
    """A regular expression and the claim it supports.

    ``claim`` is a format string over the pattern's named groups. Every named
    group becomes a ``data`` entry; those listed in ``refs`` also become refs.
    """

    pattern: re.Pattern[str]
    claim: str
    refs: tuple[str, ...] = ()

    @classmethod
    def compile(cls, pattern: str, claim: str, *refs: str) -> "Rule":
        return cls(re.compile(pattern, re.IGNORECASE), claim, refs)

    def __post_init__(self) -> None:
        if unknown := set(self.refs) - set(self.pattern.groupindex):
            raise ValueError(f"refs {sorted(unknown)} are not named groups of the pattern")


@dataclass(frozen=True, slots=True)
class RuleInterpreter:
    rules: tuple[Rule, ...]
    name: str = "rules"
    version: str = "1"
    subscriptions: frozenset[EventKind] = field(default_factory=lambda: frozenset(EventKind))

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        text = event_text(event)
        if not text:
            return None
        findings = []
        for rule in self.rules:
            for match in rule.pattern.finditer(text):
                groups = {k: v for k, v in match.groupdict().items() if v is not None}
                findings.append(
                    Finding(
                        claim=rule.claim.format(**groups),
                        refs=tuple(groups[r] for r in rule.refs if r in groups),
                        data=groups,
                    )
                )
        return Interpretation(interpreter=self.name, version=self.version, findings=tuple(findings))
