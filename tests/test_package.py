"""Smoke tests: the package and every module import cleanly."""

import importlib

import pytest

import impetus
from impetus.runtime.cli import main

MODULES = [
    "core",
    "events",
    "store",
    "motives",
    "capabilities",
    "arbiter",
    "commitment",
    "execution",
    "trace",
    "runtime",
]


def test_version() -> None:
    assert impetus.__version__ == "0.1.0"


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name: str) -> None:
    module = importlib.import_module(f"impetus.{name}")
    assert module.__doc__


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_cli_no_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "usage: impetus" in capsys.readouterr().out
