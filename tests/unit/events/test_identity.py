from datetime import timedelta
from types import MappingProxyType

import pytest

from impetus.events.identity import canonical, event_id_for, provenance, stable_event_id
from tests.factories import NOW


def test_canonical_is_order_independent() -> None:
    assert canonical({"b": 1, "a": [1, 2]}) == canonical({"a": (1, 2), "b": 1})
    assert canonical({"s": frozenset({"y", "x"})}) == canonical({"s": {"x", "y"}})


def test_canonical_handles_times_and_proxies() -> None:
    assert canonical(NOW) == f'"{NOW.isoformat()}"'
    assert canonical(MappingProxyType({"a": 1})) == '{"a":1}'


def test_canonical_refuses_unserializable_values() -> None:
    with pytest.raises(TypeError):
        canonical(object())
    with pytest.raises(ValueError, match="stable key"):
        canonical(float("nan"))


def test_stable_id_is_deterministic() -> None:
    first = stable_event_id("executor", "attempt-1", "succeeded")
    assert first == stable_event_id("executor", "attempt-1", "succeeded")
    assert first.startswith("evt_")
    assert len(first) == len("evt_") + 32


@pytest.mark.parametrize(
    ("source", "key"),
    [("timer", ("attempt-1", "succeeded")), ("executor", ("attempt-1", "failed"))],
)
def test_stable_id_depends_on_source_and_key(source: str, key: tuple[str, ...]) -> None:
    assert stable_event_id(source, *key) != stable_event_id("executor", "attempt-1", "succeeded")


def test_stable_id_does_not_confuse_key_boundaries() -> None:
    assert stable_event_id("s", "ab", "c") != stable_event_id("s", "a", "bc")


def test_stable_id_requires_source_and_key() -> None:
    with pytest.raises(ValueError, match="source"):
        stable_event_id(" ", "k")
    with pytest.raises(ValueError, match="key"):
        stable_event_id("s")


def test_external_ref_takes_precedence_over_content() -> None:
    by_ref = event_id_for("slack", "msg-1", "hello")
    assert by_ref == event_id_for("slack", "msg-1", "different text")
    assert by_ref != event_id_for("slack", None, "hello")


def test_ref_and_content_keys_do_not_collide() -> None:
    assert event_id_for("s", "x") != event_id_for("s", None, "x")


def test_content_key_is_stable() -> None:
    assert event_id_for("s", None, "hello", 1) == event_id_for("s", None, "hello", 1)


def test_no_identity_gives_a_fresh_id() -> None:
    assert event_id_for("s", None) != event_id_for("s", None)


def test_provenance() -> None:
    later = NOW + timedelta(seconds=1)
    prov = provenance("slack", later, "msg-1")
    assert (prov.source, prov.received_at, prov.external_ref) == ("slack", later, "msg-1")
