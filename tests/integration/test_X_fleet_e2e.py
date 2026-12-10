"""Stream X, deliverable 3: deploy (C) and report (D) on the fake fleet with the REAL runtime tree.

C's and D's own fleet tests stage contract stubs of mu2edaq-dotfiles. Here the release repository is this tree
(runtime, home, ssh, config, keys) with annotated tags signed by a THROWAWAY key, so every remote session runs the
real installer (GnuPG verification through the gpg shim's pass-through, smoke tests, MANIFEST, stubs), the real
status (D's schema), the real verify and the real rollback, and the report stages this tree's status. The fake
fleet (tests/fakes) supplies the hosts: mu2e-mgr-01 exports /home over NFS to mu2e-trk-01 and mu2e-dcs-01 (one
home domain per account), MC-1 workers sit behind g2gateway01 with local homes.

Hermetic: the release's generated packages/tools tables are emptied (no package is released, every tool is
"report only"), so the installer's packages step never reaches github.com; the remotes are file:// paths.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "X"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import x_helpers as x  # noqa: E402
import cfleet  # noqa: E402

A5 = x.a5()
JS = x.load_validator()
STATUS_SCHEMA = JS.load(x.SCHEMA_DIR / "status-v1.json")
INSTALLED_SCHEMA = JS.load(x.SCHEMA_DIR / "installed-v1.json")
REPORT_SCHEMA = JS.load(x.SCHEMA_DIR / "fleet-report-v1.json")

pytestmark = [pytest.mark.shell, pytest.mark.slow,
              pytest.mark.skipif(A5.GPG is None, reason="gpg is not installed")]

MGR, TRK, DCS = "mu2e-mgr-01.fnal.gov", "mu2e-trk-01.fnal.gov", "mu2e-dcs-01.fnal.gov"
W05, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
SELECT = ["--hosts", "mu2e-mgr-01,mu2e-trk-01,mu2e-dcs-01,mu2e-mc1-worker-05,mu2e-mc1-worker-16",
          "--accounts", "mu2etrk,mu2edcs,mu2etem"]
NFS_TARGETS = ("mu2etrk@" + MGR, "mu2etrk@" + TRK, "mu2edcs@" + MGR, "mu2edcs@" + TRK, "mu2edcs@" + DCS)


def offline(work, _version):
    """No package released, every tool report-only: the packages step stays off the network."""
    gen = work / "runtime" / "generated"
    rows = []
    for line in (gen / "packages.tsv").read_text().splitlines():
        cols = line.split("\t")
        cols[2] = "-"
        rows.append("\t".join(cols))
    (gen / "packages.tsv").write_text("".join(r + "\n" for r in rows))
    rows = []
    for line in (gen / "tools.tsv").read_text().splitlines():
        cols = line.split("\t")
        cols[3] = "none"
        rows.append("\t".join(cols))
    # A required tool no host has: every install ends with a warning (exit 1, "drift or warnings"), which
    # deploy must not report as drift.
    rows.append("\t".join(["mu2edaq-x-absent-tool", "1", "-", "none", "-", "-", "-", "-"]))
    (gen / "tools.tsv").write_text("".join(r + "\n" for r in sorted(rows)))


@pytest.fixture(scope="module")
def keys():
    ring = A5.Keyring()
    try:
        ring.generate("A")
        yield ring
    finally:
        ring.close()


@pytest.fixture
def fleet(tmp_path, keys):
    """The C fake fleet, with this tree's signed release repository as the deploy checkout and the remote."""
    a = keys.signers["A"]
    f = cfleet.CFleet(tmp_path)
    repo = A5.ReleaseRepo(tmp_path / "real-release")
    repo.commits = {}
    for version in ("0.9.0", "0.9.1"):
        x.release_tree(repo, version, a.pub, [a.fpr], mutate=offline)
        commit = repo.commit(version)
        repo.tag("v" + version, commit, signer=a)
        repo.commits["v" + version] = commit
    repo.publish()
    f.real = repo
    f.env.update({
        "MU2EDAQ_DOTFILES_CHECKOUT": str(repo.work),
        "MU2EDAQ_DOTFILES_REPO_URL": repo.url,
        # The real verifier runs gpg on the hosts: the shim records it and passes through to the real gpg,
        # which the hosts' PATH=/usr/bin:/bin may not reach (Homebrew on macOS).
        "SHIM_GPG_PASSTHROUGH": "1",
        "SHIM_REAL_PATH": os.path.dirname(A5.GPG),
    })
    yield f
    f.close()


def _report(fleet, *args, out):
    env = dict(fleet.env)
    proc = subprocess.run([sys.executable, "-m", "mu2edaq_bootstrap.report.cli", "--out", str(out)] + list(args),
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                          timeout=900, cwd=str(fleet.tmp))
    doc = json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None
    return proc, doc


def _targets(doc):
    return {t["key"]: t for t in doc["targets"]}


def test_plan_install_verify_and_report_with_the_real_tree(fleet, keys):
    a = keys.signers["A"]
    plan = fleet.deploy("plan", "--version", "v0.9.0", *SELECT)
    assert plan.rc == 0, plan
    domains = {d["id"]: d for d in json.loads((fleet.last_run() / "plan.json").read_text())["domains"]}
    nfs = [d for d in domains.values() if d["kind"] == "nfs"]
    assert sorted((d["account"], d["primary"], tuple(d["members"])) for d in nfs) == [
        ("mu2edcs", MGR, (MGR, DCS, TRK)), ("mu2etrk", MGR, (MGR, TRK))], domains

    result = fleet.deploy("install", "--yes", "--version", "v0.9.0", *SELECT)
    assert result.rc == 0, result
    statuses = fleet.statuses()
    assert statuses["mu2etrk@" + MGR] == statuses["mu2edcs@" + MGR] == "installed"
    assert statuses["mu2etrk@" + TRK] == statuses["mu2edcs@" + TRK] == statuses["mu2edcs@" + DCS] == "verified"
    assert statuses["mu2etem@" + W05] == statuses["mu2etem@" + W16] == "installed"
    run = fleet.last_run()
    for host, account in ((MGR, "mu2etrk"), (MGR, "mu2edcs"), (W05, "mu2etem"), (W16, "mu2etem")):
        info = fleet.installed(host, account)
        assert JS.validate(info, INSTALLED_SCHEMA) == []
        assert (info["version"], info["commit"]) == ("v0.9.0", fleet.real.commits["v0.9.0"])
        assert info["signer_fpr"] == a.fpr and info["deploy_run"] == run.name and info["account"] == account
        assert info["host_class"] == ("mgr" if host == MGR else "mc1-worker")
        home = fleet.home(host, account)
        assert (home / ".mu2edaq" / "current" / "init" / "bash.sh").is_file(), "the real runtime is installed"
        pinned = (home / ".mu2edaq" / "state" / "trust-pinned" / "signers.fpr").read_text()
        assert a.fpr in pinned
    # One install per home (the NFS homes once, on the server): the journal's install steps.
    steps = [r for r in fleet.journal(run) if r["event"] == "step" and r["step"] == "install"]
    assert sorted(r["target"] for r in steps) == sorted(["mu2etrk@" + MGR, "mu2edcs@" + MGR, "mu2etem@" + W05,
                                                         "mu2etem@" + W16])
    # C-4: the real install --json carries the keys deploy reads; post-state in D's shapes. The install's own
    # warning (the absent required tool) is a warning, not drift.
    for record in steps:
        assert record["outcome"] == "installed" and record["after"]["version"] == "v0.9.0"
        assert record["after"]["drift"] is False and record["after"]["home_id"]
        assert record["code"] is None and "install warnings: " in record["detail"], record
        assert "mu2edaq-x-absent-tool" in record["detail"]
    # The gpg pass-through really verified the tags on the hosts.
    assert [c for c in x.read_shim_log(fleet.shim_log, cmd="gpg") if "--verify" in " ".join(c["argv"])
            or "verify" in " ".join(c["argv"])]

    verify = fleet.deploy("verify", "--version", "v0.9.0", *SELECT)
    if verify.rc != 0:  # name the failing targets (pytest truncates the run's table)
        bad = [{k: r.get(k) for k in ("target", "outcome", "code", "detail", "attempts")}
               for r in fleet.journal(fleet.last_run()) if r.get("event") == "step" and r.get("outcome") != "verified"]
        sessions = [{k: r.get(k) for k in ("key", "rc", "reach", "secs", "stderr_tail", "timed_out")}
                    for r in fleet.journal(fleet.last_run()) if r.get("event") == "session" and r.get("rc")]
        pytest.fail("verify rc %s\nsteps: %s\nsessions: %s\n%s" % (
            verify.rc, json.dumps(bad, indent=1)[:4000], json.dumps(sessions, indent=1)[:3000], verify))
    assert set(fleet.statuses().values()) <= {"verified", "passed", "absent"}, fleet.statuses()

    # The report (D) stages this tree's real status on every target.
    out = fleet.tmp / "report1"
    proc, doc = _report(fleet, *SELECT, "--checks", "dotfiles,home,shells,git,ssh,secrets", out=out)
    assert doc is not None, proc.stderr
    assert proc.returncode in (0, 1), proc.stderr
    assert JS.validate(doc, REPORT_SCHEMA) == []
    targets = _targets(doc)
    for key in ("mu2etrk@" + MGR, "mu2edcs@" + DCS, "mu2etem@" + W05):
        target = targets[key]
        assert target["collected"] and target["dotfiles"]["installed"] is True, target
        # v0.9.1 is released: "u", update available (DESIGN C.2 matrix), and no drift.
        assert target["dotfiles"]["version"] == "v0.9.0" and target["symbol"] == "u", target
        codes = [i["code"] for i in target["issues"]]
        assert "W_UPDATE_AVAILABLE" in codes and "W_DRIFT" not in codes, codes
    raw = sorted((out / "raw").glob("*@*.json"))
    assert raw
    for path in raw:
        record = json.loads(path.read_text())
        status = record.get("status")
        if status:
            assert JS.validate(status, STATUS_SCHEMA) == [], path.name
    # Home domains: the report's view agrees with deploy's (server + clients = one domain).
    rdomains = [d for d in doc["domains"] if d["account"] == "mu2edcs"]
    assert len(rdomains) == 1 and sorted(rdomains[0]["members"]) == sorted([MGR, TRK, DCS]), rdomains

    # Drift on one host: the report shows it; deploy's verify sees it too.
    with open(str(fleet.home(W05, "mu2etem") / ".profile"), "a") as fh:
        fh.write("# a hand edit\n")
    out2 = fleet.tmp / "report2"
    proc, doc = _report(fleet, *SELECT, "--checks", "dotfiles,home,shells", out=out2)
    assert doc is not None and proc.returncode == 1, proc.stderr
    target = _targets(doc)["mu2etem@" + W05]
    assert target["symbol"] == "d" and "W_DRIFT" in [i["code"] for i in target["issues"]]
    assert ".profile" in json.dumps(target["dotfiles"])


def test_update_then_rollback_with_the_real_tool(fleet):
    sel = ["--hosts", "mu2e-mgr-01,mu2e-mc1-worker-05", "--accounts", "mu2etrk,mu2etem"]
    first = fleet.deploy("install", "--yes", "--version", "v0.9.0", *sel)
    assert first.rc == 0, first
    second = fleet.deploy("install", "--yes", "--version", "v0.9.1", *sel)
    assert second.rc == 0, second
    run = fleet.last_run()
    for host, account in ((MGR, "mu2etrk"), (W05, "mu2etem")):
        assert fleet.installed(host, account)["version"] == "v0.9.1"
    # The installed v0.9.0 tooling verified and installed v0.9.1 (deploy's security fix).
    sessions = list((run / "rounds").glob("*-install/out/*.stdout"))
    bodies = [p.read_text() for p in sessions]
    assert bodies and all('"installer":"installed"' in b for b in bodies if "install-session" in b), bodies
    back = fleet.deploy("rollback", "--run", run.name, "--yes")
    assert back.rc == 0, back
    for host, account in ((MGR, "mu2etrk"), (W05, "mu2etem")):
        info = fleet.installed(host, account)
        assert info["version"] == "v0.9.0", info
        home = fleet.home(host, account)
        pinned = (home / ".mu2edaq" / "state" / "trust-pinned" / "signers.fpr").read_text()
        assert pinned.strip(), "rollback keeps the pinned list"


def test_print_commands_and_ingest_with_the_real_tool(fleet):
    sel = ["--hosts", "mu2e-mgr-01,mu2e-trk-01", "--accounts", "mu2etrk"]
    printed = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--print-commands", *sel)
    assert printed.rc == 5, printed
    run = fleet.last_run()
    for _round in range(6):
        commands = run / "commands.sh"
        assert commands.is_file()
        proc = subprocess.run(["bash", str(commands)], env=fleet.env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=900)
        assert proc.returncode == 0, proc.stderr
        result = fleet.deploy("ingest", str(run))
        if result.rc != 5:
            break
    assert result.rc == 0, result
    statuses = fleet.statuses(run)
    assert statuses == {"mu2etrk@" + MGR: "installed", "mu2etrk@" + TRK: "verified"}
    assert fleet.installed(MGR, "mu2etrk")["version"] == "v0.9.0"


def test_report_and_deploy_read_the_same_shared_yaml_without_warnings(fleet):
    """C-6/D-5 through the real command lines: a --config with both tools' keys warns in neither, and (INTERFACES
    17.1 OD-10: report.* is part of FLEET_DEFAULTS) deploy's --show-config shows the report's keys too."""
    shared = fleet.tmp / "shared.yaml"
    shared.write_text("report: {checks: [dotfiles, home], fail_on: error}\nlock_retries: 2\nlimits: {total: 6}\n")
    shown = fleet.deploy("--show-config", "--config", str(shared))
    assert shown.rc == 0 and "unknown key" not in shown.out + shown.err, shown
    assert "report_fail_on" in shown.out and "report.fail_on" in shown.out, shown.out
    proc = subprocess.run([sys.executable, "-m", "mu2edaq_bootstrap.report.cli", "--show-config", "--config",
                           str(shared)], env=fleet.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=120, cwd=str(fleet.tmp))
    assert proc.returncode == 0 and "unknown key" not in proc.stdout + proc.stderr, proc
    assert "report_fail_on" in proc.stdout and '"error"' in proc.stdout


def test_uninstall_restore_latest_and_a_missing_set_with_the_real_tool(fleet):
    """C-4 against the real tool: "uninstall --restore latest" brings the legacy files back over the newest set
    (which holds a drifted managed .bashrc), and a named set that does not exist is refused by the tool before it
    changes anything."""
    home = fleet.home(W16, "mu2etem")
    (home / ".bashrc").write_text("# legacy bashrc\n")
    (home / ".profile").write_text("# legacy profile\n")
    target = ["--targets", "mu2etem@mu2e-mc1-worker-16"]
    assert fleet.deploy("install", "--yes", "--version", "v0.9.0", *target).rc == 0
    assert (home / ".bashrc").read_text().startswith("# Managed by mu2edaq-bootstrap")
    with open(str(home / ".bashrc"), "a") as handle:
        handle.write("# edited\n")
    second = fleet.deploy("install", "--yes", "--version", "v0.9.1", "--on-drift", "backup", *target)
    assert second.rc == 0, second
    sets = sorted(p.name for p in (home / ".mu2edaq" / "backups").iterdir())
    assert len(sets) == 2
    result = fleet.deploy("uninstall", "--yes", "--restore", "latest", *target)
    assert result.rc == 0, result
    assert (home / ".bashrc").read_text() == "# legacy bashrc\n"
    assert (home / ".profile").read_text() == "# legacy profile\n"
    assert not (home / ".mu2edaq" / "current").exists() and not (home / ".gitconfig").exists()
    assert fleet.statuses()["mu2etem@" + W16] == "uninstalled"
    # Install again, then ask for a set that does not exist: refused, nothing changed.
    assert fleet.deploy("install", "--yes", "--version", "v0.9.1", *target).rc == 0
    before = x.snapshot(home, skip=(".mu2edaq/state", ".mu2edaq/gnupg"))
    missing = fleet.deploy("uninstall", "--yes", "--restore", "20200101T000000Z", *target)
    assert missing.rc == 2, missing
    status = [t for t in fleet.result(fleet.last_run())["targets"] if t["target"] == "mu2etem@" + W16][0]
    assert status["status"] == "failed", status
    assert x.diff(before, x.snapshot(home, skip=(".mu2edaq/state", ".mu2edaq/gnupg"))) == []
    assert fleet.installed(W16, "mu2etem")["version"] == "v0.9.1"
