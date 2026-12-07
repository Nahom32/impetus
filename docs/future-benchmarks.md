# Future benchmarks

Public benchmarks that impetus could be evaluated on, beyond the scenarios
built for this project. Checked on 2026-12-07 from each benchmark's own
repository; nothing from them has been run yet. Before any of them is used,
the test is pre-registered like the others in `docs/`.

## What a benchmark has to test

Impetus decides which goal an agent works on; the host decides how. Its
claims (`Agent_Motivation_System_Design.md`, the paper's research questions)
show up only where there is something to decide:

- **competing work**: more than one objective, or new work arriving while
  the agent is busy;
- **waiting**: jobs or replies that take time, so the agent can do other work
  meanwhile and must resume at the right event;
- **budgets**: work that may not fit, so stopping with an honest partial
  result matters;
- **failures and restarts**, where duplicate work is possible.

The evaluation so far shows that without these, impetus changes nothing: on
the main evaluation's single-objective scenarios its ranking and switching
made no difference to time or validity (`docs/concurrent-baselines.md`). A
benchmark that lacks all four can still show that impetus does no harm, but
not that it helps.

## Summary

| Benchmark | What it tests | Size | Fit for impetus | Main blocker | Use |
|---|---|---|---|---|---|
| [Gaia2 (ARE)](#gaia2-on-meta-agents-research-environments-are) | Assistant tasks across simulated apps, with events while the agent works | 800 scenarios; Gaia2-mini 160 | **Good** for interruption, waiting, and deadlines (adaptability and time splits) | Integration in ARE's event loop; timing tied to model latency unless fixed | **First**: main external benchmark |
| [τ²-bench](#τ²-bench) | Customer-service conversations under a policy, with a simulated user | 50 tasks × 3 domains × 6 languages | **Weak**: one conversation, instant tools | Released runs need OpenAI models for the user and judges | Later: a no-harm check |
| [MLE-bench](#mle-bench) | ML engineering on Kaggle competitions under compute and time limits | 75 competitions; Lite 22 | **Partial**: long jobs and budgets, one objective each | 12 to 24 GPU hours per run; leaderboard closed | Possible: a budget-stopping test on a few competitions |
| [TheAgentCompany](#theagentcompany) | Workplace tasks in a simulated company (web, code, chat with coworkers) | 175 tasks | **Partial**: long tasks with waiting on coworkers, one task each | Self-hosted servers (Docker, 30+ GB); built around OpenHands | Possible, after Gaia2 |
| [RE-Bench](#re-bench) | AI research engineering against human experts | not checked | Partial | **Deprecated** by METR | No |

## Gaia2 on Meta Agents Research Environments (ARE)

- **Source**: `facebookresearch/meta-agents-research-environments` (MIT;
  last commit `a9fd2ed`, 2026-09-30). Paper: Froger et al., *ARE: Scaling Up
  Agent Environments and Evaluations*, arXiv:2509.17158. Dataset on Hugging
  Face (`meta-agents-research-environments/gaia2`).
- **What it is**: a platform of simulated "universes" (apps such as email,
  messaging, calendar, contacts, and files) in which scenarios unfold
  over time. Events change the world while the agent works (a reply arrives,
  a meeting moves), and a notification system passes some of them to the
  agent. Gaia2 is its benchmark.
- **Size and splits**: 800 validation scenarios, 160 for each of five
  capabilities, plus two augmentations run on Gaia2-mini (160 scenarios):
  - *execution*: several state-changing operations in the right order;
  - *search*: gathering and combining information from several sources;
  - *adaptability*: reacting to changes in the environment and to the
    consequences of the agent's own actions ("if she suggests another time,
    reschedule");
  - *time*: acting at the right moment ("if after 3 minutes there is no
    response, order a default cab");
  - *ambiguity*: recognising impossible or contradictory requests and asking;
  - *agent-to-agent* and *noise* (augmentations).
  Sequential Gaia2 chains the scenarios of each universe, each starting from
  the state the previous one left.
- **Scoring**: each scenario has oracle actions (the write actions a correct
  solution makes, as a dependency graph). A verifier matches the agent's write
  actions to them with scripted checks and, for free-text arguments, a judge
  model (Llama 3.3 70B by default, recommended for reproducible results).
- **How an agent plugs in**: implement `RunnableARESimulationAgent.run_scenario
  (scenario, notification_system)`, which owns the whole agent loop, or
  configure the provided ReAct `BaseAgent`. The default loop pulls pending
  notifications into the agent's context at the start of every step
  (`are_simulation_main.py`); that is where impetus would sit, turning
  notifications into its events and the apps' tools into its host. Models are
  reached through LiteLLM.
- **What it would test**: the adaptability and time splits are the closest
  public match to the first milestone: interrupting for a better reason when
  something changes, resuming at the right event, and acting by a deadline.
- **Blockers and caveats**:
  - Simulated time follows the wall clock, and by default the model's
    generation time counts as time passing (`--simulated_generation_time_mode
    measured`). Results would then depend on API latency, and recorded
    replies would not replay with the same timing; the `fixed` mode avoids
    this.
  - Llama 3.3 70B as judge may not be available from our providers; another
    judge makes scores incomparable with the leaderboard.
  - Each scenario still has one user task: competing objectives are not part
    of it.
  - No cost figures are published; scenarios are described as "10+ steps and
    several minutes". A smoke test should measure tokens per scenario first.
  - The newer container-based `gaia2-cli` stack runs specific harnesses
    (OpenClaw images) and is heavier to set up than the Python package.
- **Proposed use**: the main external benchmark. Compare ARE's default agent
  with the same agent under impetus, same model, `fixed` generation time, on
  the adaptability and time scenarios of Gaia2-mini, after a pre-registered
  five-scenario smoke test.

## τ²-bench

- **Source**: `sierra-research/tau2-bench` (MIT; checked at `65e418b`,
  2026-12-04, release 2.0). Paper: arXiv:2506.07982. Live leaderboard at
  taubench.com.
- **What it is**: customer-service agents that follow a domain policy, use the
  domain's tools, and talk with a simulated user (itself a language model),
  turn by turn (text) or in full-duplex voice.
- **Size**: the released text benchmark `text-v1` has 50 frozen tasks in each
  of airline, retail, and telecom, in six languages (900 conversations per
  trial; 150 in English). Further domains: `banking_knowledge` (retrieval)
  and `intake` (capturing entities on a call, 200+ tasks). `tau2 run-pass3`
  reports pass^3, the share of tasks passed in all of three trials.
- **Scoring**: the final database state and the agent's actions against the
  task's expected outcome, plus a model judge for what the agent communicated
  and for natural-language assertions.
- **How an agent plugs in**: subclass `HalfDuplexAgent` and implement
  `get_init_state` and `generate_next_message(message, state)`; the
  constructor receives the tools and the policy. Models are reached through
  LiteLLM, so MiniMax (an OpenAI-compatible endpoint) and Gemini can be the
  agent.
- **What it would test**: overhead only. Each task is one conversation with
  tools that answer at once, with no competing work, waiting, budget, or
  restart, so impetus would hand the agent one goal and change nothing. The
  design asks for straightforward tasks that expose overhead, and a familiar
  public benchmark is a credible place to show it.
- **Blockers and caveats**:
  - Released benchmark runs use OpenAI models for the user simulator
    (`gpt-5.5`) and both judges (`gpt-5.5`, `gpt-5.4-mini`), so they need an
    OpenAI key. A custom run (`--benchmark none`, `--user-llm`,
    `--communicate-judge`) can use other models but is not comparable with the
    leaderboard. 2.0 scores are not comparable with 1.x.
  - No cost figures are published (a TODO in its documentation).
  - Pass rates vary between runs, so showing "no change" needs several trials
    per model.
- **Proposed use**: a no-harm check, after Gaia2, if an OpenAI key is
  available or a non-leaderboard run is acceptable.

## MLE-bench

- **Source**: `openai/mle-bench` (licence marked "Other"). Paper: *MLE-Bench:
  Evaluating Machine Learning Agents on Machine Learning Engineering*,
  arXiv:2410.07095.
- **What it is**: 75 Kaggle competitions; the agent builds a submission, which
  is graded against the competition's leaderboard (medals). The Low complexity
  split ("Lite") has 22 competitions and 158 GB of data, against 3.3 TB for the
  full set.
- **Run conditions**: leaderboard runs give the agent 12 to 24 hours on a
  machine with a 24 GB A10 GPU per competition. The leaderboard stopped taking
  new submissions on 2026-04-24 while its process is revised.
- **What it would test**: long-running jobs (training runs) and a compute and
  time budget, close to the research domain's "stop within budget". Each
  competition is still one objective.
- **Blockers**: GPU hours per run make even the Lite split expensive; it tests
  ML skill as much as goal selection.
- **Proposed use**: possibly a small budget-stopping test on a few Lite
  competitions with a declared, reduced compute budget; not a full run.

## TheAgentCompany

- **Source**: `TheAgentCompany/TheAgentCompany` (MIT). Paper:
  arXiv:2412.14161. Leaderboard at the-agent-company.com.
- **What it is**: 175 tasks in a simulated software company: browsing
  internal sites, writing and running code, and talking with simulated
  coworkers. Coding and conversational tasks.
- **How an agent plugs in**: the baselines run on OpenHands; other agents can
  be run against the task images manually. The company's servers (Docker,
  30+ GB of disk) are self-hosted.
- **What it would test**: long tasks where the agent waits on coworkers'
  replies; one task per run.
- **Blockers**: infrastructure to host the servers; integration outside
  OpenHands is manual.
- **Proposed use**: a later candidate if Gaia2 shows impetus helps with
  waiting and interruption, to test it on longer work.

## RE-Bench

- **Source**: `METR/RE-Bench`. Deprecated by METR: no longer maintained, and
  METR asks that its tasks be kept out of training data.
- **Proposed use**: none.

## Not yet checked

Other benchmarks may fit, for example any that give an agent several tasks at
once or hand it new requests while it works. None is listed here until its
repository has been read.
