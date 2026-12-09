#!/usr/bin/env python3
"""Test stub of ``mu2edaq-dotfiles`` (stream C fixture; INTERFACES 8, 9.1-9.4).

The real tool is stream A4's POSIX sh program. This stand-in implements, with the contract's options and exit
codes, the subset the deploy tool drives: ``install``, ``status --json``, ``verify``, ``uninstall``, ``rollback``,
``disable``/``enable`` and ``version``. Anything else exits 2. It keeps the contract's on-disk layout
(``~/.mu2edaq/{current,releases,state,backups}``, MANIFEST, INSTALLED.*, ``state/home-id``, ``history.log``),
so the deploy tool's journal, domains, drift policies and rollback can be tested end to end on the fake fleet.

``status --json`` has every top-level key of 9.4; the sections deploy acts on (``integrity``, ``lock``,
``backups``, ``legacy``, ``home_id``, ``home_stat``, ``safe_mode``) have the shapes of stream D's
``share/schema/status-v1.json``, the 9.4 field list; the other sections are placeholders. Each backup set holds an
index ``.mu2edaq-backup`` (``file=legacy|drift <sha256> <path>``), and ``uninstall --restore latest`` restores the
legacy files over all sets, newest copy first, as the real tool does; ``--restore`` is checked before anything
changes.

Differences from the real tool, on purpose: no GnuPG (the tag is checked for VERSION and HEAD only, the trust
fingerprints are recorded), no smoke tests, no packages step, and the installed stubs are the tree's ``home/``
files verbatim.

Test hooks:

- ``SHIM_C_STUBLOG``: every invocation appends a JSON line (command, argv, home, fleet host and user) there;
- ``<home>/.stub-ctl/<command>-rc``: exit with that status at once (after logging), printing
  ``{"result":"injected"}``;
- ``<home>/.stub-ctl/<command>-sleep``: sleep that many seconds first (``install`` holds its lock meanwhile).

Python 3.9, standard library only.
"""

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

HEADER = "# Managed by mu2edaq-bootstrap (stub API 1)"
STUBS = {
    "bashrc": ".bashrc",
    "bash_profile": ".bash_profile",
    "bash_logout": ".bash_logout",
    "profile": ".profile",
    "cshrc": ".cshrc",
    "login": ".login",
    "logout": ".logout",
    "gitconfig": ".gitconfig",
    "ssh_config": ".ssh/config",
}
LEGACY = (".bashrc", ".bash_profile", ".bash_logout", ".aliases", ".profile")
BACKUP_INDEX = ".mu2edaq-backup"  # in each backup set: "file=legacy|drift <sha256> <path>" (never restored)
RT = Path(__file__).resolve().parents[1]  # runtime/ of a source tree, or an installed release directory
TOP = RT.parent if RT.name == "runtime" else None


class Fail(Exception):
    def __init__(self, rc, result, detail):
        super().__init__(detail)
        self.rc, self.result, self.detail = rc, result, detail


# ------------------------------------------------------------------------------------------------ helpers
def utc_compact():
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def utc_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def fqdn():
    # gethostname, never getfqdn: getfqdn resolves the name through DNS, which took minutes on the GitHub macOS
    # runner (test_C_remote_scripts::test_status_without_a_tree_and_with_the_stub timed out at 120 s there).
    return os.environ.get("FAKE_FLEET_HOST") or socket.gethostname()


def short():
    return fqdn().split(".", 1)[0]


def who():
    return os.environ.get("MU2EDAQ_PERSON") or "unknown"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inode_of(path):
    """The inode as ``stat`` reports it (the fake fleet's stat honours fs.inode overrides)."""
    try:
        proc = subprocess.run(["stat", "-L", "-c", "%i", str(path)], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True, timeout=20)
        if proc.returncode == 0 and proc.stdout.strip().isdigit():
            return int(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return os.stat(str(path)).st_ino


def mdq(home):
    return home / ".mu2edaq"


def read_kv(path):
    out = {}
    try:
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep:
                out[key.strip()] = value.strip()
    except OSError:
        return None
    return out


def history(home, action, from_id, to_id, run):
    state = mdq(home) / "state"
    state.mkdir(parents=True, exist_ok=True)
    with open(str(state / "history.log"), "a") as handle:
        handle.write("%s %s %s %s %s@%s %s\n" % (utc_iso(), action, from_id or "-", to_id or "-", who(), short(),
                                                 run or "-"))


def current_release(home):
    link = mdq(home) / "current"
    if not link.is_symlink():
        return None
    target = link.resolve()
    return target if target.is_dir() else None


def installed_info(home):
    rel = current_release(home)
    if rel is None:
        return None
    try:
        return json.loads((rel / "INSTALLED.json").read_text())
    except (OSError, ValueError):
        return None


def manifest_entries(release):
    out = []
    try:
        for line in (release / "MANIFEST").read_text().splitlines():
            digest, _sep, rel = line.partition("  ")
            if rel:
                out.append((digest, rel))
    except OSError:
        pass
    return out


def integrity(home):
    rel = current_release(home)
    if rel is None:
        return {"status": "not-installed", "modified": [], "missing": [], "unexpected": []}
    modified, missing = [], []
    for digest, path in manifest_entries(rel):
        target = home / path
        if not target.is_file():
            missing.append(path)
        elif sha256(target) != digest:
            modified.append(path)
    status = "drift" if modified or missing else "clean"
    return {"status": status, "modified": modified, "missing": missing, "unexpected": []}


def is_managed(path):
    try:
        with open(str(path), "r", errors="replace") as handle:
            return handle.readline().startswith(HEADER)
    except OSError:
        return False


def vkey(tag):
    try:
        return tuple(int(part) for part in tag.lstrip("v").split("."))
    except ValueError:
        return None


def git(clone, *args):
    proc = subprocess.run(["git", "-C", str(clone)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
                                                            GIT_CONFIG_GLOBAL=os.devnull))
    return proc.returncode, proc.stdout.strip()


def emit(obj, as_json):
    if as_json:
        sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")
    else:
        for key in sorted(obj):
            sys.stdout.write("%s: %s\n" % (key, obj[key]))


# ------------------------------------------------------------------------------------------------ install
class Lock:
    def __init__(self, home):
        self.dir = mdq(home) / "state" / "install.lock"
        self.owner = self.dir / ("owner.%s.%d" % (short(), os.getpid()))

    def __enter__(self):
        self.dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.dir.mkdir()
        except FileExistsError:
            raise Fail(3, "lock-busy", "install.lock is held") from None
        self.owner.write_text("host=%s\npid=%d\nstarted=%d\nperson=%s\nversion=stub\ncmd=install\n"
                              % (short(), os.getpid(), int(time.time()), who()))
        return self

    def __exit__(self, *exc):
        shutil.rmtree(str(self.dir), ignore_errors=True)


def cmd_install(ns, home):
    if ns.source and not ns.version:
        src = Path(ns.source)
        if not ns.allow_unsigned_dev or ns.trust_fingerprint:
            raise Fail(6, "trust", "an install from --source needs --allow-unsigned-dev and no --trust-fingerprint")
        version = "dev-0000000"
    else:
        # A tag install from the default clone, or (INTERFACES 8, A4) from the repository --source DIR: deploy
        # runs the INSTALLED release's tool as "install --source ~/.mu2edaq/bootstrap --version V".
        src = Path(ns.source) if ns.source else mdq(home) / "bootstrap"
        if not ns.version:
            raise Fail(2, "usage", "install needs --version without --source")
        version = ns.version
        if not (src / ".git").exists():
            raise Fail(4, "precondition", "no clone at %s" % src)
        try:
            tree_version = (src / "VERSION").read_text().strip()
        except OSError:
            tree_version = ""
        if tree_version != version.lstrip("v"):
            raise Fail(6, "trust", "VERSION %s does not match %s" % (tree_version, version))
        rc_tag, tag_commit = git(src, "rev-parse", "--verify", "-q", "refs/tags/%s^{commit}" % version)
        rc_head, head = git(src, "rev-parse", "HEAD")
        if rc_tag or rc_head or tag_commit != head:
            raise Fail(6, "trust", "the clone is not at the tag %s" % version)
    pinned_file = mdq(home) / "state" / "trust-pinned" / "signers.fpr"
    if not pinned_file.exists() and not ns.trust_fingerprint and not (ns.source and not ns.version):
        raise Fail(6, "trust", "first install without --trust-fingerprint: no trust anchor")
    before = installed_info(home)
    if before and not ns.allow_downgrade and vkey(version) and vkey(before.get("version") or ""):
        if vkey(version) < vkey(before["version"]):
            raise Fail(4, "downgrade", "installed %s is newer than %s (use --allow-downgrade)"
                       % (before["version"], version))
    drift = integrity(home)
    drifted = sorted(drift["modified"] + drift["missing"]) if before else []
    legacy = [name for name in sorted(set(STUBS.values()) | set(LEGACY))
              if (home / name).is_file() and not is_managed(home / name)]
    if drifted and ns.on_drift == "abort":
        raise Fail(1, "drift", "managed files changed: %s (use --on-drift backup or keep)" % ", ".join(drifted))
    if ns.dry_run:
        return 0, {"result": "dry-run", "version": version, "drift": drifted, "legacy": legacy,
                   "source": str(src), "trust": list(ns.trust_fingerprint or [])}

    with Lock(home):
        sleep = ctl_value(home, "install-sleep")
        if sleep:
            time.sleep(float(sleep))
        stamp = utc_compact()
        releases = mdq(home) / "releases"
        releases.mkdir(parents=True, exist_ok=True)
        rid = "%s-%s" % (version, stamp)
        n = 1
        while (releases / rid).exists():
            n += 1
            rid = "%s-%s.%d" % (version, stamp, n)
        tmp = releases / (rid + ".tmp")
        shutil.rmtree(str(tmp), ignore_errors=True)
        shutil.copytree(str(src / "runtime"), str(tmp))
        shutil.copytree(str(src / "home"), str(tmp / "home"))
        commit = git(src, "rev-parse", "HEAD")[1] if (src / ".git").exists() else "0" * 40
        info = {"schema": "mu2edaq-dotfiles/installed/1", "version": version, "commit": commit, "release_id": rid,
                "installed_at": utc_iso(), "installed_by": "%s@%s" % (who(), short()),
                "account": os.environ.get("USER", ""), "host_class": ns.host_class or "mc2", "stub_api": 1,
                "signer_fpr": None, "deploy_run": ns.deploy_run, "trust": list(ns.trust_fingerprint or [])}
        (tmp / "INSTALLED.sh").write_text("".join("MU2EDAQ_DF_%s='%s'\n" % (k.upper(), "" if v is None else v)
                                                  for k, v in sorted(info.items()) if k != "trust"))
        (tmp / "INSTALLED.csh").write_text("".join("set MU2EDAQ_DF_%s='%s'\n" % (k.upper(), "" if v is None else v)
                                                   for k, v in sorted(info.items()) if k != "trust"))
        os.rename(str(tmp), str(releases / rid))
        rel = releases / rid

        backup = None
        kept = []
        to_backup = list(legacy)
        if ns.on_drift == "backup":
            to_backup += [p for p in drifted if (home / p).is_file()]
        if ns.on_drift == "keep":
            kept = [p for p in drifted if (home / p).is_file()]
        if to_backup:
            backup = stamp
            while (mdq(home) / "backups" / backup).exists():  # one set per install: wait for a new second
                time.sleep(0.25)
                backup = utc_compact()
            bdir = mdq(home) / "backups" / backup
            index = []
            for path in sorted(set(to_backup)):
                dest = bdir / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(home / path), str(dest))
                index.append("file=%s %s %s\n" % ("legacy" if path in legacy else "drift", sha256(dest), path))
            (bdir / BACKUP_INDEX).write_text("".join(index))
            os.chmod(str(bdir), 0o700)
        for name, target in sorted(STUBS.items()):
            if target in kept:
                continue
            dest = home / target
            dest.parent.mkdir(parents=True, exist_ok=True)
            if target == ".ssh/config":
                os.chmod(str(dest.parent), 0o700)
            tmpf = dest.with_name(dest.name + ".mu2edaq-tmp")
            shutil.copyfile(str(rel / "home" / name), str(tmpf))
            os.rename(str(tmpf), str(dest))
        entries = []
        for name, target in STUBS.items():
            entries.append((sha256(rel / "home" / name), target))
        for path in sorted(rel.rglob("*")):
            if path.is_file() and path.name not in ("MANIFEST", "INSTALLED.json"):
                entries.append((sha256(path), str(path.relative_to(home))))
        entries.sort(key=lambda item: item[1].encode())
        (rel / "MANIFEST").write_text("".join("%s  %s\n" % item for item in entries))
        info["manifest_sha256"] = sha256(rel / "MANIFEST")
        (rel / "INSTALLED.json").write_text(json.dumps(info, sort_keys=True) + "\n")
        link_tmp = mdq(home) / ".current.tmp"
        if link_tmp.is_symlink() or link_tmp.exists():
            link_tmp.unlink()
        os.symlink("releases/%s" % rid, str(link_tmp))
        os.rename(str(link_tmp), str(mdq(home) / "current"))
        state = mdq(home) / "state"
        if not (state / "home-id").exists():
            (state / "home-id").write_text("uuid=%s\nhost=%s\npath=%s\ninode=%d\ncreated=%s\n"
                                           % (uuid.uuid4(), fqdn(), home, inode_of(home), utc_iso()))
        if not pinned_file.exists() and ns.trust_fingerprint:
            pinned_file.parent.mkdir(parents=True, exist_ok=True)
            pinned_file.write_text("".join("%s\n" % f for f in ns.trust_fingerprint))
        history(home, "install", before.get("release_id") if before else None, rid, ns.deploy_run)
    return 0, {"result": "installed", "version": version, "release_id": rid,
               "from_release_id": before.get("release_id") if before else None, "backup": backup,
               "legacy": legacy, "drift": drifted, "kept": kept, "trust": list(ns.trust_fingerprint or [])}


# ------------------------------------------------------------------------------------------------ status
def cmd_status(ns, home):
    info = installed_info(home)
    integ = integrity(home)
    hid = read_kv(mdq(home) / "state" / "home-id")
    home_inode = inode_of(home) if home.is_dir() else None
    if hid is not None:
        hid = dict(hid, valid=(hid.get("path") == str(home) and hid.get("inode") == str(home_inode)))
    # lock and backups in the shapes of stream D's share/schema/status-v1.json (the 9.4 field list)
    free = {"state": "free", "owner": None, "age_s": None}
    lock_dir = mdq(home) / "state" / "install.lock"
    install_lock = dict(free)
    if lock_dir.is_dir():
        owners = sorted(p.name for p in lock_dir.iterdir())
        install_lock = {"state": "held", "owner": owners[0] if owners else None,
                        "age_s": max(0, int(time.time() - lock_dir.stat().st_mtime))}
    releases_dir = mdq(home) / "releases"
    staging = sorted(".mu2edaq/releases/" + p.name for p in releases_dir.glob("*.tmp")) if releases_dir.is_dir() \
        else []
    lock = {"install": install_lock, "check": dict(free), "staging": staging}
    backups_dir = mdq(home) / "backups"
    backups = sorted(p.name for p in backups_dir.iterdir() if p.is_dir()) if backups_dir.is_dir() else []
    backup_bytes = sum(f.stat().st_size for f in backups_dir.rglob("*") if f.is_file()) if backups else 0
    legacy = [{"path": name, "class": "hand-edited"} for name in LEGACY
              if (home / name).is_file() and not is_managed(home / name)]
    disabled = (mdq(home) / "disable").exists() or (mdq(home) / ("disable." + short())).exists()
    issues = []
    if integ["status"] == "drift":
        issues.append({"code": "W_DRIFT", "severity": "warn", "detail": ", ".join(integ["modified"] + integ["missing"]),
                       "hint": "mu2edaq-dotfiles diff; repair"})
    if not info:
        issues.append({"code": "W_NOT_INSTALLED", "severity": "warn", "detail": "not installed", "hint": "install"})
    if legacy:
        issues.append({"code": "W_LEGACY_FILES", "severity": "warn", "detail": ", ".join(x["path"] for x in legacy),
                       "hint": "review"})
    if disabled:
        issues.append({"code": "W_DISABLED", "severity": "warn", "detail": "kill switch present", "hint": "enable"})
    exit_code = 1 if integ["status"] == "drift" else 0
    info = info or {}
    obj = {
        "schema": "mu2edaq-dotfiles/status/1", "collected_at": utc_iso(), "host": fqdn(), "short": short(),
        "account": os.environ.get("USER", ""), "uid": int(os.environ.get("FAKE_FLEET_UID") or os.getuid()),
        "home": str(home),
        "home_stat": {"exists": home.is_dir(), "writable": os.access(str(home), os.W_OK), "inode": home_inode},
        "home_id": hid, "installed": bool(info), "version": info.get("version"), "commit": info.get("commit"),
        "release_id": info.get("release_id"), "installed_at": info.get("installed_at"),
        "installed_by": info.get("installed_by"), "host_class": info.get("host_class"),
        "stub_api": info.get("stub_api"),
        "safe_mode": {"active": disabled, "reason": "disable file" if disabled else None},
        "integrity": integ, "legacy": {"files": legacy},
        "clone": {"present": (mdq(home) / "bootstrap" / ".git").exists()}, "update": {"status": "unknown"},
        "lock": lock, "backups": {"count": len(backups), "bytes": backup_bytes,
                                  "latest": backups[-1] if backups else None},
        "trust": {"pinned": (mdq(home) / "state" / "trust-pinned" / "signers.fpr").exists()},
        "packages": {}, "shells": {}, "kerberos": {}, "ssh": {}, "git": {}, "vault": {}, "secrets_scan": {},
        "issues": issues, "exit_code": exit_code,
        "stub": {"rt": str(RT), "network": not ns.no_network},
    }
    emit(obj, ns.json)
    return exit_code


def cmd_verify(ns, home):
    integ = integrity(home)
    rc = 0 if integ["status"] == "clean" else 1
    if ns.json:
        emit({"schema": "mu2edaq-dotfiles/verify/1", "integrity": integ, "exit_code": rc}, True)
    else:
        for kind in ("modified", "missing", "unexpected"):
            for path in integ[kind]:
                sys.stdout.write("%s %s\n" % (kind, path))
    return rc


# ------------------------------------------------------------------------------------------------ others
def write_stubs_from(home, release):
    for name, target in STUBS.items():
        dest = home / target
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(release / "home" / name), str(dest))


def restore_plan(home, which):
    """``(backup set, path)`` pairs that ``uninstall --restore WHICH`` puts back, or ``None``. A UTC name: every
    file of that set. ``latest`` (as the real tool defines it): the legacy files over all sets, the newest copy of
    each path winning; without any legacy entry, the newest set."""
    backups = mdq(home) / "backups"
    names = sorted(p.name for p in backups.iterdir() if p.is_dir()) if backups.is_dir() else []
    if which != "latest":
        bdir = backups / which
        if which not in names:
            return None
        files = sorted(str(p.relative_to(bdir)) for p in bdir.rglob("*") if p.is_file() and p.name != BACKUP_INDEX)
        return [(which, path) for path in files] or None
    newest = {}
    for name in names:
        try:
            lines = (backups / name / BACKUP_INDEX).read_text().splitlines()
        except OSError:
            continue
        for line in lines:
            kind, _sep, rest = line.partition(" ")
            path = rest.partition(" ")[2]
            if kind == "file=legacy" and path and (backups / name / path).is_file():
                newest[path] = name
    if newest:
        return sorted((name, path) for path, name in newest.items())
    return restore_plan(home, names[-1]) if names else None


def cmd_uninstall(ns, home):
    before = installed_info(home)
    plan = []
    if ns.restore:  # checked before anything changes, as the real tool does
        plan = restore_plan(home, ns.restore)
        if not plan:
            raise Fail(4, "precondition", "no backup %s to restore" % ns.restore)
    for target in STUBS.values():
        path = home / target
        if path.is_file() and is_managed(path):
            path.unlink()
    link = mdq(home) / "current"
    if link.is_symlink():
        link.unlink()
    shutil.rmtree(str(mdq(home) / "releases"), ignore_errors=True)
    for name, rel in plan:
        dest = home / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(mdq(home) / "backups" / name / rel), str(dest))
    history(home, "uninstall", before.get("release_id") if before else None, None, None)
    restored = sorted({name for name, _rel in plan})
    sys.stdout.write("uninstalled%s\n" % (" (restored from %s)" % " ".join(restored) if restored else ""))
    return 0


def cmd_rollback(ns, home):
    cur = current_release(home)
    releases = sorted(p.name for p in (mdq(home) / "releases").iterdir() if p.is_dir() and not p.name.endswith(".tmp")) \
        if (mdq(home) / "releases").is_dir() else []
    target = ns.to
    if target is None:
        older = [r for r in releases if cur is not None and r < cur.name]
        target = older[-1] if older else None
    if not target or target not in releases:
        raise Fail(4, "precondition", "no release to roll back to")
    rel = mdq(home) / "releases" / target
    write_stubs_from(home, rel)
    link_tmp = mdq(home) / ".current.tmp"
    if link_tmp.is_symlink():
        link_tmp.unlink()
    os.symlink("releases/%s" % target, str(link_tmp))
    os.rename(str(link_tmp), str(mdq(home) / "current"))
    history(home, "rollback", cur.name if cur else None, target, None)
    sys.stdout.write("rolled back to %s\n" % target)
    return 0


def cmd_switch(ns, home):
    name = "disable" + ("." + short() if ns.host else "")
    path = mdq(home) / name
    if ns.command == "disable":
        mdq(home).mkdir(exist_ok=True)
        path.write_text("")
    elif path.exists():
        path.unlink()
    history(home, ns.command, None, None, None)
    return 0


def cmd_version(ns, home):
    version = "unknown"
    if TOP is not None and (TOP / "VERSION").is_file():
        version = "v" + (TOP / "VERSION").read_text().strip()
    elif (RT / "INSTALLED.json").is_file():
        version = json.loads((RT / "INSTALLED.json").read_text()).get("version", "unknown")
    sys.stdout.write("mu2edaq-dotfiles %s (stream C test stub)\n" % version)
    return 0


def ctl_value(home, name):
    try:
        return (home / ".stub-ctl" / name).read_text().strip()
    except OSError:
        return None


# ------------------------------------------------------------------------------------------------ main
def parser():
    top = argparse.ArgumentParser(prog="mu2edaq-dotfiles")
    sub = top.add_subparsers(dest="command")
    p = sub.add_parser("install")
    p.add_argument("--version")
    p.add_argument("--source")
    p.add_argument("--home")
    p.add_argument("--host-class")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-network", action="store_true")
    p.add_argument("--on-drift", choices=("abort", "backup", "keep"), default="abort")
    packages = p.add_mutually_exclusive_group()
    packages.add_argument("--no-packages", action="store_true")
    packages.add_argument("--packages-only", action="store_true")
    p.add_argument("--trust-fingerprint", action="append")
    p.add_argument("--allow-downgrade", action="store_true")
    p.add_argument("--allow-unsigned-dev", action="store_true")
    p.add_argument("--deploy-run")
    p.add_argument("--skip-smoke", action="store_true")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p.add_argument("--home")
    p.add_argument("--no-network", action="store_true")
    p.add_argument("--operator-principal")
    p = sub.add_parser("verify")
    p.add_argument("--home")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("uninstall")
    p.add_argument("--restore")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("rollback")
    p.add_argument("--to")
    p.add_argument("--yes", action="store_true")
    for name in ("disable", "enable"):
        p = sub.add_parser(name)
        p.add_argument("--host", action="store_true")
    sub.add_parser("version")
    return top


COMMANDS = {"install": cmd_install, "status": cmd_status, "verify": cmd_verify, "uninstall": cmd_uninstall,
            "rollback": cmd_rollback, "disable": cmd_switch, "enable": cmd_switch, "version": cmd_version}


def main(argv):
    ns = parser().parse_args(argv)
    if ns.command not in COMMANDS:
        sys.stderr.write("mu2edaq-dotfiles (stub): unsupported command %r\n" % ns.command)
        return 2
    home = Path(getattr(ns, "home", None) or os.environ.get("HOME", "/nonexistent"))
    log = os.environ.get("SHIM_C_STUBLOG")
    if log:
        with open(log, "a") as handle:
            handle.write(json.dumps({"cmd": ns.command, "argv": argv, "home": str(home), "rt": str(RT),
                                     "host": os.environ.get("FAKE_FLEET_HOST"), "user": os.environ.get("USER"),
                                     "t": time.time()}, sort_keys=True) + "\n")
    injected = ctl_value(home, ns.command + "-rc")
    if injected is not None:
        emit({"result": "injected", "exit_code": int(injected)}, True)
        return int(injected)
    if ns.command != "install":
        sleep = ctl_value(home, ns.command + "-sleep")
        if sleep:
            time.sleep(float(sleep))
    try:
        result = COMMANDS[ns.command](ns, home)
    except Fail as exc:
        if getattr(ns, "json", False):
            emit({"result": exc.result, "detail": exc.detail, "exit_code": exc.rc}, True)
        sys.stderr.write("mu2edaq-dotfiles (stub): %s\n" % exc.detail)
        return exc.rc
    if isinstance(result, tuple):
        rc, obj = result
        obj["exit_code"] = rc
        emit(obj, getattr(ns, "json", False))
        return rc
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
