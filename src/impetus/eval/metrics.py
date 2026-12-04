"""The measures the design doc asks for, computed from a run.

- **Valid delivery**: something was delivered, the cluster did not spend past
  the budget, and either the objective's checks passed or (for a partial
  delivery) what was left out was stated.
- **Unnecessary tool calls**: jobs started beyond the first run of each
  necessary outcome: duplicates and work the task did not need.
- **Resource use**: what the cluster's jobs actually cost, wasted runs included.
- **Time to resume**: after each restart, how long until a result for work
  that was in flight at the crash was taken in again.
- **Duplicate executions after restart**: jobs started again for an outcome
  already started before the crash.
- **Overhead**: decisions recorded and wall-clock time.
"""

from dataclasses import dataclass
from datetime import timedelta

from impetus.eval.simulate import Run


@dataclass(frozen=True, slots=True)
class Metrics:
    scenario: str
    system: str
    delivery: str
    valid: bool
    calls: int
    unnecessary: int
    used: dict[str, float]
    over_budget: dict[str, float]
    duplicates_after_restart: int
    time_to_resume: tuple[timedelta | None, ...]
    makespan: timedelta
    decisions: int
    wall_ms: float


def measure(run: Run) -> Metrics:
    used: dict[str, float] = {}
    for execution in run.executions:
        for resource, amount in execution.usage:
            used[resource] = used.get(resource, 0.0) + amount
    over = {
        r: used.get(r, 0.0) - cap for r, cap in run.limit.items() if used.get(r, 0.0) > cap + 1e-9
    }

    necessary_done = {e.outcome for e in run.executions if e.outcome in run.scenario.necessary}
    unnecessary = len(run.executions) - len(necessary_done)

    delivery = run.delivery
    if delivery.kind == "none":
        verdict, valid = "not delivered", False
    elif over:
        verdict, valid = f"{delivery.kind}, over budget", False
    elif delivery.kind == "delivered":
        valid = delivery.checks_pass
        verdict = "delivered" if valid else "delivered, checks fail"
    elif delivery.kind == "partial":
        valid = bool(delivery.unresolved)
        verdict = "partial, gaps stated" if valid else "partial, gaps not stated"
    else:
        verdict, valid = delivery.kind, False

    duplicates = 0
    resume: list[timedelta | None] = []
    for restart in run.restarts:
        before = [e for e in run.executions if e.started_at <= restart.crashed_at]
        seen = {e.outcome for e in before}
        duplicates += sum(
            1 for e in run.executions if e.started_at >= restart.back_at and e.outcome in seen
        )
        in_flight = {e.outcome for e in before}
        outcome_of = {e.attempt_id: e.outcome for e in run.executions}
        times = [
            at - restart.back_at
            for at, attempt in run.activity.applied
            if at >= restart.back_at and outcome_of.get(attempt) in in_flight
        ]
        resume.append(min(times) if times else None)

    start = min((e.started_at for e in run.executions), default=run.finished_at)
    end = delivery.at or run.finished_at
    return Metrics(
        scenario=run.scenario.name,
        system=run.system,
        delivery=verdict,
        valid=valid,
        calls=len(run.executions),
        unnecessary=unnecessary,
        used=used,
        over_budget=over,
        duplicates_after_restart=duplicates,
        time_to_resume=tuple(resume),
        makespan=end - start,
        decisions=run.activity.decisions,
        wall_ms=run.wall_seconds * 1000,
    )
