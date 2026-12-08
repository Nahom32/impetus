# Impetus

**A motivation system for software agents.** Impetus decides *which goal* a
tool-using agent should start, continue, suspend, or close. The agent's own
planner (a language model, a harness, a script) decides *how* to achieve it.

Agents that keep their to-do list inside a model's context window lose track
when tasks run long, when jobs run alongside each other, when new information
contradicts old, when budgets bind, or when the process crashes. Impetus takes
that bookkeeping out of the context window and makes it explicit and durable:

- **Objectives** are what the user asked for, each with a principal, a deadline
  and a budget.
- **Motives** (small plugins) propose goals that would advance an objective,
  from events: a user request, an observation, a finished job, a timer.
- **The arbiter** admits, ranks and selects work by explicit rules (priority,
  threat to a deadline, slack, what each step unlocks), decides when to switch
  and when to stop, and records why.
- **The commitment manager** reserves budget and dispatches each attempt exactly
  once, through a transactional outbox that survives restarts.
- **The goal store** (SQLite) keeps every goal, attempt, decision and the
  snapshot each decision was made from, so any decision can be explained and
  replayed later.

Impetus is harness-agnostic: an agent harness plugs in through a small `Host`
interface or over HTTP, and nothing harness-specific is built in.

## What it has been shown to do

All results are in simulation or replayed from recorded model replies, with the
planner, tools, budgets and checks held constant, and only the decision layer
changed. Each links to its generated report.

| Comparison | Result | Report |
|---|---|---|
| Main suite, against a persistent task queue (8 scenarios, simulation) | Valid deliveries: **8 of 8** against 4 of 8; no budget overruns or duplicated jobs after a crash, against 4 and 4 | [`evaluation.md`](docs/evaluation.md) |
| Same suite, against a concurrent queue and FIFO | Concurrency closes the *time* gap but not the *validity* gap: 8 of 8 against 4 and 5 of 8 | [`concurrent-baselines-results.md`](docs/concurrent-baselines-results.md) |
| A language model doing the work (Level 3, 18 runs per model, MiniMax M3 and Gemini 3.8 Flash) | **16 and 18 of 18** succeeded with impetus, against 9 of 18 with the queue; on a host that scopes tools to the task and defines success, **17 and 18** against 11 and 9 | [`llm-evaluation.md`](docs/llm-evaluation.md), [`llm-evaluation-scoped-defined.md`](docs/llm-evaluation-scoped-defined.md) |
| Goal selection on one shared executor (held-out ops workflow) | Valid in **5 of 5**, against 4 for a preemptive deadline scheduler and 1 for FIFO, at the lowest cost per valid run | [`goal-selection-results.md`](docs/goal-selection-results.md) |
| Across 23 held-out scenarios in five domains | The default switching rule was valid in all 23; two stricter rules each missed deadlines on workflows they weren't designed on | [`milestone1-domains-results.md`](docs/milestone1-domains-results.md) |
| MetaMo's five motivation principles | All five hold over 31 scenarios and 564 decisions | [`principles-results.md`](docs/principles-results.md) |
| A graded (MetaMo/OpenPsi-style) form of the selection rules, pre-registered | **Did not win**: about 80% fewer unwarranted switches, but more missed deadlines; the discrete rules stay | [`graded-selection-findings.md`](docs/graded-selection-findings.md) |

The full account, with methods and limitations, is the paper:
[`docs/report/impetus-report.pdf`](docs/report/impetus-report.pdf).

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --group dev
uv run impetus eval --output /tmp/evaluation.md   # the main comparison, in under a second
```

`impetus eval` runs the main suite in simulation, impetus against a persistent
task queue, with no model calls and no API keys, and writes the report that
[`docs/evaluation.md`](docs/evaluation.md) is generated from:

```
| System | Valid deliveries | Unnecessary tool calls | Duplicates after restart | Runs over budget |
|---|---|---|---|---|
| impetus | 8 of 8 | 0 | 0 | 0 |
| task queue | 4 of 8 | 8 | 4 | 4 |
```

Every other report in `docs/` is regenerated the same way; the commands are in
the paper's reproducibility appendix. Runs with language models replay from the
recorded replies in `eval/cassettes/`, so they need no keys either.

### Explaining a decision

Every decision is stored with the snapshot it was made from.
`impetus trace` reads them back:

```sh
uv run impetus trace --db impetus.db decisions          # every decision, oldest first
uv run impetus trace --db impetus.db decision <id>      # one decision in full
uv run impetus trace --db impetus.db goal <goal-id>     # a goal's history
```

```
Decision dec_48ec…: dispatch goal_9065…
  at 2030-01-01 09:00 UTC, after event evt_c2a6…
  made from snapshot snap_fd58…

Why: start 'run explainer C': the highest-ranked admitted work

Considered:
  [chosen]       dk_23e0…
                 if delayed: takes 1 h, 4 h to the deadline
  [ranked lower] dk_27b0…
                 ranked lower: tied with 'run explainer C'; ordered by name

Budgets when decided:
  obj_compare
    gpu_hours: 0 spent, 0 reserved of 10 (10 left)
```

## Running an agent

An agent is a TOML configuration: its store, its objectives with budgets, a
domain pack (or skills and motives of its own), and an executor.

```toml
[agent]
store = "impetus.db"
simulated_time = 2030-01-01T09:00:00Z   # optional: a simulated clock, for trying things out

[[objectives]]
id = "obj_compare"
outcome = "compare three temporal graph explainers"
principal = "alice"
deadline = 2030-01-01T13:00:00Z
budget = { gpu_hours = 10, minutes = 600 }

[domain]
pack = "impetus.domains.research"
options = { explainers = ["A", "B", "C"], attribute = "eval_split" }

[executor]
kind = "simulated"          # or "model", or "factory" for your own harness
latency_minutes = 30
```

Inputs are JSON lines: user requests, observations, cancellations and timers.

```json
{"type": "user_request", "principal": "alice", "text": "compare explainers A, B and C", "objective_id": "obj_compare", "message_id": "m1"}
```

```sh
uv run impetus run --config agent.toml --inputs inputs.jsonl --until-idle
uv run impetus serve --config agent.toml --port 8765    # or take inputs and job updates over HTTP
uv run impetus reconcile --config agent.toml            # after a crash: reconcile with the executor
```

Without `simulated_time` the agent runs on the wall clock, so a simulated
executor really waits `latency_minutes` per job. The generic simulated executor
doesn't produce the results a domain pack's completion checks look for; to see
work actually delivered, use `impetus eval`, whose scenarios script them.
Unknown configuration keys are refused, so a typo fails loudly;
[`runtime/config.py`](src/impetus/runtime/config.py) documents every setting.

## Connecting a harness

Adapters for agent harnesses, executors, model providers, embedders and domain
packs live in their own packages and import only from `impetus.plugin`, which
is versioned on its own (`API_VERSION`, currently 1.0).

The simplest way in is the `Host` interface: impetus sends a `Brief` (the goal,
how to tell it is done, which capability to use, the spending limit, what is
already known, and where interrupted work left off), and the host reports back.

```python
from impetus.plugin import AttemptId, Brief, HostExecutor, HostJob, JobId

class MyHarnessHost:
    def submit(self, brief: Brief) -> JobId: ...                  # start a job, return promptly
    def lookup(self, attempt_id: AttemptId) -> HostJob | None: ... # must survive restarts
    def updates(self) -> list[HostJob]: ...                       # jobs that changed
    def cancel(self, attempt_id: AttemptId, reason: str) -> bool: ...  # optional
```

`impetus.testing.host_contract.HostContract` checks a host against what impetus
relies on (one job per attempt, lookups that survive restarts, stable updates,
idempotent cancels). A harness that pushes instead of being polled can use
`impetus serve`. [`docs/plugins.md`](docs/plugins.md) covers every plugin kind,
entry points and the HTTP endpoints.

## Domain packs

A domain pack contributes skills, motives and completion checks for a kind of
work. Five ship with impetus, used by the evaluation:

| Pack | Work |
|---|---|
| `impetus.domains.research` | Compare explainers under a fixed compute budget |
| `impetus.domains.support` | Resolve a customer's ticket within a budget of credits |
| `impetus.domains.ops` | An on-call engineer balancing a feature and incidents |
| `impetus.domains.editorial` | An analyst writing pieces for clients, to deadlines |
| `impetus.domains.casework` | A paralegal handling filings, motions and letters |

## Repository layout

```
src/impetus/
  core/           records, lifecycle, budgets, protocols (imports nothing else)
  events/         event adapter and sources (user requests, observations, callbacks)
  motives/        motive plugins, including built-in ones
  capabilities/   capability registry
  arbiter/        admission, ranking, switching and stopping rules
  commitment/     reservations and transactional dispatch
  execution/      executors and the Host interface
  store/          the goal store (SQLite and in-memory)
  trace/          decision trace and replay
  runtime/        composition root, CLI, configuration, HTTP server
  domains/        domain packs
  eval/           evaluation harnesses, scenarios, policies and reports
  plugin.py       the public plugin surface
  testing/        contract tests for plugin authors
tests/            unit/ mirrors src/impetus; integration/ for cross-module tests
eval/cassettes/   recorded model replies, so LLM runs replay offline
integrations/     adapters to external harnesses (Gaia2/ARE, in progress)
docs/             design notes, pre-registrations, results, and the paper
```

Module boundaries are enforced by [import-linter](https://import-linter.readthedocs.io/)
contracts in `pyproject.toml`: the core imports nothing else, modules never
import each other, only `runtime` wires them together, nothing depends on a
domain pack or on the evaluation, and domain packs are independent of each
other.

## Development

```sh
uv sync --group dev          # create .venv and install dev tools
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
uv run mypy                  # type-check (strict)
uv run lint-imports          # enforce module boundaries
```

Model providers are optional extras: `anthropic`, `minimax` (MiniMax's own
API), `gemini`, and `openai` for any OpenAI-compatible endpoint, including
ASI:Cloud, which the evaluation uses for MiniMax M3 (`uv sync --extra openai`).
`plots` draws the paper's figures. Recording new model replies needs API keys
in `.env`; replaying them needs none.

## Documentation

- **Design**: [`Agent_Motivation_System_Design.md`](Agent_Motivation_System_Design.md),
  and a glossary of modules: [`docs/glossary.md`](docs/glossary.md).
- **Writing plugins**: [`docs/plugins.md`](docs/plugins.md).
- **Evaluation method**: [`docs/evaluation-method.md`](docs/evaluation-method.md).
- **Experiments**: each has a pre-registration committed before its run and a
  generated results report, for example
  [`goal-selection-experiment.md`](docs/goal-selection-experiment.md) with
  [`goal-selection-results.md`](docs/goal-selection-results.md), and
  [`graded-selection.md`](docs/graded-selection.md) with
  [`graded-selection-findings.md`](docs/graded-selection-findings.md).
- **External benchmarks**: [`docs/future-benchmarks.md`](docs/future-benchmarks.md);
  Gaia2 compatibility and the spike on its agent loop in
  [`docs/gaia2-compatibility.md`](docs/gaia2-compatibility.md) and
  [`docs/gaia2-spike.md`](docs/gaia2-spike.md).
- **The paper**: [`docs/report/impetus-report.pdf`](docs/report/impetus-report.pdf).

## Status

Version 0.1.0, a research system. Next is an external test on Meta's Gaia2
benchmark: an adapter that puts impetus in charge of what ARE's agent works on,
pre-registered before it runs, on the adaptability and time scenarios where
waiting on events and changing course matter most.
