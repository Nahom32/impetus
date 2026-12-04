"""impetus run and impetus reconcile, end to end on a SQLite file."""

from datetime import timedelta
from pathlib import Path

import pytest

from impetus.runtime.cli import main
from tests.factories import NOW

CONFIG = f"""
[agent]
store = "impetus.db"
simulated_time = {NOW.isoformat()}

[[objectives]]
id = "obj_compare"
outcome = "compare three explainers"
principal = "alice"
budget = {{ gpu_hours = 10 }}

[executor]
kind = "simulated"
latency_minutes = 30
cost = {{ gpu_hours = 1 }}

[domain]
pack = "tests.integration.runtime.sample_domain:pack"
"""

INPUTS = (
    '{"type": "user_request", "principal": "alice", "text": "validate runs",'
    ' "objective_id": "obj_compare", "message_id": "m1"}\n'
)


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    (tmp_path / "agent.toml").write_text(CONFIG)
    (tmp_path / "inputs.jsonl").write_text(INPUTS)
    return tmp_path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_run_until_idle_delivers_and_leaves_a_trace(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = str(workdir / "agent.toml")
    code, out, err = run(
        capsys, "run", "--config", config, "--inputs", str(workdir / "inputs.jsonl"), "--until-idle"
    )
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0] == (
        "reconciled: 0 sent, 0 already with the executor, 0 refused,"
        " 0 results recovered, 0 lost, 0 still running"
    )
    assert lines[1].startswith(
        "2026-01-01 12:00 UTC  user_request 'validate runs'  -> dispatch goal_"
    )
    assert "progress  -> wait" in lines[2]
    end = NOW + timedelta(minutes=30)
    assert lines[3].startswith(f"{end:%Y-%m-%d %H:%M} UTC  outcome goal_")
    assert lines[3].endswith(
        "deliver obj_compare: every goal of obj_compare is finished; delivering"
    )

    code, out, _ = run(capsys, "trace", "--db", str(workdir / "impetus.db"), "decisions")
    assert code == 0
    assert len(out.splitlines()) == 4  # dispatch, wait, dispatch (found done), deliver


def test_run_without_waiting_leaves_work_for_reconcile(
    workdir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = str(workdir / "agent.toml")
    code, out, _ = run(capsys, "run", "--config", config, "--inputs", str(workdir / "inputs.jsonl"))
    assert code == 0
    assert "dispatch goal_" in out

    # A new process starts a fresh simulator, which knows nothing of the job.
    code, out, _ = run(capsys, "reconcile", "--config", config)
    assert code == 0
    assert out.splitlines()[0] == (
        "reconciled: 0 sent, 0 already with the executor, 0 refused,"
        " 0 results recovered, 1 lost, 0 still running"
    )
    assert "outcome goal_" in out
    assert "failed" in out


def test_configuration_and_input_errors(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "run", "--config", str(workdir / "missing.toml"))
    assert code == 2
    assert "no configuration at" in err

    (workdir / "bad.jsonl").write_text('{"type": "email"}\n')
    code, _, err = run(
        capsys,
        "run",
        "--config",
        str(workdir / "agent.toml"),
        "--inputs",
        str(workdir / "bad.jsonl"),
    )
    assert code == 2
    assert "line 1.type must be" in err

    code, _, err = run(capsys, "reconcile", "--config", str(workdir / "missing.toml"))
    assert code == 2


def test_reconcile_without_an_executor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agent.toml").write_text('[agent]\nstore = "impetus.db"\n')
    code, out, _ = run(capsys, "reconcile", "--config", str(tmp_path / "agent.toml"))
    assert (code, out) == (0, "no executor is configured; nothing to reconcile\n")
