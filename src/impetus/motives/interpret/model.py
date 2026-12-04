"""Asks a language model to interpret free text, and checks its reply strictly."""

import json
from dataclasses import dataclass, field

from impetus.core.protocols import ModelClient
from impetus.core.records import Event, EventKind, Finding, Interpretation
from impetus.core.snapshot import Snapshot
from impetus.motives.interpret.text import event_text

SYSTEM = (
    "You interpret events for an agent's motivation system. "
    "Reply with a single JSON object and nothing else."
)
REPLY_FORMAT = (
    'Reply as {"findings": [{"claim": "<one statement>", "refs": ["<identifier>"], '
    '"data": {}, "confidence": <0 to 1>}]}. Use an empty list if nothing applies.'
)
_FINDING_KEYS = frozenset({"claim", "refs", "data", "confidence"})


class MalformedReplyError(ValueError):
    """The model's reply is not in the required format."""


@dataclass(frozen=True, slots=True)
class ModelInterpreter:
    client: ModelClient
    task: str
    """What to look for, e.g. "Identify any new explainer the user wants compared"."""
    name: str = "model"
    prompt_version: str = "1"
    subscriptions: frozenset[EventKind] = field(
        default_factory=lambda: frozenset({EventKind.USER_REQUEST, EventKind.OBSERVATION})
    )

    @property
    def version(self) -> str:
        """Changes with the prompt or the model, so either change reinterprets."""
        return f"{self.prompt_version}+{self.client.provider}/{self.client.model}"

    def prompt(self, event: Event) -> str:
        return f"{self.task}\n\nEvent ({event.kind}):\n{event_text(event)}\n\n{REPLY_FORMAT}"

    def interpret(self, event: Event, snapshot: Snapshot) -> Interpretation | None:
        if not event_text(event):
            return None
        reply = self.client.complete(self.prompt(event), system=SYSTEM)
        try:
            findings = parse_findings(reply.text)
            notes: tuple[str, ...] = ()
        except MalformedReplyError as exc:
            findings, notes = (), (f"rejected malformed reply: {exc}",)
        return Interpretation(
            interpreter=self.name,
            version=self.version,
            findings=findings,
            usage=reply.usage,
            model=reply.model,
            notes=notes,
        )


def parse_findings(text: str) -> tuple[Finding, ...]:
    """Parse a reply in ``REPLY_FORMAT``; a surrounding code fence is tolerated."""
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    try:
        reply = json.loads(body)
    except json.JSONDecodeError as exc:
        raise MalformedReplyError(f"not JSON ({exc.msg})") from None
    if not isinstance(reply, dict) or set(reply) != {"findings"}:
        raise MalformedReplyError('expected an object with only "findings"')
    items = reply["findings"]
    if not isinstance(items, list):
        raise MalformedReplyError('"findings" must be a list')
    return tuple(_finding(i, item) for i, item in enumerate(items))


def _finding(index: int, item: object) -> Finding:
    where = f"finding {index}"
    if not isinstance(item, dict) or not {"claim"} <= set(item) <= _FINDING_KEYS:
        raise MalformedReplyError(f"{where} must have a claim and only {sorted(_FINDING_KEYS)}")
    claim, refs = item["claim"], item.get("refs", [])
    data, confidence = item.get("data", {}), item.get("confidence", 1.0)
    if not isinstance(claim, str) or not claim.strip():
        raise MalformedReplyError(f"{where}: claim must be non-empty text")
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        raise MalformedReplyError(f"{where}: refs must be a list of strings")
    if not isinstance(data, dict):
        raise MalformedReplyError(f"{where}: data must be an object")
    if isinstance(confidence, bool) or not isinstance(confidence, int | float):
        raise MalformedReplyError(f"{where}: confidence must be a number")
    if not 0 <= confidence <= 1:
        raise MalformedReplyError(f"{where}: confidence must be between 0 and 1")
    return Finding(claim=claim, refs=tuple(refs), data=data, confidence=float(confidence))
