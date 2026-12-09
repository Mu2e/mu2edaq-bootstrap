"""mu2edaq-dotfiles-report end to end against the fake fleet (tests/fakes): ssh fan-out, root and login access,
jump hosts, --local, and the read-only (H-16) and no-principal/no-secret (H-17) guarantees.

Every payload runs in the fake hosts' sandboxes (MU2EDAQ_PAYLOAD_TMPDIR) with the fakes first on its PATH
(MU2EDAQ_PAYLOAD_PATH); the staged status is the contract-following stub of tests/fixtures/D/stub-tree; the
release repository is a local git repository; the operator HOME is under tmp_path. Nothing leaves the machine.
"""

import json
import os
import secrets
import shutil
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402

from helpers.fleet import fleet_env, load_fleet, on_host_env, sandbox_home, write_fleet  # noqa: E402
from helpers.shims import read_shim_log, shim_environment  # noqa: E402

pytestmark = pytest.mark.shell

MGR, TRK, GW = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "g2gateway01.fnal.gov"
W05, TS = "mu2e-mc1-worker-05.fnal.gov", "mu2edaq04.fnal.gov"
UIDS = {"mu2edaq": 51937, "mu2eshift": 55438, "mu2etrk": 47001}
ALL3 = {a: {"uid": u} for a, u in UIDS.items()}
GROUP_PRINCIPAL = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
CHECKS = "dotfiles,home,packages,shells,kerberos,ssh,git,vault,secrets"  # no network probes


def make_fleet(tmp_path, gateway_reach="ok", w05_accounts=None, host_env=None, extra_hosts=None):
    root = tmp_path / "fleet-root"
    hosts = {
        MGR: {"logins": ["mu2edaq", "mu2eshift", "mu2etrk", "root"], "accounts": ALL3,
              "fs": {"source": "/dev/mapper/almalinux-home", "fstype": "xfs", "target": "/home"}},
        TRK: {"logins": ["mu2edaq", "mu2eshift", "mu2etrk", "root"], "accounts": ALL3,
              "fs": {"source": "%s:/home" % MGR, "fstype": "nfs4", "target": "/home"}},
        GW: {"logins": ["mu2edaq", "mu2eshift"], "reach": gateway_reach,
             "accounts": {"mu2edaq": {"uid": 51937}, "mu2eshift": {"uid": 55438}}},
        W05: {"via": [GW], "logins": ["mu2edaq", "mu2eshift", "root"],
              "accounts": {"mu2edaq": {"uid": 51937}, "mu2eshift": {"uid": 55438}}},
        TS: {"reach": "timeout"},
    }
    hosts[W05]["accounts"].update(w05_accounts or {})
    for fqdn, env in (host_env or {}).items():
        hosts[fqdn]["env"] = dict(env)
    for fqdn, (spec, _group) in (extra_hosts or {}).items():
        hosts[fqdn] = spec
    fleet_file = write_fleet(tmp_path / "fleet.yaml", d.fleet_topology(hosts, root=root))
    inventory = d.write_inventory(tmp_path / "mu2e_daq.yaml", [
        (MGR, "DAQ Control", None), (TRK, "Tracker", None), (W05, "Farm MC1", GW), (TS, "Test Stand", None)]
        + [(fqdn, group, None) for fqdn, (_spec, group) in sorted((extra_hosts or {}).items())])
    release, commits = d.release_repo(tmp_path / "release")
    fleet = load_fleet(fleet_file, root)
    for host in fleet.hosts.values():
        fleet.ensure_host(host)  # every sandbox exists before the snapshots
    env = shim_environment(tmp_path / "shim.log")
    env.update(fleet_env(fleet_file, root))
    control = d.short_tmpdir()
    env = d.operator_env(tmp_path, env, {
        "MU2EDAQ_DOTFILES_REPO_URL": str(release),
        "MU2EDAQ_DOTFILES_CONTROL_DIR": str(control / "cm"),
        "MU2EDAQ_DOTFILES_CONNECT_TIMEOUT": "5",
        "MU2EDAQ_DOTFILES_VERIFY_TIMEOUT": "60",
    })
    return types.SimpleNamespace(tmp=tmp_path, root=root, file=fleet_file, inventory=inventory, env=env,
                                 commits=commits, control=control, log=tmp_path / "shim.log")


@pytest.fixture
def fleet(tmp_path):
    f = make_fleet(tmp_path)
    yield f
    shutil.rmtree(str(f.control), ignore_errors=True)


def run(f, *args, out="out"):
    argv = ["--inventory", f.inventory, "--source", d.STUB_TREE, "--exclude-hosts", "g2gateway02"]
    if out:
        argv += ["--out", f.tmp / out]
    rc, stdout, stderr = d.run_report(argv + list(args), f.env)
    doc = json.loads((f.tmp / out / "report.json").read_text()) if out else None
    return rc, stdout, stderr, doc


def targets(doc):
    return {t["key"]: t for t in doc["targets"]}


def cells(doc):
    return {row["group"]: row["cells"] for row in doc["summary"]["matrix"]["rows"]}


def home(f, host, account):
    return sandbox_home(f.file, host, account, f.root)


def check_raw_statuses(f, out="out"):
    schema = d.schema("status-v1")
    count = 0
    for path in sorted((f.tmp / out / "raw").glob("*@*.json")):
        status = json.loads(path.read_text())["status"]
        if status is not None:
            count += 1
            assert d.jsonschema_lite.validate(status, schema) == [], path.name
    return count


def test_root_mode_fleet_report(fleet):
    rc, stdout, stderr, doc = run(fleet, "--access", "root", "--accounts", "mu2edaq,mu2eshift,mu2etrk", "--checks",
                                  CHECKS)
    assert rc == 3, stderr  # the test stand is down and g2gateway01 has no root login: incomplete coverage
    assert d.validate(doc, "fleet-report-v1") == []
    assert check_raw_statuses(fleet) == 8
    t = targets(doc)
    for host in (MGR, TRK):
        for account in UIDS:
            assert t["%s@%s" % (account, host)]["collected"], (account, host)
            assert t["%s@%s" % (account, host)]["collector"] == {"via": "ssh", "mode": "root", "run": doc["run"]["id"]}
    assert t["mu2etrk@%s" % W05]["absent"] and t["mu2etrk@%s" % W05]["symbol"] == "-"
    assert t["mu2edaq@%s" % W05]["collected"]
    assert t["mu2edaq@%s" % TS]["reach"] == "timeout"
    assert t["mu2edaq@%s" % GW]["reach"] == "auth_denied" and t["mu2edaq@%s" % GW]["symbol"] == "N"
    matrix = cells(doc)
    assert matrix["DAQ Control"] == {"mu2edaq": "u", "mu2eshift": "u", "mu2etrk": "u"}  # never installed
    assert matrix["Farm MC1"] == {"mu2edaq": "u", "mu2eshift": "u", "mu2etrk": "-"}
    assert matrix["Test Stand"] == {"mu2edaq": "x", "mu2eshift": "x", "mu2etrk": "x"}
    assert matrix["MC1 Gateways"] == {"mu2edaq": "N", "mu2eshift": "N", "mu2etrk": "N"}
    # mgr-01 exports /home to trk-01: one NFS home domain per account, primary = the NFS server
    nfs = [x for x in doc["domains"] if x["members"] == [MGR, TRK]]
    assert sorted(x["account"] for x in nfs) == sorted(UIDS)
    assert all(x["kind"] == "nfs" and x["primary"] == MGR and x["server"] == MGR for x in nfs)
    assert "I_SHARED_HOME" in [i["code"] for i in t["mu2eshift@%s" % TRK]["issues"]]
    hosts = {h["fqdn"]: h for h in doc["hosts"]}
    assert hosts[MGR]["reach"] == "ok" and hosts[MGR]["via"] == "root" and hosts[MGR]["tools"]
    assert hosts[W05]["accounts_absent"] == ["mu2etrk"]
    assert hosts[TS]["reach"] == "timeout"
    assert doc["repo"]["latest"]["tag"] == "v0.9.1" and doc["repo"]["latest"]["commit"] == fleet.commits["v0.9.1"]
    # the sessions: one per host as root (G2 has no root login), the worker through mu2edaq@g2gateway01
    ssh_calls = [c["argv"] for c in read_shim_log(fleet.log, cmd="ssh")]
    sessions = [argv for argv in ssh_calls if argv and argv[-1] == "exec /bin/sh -s"]
    assert all(argv[0] == "-F" for argv in sessions)
    # host facts: ssh -V on 3 hosts; besides, the pacer's master probe resolves the jump hop's ControlPath with
    # ssh -G (contract 1.7: no connection; a jumped session counts on the jump host unless a master carries it)
    others = [argv for argv in ssh_calls if argv not in sessions]
    assert [argv for argv in others if argv[0] != "-G"] == [["-V"]] * 3
    assert all(argv[-3:] == ["-l", "mu2edaq", GW] for argv in others if argv[0] == "-G")
    to_worker = [argv for argv in sessions if "root@%s" % W05 in argv]
    assert to_worker and to_worker[0][2:4] == ["-J", "mu2edaq@%s" % GW]
    assert sorted(argv[-2] for argv in sessions) == sorted("root@%s" % h for h in (GW, MGR, TRK, TS, W05))
    # the text summary is the same as report.txt
    assert stdout == (fleet.tmp / "out" / "report.txt").read_text()


def test_login_mode_one_account_per_host(fleet):
    rc, stdout, stderr, doc = run(fleet, "--access", "login", "--accounts", "mu2eshift", "--hosts",
                                  "mu2e-mgr-01,mu2e-trk-01,mu2e-mc1-worker-05", "--checks", CHECKS)
    assert rc in (0, 1), stderr
    t = targets(doc)
    assert sorted(t) == ["mu2eshift@%s" % h for h in sorted((MGR, TRK, W05))]
    for key, target in t.items():
        assert target["collected"] and target["collector"]["mode"] == "login", key
        assert [a["login"] for a in target["access"]] == ["mu2eshift"]
    ssh_calls = [c["argv"] for c in read_shim_log(fleet.log, cmd="ssh")]
    assert not [argv for argv in ssh_calls if any(a.startswith("root@") for a in argv)]
    assert check_raw_statuses(fleet) == 3


def test_missing_homes_with_the_real_staged_status(tmp_path):
    """Live baseline (2026-12-09, root via runuser on mu2e-mc1-worker-05): mu2ecrv and mu2ecr01..06 are in getent
    without a home; the staged status died (exit 4, nothing on stdout) and the report said E_TOOL_BROKEN. With this
    tree's real status staged (--source REPO, not D's stub), the status describes the missing home (exit 4, a
    schema-valid document) and the report gives I_NO_HOME where accounts.yaml does not expect the account on the
    class (mu2ecrv: mgr only) and E_HOME_MISSING where it does (mu2ebatch: mc1-worker); the account with a home is
    unaffected, and no home is created."""
    f = make_fleet(tmp_path, w05_accounts={"mu2ecrv": {"uid": 48300, "home_exists": False},
                                           "mu2ebatch": {"uid": 48200, "home_exists": False}})
    try:
        argv = ["--inventory", f.inventory, "--source", d.REPO, "--exclude-hosts", "g2gateway02", "--out",
                f.tmp / "out", "--access", "root", "--hosts", "mu2e-mc1-worker-05", "--accounts",
                "mu2ecrv,mu2ebatch,mu2eshift", "--checks", CHECKS]
        rc, _stdout, stderr = d.run_report(argv, f.env)
        doc = json.loads((f.tmp / "out" / "report.json").read_text())
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)
    assert rc == 2, stderr  # E_HOME_MISSING is an error
    assert d.validate(doc, "fleet-report-v1") == []
    t = targets(doc)
    crv, batch, shift = (t["%s@%s" % (a, W05)] for a in ("mu2ecrv", "mu2ebatch", "mu2eshift"))
    assert [i["code"] for i in crv["issues"]] == ["I_NO_HOME"] and crv["symbol"] == "-", crv
    assert [i["code"] for i in batch["issues"]] == ["E_HOME_MISSING"] and batch["symbol"] == "x", batch
    assert crv["collected"] and batch["collected"] and shift["collected"]
    assert "E_TOOL_BROKEN" not in [i["code"] for i in shift["issues"]] and shift["symbol"] == "u"
    schema = d.schema("status-v1")
    for account in ("mu2ecrv", "mu2ebatch"):
        record = json.loads((f.tmp / "out" / "raw" / ("%s@%s.json" % (account, W05))).read_text())
        assert record["status_rc"] == 4 and record["error"] is None, record
        assert d.jsonschema_lite.validate(record["status"], schema) == []
        assert record["status"]["home_stat"]["exists"] is False and record["status"]["issues"] == []
        assert not home(f, W05, account).exists(), "%s: the report created the home" % account
    assert "home directory does not exist" not in stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="root enters a mode 0000 directory")
def test_a_home_the_account_cannot_enter_with_the_real_staged_status(tmp_path):
    """The MC-1 provisioning bug: /home/<acct> root:root 0750, which the account cannot enter (here: owner root
    through the fleet's stat, mode 0000). The staged status died ("cannot enter", exit 4) and the report said
    E_TOOL_BROKEN; with this tree's real status the target is collected (status_rc 4, enterable false) and gets
    E_HOME_NOT_OWNED and E_HOME_NOT_WRITABLE only."""
    f = make_fleet(tmp_path, w05_accounts={"mu2etem": {"uid": 48100, "owner": "root", "mode": "0000"}})
    tem = home(f, W05, "mu2etem")
    try:
        argv = ["--inventory", f.inventory, "--source", d.REPO, "--exclude-hosts", "g2gateway02", "--out",
                f.tmp / "out", "--access", "root", "--targets", "mu2etem@mu2e-mc1-worker-05,mu2eshift@mu2e-mc1-worker-05",
                "--checks", CHECKS]
        rc, _stdout, stderr = d.run_report(argv, f.env)
        doc = json.loads((f.tmp / "out" / "report.json").read_text())
        assert oct(tem.stat().st_mode & 0o777) == "0o0", "the home stayed as it was"
    finally:
        os.chmod(str(tem), 0o755)
        shutil.rmtree(str(f.control), ignore_errors=True)
    assert rc == 2, stderr
    assert d.validate(doc, "fleet-report-v1") == []
    t = targets(doc)["mu2etem@%s" % W05]
    assert t["collected"] and t["symbol"] == "x", t
    assert [i["code"] for i in t["issues"]] == ["E_HOME_NOT_OWNED", "E_HOME_NOT_WRITABLE"], t["issues"]
    assert "cannot even be entered" in t["issues"][1]["detail"]
    record = json.loads((f.tmp / "out" / "raw" / ("mu2etem@%s.json" % W05)).read_text())
    assert record["status_rc"] == 4 and record["error"] is None
    assert d.jsonschema_lite.validate(record["status"], d.schema("status-v1")) == []
    hs = record["status"]["home_stat"]
    assert (hs["exists"], hs["enterable"], hs["owner"], hs["owner_ok"], hs["mode"]) == (True, False, "root", False,
                                                                                       "0000"), hs
    shift = targets(doc)["mu2eshift@%s" % W05]
    assert shift["collected"] and "E_TOOL_BROKEN" not in [i["code"] for i in shift["issues"]]


def test_vault_unreachable_names_the_reason_per_host(tmp_path):
    """Live baseline: Vault "ok" on mu2e-mgr-01 (the server) and "unreachable" from the other hosts, with nothing to
    tell a firewall from DNS or TLS trust. The network check now records curl's exit status per host
    (vault.reason, vault.curl_rc), the host record and the HTML carry it, and W_VAULT_UNREACHABLE's detail and hint
    name it: here refused on mu2e-trk-01, tls on mu2e-mc1-worker-05."""
    f = make_fleet(tmp_path, host_env={MGR: {"SHIM_CURL_RC": "0"}, TRK: {"SHIM_CURL_RC": "7"},
                                       W05: {"SHIM_CURL_RC": "60"}})
    try:
        argv = ["--inventory", f.inventory, "--source", d.REPO, "--exclude-hosts", "g2gateway02", "--out",
                f.tmp / "out", "--access", "root", "--hosts", "mu2e-mgr-01,mu2e-trk-01,mu2e-mc1-worker-05",
                "--accounts", "mu2eshift", "--checks", CHECKS + ",network"]
        rc, _stdout, stderr = d.run_report(argv, f.env)
        doc = json.loads((f.tmp / "out" / "report.json").read_text())
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)
    assert rc in (1, 2), stderr
    assert d.validate(doc, "fleet-report-v1") == []
    hosts = {h["fqdn"]: h for h in doc["hosts"]}
    vault = "https://mu2e-mgr-01.fnal.gov:8200"
    assert hosts[MGR]["vault"] == {"addr": vault, "health": "ok", "reason": None, "curl_rc": None}
    assert hosts[TRK]["vault"] == {"addr": vault, "health": "unreachable", "reason": "refused", "curl_rc": 7}
    assert hosts[W05]["vault"] == {"addr": vault, "health": "unreachable", "reason": "tls", "curl_rc": 60}
    t = targets(doc)

    def vault_issue(host):
        found = [i for i in t["mu2eshift@%s" % host]["issues"] if i["code"] == "W_VAULT_UNREACHABLE"]
        return found[0] if found else None

    assert vault_issue(MGR) is None
    assert vault_issue(TRK)["detail"] == "%s not reachable from mu2e-trk-01: refused (curl exit 7)" % vault
    assert "Port 8200/tcp on mu2e-mgr-01.fnal.gov" in vault_issue(TRK)["hint"]
    assert "firewalld" in vault_issue(TRK)["hint"]
    assert vault_issue(W05)["detail"].endswith(": tls (curl exit 60)")
    assert "update-ca-trust" in vault_issue(W05)["hint"]
    html = (f.tmp / "out" / "report.html").read_text()
    assert "unreachable (refused)" in html and "unreachable (tls)" in html


def test_a_home_domain_over_two_ssh_classes_is_flagged(tmp_path):
    """The report flags a home domain whose member hosts map to different ssh classes (W_DOMAIN_MIXED_SSH_CLASS on
    every member; deploy refuses it): mu2edaq-gateway01 (ssh class gateway) on mgr-01's /home (mc2). mu2egateway01
    on the same home is ssh class mc2 since the captain's decision of 2026-12-09 and is not flagged."""
    nfs = {"source": "%s:/home" % MGR, "fstype": "nfs4", "target": "/home"}
    gw1, dgw = "mu2egateway01.fnal.gov", "mu2edaq-gateway01.fnal.gov"
    f = make_fleet(tmp_path, extra_hosts={
        gw1: ({"logins": ["mu2edaq", "mu2eshift"], "fs": nfs, "accounts": {"mu2edaq": {"uid": 51937}}}, "Gateways"),
        dgw: ({"logins": ["mu2edaq", "mu2eshift", "mu2etrk"], "fs": nfs, "accounts": {"mu2etrk": {"uid": 47001}}},
              "Gateways")})
    try:
        rc, _stdout, stderr, doc = run(f, "--targets", ",".join(
            ["mu2edaq@%s" % h for h in ("mu2e-mgr-01", "mu2e-trk-01", "mu2egateway01")]
            + ["mu2etrk@%s" % h for h in ("mu2e-mgr-01", "mu2e-trk-01", "mu2edaq-gateway01")]), "--checks", CHECKS)
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)
    t = targets(doc)
    assert rc in (1, 2), [(k, v["reach"], v["issues"][:1]) for k, v in t.items() if not v["collected"]]
    assert d.validate(doc, "fleet-report-v1") == []

    def mixed(key):
        return [i for i in t[key]["issues"] if i["code"] == "W_DOMAIN_MIXED_SSH_CLASS"]

    for host in (MGR, TRK, dgw):
        found = mixed("mu2etrk@%s" % host)
        assert len(found) == 1 and found[0]["severity"] == "warn", (host, t["mu2etrk@%s" % host]["issues"])
        assert "mu2e-mgr-01 mc2" in found[0]["detail"] and "mu2edaq-gateway01 gateway" in found[0]["detail"]
    for host in (MGR, TRK, gw1):
        assert not mixed("mu2edaq@%s" % host), host
    domains = {x["account"]: x for x in doc["domains"] if len(x["members"]) > 1}
    assert domains["mu2edaq"]["members"] == sorted([MGR, TRK, gw1])
    assert domains["mu2etrk"]["members"] == sorted([MGR, TRK, dgw])


def test_jump_host_down(tmp_path):
    f = make_fleet(tmp_path, gateway_reach="timeout")
    try:
        rc, stdout, stderr, doc = run(f, "--access", "login", "--hosts", "mu2e-mc1-worker-05", "--accounts",
                                      "mu2edaq,mu2eshift", "--checks", CHECKS)
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)
    assert rc == 3, stderr
    t = targets(doc)
    for account in ("mu2edaq", "mu2eshift"):
        target = t["%s@%s" % (account, W05)]
        assert (target["reach"], target["symbol"]) == ("jump_down", "~")
        assert target["issues"][0]["code"] == "E_UNREACHABLE" and GW in target["issues"][0]["detail"]
    assert cells(doc)["Farm MC1"] == {"mu2edaq": "~", "mu2eshift": "~"}
    # the probe found the jump dead: no second session (an ssh -G of the master probe makes no connection)
    assert len([c for c in read_shim_log(f.log, cmd="ssh") if c["argv"][0] != "-G"]) == 1
    assert "jump down" in stdout


def test_local_mode_on_a_fleet_host(fleet):
    env = dict(fleet.env)
    env.update(on_host_env(fleet.file, MGR, "mu2eshift", fleet.root))
    env["MU2EDAQ_PAYLOAD_PATH"] = "%s:/usr/sbin:/usr/bin:/sbin:/bin" % d.FAKES_BIN
    env["MU2EDAQ_PAYLOAD_TMPDIR"] = str(load_fleet(fleet.file, fleet.root).tmp_dir(load_fleet(
        fleet.file, fleet.root).require_host(MGR)))
    env["HOME"] = fleet.env["HOME"]  # the operator's settings home; the account home comes from getent
    out = fleet.tmp / "local"
    rc, stdout, stderr = d.run_report(["--local", "--inventory", fleet.inventory, "--source", d.STUB_TREE,
                                       "--checks", CHECKS, "--out", out], env)
    assert rc in (0, 1), stderr
    doc = json.loads((out / "report.json").read_text())
    assert d.validate(doc, "fleet-report-v1") == []
    assert doc["run"]["mode"] == "local" and doc["run"]["access"] == "login"
    (target,) = doc["targets"]
    assert target["key"] == "mu2eshift@%s" % MGR and target["collected"]
    assert target["collector"]["via"] == "local" and target["groups"] == ["DAQ Control"]
    assert target["home"] == str(home(fleet, MGR, "mu2eshift"))
    # --local never opens an ssh session. The account script's "ssh -V" version probe reaches the shim now that
    # the fakes stay first on PATH through the login-mode "env -i" (tests/fakes/bin/env, C-5/D-7).
    assert [c["argv"] for c in read_shim_log(fleet.log, cmd="ssh") if c["argv"] != ["-V"]] == []


def test_local_mode_refuses_another_account_without_root(fleet):
    env = dict(fleet.env)
    env.update(on_host_env(fleet.file, MGR, "mu2eshift", fleet.root))
    env["HOME"] = fleet.env["HOME"]
    if os.geteuid() == 0:
        pytest.skip("runs as root")
    rc, _, stderr = d.run_report(["--local", "--accounts", "mu2etrk", "--source", d.STUB_TREE], env)
    assert rc == 64 and "only the current account" in stderr


# --------------------------------------------------------------------------------------------------------------
# H-16: the report changes nothing on the hosts
# --------------------------------------------------------------------------------------------------------------
def seed_homes(f):
    """Realistic content: an installed-looking release, legacy files, a home-id, keys and a lock directory."""
    for host, account in ((MGR, "mu2eshift"), (MGR, "mu2edaq"), (W05, "mu2edaq"), (W05, "mu2eshift")):
        h = home(f, host, account)
        (h / ".ssh").mkdir(mode=0o700, exist_ok=True)
        (h / ".ssh" / "config").write_text("Host *\n  ServerAliveInterval 15\n")
        (h / ".ssh" / "id_ed25519").write_text("not a real key\n")
        (h / ".bashrc").write_text("# legacy bashrc\nalias ll='ls -l'\n")
        (h / ".bash_profile").write_text("# >>> mu2edaq-controlroom >>>\nexport X=1\n# <<< mu2edaq-controlroom <<<\n")
        rel = h / ".mu2edaq" / "releases" / "v0.9.0-20261208T150405Z"
        rel.mkdir(parents=True, exist_ok=True)
        (rel / "INSTALLED.sh").write_text("MU2EDAQ_DF_VERSION='v0.9.0'\nMU2EDAQ_DF_COMMIT='%s'\n"
                                          "MU2EDAQ_DF_RELEASE_ID='v0.9.0-20261208T150405Z'\n"
                                          "MU2EDAQ_DF_HOST_CLASS='mgr'\nMU2EDAQ_DF_STUB_API='1'\n" % ("1" * 40))
        (rel / "MANIFEST").write_text("%s  .bashrc\n" % ("0" * 64))
        if not (h / ".mu2edaq" / "current").is_symlink():
            os.symlink("releases/v0.9.0-20261208T150405Z", str(h / ".mu2edaq" / "current"))
        (h / ".mu2edaq" / "state" / "install.lock").mkdir(parents=True, exist_ok=True)
        (h / ".mu2edaq" / "state" / "home-id").write_text("uuid=0f1e2d3c-4b5a-4968-8776-655443322110\nhost=x\n"
                                                         "path=%s\ninode=1\ncreated=20261201T120000Z\n" % h)
        (h / ".mu2edaq" / "backups" / "20261208T150405Z").mkdir(parents=True, exist_ok=True)


def host_snapshot(f):
    snap = {}
    for host_dir in sorted((f.root / "hosts").iterdir()):
        for rel, value in d.snapshot(host_dir, skip=("fs/tmp",)).items():
            snap["%s/%s" % (host_dir.name, rel)] = value
    return snap


def leftovers(f):
    found = []
    for tmp in (f.root / "hosts").glob("*/fs/tmp"):
        found += [p.name for p in tmp.iterdir() if p.name.startswith("mu2edaq-")]
    return found


def test_h16_report_changes_no_mtime_on_the_hosts(fleet):
    seed_homes(fleet)
    hosts_before = host_snapshot(fleet)
    home_before = d.snapshot(fleet.env["HOME"])
    assert len(hosts_before) > 40
    runs = [("--access", "root", "--accounts", "mu2edaq,mu2eshift,mu2etrk"),
            ("--access", "login", "--accounts", "mu2edaq", "--hosts", "mu2e-mgr-01,mu2e-mc1-worker-05")]
    for index, args in enumerate(runs):
        rc, stdout, stderr, doc = run(fleet, *args, "--checks", CHECKS, out="out%d" % index)
        assert rc in (1, 2, 3), stderr
        assert doc["summary"]["collected"] >= 2
        assert d.diff_snapshots(hosts_before, host_snapshot(fleet)) == [], args
        assert leftovers(fleet) == [], args  # the payload removed its work directory
    # nor in the operator's HOME, but for the pacing state the fleet tools share (contract 1.7: the window of new
    # connections across runs); with --pacing-state none not even that
    state = ".cache/mu2edaq-bootstrap/pacing-state.json"
    allowed = {".cache", ".cache/mu2edaq-bootstrap", state, state + ".lock"}
    changed = d.diff_snapshots(home_before, d.snapshot(fleet.env["HOME"]))
    assert [c for c in changed if c.split(":")[0].split(" ", 1)[1] not in allowed] == []
    assert "created %s" % state in changed
    home_before = d.snapshot(fleet.env["HOME"])
    rc, stdout, stderr, _doc = run(fleet, *runs[1], "--checks", CHECKS, "--pacing-state", "none", out="out-none")
    assert rc in (1, 2, 3), stderr
    assert d.diff_snapshots(home_before, d.snapshot(fleet.env["HOME"])) == []
    t = targets(doc)
    shift = json.loads((fleet.tmp / "out0" / "report.json").read_text())
    root_t = targets(shift)["mu2eshift@%s" % MGR]
    assert root_t["dotfiles"]["installed"] and root_t["dotfiles"]["version"] == "v0.9.0"
    codes = [i["code"] for i in root_t["issues"]]
    assert {"W_UPDATE_AVAILABLE", "W_DRIFT", "W_LEGACY_BLOCK", "W_LEGACY_FILES"} <= set(codes)
    assert t["mu2edaq@%s" % W05]["collected"]


# --------------------------------------------------------------------------------------------------------------
# H-17: principals and secrets on the hosts never reach any output
# --------------------------------------------------------------------------------------------------------------
def test_h17_no_principal_or_secret_in_fleet_outputs(fleet):
    tag = secrets.token_hex(4)
    material = {
        "person1": "zza%s@FNAL.GOV" % tag, "person2": "zzb%s@FNAL.GOV" % tag,
        "operator": "zzo%s@FNAL.GOV" % tag, "admin": "zzc%s/root@FNAL.GOV" % tag,
        "api_key": "sk-%s" % secrets.token_hex(16), "vault_token": "hvs.%s" % secrets.token_hex(20),
        "secret_env": "plain%s" % secrets.token_hex(10), "gh": "ghp_%s" % secrets.token_hex(20),
        "email": "zzd%s@fnal.gov" % tag,
    }
    shift = home(fleet, MGR, "mu2eshift")
    (shift / ".k5login").write_text("\n".join([material["person1"], material["person2"], material["operator"],
                                               material["admin"], GROUP_PRINCIPAL, "not a principal"]) + "\n")
    (shift / ".profile").write_text("export LITELLM_API_KEY=%s\n" % material["api_key"])
    (shift / ".vault-token").write_text(material["vault_token"] + "\n")
    (shift / ".mu2edaq").mkdir(exist_ok=True)
    (shift / ".mu2edaq" / "secrets.env").write_text("X_TOKEN=%s\n" % material["secret_env"])
    (shift / ".gitconfig").write_text("[user]\n  email = %s\n" % material["email"])
    # a status implementation that leaks into the wrong places, and an account script that prints secrets
    daq = home(fleet, MGR, "mu2edaq")
    leaky = d.clean_status(host=MGR, account="mu2edaq", home=str(daq))
    leaky["kerberos"]["k5login"]["principals"] = [material["person1"]]
    leaky["kerberos"]["keytab"]["files"][0]["principals"] = [material["admin"]]
    leaky["git"]["user_email"] = material["email"]
    leaky["vault"]["token"] = material["vault_token"]
    leaky["issues"] = [{"code": "W_SECRET_IN_DOTFILE", "severity": "warn",
                        "detail": "LITELLM_API_KEY=%s for %s" % (material["api_key"], material["person2"]),
                        "hint": "rotate %s" % material["gh"]}]
    (daq / ".mu2edaq-stub").mkdir(parents=True, exist_ok=True)
    (daq / ".mu2edaq-stub" / "status.json").write_text(json.dumps(leaky))
    (daq / ".mu2edaq-stub" / "stderr").write_text("debug: token %s for %s\n" % (material["gh"], material["person2"]))
    rc, stdout, stderr, doc = run(fleet, "--access", "root", "--hosts", "mu2e-mgr-01", "--accounts",
                                  "mu2edaq,mu2eshift", "--checks", "all", "--operator-principal", material["operator"])
    assert rc in (1, 2, 3), stderr
    outputs = {"stdout": stdout, "stderr": stderr}
    for path in sorted((fleet.tmp / "out").rglob("*")):
        if path.is_file():
            outputs[str(path.relative_to(fleet.tmp / "out"))] = path.read_text()
    leaks = {name: [k for k, v in material.items() if v in text] for name, text in outputs.items()}
    assert {name: found for name, found in leaks.items() if found} == {}
    assert d.validate(doc, "fleet-report-v1") == []
    t = targets(doc)
    k5 = t["mu2eshift@%s" % MGR]["kerberos"]["k5login"]
    assert (k5["present"], k5["principals_count"], k5["malformed"], k5["operator_listed"]) == (True, 5, 1, True)
    shift_codes = [i["code"] for i in t["mu2eshift@%s" % MGR]["issues"]]
    assert {"W_SECRET_IN_DOTFILE", "W_SHARED_VAULT_TOKEN", "W_K5LOGIN_MALFORMED"} <= set(shift_codes)
    daq_keytab = t["mu2edaq@%s" % MGR]["kerberos"]["keytab"]["files"][0]
    assert daq_keytab["principals"] == [] and daq_keytab["unknown"] == 1
    assert t["mu2edaq@%s" % MGR]["collected"]
