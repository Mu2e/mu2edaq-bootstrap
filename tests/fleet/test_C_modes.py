"""The other subcommands and policies on the fake fleet: verify and plan are read-only, sandbox, --dry-run, the local
modes, preflight failures, disable/enable through the root path (and the out-of-band login fallback), uninstall,
update, the plan's blockers, the install lock and a failing install."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402
from helpers.fleet import on_host_env  # noqa: E402
from mu2edaq_bootstrap.deploy import OOB_REMOTE_COMMAND as OOB  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR, TRK, DCS = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-dcs-01.fnal.gov"
W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def digest(top):
    sha = hashlib.sha256()
    for path in sorted(Path(top).rglob("*")):
        sha.update(str(path.relative_to(top)).encode())
        if path.is_file() and not path.is_symlink():
            sha.update(path.read_bytes())
    return sha.hexdigest()


def by_target(fleet):
    return {t["target"]: t for t in cfleet.CFleet.result(fleet.last_run())["targets"]}


def test_verify_is_read_only(fleet):
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01").rc == 0
    homes = [fleet.home(MGR, "mu2etrk"), fleet.home(W16, "mu2etem")]
    before = [digest(h) for h in homes]
    fleet.clear_logs()
    result = fleet.deploy("verify", "--version", "v0.9.0", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-trk-01,mu2etem@mu2e-mc1-worker-16")
    assert result.rc == 1, result  # mu2etem is not installed: a warning
    targets = by_target(fleet)
    assert targets["mu2etrk@%s" % MGR]["status"] == "verified" and targets["mu2etrk@%s" % MGR]["code"] is None
    assert targets["mu2etrk@%s" % TRK]["status"] == "verified"
    assert targets["mu2etem@%s" % W16]["code"] == "W_NOT_INSTALLED"
    assert [digest(h) for h in homes] == before
    assert {c["cmd"] for c in fleet.stub_calls()} <= {"status", "verify"}
    newer = fleet.deploy("verify", "--version", "v0.9.1", "--targets", "mu2etrk@mu2e-mgr-01")
    assert newer.rc == 1 and by_target(fleet)["mu2etrk@%s" % MGR]["code"] == "W_UPDATE_AVAILABLE"


def test_verify_reports_a_broken_rc_on_a_member_host(fleet):
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01").rc == 0
    bashrc = fleet.home(MGR, "mu2etrk") / ".bashrc"
    bashrc.write_text(bashrc.read_text() + "echo noise-from-the-rc-file\n")
    result = fleet.deploy("verify", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-trk-01")
    assert result.rc == 2, result
    target = by_target(fleet)["mu2etrk@%s" % TRK]
    assert target["code"] == "E_RC_SYNTAX" and "stdout=" in target["detail"]


def test_sandbox_leaves_the_real_home_alone(fleet):
    home = fleet.home(W16, "mu2etem")
    (home / ".bashrc").write_text("# legacy\n")
    before = digest(home)
    result = fleet.deploy("sandbox", "--version", "v0.9.1", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert result.rc == 0, result
    assert by_target(fleet)["mu2etem@%s" % W16]["status"] == "passed"
    assert digest(home) == before
    step = next(r for r in fleet.journal(fleet.last_run()) if r["event"] == "step" and r["step"] == "sandbox")
    smoke = {s["cmd"]: s for s in step["sandbox"]["smoke"]}
    assert set(smoke) >= {"bash -l -i", "sh -l", "bash -c true"}
    assert smoke["bash -c true"]["rc"] == 0 and smoke["bash -c true"]["stdout_bytes"] == 0
    assert step["sandbox"]["real_home_unchanged"] is True
    (install,) = fleet.stub_calls("install")
    assert install["argv"][install["argv"].index("--home") + 1] != str(home)
    assert "--no-packages" in install["argv"]
    tmp = fleet.root / "hosts" / W16 / "fs" / "tmp"
    assert not [p for p in tmp.iterdir() if p.name.startswith("mu2edaq-")], "sandbox or payload directory left"


def test_dry_run_changes_nothing(fleet):
    homes = [fleet.home(MGR, "mu2etrk"), fleet.home(W16, "mu2etem")]
    before = [digest(h) for h in homes]
    result = fleet.deploy("install", "--dry-run", "--version", "v0.9.0", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-trk-01,mu2etem@mu2e-mc1-worker-16")
    assert result.rc == 0, result
    assert set(t["status"] for t in by_target(fleet).values()) == {"would-install"}
    assert [digest(h) for h in homes] == before
    installs = fleet.stub_calls("install")
    assert len(installs) == 2
    for call in installs:
        argv = call["argv"]
        assert "--dry-run" in argv and "--source" in argv and "--allow-unsigned-dev" in argv
        assert "--trust-fingerprint" not in argv
        assert "/tree" in argv[argv.index("--source") + 1]


def test_preflight_failures_exit_3_without_a_run(fleet):
    fleet.ccache.unlink()
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01")
    assert result.rc == 3 and "E_TICKET" in result.err
    fleet.ticket(hours=0.5)
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01")
    assert result.rc == 3 and "expires in" in result.err
    fleet.ticket(hours=8)
    result = fleet.deploy("install", "--yes", "--version", "v9.9.9", "--targets", "mu2etrk@mu2e-mgr-01")
    assert result.rc == 3 and "E_TAG_MISMATCH" in result.err
    other = cfleet.make_release_repo(fleet.tmp / "other", versions=("0.9.0",),  # same tag, another commit
                                     mutate=lambda path, version: (path / "OTHER").write_text("other\n"))
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01",
                          env={"MU2EDAQ_DOTFILES_REPO_URL": str(other)})
    assert result.rc == 3 and "E_TAG_MISMATCH" in result.err and "local checkout" in result.err
    assert fleet.run_dirs() == []
    assert fleet.ssh_calls() == []


def test_disable_through_the_root_path_and_the_out_of_band_login(fleet):
    result = fleet.deploy("disable", "--yes", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etem@mu2e-mc1-worker-16,mu2edcs@mu2e-dcs-01")
    assert result.rc == 0, result
    targets = by_target(fleet)
    assert {t["status"] for t in targets.values()} == {"disabled"}
    assert targets["mu2etrk@%s" % MGR]["access"] == "root"
    assert targets["mu2etem@%s" % W16]["access"] == "root"
    assert targets["mu2edcs@%s" % DCS]["access"] == "login+oob"  # mc2 has no root path
    for host, account in ((MGR, "mu2etrk"), (W16, "mu2etem"), (DCS, "mu2edcs")):
        assert (fleet.home(host, account) / ".mu2edaq" / "disable").exists()
    calls = fleet.ssh_calls()
    oob = [c for c in calls if OOB in c["argv"]]
    assert len(oob) == 1 and "mu2edcs@%s" % DCS in oob[0]["argv"]
    assert all("MU2EDAQ_DOTFILES_DISABLE=1" not in " ".join(c["argv"]) for c in calls if c not in oob)
    assert fleet.journal(fleet.last_run())[1]["event"] == "preflight"
    assert not [r for r in fleet.journal(fleet.last_run()) if r["event"] == "discovery"]  # no probe: an emergency

    result = fleet.deploy("enable", "--yes", "--targets", "mu2etrk@mu2e-mgr-01,mu2etem@mu2e-mc1-worker-16")
    assert result.rc == 0, result
    assert not (fleet.home(MGR, "mu2etrk") / ".mu2edaq" / "disable").exists()
    assert (fleet.home(DCS, "mu2edcs") / ".mu2edaq" / "disable").exists()
    host_only = fleet.deploy("disable", "--yes", "--host-only", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert host_only.rc == 0, host_only
    assert (fleet.home(W16, "mu2etem") / ".mu2edaq" / "disable.mu2e-mc1-worker-16").exists()


def test_out_of_band_login_works_for_a_tcsh_account(tmp_path):
    """sshd hands the remote command to the account's login shell: the out-of-band switch must parse in tcsh too
    (a POSIX 'VAR=value exec ...' prefix is 'Command not found' there, and the payload would never run)."""
    tcsh = shutil.which("tcsh")
    if tcsh is None:
        pytest.skip("tcsh is not installed")
    assert "MU2EDAQ_DOTFILES_DISABLE=1" in OOB  # what the bash stub's BASH_EXECUTION_STRING switch looks for
    hosts = dict(cfleet.BASE_HOSTS)
    hosts[DCS] = {"fs": dict(cfleet.NFS_HOME), "accounts": {"mu2edcs": {"uid": 47002, "shell": tcsh}}}
    fleet = cfleet.CFleet(tmp_path, hosts=hosts)
    try:
        result = fleet.deploy("disable", "--yes", "--targets", "mu2edcs@mu2e-dcs-01")
        assert result.rc == 0, result
        target = by_target(fleet)["mu2edcs@%s" % DCS]
        assert (target["status"], target["access"]) == ("disabled", "login+oob")
        assert (fleet.home(DCS, "mu2edcs") / ".mu2edaq" / "disable").exists()
        (call,) = [c for c in fleet.ssh_calls() if OOB in c["argv"]]
        assert "mu2edcs@%s" % DCS in call["argv"]
    finally:
        fleet.close()


def test_uninstall_restores_the_latest_backup(fleet):
    home = fleet.home(MGR, "mu2etrk")
    (home / ".bashrc").write_text("# legacy\n")
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                        "mu2etrk@mu2e-mgr-01,mu2etem@mu2e-mc1-worker-16").rc == 0
    result = fleet.deploy("uninstall", "--yes", "--restore", "latest", "--targets",
                          "mu2etrk@mu2e-mgr-01,mu2etrk@mu2e-trk-01,mu2etem@mu2e-mc1-worker-16")
    assert result.rc == 0, result
    targets = by_target(fleet)
    assert targets["mu2etrk@%s" % MGR]["status"] == "uninstalled" and "restored" in targets["mu2etrk@%s" % MGR]["detail"]
    assert targets["mu2etem@%s" % W16]["status"] == "uninstalled"
    assert (home / ".bashrc").read_text() == "# legacy\n"
    uninstalls = {c["host"]: c["argv"] for c in fleet.stub_calls("uninstall")}
    assert uninstalls[MGR] == ["uninstall", "--restore", "latest", "--yes"]  # the tool's "latest", passed through
    assert uninstalls[W16] == ["uninstall", "--yes"]  # no backup in that home: nothing to restore
    assert fleet.deploy("uninstall", "--yes", "--restore", "20200101T000000Z", "--targets",
                        "mu2etem@mu2e-mc1-worker-16").rc == 1


def test_uninstall_restore_latest_brings_back_the_legacy_files(fleet):
    """--restore latest means what the tool says (the legacy files), not the newest backup set: here the newest set
    holds the drifted managed .bashrc that an --on-drift backup install displaced."""
    home = fleet.home(W16, "mu2etem")
    backups = home / ".mu2edaq" / "backups"
    (home / ".bashrc").write_text("# legacy\n")
    target = ["--targets", "mu2etem@mu2e-mc1-worker-16"]
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", *target).rc == 0
    with open(str(home / ".bashrc"), "a") as handle:
        handle.write("# edited\n")
    assert fleet.deploy("install", "--yes", "--version", "v0.9.1", "--on-drift", "backup", *target).rc == 0
    sets = sorted(p.name for p in backups.iterdir())
    assert len(sets) == 2 and (backups / sets[-1] / ".bashrc").read_text().endswith("# edited\n")
    fleet.clear_logs()
    result = fleet.deploy("uninstall", "--yes", "--restore", "latest", *target)
    assert result.rc == 0, result
    assert [c["argv"] for c in fleet.stub_calls("uninstall")] == [["uninstall", "--restore", "latest", "--yes"]]
    assert (home / ".bashrc").read_text() == "# legacy\n"
    assert by_target(fleet)["mu2etem@%s" % W16]["status"] == "uninstalled"
    step = [r for r in fleet.journal(fleet.last_run()) if r["event"] == "step" and r["step"] == "uninstall"]
    assert [r["restore"] for r in step] == ["latest"]
    # a named set the status cannot rule out goes to the tool, which refuses it before changing anything
    (home / ".bashrc").write_text("# kept\n")
    missing = fleet.deploy("uninstall", "--yes", "--restore", "20200101T000000Z", *target)
    assert missing.rc == 2, missing
    failed = by_target(fleet)["mu2etem@%s" % W16]
    assert (failed["status"], failed["code"]) == ("failed", "E_INSTALL_FAILED") and "no backup" in failed["detail"]
    assert (home / ".bashrc").read_text() == "# kept\n"


def test_update_skips_homes_without_an_install(fleet):
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16").rc == 0
    result = fleet.deploy("update", "--yes", "--version", "v0.9.1", "--targets",
                          "mu2etem@mu2e-mc1-worker-16,mu2etem@mu2e-mc1-worker-05")
    assert result.rc == 1, result
    targets = by_target(fleet)
    assert targets["mu2etem@%s" % W16]["status"] == "installed"
    assert (targets["mu2etem@%s" % W05]["status"], targets["mu2etem@%s" % W05]["code"]) == ("skipped",
                                                                                           "W_NOT_INSTALLED")
    down = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16")
    assert down.rc == 1 and by_target(fleet)["mu2etem@%s" % W16]["code"] == "E_DOWNGRADE"


def test_plan_blockers(tmp_path):
    hosts = dict(cfleet.BASE_HOSTS)
    hosts[W05] = {"via": ["g2gateway01.fnal.gov"], "logins": ["mu2edaq", "mu2eshift", "root"],
                  "accounts": {"mu2etem": {"uid": 48100, "owner": "root"}, "mu2ebatch": {"home_exists": False},
                               "mu2ehwdev": {"shell": "/sbin/nologin"}}}
    fleet = cfleet.CFleet(tmp_path, hosts=hosts)
    try:
        result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                              "mu2etem@mu2e-mc1-worker-05,mu2ebatch@mu2e-mc1-worker-05,mu2ehwdev@mu2e-mc1-worker-05")
        assert result.rc == 1, result
        targets = by_target(fleet)
        assert (targets["mu2etem@%s" % W05]["status"], targets["mu2etem@%s" % W05]["code"]) == (
            "blocked", "E_HOME_NOT_OWNED")
        assert (targets["mu2ebatch@%s" % W05]["status"], targets["mu2ebatch@%s" % W05]["code"]) == (
            "skipped", "E_HOME_MISSING")  # mu2ebatch is expected on mc1-worker
        assert (targets["mu2ehwdev@%s" % W05]["status"], targets["mu2ehwdev@%s" % W05]["code"]) == (
            "blocked", "E_SHELL_INVALID")
        assert fleet.stub_calls() == []
    finally:
        fleet.close()


@pytest.mark.parametrize("command", ["plan", "sandbox", "install"])
def test_a_missing_home_is_skipped_and_never_created(tmp_path, command):
    """Live baseline: mu2ecrv (and mu2ecr01..06) have a passwd entry on mu2e-mc1-worker-05 but no home. Deploy's plan
    takes such a target out with its own outcome, I_NO_HOME (absent) where accounts.yaml does not expect the account
    on the class (mu2ecrv: mgr only) and E_HOME_MISSING (skipped) where it does (mu2ebatch: mc1-worker), opens no
    account session for it and never creates the home, in plan, sandbox and install alike; the other target on the
    host goes on."""
    hosts = dict(cfleet.BASE_HOSTS)
    hosts[W05] = {"via": ["g2gateway01.fnal.gov"], "logins": ["mu2edaq", "mu2eshift", "root"],
                  "accounts": {"mu2etem": {"uid": 48100}, "mu2ecrv": {"uid": 48300, "home_exists": False},
                               "mu2ebatch": {"uid": 48200, "home_exists": False}}}
    fleet = cfleet.CFleet(tmp_path, hosts=hosts)
    try:
        args = [command, "--version", "v0.9.0", "--targets",
                "mu2etem@mu2e-mc1-worker-05,mu2ecrv@mu2e-mc1-worker-05,mu2ebatch@mu2e-mc1-worker-05"]
        if command == "install":
            args.insert(1, "--yes")
        result = fleet.deploy(*args)
        assert result.rc == 1, result  # the expected account's missing home is a skip with an error code
        targets = by_target(fleet)
        crv, batch, tem = ("%s@%s" % (a, W05) for a in ("mu2ecrv", "mu2ebatch", "mu2etem"))
        assert (targets[crv]["status"], targets[crv]["code"]) == ("absent", "I_NO_HOME"), targets[crv]
        assert (targets[batch]["status"], targets[batch]["code"]) == ("skipped", "E_HOME_MISSING"), targets[batch]
        assert "does not exist" in targets[crv]["detail"] and "does not exist" in targets[batch]["detail"]
        assert targets[tem]["status"] in {"plan": ("in-scope", "planned"), "sandbox": ("passed",),
                                          "install": ("installed",)}[command], targets[tem]
        for account in ("mu2ecrv", "mu2ebatch"):
            home = fleet.home(W05, account)
            assert not home.exists() and not home.is_symlink(), "%s: the home was created" % account
            assert not [c for c in fleet.stub_calls() if c["home"].startswith(str(home))], account
        steps = [r for r in fleet.journal(fleet.last_run()) if r["event"] == "step" and r.get("target") in (crv, batch)
                 and r.get("step") not in ("plan", "pre-state")]
        assert not steps, steps
    finally:
        fleet.close()


def test_a_held_lock_is_retried_then_blocked(fleet):
    lock = fleet.home(W16, "mu2etem") / ".mu2edaq" / "state" / "install.lock"
    lock.mkdir(parents=True)
    (lock / "owner.mu2e-mc1-worker-16.4242").write_text("host=mu2e-mc1-worker-16\npid=4242\n")
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16",
                          env={"MU2EDAQ_DOTFILES_LOCK_RETRIES": "2"})
    assert result.rc == 1, result
    target = by_target(fleet)["mu2etem@%s" % W16]
    assert (target["status"], target["code"]) == ("blocked", "E_LOCK_HELD")
    pre_states = [r for r in fleet.journal(fleet.last_run()) if r["event"] == "step" and r["step"] == "pre-state"]
    assert [r["outcome"] for r in pre_states] == ["lock", "lock", "lock"]
    assert fleet.stub_calls("install") == []


def test_a_failing_install_is_a_failure(fleet):
    ctl = fleet.home(W16, "mu2etem") / ".stub-ctl"
    ctl.mkdir()
    (ctl / "install-rc").write_text("7\n")
    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets",
                          "mu2etem@mu2e-mc1-worker-16,mu2etem@mu2e-mc1-worker-05")
    assert result.rc == 2, result
    targets = by_target(fleet)
    assert (targets["mu2etem@%s" % W16]["status"], targets["mu2etem@%s" % W16]["code"]) == ("failed", "E_RC_SYNTAX")
    assert targets["mu2etem@%s" % W05]["status"] == "installed"
    assert "smoke test failed" in targets["mu2etem@%s" % W16]["detail"]


def test_local_modes(fleet):
    host_env = fleet.hosts[W16]["env"]

    def local_env(account):
        env = on_host_env(fleet.fleet_file, W16, account, fleet.root)
        env.update(USER=account, LOGNAME=account, MU2EDAQ_PAYLOAD_PATH=host_env["MU2EDAQ_PAYLOAD_PATH"],
                   MU2EDAQ_PAYLOAD_TMPDIR=host_env["MU2EDAQ_PAYLOAD_TMPDIR"])
        return env

    result = fleet.deploy("install", "--yes", "--local", "--version", "v0.9.1", env=local_env("mu2etem"))
    assert result.rc == 0, result
    (target,) = cfleet.CFleet.result(fleet.last_run())["targets"]
    assert target["target"] == "mu2etem@%s" % W16 and target["status"] == "installed"
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.1"
    assert [c for c in fleet.ssh_calls() if c["argv"] != ["-V"]] == []  # only the probe's ssh -V
    meta = json.loads((fleet.last_run() / "meta.json").read_text())
    assert meta["selection"]["local"] == "login" and meta["ssh_config"] is None

    result = fleet.deploy("verify", "--local-accounts", "mu2etem,mu2edaq", "--version", "v0.9.1",
                          env=local_env("root"))
    assert result.rc == 1, result  # mu2edaq is not installed
    targets = by_target(fleet)
    assert targets["mu2etem@%s" % W16]["status"] == "verified" and targets["mu2etem@%s" % W16]["access"] == "root"
    assert targets["mu2edaq@%s" % W16]["code"] == "W_NOT_INSTALLED"
    assert [c for c in fleet.ssh_calls() if c["argv"] != ["-V"]] == []
