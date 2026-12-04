from datetime import timedelta

from impetus.core.budget import Budget, Usage
from impetus.core.ids import DecisionId, DedupKey, EventId, GoalId, ObjectiveId, SnapshotId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Alternative, Decision, DecisionAction
from impetus.trace.render import render_budget, render_decision
from tests.factories import NOW, OBJ, goal, snapshot

DUE = (
    "takes 45 min and the deadline is in 1 h; delaying it by more than 15 min jeopardizes delivery"
)


def decision(**overrides: object) -> Decision:
    fields: dict[str, object] = {
        "id": DecisionId("dec_7"),
        "trigger": EventId("evt_3"),
        "action": DecisionAction.DISPATCH,
        "rationale": f"switching from 'tidy' to 'validate runs': it {DUE}",
        "decided_at": NOW + timedelta(minutes=5),
        "budgets": {
            OBJ: Budget(
                limit=Usage(gpu_hours=10),
                spent=Usage(gpu_hours=4, model_tokens=1200),
                reserved=Usage(gpu_hours=3),
            )
        },
        "goal_id": GoalId("validate"),
        "objective_id": OBJ,
        "alternatives": (
            Alternative(
                subject=DedupKey("dk_rerun"),
                selected=False,
                reason="over budget: needs 5 gpu_hours, 3 remain",
                eligible=False,
            ),
            Alternative(
                subject=GoalId("tidy"),
                selected=False,
                reason="ranked lower: no deadline at risk",
                urgency="takes 10 min, 1 h to the deadline",
            ),
            Alternative(subject=GoalId("validate"), selected=True, reason="x", urgency=DUE),
        ),
        "snapshot_id": SnapshotId("snap_1"),
    }
    return Decision(**(fields | overrides))  # type: ignore[arg-type]


def test_renders_the_decision_its_alternatives_and_budgets() -> None:
    state = snapshot(
        goal("validate", GoalState.READY, target_outcome="validate runs"),
        goal("tidy", GoalState.READY, target_outcome="tidy logs"),
    )
    assert render_decision(decision(), state) == "\n".join(
        [
            "Decision dec_7: dispatch validate",
            "  at 2026-01-01 12:05 UTC, after event evt_3",
            "  made from snapshot snap_1",
            "",
            f"Why: switching from 'tidy' to 'validate runs': it {DUE}",
            "",
            "Considered:",
            "  [chosen]       validate ('validate runs')",
            f"                 if delayed: {DUE}",
            "  [ranked lower] tidy ('tidy logs')",
            "                 ranked lower: no deadline at risk",
            "                 if delayed: takes 10 min, 1 h to the deadline",
            "  [not eligible] dk_rerun",
            "                 over budget: needs 5 gpu_hours, 3 remain",
            "",
            "Budgets when decided:",
            "  obj_compare",
            "    gpu_hours: 4 spent, 3 reserved of 10 (3 left)",
            "    model_tokens: 1200 spent, 0 reserved (no limit)",
        ]
    )


def test_without_a_snapshot_goals_are_shown_by_id() -> None:
    text = render_decision(decision(snapshot_id=None))
    assert "made from snapshot" not in text
    assert "  [chosen]       validate\n" in text


def test_a_bare_decision() -> None:
    bare = decision(
        action=DecisionAction.DELIVER_PARTIAL,
        goal_id=None,
        objective_id=ObjectiveId("obj_x"),
        rationale="every remaining path exceeds the budget",
        alternatives=(),
        budgets={},
        snapshot_id=None,
    )
    assert render_decision(bare) == (
        "Decision dec_7: deliver partial obj_x\n"
        "  at 2026-01-01 12:05 UTC, after event evt_3\n"
        "\n"
        "Why: every remaining path exceeds the budget"
    )


def test_an_empty_budget() -> None:
    assert render_budget(Budget(limit=Usage())) == ["nothing spent or reserved"]
