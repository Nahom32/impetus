"""Command-line entry point.

``impetus run`` builds the agent from its configuration, reconciles with the
executor, takes inputs (JSON lines, see ``runtime.inputs``) and, with
``--until-idle``, keeps going until no work is outstanding:

    impetus run --config agent.toml --inputs requests.jsonl --until-idle

``impetus reconcile`` only does the startup reconciliation and reports it.

``impetus serve`` runs the agent as a server that takes inputs and job updates
over HTTP (see ``runtime.server``).

``impetus eval`` compares impetus with a persistent task queue on simulated
scenarios and writes a Markdown report (``--output docs/evaluation.md``).

``impetus trace`` reads a goal store and explains what the agent decided:

    impetus trace --db impetus.db goal GOAL_ID       a goal's history
    impetus trace --db impetus.db decision DEC_ID    one decision in full
    impetus trace --db impetus.db decisions          every decision, one line each
"""

import argparse
import sys
import threading
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import impetus
from impetus.core.ids import GoalId
from impetus.execution.dispatcher import Reconciliation
from impetus.runtime.build import build
from impetus.runtime.config import ConfigError, load
from impetus.runtime.inputs import read_inputs
from impetus.runtime.runner import Runner, describe
from impetus.store.sqlite.store import SQLiteGoalStore
from impetus.trace import goal_history, render_decision, render_history
from impetus.trace.render import headline, when


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="impetus", description=impetus.__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {impetus.__version__}")
    commands = parser.add_subparsers(dest="command")

    run = commands.add_parser("run", help="run the agent on inputs")
    run.add_argument("--config", type=Path, required=True, help="the agent's TOML configuration")
    run.add_argument("--inputs", type=Path, help="JSON lines of inputs ('-' for standard input)")
    run.add_argument(
        "--until-idle", action="store_true", help="keep going until no work is outstanding"
    )
    run.add_argument(
        "--max-wait-minutes",
        type=float,
        default=24 * 60,
        help="give up waiting for idle after this long (default: a day)",
    )

    serve = commands.add_parser(
        "serve", help="run the agent as a server taking inputs and job updates over HTTP"
    )
    serve.add_argument("--config", type=Path, required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument(
        "--poll-seconds",
        type=float,
        default=5.0,
        help="how often to collect executor reports and fire timers",
    )
    serve.add_argument(
        "--token-env",
        default="IMPETUS_TOKEN",
        help="environment variable holding the shared token clients must send",
    )
    serve.add_argument(
        "--no-auth", action="store_true", help="accept requests without a token (local use only)"
    )

    reconcile = commands.add_parser("reconcile", help="reconcile with the executor and report")
    reconcile.add_argument("--config", type=Path, required=True)

    evaluate = commands.add_parser(
        "eval", help="compare impetus with a persistent task queue on simulated scenarios"
    )
    evaluate.add_argument("--output", type=Path, help="write the Markdown report here")
    evaluate.add_argument(
        "--timings", action="store_true", help="include wall-clock times (not reproducible)"
    )
    evaluate.add_argument(
        "--llm", action="store_true", help="run the LLM-based evaluation (levels 1 to 3)"
    )
    evaluate.add_argument(
        "--record",
        action="store_true",
        help="make the live model calls that are not recorded yet (costs money)",
    )
    evaluate.add_argument(
        "--model",
        action="append",
        default=[],
        help="PROVIDER/MODEL to evaluate; repeat to compare (default asicloud/minimax/minimax-m3)",
    )
    evaluate.add_argument("--judge", help="PROVIDER/MODEL for the judge (default: the first model)")
    evaluate.add_argument(
        "--embedder",
        help="PROVIDER/MODEL for the similarity layer (default asicloud/BAAI/bge-base-en-v1.5;"
        " 'none' skips the layered setup)",
        default="asicloud/BAAI/bge-base-en-v1.5",
    )
    evaluate.add_argument("--repeat", type=int, default=3, help="samples per scenario")
    evaluate.add_argument("--levels", default="1,2,3", help="which levels to run, e.g. 1,3")
    evaluate.add_argument(
        "--host",
        choices=("as-run", "scoped", "scoped-defined"),
        default="as-run",
        help="the Level 3 agent host for --llm: as run, or scoped (tools scoped to the task,"
        " reprompting on an unreadable reply; docs/level3-host.md), or scoped with"
        ' "succeeded" defined in its prompt (main evaluation only; docs/define-success.md)',
    )
    evaluate.add_argument(
        "--world",
        choices=("as-run", "checked"),
        default="as-run",
        help="the Level 2 world for --llm: as run, or checked (a reply that contradicts the"
        " facts is re-asked; main evaluation, --levels 2 only; docs/world-checked.md)",
    )
    evaluate.add_argument(
        "--cassettes", type=Path, default=Path("eval/cassettes"), help="where replies are kept"
    )
    evaluate.add_argument("--env-file", type=Path, help="read API keys from this file first")
    evaluate.add_argument(
        "--goal-selection",
        action="store_true",
        help="run the goal-selection experiment: three policies on the held-out scenarios"
        " (no model calls)",
    )
    evaluate.add_argument(
        "--fresh-workflow",
        action="store_true",
        help="run the strict switching confirmation test on its fresh workflow (no model calls)",
    )
    evaluate.add_argument(
        "--third-workflow",
        action="store_true",
        help="run the lookahead rule's test on its third workflow (no model calls)",
    )
    evaluate.add_argument(
        "--principles",
        action="store_true",
        help="check MetaMo's five principles on impetus over the main suite and the held-out"
        " workflows (no model calls)",
    )
    evaluate.add_argument(
        "--graded",
        action="store_true",
        help="run the graded-selection test on the stress suite's primary seeds and the"
        " held-out workflows (no model calls; docs/graded-selection.md)",
    )
    evaluate.add_argument(
        "--held-back",
        action="store_true",
        help="with --graded: run the held-back seeds instead, to confirm committed results",
    )
    evaluate.add_argument(
        "--concurrent-baselines",
        action="store_true",
        help="run the main scenarios with a concurrent queue and FIFO on the shared executor,"
        " in simulation and at Level 2 (replayed; docs/concurrent-baselines.md)",
    )
    evaluate.add_argument(
        "--milestone-domains",
        action="store_true",
        help="run interruption and resumption in the research and support domains (no model calls)",
    )
    evaluate.add_argument(
        "--variants",
        action="store_true",
        help="with --goal-selection or --fresh-workflow: run the declared variants instead"
        " (no model calls)",
    )
    evaluate.add_argument(
        "--max-live-tokens",
        action="append",
        default=[],
        metavar="PROVIDER/MODEL=TOKENS",
        help="with --record: stop before live calls to a model use more than this many"
        " tokens in all (repeat per model)",
    )
    evaluate.add_argument(
        "--plots",
        type=Path,
        metavar="DIR",
        help="draw the paper's figures into DIR from the simulated suite and --runs (no model"
        " calls; needs impetus[plots])",
    )
    evaluate.add_argument(
        "--runs",
        type=Path,
        default=Path("docs/llm-evaluation-runs.json"),
        help="the LLM evaluation's runs file, for --plots",
    )

    trace = commands.add_parser("trace", help="explain recorded decisions")
    trace.add_argument("--db", type=Path, required=True, help="the goal store's SQLite file")
    views = trace.add_subparsers(dest="view", required=True)
    views.add_parser("goal", help="a goal's history").add_argument("goal_id")
    views.add_parser("decision", help="one decision in full").add_argument("decision_id")
    views.add_parser("decisions", help="every decision, oldest first")
    return parser


def _trace(args: argparse.Namespace) -> int:
    if not args.db.is_file():
        print(f"impetus: no goal store at {args.db}", file=sys.stderr)
        return 2
    with SQLiteGoalStore(args.db) as store:
        match args.view:
            case "goal":
                history = goal_history(store, GoalId(args.goal_id))
                if history is None:
                    print(f"impetus: no goal {args.goal_id}", file=sys.stderr)
                    return 1
                print(render_history(history))
            case "decision":
                found = next((d for d in store.decisions() if d.id == args.decision_id), None)
                if found is None:
                    print(f"impetus: no decision {args.decision_id}", file=sys.stderr)
                    return 1
                seen = None if found.snapshot_id is None else store.load_snapshot(found.snapshot_id)
                print(render_decision(found, seen))
            case "decisions":
                for d in store.decisions():
                    print(f"{d.id}  {when(d.decided_at)}  {headline(d)}: {d.rationale}")
    return 0


def _run(args: argparse.Namespace) -> int:
    try:
        runtime = build(load(args.config))
    except ConfigError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    try:
        runner = Runner(runtime)
        reconciliation = runner.start()
        if reconciliation is not None:
            print(_reconciled(reconciliation))
        if args.inputs is not None:
            try:
                lines = (
                    sys.stdin.read().splitlines()
                    if str(args.inputs) == "-"
                    else args.inputs.read_text().splitlines()
                )
                runner.feed(read_inputs(lines, now=runtime.clock.now()))
            except (OSError, ConfigError) as exc:
                print(f"impetus: {exc}", file=sys.stderr)
                return 2
        idle = True
        if args.until_idle:
            idle = runner.run_until_idle(timedelta(minutes=args.max_wait_minutes))
        for step in runner.steps:
            print(describe(step))
        if not idle:
            print("impetus: work was still outstanding when the wait ran out", file=sys.stderr)
            return 1
        return 0
    finally:
        runtime.close()


def _reconcile(args: argparse.Namespace) -> int:
    try:
        runtime = build(load(args.config))
    except ConfigError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    try:
        reconciliation, steps = runtime.agent.start()
        if reconciliation is None:
            print("no executor is configured; nothing to reconcile")
            return 0
        print(_reconciled(reconciliation))
        for step in steps:
            print(describe(step))
        return 0
    finally:
        runtime.close()


def _reconciled(r: Reconciliation) -> str:
    counts = {
        "sent": len(r.delivery.sent),
        "already with the executor": len(r.delivery.adopted),
        "refused": len(r.delivery.failures),
        "results recovered": len(r.replayed),
        "lost": len(r.lost),
        "still running": len(r.running),
    }
    return "reconciled: " + ", ".join(f"{n} {label}" for label, n in counts.items())


def _serve(args: argparse.Namespace) -> int:
    import os
    import signal

    from impetus.runtime.server import Server

    token = None if args.no_auth else os.environ.get(args.token_env)
    if token is None and not args.no_auth:
        print(
            f"impetus: set {args.token_env} to a shared token, or pass --no-auth", file=sys.stderr
        )
        return 2
    try:
        config = load(args.config)
    except ConfigError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    server = Server(
        lambda: build(config),
        token=token,
        host=args.host,
        port=args.port,
        poll=timedelta(seconds=args.poll_seconds),
    )
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    summary = server.start()
    host, port = server.address
    print(f"impetus serving on http://{host}:{port} (reconciled: {summary['reconciled']})")
    stop.wait()
    print("impetus: shutting down")
    server.stop()
    return 0


def _load_env(path: Path) -> None:
    """Set variables from a KEY=VALUE file, keeping any already set."""
    import os

    for line in path.read_text().splitlines():
        text = line.strip().removeprefix("export ").strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, _, value = text.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _live_caps(entries: list[str]) -> dict[str, Any]:
    """``PROVIDER/MODEL=TOKENS`` entries as per-model limits on live tokens."""
    from impetus.eval.llm.cassette import LiveLimit
    from impetus.eval.llm.report import ModelName

    caps: dict[str, Any] = {}
    for entry in entries:
        name, _, tokens = entry.rpartition("=")
        caps[str(ModelName.parse(name))] = LiveLimit(tokens=float(tokens))
    return caps


def _goal_selection_llm(args: argparse.Namespace) -> int:
    """The goal-selection experiment's live levels. Records only what is missing,
    within the token caps, and never drops other recorded replies."""
    import json
    from collections import Counter

    from impetus.core.protocols import ModelClient
    from impetus.eval.goal_selection import Result
    from impetus.eval.llm import held_out
    from impetus.eval.llm.cassette import (
        CassetteMissError,
        LiveBudgetExceededError,
        Mode,
    )
    from impetus.eval.llm.report import ModelName, Models

    if args.env_file is not None:
        _load_env(args.env_file)
    try:
        models = [ModelName.parse(m) for m in (args.model or ["asicloud/minimax/minimax-m3"])]
        judge = ModelName.parse(args.judge) if args.judge else models[0]
        levels = [int(level) for level in args.levels.split(",") if int(level) in (2, 3)]
        caps = _live_caps(args.max_live_tokens)
    except ValueError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    # its own cassettes, so recording the main evaluation in full (which drops replies
    # its report does not use) never touches these
    if args.host == "scoped-defined":
        print("impetus: --host scoped-defined applies to the main evaluation only", file=sys.stderr)
        return 2
    if args.world == "checked":
        print("impetus: --world checked applies to the main evaluation only", file=sys.stderr)
        return 2
    scoped = args.host == "scoped"
    if scoped and levels != [3]:
        print("impetus: --host scoped applies to Level 3 only: pass --levels 3", file=sys.stderr)
        return 2
    folder = args.cassettes / ("goal-selection-scoped" if scoped else "goal-selection")
    store = Models(folder, Mode.RECORD if args.record else Mode.REPLAY, limits=caps)
    results: dict[str, dict[int, list[Result]]] = {}
    agent: dict[str, dict[str, Counter[str]]] = {}

    def judged(sample: int) -> ModelClient:
        return store.model(judge, sample)

    try:
        for name in models:

            def model(sample: int, name: ModelName = name) -> ModelClient:
                return store.model(name, sample)

            suite = held_out.HeldOutLive(
                model_for=model,
                judge_for=judged,
                samples=args.repeat,
                levels=levels,
                scoped=scoped,
            )
            results[str(name)] = dict(suite.run())
            agent[str(name)] = suite.agent
    except LiveBudgetExceededError as exc:
        store.save()
        print(f"impetus: {exc}; what was recorded is kept (no report written)", file=sys.stderr)
        return 1
    except (CassetteMissError, ConfigError) as exc:
        store.save()
        print(f"impetus: {exc}", file=sys.stderr)
        return 1
    store.save()
    default = "docs/goal-selection-live-scoped.md" if scoped else "docs/goal-selection-live.md"
    output = args.output or Path(default)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(held_out.render(results, store.usage(), agent if scoped else None))
    raw = output.with_name(output.stem + "-runs.json")
    raw.write_text(json.dumps(held_out.runs(results), indent=1) + "\n")
    live = sum(u["live calls"] for u in store.usage().values())
    print(f"wrote {output} and {raw} ({live:.0f} live call(s))")
    return 0


def _concurrent_baselines(args: argparse.Namespace) -> int:
    from impetus.eval import concurrent  # only when evaluating
    from impetus.eval.llm.cassette import CassetteMissError, Mode, RecordedModel
    from impetus.eval.llm.report import ModelName, Models
    from impetus.eval.llm.world import WorldSuite

    if args.env_file is not None:
        _load_env(args.env_file)
    try:
        names = args.model or ["asicloud/minimax/minimax-m3", "gemini/gemini-3.8-flash"]
        models = [ModelName.parse(m) for m in names]
        caps = _live_caps(args.max_live_tokens)
    except ValueError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    # its own cassettes, seeded from eval/cassettes/world-checked/, so pruning
    # either never drops the other's replies
    store = Models(
        args.cassettes / "concurrent", Mode.RECORD if args.record else Mode.REPLAY, limits=caps
    )
    level2 = []

    def model_for(name: ModelName) -> Callable[[object, int], RecordedModel]:
        return lambda world, sample: store.model(name, sample)

    try:
        for name in models:
            suite = WorldSuite(
                model_for=model_for(name),
                samples=args.repeat,
                reask=True,
                systems=concurrent.SYSTEMS,
            )
            suite.run()
            level2.append(concurrent.Level2(str(name), suite))
            store.save()
    except CassetteMissError as exc:
        store.save()
        print(f"impetus: {exc}", file=sys.stderr)
        return 1
    if store.misses():
        print(f"impetus: {store.misses()} repl(ies) were not recorded; run with --record")
        return 1
    if args.record:
        dropped = store.prune()
        if dropped:
            print(f"dropped {dropped} recorded repl(ies) this run does not use")
    output = args.output or Path("docs/concurrent-baselines-results.md")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(concurrent.render(concurrent.simulate(), level2, store.usage()))
    live = sum(u["live calls"] for u in store.usage().values())
    print(f"wrote {output} ({live:.0f} live call(s))")
    return 0


def _eval_llm(args: argparse.Namespace) -> int:
    from impetus.eval.llm.cassette import CassetteMissError, Mode
    from impetus.eval.llm.report import ModelName, Models, evaluate, write

    if args.env_file is not None:
        _load_env(args.env_file)
    try:
        models = [ModelName.parse(m) for m in (args.model or ["asicloud/minimax/minimax-m3"])]
        judge = ModelName.parse(args.judge) if args.judge else models[0]
        embedder = None if args.embedder == "none" else ModelName.parse(args.embedder)
        levels = [int(level) for level in args.levels.split(",")]
        caps = _live_caps(args.max_live_tokens)
    except ValueError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    scoped = args.host in ("scoped", "scoped-defined")
    defined = args.host == "scoped-defined"
    checked = args.world == "checked"
    if checked and (levels != [2] or scoped):
        print("impetus: --world checked applies to Level 2 only: pass --levels 2", file=sys.stderr)
        return 2
    if scoped and levels != [3]:
        print(
            f"impetus: --host {args.host} applies to Level 3 only: pass --levels 3",
            file=sys.stderr,
        )
        return 2
    # the scoped hosts have their own cassettes, which recording the main
    # evaluation in full (and pruning what its report does not use) never touches
    folder = args.cassettes / args.host if scoped else args.cassettes
    if checked:
        folder = args.cassettes / "world-checked"
    store = Models(folder, Mode.RECORD if args.record else Mode.REPLAY, limits=caps)
    try:
        results = evaluate(
            models,
            judge=judge,
            embedder=embedder,
            store=store,
            samples=args.repeat,
            levels=levels,
            scoped=scoped,
            define_success=defined,
            world_checked=checked,
        )
    except CassetteMissError as exc:
        store.save()
        print(f"impetus: {exc}", file=sys.stderr)
        return 1
    except ConfigError as exc:
        store.save()
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    store.save()
    if store.misses():
        print(
            f"impetus: {store.misses()} model or embedder repl(ies) were not recorded;"
            " run with --record (no report written)",
            file=sys.stderr,
        )
        return 1
    if args.record and (levels == [1, 2, 3] or checked):
        dropped = store.prune()
        if dropped:
            print(f"dropped {dropped} recorded repl(ies) no prompt asks for any more")
    default = f"docs/llm-evaluation-{args.host}.md" if scoped else "docs/llm-evaluation.md"
    if checked:
        default = "docs/llm-evaluation-world-checked.md"
    output = args.output or Path(default)
    runs = write(
        results,
        store.usage(),
        args.repeat,
        output,
        scoped=scoped,
        define_success=defined,
        world_checked=checked,
    )
    live = sum(u["live calls"] for u in store.usage().values())
    print(f"wrote {output} and {runs} ({live:.0f} live call(s))")
    return 0


def _graded(args: argparse.Namespace) -> int:
    from impetus.eval import graded, stress  # only when evaluating
    from impetus.eval.policies import GRADED_POLICIES

    if args.held_back:
        seeds, name = stress.HELD_BACK_SEEDS, "graded-selection-held-back.md"
        title, command = "Graded selection: held-back seeds", "impetus eval --graded --held-back"
    else:
        seeds, name = stress.PRIMARY_SEEDS, "graded-selection-results.md"
        title, command = "Graded selection: results", "impetus eval --graded"
    output = args.output or Path("docs") / name
    output.parent.mkdir(parents=True, exist_ok=True)
    report = graded.evaluate(list(seeds), GRADED_POLICIES)
    output.write_text(graded.render(report, title=title, command=command))
    print(f"wrote {output}")
    return 0


def _eval(args: argparse.Namespace) -> int:
    if args.plots is not None:
        return _plots(args)
    if args.concurrent_baselines:
        return _concurrent_baselines(args)
    if args.graded:
        return _graded(args)
    if args.principles:
        from impetus.eval import principles  # only when evaluating

        output = args.output or Path("docs/principles-results.md")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(principles.render(principles.evaluate()))
        print(f"wrote {output}")
        return 0
    if args.third_workflow or args.milestone_domains:
        from impetus.eval import milestone, third  # only when evaluating

        if args.milestone_domains:
            text = milestone.report(milestone.evaluate())
        else:
            text = third.report(third.evaluate())
        if args.output is None:
            print(text)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
            print(f"wrote {args.output}")
        return 0
    if args.fresh_workflow:
        from impetus.eval import fresh  # only when evaluating

        if args.variants:
            text = fresh.render(
                fresh.evaluate(policies=fresh.LOOKAHEAD_POLICIES),
                title="# Strict switching on a fresh workflow: the lookahead variant",
                command="impetus eval --fresh-workflow --variants",
            )
        else:
            text = fresh.render(fresh.evaluate())
        if args.output is None:
            print(text)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
            print(f"wrote {args.output}")
        return 0
    if args.goal_selection and args.llm:
        return _goal_selection_llm(args)
    if args.goal_selection:
        from impetus.eval import goal_selection  # only when evaluating

        if args.variants:
            from impetus.eval.policies import POLICIES, VARIANTS

            chosen = {"impetus": POLICIES["impetus"], **VARIANTS}
            text = goal_selection.render(
                goal_selection.evaluate(policies=chosen),
                title="# Goal-selection experiment: declared variants",
                intro=goal_selection.VARIANTS_INTRO,
            )
        else:
            text = goal_selection.render(goal_selection.evaluate())
        if args.output is None:
            print(text)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text)
            print(f"wrote {args.output}")
        return 0
    if args.llm:
        return _eval_llm(args)
    from impetus.eval.report import evaluate, render  # only when evaluating

    report = render(evaluate(), timings=args.timings)
    if args.output is None:
        print(report)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report)
        print(f"wrote {args.output}")
    return 0


def _plots(args: argparse.Namespace) -> int:
    from impetus.eval.plots import write_figures  # only when drawing

    if not args.runs.is_file():
        print(
            f"impetus: no runs file at {args.runs}; run impetus eval --llm first", file=sys.stderr
        )
        return 2
    try:
        live = Path("docs/goal-selection-live-runs.json")
        paths = write_figures(args.runs, args.plots, live_runs=live if live.is_file() else None)
    except RuntimeError as exc:
        print(f"impetus: {exc}", file=sys.stderr)
        return 2
    for path in paths:
        print(f"wrote {path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    match args.command:
        case "run":
            return _run(args)
        case "reconcile":
            return _reconcile(args)
        case "trace":
            return _trace(args)
        case "eval":
            return _eval(args)
        case "serve":
            return _serve(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
