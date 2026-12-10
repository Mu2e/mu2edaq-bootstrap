"""H-11: the root path is tried only after auth_denied; never after a timeout or a dead jump, never for a class
without root in its access order. The path used is recorded."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR1, MGR2, MGR3 = "mu2e-mgr-01.fnal.gov", "mu2e-mgr-02.fnal.gov", "mu2e-mgr-03.fnal.gov"
CALO, W05, W07 = "mu2e-calo-08.fnal.gov", "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-07.fnal.gov"
GW1 = "g2gateway01.fnal.gov"


def topology():
    return {
        # mgr class [login, root]: mu2etrk may not log in, root may
        MGR1: {"logins": ["mu2edaq", "root"], "accounts": {"mu2etrk": {"uid": 47001}}},
        # mgr class, but the host does not answer: no root attempt either
        MGR2: {"reach": "timeout", "accounts": {"mu2etrk": {"uid": 47001}}},
        # mc2 class [login]: nobody may log in, and root is not in the class's access order
        CALO: {"logins": [], "accounts": {"mu2ecalo": {"uid": 47003}}},
        GW1: {"logins": ["mu2edaq", "mu2eshift"]},
        # mc1-worker [login, root] behind a jump host that does not exist: jump_down, no root attempt
        W07: {"via": ["g2gateway02.fnal.gov"], "logins": ["mu2edaq", "root"], "accounts": {"mu2etem": {"uid": 48100}}},
        # mc1-worker reached through g2gateway01: mu2etem denied, root works
        W05: {"via": [GW1], "logins": ["mu2edaq", "mu2eshift", "root"], "accounts": {"mu2etem": {"uid": 48100}}},
    }


#: The order before the user decision of 2026-12-09 (login first everywhere): H-11's fallback rule (the next mode
#: only after auth_denied) is proven in the login -> root direction with it, and in the root -> login direction with
#: the repository's root-first order below.
LOGIN_FIRST = ("{mgr: [login, root], mc1-worker: [login, root], mc2: [login], mc1-console: [login], "
               "mc1-gateway: [login], gateway: [login], teststand: [login]}")


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path, hosts=topology(), inventory_jumps={W07: "g2gateway02.fnal.gov"})
    f.env["MU2EDAQ_DOTFILES_ACCESS_ORDER"] = LOGIN_FIRST
    yield f
    f.close()


@pytest.fixture
def root_first(tmp_path):
    hosts = topology()
    # mgr class, root denied to the operator: login is the fallback
    hosts[MGR3] = {"logins": ["mu2edaq", "mu2etrk"], "accounts": {"mu2etrk": {"uid": 47001}}}
    f = cfleet.CFleet(tmp_path, hosts=hosts, inventory_jumps={W07: "g2gateway02.fnal.gov"},
                      extra_inventory={MGR3: "DAQ Control"})
    yield f
    f.close()


def test_root_fallback_only_after_auth_denied(fleet):
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-mgr-02,mu2ecalo@mu2e-calo-08,mu2etem@mu2e-mc1-worker-07,"
                          "mu2etem@mu2e-mc1-worker-05")
    assert result.rc == 1, result  # blocked targets, no failures
    run = fleet.last_run()
    data = cfleet.CFleet.result(run)
    by_target = {t["target"]: t for t in data["targets"]}
    assert by_target["mu2etrk@%s" % MGR1]["status"] == "installed"
    assert by_target["mu2etrk@%s" % MGR1]["access"] == "root"
    assert by_target["mu2etem@%s" % W05]["status"] == "installed" and by_target["mu2etem@%s" % W05]["access"] == "root"
    assert (by_target["mu2etrk@%s" % MGR2]["status"], by_target["mu2etrk@%s" % MGR2]["code"]) == ("blocked",
                                                                                                 "E_UNREACHABLE")
    assert "timeout" in by_target["mu2etrk@%s" % MGR2]["detail"]
    assert (by_target["mu2etem@%s" % W07]["status"], by_target["mu2etem@%s" % W07]["code"]) == ("blocked",
                                                                                               "E_UNREACHABLE")
    assert "jump_down" in by_target["mu2etem@%s" % W07]["detail"]
    assert (by_target["mu2ecalo@%s" % CALO]["status"], by_target["mu2ecalo@%s" % CALO]["code"]) == ("blocked",
                                                                                                   "E_AUTH_DENIED")

    exits = fleet.ssh_exits()
    root_hosts = sorted({e["host"] for e in exits if e["user"] == "root"})
    assert root_hosts == [W05, MGR1]
    assert [e["user"] for e in exits if e["host"] == MGR2] == ["mu2edaq"]  # one probe, then nothing
    assert [e["user"] for e in exits if e["host"] == W07] == ["mu2edaq"]
    assert sorted(e["user"] for e in exits if e["host"] == CALO) == ["mu2ecalo", "mu2edaq", "mu2eshift"]
    assert all(e["result"] in ("timeout",) for e in exits if e["host"] == MGR2)

    records = fleet.journal(run)
    steps = {(r["step"], r["target"]): r for r in records if r["event"] == "step"}
    install = steps[("install", "mu2etrk@%s" % MGR1)]
    assert install["access"] == "root" and install["outcome"] == "installed"
    pre = steps[("pre-state", "mu2etrk@%s" % MGR1)]
    assert [(a["mode"], a["reach"]) for a in pre["attempts"]] == [("login", "auth_denied"), ("root", "ok")]
    disc = {r["host"]: r for r in records if r["event"] == "discovery"}
    assert disc[MGR2]["reach"] == "timeout" and [a["login"] for a in disc[MGR2]["attempts"]] == ["mu2edaq"]
    assert disc[W07]["reach"] == "jump_down"
    assert disc[CALO]["reach"] == "auth_denied"


def test_access_login_never_uses_root(fleet):
    result = fleet.deploy("install", "--yes", "--access", "login", "--version", "v0.9.0", "--targets",
                          "mu2etrk@mu2e-mgr-01")
    assert result.rc == 1, result
    data = cfleet.CFleet.result(fleet.last_run())
    (target,) = data["targets"]
    assert target["status"] == "blocked" and target["code"] == "E_AUTH_DENIED"
    assert not [e for e in fleet.ssh_exits() if e["user"] == "root"]


def test_root_first_default_falls_back_to_login_only_after_auth_denied(root_first):
    """The repository's config/fleet.yaml (user decision 2026-12-09): [root, login] for mgr and mc1-worker. Root
    is tried first; login only after root was denied, never after a timeout or a dead jump; mc2 is
    [login, root] (2026-12-10)."""
    fleet = root_first
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-mgr-02,mu2etrk@mu2e-mgr-03,mu2ecalo@mu2e-calo-08,"
                          "mu2etem@mu2e-mc1-worker-07,mu2etem@mu2e-mc1-worker-05")
    assert result.rc == 1, result
    run = fleet.last_run()
    by_target = {t["target"]: t for t in cfleet.CFleet.result(run)["targets"]}
    assert (by_target["mu2etrk@%s" % MGR1]["status"], by_target["mu2etrk@%s" % MGR1]["access"]) == ("installed",
                                                                                                    "root")
    assert (by_target["mu2etem@%s" % W05]["status"], by_target["mu2etem@%s" % W05]["access"]) == ("installed",
                                                                                                  "root")
    assert (by_target["mu2etrk@%s" % MGR3]["status"], by_target["mu2etrk@%s" % MGR3]["access"]) == ("installed",
                                                                                                    "login")
    assert by_target["mu2etrk@%s" % MGR2]["code"] == "E_UNREACHABLE" and "timeout" in by_target[
        "mu2etrk@%s" % MGR2]["detail"]
    assert by_target["mu2etem@%s" % W07]["code"] == "E_UNREACHABLE" and "jump_down" in by_target[
        "mu2etem@%s" % W07]["detail"]
    assert by_target["mu2ecalo@%s" % CALO]["code"] == "E_AUTH_DENIED"

    exits = fleet.ssh_exits()
    assert [e["user"] for e in exits if e["host"] == MGR2] == ["root"]  # a timeout: no login attempt
    assert [e["user"] for e in exits if e["host"] == W07] == ["root"]  # a dead jump: no login attempt
    assert {e["user"] for e in exits if e["host"] in (MGR1, W05)} == {"root"}  # root worked: never a login
    assert sorted(e["user"] for e in exits if e["host"] == CALO) == ["mu2ecalo", "mu2edaq", "mu2eshift", "root"]
    # mgr-03: root denied once (discovery), then login; later steps start with login (no denied root per step)
    assert [(e["user"], e["result"]) for e in exits if e["host"] == MGR3][:2] == [("root", "auth_denied"),
                                                                                  ("mu2edaq", "ok")]
    assert [e["user"] for e in exits if e["host"] == MGR3].count("root") == 1

    records = fleet.journal(run)
    disc = {r["host"]: r for r in records if r["event"] == "discovery"}
    assert [(a["mode"], a["reach"]) for a in disc[MGR3]["attempts"]] == [("root", "auth_denied"), ("login", "ok")]
    assert [(a["mode"], a["reach"]) for a in disc[MGR1]["attempts"]] == [("root", "ok")]
    steps = {(r["step"], r["target"]): r for r in records if r["event"] == "step"}
    assert [(a["mode"], a["reach"]) for a in steps[("pre-state", "mu2etrk@%s" % MGR3)]["attempts"]] == [
        ("login", "ok")]
