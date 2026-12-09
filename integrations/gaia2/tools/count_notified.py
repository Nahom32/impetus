"""Count which mid-task environment events ARE would notify the agent of.

ARE's scenario runner notifies at level MEDIUM: an environment event reaches the
agent as a notification only if its method is listed for its app's class
(``are.simulation.notification_system.get_notification_tools``). Messages from
the user always reach it. This counts, per split, how a scenario's
environment events fall on either side, which decides what impetus would be
told during a run.

It reads only the structure of each event (its type, app and method), never
arguments or task text, from split folders written by ``prepare_split.py``::

    integrations/gaia2/.venv/bin/python integrations/gaia2/tools/count_notified.py \\
        --root local-gaia2 --config adaptability --config time --json counts.json
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from are.simulation.notification_system import VerbosityLevel, get_notification_tools

USER_MESSAGE = ("AgentUserInterface", "send_message_to_agent")


def classify(scenario: dict[str, Any], notified: dict[str, list[str]]) -> dict[str, Any]:
    """One scenario's environment events, as notified or not, by class and method."""
    classes = {app["name"]: app["class_name"] for app in scenario["apps"]}
    result: dict[str, Any] = {"user": 0, "notified": Counter(), "silent": Counter()}
    for event in scenario["events"]:
        if event.get("event_type") not in ("ENV", "USER"):
            continue
        action = event.get("action") or {}
        app = classes.get(action.get("app"), action.get("app"))
        method = action.get("function")
        if (app, method) == USER_MESSAGE or event.get("event_type") == "USER":
            result["user"] += 1
        elif method in notified.get(app, []):
            result["notified"][f"{app}.{method}"] += 1
        else:
            result["silent"][f"{app}.{method}"] += 1
    return result


def count_split(folder: Path, notified: dict[str, list[str]]) -> dict[str, Any]:
    scenarios = sorted(folder.glob("*.json"))
    totals: dict[str, Any] = {
        "scenarios": len(scenarios),
        "with_env_events": 0,
        "with_any_notified": 0,
        "with_only_silent": 0,
        "with_follow_up_user_message": 0,
        "env_events": 0,
        "notified_events": 0,
        "silent_events": 0,
        "notified_methods": Counter(),
        "silent_methods": Counter(),
    }
    for path in scenarios:
        one = classify(json.loads(path.read_text()), notified)
        n, s = sum(one["notified"].values()), sum(one["silent"].values())
        totals["with_env_events"] += bool(n + s)
        totals["with_any_notified"] += bool(n)
        totals["with_only_silent"] += bool(s) and not n
        totals["with_follow_up_user_message"] += one["user"] > 1
        totals["env_events"] += n + s
        totals["notified_events"] += n
        totals["silent_events"] += s
        totals["notified_methods"].update(one["notified"])
        totals["silent_methods"].update(one["silent"])
    return totals


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="folder written by prepare_split")
    parser.add_argument("--config", action="append", required=True)
    parser.add_argument("--split", default="validation")
    parser.add_argument("--json", type=Path, help="also write the counts to this file")
    args = parser.parse_args(argv)

    notified = get_notification_tools(VerbosityLevel.MEDIUM)
    counts = {c: count_split(args.root / c / args.split, notified) for c in args.config}
    for config, t in counts.items():
        print(
            f"{config}: {t['scenarios']} scenarios; {t['with_env_events']} with environment "
            f"events ({t['env_events']} events: {t['notified_events']} notified, "
            f"{t['silent_events']} silent); {t['with_any_notified']} with at least one "
            f"notified, {t['with_only_silent']} with only silent ones; "
            f"{t['with_follow_up_user_message']} with a follow-up user message"
        )
        for kind in ("notified_methods", "silent_methods"):
            print(f"  {kind}: {dict(t[kind].most_common())}")
    if args.json is not None:
        args.json.write_text(json.dumps(counts, indent=2, default=dict) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
