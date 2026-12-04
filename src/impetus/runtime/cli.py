"""Command-line entry point.

``impetus trace`` reads a goal store and explains what the agent decided:

    impetus trace --db impetus.db goal GOAL_ID       a goal's history
    impetus trace --db impetus.db decision DEC_ID    one decision in full
    impetus trace --db impetus.db decisions          every decision, one line each

``run`` and ``reconcile`` arrive in Phase 10.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import impetus
from impetus.core.ids import GoalId
from impetus.store.sqlite.store import SQLiteGoalStore
from impetus.trace import goal_history, render_decision, render_history
from impetus.trace.render import headline, when


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="impetus", description=impetus.__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {impetus.__version__}")
    commands = parser.add_subparsers(dest="command")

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


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "trace":
        return _trace(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
