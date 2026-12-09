# Gaia2: compatibility check (Part 3, step zero)

Can impetus and Meta's Agents Research Environments (ARE), which runs Gaia2,
work together on impetus's Python (3.13)? This is the check
[`future-benchmarks.md`](future-benchmarks.md) asks for before any pilot. It
was made on 2026-12-08 in two rounds. First on paper, from ARE's published
metadata, its lock file and its source, plus impetus on a bare interpreter,
while PyPI served about 20 KB/s. Then, once the network allowed, by
installing ARE on 3.13 and running its own tests
([The install](#the-install-confirmed-on-313)). What is still open is listed
at the end.

## Verdict

**Compatible on Python 3.13, confirmed by an install, with two conditions.**
Python 3.12 is not needed.

1. **Install ARE from its lock, not by plain resolution.** ARE pins every
   direct dependency exactly, but not their dependencies. Plain `pip install`
   on 3.13 backtracked for over seven minutes without finishing, through
   `pydantic-settings` versions that no longer fit ARE's pinned `pydantic`.
   ARE's own CI installs from `uv.lock` (`uv lock --locked`), and that lock
   has a working set; `integrations/gaia2/constraints.txt` holds it for pip.
2. **Keep impetus's model extras out of ARE's environment** (or pin
   `google-genai<2.9`). impetus's core needs no third-party packages, and in a
   Gaia2 run the agent reaches its model through ARE's own LiteLLM, so the
   extras aren't needed there.

**Recommendation: no new repository.** The adapter can be a separate package
in this repository with its own environment and lock, depending on ARE and on
impetus's core, while `src/impetus` keeps no dependencies and never imports ARE.
The import contracts can enforce that.

## What was checked

| Question | Finding |
|---|---|
| Which ARE? | PyPI `meta-agents-research-environments` 1.2.0 (2025-11-11), MIT. GitHub `main` is still at version 1.2.0 (`a9fd2ed`, 2026-09-30); later work went into the container-based `gaia2-cli`, not the Python package. |
| Python it declares and tests | `requires-python >=3.10`; CI runs on **3.12 only**. impetus accepts `>=3.12`, so 3.12 is common ground. |
| Its dependencies | 22 direct dependencies, each pinned exactly (`pydantic==2.10.6`, `litellm==1.71.1`, `numpy==2.2.6`, `pandas==2.2.3`, `mcp[cli]==1.11.0`, `polars-lts-cpu==1.33.1`, ...). |
| Does plain resolution work on 3.13? | **No, not in practice.** ARE alone: pip backtracked on `pydantic-settings` (pulled in, unpinned, by `mcp[cli]`) and was stopped after seven and a half minutes, nothing installed. The stall is unpinned transitive dependencies drifting since November 2025, not Python 3.13. |
| Does ARE's lock work on 3.13? | **Yes** (confirmed by the install below). The lock has one resolution for Python ≥ 3.12, including `pydantic-settings` 2.12.0 alongside `pydantic` 2.10.6. Every compiled package in it ships a wheel usable on 3.13 (`pydantic-core` 2.27.2, `numpy`, `pandas`, `polars-lts-cpu`, `rapidfuzz`, `pillow`, `tokenizers`, `tiktoken`). |
| Does ARE's code use stdlib modules 3.13 removed? | **No.** A search of its Python source for all 19 modules removed in 3.13 (`imghdr`, `cgi`, `audioop`, `telnetlib`, `uu`, ...) found none; the 33 hits for `uu` were all `uuid`. |
| Does impetus need anything in ARE's environment? | **Nothing.** impetus's core declares no dependencies, and provider SDKs are imported only when used. On a fresh Python 3.13 with no third-party packages, impetus ran stress scenario 0 end to end. |
| Can impetus's extras share ARE's environment? | `openai`: yes (the lock has 2.7.2; impetus asks `>=1.0`). `anthropic` 2.18.0: yes (`pydantic>=1.10`). `google-genai`: only below 2.9. From 2.9.0 (2026-06-19) it needs `pydantic>=2.12.5`, against ARE's `==2.10.6`; 2.8.x and earlier need `>=2.9`. impetus's own environment has 3.7.0. |
| Dataset size | On Hugging Face, `meta-agents-research-environments/gaia2` is 974 MB: about 162 MB per split, including `mini` (Gaia2-mini) and the `time` and `adaptability` splits, and a 0.6 MB `demo` split. |

## Where the adapter lives

- **A separate package in this repository** (for example
  `integrations/gaia2/`), with its own `pyproject.toml`: it depends on
  `meta-agents-research-environments==1.2.0` and on impetus, and is installed
  with ARE's lock as constraints.
- **`src/impetus` stays dependency-free.** An import contract forbids
  `impetus.*` from importing `are.*`, as the existing contracts keep the core
  free of the evaluation.
- **Its environment is `integrations/gaia2/.venv`**, ignored by git, rebuilt
  from `integrations/gaia2/constraints.txt`.
- **Models go through ARE.** ARE's agent calls its model through LiteLLM
  1.71.1. impetus decides what to work on, and its rule-based arbiter needs no
  model. Only the `--llm` levels of impetus's own evaluation use the extras, and
  those keep running in impetus's own environment.
- **Python:** 3.13, the same as impetus; the install below confirms it.

## The install, confirmed on 3.13

Made later on 2026-12-08, when PyPI served about 260 KB/s.

- **The environment.** `integrations/gaia2/.venv`, on Python 3.13.15. ARE 1.2.0
  installed against `integrations/gaia2/constraints.txt` (every version in
  ARE's `uv.lock` for Python ≥ 3.12, 143 packages) in 13 minutes. Every
  package came out at the lock's version (`pydantic` 2.10.6,
  `pydantic-settings` 2.12.0, `litellm` 1.71.1, `numpy` 2.2.6, `mcp` 1.11.0),
  `pip check` reports no broken requirements, and it takes 560 MB.
- **It loads.** All 98 of ARE's modules import, leaving out only its GUI and
  test modules (the GUI extra is not installed). `are-benchmark` (with its
  `gaia2-run` command) and `are-run` start.
- **Gaia2 loads.** The `demo` split loads from Hugging Face: 3 scenarios in 10
  seconds.
- **ARE's own tests.** Run from the installed package with pytest 8.3.4 (ARE's
  pin), leaving out the two GUI-server test modules, which need the GUI extra,
  and the Hugging Face Gaia2-mini test (see the first point below):
  **1,124 passed, 75 failed.** None of the 75 traces to Python 3.13:

| Failures | Cause | Checked by |
|---|---|---|
| 64 scenario tests | Each test loads the `demo` scenarios from Hugging Face. Forced offline, they got none; online, Hugging Face rate-limited the anonymous requests (`429 Too Many Requests`). | Their five files (70 tests) rerun loading the scenarios once per test session (a test-only plugin; ARE unchanged): 59 pass. The other 11 fetch scenarios one by one and still hit the limit. |
| 3 file-system tests | They need sample files that ARE leaves out of its published package (`are/simulation/datasets` is excluded from the wheel). | Only in a source checkout. |
| 4 MCP tests | They need a running MCP server. | Not run here. |
| 1 registry test | It skips every folder whose path contains `/.`, and the environment lives in `.venv`. | Read from the test; it would pass outside a hidden folder. |
| 1 agent-builder test | LiteLLM's first import emits a Pydantic deprecation warning, raised as an error only when that import happens inside the test. | LiteLLM imports and runs normally. |
| 2 others | Leftovers from earlier network tests in the full run. | Both pass alone (messaging 33 of 33; the scenario-import test 1 of 1). |

What this means for the pilot:

- **Network tests need a timeout.** ARE's Gaia2-mini test stalled on a
  half-open connection for 17 minutes with no error; Gaia2 downloads should
  run with a time limit.
- **Hugging Face's anonymous rate limit binds.** Use a Hugging Face token
  (`HF_TOKEN`, in `.env`), or download the splits once and load them from
  local files.
- **Python 3.12 is not needed.**

## Still open

1. Run one `demo` scenario without a model, if ARE offers an oracle mode; then
   one with a model.
2. Check that LiteLLM 1.71.1 reaches the pilot's models: MiniMax through an
   OpenAI-compatible base URL, and Gemini by its current model name, which may
   be newer than that LiteLLM's model list.
3. Measure tokens and wall time for one Gaia2-mini scenario, which the pilot's
   pre-registration needs. `future-benchmarks.md` notes that no cost figures
   are published.
