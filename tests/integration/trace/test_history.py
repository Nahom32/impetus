"""A goal's history, assembled from decisions, their snapshots, dispatches,
and events recorded by the real pipeline."""

from datetime import timedelta

from impetus.arbiter.policy import RuleArbiter
from impetus.commitment.manager import CommitmentManager
from impetus.core.budget import Budget, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import DecisionId, EventId, GoalId
from impetus.core.protocols import GoalStore
from impetus.core.records import Event, EventKind, Proposal, Provenance
from impetus.events.apply import EventProcessor
from impetus.execution.simulated import JobSpec, SimulatedExecutor
from impetus.runtime.execution import ExecutionStage
from impetus.trace import decide, goal_history, render_history
from tests.factories import NOW, OBJ, objective, proposal
from tests.unit.arbiter.helpers import registry, skill

SKILLS = registry(skill("validate"), skill("search"))
VALIDATE = proposal(
    "validate finished runs",
    estimated_cost=Usage(gpu_hours=2, minutes=45),
    unlocks=frozenset({"comparison table"}),
)
SEARCH = proposal("search for a fourth explainer", required_capability="search")


def trigger(n: int, clock: ManualClock) -> Event:
    return Event(
        id=EventId(f"evt_{n}"),
        kind=EventKind.OBSERVATION,
        occurred_at=clock.now(),
        provenance=Provenance(source="test", received_at=clock.now()),
        objective_id=OBJ,
        payload={"claim": "two runs finished"},
    )


def step(store: GoalStore, clock: ManualClock, n: int, *proposals: Proposal) -> None:
    arbiter = RuleArbiter(
        new_decision_id=lambda: DecisionId(f"dec_{n}"), new_goal_id=lambda: GoalId("validate")
    )
    with store.transaction() as uow:
        manager = CommitmentManager()
        manager.review(uow, clock.now())
        decision = decide(uow, arbiter, trigger(n, clock), proposals, SKILLS)
        manager.apply(uow, decision, proposals)


def test_history_of_a_goal_from_proposal_to_satisfied(store: GoalStore, clock: ManualClock) -> None:
    with store.transaction() as uow:
        uow.save_objective(
            objective(
                budget=Budget(limit=Usage(gpu_hours=10, minutes=600)),
                deadline=NOW + timedelta(hours=1),
            )
        )
    processor = EventProcessor(store, clock)
    execution = ExecutionStage(
        store,
        processor,
        SimulatedExecutor(
            clock,
            JobSpec(
                latency=timedelta(minutes=40),
                usage=Usage(gpu_hours=1.5),
                artifacts=("validation.json",),
                claim="runs A and B use the same eval split",
            ),
        ),
    )

    step(store, clock, 1, VALIDATE, SEARCH)
    clock.advance(timedelta(minutes=1))
    execution.send()
    execution.collect()
    clock.advance(timedelta(minutes=40))
    execution.collect()
    step(store, clock, 2)

    history = goal_history(store, GoalId("validate"))
    assert history is not None
    assert render_history(history) == "\n".join(
        [
            "Goal validate: 'validate finished runs'",
            "  objective obj_compare; now satisfied; 1 attempt(s)",
            "",
            "History:",
            "  2026-01-01 12:00 UTC  decision dec_1: dispatch validate",
            "                        not yet adopted",
            "                        chosen: start 'validate finished runs': it takes 45 min and"
            " the deadline is in 1 h; delaying it by more than 15 min jeopardizes delivery",
            "  2026-01-01 12:00 UTC  attempt 1 requested by dec_1",
            "                        allowance 2 gpu_hours, 45 minutes",
            "  2026-01-01 12:01 UTC  attempt 1 sent to the executor",
            "  2026-01-01 12:01 UTC  validate/attempt-1 progress",
            "                        job simulator-1",
            "  2026-01-01 12:41 UTC  validate/attempt-1 succeeded",
            "                        job simulator-1",
            "                        used 1.5 gpu_hours",
            "                        produced validation.json",
            "                        evidence: runs A and B use the same eval split",
        ]
    )

    # The search was ranked lower, adopted as Ready, and chosen once validation was done.
    search = next(g for g in store.snapshot().goals.values() if g.id != "validate")
    other = goal_history(store, search.id)
    assert other is not None
    [first, second, *_] = other.entries
    assert first.summary == "decision dec_1: dispatch validate"
    assert first.details[0] == "not yet adopted"
    assert first.details[1].startswith("ranked lower: ")
    assert first.details[2] == "if delayed: 1 h to the deadline"
    assert second.summary == f"decision dec_2: dispatch {search.id}"
    assert second.details[:2] == (
        "was ready",
        f"chosen: start {SEARCH.target_outcome!r}: it is due in 19 min",
    )


def test_unknown_goal(store: GoalStore) -> None:
    assert goal_history(store, GoalId("ghost")) is None
