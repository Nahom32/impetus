"""The impetus controller, driven by hand-made views and a scripted model.

No ARE scenario and no model calls: ``FakeModel`` answers impetus's two kinds of
question (reading the task, and whether a notification is the awaited event)
from a script, so each decision path can be checked.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from impetus_are.controller import ImpetusController, read_task
from impetus_are.hook import AgentView, Kind
from impetus_are.host import AWAIT_LIMIT, END_OF_TURN

START = 1_728_975_600.0  # 2024-10-15 07:00:00 UTC
TASK = "Forward the pdf Greg will send me to John."


@dataclass
class FakeModel:
    plan: dict[str, Any]
    keyword: str = "Greg"
    prompts: list[str] = field(default_factory=list)

    def __call__(self, messages: list[dict[str, Any]], stop: Any = None) -> tuple[str, Any]:
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if prompt.startswith("You plan when"):
            return json.dumps(self.plan), {}
        notification = prompt.split("Notification just received:", 1)[1]
        return ("yes" if self.keyword in notification else "no"), {}


def controller(plan: dict[str, Any], keyword: str = "Greg") -> tuple[ImpetusController, FakeModel]:
    model = FakeModel(plan, keyword)
    made = ImpetusController()
    made.bind(model)
    return made, model


def view(now: float, notifications: tuple[str, ...] = (), tools: tuple[str, ...] = ()) -> AgentView:
    return AgentView(now=now, tasks=(TASK,), notifications=notifications, tool_calls=tools)


def test_with_nothing_to_wait_for_the_agent_works_at_once_untouched() -> None:
    made, model = controller({"wait_for": [], "not_before": None})
    assert made.decide(view(START)).kind is Kind.CONTINUE
    assert made.decide(view(START + 5)).kind is Kind.CONTINUE
    assert len(model.prompts) == 1  # only reading the task


def test_before_any_task_it_does_nothing() -> None:
    made, model = controller({"wait_for": ["x"]})
    assert made.decide(AgentView(now=START)).kind is Kind.CONTINUE
    assert model.prompts == []


def test_it_holds_the_agent_until_the_awaited_event_arrives_then_says_so() -> None:
    made, _ = controller({"wait_for": ["an email from Greg with a pdf"], "not_before": None})
    first = made.decide(view(START))
    assert first.kind is Kind.WAIT
    assert "an email from Greg" in first.note
    assert made.decide(view(START + 5, ("New message from Anna",))).kind is Kind.WAIT
    arrived = made.decide(
        view(START + 10, ("New message from Anna", "New email from Greg: music.pdf"))
    )
    assert arrived.kind is Kind.ACT
    assert "New email from Greg: music.pdf" in arrived.note
    assert (
        made.decide(
            view(START + 12, ("New message from Anna", "New email from Greg: music.pdf"))
        ).kind
        is Kind.CONTINUE
    )


def test_a_task_not_to_be_done_before_a_time_waits_until_then() -> None:
    made, _ = controller({"wait_for": [], "not_before": "2024-10-15 07:10:00"})
    first = made.decide(view(START))
    assert first.kind is Kind.WAIT
    assert first.timeout == 600
    assert made.decide(view(START + 300)).kind is Kind.WAIT
    due = made.decide(view(START + 600))
    assert due.kind is Kind.ACT
    assert "the time this task is to be done" in due.note


def test_it_gives_up_on_an_event_that_never_comes_and_lets_the_agent_proceed() -> None:
    made, _ = controller(
        {"wait_for": ["a reply from the landlord"], "not_before": None}, keyword="landlord"
    )
    assert made.decide(view(START)).timeout == int(AWAIT_LIMIT)
    late = made.decide(view(START + AWAIT_LIMIT))
    assert late.kind is Kind.ACT
    assert "has not happened yet: a reply from the landlord" in late.note


def test_after_the_agent_ends_its_turn_impetus_holds_nothing() -> None:
    made, _ = controller({"wait_for": [], "not_before": None})
    made.decide(view(START))
    assert made.decide(view(START + 30, tools=(END_OF_TURN,))).kind is Kind.CONTINUE


def test_an_unusable_plan_means_no_waiting() -> None:
    class Garbled(FakeModel):
        def __call__(self, messages: list[dict[str, Any]], stop: Any = None) -> tuple[str, Any]:
            return "I think you should probably wait, maybe.", {}

    assert read_task(Garbled({}), TASK, START) == {"wait_for": [], "not_before": None}


def test_a_not_before_time_already_past_is_dropped() -> None:
    model = FakeModel({"wait_for": [], "not_before": "2024-10-15 06:00:00"})
    assert read_task(model, TASK, START)["not_before"] is None


def test_the_decisions_are_impetus_s_own_recorded_in_its_store() -> None:
    made, _ = controller({"wait_for": ["an email from Greg with a pdf"], "not_before": None})
    made.decide(view(START))
    made.decide(view(START + 10, ("New email from Greg: music.pdf",)))
    assert made.runtime is not None
    store = made.runtime.store
    with store.transaction() as uow:
        goals = {g.target_outcome: g.state.value for g in uow.snapshot().goals.values()}
    assert goals == {"wait for: an email from Greg with a pdf": "satisfied", "do_task": "active"}
    dispatched = [d.goal_id for d in store.decisions() if d.action.value == "dispatch"]
    assert len(dispatched) == 2  # impetus dispatched the await, then the work


def test_a_yes_is_read_through_markdown_and_punctuation() -> None:
    from impetus_are.controller import says_yes

    minimax = (
        "**Yes.**\n\nThe notification confirms a new email arrived from kaianakamura@gaia2mail.com "
        'with the subject "Friday lunch".'
    )
    for reply in (minimax, "yes", "Yes, it has.", "  YES  ", "- Yes"):
        assert says_yes(reply), reply
    for reply in ("No.", "**No**, it is from someone else.", "", "Yesterday's email", "Not yet"):
        assert not says_yes(reply), reply


def test_a_bold_yes_lets_the_agent_act_when_the_email_arrives() -> None:
    class Bold(FakeModel):
        def __call__(self, messages: list[dict[str, Any]], stop: Any = None) -> tuple[str, Any]:
            text, meta = super().__call__(messages, stop)
            return ("**Yes.**" if text == "yes" else text), meta

    made = ImpetusController()
    made.bind(Bold({"wait_for": ["an email from Greg"], "not_before": None}))
    assert made.decide(view(START)).kind is Kind.WAIT
    assert made.decide(view(START + 10, ("New email from Greg",))).kind is Kind.ACT


def test_a_notification_that_could_be_the_awaited_email_lets_the_agent_go_and_check() -> None:
    from impetus_are.controller import MATCH

    prompt = MATCH.format(awaited="an email from Kaia with the restaurant", notification="x")
    assert "Could this notification be the awaited event?" in prompt
    made, _ = controller(
        {"wait_for": ["an email from Greg with a pdf"], "not_before": None}, keyword="greg@"
    )
    made.decide(view(START))
    arrived = made.decide(view(START + 10, ("Emails: New email received from greg@mail.com",)))
    assert arrived.kind is Kind.ACT
    assert "may have arrived" in arrived.note
    assert "Check it" in arrived.note
