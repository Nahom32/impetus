from datetime import datetime

import pytest

from impetus.core.ids import GoalId, JobId, ObjectiveId
from impetus.core.lifecycle import GoalState
from impetus.core.records import Goal, Objective
from impetus.core.snapshot import Snapshot, SnapshotError
from tests.factories import NOW, goal, objective


def snap(*goals: Goal, objectives: tuple[Objective, ...] | None = None) -> Snapshot:
    return Snapshot(
        taken_at=NOW,
        objectives=objectives if objectives is not None else (objective(),),
        goals=goals,
    )


class TestValidation:
    def test_empty_snapshot(self) -> None:
        s = snap()
        assert s.active_goal is None
        assert s.open_goals() == ()

    def test_naive_timestamp_rejected(self) -> None:
        with pytest.raises(SnapshotError, match="timezone-aware"):
            Snapshot(taken_at=datetime(2026, 1, 1), objectives=(), goals=())

    def test_duplicate_objective_ids(self) -> None:
        with pytest.raises(SnapshotError, match="duplicate objective"):
            snap(objectives=(objective(), objective()))

    def test_duplicate_goal_ids(self) -> None:
        with pytest.raises(SnapshotError, match="duplicate goal"):
            snap(goal("g"), goal("g", target_outcome="something else"))

    def test_unknown_objective(self) -> None:
        with pytest.raises(SnapshotError, match="unknown"):
            snap(goal(objective_id=ObjectiveId("obj_missing")))

    def test_unknown_dependency(self) -> None:
        with pytest.raises(SnapshotError, match="depends on unknown"):
            snap(goal(dependencies=frozenset({GoalId("ghost")})))

    def test_one_active_goal_at_most(self) -> None:
        with pytest.raises(SnapshotError, match="more than one active"):
            snap(goal("a", GoalState.ACTIVE), goal("b", GoalState.ACTIVE))

    def test_open_goals_cannot_share_dedup_key(self) -> None:
        with pytest.raises(SnapshotError, match="share a dedup key"):
            snap(goal("a", target_outcome="x"), goal("b", target_outcome="X "))

    def test_closed_goal_may_share_dedup_key(self) -> None:
        s = snap(goal("a", GoalState.CLOSED, target_outcome="x"), goal("b", target_outcome="x"))
        assert s.open_goal_for(s.goal(GoalId("b")).dedup_key) == s.goal(GoalId("b"))

    def test_job_outstanding_on_one_goal_only(self) -> None:
        jobs = frozenset({JobId("job_1")})
        with pytest.raises(SnapshotError, match="outstanding on"):
            snap(goal("a", outstanding_jobs=jobs), goal("b", outstanding_jobs=jobs))


class TestQueries:
    def test_lookups(self) -> None:
        g = goal("a", outstanding_jobs=frozenset({JobId("job_9")}))
        s = snap(g)
        assert s.goal(GoalId("a")) is g
        assert s.objective(g.objective_id).id == g.objective_id
        assert s.goal_for_job(JobId("job_9")) is g
        assert s.goal_for_job(JobId("nope")) is None
        assert s.open_goal_for(g.dedup_key) is g

    def test_state_queries(self) -> None:
        active = goal("a", GoalState.ACTIVE)
        ready = goal("b", GoalState.READY)
        done = goal("c", GoalState.SATISFIED)
        s = snap(active, ready, done)
        assert s.active_goal is active
        assert s.goals_in(GoalState.READY, GoalState.SATISFIED) == (ready, done)
        assert s.open_goals() == (active, ready)

    def test_goals_for_objective(self) -> None:
        other = objective(id=ObjectiveId("obj_other"))
        mine = goal("a")
        theirs = goal("b", objective_id=other.id)
        s = snap(mine, theirs, objectives=(objective(), other))
        assert s.goals_for(other.id) == (theirs,)

    def test_dependencies(self) -> None:
        dep = goal("dep", GoalState.SATISFIED)
        pending = goal("pending")
        child = goal("child", dependencies=frozenset({dep.id}))
        blocked_child = goal("blocked", dependencies=frozenset({dep.id, pending.id}))
        s = snap(dep, pending, child, blocked_child)
        assert s.dependents_of(dep.id) == (child, blocked_child)
        assert s.dependencies_satisfied(child.id)
        assert not s.dependencies_satisfied(blocked_child.id)


class TestReadOnly:
    def test_cannot_set_attributes(self) -> None:
        with pytest.raises(AttributeError):
            snap().taken_at = NOW

    def test_mappings_are_read_only(self) -> None:
        s = snap(goal("a"))
        with pytest.raises(TypeError):
            s.goals[GoalId("b")] = goal("b")  # type: ignore[index]
        with pytest.raises(TypeError):
            s.objectives[ObjectiveId("x")] = objective()  # type: ignore[index]

    def test_goals_are_frozen(self) -> None:
        s = snap(goal("a"))
        with pytest.raises(AttributeError):
            s.goal(GoalId("a")).state = GoalState.READY  # type: ignore[misc]

    def test_snapshot_does_not_alias_input(self) -> None:
        goals = [goal("a")]
        s = snap(*goals)
        goals.append(goal("b"))
        assert list(s.goals) == [GoalId("a")]


class TestAttemptStarts:
    def test_a_recorded_start_is_kept(self) -> None:
        active = goal("a", GoalState.ACTIVE)
        s = Snapshot(
            taken_at=NOW, objectives=(objective(),), goals=(active,), started={active.id: NOW}
        )
        assert s.started == {active.id: NOW}
        assert s.started_at(active.id) == NOW
        assert s.started_at(GoalId("other")) is None

    def test_no_starts_by_default(self) -> None:
        assert snap(goal("a")).started == {}

    def test_a_start_for_an_unknown_goal_is_refused(self) -> None:
        with pytest.raises(SnapshotError, match="unknown goals"):
            Snapshot(taken_at=NOW, objectives=(objective(),), goals=(), started={GoalId("x"): NOW})

    def test_a_naive_start_is_refused(self) -> None:
        with pytest.raises(SnapshotError, match="timezone-aware"):
            Snapshot(
                taken_at=NOW,
                objectives=(objective(),),
                goals=(goal("a"),),
                started={GoalId("a"): datetime(2026, 1, 1)},
            )
