"""H-08 on the fake fleet: the NFS server and its clients are one home domain; a separate home that only looks like
it is split off by the member verification and installed on its own; a copied home-id is flagged."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, TRK, TRK2, W07 = ("mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-trk-02.fnal.gov",
                       "mu2e-mc1-worker-07.fnal.gov")
INODE = 1342177408


def topology():
    nfs = dict(cfleet.NFS_HOME)
    return {
        MGR: {"logins": ["mu2edaq", "mu2etrk", "root"], "accounts": {"mu2etrk": {"uid": 47001,
                                                                                  "fs": {"inode": INODE}}}},
        TRK: {"fs": nfs, "accounts": {"mu2etrk": {"uid": 47001, "fs": dict(nfs, inode=INODE)}}},
        # an impostor: its own directory (store), but findmnt and stat make it look like mgr-01's NFS home
        TRK2: {"accounts": {"mu2etrk": {"uid": 47001, "store": "impostor", "fs": dict(nfs, inode=INODE)}}},
        "g2gateway01.fnal.gov": {"logins": ["mu2edaq", "mu2eshift"]},
        # the probe accounts cannot log in here, root can: every account gets its own (self) view
        W07: {"via": ["g2gateway01.fnal.gov"], "logins": ["root"], "accounts": {"mu2etem": {"uid": 48100}}},
    }


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path, hosts=topology(), extra_inventory={TRK2: "Tracker"})
    yield f
    f.close()


def test_nfs_domain_and_a_mistaken_grouping_that_is_split(fleet):
    assert fleet.home(TRK, "mu2etrk") == fleet.home(MGR, "mu2etrk")
    assert fleet.home(TRK2, "mu2etrk") != fleet.home(MGR, "mu2etrk")
    plan = fleet.deploy("plan", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01,mu2e-trk-0[12]", "--accounts",
                        "mu2etrk")
    assert plan.rc == 0, plan
    domains = json.loads((fleet.last_run() / "plan.json").read_text())["domains"]
    assert len(domains) == 1
    assert domains[0]["members"] == [MGR, TRK, TRK2] and domains[0]["primary"] == MGR
    assert domains[0]["id"] == "mu2etrk:fs:%s:%d:mu2etrk" % (MGR, INODE)

    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01,mu2e-trk-0[12]",
                          "--accounts", "mu2etrk")
    assert result.rc == 0, result
    statuses = fleet.statuses()
    assert statuses == {"mu2etrk@%s" % MGR: "installed", "mu2etrk@%s" % TRK: "verified",
                        "mu2etrk@%s" % TRK2: "installed"}
    assert sorted(c["host"] for c in fleet.stub_calls("install")) == [MGR, TRK2]
    records = fleet.journal(fleet.last_run())
    split = [r for r in records if r["event"] == "step" and r["step"] == "split"]
    assert len(split) == 1 and split[0]["target"] == "mu2etrk@%s" % TRK2 and split[0]["code"] == "W_HOME_ID_CONFLICT"
    result_json = json.loads((fleet.last_run() / "result.json").read_text())
    trk2 = next(t for t in result_json["targets"] if t["target"] == "mu2etrk@%s" % TRK2)
    assert trk2["role"] == "primary" and trk2["domain"].startswith("D1.")
    for host in (MGR, TRK2):
        assert fleet.installed(host, "mu2etrk")["version"] == "v0.9.0"
    # the impostor now has its own home-id: a second run groups by marker views where it can and is a no-op
    fleet.clear_logs()
    again = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01,mu2e-trk-0[12]",
                         "--accounts", "mu2etrk")
    assert again.rc == 0, again
    assert fleet.stub_calls("install") == []
    assert set(fleet.statuses().values()) <= {"current", "verified"}


def test_a_copied_home_id_is_flagged_and_not_used(fleet):
    home = fleet.home(W07, "mu2etem")
    state = home / ".mu2edaq" / "state"
    state.mkdir(parents=True)
    (state / "home-id").write_text("uuid=0b6ad7f6-3c55-4d0a-9e43-2f7b1c9d8e01\nhost=mu2e-mc1-worker-05.fnal.gov\n"
                                   "path=%s\ninode=12345\ncreated=2026-12-01T00:00:00Z\n" % home)
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--hosts", "mu2e-mc1-worker-07", "--accounts",
                          "mu2etem")
    assert result.rc == 0, result
    plan = json.loads((fleet.last_run() / "plan.json").read_text())
    (domain,) = plan["domains"]
    assert domain["flags"] == ["copied-marker@%s" % W07]
    assert domain["kind"] == "local" and domain["id"].startswith("mu2etem:fs:%s:" % W07)
    discovery = plan["discovery"][W07]
    # mc1-worker is root first (user decision 2026-12-09): no login attempt before it
    assert discovery["mode"] == "root" and [a["login"] for a in discovery["attempts"]] == ["root"]
    assert fleet.statuses()["mu2etem@%s" % W07] == "installed"


# ---- the ssh class follows the home domain (INTERFACES 13, 17.1; contract 1.6 (report)) -----------------------
GW, DGW = "mu2egateway01.fnal.gov", "mu2edaq-gateway01.fnal.gov"


def _mixed_topology():
    nfs = dict(cfleet.NFS_HOME)
    acct = {"mu2etrk": {"uid": 47001, "fs": dict(nfs, inode=INODE)}, "mu2edcs": {"uid": 47002, "fs": dict(nfs)}}
    return {
        MGR: {"logins": ["mu2edaq", "mu2etrk", "mu2edcs", "root"],
              "accounts": {"mu2etrk": {"uid": 47001, "fs": {"inode": INODE}}, "mu2edcs": {"uid": 47002}}},
        TRK: {"fs": nfs, "accounts": dict(acct)},
        # mu2egateway01 mounts mgr-01's /home: class gateway, ssh class mc2 (captain 2026-12-09): one domain, fine
        GW: {"fs": nfs, "accounts": {"mu2edcs": {"uid": 47002, "fs": dict(nfs)}}},
        # a host of ssh class gateway on the same home: one install cannot serve it and mgr-01 (mc2)
        DGW: {"fs": nfs, "accounts": {"mu2etrk": {"uid": 47001, "fs": dict(nfs, inode=INODE)}}},
    }


@pytest.mark.parametrize("command", ["plan", "install", "sandbox"])
def test_a_domain_over_two_ssh_classes_is_refused(tmp_path, command):
    """Deploy refuses a home domain whose member hosts map to different ssh classes (E_DOMAIN_MIXED_SSH_CLASS on
    every member, the detail naming hosts and classes) and opens no session for it; the other domain of the run
    (mgr-01 and mu2egateway01, both mc2 since 2026-12-09) goes on."""
    f = cfleet.CFleet(tmp_path, hosts=_mixed_topology(), extra_inventory={GW: "Gateways", DGW: "Gateways"})
    try:
        args = [command, "--version", "v0.9.0", "--targets",
                "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-trk-01,mu2etrk@mu2edaq-gateway01,mu2edcs@mu2e-mgr-01,"
                "mu2edcs@mu2egateway01"]
        if command == "install":
            args.insert(1, "--yes")
        result = f.deploy(*args)
        assert result.rc == 1, result  # blocked targets: exit 1
        targets = {t["target"]: t for t in cfleet.CFleet.result(f.last_run())["targets"]}
        for host in (MGR, TRK, DGW):
            t = targets["mu2etrk@%s" % host]
            assert (t["status"], t["code"]) == ("blocked", "E_DOMAIN_MIXED_SSH_CLASS"), t
            assert "mu2e-mgr-01 mc2" in t["detail"] and "mu2edaq-gateway01 gateway" in t["detail"], t["detail"]
        ok = {"plan": "in-scope", "install": "installed", "sandbox": "passed"}[command]
        assert targets["mu2edcs@%s" % MGR]["status"] == ok, targets["mu2edcs@%s" % MGR]
        assert targets["mu2edcs@%s" % GW]["status"] in {"plan": ("in-scope",), "install": ("verified",),
                                                       "sandbox": ("passed",)}[command], targets["mu2edcs@%s" % GW]
        assert not [c for c in f.stub_calls() if "/mu2etrk" in c["home"]], "a session ran for the refused domain"
        plan = json.loads((f.last_run() / "plan.json").read_text())
        assert any(d["account"] == "mu2etrk" and len(d["members"]) == 3 for d in plan["domains"])
    finally:
        f.close()
