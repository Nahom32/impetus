# Gaia2: spike on ARE's agent loop

Before writing the Gaia2 adapter, a short spike to learn the facts its design
depends on: how ARE's agent receives events mid-task, whether its loop can be
stopped and resumed, whether ARE's LiteLLM reaches the pilot's models, and what
a run costs. It follows the install in
[`gaia2-compatibility.md`](gaia2-compatibility.md) and was made on 2026-12-08
in `integrations/gaia2/.venv` (ARE 1.2.0, Python 3.13).

No adapter code was written. The spike ran ARE's own tutorial scenarios, and
the follow-up ran scenarios from the execution and ambiguity splits, never from
the adaptability or time splits, so nothing was explored on the scenarios the
pilot will be judged on.

## Findings

1. **The `demo` split has no tasks.** Its 3 records are universes for ARE's
   interactive demo: populated apps (email, chats, calendar, cabs, shopping,
   files, contacts) with no user task and no events. It can't show how events
   reach an agent. Two of the three loaded before Hugging Face rate-limited
   this IP again (`429`); the message asks for an account and `HF_TOKEN`.
2. **ARE ships its own example scenarios.** Seven come inside the installed
   package and need no network: `scenario_tutorial`,
   `scenario_events_tutorial`, `scenario_apps_tutorial`,
   `scenario_find_image_file`, `scenario_validation_tutorial`,
   `scenario_mcp_demo` and `scenario_hf_demo_mcp`. The spike used these.
3. **A scenario is a dependency graph of timed events.** *ENV* events change
   the world (an email arrives, a chat message); the user gives a task through
   `AgentUserInterface.send_message_to_agent`; *CONDITION* events fire when
   something becomes true; *AGENT* events are the reference actions ARE's
   verifier checks the agent against. Times are in simulated seconds, relative
   to the events they depend on.
4. **Oracle mode works.** `are-run -s scenario_tutorial -o` replays the
   reference actions and passes ARE's validator in 1.4 seconds, with no model.
5. **Both of the pilot's models are reachable** through ARE's LiteLLM, with no
   change to ARE (the key is passed only to that process):
   - MiniMax M3: `-mp local -m openai/minimax/minimax-m3 --endpoint
     https://inference.asicloud.cudos.org/v1`, with the ASI:Cloud key as
     `OPENAI_API_KEY`;
   - Gemini 3.8 Flash: `-mp local -m gemini/gemini-3.8-flash`, with
     `GEMINI_API_KEY`.
6. **Waiting decided the result.** `scenario_tutorial` asks: *"can you take care
   of transferring the pdf Greg **will send** me to John?"* The PDF arrives by
   email 10 simulated seconds after the request; the reference action is to
   forward that email. One run per model, ARE's default agent,
   `--simulated_generation_time_mode fixed`:

| Model | Model calls | Wall time | Waited for the email? | ARE's verdict |
|---|---|---|---|---|
| MiniMax M3 | 22 | 93 s | No: searched at once, found the email only because simulated time had moved on during its own model calls, then tried to resend the attachment as a chat message | **Failed** |
| Gemini 3.8 Flash | 18 | 132 s | Yes: checked contacts and the inbox, called `SystemApp__wait_for_notification`, then forwarded the email | **Passed** |

   One run each, so this is an illustration, not a comparison of the models.

## How ARE's agent works

Read from ARE's source (`are/simulation/agents/default_agent/`):

- **One step at a time.** Each step is one model call that produces a thought
  and one action (a tool call), which is then executed (`base_agent.step`).
- **Events arrive between steps.** A pre-step hook,
  `pull_messages_from_notification_system`, runs before every step: it takes
  new user messages and environment notifications from ARE's queue and appends
  them to the agent's log, so they appear in the next prompt. The agent never
  sees an event in the middle of a step.
- **Hooks before and after every step.** The agent takes lists of
  `conditional_pre_steps` and `conditional_post_steps`, each a condition and a
  function that runs with the agent; ARE's notification pull is one of them.
- **Stopping is cooperative.** `stop()` sets a flag checked before and after
  each step, so the agent stops cleanly between steps, never inside a model
  call.
- **Memory is the log.** Each step rebuilds its prompt from the agent's logs, so
  a stopped agent keeps everything it knew; `run(task, reset=False)` continues
  from there.
- **Waiting is a tool.** When the agent calls
  `SystemApp__wait_for_notification`, its state becomes `PAUSED`; the outer loop
  checks the queue once a second and resumes the agent (`reset=False`) when
  something arrives. Ending its turn
  (`AgentUserInterface__send_message_to_user`) sets it to `TERMINATED`.
- **Simulated time pauses while the model thinks.** The environment is paused
  around each model call and resumed with an offset set by
  `--simulated_generation_time_mode` (`measured`, `fixed` or `random`).

## What it means for the adapter

- **The bridge can be thin.** The earlier estimate allowed for driving ARE's
  agent step by step from outside, which could have doubled the execution
  bridge. That isn't needed: impetus can sit in a pre-step hook, after ARE's
  notification pull, see the new events, and decide whether the agent keeps
  going, switches to other work, or waits. Stopping between steps and resuming
  with `reset=False` are already there.
- **Switching happens at step boundaries**, never inside a model call. A unit of
  work for impetus is a turn or part of one, not a single step.
- **Waiting is where impetus could help.** The model that waited for the event
  passed; the one that didn't failed. impetus waits on specific events by
  design, so it could make waiting reliable whichever model is underneath.
  That is a concrete hypothesis for the pilot's pre-registration, to be tested
  on Gaia2's adaptability and time splits, not here.

## Follow-up: the open questions

Answered later on 2026-12-08, after `HF_TOKEN` was added to `.env`. Still only
on splits the pilot won't use (execution, and one ambiguity scenario; see
below).

- **Notifications.** ARE's scenario runner always uses
  `VerboseNotificationSystem()` at its default level, MEDIUM, which notifies
  only some environment changes: for email, `create_and_add_email`,
  `send_email_to_user_only` and `reply_to_email_from_user`. The tutorial
  delivers Greg's email with `send_email_to_user`, which MEDIUM doesn't cover,
  so no notification reached the agent. Whether the adaptability and time
  scenarios' events use notified methods decides what impetus is told; a
  mechanical count of their method names can go into the pilot's
  pre-registration, without reading the scenarios.
- **Turns.** When ARE loads a Gaia2 scenario for the benchmark, it computes the
  number of turns from the scenario's event graph (the end-of-turn points among
  the reference actions). The one-turn stop above was `are-run`'s fallback for
  scenarios that don't define one.
- **Gaia2 data.** With `HF_TOKEN`, the execution split (162 MB) downloaded in
  20 seconds. Its 160 scenarios each have one user task and 6 to 42 reference
  actions (median 9), and **no mid-task environment events**, so it can't show
  waiting.
- **Tokens.** ARE's step logs have `prompt_tokens` and `completion_tokens`
  fields, but for the `local` provider used here **every value is zero**: ARE's
  LiteLLM engine doesn't pass the usage back. Tokens have to be counted by
  wrapping LiteLLM (a success callback in the same process). On
  `scenario_tutorial` that gave MiniMax 28 calls, about 288,000 tokens (281,000
  prompt, 7,000 completion) and 148 s, and a pass this time (it failed in the
  spike). Nearly all of it is prompt, since every step resends the history.

### MiniMax M3 was withdrawn mid-afternoon

**ASI:Cloud stopped serving `minimax/minimax-m3` at 13:56:48 (EAT) on
2026-12-08.** Every request since returns `400 Bad Request: Model not found`;
its model list now offers only `minimax/minimax-m3.1-flash` from MiniMax.
Gemini 3.8 Flash still answers. This affects two runs below:

- **The three-run ambiguity job is confounded.** All its model calls succeeded
  until 13:56:47 (125 of them) and all failed after (114), and its three runs
  ended at 13:57. The agent was already looping by then, but the runs ended
  because the model disappeared, so their verdicts are not a clean measurement.
- **The measured run measured nothing.** It started at 14:00, after the
  withdrawal: all 84 of the agent's calls failed, the run ended in 37 seconds,
  and no tokens were counted (the callback counts only successful calls).

The paper's MiniMax results are unaffected: they replay from recorded replies.
New live runs, including the pilot, need a model that is still served.

### Tokens for one Gaia2 scenario

Measured after the withdrawal, on the execution split's first scenario
(`scenario_universe_25_vetd7u`), one run per model with ARE's default agent,
each model also serving as its own judge. Tokens were counted by wrapping
`litellm.completion` before ARE imports it, reading each response's usage; no
call failed. The task: find zip codes in a range of violent-crime rates, save
the matching properties (or unsave ones already saved), then email the two
cheapest to relatives.

| | MiniMax M3.1 Flash | Gemini 3.8 Flash |
|---|---|---|
| Model calls (agent and judge) | 54 | 33 |
| Tokens | **2.01 million** (1.98 M prompt, 28 k completion) | **1.11 million** (1.105 M prompt, 4 k completion) |
| Wall time | 278 s | 220 s |
| ARE's verdict | Failed: saved and removed one apartment more than the reference | Failed: one of the two required emails did not match the reference |

- **About 33,000 to 37,000 prompt tokens per call.** A Gaia2 universe's tools
  and data are large, and every step resends them with the history, so one run
  of one scenario costs about 1 to 2 million tokens, almost all prompt.
- **Sizing the pilot.** For example, 20 scenarios, 2 systems (ARE's agent with
  and without impetus) and 3 runs each come to roughly 120 to 240 million
  tokens per model. The pre-registration has to fix the numbers within a
  budget.
- One run per model: an illustration, not a comparison of the models.

### Loading scenarios: from local files

ARE's Hugging Face loader streams the dataset from Hugging Face's CDN on every
run, ignoring a copy already downloaded. Twice it stalled: once for 3 minutes,
then on repeated `Read timed out` errors until the loader gave up after 9
minutes. Written to a local folder (`<folder>/<config>/<split>/<scenario>.json`,
one record's `data` from the split's Parquet file), the scenario loads in 25 ms
with `are-benchmark run -d <folder> --config execution --split validation`, and
an oracle run passes it. **The pilot should download each split once and run
from local files**, which also avoids Hugging Face's rate limit.

### ARE's runners, and which one the pilot can use

- **`are-benchmark gaia2-run` can't be used for the pilot.** It is ARE's
  leaderboard-submission runner. It ignores `--hf-config` and `--num_runs`
  (neither is passed on in ARE 1.2.0), runs configurations in a fixed order
  (ambiguity, adaptability, execution, search, time, then Agent2Agent and
  noise phases), always 3 runs per scenario, and stops when `--limit` is
  reached. Asked for one execution scenario, it ran one **ambiguity** scenario
  three times, then stopped; nothing from the adaptability or time splits was
  loaded.
- **`are-benchmark run` honours its options**: the config, `--limit`,
  `--num_runs` and `--executor_type`. With `--executor_type thread` the runs
  stay in one process, so a LiteLLM callback sees every call.
- **The judge.** ARE's Gaia2 runners judge some checks with a model, by default
  Llama 3.3 70B through Hugging Face's inference service. Here MiniMax was the
  judge (`--judge_model`, `--judge_provider local`, `--judge_endpoint`), so no
  other service was involved. The pilot's pre-registration has to name its
  judge.

### The ambiguity scenario, three runs

`gaia2-run` ran `scenario_universe_23_iy0pbp` (ambiguity) three times in
parallel with MiniMax as agent and judge:

| | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Agent model calls (successful and failed) | 51 | 31 | 43 |
| ARE's verdict | Failed* | Failed* | Failed* |

\* Confounded: the model was withdrawn at 13:56:48 and the runs ended a minute
later, after their calls began failing.

- About 22 minutes per run (1,305 s on average); the whole job took 28 minutes.
- Each failed ARE's action check: the task needed 5 emails sent, and the agent
  had sent 0 to 2 and added a calendar event it wasn't asked for. Before the
  withdrawal, repeated "multiple actions in output" format errors were already
  making it loop.
- Tokens weren't recorded: ARE's traces hold zeros, and these runs were in
  separate processes, out of the callback's reach.

## Notified methods on the pilot's splits

Counted with `integrations/gaia2/tools/count_notified.py`, which reads only each
event's structure (its type, app class and method), never arguments or task
text. An environment event reaches the agent as a notification if its method is
listed for its app's class at level MEDIUM, which ARE's runner uses.

| | Adaptability | Time |
|---|---|---|
| Scenarios | 160 | 160 |
| With mid-task environment events | 160 | 137 |
| Environment events | 380 | 490 |
| Notified at MEDIUM | **370 (97%)** | **355 (72%)** |
| Silent | 10 | 135 |
| Scenarios with only silent events | 3 | **29** |
| Scenarios with no environment events | 0 | 23 |
| Follow-up messages from the user | 0 | 0 |

- **Notified methods:** in both splits, new messages
  (`MessagingAppV2.create_and_add_message`), email replies and new emails
  (`EmailClientV2.reply_to_email_from_user`, `create_and_add_email`,
  `send_email_to_user_only`), calendar events added or removed by attendees,
  and cancelled orders and rides.
- **Silent methods:** in time, mostly changes to what the apps offer
  (`Shopping.add_item_to_product` 44, `RentAFlat.add_new_apartment` 37,
  `Shopping.update_item` 16, `RentAFlat.update_apartment` 8,
  `Shopping.add_product` 8, `CityApp.update_crime_rate` 8, and others); in
  adaptability, ride-status and item updates (10 in all).
- **What it means for the pilot.** In adaptability, impetus would be told of
  nearly every change, so its role is deciding when to wait, resume or switch on
  notifications. In time, 29 scenarios change the world only silently and 23 not
  at all: the agent has to check or act at the right moment with nothing to
  prompt it, which is where impetus's timers and deadlines come in, not
  notifications. The pre-registration should treat the two splits separately.

## Still open

1. **A sandbox quirk.** Both models hit an ARE file-path error when downloading
   the tutorial email's attachment into the sandbox file system (`music.pdf`:
   "No such file or directory"). It didn't decide either result, but the pilot
   should know about it.
2. **The pilot's runner**: `are-benchmark run -d` on local files per split, or
   a small runner of our own, with token counting built in.
3. **The pilot's models.** MiniMax M3 can no longer be run live, so the pilot
   has to name the models it uses, and say how they relate to the paper's.

## Reproducing

From the repository root, with `integrations/gaia2/.venv` built as in
[`gaia2-compatibility.md`](gaia2-compatibility.md):

```bash
V=integrations/gaia2/.venv/bin
$V/are-run --list-scenarios
$V/are-run -s scenario_tutorial -o --output_dir out-oracle -e
# MiniMax (ASI:Cloud key as OPENAI_API_KEY)
OPENAI_API_KEY=... $V/are-run -s scenario_tutorial -a default -mp local \
    -m openai/minimax/minimax-m3 \
    --endpoint https://inference.asicloud.cudos.org/v1 \
    --simulated_generation_time_mode fixed --output_dir out-minimax -e
# Gemini
GEMINI_API_KEY=... $V/are-run -s scenario_tutorial -a default -mp local \
    -m gemini/gemini-3.8-flash \
    --simulated_generation_time_mode fixed --output_dir out-gemini -e
```

Runs with a model are not deterministic; the table above records one run each.
