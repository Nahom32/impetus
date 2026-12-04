import pytest

from impetus.core.budget import Usage
from impetus.core.protocols import Interpreter
from impetus.core.records import EventKind
from impetus.motives.interpret.layered import LayeredInterpreter
from impetus.motives.interpret.model import MalformedReplyError, ModelInterpreter, parse_findings
from impetus.motives.interpret.rules import Rule, RuleInterpreter
from impetus.motives.interpret.similarity import Exemplar, SimilarityInterpreter
from impetus.motives.interpret.text import cosine, event_text
from tests.factories import snapshot
from tests.fakes import FakeEmbedder, FakeModelClient
from tests.unit.motives.interpret.samples import event, request

SNAP = snapshot()
SPLIT_RULE = Rule.compile(r"split (?P<split>[\w-]+)", "uses split {split}", "split")
GOOD_REPLY = (
    '{"findings": [{"claim": "user wants GNNExplainer added", "refs": ["gnnexplainer"],'
    ' "data": {"explainer": "gnnexplainer"}, "confidence": 0.9}]}'
)


# ------------------------------------------------------------------- text


def test_event_text_by_kind() -> None:
    assert event_text(request("add a baseline")) == "add a baseline"
    assert event_text(event(EventKind.OBSERVATION, claim="disk full")) == "disk full"
    assert event_text(event(EventKind.OUTCOME)) == "CUDA out of memory\njob 17 killed"
    assert (
        event_text(event(EventKind.CANCELLATION, reason="no longer needed")) == "no longer needed"
    )
    assert event_text(event(EventKind.TIMER, name="deadline")) == "deadline"
    assert event_text(event(EventKind.TIMER)) == ""


def test_cosine() -> None:
    assert cosine([1, 0], [1, 0]) == pytest.approx(1)
    assert cosine([1, 0], [0, 1]) == 0
    assert cosine([1, 0], [1, 0, 5]) == pytest.approx(1 / 26**0.5)
    assert cosine([0, 0], [1, 0]) == 0


# ------------------------------------------------------------------ rules


def test_rules_find_every_match() -> None:
    interpreter = RuleInterpreter((SPLIT_RULE,))
    assert isinstance(interpreter, Interpreter)
    result = interpreter.interpret(request("run A used split s-1, run B split s-2"), SNAP)
    assert result is not None
    assert [f.claim for f in result.findings] == ["uses split s-1", "uses split s-2"]
    assert result.findings[0].refs == ("s-1",)
    assert result.findings[0].data == {"split": "s-1"}
    assert result.confidence == 1.0
    assert result.usage == Usage()


def test_rules_without_a_match_report_nothing() -> None:
    result = RuleInterpreter((SPLIT_RULE,)).interpret(request("hello"), SNAP)
    assert result is not None
    assert result.findings == ()


def test_rules_skip_events_without_text() -> None:
    assert RuleInterpreter((SPLIT_RULE,)).interpret(event(EventKind.TIMER), SNAP) is None


def test_rule_refs_must_be_named_groups() -> None:
    with pytest.raises(ValueError, match="named groups"):
        Rule.compile(r"split (\w+)", "uses split", "split")


# ------------------------------------------------------------- similarity

EXEMPLARS = [
    Exemplar("please add another model", "user wants a model added", {"intent": "add_model"}),
    Exemplar("stop the comparison", "user wants to stop", {"intent": "stop"}),
]
EMBEDDER = FakeEmbedder(
    {
        "please add another model": [1.0, 0.0],
        "stop the comparison": [0.0, 1.0],
        "could you also include GraphMask": [0.9, 0.1],
        "maybe something else": [0.5, 0.5],
    }
)


def similarity(minimum: float = 0.5) -> SimilarityInterpreter:
    return SimilarityInterpreter(EMBEDDER, EXEMPLARS, minimum=minimum)


def test_similarity_reports_the_nearest_exemplar() -> None:
    result = similarity().interpret(request("could you also include GraphMask"), SNAP)
    assert result is not None
    [finding] = result.findings
    assert finding.claim == "user wants a model added"
    assert finding.data == {"intent": "add_model"}
    assert finding.confidence == pytest.approx(0.9 / (0.82**0.5))


def test_similarity_below_minimum_reports_nothing() -> None:
    result = similarity(minimum=0.9).interpret(request("maybe something else"), SNAP)
    assert result is not None
    assert result.findings == ()


def test_similarity_version_names_the_embedding_model() -> None:
    assert similarity().version == "1+fake-embedder-1"


def test_similarity_needs_exemplars() -> None:
    with pytest.raises(ValueError, match="exemplars"):
        SimilarityInterpreter(EMBEDDER, [])


# ------------------------------------------------------------------ model


def model(reply: str) -> tuple[ModelInterpreter, FakeModelClient]:
    client = FakeModelClient.always(reply)
    return ModelInterpreter(client, task="Identify explainers the user wants added."), client


def test_model_reply_becomes_findings() -> None:
    interpreter, client = model(GOOD_REPLY)
    result = interpreter.interpret(request("also try GNNExplainer"), SNAP)
    assert result is not None
    [finding] = result.findings
    assert finding.claim == "user wants GNNExplainer added"
    assert finding.refs == ("gnnexplainer",)
    assert finding.confidence == 0.9
    assert result.model == "fake-model-1"
    assert result.usage == client.estimate(client.calls[0])
    assert "also try GNNExplainer" in client.calls[0]
    assert "Identify explainers" in client.calls[0]


def test_model_version_tracks_prompt_and_model() -> None:
    interpreter, _ = model(GOOD_REPLY)
    assert interpreter.version == "1+fake/fake-model-1"


def test_code_fenced_reply_is_accepted() -> None:
    assert len(parse_findings(f"```json\n{GOOD_REPLY}\n```")) == 1


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ("Sure! The user wants GNNExplainer.", "not JSON"),
        ('{"findings": [], "extra": 1}', 'only "findings"'),
        ('{"findings": "none"}', "must be a list"),
        ('{"findings": [{"refs": []}]}', "must have a claim"),
        ('{"findings": [{"claim": "x", "why": "y"}]}', "must have a claim and only"),
        ('{"findings": [{"claim": ""}]}', "non-empty text"),
        ('{"findings": [{"claim": "x", "refs": [1]}]}', "list of strings"),
        ('{"findings": [{"claim": "x", "data": []}]}', "must be an object"),
        ('{"findings": [{"claim": "x", "confidence": "high"}]}', "must be a number"),
        ('{"findings": [{"claim": "x", "confidence": true}]}', "must be a number"),
        ('{"findings": [{"claim": "x", "confidence": 2}]}', "between 0 and 1"),
    ],
)
def test_malformed_replies_are_rejected(reply: str, reason: str) -> None:
    with pytest.raises(MalformedReplyError, match=reason):
        parse_findings(reply)
    interpreter, _ = model(reply)
    result = interpreter.interpret(request("anything"), SNAP)
    assert result is not None
    assert result.findings == ()
    assert result.notes[0].startswith("rejected malformed reply")
    assert not result.usage.is_zero  # the call still cost something


def test_model_not_called_without_text() -> None:
    interpreter, client = model(GOOD_REPLY)
    assert interpreter.interpret(event(EventKind.USER_REQUEST), SNAP) is None
    assert client.calls == []


# ---------------------------------------------------------------- layered


def layered(reply: str = GOOD_REPLY) -> tuple[LayeredInterpreter, FakeModelClient]:
    llm, client = model(reply)
    return LayeredInterpreter([RuleInterpreter((SPLIT_RULE,)), similarity(), llm]), client


def test_confident_rule_answers_without_the_model() -> None:
    interpreter, client = layered()
    result = interpreter.interpret(request("run C used split s-3"), SNAP)
    assert result is not None
    assert result.findings[0].claim == "uses split s-3"
    assert result.notes == ("answered by rules",)
    assert result.usage == Usage()
    assert result.model is None
    assert client.calls == []


def test_confident_similarity_answers_without_the_model() -> None:
    interpreter, client = layered()
    result = interpreter.interpret(request("could you also include GraphMask"), SNAP)
    assert result is not None
    assert result.notes == ("answered by similarity",)
    assert client.calls == []


def test_model_consulted_only_when_cheaper_layers_are_unsure() -> None:
    interpreter, client = layered()
    result = interpreter.interpret(request("maybe something else"), SNAP)
    assert result is not None
    assert len(client.calls) == 1
    assert result.findings[0].claim == "user wants GNNExplainer added"
    assert result.notes == ("answered by model",)
    assert result.model == "fake-model-1"
    assert not result.usage.is_zero


def test_no_confident_layer_falls_back_to_the_best() -> None:
    interpreter, _ = layered(reply='{"findings": []}')
    result = interpreter.interpret(request("maybe something else"), SNAP)
    assert result is not None
    assert result.findings[0].claim in {"user wants a model added", "user wants to stop"}
    assert result.notes[-1] == "no layer was confident; best was similarity"
    assert not result.usage.is_zero


def test_rejected_model_reply_is_noted_and_charged() -> None:
    interpreter, _ = layered(reply="not json")
    result = interpreter.interpret(request("maybe something else"), SNAP)
    assert result is not None
    assert result.notes[0].startswith("rejected malformed reply")
    assert not result.usage.is_zero


def test_layered_identity() -> None:
    interpreter, _ = layered()
    assert interpreter.name == "layered"
    assert interpreter.version == "1|rules@1,similarity@1+fake-embedder-1,model@1+fake/fake-model-1"
    assert EventKind.TIMER in interpreter.subscriptions


def test_layers_skip_unsubscribed_kinds_and_declines() -> None:
    llm, client = model(GOOD_REPLY)
    interpreter = LayeredInterpreter([llm])
    assert interpreter.interpret(event(EventKind.TIMER, name="deadline"), SNAP) is None
    assert interpreter.interpret(event(EventKind.USER_REQUEST), SNAP) is None
    assert client.calls == []


def test_layered_needs_layers() -> None:
    with pytest.raises(ValueError, match="at least one"):
        LayeredInterpreter([])
