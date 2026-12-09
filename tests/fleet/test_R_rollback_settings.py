"""Stream R-FIX: rollback acts with the settings and transports of the run it undoes (review
fleet-tools-3).

_op_rollback mapped --transport auto to git for every target and cmd_new_run built the rollback
from the CURRENT settings, although INTERFACES 14.4 says meta.json keeps a snapshot so that
rollback acts with the settings of the original run. A target whose install came through the
bundle (no route to the repository) then failed E_NETWORK, and a run made with another repo_url,
jump user or timeouts was undone with the defaults. Rollback now overlays the source run's
settings (explicit command-line options still win) and reuses each target's transport from the
source run's tasks.json.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

W16 = "mu2e-mc1-worker-16.fnal.gov"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def _transports(run):
    out = set()
    for tasks in sorted(run.glob("rounds/*/tasks.json")):
        for task in json.loads(tasks.read_text())["tasks"]:
            out |= {a for a in task["args"] if a.startswith("transport=")}
    return out


def test_rollback_reuses_the_bundle_transport_and_the_runs_settings(fleet, tmp_path):
    for version in ("v0.9.0", "v0.9.1"):
        r = fleet.deploy("install", "--yes", "--version", version, "--transport", "bundle",
                         "--targets", "mu2etem@mu2e-mc1-worker-16")
        assert r.rc == 0, r
    upgrade = fleet.last_run()
    assert _transports(upgrade) == {"transport=bundle"}
    # The repository the hosts would fetch from with git is gone for this command.
    r = fleet.deploy("rollback", "--run", upgrade.name, "--yes",
                     env={"MU2EDAQ_DOTFILES_REPO_URL": str(tmp_path / "no-such-repo")})
    assert r.rc == 0, r
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.0"
    assert _transports(fleet.last_run()) == {"transport=bundle"}
    meta = json.loads((fleet.last_run() / "meta.json").read_text())
    assert meta["settings"]["repo_url"] == str(fleet.repo), "the source run's repo_url"
