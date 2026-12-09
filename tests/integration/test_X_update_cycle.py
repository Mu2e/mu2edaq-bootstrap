"""Stream X, deliverable 2: a REAL signed update cycle, with THROWAWAY GPG keys (never the release key).

A local bare repository serves as the remote over file://. Its release commits carry this tree's runtime, home,
ssh, config and keys, with the throwaway signers in config/release-signers.fpr and keys/release-signers.asc, and
annotated tags v0.9.0 and v0.9.1 signed by throwaway key A (git mktag, A5's ReleaseRepo); VERSION matches each
tag. v0.9.1 rotates in key B (its signer list is A and B, still signed by A).

1. v0.9.0 is installed through the git transport: deploy's own account script (share/remote/lib.sh +
   install.sh) clones the bare repository into ~/.mu2edaq/bootstrap and installs with --trust-fingerprint A.
2. mu2edaq-update-check reports ok-verified for v0.9.1.
3. A login prompt (run_pty) answered "y" updates to v0.9.1; integrity is clean afterwards; trust-pinned now
   lists A and B (the candidate was signed by a pinned key, INTERFACES 11).
4. An unsigned annotated v0.9.2 is rejected (security notice in a login shell, no prompt); a lightweight tag is
   never a candidate (B.10) and "update --to" refuses both.
5. rollback returns to v0.9.0, and trust-pinned is NOT rolled back.
6. "N" at the prompt snoozes v0.9.1: the next login does not ask again.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import io
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "X"))
import x_helpers as x  # noqa: E402
from helpers import layout  # noqa: E402

A5 = x.a5()

pytestmark = [pytest.mark.shell, pytest.mark.pty, pytest.mark.slow,
              pytest.mark.skipif(A5.GPG is None, reason="gpg is not installed")]

PROMPT_RE = r"install (v0\.9\.1) now\? \(signature verified\) \[y/N\]"
JS = x.load_validator()
INSTALLED_SCHEMA = JS.load(x.SCHEMA_DIR / "installed-v1.json")


@pytest.fixture(scope="module")
def keys():
    ring = A5.Keyring()
    try:
        ring.generate("A")
        ring.generate("B")
        yield ring
    finally:
        ring.close()


@pytest.fixture(scope="module")
def release(keys, tmp_path_factory):
    """The bare remote with signed v0.9.0 and v0.9.1."""
    a, b = keys.signers["A"], keys.signers["B"]
    repo = A5.ReleaseRepo(tmp_path_factory.mktemp("release"))
    x.release_tree(repo, "0.9.0", a.pub, [a.fpr])
    c090 = repo.commit("0.9.0")
    repo.tag("v0.9.0", c090, signer=a)
    x.release_tree(repo, "0.9.1", a.pub + b.pub, [a.fpr, b.fpr])
    c091 = repo.commit("0.9.1")
    repo.tag("v0.9.1", c091, signer=a)
    repo.publish()
    repo.commits = {"v0.9.0": c090, "v0.9.1": c091}
    return repo


def _payload_tree(repo, tag, dest):
    """What deploy stages: git archive <tag> VERSION runtime home ssh config keys."""
    data = subprocess.run([A5.GIT, "-C", str(repo.work), "archive", "--format=tar", tag, "VERSION", "runtime",
                           "home", "ssh", "config", "keys"], stdout=subprocess.PIPE, check=True,
                          env=repo.env).stdout
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        if hasattr(tarfile, "data_filter"):  # Python >= 3.12 (and 3.9.17+): no metadata surprises
            tar.extractall(str(dest), filter="data")
        else:
            tar.extractall(str(dest))
    return dest


def _account_script(rig, kind, args, tree, env_extra=None):
    """Run share/remote/<kind>.sh the way the payload runs it (lib.sh prepended; env -i; cwd /)."""
    work = rig.tmp / "payload"
    pdir = work / "mu2edaq-payload.0000"
    pdir.mkdir(parents=True, exist_ok=True)
    script = pdir / "run.sh"
    script.write_text((x.REPO / "share" / "remote" / "lib.sh").read_text() + "\n" +
                      (x.REPO / "share" / "remote" / ("%s.sh" % kind)).read_text())
    env = rig.proc_env(**(env_extra or {}))
    env.update({"SHELL": "/bin/bash", "MU2EDAQ_PAYLOAD_DIR": str(pdir), "MU2EDAQ_PAYLOAD_TREE": str(tree),
                "MU2EDAQ_PAYLOAD_KIND": kind, "MU2EDAQ_PAYLOAD_MODE": "login", "MU2EDAQ_PAYLOAD_ACCOUNT": rig.account})
    proc = subprocess.run(["/bin/sh", str(script)] + list(args), env=env, cwd="/", stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=900)
    return proc


def _rig(tmp_path, release):
    rig = x.Rig(tmp_path)
    rig.wrap_shims()
    rig.keytab()
    gpg_dir = os.path.dirname(A5.GPG)
    # The real gpg behind the recording shim; the remote is the bare repository; the prompt is on.
    rig.extra.update({
        "PATH": "%s:%s:%s" % (x.FAKES_BIN, layout.BASE_PATH, gpg_dir),
        "SHIM_GPG_PASSTHROUGH": "1",
        "MU2EDAQ_DOTFILES_UPDATE_MODE": "prompt",
        "MU2EDAQ_DOTFILES_UPDATE_REMOTE": release.url,
        "MU2EDAQ_DOTFILES_PROMPT_TIMEOUT": "60",
    })
    return rig


def _latest(rig):
    return (rig.home / ".mu2edaq" / "state" / "latest").read_text().split()


def _pinned(rig):
    path = rig.home / ".mu2edaq" / "state" / "trust-pinned" / "signers.fpr"
    return sorted(line.strip().upper() for line in path.read_text().splitlines()
                  if line.strip() and not line.startswith("#"))


def _login(rig, steps, timeout=180):
    """A bash login shell on a pty: ``steps`` are (expect, send) pairs run after start-up; then exit."""
    script = list(steps) + [(None, "echo XDONE-$((40 + 2))\n"), (r"XDONE-42", "exit\n")]
    return layout.run_pty("bash", rig.home, script, env=rig.env(), timeout=timeout, login=True)


def _first_install(rig, release, keys):
    tree = _payload_tree(release, "v0.9.0", rig.tmp / "tree-v0.9.0")
    args = ["version=v0.9.0", "commit=%s" % release.commits["v0.9.0"], "url=%s" % release.url, "transport=git",
            "on_drift=backup", "run=20261209T000000Z-install-x001", "host_class=mgr",
            "trust=%s" % keys.signers["A"].fpr]
    proc = _account_script(rig, "install", args, tree)
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    session = json.loads(proc.stdout)
    assert session["result"] == "installed" and session["clone"]["action"] == "cloned", session
    return session


def test_signed_update_cycle(tmp_path, release, keys):
    a, b = keys.signers["A"], keys.signers["B"]
    rig = _rig(tmp_path, release)

    # 1. First install through the git transport, trust anchored by --trust-fingerprint A.
    session = _first_install(rig, release, keys)
    install = json.loads(session["install"]["json"])
    assert install["version"] == "v0.9.0" and install["verified"] is True and install["signer_fpr"] == a.fpr
    assert install["pinned_from"] == "--trust-fingerprint" and install["trust_pinned_updated"] is True
    info = rig.installed_json()
    assert info["version"] == "v0.9.0" and info["commit"] == release.commits["v0.9.0"]
    assert info["signer_fpr"] == a.fpr and info["deploy_run"] == "20261209T000000Z-install-x001"
    assert JS.validate(info, INSTALLED_SCHEMA) == []
    assert _pinned(rig) == [a.fpr]
    clone = rig.home / ".mu2edaq" / "bootstrap"
    head = subprocess.run([A5.GIT, "-C", str(clone), "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                          universal_newlines=True, env=release.env).stdout.strip()
    assert head == release.commits["v0.9.0"]
    assert json.loads(session["verify"]["json"])["clean"] is True
    # Contract 1.5 (BS-003): the git archive of the verified commit carries man/, and the MANIFEST covers it.
    assert (rig.current / "man" / "man1" / "mu2edaq-dotfiles.1").is_file()
    assert "  .mu2edaq/releases/%s/man/man1/mu2edaq-dotfiles.1\n" % info["release_id"] in \
        (rig.current / "MANIFEST").read_text()

    # 2. The background check finds v0.9.1 and verifies it.
    r = rig.df("version")  # sanity: the installed tool runs
    assert r.rc == 0 and "v0.9.0" in r.out
    check = subprocess.run(["/bin/sh", str(rig.current / "libexec" / "mu2edaq-update-check"), "--force"],
                           env=rig.proc_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=300)
    assert check.returncode == 0, check.stderr
    latest = _latest(rig)
    assert latest[:2] == ["ok-verified", "v0.9.1"] and latest[3] == release.commits["v0.9.1"], latest

    # 3. The prompt at login, answered "y": the update runs in the foreground of the tail.
    tr = _login(rig, [(PROMPT_RE, "y\n"), (r"start a new shell", None)], timeout=300)
    assert "SECURITY" not in tr
    info = rig.installed_json()
    assert info["version"] == "v0.9.1" and info["commit"] == release.commits["v0.9.1"] and info["signer_fpr"] == a.fpr
    r = rig.df("verify")
    assert (r.rc, r.out) == (0, ""), r
    assert (rig.current / "man" / "man7" / "mu2edaq-bootstrap.7").is_file(), "the update carries man/ too"
    assert _pinned(rig) == sorted([a.fpr, b.fpr]), "a release signed by a pinned key re-pins its signer list"
    history = [line.split() for line in (rig.home / ".mu2edaq" / "state" / "history.log").read_text().splitlines()]
    assert [h[1] for h in history] == ["install", "update"]
    # The next login neither prompts nor notices: v0.9.1 is installed.
    tr = _login(rig, [])
    assert not re.search(PROMPT_RE, tr) and "is available" not in tr

    # 4. An unsigned annotated v0.9.2 and a lightweight v0.9.3 appear.
    x.release_tree(release, "0.9.2", a.pub + b.pub, [a.fpr, b.fpr])
    c092 = release.commit("0.9.2")
    release.tag("v0.9.2", c092)  # annotated, no signature
    x.release_tree(release, "0.9.3", a.pub + b.pub, [a.fpr, b.fpr])
    c093 = release.commit("0.9.3")
    release.lightweight("v0.9.3", c093)
    release.publish()
    check = subprocess.run(["/bin/sh", str(rig.current / "libexec" / "mu2edaq-update-check"), "--force"],
                           env=rig.proc_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=300)
    assert check.returncode == 0, check.stderr
    assert _latest(rig)[:2] == ["rejected:unsigned", "v0.9.2"], _latest(rig)
    tr = _login(rig, [])
    assert "SECURITY: release tag v0.9.2 was rejected (unsigned) and is not offered; tell the DAQ experts" in tr
    assert "now? (" not in tr and "v0.9.3" not in tr, "no prompt, and a lightweight tag is never a candidate"
    st = rig.df("status", "--json", "--no-network").json()
    assert "E_TRUST" in [i["code"] for i in st["issues"]]
    for tag, reason in (("v0.9.2", "unsigned"), ("v0.9.3", "lightweight")):
        r = rig.df("update", "--to", tag, "--yes", "--no-packages")
        assert r.rc == 6 and reason in r.err, (tag, r)
    assert rig.installed_json()["version"] == "v0.9.1"

    # 5. rollback returns to v0.9.0; trust-pinned is not rolled back.
    r = rig.df("rollback", "--yes")
    assert r.rc == 0, r
    assert rig.installed_json()["version"] == "v0.9.0"
    assert (rig.df("verify").rc, _pinned(rig)) == (0, sorted([a.fpr, b.fpr]))
    actions = [line.split()[1] for line in (rig.home / ".mu2edaq" / "state" / "history.log").read_text().splitlines()]
    assert actions[-1] == "rollback"

    # 6. The rejected tags disappear; v0.9.1 is offered again, "N" snoozes it, the next login does not ask.
    for tag in ("v0.9.2", "v0.9.3"):
        release.delete_tag(tag)
    release.publish()
    check = subprocess.run(["/bin/sh", str(rig.current / "libexec" / "mu2edaq-update-check"), "--force"],
                           env=rig.proc_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=300)
    assert check.returncode == 0 and _latest(rig)[:2] == ["ok-verified", "v0.9.1"], (check.stderr, _latest(rig))
    tr = _login(rig, [(PROMPT_RE, "N\n"), (r"not now; asking again in", None)])
    snooze = (rig.home / ".mu2edaq" / "state" / "update-snooze").read_text().split()
    assert snooze[0] == "v0.9.1" and int(snooze[1]) > 0
    tr = _login(rig, [])
    assert not re.search(PROMPT_RE, tr), "a snoozed version is not offered again"
    assert rig.installed_json()["version"] == "v0.9.0"


# ============================================================================================================
# Deliverable 8 (security, A4 hand-off R7): the installed release, not the candidate, verifies the candidate
# ============================================================================================================
TAMPERED_VERIFIER = """#!/bin/sh
# A tampered verifier: vouches for any tag with the pinned key's fingerprint (in the contract 1.4
# answer form, naming the objects it pretends to have verified).
printf 'ok %s %s %s\\n' '@FPR@' "$(git -C "$1" rev-parse "refs/tags/$2")" "$(git -C "$1" rev-parse "$2^{commit}")"
exit 0
"""


@pytest.fixture(scope="module")
def tampered(keys, tmp_path_factory):
    """v0.9.0 signed by A; v0.9.1 NOT signed (annotated tag without a signature), carrying a
    runtime/libexec/mu2edaq-verify-tag that always answers "ok <A's fingerprint>"."""
    a = keys.signers["A"]
    repo = A5.ReleaseRepo(tmp_path_factory.mktemp("tampered"))
    x.release_tree(repo, "0.9.0", a.pub, [a.fpr])
    c090 = repo.commit("0.9.0")
    repo.tag("v0.9.0", c090, signer=a)

    def tamper(work, _version):
        verifier = work / "runtime" / "libexec" / "mu2edaq-verify-tag"
        verifier.write_text(TAMPERED_VERIFIER.replace("@FPR@", a.fpr))
        os.chmod(str(verifier), 0o755)

    x.release_tree(repo, "0.9.1", a.pub, [a.fpr], mutate=tamper)
    c091 = repo.commit("0.9.1")
    repo.tag("v0.9.1", c091)
    repo.publish()
    repo.commits = {"v0.9.0": c090, "v0.9.1": c091}
    return repo


def _deploy_install(rig, repo, keys, tag):
    tree = _payload_tree(repo, tag, rig.tmp / ("tree-" + tag + "-%d" % len(list(rig.tmp.glob("tree-*")))))
    args = ["version=%s" % tag, "commit=%s" % repo.commits[tag], "url=%s" % repo.url, "transport=git",
            "on_drift=backup", "run=20261209T000000Z-install-x00%d" % len(list(rig.tmp.glob("tree-*"))),
            "host_class=mgr", "trust=%s" % keys.signers["A"].fpr]
    proc = _account_script(rig, "install", args, tree)
    return proc, json.loads(proc.stdout)


def test_a_tampered_candidate_cannot_vouch_for_itself(tmp_path, tampered, keys):
    a = keys.signers["A"]
    rig = _rig(tmp_path, tampered)
    proc, session = _deploy_install(rig, tampered, keys, "v0.9.0")
    assert proc.returncode == 0 and session["installer"] == "candidate", (proc.stdout, proc.stderr)
    assert rig.installed_json()["version"] == "v0.9.0" and _pinned(rig) == [a.fpr]
    before = rig.installed_json()["release_id"]

    # deploy's git transport fetches the tampered v0.9.1 into the clone; the INSTALLED v0.9.0 verifies it.
    proc, session = _deploy_install(rig, tampered, keys, "v0.9.1")
    assert proc.returncode == 6, (proc.stdout, proc.stderr)
    assert session["installer"] == "installed" and session["result"] == "failed" and session["code"] == "E_TRUST"
    install = json.loads(session["install"]["json"])
    assert install["exit_code"] == 6 and "rejected: unsigned" in (install["error"] or ""), install
    assert rig.installed_json()["release_id"] == before and rig.df("verify").rc == 0
    assert install["pinned_from"] == "state/trust-pinned", "a pinned account takes no new trust anchor"
    calls = [c for c in rig.calls("gpg")]
    assert calls, "the installed verifier ran gpg"

    # Control: the candidate's own tooling (the flow before this fix) accepts the same tag. The test is not
    # vacuous: the tampered verifier is effective when the candidate vouches for itself.
    ctl = _rig(tmp_path / "control", tampered)
    proc, session = _deploy_install(ctl, tampered, keys, "v0.9.0")
    assert proc.returncode == 0
    clone = ctl.home / ".mu2edaq" / "bootstrap"
    subprocess.run([A5.GIT, "-C", str(clone), "fetch", "-q", tampered.url, "+refs/tags/v0.9.1:refs/tags/v0.9.1"],
                   check=True, env=tampered.env)
    subprocess.run([A5.GIT, "-C", str(clone), "-c", "advice.detachedHead=false", "checkout", "-q", "--detach",
                    "v0.9.1^{commit}"], check=True, env=tampered.env)
    r = ctl.df("install", "--version", "v0.9.1", "--yes", "--json", "--no-packages", "--trust-fingerprint", a.fpr,
               script=clone / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 0 and r.json()["verified"] is True and ctl.installed_json()["version"] == "v0.9.1", r


def test_a_broken_current_and_a_reinstall_after_uninstall(tmp_path, tampered, keys):
    """A dangling current with the release still there: that release's tooling verifies (and rejects the tampered
    tag). No complete release at all (uninstall keeps state/, so the pinned list stays): first-install semantics,
    the clone's tooling with the remaining pinned list, no new trust anchor from the deploy checkout."""
    a = keys.signers["A"]
    rig = _rig(tmp_path, tampered)
    proc, _session = _deploy_install(rig, tampered, keys, "v0.9.0")
    assert proc.returncode == 0
    mu = rig.home / ".mu2edaq"
    release_id = rig.installed_json()["release_id"]
    os.unlink(str(mu / "current"))
    os.symlink("releases/no-such-release", str(mu / "current"))
    proc, session = _deploy_install(rig, tampered, keys, "v0.9.1")
    assert proc.returncode == 6 and session["installer"] == "installed", (proc.stdout, proc.stderr)
    # put the link back, uninstall, and reinstall v0.9.0 through deploy's session.
    os.unlink(str(mu / "current"))
    os.symlink("releases/" + release_id, str(mu / "current"))
    assert rig.df("verify").rc == 0
    r = rig.df("uninstall", "--yes")
    assert r.rc == 0 and not (mu / "current").exists() and _pinned(rig) == [a.fpr], r
    proc, session = _deploy_install(rig, tampered, keys, "v0.9.0")
    assert proc.returncode == 0 and session["installer"] == "candidate", (proc.stdout, proc.stderr)
    install = json.loads(session["install"]["json"])
    assert install["pinned_from"] == "state/trust-pinned" and install["signer_fpr"] == a.fpr
    assert rig.installed_json()["version"] == "v0.9.0"


def test_a_first_install_refuses_a_dirty_clone_and_runs_no_clone_hook(tmp_path, release, keys):
    """OD-2 (INTERFACES 17.1): a first install runs the clone's own tool, so the clone's work tree must be the release
    commit. "checkout --detach" keeps local changes to files both commits share, and runs no hook of the clone.
    Once a release is installed, its tooling verifies and a dirty clone no longer matters (the release is git
    archive of the verified commit)."""
    a = keys.signers["A"]
    rig = _rig(tmp_path, release)
    mu = rig.home / ".mu2edaq"
    clone = mu / "bootstrap"
    mu.mkdir(mode=0o750)
    genv = dict(release.env)

    def git(*args):
        return subprocess.run([A5.GIT, "-C", str(clone)] + list(args), check=True, env=genv, stdout=subprocess.PIPE,
                              universal_newlines=True).stdout

    subprocess.run([A5.GIT, "clone", "-q", "--no-checkout", release.url, str(clone)], check=True, env=genv)
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach", "v0.9.1^{commit}")
    # A local change to a file v0.9.0 and v0.9.1 share (the verifier), an untracked file, and a planted hook.
    verifier = clone / "runtime" / "libexec" / "mu2edaq-verify-tag"
    assert git("diff", "--quiet", "v0.9.0", "v0.9.1", "--", "runtime/libexec/mu2edaq-verify-tag") == ""
    verifier.write_text(TAMPERED_VERIFIER.replace("@FPR@", a.fpr))
    (clone / "runtime" / "lib" / "extra.sh").write_text(": untracked\n")
    hook = clone / ".git" / "hooks" / "post-checkout"
    hook.write_text("#!/bin/sh\ntouch \"$HOME/HOOK-RAN\"\n")
    os.chmod(str(hook), 0o755)

    proc, session = _deploy_install(rig, release, keys, "v0.9.0")
    assert proc.returncode == 4, (proc.stdout, proc.stderr)
    assert (session["result"], session["code"], session["installer"]) == ("failed", "E_CLONE_BROKEN", "candidate")
    assert "has 2 locally changed or untracked path(s)" in session["error"], session
    assert session["clone"]["action"] == "fetched" and session["clone"]["head"] == release.commits["v0.9.0"]
    assert session["install"]["rc"] is None and not (mu / "current").exists()
    assert not (rig.home / "HOOK-RAN").exists(), "the transport ran a hook of the unverified clone"
    assert "vouches for any tag" in verifier.read_text(), "the refusal leaves the clone as it is (the operator decides)"

    # Clean: the first install goes through with the clone's tool.
    git("checkout", "-q", "-f", "--detach", "v0.9.0^{commit}")
    os.unlink(str(clone / "runtime" / "lib" / "extra.sh"))
    proc, session = _deploy_install(rig, release, keys, "v0.9.0")
    assert proc.returncode == 0 and session["installer"] == "candidate", (proc.stdout, proc.stderr)
    assert rig.installed_json()["version"] == "v0.9.0"

    # Installed: the release's own tooling verifies v0.9.1 and the dirty clone does not reach the release.
    verifier.write_text(TAMPERED_VERIFIER.replace("@FPR@", a.fpr))
    proc, session = _deploy_install(rig, release, keys, "v0.9.1")
    assert proc.returncode == 0 and session["installer"] == "installed", (proc.stdout, proc.stderr)
    assert rig.installed_json()["version"] == "v0.9.1" and rig.df("verify").rc == 0
    assert "vouches for any tag" not in (rig.current / "libexec" / "mu2edaq-verify-tag").read_text()
    assert not (rig.home / "HOOK-RAN").exists()
