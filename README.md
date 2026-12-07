# Impetus

A motivation system for software agents. Impetus decides **which goal** a tool-using agent
should start, continue, suspend, or close; the host planner decides **how** to achieve it.

- Design: [`Agent_Motivation_System_Design.md`](Agent_Motivation_System_Design.md)
- Glossary of modules: [`docs/glossary.md`](docs/glossary.md)
- Public benchmarks for future evaluation: [`docs/future-benchmarks.md`](docs/future-benchmarks.md)

## Layout

```
src/impetus/
  core/          shared records, lifecycle, budgets, protocols (imports nothing else)
  events/        event adapter
  store/         goal store
  motives/       motive plugins
  capabilities/  capability registry
  arbiter/       arbiter
  commitment/    commitment manager
  execution/     execution adapter
  trace/         decision trace
  runtime/       composition root: the only package that wires modules together
domains/         domain packs (research, support)
eval/            baseline, scenarios, metrics
tests/           unit/ mirrors src/impetus; integration/ for cross-module tests
```

Dependency rules (`core` ← modules ← `runtime`, modules never import each other) are
enforced by [import-linter](https://import-linter.readthedocs.io/) contracts in `pyproject.toml`.

## Development

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --group dev          # create .venv and install dev tools
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format .         # format
uv run mypy                  # type-check (strict)
uv run lint-imports          # enforce module boundaries
uv run impetus --help        # CLI
```
