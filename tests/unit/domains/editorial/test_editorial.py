"""The editorial pack's parts."""

from impetus.core.budget import Usage
from impetus.domains.editorial import pack
from impetus.domains.editorial.settings import ANSWER, BRIEF, REPORT, kind_of, steps
from tests.factories import objective


def test_each_kind_has_its_steps() -> None:
    assert steps(REPORT) == ("draft the report", "edit the report", "finalise the report")
    assert steps(BRIEF) == ("draft the brief", "edit the brief", "finalise the brief")
    assert steps(ANSWER) == ("write the answer",)


def test_the_kind_is_named_in_the_desired_outcome() -> None:
    assert kind_of(objective(desired_outcome="deliver the brief")) == BRIEF
    assert kind_of(objective(desired_outcome="ship feature F")) is None


def test_the_pack_offers_a_skill_per_step_with_its_cost() -> None:
    made = {s.name: s for s in pack({}).skills}
    assert sorted(made) == sorted(
        [
            "draft_the_report",
            "edit_the_report",
            "finalise_the_report",
            "draft_the_brief",
            "edit_the_brief",
            "finalise_the_brief",
            "write_the_answer",
        ]
    )
    assert made["draft_the_report"].foreground
    assert not made["edit_the_report"].foreground
    assert made["draft_the_brief"].estimated_cost == Usage(credits=0.5, minutes=60)


def test_what_is_left_counts_every_step_not_done_and_paused_progress() -> None:

    from impetus.core.lifecycle import GoalState
    from impetus.core.records import Checkpoint, WakeOnJob
    from impetus.domains.editorial.checks import WritingLeft
    from impetus.domains.editorial.settings import Settings
    from tests.factories import JOB, NOW, OBJ, goal, snapshot

    brief = objective(desired_outcome="deliver the brief")
    left = WritingLeft(Settings().costs)
    assert left.minutes(brief, snapshot(objectives=(brief,))) is None  # not commissioned
    drafting = goal("g", GoalState.ACTIVE, objective_id=OBJ, target_outcome="draft the brief")
    assert left.minutes(brief, snapshot(drafting, objectives=(brief,))) == 60 + 30 + 15
    paused = goal(
        "g",
        GoalState.SUSPENDED,
        objective_id=OBJ,
        target_outcome="draft the brief",
        checkpoint=Checkpoint(summary="half", saved_at=NOW, data={"progress": 0.5}),
        wake_conditions=(WakeOnJob(JOB),),
    )
    assert left.minutes(brief, snapshot(paused, objectives=(brief,))) == 30 + 30 + 15
    drafted = goal("g", GoalState.SATISFIED, objective_id=OBJ, target_outcome="draft the brief")
    assert left.minutes(brief, snapshot(drafted, objectives=(brief,))) == 30 + 15
