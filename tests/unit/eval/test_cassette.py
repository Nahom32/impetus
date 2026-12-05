from pathlib import Path

import pytest

from impetus.eval.llm.cassette import (
    Cassette,
    CassetteMissError,
    Mode,
    RecordedEmbedder,
    RecordedModel,
)
from impetus.eval.llm.stats import spread
from tests.fakes import FakeEmbedder, FakeModelClient


def test_recording_then_replaying_a_model(tmp_path: Path) -> None:
    path = tmp_path / "cassette.json"
    live = FakeModelClient(reply=lambda prompt: f"echo: {prompt}")
    recording = RecordedModel(
        Cassette.open(path), provider="fake", model="m", live=live, mode=Mode.RECORD
    )
    first = recording.complete("hello", system="be brief")
    again = recording.complete("hello", system="be brief")  # already on file: not paid for twice
    assert first == again
    assert (recording.tally.calls, recording.tally.live_calls) == (2, 1)
    assert len(live.calls) == 1
    recording._cassette.save()

    replay = RecordedModel(Cassette.open(path), provider="fake", model="m")
    assert replay.complete("hello", system="be brief") == first
    assert replay.tally.usage == first.usage
    with pytest.raises(CassetteMissError, match="run with --record"):
        replay.complete("something new")
    with pytest.raises(CassetteMissError):
        RecordedModel(Cassette.open(path), provider="fake", model="other").complete(
            "hello", system="be brief"
        )


def test_samples_keep_the_variation_between_live_calls(tmp_path: Path) -> None:
    replies = iter(["first", "second"])
    live = FakeModelClient(reply=lambda _: next(replies))
    cassette = Cassette.open(tmp_path / "c.json")
    for sample in (0, 1):
        RecordedModel(
            cassette, provider="fake", model="m", live=live, mode=Mode.RECORD, sample=sample
        ).complete("q")
    assert [
        RecordedModel(cassette, provider="fake", model="m", sample=s).complete("q").text
        for s in (0, 1)
    ] == [
        "first",
        "second",
    ]
    cassette.put("k", 2, {"late": True})  # first reached in a later sample
    assert (cassette.get("k", 0), cassette.get("k", 2)) == (None, {"late": True})
    with pytest.raises(ValueError, match="already recorded"):
        cassette.put("k", 2, {})


def test_recording_needs_a_live_client(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="live model"):
        RecordedModel(Cassette.open(tmp_path / "c.json"), provider="p", model="m", mode=Mode.RECORD)


def test_recording_then_replaying_embeddings(tmp_path: Path) -> None:
    path = tmp_path / "e.json"
    live = FakeEmbedder({"a": [1.0, 0.0], "b": [0.0, 1.0]})
    recording = RecordedEmbedder(Cassette.open(path), model="e", live=live, mode=Mode.RECORD)
    assert recording.embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    recording.embed(["a"])
    assert live.calls == ["a", "b"]  # "a" was not embedded twice
    recording._cassette.save()
    replay = RecordedEmbedder(Cassette.open(path), model="e")
    assert replay.embed(["b", "a"]) == [[0.0, 1.0], [1.0, 0.0]]
    with pytest.raises(CassetteMissError):
        replay.embed(["c"])


def test_a_cassette_of_another_format_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "old.json"
    path.write_text('{"format": 0, "entries": {}}')
    with pytest.raises(ValueError, match="format-1"):
        Cassette.open(path)


def test_spread() -> None:
    s = spread([1.0, 2.0, 3.0])
    assert (s.n, s.mean, s.low, s.high) == (3, 2.0, 1.0, 3.0)
    assert str(s) == "2 ± 1 (n=3, 1 to 3)"
    assert str(spread([5.0])) == "5"
    with pytest.raises(ValueError, match="no values"):
        spread([])


def test_pruning_drops_replies_nothing_asked_for(tmp_path: Path) -> None:
    cassette = Cassette.open(tmp_path / "c.json")
    cassette.put("asked", 0, {"a": 1})
    cassette.put("asked", 1, {"a": 2})
    cassette.put("stale", 0, {"b": 1})
    cassette.used.clear()
    cassette.get("asked", 0)
    assert cassette.prune() == 2
    assert cassette.entries == {"asked": [{"a": 1}]}


def test_live_calls_stop_at_the_token_cap(tmp_path: Path) -> None:
    from impetus.eval.llm.cassette import LiveBudgetExceededError, LiveLimit

    limit = LiveLimit(tokens=5)
    model = RecordedModel(
        Cassette.open(tmp_path / "c.json"),
        provider="fake",
        model="m",
        live=FakeModelClient.always("ok"),
        mode=Mode.RECORD,
        limit=limit,
    )
    model.complete("one two three four five six")  # six tokens: now over the cap
    assert limit.spent == 6
    model.complete("one two three four five six")  # already recorded: no live call
    with pytest.raises(LiveBudgetExceededError, match="used 6 of the 5 tokens allowed"):
        model.complete("something new")
    assert model.tally.live_calls == 1
