"""The measures the design doc asks for, computed from a run.

- **Valid delivery**: something was delivered, the cluster did not spend past
  the budget, and either the objective's checks passed or (for a partial
  delivery) what was left out was stated. With several objectives, each is
  judged against its own budget on the jobs run for its goals, and the run is
  valid only if every objective is.
- **Unnecessary tool calls**: jobs started beyond the first run of each
  necessary outcome: duplicates and work the task did not need.
- **Resource use**: what the cluster's jobs actually cost, wasted runs included.
- **Time to resume**: after each restart, how long until a result for work
  that was in flight at the crash was taken in again.
- **Duplicate executions after restart**: jobs started again for an outcome
  already started before the crash.
- **Overhead**: decisions recorded and wall-clock time.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from impetus.eval.cluster import Execution
from impetus.eval.simulate import Run
from impetus.eval.systems import Delivery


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
    objectives: dict[str, tuple[str, bool]] = field(default_factory=dict)
    """Each objective's verdict and validity, for a run with several."""


def _used(executions: Sequence[Execution]) -> dict[str, float]:
    used: dict[str, float] = {}
    for execution in executions:
        for resource, amount in execution.usage:
            used[resource] = used.get(resource, 0.0) + amount
    return used


def _over(used: Mapping[str, float], limit: Mapping[str, float]) -> dict[str, float]:
    return {r: used.get(r, 0.0) - cap for r, cap in limit.items() if used.get(r, 0.0) > cap + 1e-9}


def _verdict(delivery: Delivery, over: Mapping[str, float]) -> tuple[str, bool]:
    if delivery.kind == "none":
        return "not delivered", False
    if over:
        return f"{delivery.kind}, over budget", False
    if delivery.kind == "delivered":
        valid = delivery.checks_pass
        return ("delivered" if valid else "delivered, checks fail"), valid
    if delivery.kind == "partial":
        valid = bool(delivery.unresolved)
        return ("partial, gaps stated" if valid else "partial, gaps not stated"), valid
    return delivery.kind, False


def measure(run: Run) -> Metrics:
    used = _used(run.executions)
    over = _over(used, run.limit)

    necessary_done = {e.outcome for e in run.executions if e.outcome in run.scenario.necessary}
    unnecessary = len(run.executions) - len(necessary_done)

    delivery = run.delivery
    verdict, valid = _verdict(delivery, over)
    objectives: dict[str, tuple[str, bool]] = {}
    end = delivery.at or run.finished_at
    if len(run.deliveries) > 1:
        over = {}
        for objective, delivered in run.deliveries.items():
            mine = [e for e in run.executions if run.owners.get(e.goal_id) == objective]
            exceeded = _over(_used(mine), run.limits.get(objective, {}))
            over |= {f"{objective} {r}": amount for r, amount in exceeded.items()}
            objectives[str(objective)] = _verdict(delivered, exceeded)
        verdict = "; ".join(f"{o}: {v}" for o, (v, _) in objectives.items())
        valid = all(ok for _, ok in objectives.values())
        finished = [d.at for d in run.deliveries.values() if d.at is not None]
        end = max(finished) if len(finished) == len(run.deliveries) else run.finished_at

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
        objectives=objectives,
    )
