"""Run directories and the journal: ids, modes, append/replay numbering, divergence detection."""

import os
import stat

import pytest

from mu2edaq_bootstrap.journal import Journal, RunDir, RunError, new_run_id, read_journal, utc_compact, write_json


def mode(path):
    return stat.S_IMODE(os.stat(str(path)).st_mode)


def test_run_ids():
    run_id = new_run_id("install", "W1")
    assert RunDir.valid_id(run_id)
    assert run_id.split("-")[1:3] == ["install", "W1"]
    assert RunDir.valid_id(new_run_id("show-run"))
    for bad_wave in ("W 1", "x" * 17, "w/1", "a;b"):
        with pytest.raises(RunError):
            new_run_id("install", bad_wave)
    with pytest.raises(RunError):
        new_run_id("Install")
    assert len(utc_compact()) == 16 and utc_compact().endswith("Z")


def test_run_directory_and_file_modes(tmp_path):
    run = RunDir.create(tmp_path / "runs", "install")
    assert mode(tmp_path / "runs") == 0o700 and mode(run.path) == 0o700
    run.write("meta.json", {"a": 1})
    assert mode(run.file("meta.json")) == 0o600
    assert run.read("meta.json") == {"a": 1}
    run.write_bytes("tree.tar.gz", b"x")
    assert mode(run.file("tree.tar.gz")) == 0o600
    journal = run.journal()
    journal.write("run", command="install")
    assert mode(run.journal_path) == 0o600
    assert RunDir.open(run.id, tmp_path / "runs").path == run.path
    assert RunDir.open(str(run.path), tmp_path / "elsewhere").path == run.path
    with pytest.raises(RunError):
        RunDir.open("20261208T000000Z-install-0000", tmp_path / "runs")


def test_write_json_is_atomic_and_private(tmp_path):
    target = tmp_path / "x.json"
    write_json(target, {"b": [1, 2]})
    assert target.read_text().startswith("{") and mode(target) == 0o600
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]


def test_append_numbering_continues(tmp_path):
    path = tmp_path / "journal.jsonl"
    first = Journal(path)
    first.write("run", n=1)
    first.write("end", n=2)
    second = Journal(path)
    record = second.write("run", n=3)
    assert record["seq"] == 3
    assert [r["seq"] for r in read_journal(path)] == [1, 2, 3]
    assert all(r["t"].endswith("Z") for r in read_journal(path))


def test_replay_skips_recorded_records_and_returns_them(tmp_path):
    path = tmp_path / "journal.jsonl"
    original = Journal(path, replay=True)
    original.write("run", command="install")
    original.write("confirm", answer="yes")
    replay = Journal(path, replay=True)
    assert replay.replaying
    replay.write("run", command="install")
    recorded = replay.write("confirm", answer=None)
    assert recorded["answer"] == "yes"  # the operator's earlier answer, not the new value
    assert not replay.replaying
    replay.write("plan", targets=3)
    assert [r["event"] for r in read_journal(path)] == ["run", "confirm", "plan"]
    assert [r["seq"] for r in read_journal(path)] == [1, 2, 3]


def test_replay_divergence_is_an_error(tmp_path):
    path = tmp_path / "journal.jsonl"
    Journal(path, replay=True).write("run")
    with pytest.raises(RunError, match="diverged"):
        Journal(path, replay=True).write("plan")


def test_malformed_journal_is_reported(tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_text('{"seq": 1}\nnot json\n')
    with pytest.raises(RunError, match=":2:"):
        read_journal(path)
