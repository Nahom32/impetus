# Glossary

What each part of impetus does. The design is in
[`Agent_Motivation_System_Design.md`](../Agent_Motivation_System_Design.md);
this page maps it onto the code in `src/impetus/`.

## Terms

| Term | Meaning |
|---|---|
| Objective | Work a user or policy authorized: its scope, desired outcome, priority, budget, and optional deadline |
| Proposal | A motive's suggestion of a goal under an objective, with evidence, a success check, the capability it needs, and an estimated cost |
| Goal | An adopted proposal, moving through the lifecycle (Candidate, Ready, Active, Suspended, Blocked, Satisfied, Closed) |
| Dedup key | The objective and normalized outcome of a proposal or goal; proposals with the same key merge into one |
| Allowance | The part of an objective's budget reserved for one goal |
| Attempt | One dispatch of a goal to the executor, with a deterministic ID so it survives restarts |
| Foreground work | A skill that holds the agent's attention while it runs; switching away pauses it. Other skills are external jobs that run alongside |
| Checkpoint | What a suspended or paused goal saved, to resume from |
| Wake condition | What brings a blocked or suspended goal back to Ready: a job finishing, another goal changing state, a time, or an event |
| Decision | What the arbiter chose (dispatch, continue, wait, deliver, deliver partially), with every alternative and the reason for each |
| Slack | How long work can wait before its objective's deadline is threatened |
| Selection | The replaceable part of the arbiter: ranking, switching, and stopping |
| Domain pack | One kind of work's skills, motives, and completion checks, loaded by configuration |
| Host | The agent framework that does the work of a dispatched goal; impetus decides which goal, the host decides how |

## `core`: shared contracts

Records, protocols, and value types every module uses. It imports nothing else
from impetus.

| Module | What it does |
|---|---|
| `records.py` | The records: objectives, proposals, goals, events, outcomes, decisions, dispatch requests, capabilities, and interpretations. All immutable |
| `lifecycle.py` | Goal states, closure reasons, and the legal transitions between states |
| `protocols.py` | The interfaces between modules (`Motive.propose`, `PlannerAdapter.dispatch`, `GoalStore`, `ModelClient`, and the rest) |
| `budget.py` | `Usage` (named resource amounts), `Budget` (limit, spent, reserved), and `Allowance` |
| `snapshot.py` | The consistent, read-only view of objectives and goals a decision is made from |
| `ids.py` | Typed, prefixed IDs; attempt IDs and dedup keys are deterministic |
| `clock.py` | The system clock and a manual clock for simulations and tests |

## `events`: event adapter

Turns raw inputs into typed events and applies each one exactly once.

| Module | What it does |
|---|---|
| `adapter.py` | Normalizes raw inputs into events stamped with provenance and a stable ID |
| `identity.py` | Derives an event's ID from its source, so a message delivered twice is recognized |
| `dedup.py` | The apply-once guard |
| `apply.py` | Applies an event to the store: records evidence, settles actual usage against allowances, and wakes goals |
| `wake.py` | Whether an event satisfies a wake condition, and moving a woken goal back to Ready |
| `sources/` | One module per input kind: user requests, observations, executor callbacks, timers, cancellations, and interpretations |

## `store`: goal store

Persists objectives, goals, events, decisions, and pending dispatch requests.

| Module | What it does |
|---|---|
| `base.py` | Write rules every store enforces: legal transitions, references, unique goals, and new dispatches |
| `memory.py` | An in-memory store for tests and simulations |
| `codec.py` | Encoding records to and from JSON for storage |
| `sqlite/store.py` | The SQLite store; each unit of work is one immediate transaction |
| `sqlite/connection.py` | Opens connections with the settings the store relies on |
| `sqlite/migrator.py`, `sqlite/migrations/` | Forward-only schema migrations, checksummed so a shipped migration cannot change |

## `motives`: motive plugins

Reasons to act, emitted as proposals. A motive sees only the event and a
frozen snapshot, so it can propose but never change state.

| Module | What it does |
|---|---|
| `registry.py` | Motives by name, which event kinds each wants, and the proposal round that asks them |
| `merge.py` | Merges proposals with the same dedup key, keeping all their evidence |
| `matching.py` | Merges proposals that say the same thing in different words, by embedding similarity |
| `builtin/resolve_blocker.py` | Proposes unblocking a goal whose attempt failed or that an observation says is blocked |
| `builtin/evidence_check.py` | Proposes a check when results disagree on an attribute that matters to the deliverable (in research, the evaluation split) |
| `builtin/suggestions.py` | Turns goals a language model suggested while interpreting text into ordinary proposals |
| `interpret/rules.py` | Pattern rules for inputs with a known format |
| `interpret/similarity.py` | Matches text to labelled examples by embedding similarity |
| `interpret/model.py` | Asks a language model to interpret free text, and checks its reply strictly |
| `interpret/layered.py` | Tries interpreters from cheapest to most expensive, stopping when one is sure |
| `interpret/text.py` | Helpers: the text an event carries, and cosine similarity |

## `capabilities`: capability registry

What the agent can do, and whether it may do it now.

| Module | What it does |
|---|---|
| `skill.py` | A skill: a function the planner can call or an instruction workflow it follows, with permissions, preconditions, a cost estimate, and whether it is foreground work |
| `registry.py` | The registry of skills, and which an objective has been granted |
| `feasibility.py` | Checks every requirement of a capability and reports all that fail |
| `planner.py` | Describes skills to a host planner, as JSON or as instructions for its prompt |

## `arbiter`: arbiter

Decides what to do next, and why.

| Module | What it does |
|---|---|
| `candidates.py` | Gathers the work to choose between: open goals and fresh proposals |
| `admission.py` | Whether a candidate may run: its objective is in force, its capability permitted and ready, its prerequisites met, and its budget sufficient after what running jobs may still need |
| `urgency.py` | Whether delaying work threatens its objective's deadline, and the consequence, in words |
| `ranking.py` | Orders admitted work: priority, then deadline threat and slack, then deliverables unlocked, then cost |
| `switching.py` | Whether the best challenger should interrupt the active goal: by ranking tier, with optional strict switching and switch margin |
| `selection.py` | Bundles ranking, switching, and stopping into a `Selection`, the part another policy can replace |
| `policy.py` | The rule-based arbiter: composes the above into one decision per trigger |

## `commitment`: commitment manager

Carries out decisions durably.

| Module | What it does |
|---|---|
| `manager.py` | Applies a decision: goal transitions, reservations, and dispatch requests, written in the same transaction as the decision |
| `reservations.py` | Reserves a goal's allowance when it becomes active, keeps it while its jobs run, and releases what is left |
| `wake.py` | Suspending, pausing, and blocking a goal: its checkpoint and what should wake it |
| `stopping.py` | The stopping rule (deliver, wait, or deliver partially), satisfying and failing goals, expiry, and cancellation |
| `session.py` | Shared bookkeeping for one unit of work |

## `execution`: execution adapter

Talks to whatever does the work.

| Module | What it does |
|---|---|
| `executor.py` | What the core needs from an executor: accept attempts, report on them, and answer for the jobs it holds |
| `dispatcher.py` | Sends pending dispatch requests and reconciles after a restart, so no attempt runs twice |
| `host.py` | Puts an agent framework (a host) behind the executor interface, as briefs and jobs |
| `model_host.py` | A host backed by one language-model call per brief, refused if it would exceed the allowance |
| `simulated.py` | An executor whose jobs run on simulated time, with optional failures, jitter, reordering, and redelivery |

## `trace`: decision trace

| Module | What it does |
|---|---|
| `record.py` | Records the snapshot behind each decision and every objective's budget, committed with the decision |
| `render.py` | Renders a decision as text: what was decided, every alternative and why, and what delay would cost |
| `history.py` | A goal's history, from the events and decisions that touched it |

## `runtime`: composition root

The only package that wires the others together.

| Module | What it does |
|---|---|
| `build.py` | Builds an agent from its configuration: store, skills, motives, arbiter, commitment manager, and executor |
| `config.py` | Reads and checks the TOML configuration |
| `domain.py` | Loads a domain pack by module, attribute, or entry point |
| `loop.py` | The agent's main loop: apply each event once and, if it is worth reconsidering, carry out cancellations, bring goals up to date, ask motives, decide, and commit in one transaction |
| `reconsider.py` | Which events are worth deliberating on |
| `schedule.py` | Timers: deadline warnings, deadlines, threatened objectives, and timed wake-ups |
| `execution.py` | Connects the dispatcher and executor reports to the event pipeline |
| `interpretation.py` | Runs interpreters after an event is committed and records what they find, reused on replay |
| `semantic.py` | Assembles interpreters, the outcome matcher, and the suggestions motive from configuration |
| `providers.py` | Model and embedding clients for the supported providers |
| `inputs.py` | Reads inputs as JSON lines |
| `runner.py` | Runs a built agent: reconciles at startup, feeds inputs, and waits until no work is in flight |
| `server.py` | `impetus serve`: an HTTP server for harnesses that push events and job updates |
| `cli.py` | The `impetus` command: `run`, `serve`, `reconcile`, `trace`, and `eval` |

## `domains`: domain packs

Each pack has `skills.py` (what the agent can do), `motives.py` (why it acts),
`checks.py` (when work and objectives are done), and `settings.py` (costs and
names). Nothing in the core imports a pack.

| Pack | Agent |
|---|---|
| `research` | Compares explainers under a compute budget: the design's worked example |
| `support` | Resolves a customer ticket within a budget of credits: the second domain |
| `ops` | An on-call engineer balancing a feature and incidents; held-out workflow for the goal-selection experiment |
| `editorial` | An analyst writing pieces for clients; held-out workflow for the strict-switching confirmation |
| `casework` | A paralegal handling filings, motions, and letters; held-out workflow for the lookahead test |

## Plugin surface and testing

| Module | What it does |
|---|---|
| `plugin.py` | Everything an external adapter or pack may import, under a versioned API (`docs/plugins.md`) |
| `version.py` | The plugin surface's version |
| `testing/host_contract.py` | A test suite host adapters run against their own implementation |

## `eval`: evaluation

Not part of the agent; nothing else imports it.

| Module | What it does |
|---|---|
| `scenario.py`, `scenarios.py` | Scenarios: configuration, scripted inputs and job results, and what a valid delivery is |
| `cluster.py` | A scripted executor for scenarios |
| `simulate.py` | Runs a scenario under a policy on simulated time |
| `policies.py` | The policies compared: impetus, strict switching, lookahead, FIFO, and a deadline scheduler |
| `systems.py` | The interface every system under evaluation shares: take inputs, tick, crash and restart, report deliveries |
| `baseline.py` | The baseline: the same planner driven by a persistent first-in-first-out task queue |
| `metrics.py` | The measures: valid deliveries, tool calls, duplicates, resources, time to resume |
| `goal_selection.py`, `held_out.py`, `fresh.py`, `third.py` | The goal-selection experiment and its held-out workflows |
| `milestone.py` | Interruption and resumption in the research and support domains (R1 to S4) |
| `report.py`, `plots.py` | Reports and figures |
| `llm/` | The LLM-based evaluation: recorded model replies (`cassette.py`), interpretation (Level 1), the model as world (Level 2), the model as planner on an agent host (Level 3, `planner.py`, `planner_runs.py`), and reports |
