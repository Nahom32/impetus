"""impetus.plugin re-exports what plugins need and defines nothing itself."""

import inspect
import types

import impetus.plugin as plugin
from impetus.version import API_VERSION


def test_every_public_name_is_listed_and_importable() -> None:
    public = {name for name in vars(plugin) if not name.startswith("_")}
    assert public == set(plugin.__all__)
    for name in plugin.__all__:
        assert getattr(plugin, name) is not None


def test_it_only_re_exports() -> None:
    for name in plugin.__all__:
        value = getattr(plugin, name)
        if inspect.isclass(value) or inspect.isfunction(value):
            assert value.__module__ != "impetus.plugin", name
    defined = [
        name
        for name, value in vars(plugin).items()
        if isinstance(value, type | types.FunctionType) and value.__module__ == "impetus.plugin"
    ]
    assert defined == []


def test_the_api_version_is_semantic() -> None:
    assert plugin.API_VERSION == API_VERSION
    major, minor = (int(part) for part in API_VERSION.split("."))
    assert (major, minor) >= (1, 0)


def test_what_the_tasklist_promised_is_there() -> None:
    promised = {
        "Host",
        "HostJob",
        "Brief",
        "HostExecutor",
        "Executor",
        "JobRecord",
        "JobStatus",
        "Report",
        "UserRequest",
        "Observation",
        "Cancellation",
        "Callback",
        "DomainPack",
        "Skill",
        "ModelSettings",
    }
    assert promised <= set(plugin.__all__)
