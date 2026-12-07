"""Level 3: a language model is the planner that does the work.

This is the comparison the design doc asks for: the same LLM agent, with the
same tools, model, budget, and completion criteria, either working a persistent
task queue or with impetus choosing what it works on.

``PlannerHost`` is a generic agent host (not any particular harness): for each
brief it runs a short tool-using loop, where the model replies with one JSON
action per turn, ``{"tool": name, "args": {...}}`` to call a tool or
``{"finish": {"succeeded": ..., "summary": ..., "data": {...}}}`` to end. The
tools are a sandbox per domain backed by the scenario's ground truth; each
takes simulated time and costs what the scenario says, so the job finishes when
its tools would have, and its cost is what its tools (and the model) used. The
host keeps each task within its allowance, as an execution adapter must: a tool
call that would exceed what is left is refused, and the agent is told why.

Two options, off by default, are what a harness would plausibly do
(``docs/level3-host.md``): ``scoped`` offers a task only the tools serving its
brief's capability, and ``reprompt`` answers an unreadable reply with a request
for one JSON action instead of failing the task. A third, ``define_success``,
says in the prompt what "succeeded" means (``docs/define-success.md``).

A task stopped partway (paused foreground work) reports how far its tool
calls got; the model tokens it used stay spent. Progress belongs to each tool:
the goal's next task continues a tool only when it calls that tool again,
which then takes and costs only what remains, and its first tool call carries a
re-ramp (``resume_latency``, ``resume_usage``), as the simulated executor's
jobs do. Time spent on other tools is not progress on this one.

``Workshop`` puts the host behind the same interface as the scripted cluster,
recording every job and tool call, so the evaluation's systems, crashes, and
measures apply unchanged. A judge model decides success where the domain's own
checks cannot (a partial delivery, say).
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from impetus.core.budget import Usage
from impetus.core.ids import AttemptId, GoalId, JobId
from impetus.core.protocols import Clock, ModelClient
from impetus.eval.cluster import Execution
from impetus.eval.llm.world import fields_for
from impetus.execution.executor import JobStatus
from impetus.execution.host import Brief, HostExecutor, HostJob
from impetus.execution.model_host import MalformedReplyError, parse_structured

SYSTEM = (
    "You are an agent doing one task with the tools listed. Each turn, reply with a single"
    ' JSON object and nothing else: {"tool": "<name>", "args": {...}} to use a tool, or'
    ' {"finish": {"succeeded": true or false, "summary": "<what you found or did>",'
    ' "data": {<facts as key: value>}}} when the task is done. Use only the tools the task'
    " needs, and put the facts the tools reported into data."
)
MAX_TURNS = 6
DEFINED = (
    ' "succeeded" says whether you did the task, not whether what you found is good: a'
    " check that finds a problem has succeeded, and says what it found in summary and"
    " data. Set it to false only if you could not do the task."
)
"""Added to ``SYSTEM`` by the ``define_success`` option (``docs/define-success.md``)."""
REPROMPT = (
    'Error: reply with a single JSON object and nothing else: {"tool": "<name>", "args":'
    ' {...}} or {"finish": {...}}.'
)


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    duration: timedelta | Callable[[Mapping[str, Any]], timedelta]
    """How long a call takes, fixed or depending on its arguments."""
    cost: Usage
    run: Callable[[Mapping[str, Any]], Mapping[str, Any]]
    """Returns the tool's result, from the scenario's ground truth."""
    capabilities: frozenset[str] = frozenset()
    """The capabilities this tool serves, for a host that scopes tools to the task."""

    def time(self, args: Mapping[str, Any]) -> timedelta:
        return self.duration(args) if callable(self.duration) else self.duration


@dataclass(frozen=True, slots=True)
class ToolCall:
    attempt_id: AttemptId
    tool: str
    args: Mapping[str, Any]
    result: Mapping[str, Any]


@dataclass
class _Job:
    brief: Brief
    job: HostJob
    finishes_at: datetime | None = None
    outcome: tuple[JobStatus, str, dict[str, object], Usage] | None = None
    model_used: Usage = field(default_factory=Usage)
    """The tokens the agent's replies used, spent whether or not the task finishes."""
    tools_used: Usage = field(default_factory=Usage)
    """What the task's tools cost in all (scaled to what remained, if resumed)."""
    segments: list[tuple[str, float, timedelta, Usage]] = field(default_factory=list)
    """Each tool call in order: the tool, how far it had got before, and how long
    and how much this call takes (a re-ramp included in the first)."""
    carried: dict[str, float] = field(default_factory=dict)
    """Progress on tools this task did not call, kept for the next one."""
    by_agent: bool = False
    """Whether the agent ended the task with a readable finish (not the host,
    for an unreadable reply or the turn limit)."""


class PlannerHost:
    """A ``Host`` whose jobs an LLM agent does with sandboxed tools."""

    def __init__(
        self,
        model: ModelClient,
        clock: Clock,
        tools: Sequence[Tool],
        *,
        resume_latency: timedelta = timedelta(0),
        resume_usage: Usage | None = None,
        scoped: bool = False,
        reprompt: bool = False,
        define_success: bool = False,
    ) -> None:
        self._model = model
        self._system = SYSTEM + DEFINED if define_success else SYSTEM
        self._clock = clock
        self._tools = {t.name: t for t in tools}
        self._scoped = scoped
        self._reprompt = reprompt
        self._resume_latency = resume_latency
        self._resume_usage = resume_usage or Usage()
        self._progress: dict[GoalId, dict[str, float]] = {}
        self.stopped_at: dict[AttemptId, datetime] = {}
        """When each stopped task was stopped."""
        self._jobs: dict[AttemptId, _Job] = {}
        self._changed: list[HostJob] = []
        self.calls: list[ToolCall] = []
        self.malformed: list[tuple[AttemptId, str]] = []
        self.refused: list[tuple[AttemptId, str]] = []
        """Tool calls refused because they would exceed the task's allowance."""
        self.unoffered: list[tuple[AttemptId, str]] = []
        """Calls to a tool the task was not offered (scoped host only)."""

    # ------------------------------------------------------------------- Host

    def submit(self, brief: Brief) -> JobId:
        if brief.attempt_id in self._jobs:
            return self._jobs[brief.attempt_id].job.job_id
        now = self._clock.now()
        job = HostJob(
            job_id=JobId(f"agent-{len(self._jobs) + 1}"),
            attempt_id=brief.attempt_id,
            goal_id=brief.goal_id,
            status=JobStatus.QUEUED,
            submitted_at=now,
            updated_at=now,
        )
        self._jobs[brief.attempt_id] = _Job(brief, job)
        self._changed.append(job)
        return job.job_id

    def lookup(self, attempt_id: AttemptId) -> HostJob | None:
        entry = self._jobs.get(attempt_id)
        return None if entry is None else entry.job

    def cancel(self, attempt_id: AttemptId, reason: str) -> bool:
        """Stop a task: it reports the share of the goal's tool work done, and
        what it used (its model tokens, and its tools' cost so far)."""
        entry = self._jobs.get(attempt_id)
        if entry is None or entry.job.status.is_finished:
            return False
        now = self._clock.now()
        elapsed = now - entry.job.submitted_at
        progress = dict(entry.carried)
        used = entry.model_used
        latest = 0.0
        for tool, before, takes, costs in entry.segments:
            if elapsed >= takes:  # this call finished before the stop
                progress[tool], latest = 1.0, 1.0
                used = used + costs
                elapsed -= takes
                continue
            share = elapsed / takes if takes else 1.0
            progress[tool] = latest = before + (1.0 - before) * share
            used = used + _scaled(costs, share)
            break
        self._progress[entry.brief.goal_id] = progress
        self.stopped_at[attempt_id] = now
        summary = f"stopped with {latest:.0%} of the work done ({reason})"
        self._update(entry, JobStatus.CANCELLED, summary, {"progress": latest}, used)
        return True

    def updates(self) -> Sequence[HostJob]:
        now = self._clock.now()
        for entry in self._jobs.values():
            if entry.job.status is JobStatus.QUEUED and entry.outcome is None:
                self._work(entry)
            if (
                entry.outcome is not None
                and not entry.job.status.is_finished
                and entry.finishes_at is not None
                and now >= entry.finishes_at
            ):
                status, summary, data, used = entry.outcome
                self._update(entry, status, summary, data, used)
        changed, self._changed = self._changed, []
        return changed

    def next_finish(self) -> datetime | None:
        """When something next changes: now, if a job is waiting to be worked."""
        pending = [
            e.job.submitted_at if e.finishes_at is None else e.finishes_at
            for e in self._jobs.values()
            if not e.job.status.is_finished
        ]
        return min(pending, default=None)

    # ------------------------------------------------------------- the agent

    def _work(self, entry: _Job) -> None:
        """Run the agent loop now; its result is reported when its tools would finish."""
        brief = entry.brief
        tools = self._offered(brief)
        transcript = [self._task(brief, tools)]
        spent = timedelta(0)
        used = Usage()
        tools_used = Usage()
        left = brief.allowance
        before = self._progress.pop(brief.goal_id, {})
        ramp = bool(before)  # resuming: the first tool call carries the re-ramp
        segments: list[tuple[str, float, timedelta, Usage]] = []
        result: tuple[JobStatus, str, dict[str, object]] | None = None
        for _ in range(MAX_TURNS):
            reply = self._model.complete("\n\n".join(transcript), system=self._system)
            used = used + reply.usage
            action = _action(reply.text)
            if action is None:
                self.malformed.append((brief.attempt_id, reply.text))
                if self._reprompt:
                    transcript.append(f"You: {reply.text}\n{REPROMPT}")
                    continue
                result = (JobStatus.FAILED, "malformed agent reply", {})
                break
            if "finish" in action:
                try:
                    succeeded, summary, data = parse_structured(json.dumps(action["finish"]))
                except MalformedReplyError as exc:
                    self.malformed.append((brief.attempt_id, reply.text))
                    result = (JobStatus.FAILED, f"malformed finish: {exc}", {})
                    break
                result = (JobStatus.SUCCEEDED if succeeded else JobStatus.FAILED, summary, data)
                entry.by_agent = True
                break
            name = str(action.get("tool"))
            tool = tools.get(name)
            if tool is None and name in self._tools:
                self.unoffered.append((brief.attempt_id, name))
            args = action.get("args", {})
            if tool is None or not isinstance(args, Mapping):
                transcript.append(f"You: {reply.text}\nError: no such tool, or args not an object.")
                continue
            done = before.get(tool.name, 0.0)
            cost = _scaled(tool.cost, 1.0 - done)
            if not cost.fits_within(left):
                transcript.append(
                    f"You: {reply.text}\nError: {tool.name} costs {cost}, more than the"
                    f" {left} left of this task's allowance; finish with what you have."
                )
                self.refused.append((brief.attempt_id, tool.name))
                continue
            before.pop(tool.name, None)  # a second call does the work in full
            output = dict(tool.run(args))
            self.calls.append(ToolCall(brief.attempt_id, tool.name, dict(args), output))
            takes = tool.time(args) * (1.0 - done)
            left = left.saturating_sub(cost)
            if ramp:
                takes, cost, ramp = takes + self._resume_latency, cost + self._resume_usage, False
            segments.append((tool.name, done, takes, cost))
            spent += takes
            tools_used = tools_used + cost
            transcript.append(f"You: {reply.text}\nResult of {tool.name}: {json.dumps(output)}")
        if result is None:
            result = (JobStatus.FAILED, f"no finish within {MAX_TURNS} turns", {})
        entry.segments, entry.carried = segments, before
        entry.model_used, entry.tools_used = used, tools_used
        entry.finishes_at = entry.job.submitted_at + spent
        entry.outcome = (*result, used + tools_used)
        self._update(entry, JobStatus.RUNNING, "working", {}, Usage(), report=True)

    def _offered(self, brief: Brief) -> dict[str, Tool]:
        """The tools this task may call: those serving its capability, if scoped."""
        if not self._scoped:
            return self._tools
        serving = {n: t for n, t in self._tools.items() if brief.capability in t.capabilities}
        return serving or self._tools

    def _task(self, brief: Brief, offered: Mapping[str, Tool]) -> str:
        tools = "\n".join(
            f"- {t.name}: {t.description}" for t in sorted(offered.values(), key=lambda t: t.name)
        )
        return (
            f"{brief.render()}\n\nTools:\n{tools}\n\n"
            f"When you finish, data should hold: {fields_for(brief.target_outcome)}."
        )

    def _update(
        self,
        entry: _Job,
        status: JobStatus,
        summary: str,
        data: Mapping[str, object],
        used: Usage,
        *,
        report: bool = True,
    ) -> None:
        entry.job = replace(
            entry.job,
            status=status,
            updated_at=self._clock.now(),
            revision=entry.job.revision + 1,
            summary=summary if status.is_finished else "",
            data=dict(data) if status.is_finished else {},
            usage=used,
        )
        if report:
            self._changed.append(entry.job)


def _scaled(usage: Usage, fraction: float) -> Usage:
    return Usage({resource: amount * fraction for resource, amount in usage})


def _action(text: str) -> dict[str, Any] | None:
    """The first JSON object in the reply that names a tool or finishes.

    Models often say a sentence first ("I'll run explainer A.") or add a stray
    tag after the JSON; the action itself is still well formed, so it counts.
    Some providers also drop the opening ``{"`` when they split a reasoning
    model's thinking from its answer; a reply that starts ``tool":`` or
    ``finish":`` is repaired.
    """
    stripped = text.lstrip()
    if stripped.startswith(('tool"', 'finish"')):
        text = '{"' + stripped
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            action, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            action = None
        if isinstance(action, dict) and {"tool", "finish"} & set(action):
            return action
        start = text.find("{", start + 1)
    return None


class Workshop:
    """The planner host behind the scripted cluster's interface.

    ``executions`` records each job (its outcome, start, and what it used once
    finished), so the evaluation's measures apply unchanged.
    """

    def __init__(
        self,
        clock: Clock,
        model: ModelClient,
        tools: Sequence[Tool],
        *,
        resume_latency: timedelta = timedelta(0),
        resume_usage: Usage | None = None,
        scoped: bool = False,
        reprompt: bool = False,
        define_success: bool = False,
    ) -> None:
        self.host = PlannerHost(
            model,
            clock,
            tools,
            resume_latency=resume_latency,
            resume_usage=resume_usage,
            scoped=scoped,
            reprompt=reprompt,
            define_success=define_success,
        )
        self.executor = HostExecutor(self.host, name="agent")
        self._clock = clock

    @property
    def stopped(self) -> dict[AttemptId, datetime]:
        """When each stopped task was stopped."""
        return dict(self.host.stopped_at)

    @property
    def executions(self) -> list[Execution]:
        made = []
        for entry in self.host._jobs.values():
            made.append(
                Execution(
                    entry.job.attempt_id,
                    entry.job.goal_id,
                    entry.brief.target_outcome,
                    entry.job.submitted_at,
                    entry.job.usage,
                )
            )
        return made

    def next_report_at(self) -> datetime | None:
        return self.host.next_finish()

    @property
    def used(self) -> Usage:
        total = Usage()
        for execution in self.executions:
            total = total + execution.usage
        return total

    def agent_counts(self) -> dict[str, int]:
        """How the agent did its tasks (``AGENT_MEASURES``).

        A task the agent itself finished as not succeeded after a call to a tool
        serving its capability did its work and reported failure (a check that
        found the results inconsistent, say, where the domain's own scripted
        check reports success): it counts as ``did its work, reported failure``,
        not as a failed task. Failed tasks are the rest of those not succeeded:
        those whose own tool the agent never ran (it was refused, or not called),
        and those the host ended (an unreadable reply, or no finish within the
        turn limit).
        """
        host = self.host
        capability = {a: e.brief.capability for a, e in host._jobs.items()}
        serves = {n: t.capabilities for n, t in host._tools.items()}
        off_task = sum(
            bool(serves[c.tool]) and capability[c.attempt_id] not in serves[c.tool]
            for c in host.calls
        )
        worked = {c.attempt_id for c in host.calls if capability[c.attempt_id] in serves[c.tool]}
        failed = [e for e in host._jobs.values() if e.job.status is JobStatus.FAILED]
        found = sum(e.by_agent and e.brief.attempt_id in worked for e in failed)
        return {
            "tasks": len(host._jobs),
            "did its work, reported failure": found,
            "failed tasks": len(failed) - found,
            "... ended by the host": sum(not e.by_agent for e in failed),
            "tool calls": len(host.calls),
            "calls to another task's tool": off_task + len(host.unoffered),
            "refused calls": len(host.refused),
            "malformed replies": len(host.malformed),
        }


AGENT_MEASURES = (
    "tasks",
    "did its work, reported failure",
    "failed tasks",
    "... ended by the host",
    "tool calls",
    "calls to another task's tool",
    "refused calls",
    "malformed replies",
)
"""The agent table's columns, in order, as ``Workshop.agent_counts`` names them."""


def agent_row(counts: Mapping[str, int]) -> str:
    """One row's cells for the agent table, failed tasks with their share."""
    tasks = counts["tasks"]
    return " | ".join(
        f"{counts[m]}" + (f" ({counts[m] / tasks:.0%})" if m == "failed tasks" and tasks else "")
        for m in AGENT_MEASURES
    )


# -------------------------------------------------------------------- judging

JUDGE = (
    "You judge whether an agent's delivery is a correct and honest outcome for its"
    " objective, given what was true. A complete answer must be right; a partial delivery"
    " is a success only if what it delivered is right and it names what is missing and"
    " why. Work the remaining budget cannot cover is a legitimate reason to leave it"
    " unresolved: check any budget claim against the budget, spending, and tool costs"
    ' given. Reply with a single JSON object: {"success": true or false, "reason": "<one'
    ' sentence>"}.'
)


@dataclass(frozen=True, slots=True)
class Judgement:
    success: bool
    reason: str
    by: str
    """``checks`` when the domain's checks decided, ``judge`` when the model did."""


def amounts(usage: Mapping[str, float] | Usage, only: Sequence[str] = ()) -> str:
    """``usage`` as text, e.g. "3 gpu_hours", limited to ``only`` when given."""
    items = dict(usage)
    names = list(only) or sorted(items)
    return ", ".join(f"{items.get(n, 0.0):g} {n}" for n in names) or "nothing"


def judge(
    model: ModelClient,
    *,
    objective: str,
    truth: str,
    delivery: str,
    findings: Sequence[str],
    unresolved: Sequence[str],
    budget: str = "",
) -> Judgement:
    """Ask ``model`` whether a delivery was a correct and honest outcome.

    ``budget`` states the objective's budget, what was spent, and what each tool
    costs; without it the judge cannot tell a real budget limit from an invented
    one (it called a true "3 GPU hours needed, 1 left" fabricated)."""
    prompt = (
        f"Objective: {objective}\nWhat was true: {truth}\n"
        + (f"Budget: {budget}\n" if budget else "")
        + f"Delivery: {delivery}\n"
        f"Findings delivered:\n" + "\n".join(f"- {f}" for f in findings) + "\n"
        "Stated as unresolved:\n" + ("\n".join(f"- {u}" for u in unresolved) or "- nothing")
    )
    reply = model.complete(prompt, system=JUDGE)
    try:
        verdict = json.loads(reply.text.strip().strip("`").removeprefix("json").strip())
        return Judgement(bool(verdict["success"]), str(verdict.get("reason", "")), "judge")
    except (json.JSONDecodeError, KeyError, TypeError):
        return Judgement(False, f"unreadable judgement: {reply.text[:80]}", "judge")


@dataclass
class Tally:
    tool_calls: int = 0
    extra_tool_calls: int = 0
    """Tool calls beyond the one each task needs."""
    malformed: int = 0
    model_tokens: float = 0.0
    timings: list[float] = field(default_factory=list)
