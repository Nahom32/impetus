"""Command-line entry point. Subcommands (run, trace, reconcile) arrive in Phase 10."""

import argparse
from collections.abc import Sequence

import impetus


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="impetus", description=impetus.__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {impetus.__version__}")
    parser.parse_args(argv)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
