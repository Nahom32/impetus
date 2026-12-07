"""When work in a comparison is done.

- ``ResultRecorded`` (per goal): a run or rerun is done only once its
  latest attempt succeeded *and* left a result recording the evaluation
  split; a run without one cannot be compared. Other goals are done when
  their latest attempt succeeded.
- ``ComparisonReady`` (per objective): every requested explainer has a result,
  they all agree on the split, and the comparison was rechecked after the last
  of them arrived. A deferred extra explainer does not hold delivery back.
"""

from dataclasses import dataclass

from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective, Outcome, OutcomeStatus
from impetus.core.snapshot import Snapshot
from impetus.domains.research.motives import results
from impetus.domains.research.settings import RECHECK, Settings, explainer_of


@dataclass(frozen=True, slots=True)
class ResultRecorded:
    settings: Settings

    def passed(self, goal: Goal, latest: Outcome | None, snapshot: Snapshot) -> bool:
        if latest is None or latest.status is not OutcomeStatus.SUCCEEDED:
            return False
        if explainer_of(goal) is None:
            return True
        return any(self.settings.attribute in e.data for e in (*latest.evidence, *goal.evidence))


@dataclass(frozen=True, slots=True)
class ComparisonReady:
    settings: Settings

    def ready(self, objective: Objective, snapshot: Snapshot) -> str | None:
        found = results(snapshot, objective.id, self.settings)
        requested = self.settings.explainers_for(objective.id)
        if any(name not in found for name in requested):
            return None
        splits = {str(found[name].data[self.settings.attribute]) for name in found}
        if len(splits) != 1:
            return None
        last = max(e.observed_at for e in found.values())
        rechecked = any(
            g.target_outcome == RECHECK
            and g.state is GoalState.SATISFIED
            and any(e.observed_at >= last for e in g.evidence)
            for g in snapshot.goals_for(objective.id)
        )
        if not rechecked:
            return None
        names = ", ".join(requested)
        split = splits.pop()
        return f"explainers {names} all have results on {split} and the comparison was rechecked"
