"""The baseline: the same planner driven by a persistent task queue.

It is what an agent without a motivation system typically does. The same
motives turn events into tasks, using the same skills and costs, but:

- tasks run one at a time, first in, first out, and the worker waits for each
  job to finish before starting the next;
- there is no admission: anything proposed is queued, whatever its scope;
- the only budget control is to stop starting tasks once spending reaches the
  limit, without reserving for work already running;
- it delivers when the queue is drained;
- after a crash, tasks that were running are queued again (at-least-once), so
  a job still running on the cluster is started a second time.

The queue lives in its own SQLite file, so it survives crashes like the
agent's store does. ``ConcurrentQueue`` is the same queue with one change: it
starts every queued task at once instead of one at a time
(``docs/concurrent-baselines.md``).
"""

import sqlite3
from datetime import datetime
from pathlib import Path

from impetus.core.budget import Allowance, Budget, Usage
from impetus.core.clock import ManualClock
from impetus.core.ids import GoalId, ObjectiveId, attempt_id
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.records import (
    Event,
    EventKind,
    Evidence,
    Goal,
    Objective,
    OutcomeStatus,
    WakeOnAttempt,
)
from impetus.core.snapshot import Snapshot
from impetus.eval.cluster import Environment
from impetus.eval.systems import Activity, Delivery
from impetus.events.adapter import EventAdapter, RawInput
from impetus.events.sources.callback import Callback
from impetus.runtime.build import Parts, build_parts, make_objective
from impetus.runtime.config import Config
from impetus.store import codec

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    seq          INTEGER PRIMARY KEY,
    outcome      TEXT    NOT NULL UNIQUE,
    capability   TEXT    NOT NULL,
    success      TEXT    NOT NULL,
    cost         TEXT    NOT NULL,
    unlocks      TEXT    NOT NULL,
    status       TEXT    NOT NULL,  -- queued, running, done, failed
    attempts     INTEGER NOT NULL,
    evidence     TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class QueueBaseline:
    name = "task queue"
    running_state = GoalState.ACTIVE
    """How a running task appears in the snapshot the motives read."""

    def __init__(
        self, config: Config, clock: ManualClock, cluster: Environment, path: Path
    ) -> None:
        [objective_config] = config.objectives
        self._clock = clock
        self._cluster = cluster
        self._path = path
        self._parts: Parts = build_parts(config)
        self._objective: Objective = make_objective(objective_config, clock.now())
        self._adapter = EventAdapter(clock)
        self._db: sqlite3.Connection | None = None
        self.activity = Activity()

    # ---------------------------------------------------------------- lifecycle

    def start(self) -> None:
        self._db = sqlite3.connect(self._path, isolation_level=None)
        self._db.executescript(_SCHEMA)
        # At-least-once: whatever was running when the process died runs again.
        self._db.execute("UPDATE tasks SET status = 'queued' WHERE status = 'running'")

    def crash(self) -> None:
        if self._db is not None:
            self._db.close()
        self._db = None

    @property
    def db(self) -> sqlite3.Connection:
        assert self._db is not None, "the system is down"
        return self._db

    # ------------------------------------------------------------------ inputs

    def handle(self, raw: RawInput) -> None:
        self._react(self._adapter.normalize(raw))

    def tick(self) -> None:
        for report in self._cluster.executor.reports():
            outcome = report.outcome
            row = self._task(outcome.goal_id)
            if row is None or not outcome.is_final:
                continue
            seq, status, attempts = row
            if status != "running" or outcome.attempt_id != attempt_id(outcome.goal_id, attempts):
                continue  # a superseded attempt: the queue no longer tracks its job
            succeeded = outcome.status is OutcomeStatus.SUCCEEDED
            summary = Evidence(
                source="executor",
                claim=f"attempt {outcome.attempt_id} {outcome.status}",
                observed_at=report.reported_at,
                refs=outcome.artifacts,
            )
            self._append_evidence(seq, (*outcome.evidence, summary))
            self.db.execute(
                "UPDATE tasks SET status = ? WHERE seq = ?",
                ("done" if succeeded else "failed", seq),
            )
            self._spend(outcome.usage)
            self.activity.applied.append((self._clock.now(), outcome.attempt_id))
            self.activity.found(outcome)
            callback = Callback(
                goal_id=outcome.goal_id,
                attempt_id=outcome.attempt_id,
                status=outcome.status,
                reported_at=report.reported_at,
                job_id=outcome.job_id,
                evidence=outcome.evidence,
                artifacts=outcome.artifacts,
                usage=outcome.usage,
                external_ref=report.report_id,
            )
            self._react(self._adapter.normalize(callback))
        self._start_next()

    # ---------------------------------------------------------------- the queue

    def _react(self, event: Event) -> None:
        """Ask the motives, and queue every task they propose that isn't queued yet."""
        if event.kind is EventKind.CANCELLATION:
            self.db.execute("UPDATE tasks SET status = 'failed' WHERE status = 'queued'")
            return
        proposals = self._parts.motives.propose(event, self.snapshot()).proposals
        for p in proposals:
            self.db.execute(
                "INSERT OR IGNORE INTO tasks"
                " (outcome, capability, success, cost, unlocks, status, attempts, evidence)"
                " VALUES (?, ?, ?, ?, ?, 'queued', 0, ?)",
                (
                    p.target_outcome,
                    p.required_capability,
                    p.success_check,
                    codec.dumps(codec.encode_usage(p.estimated_cost)),
                    codec.dumps(sorted(p.unlocks)),
                    codec.dumps([codec.encode_evidence(e) for e in p.evidence]),
                ),
            )

    def _start_next(self) -> None:
        if self._running() or not self._affordable():
            return
        row = self.db.execute(
            "SELECT seq FROM tasks WHERE status = 'queued' ORDER BY seq LIMIT 1"
        ).fetchone()
        if row is None:
            return
        seq = row[0]
        self.db.execute(
            "UPDATE tasks SET status = 'running', attempts = attempts + 1 WHERE seq = ?", (seq,)
        )
        goal = self._goals()[_goal_id(seq)]
        assert goal.allowance is not None
        self._cluster.executor.dispatch(goal, goal.allowance, attempt_id(goal.id, goal.attempts))

    def _running(self) -> bool:
        return (
            self.db.execute("SELECT 1 FROM tasks WHERE status = 'running'").fetchone() is not None
        )

    def _affordable(self) -> bool:
        """The queue's only budget control: stop once spending reaches the limit."""
        limit, spent = self._objective.budget.limit, self.spent()
        return all(spent[r] < limit[r] for r in limit.resources)

    def idle(self) -> bool:
        if self._running():
            return False
        queued = self.db.execute("SELECT 1 FROM tasks WHERE status = 'queued'").fetchone()
        return queued is None or not self._affordable()

    def next_wakeup(self) -> datetime | None:
        return None

    # ----------------------------------------------------------------- results

    def delivery(self) -> Delivery:
        if not self.idle():
            return Delivery("none")
        snapshot = self.snapshot()
        domain = self._parts.domain
        check = domain.delivery if domain else None
        passes = (
            check is not None
            and check.ready(snapshot.objective(self._objective.id), snapshot) is not None
        )
        at = self.db.execute("SELECT value FROM state WHERE key = 'delivered_at'").fetchone()
        if at is None:
            now = self._clock.now()
            self.db.execute(
                "INSERT INTO state VALUES ('delivered_at', ?)", (codec.encode_time(now),)
            )
            return Delivery("delivered", now, passes)
        return Delivery("delivered", codec.decode_time(at[0]), passes)

    def deliveries(self) -> dict[ObjectiveId, Delivery]:
        return {self._objective.id: self.delivery()}

    def owners(self) -> dict[GoalId, ObjectiveId]:
        return dict.fromkeys(self._goals(), self._objective.id)

    def spent(self) -> Usage:
        row = self.db.execute("SELECT value FROM state WHERE key = 'spent'").fetchone()
        return Usage() if row is None else codec.decode_usage(codec.loads(row[0]))

    def _spend(self, usage: Usage) -> None:
        total = self.spent() + usage
        self.db.execute(
            "INSERT OR REPLACE INTO state VALUES ('spent', ?)",
            (codec.dumps(codec.encode_usage(total)),),
        )

    # ------------------------------------------------------------ as a snapshot

    def snapshot(self) -> Snapshot:
        """The queue seen as goals, so the motives and checks can read it."""
        budget = Budget(limit=self._objective.budget.limit, spent=self.spent())
        objective = Objective(
            id=self._objective.id,
            authority=self._objective.authority,
            desired_outcome=self._objective.desired_outcome,
            scope=self._objective.scope,
            priority=self._objective.priority,
            budget=budget,
            created_at=self._objective.created_at,
        )
        return Snapshot(
            taken_at=self._clock.now(), objectives=[objective], goals=self._goals().values()
        )

    def _goals(self) -> dict[GoalId, Goal]:
        goals: dict[GoalId, Goal] = {}
        for (
            seq,
            outcome,
            capability,
            success,
            cost,
            unlocks,
            status,
            attempts,
            evidence,
        ) in self.db.execute("SELECT * FROM tasks ORDER BY seq"):
            gid = _goal_id(seq)
            estimated = codec.decode_usage(codec.loads(cost))
            state = {
                "queued": GoalState.READY,
                "running": self.running_state,
                "done": GoalState.SATISFIED,
                "failed": GoalState.CLOSED,
            }[status]
            goals[gid] = Goal(
                id=gid,
                objective_id=self._objective.id,
                target_outcome=outcome,
                success_check=success,
                required_capability=capability,
                estimated_cost=estimated,
                state=state,
                evidence=tuple(codec.decode_evidence(e) for e in codec.loads(evidence)),
                unlocks=frozenset(codec.loads(unlocks)),
                allowance=Allowance(goal_id=gid, amount=estimated) if status == "running" else None,
                attempts=attempts,
                wake_conditions=(WakeOnAttempt(attempt_id(gid, attempts)),)
                if state is GoalState.BLOCKED
                else (),
                closure_reason=ClosureReason.FAILED if state is GoalState.CLOSED else None,
            )
        return goals

    def _task(self, goal_id: GoalId) -> tuple[int, str, int] | None:
        if not goal_id.startswith("task-"):
            return None
        row = self.db.execute(
            "SELECT seq, status, attempts FROM tasks WHERE seq = ?", (int(goal_id[5:]),)
        ).fetchone()
        return None if row is None else (row[0], row[1], row[2])

    def _append_evidence(self, seq: int, found: tuple[Evidence, ...]) -> None:
        row = self.db.execute("SELECT evidence FROM tasks WHERE seq = ?", (seq,)).fetchone()
        existing = codec.loads(row[0])
        existing += [codec.encode_evidence(e) for e in found]
        self.db.execute("UPDATE tasks SET evidence = ? WHERE seq = ?", (codec.dumps(existing), seq))


class ConcurrentQueue(QueueBaseline):
    """The task queue, starting every queued task as soon as it is queued.

    Only concurrency changes: there is still no admission, no reservation for
    running work, the same stop once spending reaches the limit (checked as
    each task starts, against what finished jobs have cost), and the same
    at-least-once restart, now of every task that was running.
    """

    name = "concurrent queue"
    running_state = GoalState.BLOCKED
    """Several tasks run at once, each waiting on its job: Blocked, as impetus
    records a goal waiting on its own job, since only one goal can be Active."""

    def _start_next(self) -> None:
        while self._affordable():
            row = self.db.execute(
                "SELECT seq FROM tasks WHERE status = 'queued' ORDER BY seq LIMIT 1"
            ).fetchone()
            if row is None:
                return
            seq = row[0]
            self.db.execute(
                "UPDATE tasks SET status = 'running', attempts = attempts + 1 WHERE seq = ?",
                (seq,),
            )
            goal = self._goals()[_goal_id(seq)]
            assert goal.allowance is not None
            self._cluster.executor.dispatch(
                goal, goal.allowance, attempt_id(goal.id, goal.attempts)
            )


def _goal_id(seq: int) -> GoalId:
    return GoalId(f"task-{seq}")
