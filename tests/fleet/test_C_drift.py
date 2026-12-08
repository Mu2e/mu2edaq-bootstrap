"""H-12: drift policies. A drifted home with --on-drift abort is blocked before any install session; backup and keep
are passed to the remote install, which backs the drifted file up or leaves it in place."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, W16 = "mu2e-mgr-01.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
TARGETS = ["--targets", "mu2etrk@mu2e-mgr-01,mu2etem@mu2e-mc1-worker-16"]
EDIT = "\n# hand edit after the install\nalias ll='ls -l'\n"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    first = f.deploy("install", "--yes", "--version", "v0.9.0", *TARGETS)
    assert first.rc == 0, first
    with open(str(f.home(MGR, "mu2etrk") / ".bashrc"), "a") as handle:
        handle.write(EDIT)
    f.clear_logs()
    yield f
    f.close()


def install_calls(fleet, host):
    return [c for c in fleet.stub_calls("install") if c["host"] == host]


def test_abort_blocks_the_drifted_home_and_installs_the_others(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.1", *TARGETS)
    assert result.rc == 1, result
    data = cfleet.CFleet.result(fleet.last_run())
    by_target = {t["target"]: t for t in data["targets"]}
    drifted = by_target["mu2etrk@%s" % MGR]
    assert (drifted["status"], drifted["code"]) == ("blocked", "W_DRIFT")
    assert ".bashrc" in drifted["detail"] and "--on-drift abort" in drifted["detail"]
    assert by_target["mu2etem@%s" % W16]["status"] == "installed"
    assert install_calls(fleet, MGR) == [], "an install session ran for a drifted home under --on-drift abort"
    assert not [r for r in fleet.journal(fleet.last_run()) if r["event"] == "session" and r["kind"] == "install"
                and r["host"] == MGR]
    home = fleet.home(MGR, "mu2etrk")
    assert (home / ".bashrc").read_text().endswith(EDIT)
    assert fleet.installed(MGR, "mu2etrk")["version"] == "v0.9.0"


def test_backup_moves_the_drifted_file_to_the_backups(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--on-drift", "backup", *TARGETS)
    assert result.rc == 0, result
    (call,) = install_calls(fleet, MGR)
    assert call["argv"][call["argv"].index("--on-drift") + 1] == "backup"
    home = fleet.home(MGR, "mu2etrk")
    assert fleet.installed(MGR, "mu2etrk")["version"] == "v0.9.1"
    assert (home / ".bashrc").read_text().startswith(cfleet.HEADER) and EDIT not in (home / ".bashrc").read_text()
    backups = list((home / ".mu2edaq" / "backups").glob("*/.bashrc"))
    assert len(backups) == 1 and backups[0].read_text().endswith(EDIT)
    step = next(r for r in fleet.journal(fleet.last_run()) if r["event"] == "step" and r["step"] == "install"
                and r["host"] == MGR)
    assert step["before"]["drift"] is True and step["after"]["backup"] == backups[0].parent.name


def test_keep_leaves_the_drifted_file_and_reports_the_drift(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--on-drift", "keep", *TARGETS)
    assert result.rc == 1, result  # installed, with the drift reported as a warning
    (call,) = install_calls(fleet, MGR)
    assert call["argv"][call["argv"].index("--on-drift") + 1] == "keep"
    home = fleet.home(MGR, "mu2etrk")
    assert (home / ".bashrc").read_text().endswith(EDIT)
    assert fleet.installed(MGR, "mu2etrk")["version"] == "v0.9.1"
    data = cfleet.CFleet.result(fleet.last_run())
    kept = next(t for t in data["targets"] if t["target"] == "mu2etrk@%s" % MGR)
    assert (kept["status"], kept["code"]) == ("installed", "W_DRIFT")


def test_policy_comes_from_the_environment_too(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.1", *TARGETS,
                          env={"MU2EDAQ_DOTFILES_ON_DRIFT": "backup"})
    assert result.rc == 0, result
    (call,) = install_calls(fleet, MGR)
    assert call["argv"][call["argv"].index("--on-drift") + 1] == "backup"
