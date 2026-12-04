from impetus.core.budget import Usage
from impetus.core.protocols import Embedder, ModelClient
from tests.fakes import FakeEmbedder, FakeModelClient


def test_fake_model_client() -> None:
    client = FakeModelClient(reply=lambda p: p.upper())
    assert isinstance(client, ModelClient)
    reply = client.complete("two words")
    assert reply.text == "TWO WORDS"
    assert reply.model == "fake-model-1"
    assert reply.usage == Usage(model_tokens=2)
    assert client.calls == ["two words"]
    assert FakeModelClient.always("x").complete("anything").text == "x"


def test_fake_embedder() -> None:
    embedder = FakeEmbedder({"a": [1.0, 0.0]})
    assert isinstance(embedder, Embedder)
    known, unknown, other = embedder.embed(["a", "b", "c"])
    assert known == [1.0, 0.0]
    assert sum(x * y for x, y in zip(unknown, known, strict=False)) == 0
    assert unknown != other
