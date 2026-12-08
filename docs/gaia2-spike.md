# Gaia2: spike on ARE's agent loop

Before writing the Gaia2 adapter, a short spike to learn the facts its design
depends on: how ARE's agent receives events mid-task, whether its loop can be
stopped and resumed, whether ARE's LiteLLM reaches the pilot's models, and what
a run costs. It follows the install in
[`gaia2-compatibility.md`](gaia2-compatibility.md) and was made on 2026-12-08
in `integrations/gaia2/.venv` (ARE 1.2.0, Python 3.13).

No adapter code was written. The spike ran only ARE's own tutorial scenarios,
never Gaia2's evaluation splits, so nothing was explored on the scenarios the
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

## Still open

1. **Tokens per run.** ARE's exported trace leaves out the agent's logs, so the
   spike counted model calls but not tokens. ARE records them on each step's
   log (`prompt_tokens`, `completion_tokens`); reading them needs a small
   in-process run. The pilot's pre-registration needs these numbers.
2. **Notifications.** No environment notification reached the MiniMax agent's
   log; Gemini learned of the email only by waiting. How `are-run` configures
   ARE's notification system decides what impetus would be told, and needs
   checking.
3. **Turns.** `are-run` ends a scenario after one turn by default ("Max
   iterations reached - Stopping Agent: 1"). The pilot has to set how many
   turns it allows.
4. **A real Gaia2 task scenario** still needs a Hugging Face token (`HF_TOKEN`
   in `.env`), or the splits downloaded once and loaded from local files.
5. **A sandbox quirk.** Both models hit an ARE file-path error when downloading
   the email's attachment into the sandbox file system (`music.pdf`: "No such
   file or directory"). It didn't decide either result, but the pilot should
   know about it.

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
