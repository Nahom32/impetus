"""SQLite-backed GoalStore.

One connection per store, used from one thread. A transaction is a
``BEGIN IMMEDIATE`` ... ``COMMIT`` block, so the write lock is taken up front and
the snapshot a unit of work reads cannot be changed underneath it by another
process. Reads outside a transaction run in their own short read transaction.
"""

import sqlite3
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from impetus.core.clock import SystemClock
from impetus.core.ids import (
    AttemptId,
    DecisionId,
    EventId,
    GoalId,
    JobId,
    ObjectiveId,
    SnapshotId,
)
from impetus.core.ids import attempt_id as attempt_of
from impetus.core.lifecycle import ClosureReason, GoalState
from impetus.core.protocols import Clock, ConflictError, StoreError
from impetus.core.records import (
    CancelRequest,
    Checkpoint,
    Decision,
    DecisionAction,
    DispatchRequest,
    Event,
    Evidence,
    Goal,
    Objective,
)
from impetus.core.snapshot import Snapshot
from impetus.store import codec
from impetus.store.base import check_goal_transition, check_new_dispatch
from impetus.store.sqlite.connection import MEMORY, connect
from impetus.store.sqlite.migrator import migrate


@contextmanager
def _constraints() -> Iterator[None]:
    """Turn constraint violations into ``StoreError``."""
    try:
        yield
    except sqlite3.IntegrityError as exc:
        raise StoreError(f"constraint violated: {exc}") from exc


# ------------------------------------------------------------------------ reads


def _load_snapshot(conn: sqlite3.Connection, clock: Clock) -> Snapshot:
    objectives = [
        codec.decode_objective(codec.loads(row["body"]))
        for row in conn.execute("SELECT body FROM objectives")
    ]
    goals = _load_goals(conn)
    return Snapshot(
        taken_at=clock.now(), objectives=objectives, goals=goals, started=_active_start(conn, goals)
    )


def _active_start(conn: sqlite3.Connection, goals: list[Goal]) -> dict[GoalId, datetime]:
    """When the active goal's current attempt was dispatched, from its request."""
    active = next((g for g in goals if g.state is GoalState.ACTIVE and g.attempts), None)
    if active is None:
        return {}
    row = conn.execute(
        "SELECT requested_at FROM pending_dispatches WHERE attempt_id = ?",
        (attempt_of(active.id, active.attempts),),
    ).fetchone()
    return {} if row is None else {active.id: codec.decode_time(row["requested_at"])}


def _load_goals(conn: sqlite3.Connection, goal_id: GoalId | None = None) -> list[Goal]:
    where, args = ("WHERE goal_id = ?", (goal_id,)) if goal_id else ("", ())

    deps: defaultdict[str, set[GoalId]] = defaultdict(set)
    for row in conn.execute(f"SELECT goal_id, depends_on FROM goal_dependencies {where}", args):
        deps[row["goal_id"]].add(GoalId(row["depends_on"]))

    jobs: defaultdict[str, set[JobId]] = defaultdict(set)
    for row in conn.execute(f"SELECT goal_id, job_id FROM outstanding_jobs {where}", args):
        jobs[row["goal_id"]].add(JobId(row["job_id"]))

    evidence: defaultdict[str, list[Evidence]] = defaultdict(list)
    for row in conn.execute(f"SELECT * FROM evidence {where} ORDER BY goal_id, position", args):
        evidence[row["goal_id"]].append(
            Evidence(
                source=row["source"],
                claim=row["claim"],
                observed_at=codec.decode_time(row["observed_at"]),
                refs=tuple(codec.loads(row["refs"])),
                data=codec.loads(row["data"]),
            )
        )

    checkpoints = {
        row["goal_id"]: Checkpoint(
            summary=row["summary"],
            saved_at=codec.decode_time(row["saved_at"]),
            data=codec.loads(row["data"]),
        )
        for row in conn.execute(f"SELECT * FROM checkpoints {where}", args)
    }

    allowances = {
        row["goal_id"]: codec.decode_allowance(
            {"goal_id": row["goal_id"], "amount": codec.loads(row["amount"])}
        )
        for row in conn.execute(f"SELECT * FROM reservations {where}", args)
    }

    goal_where = "WHERE id = ?" if goal_id else ""
    goals = []
    for row in conn.execute(f"SELECT * FROM goals {goal_where} ORDER BY rowid", args):
        gid = row["id"]
        reason = row["closure_reason"]
        goals.append(
            Goal(
                id=GoalId(gid),
                objective_id=ObjectiveId(row["objective_id"]),
                target_outcome=row["target_outcome"],
                success_check=row["success_check"],
                required_capability=row["required_capability"],
                estimated_cost=codec.decode_usage(codec.loads(row["estimated_cost"])),
                state=GoalState(row["state"]),
                dependencies=frozenset(deps[gid]),
                evidence=tuple(evidence[gid]),
                unlocks=frozenset(codec.loads(row["unlocks"])),
                allowance=allowances.get(gid),
                checkpoint=checkpoints.get(gid),
                wake_conditions=tuple(
                    codec.decode_wake_condition(w) for w in codec.loads(row["wake_conditions"])
                ),
                outstanding_jobs=frozenset(jobs[gid]),
                attempts=row["attempts"],
                closure_reason=None if reason is None else ClosureReason(reason),
                closure_note=row["closure_note"],
            )
        )
    return goals


def _decode_dispatch(row: sqlite3.Row) -> DispatchRequest:
    return DispatchRequest(
        attempt_id=AttemptId(row["attempt_id"]),
        goal_id=GoalId(row["goal_id"]),
        decision_id=DecisionId(row["decision_id"]),
        allowance=codec.decode_allowance(codec.loads(row["allowance"])),
        requested_at=codec.decode_time(row["requested_at"]),
        sent_at=codec.decode_optional_time(row["sent_at"]),
    )


def _load_dispatch(conn: sqlite3.Connection, attempt_id: AttemptId) -> DispatchRequest | None:
    row = conn.execute(
        "SELECT * FROM pending_dispatches WHERE attempt_id = ?", (attempt_id,)
    ).fetchone()
    return None if row is None else _decode_dispatch(row)


def _decode_cancel(row: sqlite3.Row) -> CancelRequest:
    return CancelRequest(
        attempt_id=AttemptId(row["attempt_id"]),
        goal_id=GoalId(row["goal_id"]),
        reason=row["reason"],
        requested_at=codec.decode_time(row["requested_at"]),
        sent_at=codec.decode_optional_time(row["sent_at"]),
    )


def _load_cancel(conn: sqlite3.Connection, attempt_id: AttemptId) -> CancelRequest | None:
    row = conn.execute(
        "SELECT * FROM cancel_requests WHERE attempt_id = ?", (attempt_id,)
    ).fetchone()
    return None if row is None else _decode_cancel(row)


def _decode_decision(row: sqlite3.Row) -> Decision:
    goal_id, objective_id, snapshot_id = row["goal_id"], row["objective_id"], row["snapshot_id"]
    return Decision(
        id=DecisionId(row["id"]),
        trigger=EventId(row["trigger_id"]),
        action=DecisionAction(row["action"]),
        rationale=row["rationale"],
        decided_at=codec.decode_time(row["decided_at"]),
        budgets=codec.decode_budgets(codec.loads(row["budgets"])),
        goal_id=None if goal_id is None else GoalId(goal_id),
        objective_id=None if objective_id is None else ObjectiveId(objective_id),
        alternatives=tuple(codec.decode_alternative(a) for a in codec.loads(row["alternatives"])),
        snapshot_id=None if snapshot_id is None else SnapshotId(snapshot_id),
        proposals=tuple(codec.decode_proposal(p) for p in codec.loads(row["proposals"])),
    )


# ----------------------------------------------------------------------- writes


class SQLiteUnitOfWork:
    def __init__(self, conn: sqlite3.Connection, clock: Clock) -> None:
        self._conn = conn
        self._clock = clock
        self._open = True

    def _live(self) -> sqlite3.Connection:
        if not self._open:
            raise StoreError("this unit of work has ended")
        return self._conn

    def close(self) -> None:
        self._open = False

    def snapshot(self) -> Snapshot:
        return _load_snapshot(self._live(), self._clock)

    def record_event(self, event: Event) -> bool:
        cursor = self._live().execute(
            "INSERT INTO events (id, kind, occurred_at, recorded_at, objective_id, goal_id,"
            " attempt_id, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
            (
                event.id,
                event.kind.value,
                codec.encode_time(event.occurred_at),
                codec.encode_time(self._clock.now()),
                event.objective_id,
                event.goal_id,
                None if event.outcome is None else event.outcome.attempt_id,
                codec.dumps(codec.encode_event(event)),
            ),
        )
        return cursor.rowcount == 1

    def outcomes_for(self, attempt_id: AttemptId) -> Sequence[Event]:
        rows = self._live().execute(
            "SELECT body FROM events WHERE attempt_id = ? ORDER BY seq", (attempt_id,)
        )
        return [codec.decode_event(codec.loads(row["body"])) for row in rows]

    def save_objective(self, objective: Objective) -> None:
        with _constraints():
            self._live().execute(
                "INSERT INTO objectives (id, priority, created_at, deadline, body)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET"
                " priority = excluded.priority, created_at = excluded.created_at,"
                " deadline = excluded.deadline, body = excluded.body",
                (
                    objective.id,
                    objective.priority,
                    codec.encode_time(objective.created_at),
                    codec.encode_optional_time(objective.deadline),
                    codec.dumps(codec.encode_objective(objective)),
                ),
            )

    def save_goal(self, goal: Goal) -> None:
        conn = self._live()
        previous = _load_goals(conn, goal.id)
        check_goal_transition(previous[0] if previous else None, goal)
        with _constraints():
            self._write_goal(conn, goal)

    def _write_goal(self, conn: sqlite3.Connection, goal: Goal) -> None:
        conn.execute(
            "INSERT INTO goals (id, objective_id, state, dedup_key, target_outcome,"
            " success_check, required_capability, estimated_cost, unlocks, wake_conditions,"
            " attempts, closure_reason, closure_note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET"
            " state = excluded.state, success_check = excluded.success_check,"
            " required_capability = excluded.required_capability,"
            " estimated_cost = excluded.estimated_cost, unlocks = excluded.unlocks,"
            " wake_conditions = excluded.wake_conditions, attempts = excluded.attempts,"
            " closure_reason = excluded.closure_reason, closure_note = excluded.closure_note",
            (
                goal.id,
                goal.objective_id,
                goal.state.value,
                goal.dedup_key,
                goal.target_outcome,
                goal.success_check,
                goal.required_capability,
                codec.dumps(codec.encode_usage(goal.estimated_cost)),
                codec.dumps(sorted(goal.unlocks)),
                codec.dumps([codec.encode_wake_condition(w) for w in goal.wake_conditions]),
                goal.attempts,
                None if goal.closure_reason is None else goal.closure_reason.value,
                goal.closure_note,
            ),
        )
        for table in (
            "goal_dependencies",
            "evidence",
            "checkpoints",
            "reservations",
            "outstanding_jobs",
        ):
            conn.execute(f"DELETE FROM {table} WHERE goal_id = ?", (goal.id,))
        conn.executemany(
            "INSERT INTO goal_dependencies VALUES (?, ?)",
            [(goal.id, dep) for dep in sorted(goal.dependencies)],
        )
        conn.executemany(
            "INSERT INTO evidence VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    goal.id,
                    position,
                    ev.source,
                    ev.claim,
                    codec.encode_time(ev.observed_at),
                    codec.dumps(list(ev.refs)),
                    codec.dumps(codec.encode_mapping(ev.data)),
                )
                for position, ev in enumerate(goal.evidence)
            ],
        )
        if goal.checkpoint is not None:
            conn.execute(
                "INSERT INTO checkpoints VALUES (?, ?, ?, ?)",
                (
                    goal.id,
                    goal.checkpoint.summary,
                    codec.encode_time(goal.checkpoint.saved_at),
                    codec.dumps(codec.encode_mapping(goal.checkpoint.data)),
                ),
            )
        if goal.allowance is not None:
            conn.execute(
                "INSERT INTO reservations VALUES (?, ?)",
                (goal.id, codec.dumps(codec.encode_usage(goal.allowance.amount))),
            )
        conn.executemany(
            "INSERT INTO outstanding_jobs VALUES (?, ?)",
            [(job, goal.id) for job in sorted(goal.outstanding_jobs)],
        )

    def record_snapshot(self, snapshot: Snapshot) -> SnapshotId:
        conn = self._live()
        body = codec.encode_snapshot(snapshot)
        snapshot_id = codec.snapshot_id(body)
        conn.execute(
            "INSERT INTO snapshots (id, taken_at, body) VALUES (?, ?, ?)"
            " ON CONFLICT (id) DO NOTHING",
            (snapshot_id, codec.encode_time(snapshot.taken_at), codec.dumps(body)),
        )
        return snapshot_id

    def record_decision(self, decision: Decision) -> None:
        conn = self._live()
        if conn.execute("SELECT 1 FROM decisions WHERE id = ?", (decision.id,)).fetchone():
            raise ConflictError(f"decision {decision.id} already recorded")
        if (
            decision.snapshot_id is not None
            and not conn.execute(
                "SELECT 1 FROM snapshots WHERE id = ?", (decision.snapshot_id,)
            ).fetchone()
        ):
            raise StoreError(
                f"decision {decision.id} cites unrecorded snapshot {decision.snapshot_id}"
            )
        with _constraints():
            conn.execute(
                "INSERT INTO decisions (id, trigger_id, action, goal_id, objective_id,"
                " decided_at, rationale, budgets, alternatives, snapshot_id, proposals)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    decision.id,
                    decision.trigger,
                    decision.action.value,
                    decision.goal_id,
                    decision.objective_id,
                    codec.encode_time(decision.decided_at),
                    decision.rationale,
                    codec.dumps(codec.encode_budgets(decision.budgets)),
                    codec.dumps([codec.encode_alternative(a) for a in decision.alternatives]),
                    decision.snapshot_id,
                    codec.dumps([codec.encode_proposal(p) for p in decision.proposals]),
                ),
            )

    def enqueue_dispatch(self, request: DispatchRequest) -> None:
        conn = self._live()
        check_new_dispatch(request, existing=_load_dispatch(conn, request.attempt_id))
        with _constraints():
            conn.execute(
                "INSERT INTO pending_dispatches"
                " (attempt_id, goal_id, decision_id, allowance, requested_at, sent_at)"
                " VALUES (?, ?, ?, ?, ?, NULL)",
                (
                    request.attempt_id,
                    request.goal_id,
                    request.decision_id,
                    codec.dumps(codec.encode_allowance(request.allowance)),
                    codec.encode_time(request.requested_at),
                ),
            )

    def mark_dispatched(self, attempt_id: AttemptId) -> DispatchRequest:
        conn = self._live()
        request = _load_dispatch(conn, attempt_id)
        if request is None:
            raise StoreError(f"no dispatch request {attempt_id}")
        if not request.is_pending:
            return request
        conn.execute(
            "UPDATE pending_dispatches SET sent_at = ? WHERE attempt_id = ?",
            (codec.encode_time(self._clock.now()), attempt_id),
        )
        sent = _load_dispatch(conn, attempt_id)
        assert sent is not None
        return sent

    def enqueue_cancel(self, request: CancelRequest) -> bool:
        conn = self._live()
        if _load_cancel(conn, request.attempt_id) is not None:
            return False
        with _constraints():
            conn.execute(
                "INSERT INTO cancel_requests (attempt_id, goal_id, reason, requested_at, sent_at)"
                " VALUES (?, ?, ?, ?, NULL)",
                (
                    request.attempt_id,
                    request.goal_id,
                    request.reason,
                    codec.encode_time(request.requested_at),
                ),
            )
        return True

    def mark_cancel_sent(self, attempt_id: AttemptId) -> CancelRequest:
        conn = self._live()
        request = _load_cancel(conn, attempt_id)
        if request is None:
            raise StoreError(f"no cancellation for {attempt_id}")
        if not request.is_pending:
            return request
        conn.execute(
            "UPDATE cancel_requests SET sent_at = ? WHERE attempt_id = ?",
            (codec.encode_time(self._clock.now()), attempt_id),
        )
        sent = _load_cancel(conn, attempt_id)
        assert sent is not None
        return sent


# ------------------------------------------------------------------------ store


class SQLiteGoalStore:
    """A GoalStore persisted in one SQLite file (or ``:memory:``)."""

    def __init__(self, path: str | Path = MEMORY, *, clock: Clock | None = None) -> None:
        self._clock: Clock = clock or SystemClock()
        self._conn = connect(path)
        self._in_transaction = False
        migrate(self._conn)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "SQLiteGoalStore":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[SQLiteUnitOfWork]:
        if self._in_transaction:
            raise StoreError("transactions cannot be nested")
        self._in_transaction = True
        self._conn.execute("BEGIN IMMEDIATE")
        uow = SQLiteUnitOfWork(self._conn, self._clock)
        try:
            yield uow
            self._conn.execute("COMMIT")
        except BaseException:
            self._rollback()
            raise
        finally:
            uow.close()
            self._in_transaction = False

    def _rollback(self) -> None:
        try:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
        except sqlite3.ProgrammingError:
            pass  # connection already closed; SQLite discards the transaction itself

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        if self._in_transaction:
            raise StoreError("read through the open unit of work instead")
        self._conn.execute("BEGIN DEFERRED")
        try:
            yield self._conn
        finally:
            self._conn.execute("COMMIT")

    def snapshot(self) -> Snapshot:
        with self._read() as conn:
            return _load_snapshot(conn, self._clock)

    def pending_dispatches(self) -> Sequence[DispatchRequest]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM pending_dispatches WHERE sent_at IS NULL ORDER BY seq"
            )
            return [_decode_dispatch(row) for row in rows]

    def dispatch_request(self, attempt_id: AttemptId) -> DispatchRequest | None:
        with self._read() as conn:
            return _load_dispatch(conn, attempt_id)

    def pending_cancels(self) -> Sequence[CancelRequest]:
        with self._read() as conn:
            rows = conn.execute("SELECT * FROM cancel_requests WHERE sent_at IS NULL ORDER BY seq")
            return [_decode_cancel(row) for row in rows]

    def cancel_request(self, attempt_id: AttemptId) -> CancelRequest | None:
        with self._read() as conn:
            return _load_cancel(conn, attempt_id)

    def has_event(self, event_id: EventId) -> bool:
        with self._read() as conn:
            return (
                conn.execute("SELECT 1 FROM events WHERE id = ?", (event_id,)).fetchone()
                is not None
            )

    def event(self, event_id: EventId) -> Event | None:
        with self._read() as conn:
            row = conn.execute("SELECT body FROM events WHERE id = ?", (event_id,)).fetchone()
        return None if row is None else codec.decode_event(codec.loads(row["body"]))

    def decisions(self) -> Sequence[Decision]:
        with self._read() as conn:
            return [
                _decode_decision(row)
                for row in conn.execute("SELECT * FROM decisions ORDER BY seq")
            ]

    def events_for(self, goal_id: GoalId) -> Sequence[Event]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT body FROM events WHERE goal_id = ? ORDER BY seq", (goal_id,)
            )
            return [codec.decode_event(codec.loads(row["body"])) for row in rows]

    def load_snapshot(self, snapshot_id: SnapshotId) -> Snapshot | None:
        with self._read() as conn:
            row = conn.execute(
                "SELECT taken_at, body FROM snapshots WHERE id = ?", (snapshot_id,)
            ).fetchone()
        if row is None:
            return None
        return codec.decode_snapshot(
            codec.loads(row["body"]), taken_at=codec.decode_time(row["taken_at"])
        )
