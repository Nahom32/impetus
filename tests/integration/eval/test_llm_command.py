"""impetus eval --llm: record once, then replay without live calls."""

from pathlib import Path

import pytest

from impetus.runtime.cli import main

MODEL = "tests.integration.eval.fake_llm:make/scripted-1"
EMBEDDER = "tests.integration.eval.fake_llm:make_embedder/embed-1"


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(["eval", "--llm", *argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_record_then_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    common = [
        "--model",
        MODEL,
        "--embedder",
        EMBEDDER,
        "--repeat",
        "1",
        "--levels",
        "1,2,3",
        "--cassettes",
        str(tmp_path / "cassettes"),
    ]
    first = tmp_path / "first.md"
    code, out, err = run(capsys, *common, "--record", "--output", str(first))
    assert (code, err) == (0, ""), err
    assert "live call(s)" in out
    assert not out.endswith("(0 live call(s))\n")
    assert sorted(p.name for p in (tmp_path / "cassettes").iterdir()) == [
        "embeddings__tests.integration.eval.fake_llm_make_embedder__embed-1.json",
        "tests.integration.eval.fake_llm_make__scripted-1.json",
    ]

    second = tmp_path / "second.md"
    code, out, _ = run(capsys, *common, "--output", str(second))
    assert code == 0
    assert out.endswith("(0 live call(s))\n")
    report = second.read_text()
    assert "### Level 1: interpreter" in report
    assert "### Level 2: world" in report
    assert "### Level 3: planner" in report
    assert (tmp_path / "second-runs.json").exists()
    assert report.replace("| 0 |", "|").count("Live calls") == 1


def test_replaying_without_a_recording_says_what_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(
        capsys,
        "--model",
        MODEL,
        "--embedder",
        "none",
        "--levels",
        "1",
        "--repeat",
        "1",
        "--cassettes",
        str(tmp_path / "empty"),
        "--output",
        str(tmp_path / "r.md"),
    )
    assert code == 1
    assert "run with --record" in err
    assert not (tmp_path / "r.md").exists()


def test_bad_model_names(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "--model", "no-slash", "--cassettes", str(tmp_path))
    assert code == 2
    assert "PROVIDER/MODEL" in err


def test_env_files_are_read_without_overriding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from impetus.runtime.cli import _load_env

    env = tmp_path / ".env"
    env.write_text('# keys\nexport ASI_API_KEY="from-file"\nOTHER=x\n')
    monkeypatch.delenv("ASI_API_KEY", raising=False)
    monkeypatch.setenv("OTHER", "already")
    _load_env(env)
    import os

    assert os.environ["ASI_API_KEY"] == "from-file"
    assert os.environ["OTHER"] == "already"
