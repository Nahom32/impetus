"""Every decision is recorded with the state it was made from, the budgets as
they stood, and the proposals it was given."""

from datetime import timedelta

from impetus.arbiter.policy import RuleArbiter
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Usage
from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.lifecycle import GoalState
from impetus.core.protocols import GoalStore
from impetus.core.records import DecisionAction, Event, EventKind, Provenance
from impetus.trace import decide
from tests.factories import NOW, OBJ, goal, proposal, seed
from tests.unit.arbiter.helpers import registry, skill

TRIGGER = Event(
    id=EventId("evt_1"),
    kind=EventKind.OBSERVATION,
    occurred_at=NOW,
    provenance=Provenance(source="test", received_at=NOW),
    objective_id=OBJ,
    payload={"claim": "two runs finished"},
)
SKILLS = registry(skill("validate"), skill("search"))


def arbiter(n: int = 1) -> RuleArbiter:
    return RuleArbiter(
        new_decision_id=lambda: DecisionId(f"dec_{n}"), new_goal_id=lambda: GoalId(f"goal_{n}")
    )


def test_a_decision_cites_the_state_it_was_made_from(store: GoalStore) -> None:
    seed(
        store,
        goal("ready", GoalState.READY, target_outcome="validate runs"),
        reserved=Usage(),
        deadline=NOW + timedelta(hours=1),
    )
    urgent = proposal("search papers", required_capability="search")
    with store.transaction() as uow:
        before = uow.snapshot()
        decision = decide(uow, arbiter(), TRIGGER, [urgent], SKILLS)
        CommitmentManager().apply(uow, decision, [urgent])

    [recorded] = store.decisions()
    assert recorded == decision
    assert recorded.action is DecisionAction.DISPATCH
    assert recorded.snapshot_id is not None
    seen = store.load_snapshot(recorded.snapshot_id)
    assert seen is not None
    assert dict(seen.goals) == dict(before.goals)  # before the decision took effect
    assert recorded.goal_id is not None
    assert store.snapshot().goal(recorded.goal_id).state is GoalState.ACTIVE
    assert recorded.goal_id not in seen.goals or seen.goal(recorded.goal_id).state is not (
        GoalState.ACTIVE
    )
    assert dict(recorded.budgets) == {OBJ: before.objective(OBJ).budget}
    assert all(a.urgency for a in recorded.alternatives)
    assert recorded.proposals == (urgent,)


def test_decisions_on_an_unchanged_state_share_a_snapshot(store: GoalStore) -> None:
    seed(store, goal("blocked", GoalState.BLOCKED), reserved=Usage())
    with store.transaction() as uow:
        first = decide(uow, arbiter(1), TRIGGER, [], SKILLS)
        CommitmentManager().apply(uow, first)
    with store.transaction() as uow:
        second = decide(uow, arbiter(2), TRIGGER, [], SKILLS)
        CommitmentManager().apply(uow, second)
    assert first.action is second.action is DecisionAction.WAIT
    assert first.snapshot_id == second.snapshot_id
    assert [d.snapshot_id for d in store.decisions()] == [first.snapshot_id] * 2
