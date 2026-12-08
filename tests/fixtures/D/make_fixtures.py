#!/usr/bin/env python3
"""Generate the stream D offline fixtures: tests/fixtures/D/offline/{run1,run2}/raw/*.json.

run1 is a baseline across a small fleet that produces every matrix symbol (. u d x ~ N -), an NFS home domain
(mu2e-mgr-01 and its client mu2e-trk-01), the root path, a tag mismatch, a broken status and legacy material.
run2 is the same fleet after an update wave: updates applied, drift repaired, the jump host back, a host
removed from the selection and a new one added (for --compare).

The documents contain no person principal and no secret value (group principals only); H-17 builds its dirty
fixtures at run time instead. Usage: python3 tests/fixtures/D/make_fixtures.py [OUTDIR]  (default: offline/ here).
tests/unit/test_D_report.py checks that the committed files equal this generator's output.
"""

import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from d_helpers import clean_status, raw_record  # noqa: E402

V090, V091 = "v0.9.0", "v0.9.1"
C090, C091 = "1" * 40, "2" * 40
MGR, TRK, DCS = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-dcs-01.fnal.gov"
W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
TS, CALO, GW = "mu2edaq04.fnal.gov", "mu2e-calo-08.fnal.gov", "mu2egateway01.fnal.gov"
JUMP = "g2gateway01.fnal.gov"
NFS = {"fs_source": "%s:/home" % MGR, "fs_type": "nfs4"}
UUID_SHIFT = "0f1e2d3c-4b5a-4968-8776-655443322110"
CLASS = {MGR: "mgr", TRK: "mc2", DCS: "mc2", W05: "mc1-worker", W16: "mc1-worker", TS: "teststand", CALO: "mc2",
         GW: "gateway"}
GROUPS = {MGR: ["DAQ Control"], TRK: ["Tracker"], DCS: ["DCS"], W05: ["Farm MC1"], W16: ["Farm MC1"],
          TS: ["Test Stand"], CALO: ["Calorimeter"], GW: ["Gateways"]}
INODES = {"mu2edaq": 1342177401, "mu2eshift": 1342177402, "mu2etrk": 1342177403}


def status(host, account, version=V091, installed=True, nfs=False, **kw):
    commit = {V090: C090, V091: C091}.get(version, C091)
    doc = clean_status(host=host, account=account, version=version, commit=commit, installed=installed,
                       inode=INODES[account], **(NFS if nfs else {}))
    doc["host_class"] = CLASS[host]
    doc["uid"] = {"mu2edaq": 51937, "mu2eshift": 55438, "mu2etrk": 47001}[account]
    doc["home_stat"]["owner_uid"] = doc["uid"]
    doc["collected_at"] = "2026-12-08T15:10:00Z"
    for key, value in kw.items():
        doc[key] = value
    return doc


def rec(doc, host, account, **kw):
    kw.setdefault("groups", GROUPS[host])
    kw.setdefault("host_class", CLASS[host])
    if host in (W05, W16):
        kw.setdefault("jump", JUMP)
        kw.setdefault("jump_user", "mu2edaq")
    return raw_record(doc, host, account, **kw)


def shift_home_id(doc):
    doc["home_id"] = {"present": True, "valid": True, "uuid": UUID_SHIFT, "host": "mu2e-mgr-01",
                      "path": "/home/mu2eshift", "inode": INODES["mu2eshift"], "created": "20261201T120000Z"}
    return doc


def drift(doc):
    doc["integrity"]["status"] = "drift"
    doc["integrity"]["modified"] = [".bashrc"]
    doc["integrity"]["unexpected"] = [".mu2edaq/current/sh.d/99-local.sh"]
    return doc


def legacy_trk(doc):
    doc["legacy"]["files"] = [{"path": ".profile", "class": "hand-edited", "sha256": "a" * 64, "source": None,
                               "commit": None, "date": None},
                              {"path": ".bashrc", "class": "pristine", "sha256": "b" * 64,
                               "source": "mu2edaq-shifter-tools", "commit": "1b0cf3c", "date": "2026-10-28"}]
    doc["legacy"]["controlroom_block"] = [".bash_profile"]
    doc["secrets_scan"]["findings"] = 1
    doc["secrets_scan"]["files"] = [{"path": ".profile", "count": 1}]
    doc["kerberos"]["keytab"]["present"] = False
    doc["kerberos"]["keytab"]["files"] = []
    return doc


def run1():
    recs = []
    recs.append(rec(shift_home_id(status(MGR, "mu2eshift", V090)), MGR, "mu2eshift"))
    recs.append(rec(drift(status(MGR, "mu2edaq", V091)), MGR, "mu2edaq"))
    recs.append(rec(legacy_trk(status(MGR, "mu2etrk", installed=False)), MGR, "mu2etrk"))
    recs.append(rec(shift_home_id(status(TRK, "mu2eshift", V090, nfs=True)), TRK, "mu2eshift"))
    recs.append(rec(drift(status(TRK, "mu2edaq", V091, nfs=True)), TRK, "mu2edaq"))
    recs.append(rec(legacy_trk(status(TRK, "mu2etrk", installed=False, nfs=True)), TRK, "mu2etrk"))
    for account in ("mu2edaq", "mu2eshift", "mu2etrk"):
        recs.append(rec(None, W05, account, reach="jump_down", mode="login",
                        attempts=[{"mode": "login", "login": "mu2edaq", "reach": "jump_down", "rc": 255, "secs": 15.0}]))
    w16 = status(W16, "mu2edaq", V091)
    w16["home_stat"]["owner"] = "root"
    w16["home_stat"]["owner_uid"] = 0
    w16["home_stat"]["owner_ok"] = False
    recs.append(rec(w16, W16, "mu2edaq", mode="root",
                    attempts=[{"mode": "login", "login": "mu2edaq", "reach": "auth_denied", "rc": 255, "secs": 2.0},
                              {"mode": "root", "login": "root", "reach": "ok", "rc": 0, "secs": 3.0}]))
    for account in ("mu2eshift", "mu2etrk"):
        recs.append(rec(None, W16, account, absent=True, mode="root",
                        attempts=[{"mode": "root", "login": "root", "reach": "ok", "rc": 0, "secs": 3.0}]))
    for account in ("mu2edaq", "mu2eshift", "mu2etrk"):
        recs.append(rec(None, TS, account, reach="timeout",
                        attempts=[{"mode": "login", "login": "mu2edaq", "reach": "timeout", "rc": None, "secs": 30.0}]))
        recs.append(rec(None, CALO, account, reach="auth_denied",
                        attempts=[{"mode": "login", "login": account, "reach": "auth_denied", "rc": 255, "secs": 1.0}]))
    gw = status(GW, "mu2edaq", V091)
    gw["kerberos"]["k5login"]["malformed"] = 2
    gw["vault"]["token_file"] = True
    recs.append(rec(gw, GW, "mu2edaq"))
    mismatch = status(GW, "mu2eshift", V091)
    mismatch["commit"] = "3" * 40
    mismatch["clone"]["head"] = "3" * 40
    recs.append(rec(mismatch, GW, "mu2eshift"))
    recs.append(rec(None, GW, "mu2etrk", error="mu2edaq-dotfiles status printed invalid JSON (exit 2)"))
    return recs


def run2():
    recs = []
    recs.append(rec(shift_home_id(status(MGR, "mu2eshift", V091)), MGR, "mu2eshift"))
    recs.append(rec(status(MGR, "mu2edaq", V091), MGR, "mu2edaq"))
    recs.append(rec(legacy_trk(status(MGR, "mu2etrk", installed=False)), MGR, "mu2etrk"))
    recs.append(rec(shift_home_id(status(TRK, "mu2eshift", V091, nfs=True)), TRK, "mu2eshift"))
    recs.append(rec(status(TRK, "mu2edaq", V091, nfs=True), TRK, "mu2edaq"))
    recs.append(rec(legacy_trk(status(TRK, "mu2etrk", installed=False, nfs=True)), TRK, "mu2etrk"))
    recs.append(rec(status(W05, "mu2edaq", V091), W05, "mu2edaq"))
    recs.append(rec(status(W05, "mu2eshift", V091), W05, "mu2eshift"))
    recs.append(rec(None, W05, "mu2etrk", absent=True, mode="login",
                    attempts=[{"mode": "login", "login": "mu2edaq", "reach": "ok", "rc": 0, "secs": 2.0}]))
    w16 = status(W16, "mu2edaq", V091)
    recs.append(rec(w16, W16, "mu2edaq", mode="root",
                    attempts=[{"mode": "login", "login": "mu2edaq", "reach": "auth_denied", "rc": 255, "secs": 2.0},
                              {"mode": "root", "login": "root", "reach": "ok", "rc": 0, "secs": 3.0}]))
    for account in ("mu2eshift", "mu2etrk"):
        recs.append(rec(None, W16, account, absent=True, mode="root",
                        attempts=[{"mode": "root", "login": "root", "reach": "ok", "rc": 0, "secs": 3.0}]))
    for account in ("mu2edaq", "mu2eshift", "mu2etrk"):
        recs.append(rec(None, CALO, account, reach="auth_denied",
                        attempts=[{"mode": "login", "login": account, "reach": "auth_denied", "rc": 255, "secs": 1.0}]))
    gw = status(GW, "mu2edaq", V091)
    gw["kerberos"]["k5login"]["malformed"] = 2
    recs.append(rec(gw, GW, "mu2edaq"))
    recs.append(rec(status(GW, "mu2eshift", V091), GW, "mu2eshift"))
    recs.append(rec(status(GW, "mu2etrk", V091), GW, "mu2etrk"))
    recs.append(rec(status(DCS, "mu2edaq", V091, nfs=True), DCS, "mu2edaq"))
    return recs


def run_file(run_id):
    return {
        "schema": "mu2edaq-dotfiles/report-run/1",
        "id": run_id,
        "started_at": "2026-12-08T15:00:00Z",
        "finished_at": "2026-12-08T15:12:00Z",
        "mode": "fleet",
        "tool": "mu2edaq-dotfiles-report",
        "tool_version": "0.9.1",
        "collector_host": "operator",
        "checks": ["dotfiles", "home", "packages", "shells", "kerberos", "ssh", "git", "vault", "secrets", "network"],
        "fail_on": "warn",
        "access": "auto",
        "source": {"path": "/checkout", "version": "0.9.1", "files": 120, "sha256": "c" * 64},
        "from_dir": None,
        "compare": None,
        "interrupted": False,
        "warnings": [],
        "repo": {"url": "https://github.com/Mu2e/mu2edaq-bootstrap.git",
                 "latest": {"tag": V091, "commit": C091, "tag_object": "d" * 40},
                 "releases": [V090, V091], "error": None, "release_commits": [[V090, C090], [V091, C091]]},
        "inventory": {"source": "mu2e_daq.yaml", "sha256": "e" * 64, "hosts": 71, "overrides": [], "warnings": []},
    }


def write(outdir):
    outdir = Path(outdir)
    for name, records in (("run1", run1()), ("run2", run2())):
        raw = outdir / name / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        for old in raw.glob("*.json"):
            old.unlink()
        (raw / "_run.json").write_text(json.dumps(run_file("fixture-" + name), indent=2, sort_keys=True) + "\n")
        for record in records:
            (raw / ("%s.json" % record["key"])).write_text(json.dumps(copy.deepcopy(record), indent=2,
                                                                     sort_keys=True) + "\n")


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else HERE / "offline")
