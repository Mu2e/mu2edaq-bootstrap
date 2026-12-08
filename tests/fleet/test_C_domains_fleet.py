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
    assert discovery["mode"] == "root" and [a["login"] for a in discovery["attempts"]] == ["mu2edaq", "mu2eshift",
                                                                                             "root"]
    assert fleet.statuses()["mu2etem@%s" % W07] == "installed"
