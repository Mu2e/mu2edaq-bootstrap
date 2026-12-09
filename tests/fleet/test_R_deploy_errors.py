"""Stream R-FIX: deploy never reports an internal error as exit 1 (review fleet-tools-9).

main() caught only UsageError, PreconditionError, Aborted and interrupts. An OSError from
RunDir.create (unwritable runs_dir) or a RunError from a torn journal line or a malformed
meta.json ended in a traceback with exit 1, which deploy's table defines as "some targets
blocked, skipped or with a warning". They are now exit 3 with one line (and the JSON error
document with --json).
"""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def test_a_torn_journal_is_exit_3_not_1(fleet):
    r = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert r.rc == 0, r
    run = fleet.last_run()
    journal = run / "journal.jsonl"
    data = journal.read_bytes()
    journal.write_bytes(data[:-25])
    r = fleet.deploy("rollback", "--run", run.name, "--yes")
    assert r.rc == 3 and "Traceback" not in r.err and "malformed journal record" in r.err, r
    r = fleet.deploy("rollback", "--run", run.name, "--yes", "--json")
    assert r.rc == 3 and json.loads(r.out)["exit_code"] == 3, r
    r = fleet.deploy("show-run", run.name)
    assert r.rc == 3 and "Traceback" not in r.err, r


def test_an_unwritable_runs_dir_is_exit_3(fleet, tmp_path):
    ro = tmp_path / "ro"
    ro.mkdir()
    os.chmod(str(ro), 0o555)
    try:
        r = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16",
                         env={"MU2EDAQ_DOTFILES_RUNS_DIR": str(ro / "runs")})
    finally:
        os.chmod(str(ro), 0o755)
    assert r.rc == 3 and "Traceback" not in r.err and "run directory" in r.err, r
