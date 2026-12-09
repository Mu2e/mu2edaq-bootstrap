"""Contract 1.6 end to end on the fake fleet: connection pacing, throttled retries and root-first access.

The live defect (2026-12-09): ``mu2edaq-dotfiles-report --hosts mu2e-mgr-01`` (21 accounts, login mode) opened a
probe and three account sessions within seconds; mgr-01's per-source new-connection rate limit then refused every
connection from the shared gateway for 50-60 s, and 16 accounts were reported unreachable ("refused").

Here mu2e-mgr-01 carries the fake fleet's ``rate_limit`` (tests/fakes/README.md): ``count`` new connections per
``window`` seconds, every attempt counted, refusing with OpenSSH's own messages. The windows are seconds, not a
minute, so the tests stay short; the tools' window is set a little longer than the host's, as a real operator's
60 s is longer than what mgr-01 enforces. The fake ssh logs ``result: throttled`` for every refusal, which is how
"never exceeded the rate" is measured: as the host saw it.
"""

import json
import shutil
import sys
import time
import types
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / "fixtures" / "C"))
sys.path.insert(0, str(TESTS / "fixtures" / "D"))
import cfleet  # noqa: E402
import d_helpers as d  # noqa: E402

from helpers.fleet import fleet_env, load_fleet, write_fleet  # noqa: E402
from helpers.shims import read_shim_log, shim_environment  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, GW, W05 = "mu2e-mgr-01.fnal.gov", "g2gateway01.fnal.gov", "mu2e-mc1-worker-05.fnal.gov"
#: Every account of config/accounts.yaml: 21, as on mu2e-mgr-01.
ACCOUNTS = ["mu2edaq", "mu2eshift", "mu2edcs", "mu2ecrv", "mu2edb", "mu2eextmon", "mu2epro", "mu2eraw", "mu2estm",
            "mu2etrig", "mu2etrk", "mu2ecalo", "mu2ecr01", "mu2ecr02", "mu2ecr03", "mu2ecr04", "mu2ecr05", "mu2ecr06",
            "mu2ebatch", "mu2ehwdev", "mu2etem"]
#: The host's limit (3 new connections per 1 s) and the tools' pacing (3 per 2 s: the fake ssh's arrival lags the
#: tool's start by its interpreter's start-up time, which varies under load; the extra second absorbs that).
HOST_LIMIT = {"count": 3, "window": 1.0}
PACED = {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "3", "MU2EDAQ_DOTFILES_CONNECT_RATE_WINDOW_S": "2",
         "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "1.5", "MU2EDAQ_DOTFILES_THROTTLE_RETRIES": "2"}
#: No pacing (the burst the live run made), throttle retries after the host's window has passed.
UNPACED = {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "0", "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "3.5",
           "MU2EDAQ_DOTFILES_THROTTLE_RETRIES": "3", "MU2EDAQ_DOTFILES_PER_HOST": "4"}


def mgr_spec(limit=None, **extra):
    spec = {"logins": ACCOUNTS + ["root"], "accounts": {name: {} for name in ACCOUNTS}}
    if limit is not None:
        spec["rate_limit"] = dict(limit)
    spec.update(extra)
    return spec


# --------------------------------------------------------------------------------------------------------------
# helpers: the report (stream D's harness) and deploy (stream C's)
# --------------------------------------------------------------------------------------------------------------
def report_fleet(tmp_path, hosts, inventory):
    root = tmp_path / "fleet-root"
    fleet_file = write_fleet(tmp_path / "fleet.yaml", d.fleet_topology(hosts, root=root))
    inv = d.write_inventory(tmp_path / "mu2e_daq.yaml", inventory)
    fleet = load_fleet(fleet_file, root)
    for host in fleet.hosts.values():
        fleet.ensure_host(host)
    env = shim_environment(tmp_path / "shim.log")
    env.update(fleet_env(fleet_file, root))
    control = d.short_tmpdir("p5")
    env = d.operator_env(tmp_path, env, {"MU2EDAQ_DOTFILES_CONTROL_DIR": str(control / "cm"),
                                         "MU2EDAQ_DOTFILES_CONNECT_TIMEOUT": "5"})
    return types.SimpleNamespace(tmp=tmp_path, inventory=inv, env=env, control=control, log=tmp_path / "shim.log")


@pytest.fixture
def mgr_report(tmp_path):
    f = report_fleet(tmp_path, {MGR: mgr_spec(HOST_LIMIT)}, [(MGR, "DAQ Control", None)])
    yield f
    shutil.rmtree(str(f.control), ignore_errors=True)


def report(f, *args, env=None, out="out"):
    run_env = dict(f.env)
    run_env.update(env or {})
    argv = ["--inventory", f.inventory, "--source", d.STUB_TREE, "--skip-release-check", "--checks", "dotfiles",
            "--out", f.tmp / out] + list(args)
    started = time.monotonic()
    rc, stdout, stderr = d.run_report(argv, run_env, timeout=600)
    doc = json.loads((f.tmp / out / "report.json").read_text())
    return rc, stderr, doc, time.monotonic() - started


def exits(log, host=None):
    return [e for e in read_shim_log(log, cmd="ssh", events=("exit",)) if host is None or e.get("host") == host]


def codes(target):
    return [i["code"] for i in target["issues"]]


@pytest.fixture
def mgr_deploy(tmp_path):
    f = cfleet.CFleet(tmp_path, hosts={MGR: mgr_spec(HOST_LIMIT)})
    yield f
    f.close()


# --------------------------------------------------------------------------------------------------------------
# pacing: the live case completes, and the host never refuses
# --------------------------------------------------------------------------------------------------------------
def test_report_21_accounts_login_mode_paced_never_exceeds_the_rate(mgr_report):
    rc, stderr, doc, _secs = report(mgr_report, "--hosts", "mu2e-mgr-01", "--all-accounts", "--access", "login",
                                    env=PACED)
    targets = doc["targets"]
    assert len(targets) == 21
    assert [t["key"] for t in targets if not t["collected"]] == [], stderr
    assert not [t for t in targets if t["reach"] != "ok" or "E_UNREACHABLE" in codes(t) or "I_THROTTLED" in codes(t)]
    assert rc != 3, stderr  # coverage complete
    mgr = exits(mgr_report.log, MGR)
    assert len(mgr) == 21  # the probe (as mu2edaq, a target itself) plus one login per other account
    assert [e for e in mgr if e["result"] != "ok"] == []  # the host's rate limit never refused a connection
    assert all(t["collector"]["mode"] == "login" for t in targets)


def test_report_21_accounts_root_first_is_one_connection(mgr_report):
    """config/fleet.yaml orders [root, login] for mgr (user decision 2026-12-09): one root session collects every
    account through runuser."""
    rc, stderr, doc, _secs = report(mgr_report, "--hosts", "mu2e-mgr-01", "--all-accounts", env=PACED)
    assert rc != 3, stderr
    assert all(t["collected"] and t["collector"]["mode"] == "root" for t in doc["targets"])
    assert [(e["user"], e["result"]) for e in exits(mgr_report.log, MGR)] == [("root", "ok")]
    assert not [t for t in doc["targets"] if "I_ROOT_PATH_USED" in codes(t)]  # root was the plan, not a fallback


def test_deploy_plan_and_verify_21_accounts_login_mode_paced_never_exceed_the_rate(mgr_deploy):
    """plan: discovery's probe account describes every account in one session. verify: one login per account, 21
    sessions after the probe, paced across the two rounds; the host never refuses one."""
    result = mgr_deploy.deploy("plan", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--all-accounts", "--access",
                               "login", env=PACED)
    assert result.rc == 0, result
    statuses = mgr_deploy.statuses()
    assert len(statuses) == 21 and set(statuses.values()) == {"in-scope"}, statuses
    assert [e["user"] for e in mgr_deploy.ssh_exits() if e["host"] == MGR] == ["mu2edaq"]
    mgr_deploy.clear_logs()
    result = mgr_deploy.deploy("verify", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--all-accounts",
                               "--access", "login", env=PACED)
    assert result.rc == 1, result  # W_NOT_INSTALLED everywhere: nothing unreachable
    data = cfleet.CFleet.result(mgr_deploy.last_run())
    assert [(t["target"], t["code"]) for t in data["targets"] if t["status"] != "verified"] == []
    assert {t["code"] for t in data["targets"]} == {"W_NOT_INSTALLED"}
    mgr = [e for e in mgr_deploy.ssh_exits() if e["host"] == MGR]
    assert len(mgr) == 22  # the probe and one verify login per account
    assert [e for e in mgr if e["result"] != "ok"] == []  # the host's rate limit never refused a connection
    sessions = [r for r in mgr_deploy.journal(mgr_deploy.last_run()) if r["event"] == "session"]
    assert len(sessions) == 22 and all(r["throttled"] == 0 and r["reach"] == "ok" for r in sessions)
    assert "summary" in data and "throttled_sessions" not in data["summary"]


def test_deploy_install_root_first_is_one_session_per_host_and_step(tmp_path):
    """Root mode: discovery, pre-state and install each run every account of the host in one session (runuser runs
    each account's script as that account); four accounts, three connections."""
    accounts = ["mu2etrk", "mu2edcs", "mu2ecrv", "mu2edb"]
    f = cfleet.CFleet(tmp_path, hosts={MGR: {"logins": ["mu2edaq", "root"],
                                             "accounts": {a: {} for a in accounts}}})
    try:
        result = f.deploy("install", "--yes", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--accounts",
                          ",".join(accounts))
        assert result.rc == 0, result
        assert set(f.statuses().values()) == {"installed"}
        assert [(e["user"], e["result"]) for e in f.ssh_exits() if e["host"] == MGR] == [("root", "ok")] * 3
        records = f.journal(f.last_run())
        sessions = [r for r in records if r["event"] == "session"]
        assert [(r["kind"], r["mode"], sorted(r["accounts"])) for r in sessions] == [
            ("probe", "root", sorted(accounts)), ("status", "root", sorted(accounts)),
            ("install", "root", sorted(accounts))]
        install = sessions[-1]
        assert install["key"] == "install:1:root:%s[4]" % MGR and len(install["domains"]) == 4
        assert sorted(install["frames"]) == sorted(accounts)
        steps = [r for r in records if r["event"] == "step" and r["step"] == "install"]
        assert sorted((r["account"], r["access"], r["outcome"]) for r in steps) == [
            (a, "root", "installed") for a in sorted(accounts)]
        for account in accounts:  # each account's own home got its own install
            assert f.installed(MGR, account) is not None, account
    finally:
        f.close()


# --------------------------------------------------------------------------------------------------------------
# throttled: retried after the backoff; a host that refuses from the start is not
# --------------------------------------------------------------------------------------------------------------
def test_report_burst_is_throttled_and_retried(tmp_path):
    f = report_fleet(tmp_path, {MGR: mgr_spec({"count": 3, "window": 3.0})}, [(MGR, "DAQ Control", None)])
    try:
        rc, stderr, doc, _secs = report(f, "--hosts", "mu2e-mgr-01", "--accounts",
                                        "mu2edaq,mu2etrk,mu2edcs,mu2ecrv,mu2edb,mu2eextmon", "--access", "login",
                                        env=UNPACED)
        targets = {t["account"]: t for t in doc["targets"]}
        assert all(t["collected"] for t in targets.values()), stderr
        throttled = [t for t in targets.values() if "I_THROTTLED" in codes(t)]
        assert throttled, stderr  # the burst hit the host's limit ...
        for t in throttled:  # ... and every throttled session was retried and collected
            reaches = [a["reach"] for a in t["access"]]
            assert reaches[-1] == "ok" and "throttled" in reaches[:-1]
            assert t["severity"] in ("ok", "info", "warn", "error")
        assert any("throttled" in w for w in doc["run"]["warnings"])
        assert any(e["result"] == "throttled" for e in exits(f.log, MGR))
        assert rc != 3
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)


def test_deploy_verify_burst_is_throttled_and_retried(tmp_path):
    f = cfleet.CFleet(tmp_path, hosts={MGR: mgr_spec({"count": 3, "window": 3.0})})
    try:
        result = f.deploy("verify", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--accounts",
                          "mu2edaq,mu2etrk,mu2edcs,mu2ecrv,mu2edb,mu2eextmon", "--access", "login", env=UNPACED)
        assert result.rc == 1, result  # W_NOT_INSTALLED
        assert set(f.statuses().values()) == {"verified"}
        sessions = [r for r in f.journal(f.last_run()) if r["event"] == "session"]
        retried = [r for r in sessions if r["throttled"]]
        assert retried and all(r["reach"] == "ok" for r in retried)
        assert all(a["reach"] in ("refused", "jump_down") and a["backoff"] == 3.5
                   for r in retried for a in r["throttles"])
        end = [r for r in f.journal(f.last_run()) if r["event"] == "end"][-1]
        assert end["throttled"] == len(retried)
        assert cfleet.CFleet.result(f.last_run())["summary"]["throttled_sessions"] == len(retried)
        assert "met a host's new-connection rate limit" in result.err and "throttled:" in result.err
        assert any(e["result"] == "throttled" for e in f.ssh_exits())
    finally:
        f.close()


def test_a_host_that_refuses_from_the_start_is_refused_without_retries(tmp_path):
    f = report_fleet(tmp_path, {MGR: mgr_spec(reach="refused")}, [(MGR, "DAQ Control", None)])
    try:
        rc, stderr, doc, secs = report(f, "--hosts", "mu2e-mgr-01", "--accounts", "mu2edaq,mu2etrk,mu2edcs",
                                       "--access", "login", env={"MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "60"})
        assert rc == 3 and secs < 45, (rc, secs, stderr)  # a retry would have waited 60 s
        for t in doc["targets"]:
            assert t["reach"] == "refused" and codes(t) == ["E_UNREACHABLE"], t
        assert [e["result"] for e in exits(f.log, MGR)] == ["refused"]  # the probe only
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)


def test_throttled_never_falls_back_to_root(tmp_path):
    """login first, root second (the order before 2026-12-09); no retries: a throttled session gives up at once and
    the next access mode is NOT tried (only auth_denied permits that)."""
    f = report_fleet(tmp_path, {MGR: mgr_spec({"count": 3, "window": 30.0})}, [(MGR, "DAQ Control", None)])
    try:
        env = dict(UNPACED, MU2EDAQ_DOTFILES_THROTTLE_RETRIES="0",
                   MU2EDAQ_DOTFILES_ACCESS_ORDER="{mgr: [login, root]}")
        rc, stderr, doc, _secs = report(f, "--hosts", "mu2e-mgr-01", "--accounts",
                                        "mu2edaq,mu2etrk,mu2edcs,mu2ecrv,mu2edb,mu2eextmon", env=env)
        given_up = [t for t in doc["targets"] if t["reach"] == "throttled"]
        assert given_up and rc == 3, stderr
        for t in given_up:
            assert codes(t) == ["E_UNREACHABLE", "I_THROTTLED"]
            assert [a["mode"] for a in t["access"]] == ["login"]
        assert not [e for e in exits(f.log, MGR) if e["user"] == "root"]
        assert not [t for t in doc["targets"] if "I_ROOT_PATH_USED" in codes(t)]
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)


def test_deploy_throttled_never_falls_back_to_root(tmp_path):
    f = cfleet.CFleet(tmp_path, hosts={MGR: mgr_spec({"count": 3, "window": 30.0})})
    try:
        env = dict(UNPACED, MU2EDAQ_DOTFILES_THROTTLE_RETRIES="0",
                   MU2EDAQ_DOTFILES_ACCESS_ORDER="{mgr: [login, root]}")
        result = f.deploy("verify", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--accounts",
                          "mu2edaq,mu2etrk,mu2edcs,mu2ecrv,mu2edb,mu2eextmon", env=env)
        assert result.rc == 1, result
        data = cfleet.CFleet.result(f.last_run())
        blocked = [t for t in data["targets"] if t["status"] == "blocked"]
        assert blocked and all(t["code"] == "E_UNREACHABLE" and "throttled" in t["detail"] for t in blocked)
        assert not [e for e in f.ssh_exits() if e["user"] == "root"]
        steps = [r for r in f.journal(f.last_run()) if r["event"] == "step" and r["outcome"] == "blocked"]
        assert steps and all([a["mode"] for a in r["attempts"]] == ["login"] for r in steps)
    finally:
        f.close()


def test_throttled_behind_a_controlmaster_jump_is_retried(tmp_path):
    """Through a jump host's ControlMaster the refusal arrives as a dead stdio forward (jump_down); the jump hop is
    proven, so it is the target's rate limit: throttled and retried."""
    hosts = {GW: {"logins": ["mu2edaq", "mu2eshift"]},
             W05: {"via": [GW], "logins": ["mu2edaq", "mu2etem", "mu2etrk", "mu2edcs", "root"],
                   "accounts": {"mu2edaq": {}, "mu2etem": {}, "mu2etrk": {}, "mu2edcs": {}},
                   "rate_limit": {"count": 2, "window": 3.0, "style": "mux"}}}
    f = report_fleet(tmp_path, hosts, [(W05, "Farm MC1", GW)])
    f.env["MU2EDAQ_DOTFILES_JUMP_USERS"] = "%s=mu2edaq" % GW
    try:
        rc, stderr, doc, _secs = report(f, "--hosts", "mu2e-mc1-worker-05", "--accounts",
                                        "mu2edaq,mu2etem,mu2etrk,mu2edcs", "--access", "login", env=UNPACED)
        assert all(t["collected"] for t in doc["targets"]), stderr
        assert [t for t in doc["targets"] if "I_THROTTLED" in codes(t)], stderr
        refusals = [e for e in exits(f.log, W05) if e["result"] == "throttled"]
        assert refusals and all(e["jumps"] == ["mu2edaq@%s" % GW] for e in refusals)
    finally:
        shutil.rmtree(str(f.control), ignore_errors=True)


def test_print_mode_paces_across_rounds(tmp_path):
    """--print-commands: commands.sh paces per host in whole seconds, and the window spans the rounds (the probe
    round, then the per-account round)."""
    import subprocess

    f = cfleet.CFleet(tmp_path, hosts={MGR: mgr_spec({"count": 3, "window": 1.0})})
    try:
        env = dict(PACED)
        accounts = "mu2edaq,mu2etrk,mu2edcs,mu2ecrv,mu2edb,mu2eextmon,mu2epro"
        result = f.deploy("verify", "--version", "v0.9.0", "--hosts", "mu2e-mgr-01", "--accounts", accounts,
                          "--access", "login", "--print-commands", env=env)
        rounds = 0
        while result.rc == 5:
            commands = result.out.strip().splitlines()[-1][len("! bash "):]
            assert "rate=3" in Path(commands).read_text()
            proc = subprocess.run(["bash", commands], env=f.env, capture_output=True, text=True, timeout=300)
            assert proc.returncode == 0, proc.stderr
            rounds += 1
            result = f.deploy("ingest", str(f.last_run()))
            assert rounds < 10
        assert result.rc == 1 and rounds == 2, result  # the probe round, then the verify round
        assert set(f.statuses().values()) == {"verified"}
        mgr = [e for e in f.ssh_exits() if e["host"] == MGR]
        assert len(mgr) == 8 and [e for e in mgr if e["result"] != "ok"] == []
        assert len((f.last_run() / "rate" / MGR).read_text().split()) == 8
    finally:
        f.close()
