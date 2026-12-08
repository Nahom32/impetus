# Gaia2: compatibility check (Part 3, step zero)

Can impetus and Meta's Agents Research Environments (ARE), which runs Gaia2,
work together on impetus's Python (3.13)? This is the check
[`future-benchmarks.md`](future-benchmarks.md) asks for before any pilot. It
was made on 2026-12-08 from ARE's published metadata, its lock file and its
source, plus impetus on a bare interpreter. ARE was **not** installed: PyPI
served about 20 KB/s that day, and ARE's dependencies come to a few hundred
megabytes. What an install would still have to confirm is listed at the end.

## Verdict

**Compatible on Python 3.13, with two conditions**, and Python 3.12 as a
fallback that needs neither:

1. **Install ARE from its lock, not by plain resolution.** ARE pins every
   direct dependency exactly, but not their dependencies. Plain `pip install`
   on 3.13 backtracked for over seven minutes without finishing, through
   `pydantic-settings` versions that no longer fit ARE's pinned `pydantic`.
   ARE's own CI installs from `uv.lock` (`uv lock --locked`), and that lock
   has a working set.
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
| Does ARE's lock work on 3.13? | **Yes, on paper.** The lock has one resolution for Python ≥ 3.12, including `pydantic-settings` 2.12.0 alongside `pydantic` 2.10.6. Every compiled package in it ships a wheel usable on 3.13 (`pydantic-core` 2.27.2, `numpy`, `pandas`, `polars-lts-cpu`, `rapidfuzz`, `pillow`, `tokenizers`, `tiktoken`). |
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
- **Models go through ARE.** ARE's agent calls its model through LiteLLM
  1.71.1. impetus decides what to work on, and its rule-based arbiter needs no
  model. Only the `--llm` levels of impetus's own evaluation use the extras, and
  those keep running in impetus's own environment.
- **Python:** 3.13 if the install below succeeds, otherwise 3.12 for the
  adapter's environment only (ARE's CI version); impetus itself stays on 3.13.

## Still to confirm, once the network allows

1. Install ARE 1.2.0 on 3.13 with its lock as constraints (for example
   `uv export` from ARE's `uv.lock`, then `uv pip install -c`), and
   `import are`.
2. Run ARE's own tests on 3.13 (`pytest --pyargs are.simulation`, as its CI
   does on 3.12).
3. Load the 0.6 MB `demo` split and run one scenario without a model, if ARE
   offers an oracle mode; then one with a model.
4. Check that LiteLLM 1.71.1 reaches the pilot's models: MiniMax through an
   OpenAI-compatible base URL, and Gemini by its current model name, which may
   be newer than that LiteLLM's model list.
5. Measure tokens and wall time for one Gaia2-mini scenario, which the pilot's
   pre-registration needs. `future-benchmarks.md` notes that no cost figures
   are published.

If step 1 or 2 fails on 3.13, repeat it on 3.12 before changing anything else.
