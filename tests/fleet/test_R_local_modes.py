"""Stream R-FIX: deploy's local modes act only where and as whom they should (review fleet-tools-4,
fleet-tools-6).

4. A --local/--local-accounts run is rolled back, resumed or ingested on whichever host runs the
   command: the payload runs locally, the recorded host was only a label, so a rollback from a
   shared checkout on host B downgraded B's home and reported "rolled-back" for A. The run now
   records the uid as well, and rollback/--resume/ingest refuse (exit 3) on another host or uid
   unless --allow-other-host is given.
6. `install --local` took any current account: in a root shell it replaced /root's dotfiles, from
   a personal account that person's. --local now accepts only an account of config/accounts.yaml
   and never root (exit 64; --local-accounts is the root path).
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402
from helpers.fleet import on_host_env  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def _local_env(fleet, host, account):
    host_env = fleet.hosts[host]["env"]
    env = on_host_env(fleet.fleet_file, host, account, fleet.root)
    env.update(USER=account, LOGNAME=account, MU2EDAQ_PAYLOAD_PATH=host_env["MU2EDAQ_PAYLOAD_PATH"],
               MU2EDAQ_PAYLOAD_TMPDIR=host_env["MU2EDAQ_PAYLOAD_TMPDIR"])
    return env


def test_a_local_run_is_rolled_back_only_on_its_host(fleet):
    for host in (W16, W05):
        r = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@" + host.split(".")[0])
        assert r.rc == 0, r
    r = fleet.deploy("install", "--yes", "--local-accounts", "mu2etem", "--version", "v0.9.1",
                     env=_local_env(fleet, W16, "root"))
    assert r.rc == 0, r
    local_run = fleet.last_run()
    r = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--targets", "mu2etem@mu2e-mc1-worker-05")
    assert r.rc == 0, r
    # From worker-05: refused, nothing changes there.
    r = fleet.deploy("rollback", "--run", local_run.name, "--yes", env=_local_env(fleet, W05, "root"))
    assert r.rc == 3 and "was a --local run on %s" % W16 in r.err, r
    assert fleet.installed(W05, "mu2etem")["version"] == "v0.9.1"
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.1"
    # On its own host it rolls back.
    r = fleet.deploy("rollback", "--run", local_run.name, "--yes", env=_local_env(fleet, W16, "root"))
    assert r.rc == 0, r
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.0"


def test_install_local_refuses_root(fleet):
    r = fleet.deploy("install", "--yes", "--local", "--version", "v0.9.1", env=_local_env(fleet, W16, "root"))
    assert r.rc == 64 and "--local-accounts" in r.err, r
    assert fleet.installed(W16, "root") is None


def test_install_local_refuses_an_account_outside_accounts_yaml(fleet, monkeypatch, capsys):
    """A personal account (not in config/accounts.yaml) is refused before anything runs."""
    from mu2edaq_bootstrap import deploy
    monkeypatch.setenv("USER", "jdoe")
    monkeypatch.setenv("LOGNAME", "jdoe")
    rc = deploy.main(["install", "--yes", "--local", "--version", "v0.9.1", "--runs-dir", str(fleet.root / "runs-x")])
    assert rc == 64 and "config/accounts.yaml" in capsys.readouterr().err
