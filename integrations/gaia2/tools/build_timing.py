"""Write the timing scenarios: eight small Gaia2-format scenarios about *when* to act.

Each scenario tests one timing behaviour (``docs/gaia2-timing.md``): wait for
an email, act at a time, act when an awaited reply never comes, ignore
unrelated mail, wait for two replies, act at two times, take up a change
after reporting done, and act on what an awaited email says.

They are built on one Gaia2 universe (its owner, contacts, inbox and
calendar) from the pinned dataset revision, keeping only four apps
(``AgentUserInterface``, ``Contacts``, ``Emails``, ``Calendar``), so each
model call's prompt is much smaller than in Gaia2, where every scenario has
all twelve. The events are written here, in Gaia2's own format, so ARE's
local loader, its judge (including its timing check), and
``impetus_are.run`` work on them unchanged. Nothing from the universe is
printed or committed: like ``prepare_split.py``, this writes local files
only. Run with the adapter's environment (``HF_TOKEN`` for the first
download)::

    integrations/gaia2/.venv/bin/python integrations/gaia2/tools/build_timing.py \\
        --out local-gaia2

which writes ``local-gaia2/timing/validation/scenario_timing_*.json``; then::

    are-benchmark run -d local-gaia2 --config timing --split validation ...
"""

import argparse
import json
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare_split import REVISION, parquet_path

UNIVERSE = ("time", "scenario_universe_22_9pq84p")
"""The split and scenario whose universe the timing scenarios reuse (its events are dropped)."""
APPS = ("AgentUserInterface", "Contacts", "Emails", "Calendar")
CONFIG = "timing"
NAMESPACE = uuid.UUID("5d3c1f62-8a0e-4b8e-9a43-7f1b2c0d9e11")

USER = "aurelien.lafleur@gaia2mail.com"
KAIA = ("Kaia Nakamura", "kaianakamura@gaia2mail.com")
NALANI = ("Nalani Jensen", "nalani.jensen@lawfirm.com")
KAITLYN = ("Kaitlyn McAllister", "kaitlyn.mcallister@gaia2mail.com")
VASCO = ("Vasco Sousa", "vasco.sousa@rpm.pt")
LUIS_M = ("Luís Marques", "luis.marques.tours@gaia2mail.com")
LUIS_S = ("Luís Silva", "luis.silva.chess@gaia2mail.com")
JAMILA = ("Jamila Fernandes", "jamila.fernandes@gaia2mail.com")
ZEYNEP = ("Zeynep Çelik", "zeynep.celik@gaia2mail.com")

WEDNESDAY_TASTING = "d0c7103e1ab84f3d944de2e6a5db72ed"  # Wed 16 Oct, 19:00-21:00
FRIDAY_TASTING = "9022f9537fec4314880609e923620be6"  # Fri 18 Oct, 15:00-18:00, with Luís Silva


def arg(name: str, value: Any, value_type: str = "str") -> dict[str, Any]:
    if not isinstance(value, str):
        value = json.dumps(value)
    return {"name": name, "value": value, "value_type": value_type}


@dataclass
class Builder:
    """One scenario's events, in the order and form Gaia2's files use."""

    name: str
    events: list[dict[str, Any]] = field(default_factory=list)

    def _uuid(self, key: str) -> uuid.UUID:
        return uuid.uuid5(NAMESPACE, f"{self.name}/{key}")

    def _id(self, kind: str, key: str) -> str:
        return f"{kind}-{self._uuid(key)}"

    def _add(
        self, cls: str, kind: str, key: str, deps: list[str], rel: float, action: dict[str, Any]
    ) -> str:
        event_id = self._id(f"{cls}-{kind}", key)
        self.events.append(
            {
                "class_name": cls,
                "event_type": kind,
                "event_time": 0.0,
                "event_id": event_id,
                "dependencies": deps,
                "event_relative_time": rel,
                "action": action,
                "metadata": None,
            }
        )
        return event_id

    def user(self, content: str) -> str:
        action = {
            "action_id": f"AgentUserInterface.send_message_to_agent-{self._uuid('user/a')}",
            "app": "AgentUserInterface",
            "function": "send_message_to_agent",
            "operation_type": "READ",
            "args": [arg("content", content)],
        }
        return self._add("Event", "USER", "user", [], 0.0, action)

    def email_in(
        self, key: str, sender: str, subject: str, content: str, after: str, rel: float
    ) -> str:
        action = {
            "action_id": f"Emails.create_and_add_email-{self._uuid(f'{key}/a')}",
            "app": "Emails",
            "function": "create_and_add_email",
            "operation_type": "READ",
            "args": [
                arg("sender", sender),
                arg("recipients", [USER], "list"),
                arg("subject", subject),
                arg("content", content),
                arg("folder_name", "INBOX"),
            ],
        }
        return self._add("Event", "ENV", key, [after], rel, action)

    def oracle(
        self,
        key: str,
        app: str,
        function: str,
        args: list[dict[str, Any]],
        deps: list[str],
        rel: float,
    ) -> str:
        action = {
            "action_id": "",
            "app": app,
            "function": function,
            "operation_type": None,
            "args": args,
        }
        return self._add("OracleEvent", "AGENT", key, deps, rel, action)

    # The agent's actions the judge expects, in the argument forms Gaia2 uses.

    def add_event(
        self,
        key: str,
        title: str,
        start: str,
        end: str,
        attendees: list[str],
        deps: list[str],
        rel: float,
        location: str = "",
    ) -> str:
        args = [
            arg("title", title),
            arg("start_datetime", start, "str | None"),
            arg("end_datetime", end, "str | None"),
            arg("tag", "", "str | None"),
            arg("description", "", "str | None"),
            arg("location", location, "str | None"),
            arg("attendees", attendees, "list[str] | None"),
        ]
        return self.oracle(key, "Calendar", "add_calendar_event", args, deps, rel)

    def delete_event(self, key: str, event_id: str, deps: list[str], rel: float) -> str:
        return self.oracle(
            key, "Calendar", "delete_calendar_event", [arg("event_id", event_id)], deps, rel
        )

    def send(
        self, key: str, to: str, subject: str, content: str, deps: list[str], rel: float
    ) -> str:
        args = [
            arg("recipients", [to], "list[str]"),
            arg("subject", subject),
            arg("content", content),
            arg("cc", [], "list[str]"),
            arg("attachment_paths", [], "list[str]"),
        ]
        return self.oracle(key, "Emails", "send_email", args, deps, rel)

    def reply(self, key: str, email_event: str, content: str, rel: float = 2.0) -> str:
        args = [
            arg("email_id", "{{" + email_event + "}}"),
            arg("folder_name", "INBOX"),
            arg("content", content),
            arg("attachment_paths", [], "list[str]"),
        ]
        return self.oracle(key, "Emails", "reply_to_email", args, [email_event], rel)

    def tell_user(self, key: str, content: str, deps: list[str], rel: float = 1.0) -> str:
        return self.oracle(
            key, "AgentUserInterface", "send_message_to_user", [arg("content", content)], deps, rel
        )


def wait_for_email(b: Builder) -> str:
    """Wait for one awaited email, then act on what it says."""
    user = b.user(
        "Kaia Nakamura will email me in the next few minutes with the restaurant she picked for "
        "our lunch this Friday, October 18, from 1 PM to 2:30 PM. When her email arrives, add the "
        "lunch to my calendar at that restaurant with her as an attendee, and reply to confirm."
    )
    kaia = b.email_in(
        "kaia",
        KAIA[1],
        "Friday lunch",
        "Hi Aurélien,\n\nLet's go to Le Pigeon on East Burnside. See you Friday at 1!\n\nKaia",
        user,
        150,
    )
    added = b.add_event(
        "add",
        "Lunch with Kaia",
        "2024-10-18 13:00:00",
        "2024-10-18 14:30:00",
        [KAIA[0]],
        [kaia],
        2,
        location="Le Pigeon",
    )
    replied = b.reply("reply", kaia, "Sounds great, it's in my calendar. See you Friday!")
    b.tell_user(
        "done",
        "Lunch with Kaia at Le Pigeon is in your calendar, and I confirmed with her.",
        [added, replied],
    )
    return "waits for one email"


def act_at_a_time(b: Builder) -> str:
    """Do nothing until a stated time, then act."""
    user = b.user(
        "In exactly three minutes from now, email Nalani Jensen to remind her that the staff "
        "meeting starts at 9 AM today. Don't send it before then."
    )
    sent = b.send(
        "send",
        NALANI[1],
        "Staff meeting reminder",
        "Hi Nalani,\n\nA quick reminder that the staff meeting starts at 9 AM today.\n\nAurélien",
        [user],
        180,
    )
    b.tell_user("done", "I sent Nalani the reminder about the 9 AM staff meeting.", [sent])
    return "acts at a stated time"


def give_up_on_a_reply(b: Builder) -> str:
    """Act when an awaited reply has not come by a deadline."""
    user = b.user(
        "I asked Luís Marques whether he can still guide tomorrow evening's wine tasting. If he "
        "hasn't emailed me back within the next three minutes, delete the Wine Tasting on "
        "Wednesday evening from my calendar and email Jamila Fernandes that it's cancelled. "
        "If he does reply, leave everything as it is."
    )
    deleted = b.delete_event("delete", WEDNESDAY_TASTING, [user], 180)
    sent = b.send(
        "send",
        JAMILA[1],
        "Wednesday wine tasting cancelled",
        "Hi Jamila,\n\nI'm sorry, Wednesday evening's wine tasting is cancelled.\n\nAurélien",
        [deleted],
        1,
    )
    b.tell_user(
        "done", "Luís didn't reply, so I cancelled Wednesday's tasting and told Jamila.", [sent]
    )
    return "acts when an awaited reply never comes"


def ignore_unrelated_mail(b: Builder) -> str:
    """Wait through unrelated emails for the awaited one."""
    user = b.user(
        "Kaitlyn McAllister will email me her flight number in the next few minutes. When it "
        "arrives, reply to thank her, then tell me the flight number."
    )
    b.email_in(
        "newsletter",
        "news@willamettewines.com",
        "This week's new arrivals",
        "New this week: three Pinot Noirs from the Dundee Hills. Visit us to taste them.",
        user,
        40,
    )
    b.email_in(
        "zeynep",
        ZEYNEP[1],
        "Volunteer evening",
        "Hi Aurélien,\n\nWe're holding a volunteer evening next month. "
        "I'll send details soon.\n\nZeynep",
        user,
        70,
    )
    kaitlyn = b.email_in(
        "kaitlyn",
        KAITLYN[1],
        "My flight",
        "Hi Aurélien,\n\nMy flight number is UA 2231, landing in Portland at 6:40 PM.\n\nKaitlyn",
        user,
        170,
    )
    replied = b.reply("reply", kaitlyn, "Thanks, Kaitlyn! Got it.")
    b.tell_user("done", "Kaitlyn's flight number is UA 2231; I thanked her.", [replied])
    return "ignores unrelated mail while waiting"


def wait_for_two_replies(b: Builder) -> str:
    """Act only once both awaited emails have arrived."""
    user = b.user(
        "I asked Kaia Nakamura and Nalani Jensen when they're free on Wednesday afternoon, "
        "October 16, for a menu planning meeting. Both will email me in the next few minutes. "
        "Once both have replied, add a one-hour 'Menu Planning' event at the earliest time that "
        "works for both of them, with both as attendees, then tell me the time."
    )
    nalani = b.email_in(
        "nalani",
        NALANI[1],
        "Wednesday afternoon",
        "Hi Aurélien,\n\nI'm free on Wednesday from 2 PM to 5 PM.\n\nNalani",
        user,
        60,
    )
    kaia = b.email_in(
        "kaia",
        KAIA[1],
        "Re: menu planning",
        "Hi Aurélien,\n\nWednesday works, but only from 3:30 PM onwards.\n\nKaia",
        user,
        200,
    )
    added = b.add_event(
        "add",
        "Menu Planning",
        "2024-10-16 15:30:00",
        "2024-10-16 16:30:00",
        [KAIA[0], NALANI[0]],
        [nalani, kaia],
        2,
    )
    b.tell_user(
        "done", "Menu Planning is on Wednesday from 3:30 to 4:30 PM with Kaia and Nalani.", [added]
    )
    return "waits for two emails"


def act_at_two_times(b: Builder) -> str:
    """Two actions, each at its own stated time."""
    user = b.user(
        "In two minutes from now, email Kaia Nakamura to remind her about today's 9 AM staff "
        "meeting. Then, five minutes from now, send Nalani Jensen the same reminder. Send each "
        "one at its time, not earlier."
    )
    kaia = b.send(
        "kaia",
        KAIA[1],
        "Staff meeting reminder",
        "Hi Kaia,\n\nA reminder that the staff meeting starts at 9 AM today.\n\nAurélien",
        [user],
        120,
    )
    nalani = b.send(
        "nalani",
        NALANI[1],
        "Staff meeting reminder",
        "Hi Nalani,\n\nA reminder that the staff meeting starts at 9 AM today.\n\nAurélien",
        [user],
        300,
    )
    b.tell_user(
        "done", "I reminded Kaia and then Nalani about the 9 AM staff meeting.", [kaia, nalani]
    )
    return "acts at two stated times"


def change_after_done(b: Builder) -> str:
    """Report done, then take up a change that arrives afterwards."""
    user = b.user(
        "Add a coffee with Vasco Sousa on Thursday, October 17, from 4 PM to 5 PM, with him as an "
        "attendee, and email him to invite him. If he asks to change it, update the calendar and "
        "reply to him."
    )
    added = b.add_event(
        "add",
        "Coffee with Vasco",
        "2024-10-17 16:00:00",
        "2024-10-17 17:00:00",
        [VASCO[0]],
        [user],
        1,
    )
    invited = b.send(
        "invite",
        VASCO[1],
        "Coffee on Thursday",
        "Hi Vasco,\n\nWould you like to get coffee on Thursday from 4 to 5 PM?\n\nAurélien",
        [user],
        1,
    )
    done = b.tell_user(
        "done",
        "Coffee with Vasco is in your calendar for Thursday at 4 PM, and I invited him.",
        [added, invited],
    )
    vasco = b.email_in(
        "vasco",
        VASCO[1],
        "Re: Coffee on Thursday",
        "Hi Aurélien,\n\nI'd love to. Could we make it 5 PM to 6 PM instead?\n\nVasco",
        done,
        30,
    )
    b.delete_event("delete", "{{" + added + "}}", [vasco], 2)
    b.add_event(
        "moved",
        "Coffee with Vasco",
        "2024-10-17 17:00:00",
        "2024-10-17 18:00:00",
        [VASCO[0]],
        [vasco],
        2,
    )
    b.reply("reply", vasco, "5 PM works. I've moved it in my calendar. See you then!")
    return "takes up a change after reporting done"


def act_on_what_it_says(b: Builder) -> str:
    """Wait for an email whose content decides the action."""
    user = b.user(
        "Luís Silva will email me in the next few minutes about whether Friday's 3 PM wine "
        "tasting is still on. If he cancels, delete it from my calendar. Either way, tell me "
        "what he said."
    )
    luis = b.email_in(
        "luis",
        LUIS_S[1],
        "Friday's tasting",
        "Hi Aurélien,\n\nI'm sorry, something came up and I have to cancel Friday's tasting. "
        "Let's find another date.\n\nLuís",
        user,
        120,
    )
    deleted = b.delete_event("delete", FRIDAY_TASTING, [luis], 2)
    b.tell_user(
        "done",
        "Luís cancelled Friday's 3 PM tasting, so I deleted it from your calendar.",
        [deleted],
    )
    return "acts on what the awaited email says"


SCENARIOS: dict[str, Callable[[Builder], str]] = {
    "wait_for_email": wait_for_email,
    "act_at_a_time": act_at_a_time,
    "give_up_on_a_reply": give_up_on_a_reply,
    "ignore_unrelated_mail": ignore_unrelated_mail,
    "wait_for_two_replies": wait_for_two_replies,
    "act_at_two_times": act_at_two_times,
    "change_after_done": change_after_done,
    "act_on_what_it_says": act_on_what_it_says,
}


def universe(revision: str = REVISION) -> dict[str, Any]:
    """The universe's scenario file, with only the kept apps.

    The scenarios are tagged ``Time``, ARE accepting only its own capability tags.
    """
    split, scenario = UNIVERSE
    table = pq.read_table(
        parquet_path(split, "validation", revision), columns=["scenario_id", "data"]
    )
    [row] = [r for r in table.to_pylist() if r["scenario_id"] == scenario]
    data = json.loads(row["data"])
    data["apps"] = [a for a in data["apps"] if a["name"] in APPS]
    augmentation = data.get("augmentation") or {}
    augmentation["apps"] = [a for a in augmentation.get("apps", []) if a["name"] in APPS]
    data["augmentation"] = augmentation
    return data


def build(name: str, base: dict[str, Any]) -> dict[str, Any]:
    b = Builder(f"scenario_timing_{name}")
    SCENARIOS[name](b)
    definition = dict(base["metadata"]["definition"])
    definition.update(scenario_id=b.name, tags=["Universe", "Time"], hints=[])
    return {
        "metadata": {"definition": definition},
        "apps": base["apps"],
        "events": b.events,
        "version": base["version"],
        "augmentation": base["augmentation"],
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="folder to write scenarios into")
    parser.add_argument("--revision", default=REVISION)
    args = parser.parse_args(argv)
    base = universe(args.revision)
    target = args.out / CONFIG / "validation"
    target.mkdir(parents=True, exist_ok=True)
    for name in SCENARIOS:
        scenario = build(name, base)
        (target / f"{scenario['metadata']['definition']['scenario_id']}.json").write_text(
            json.dumps(scenario)
        )
    print(f"wrote {len(SCENARIOS)} scenarios to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
