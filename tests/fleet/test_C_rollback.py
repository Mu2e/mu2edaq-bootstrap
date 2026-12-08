"""H-13: rollback --run ID walks the run's journal in reverse: install --version <before> where a release was
installed before, uninstall --restore <backup> where legacy files were displaced; a canary can be rolled back."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, TRK, W05, W16 = ("mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-mc1-worker-05.fnal.gov",
                      "mu2e-mc1-worker-16.fnal.gov")
LEGACY = "# legacy .bashrc (install-login.sh)\nexport PATH=$HOME/bin:$PATH\n"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def test_rollback_restores_the_previous_state_in_reverse_order(fleet):
    legacy_home = fleet.home(MGR, "mu2etrk")
    (legacy_home / ".bashrc").write_text(LEGACY)
    first = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                         "mu2etem@mu2e-mc1-worker-16,mu2etem@mu2e-mc1-worker-05")
    assert first.rc == 0, first

    upgrade = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--targets",
                           "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-trk-01,mu2etem@mu2e-mc1-worker-16,mu2etem@mu2e-mc1-worker-05")
    assert upgrade.rc == 0, upgrade
    upgrade_run = fleet.last_run()
    assert (legacy_home / ".bashrc").read_text().startswith(cfleet.HEADER)
    installs = [r for r in fleet.journal(upgrade_run) if r["event"] == "step" and r["step"] == "install"]
    assert len(installs) == 3

    fleet.clear_logs()
    back = fleet.deploy("rollback", "--run", upgrade_run.name, "--yes")
    assert back.rc == 0, back
    rollback_run = fleet.last_run()
    statuses = fleet.statuses(rollback_run)
    assert statuses == {"mu2etem@%s" % W05: "rolled-back", "mu2etem@%s" % W16: "rolled-back",
                        "mu2etrk@%s" % MGR: "rolled-back"}
    # the legacy home: uninstalled and the displaced files restored
    assert (legacy_home / ".bashrc").read_text() == LEGACY
    assert not (legacy_home / ".mu2edaq" / "current").exists()
    # the upgraded homes: back at v0.9.0 through install --version v0.9.0 --allow-downgrade
    for host in (W05, W16):
        assert fleet.installed(host, "mu2etem")["version"] == "v0.9.0"
    downgrades = fleet.stub_calls("install")
    assert len(downgrades) == 2
    for call in downgrades:
        argv = call["argv"]
        assert argv[argv.index("--version") + 1] == "v0.9.0" and "--allow-downgrade" in argv
        assert argv[argv.index("--on-drift") + 1] == "backup"
    (uninstall,) = fleet.stub_calls("uninstall")
    assert uninstall["argv"][:2] == ["uninstall", "--restore"] and uninstall["host"] == MGR

    steps = [r for r in fleet.journal(rollback_run) if r["event"] == "step" and r["step"] == "rollback"]
    source = [r["source_seq"] for r in steps]
    assert source == sorted(source, reverse=True), "the journal was not walked in reverse"
    assert [r["target"] for r in steps] == [r["target"] for r in reversed(installs)]
    by_target = {r["target"]: r for r in steps}
    assert by_target["mu2etrk@%s" % MGR]["action"] == "uninstall" and by_target["mu2etrk@%s" % MGR]["restore"]
    assert by_target["mu2etem@%s" % W16]["action"] == "install"
    assert by_target["mu2etem@%s" % W16]["access"] == "root"  # the path the install used
    history = (fleet.home(W16, "mu2etem") / ".mu2edaq" / "state" / "history.log").read_text().splitlines()
    assert [line.split()[1] for line in history] == ["install", "install", "install"]
    meta = cfleet.CFleet.result(rollback_run)
    assert meta["command"] == "rollback"


def test_rollback_dry_run_changes_nothing(fleet):
    upgrade = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert upgrade.rc == 0, upgrade
    fleet.clear_logs()
    dry = fleet.deploy("rollback", "--run", fleet.last_run().name, "--dry-run")
    assert dry.rc == 0, dry
    assert fleet.statuses() == {"mu2etem@%s" % W16: "would-rollback"}
    assert fleet.stub_calls() == []
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.1"


def test_canary_pauses_and_a_rollback_decision_undoes_it(fleet):
    legacy_home = fleet.home(W16, "mu2etem")
    (legacy_home / ".bashrc").write_text(LEGACY)
    canary = fleet.deploy("canary", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert canary.rc == 5, canary  # paused, waiting for the operator
    run = fleet.last_run()
    state = cfleet.json.loads((run / "canary.json").read_text())
    assert state["state"] == "paused" and state["install_exit"] == 0
    assert "Canary checklist" in canary.out and "--decision go|no-go|rollback" in canary.out
    assert (legacy_home / ".bashrc").read_text().startswith(cfleet.HEADER)

    decided = fleet.deploy("canary", "--resume", run.name, "--decision", "rollback")
    assert decided.rc == 0, decided
    assert (legacy_home / ".bashrc").read_text() == LEGACY
    assert cfleet.json.loads((run / "canary.json").read_text())["state"] == "rollback"
    assert fleet.journal(run)[-1]["event"] == "decision"
    assert fleet.deploy("canary", "--resume", run.name, "--decision", "go").rc == 64  # no longer paused


def test_canary_go_and_no_go(fleet):
    canary = fleet.deploy("canary", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-05")
    assert canary.rc == 5, canary
    assert fleet.deploy("canary", "--resume", fleet.last_run().name, "--decision", "go").rc == 0
    assert fleet.installed(W05, "mu2etem")["version"] == "v0.9.0"
    canary = fleet.deploy("canary", "--yes", "--version", "v0.9.1", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert canary.rc == 5, canary
    assert fleet.deploy("canary", "--resume", fleet.last_run().name, "--decision", "no-go").rc == 4
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.1"  # no-go stops the rollout, changes nothing
