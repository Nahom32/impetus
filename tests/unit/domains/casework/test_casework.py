"""The casework pack's parts."""

from impetus.core.budget import Usage
from impetus.core.lifecycle import GoalState
from impetus.core.records import Checkpoint, WakeOnJob
from impetus.domains.casework import pack
from impetus.domains.casework.checks import WorkLeft
from impetus.domains.casework.settings import FILING, LETTER, MOTION, Settings, kind_of, steps
from tests.factories import JOB, NOW, OBJ, goal, objective, snapshot


def test_each_kind_has_its_steps() -> None:
    assert steps(FILING) == (
        "research the filing",
        "draft the filing",
        "have the filing reviewed",
        "file the filing",
    )
    assert steps(MOTION) == ("draft the motion", "have the motion reviewed", "file the motion")
    assert steps(LETTER) == ("write the letter",)
    assert kind_of(objective(desired_outcome="deliver the motion")) == MOTION


def test_research_drafting_and_writing_are_foreground_reviews_and_filings_are_not() -> None:
    made = {s.name: s for s in pack({}).skills}
    assert made["research_the_filing"].foreground
    assert made["write_the_letter"].foreground
    assert not made["have_the_motion_reviewed"].foreground
    assert not made["file_the_filing"].foreground
    assert made["draft_the_motion"].estimated_cost == Usage(credits=0.4, minutes=45)


def test_what_is_left_counts_steps_not_done_and_paused_progress_only() -> None:
    motion = objective(desired_outcome="deliver the motion")
    left = WorkLeft(Settings().costs)
    assert left.minutes(motion, snapshot(objectives=(motion,))) is None
    running = goal("g", GoalState.ACTIVE, objective_id=OBJ, target_outcome="draft the motion")
    assert left.minutes(motion, snapshot(running, objectives=(motion,))) == 45 + 45 + 15
    paused = goal(
        "g",
        GoalState.SUSPENDED,
        objective_id=OBJ,
        target_outcome="draft the motion",
        checkpoint=Checkpoint(summary="a third", saved_at=NOW, data={"progress": 1 / 3}),
        wake_conditions=(WakeOnJob(JOB),),
    )
    assert left.minutes(motion, snapshot(paused, objectives=(motion,))) == 30 + 45 + 15
