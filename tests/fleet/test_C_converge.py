"""H-10: deploy converges, and a second run is a no-op; journal and plan contents (fake fleet, stub installer)."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, TRK, DCS = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-dcs-01.fnal.gov"
W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
SELECT = ["--hosts", "mu2e-mgr-01,mu2e-trk-01,mu2e-dcs-01,mu2e-mc1-worker-05,mu2e-mc1-worker-16",
          "--accounts", "mu2etrk,mu2edcs,mu2etem"]


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def mode(path):
    return stat.S_IMODE(os.stat(str(path)).st_mode)


def test_install_converges_and_the_second_run_is_a_no_op(fleet):
    first = fleet.deploy("install", "--yes", "--version", "v0.9.0", *SELECT)
    assert first.rc == 0, first
    run1 = fleet.last_run()
    statuses = fleet.statuses(run1)
    assert statuses["mu2etrk@%s" % MGR] == "installed" and statuses["mu2etrk@%s" % TRK] == "verified"
    assert statuses["mu2edcs@%s" % MGR] == "installed" and statuses["mu2edcs@%s" % DCS] == "verified"
    assert statuses["mu2edcs@%s" % TRK] == "verified"
    assert statuses["mu2etem@%s" % W05] == statuses["mu2etem@%s" % W16] == "installed"
    assert statuses["mu2etem@%s" % MGR] == "absent"
    # one install per home: the NFS home of mu2etrk once (on mgr-01), each MC-1 local home once
    installs = fleet.stub_calls("install")
    assert sorted((c["host"], c["user"]) for c in installs) == sorted([
        (MGR, "mu2edcs"), (MGR, "mu2etrk"), (W05, "mu2etem"), (W16, "mu2etem")])
    for call in installs:
        argv = call["argv"]
        assert argv[:2] == ["install", "--version"] and argv[2] == "v0.9.0"
        assert {"--yes", "--json"} <= set(argv)
        assert argv[argv.index("--on-drift") + 1] == "abort"
        assert argv[argv.index("--deploy-run") + 1] == run1.name
        assert argv[argv.index("--trust-fingerprint") + 1] == cfleet.FPR
        assert call["rt"].endswith("/.mu2edaq/bootstrap/runtime")  # the clone's own tool runs the install
    for host, account in ((MGR, "mu2etrk"), (W05, "mu2etem"), (W16, "mu2etem")):
        info = fleet.installed(host, account)
        assert info["version"] == "v0.9.0" and info["deploy_run"] == run1.name
        clone = fleet.home(host, account) / ".mu2edaq" / "bootstrap"
        assert cfleet.git(clone, "rev-parse", "HEAD") == cfleet.git(fleet.repo, "rev-parse", "v0.9.0^{commit}")
    assert fleet.home(TRK, "mu2etrk") == fleet.home(MGR, "mu2etrk")  # one NFS home

    fleet.clear_logs()
    second = fleet.deploy("install", "--yes", "--version", "v0.9.0", *SELECT)
    assert second.rc == 0, second
    run2 = fleet.last_run()
    assert run2 != run1
    statuses = fleet.statuses(run2)
    assert {statuses["mu2etrk@%s" % MGR], statuses["mu2edcs@%s" % MGR], statuses["mu2etem@%s" % W05]} == {"current"}
    assert fleet.stub_calls("install") == [], "the second run installed again"
    assert not [p for p in (run2 / "rounds").iterdir() if p.name.endswith("-install")]
    # and the homes still carry the first run's release
    assert fleet.installed(MGR, "mu2etrk")["deploy_run"] == run1.name


def test_journal_and_plan_contents(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--wave", "W1", *SELECT)
    assert result.rc == 0, result
    run = fleet.last_run()
    assert "-install-W1-" in run.name
    assert mode(run) == 0o700
    for name in ("meta.json", "plan.json", "journal.jsonl", "result.json", "ssh_config", "tree.tar.gz"):
        assert mode(run / name) == 0o600, name

    records = fleet.journal(run)
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["t"].endswith("Z") for r in records)
    events = [r["event"] for r in records]
    assert events[:2] == ["run", "preflight"] and events[-1] == "end"
    assert events.index("plan") < events.index("confirm") < events.index("step")
    start = records[0]
    assert start["command"] == "install" and start["wave"] == "W1" and start["release"]["tag"] == "v0.9.0"
    checks = {c["check"]: c for c in records[1]["checks"]}
    assert checks["ticket"]["ok"] and checks["ticket"]["minutes"] > 60
    assert checks["release"]["commit"] == cfleet.git(fleet.repo, "rev-parse", "v0.9.0^{commit}")
    assert checks["trust"]["fingerprints"] == 1
    discovery = {r["host"]: r for r in records if r["event"] == "discovery"}
    assert set(discovery) == {MGR, TRK, DCS, W05, W16}
    # mgr is root first (user decision 2026-12-09): one root probe describes every account of the host
    assert discovery[MGR]["mode"] == "root" and discovery[MGR]["login"] == "root"
    sessions = [r for r in records if r["event"] == "session"]
    assert all({"round", "kind", "host", "login", "mode", "reach", "rc", "frames"} <= set(s) for s in sessions)
    steps = [(r["step"], r["target"], r["outcome"]) for r in records if r["event"] == "step"]
    assert ("install", "mu2etrk@%s" % MGR, "installed") in steps
    assert ("member-verify", "mu2etrk@%s" % TRK, "verified") in steps
    install = next(r for r in records if r["event"] == "step" and r["step"] == "install"
                   and r["target"] == "mu2etem@%s" % W16)
    assert install["access"] == "root" and install["before"]["installed"] is False
    assert install["after"]["version"] == "v0.9.0" and install["after"]["home_id"]
    assert records[-1]["exit_code"] == 0

    plan = json.loads((run / "plan.json").read_text())
    assert plan["schema"] == "mu2edaq-bootstrap/plan/1" and plan["run"] == run.name
    assert plan["release"]["tag"] == "v0.9.0"
    domains = {d["label"]: d for d in plan["domains"]}
    nfs = [d for d in domains.values() if d["account"] == "mu2etrk"]
    assert len(nfs) == 1 and nfs[0]["kind"] == "nfs" and nfs[0]["server"] == MGR
    assert nfs[0]["primary"] == MGR and nfs[0]["members"] == [MGR, TRK]
    targets = {t["target"]: t for t in plan["targets"]}
    assert targets["mu2etrk@%s" % TRK]["role"] == "member"
    assert targets["mu2etem@%s" % MGR]["status"] == "absent"
    meta = json.loads((run / "meta.json").read_text())
    assert meta["release"]["tag"] == "v0.9.0" and meta["trust"] == [cfleet.FPR]
    assert meta["settings"]["per_jump"] == 4 and meta["options"]["wave"] == "W1"
    result_json = json.loads((run / "result.json").read_text())
    assert result_json["exit_code"] == 0 and result_json["summary"]["by_status"]["installed"] == 4

    json_run = fleet.deploy("plan", "--json", "--version", "v0.9.0", *SELECT)
    assert json_run.rc == 0, json_run
    data = json_run.json()
    assert data["schema"] == "mu2edaq-bootstrap/deploy-result/1" and data["command"] == "plan"
    show = fleet.deploy("show-run", run.name)
    assert show.rc == 0 and "Exit 0" in show.out and "mu2etrk@mu2e-trk-01.fnal.gov" in show.out


def test_plan_is_read_only(fleet):
    homes = [fleet.home(MGR, "mu2etrk"), fleet.home(W16, "mu2etem")]
    before = [sorted(str(p) for p in home.rglob("*")) for home in homes]
    result = fleet.deploy("plan", "--version", "v0.9.0", *SELECT)
    assert result.rc == 0, result
    assert [sorted(str(p) for p in home.rglob("*")) for home in homes] == before
    assert fleet.stub_calls() == []
    assert "D1" in result.out and "primary" in result.out
