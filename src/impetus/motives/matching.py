"""Merges proposals that say the same thing in different words.

Exact merging (``merge.py``) only joins outcomes that normalize to the same
text. ``OutcomeMatcher`` first rewords each proposal to an equivalent outcome
already in play, judged by embedding similarity, so "check the finished runs"
joins an open goal to "validate finished runs" instead of starting another.

Open goals are matched first, and their wording always wins, so an adopted
goal's dedup key never changes. A proposal that matches nothing becomes an
anchor that later paraphrases in the same round can match.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from impetus.core.ids import ObjectiveId, dedup_key
from impetus.core.protocols import Embedder
from impetus.core.records import Evidence, Proposal
from impetus.core.snapshot import Snapshot
from impetus.motives.interpret.text import cosine


@dataclass(frozen=True, slots=True)
class _Anchor:
    objective_id: ObjectiveId
    outcome: str
    what: str
    """"open goal <id>" or "proposal by <motive>", for the evidence note."""


class OutcomeMatcher:
    name = "outcome_matcher"

    def __init__(self, embedder: Embedder, *, threshold: float = 0.85) -> None:
        if not 0 < threshold <= 1:
            raise ValueError("threshold must be in (0, 1]")
        self._embedder = embedder
        self._threshold = threshold

    def align(self, proposals: Sequence[Proposal], snapshot: Snapshot) -> list[Proposal]:
        """Reword each proposal to the most similar outcome in play, if similar enough."""
        if not proposals:
            return []
        anchors = [
            _Anchor(g.objective_id, g.target_outcome, f"open goal {g.id}")
            for g in snapshot.open_goals()
        ]
        texts = list(
            dict.fromkeys([a.outcome for a in anchors] + [p.target_outcome for p in proposals])
        )
        vectors = dict(zip(texts, self._embedder.embed(texts), strict=True))

        aligned = []
        for proposal in proposals:
            same_objective = [a for a in anchors if a.objective_id == proposal.objective_id]
            if any(
                dedup_key(a.objective_id, a.outcome) == proposal.dedup_key for a in same_objective
            ):
                aligned.append(proposal)
                continue
            scored = [
                (cosine(vectors[proposal.target_outcome], vectors[a.outcome]), a)
                for a in same_objective
            ]
            score, best = max(scored, key=lambda pair: pair[0], default=(0.0, None))
            if best is None or score < self._threshold:
                anchors.append(
                    _Anchor(
                        proposal.objective_id,
                        proposal.target_outcome,
                        f"proposal by {proposal.proposed_by}",
                    )
                )
                aligned.append(proposal)
                continue
            note = Evidence(
                source=self.name,
                claim=f"{proposal.target_outcome!r} matches {best.what}: {best.outcome!r}",
                observed_at=snapshot.taken_at,
                data={"proposed": proposal.target_outcome, "similarity": round(score, 4)},
            )
            aligned.append(
                replace(proposal, target_outcome=best.outcome, evidence=(*proposal.evidence, note))
            )
        return aligned
