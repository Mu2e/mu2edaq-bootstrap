"""Helpers for the stream D tests (report tool): fake fleets, inventories, a local release repository, runners.

Python 3.9, standard library plus PyYAML. Nothing here touches the real HOME, the real /tmp/krb5cc* or the network:
the report runs with an operator HOME under tmp_path, the fake ssh of tests/fakes, payload work directories inside
each fake host's sandbox (MU2EDAQ_PAYLOAD_TMPDIR) and a release repository on local disk.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
STUB_TREE = HERE / "stub-tree"
SCHEMA_DIR = REPO / "share" / "schema"

sys.path.insert(0, str(HERE))
import jsonschema_lite  # noqa: E402

FAKES_BIN = REPO / "tests" / "fakes" / "bin"


def schema(name):
    """A schema of share/schema (``status-v1``, ``fleet-report-v1``, ``installed-v1``)."""
    return jsonschema_lite.load(SCHEMA_DIR / ("%s.json" % name))


def validate(doc, name):
    return jsonschema_lite.validate(doc, schema(name))


# --------------------------------------------------------------------------------------------------------------
# fleets and inventories
# --------------------------------------------------------------------------------------------------------------
def fleet_topology(hosts, defaults=None, root=None):
    """A fake-fleet topology whose hosts carry the payload test hooks: MU2EDAQ_PAYLOAD_PATH puts the fakes first on
    the payload's PATH, MU2EDAQ_PAYLOAD_TMPDIR keeps the payload directory inside the host sandbox."""
    topo = {"defaults": defaults or {"shell": "/bin/bash", "fs": {"source": "/dev/mapper/almalinux-home",
                                                                     "fstype": "xfs"}},
            "hosts": {}}
    for fqdn, spec in hosts.items():
        spec = dict(spec or {})
        env = dict(spec.get("env") or {})
        if root is not None:
            env.setdefault("MU2EDAQ_PAYLOAD_TMPDIR", str(Path(root) / "hosts" / fqdn / "fs" / "tmp"))
        env.setdefault("MU2EDAQ_PAYLOAD_PATH", "%s:/usr/sbin:/usr/bin:/sbin:/bin" % FAKES_BIN)
        spec["env"] = env
        topo["hosts"][fqdn] = spec
    return topo


def write_inventory(path, entries, groups=None):
    """A cluster-tools style mu2e_daq.yaml: ``entries`` are ``(hostname, group, proxy_jump-or-None)``."""
    groups = groups or {}
    doc = {"grouplist": sorted({e[1] for e in entries}), "groups": groups, "hosts": []}
    for hostname, group, jump in entries:
        item = {"hostname": hostname, "group": group}
        if jump is not None:
            item["proxy_jump"] = jump
        doc["hosts"].append(item)
    Path(path).write_text(yaml.safe_dump(doc, sort_keys=False))
    return Path(path)


def release_repo(path, tags=("v0.9.0", "v0.9.1")):
    """A local git repository with annotated, VERSION-matching tags (git ls-remote works on its path)."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t",
               GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")

    def git(*args):
        subprocess.run(["git", "-C", str(path)] + list(args), env=env, check=True, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)

    git("init", "-q")
    commits = {}
    for tag in tags:
        (path / "VERSION").write_text(tag[1:] + "\n")
        git("add", "VERSION")
        git("commit", "-q", "-m", tag)
        git("tag", "-a", tag, "-m", tag)
        commits[tag] = subprocess.run(["git", "-C", str(path), "rev-parse", tag + "^{commit}"], env=env, check=True,
                                      stdout=subprocess.PIPE).stdout.decode().strip()
    return path, commits


def short_tmpdir(prefix="d5"):
    """A short directory under /tmp (ssh ControlPath directories must fit a Unix socket path)."""
    return Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))


def operator_env(tmp_path, fleet_env=None, extra=None):
    """Environment for running the report as an operator: a private HOME and settings that keep it hermetic."""
    home = Path(tmp_path) / "operator-home"
    home.mkdir(parents=True, exist_ok=True)
    env = {
        "HOME": str(home),
        "PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin" % FAKES_BIN,
        "LC_ALL": "C",
        "PYTHONPATH": str(REPO / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        # No connection pacing in the fake fleet unless a test asks for it (tests/fleet/test_P_pacing.py).
        "MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "0",
        "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "0.5",
    }
    if os.environ.get("SYSTEMROOT"):
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    env.update(fleet_env or {})
    env.update(extra or {})
    return env


def run_report(args, env, timeout=240, cwd=None):
    """Run ``python -m mu2edaq_bootstrap.report.cli ARGS`` -> (rc, stdout, stderr)."""
    proc = subprocess.run([sys.executable, "-m", "mu2edaq_bootstrap.report.cli"] + [str(a) for a in args],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                          cwd=str(cwd or Path(env["HOME"])))
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


# --------------------------------------------------------------------------------------------------------------
# read-only proof (H-16)
# --------------------------------------------------------------------------------------------------------------
def snapshot(top, skip=()):
    """``{relative path: (type, mode, size, mtime_ns, content digest)}`` of everything under ``top``.

    ``skip``: relative directory prefixes whose *contents* are ignored (their own entry is still recorded only
    when not listed).
    """
    top = Path(top)
    out = {}
    for dirpath, dirnames, filenames in os.walk(str(top)):
        rel_dir = os.path.relpath(dirpath, str(top))
        rel_dir = "" if rel_dir == "." else rel_dir
        if any(rel_dir == s or rel_dir.startswith(s + os.sep) for s in skip):
            dirnames[:] = []
            continue
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            rel = os.path.join(rel_dir, name) if rel_dir else name
            if any(rel == s for s in skip):
                continue
            st = os.lstat(str(path))
            digest = None
            if path.is_file() and not path.is_symlink():
                digest = hashlib_file(path)
            out[rel] = (st.st_mode, st.st_size, st.st_mtime_ns, digest)
    return out


def hashlib_file(path):
    import hashlib

    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def diff_snapshots(before, after):
    """Human-readable differences between two snapshots (empty when identical)."""
    lines = []
    for rel in sorted(set(before) | set(after)):
        if rel not in after:
            lines.append("removed %s" % rel)
        elif rel not in before:
            lines.append("created %s" % rel)
        elif before[rel] != after[rel]:
            lines.append("changed %s: %s -> %s" % (rel, before[rel], after[rel]))
    return lines


# --------------------------------------------------------------------------------------------------------------
# status documents
# --------------------------------------------------------------------------------------------------------------
def clean_status(host="mu2e-mgr-01.fnal.gov", account="mu2eshift", version="v0.9.1", commit=None, home=None,
                 inode=1000, fs_source="/dev/mapper/almalinux-home", fs_type="xfs", installed=True):
    """A schema-valid status/1 document of a healthy installed account (tests mutate it)."""
    short = host.split(".", 1)[0]
    home = home or "/home/%s" % account
    commit = commit or ("1" * 40)
    pinned = ["B94450DBD9531A10F22952440C158B13A02A4BF4"]
    doc = {
        "schema": "mu2edaq-dotfiles/status/1",
        "collected_at": "2026-12-08T15:04:05Z",
        "host": host, "short": short, "account": account, "uid": 55438, "home": home,
        "home_stat": {"exists": True, "owner": account, "owner_uid": 55438, "owner_ok": True, "mode": "0750",
                      "writable": True, "inode": inode, "fs_source": fs_source, "fs_type": fs_type,
                      "fs_target": "/home"},
        "home_id": None,
        "installed": installed,
        "version": version if installed else None,
        "commit": commit if installed else None,
        "release_id": ("%s-20261208T150405Z" % version) if installed else None,
        "installed_at": "2026-12-08T15:04:05Z" if installed else None,
        "installed_by": "unknown@%s" % short if installed else None,
        "host_class": "mgr",
        "stub_api": "1" if installed else None,
        "safe_mode": {"active": not installed, "reason": None if installed else "no-runtime",
                      "current": "ok" if installed else "missing"},
        "integrity": {"status": "clean" if installed else "not-installed", "modified": [], "missing": [],
                      "unexpected": [], "manifest_sha256_ok": True if installed else None},
        "legacy": {"files": [], "controlroom_block": [], "helpers": []},
        "clone": {"present": installed, "ok": True if installed else None, "head": commit if installed else None,
                  "tag": version if installed else None, "detached": True if installed else None,
                  "origin": "https://github.com/Mu2e/mu2edaq-bootstrap.git" if installed else None},
        "update": {"mode": "prompt", "available": False, "check_failing": False,
                   "latest": {"status": "none", "tag": None, "tag_object": None, "commit": None,
                              "checked": 1796757766, "host": short},
                   "snooze": None},
        "lock": {"install": {"state": "free", "owner": None, "age_s": None},
                 "check": {"state": "free", "owner": None, "age_s": None}, "staging": []},
        "backups": {"count": 1, "bytes": 4096, "latest": "20261208T150405Z"},
        "trust": {"pinned": pinned if installed else [], "release": pinned if installed else [],
                  "signer_fpr": pinned[0] if installed else None, "signer_pinned": True if installed else None},
        "packages": {
            "tools": [{"name": "git", "required": True, "min_version": "2.30", "found": True, "version": "2.52.1",
                       "path": "/usr/bin/git", "ok": True},
                      {"name": "gh", "required": True, "min_version": None, "found": True, "version": "2.104.0",
                       "path": "/usr/bin/gh", "ok": True}],
            "packages": [{"name": "mu2edaq-shifter-tools", "ref": "t01.02.00", "present": True, "status": "clean",
                          "rc": 0}]},
        "shells": {"login": "/bin/bash", "login_ok": True, "available": {"bash": "5.1.8", "sh": "present",
                                                                         "tcsh": None},
                   "syntax": [{"shell": "bash", "file": ".bashrc", "ok": True}], "tcshrc": False},
        "kerberos": {
            "k5login": {"present": True, "mode": "0644", "owner_ok": True, "principals_count": 12, "malformed": 0,
                        "duplicates": 0},
            "keytab": {"dir": home + "/.krb5", "expected": account + ".keytab", "present": True,
                       "files": [{"name": account + ".keytab", "mode": "0600", "owner_ok": True,
                                  "principals": ["%s/mu2edaq/mu2e.fnal.gov@FNAL.GOV" % account], "unknown": 0}]},
            "ccache": {"default": "FILE:/tmp/krb5cc_55438", "shared_present": False, "shared_has_person": False,
                       "private_count": 1, "stale_count": 0}},
        "ssh": {"dir_mode": "0700", "dir_ok": True, "config_mode": "0600", "config_ok": True, "config_managed": True,
                "config_parse_ok": True, "keys": 2, "keys_perms_bad": 0,
                "expectations": {"checked": 4, "failed": 0, "failures": []},
                "selector": {"present": True, "config": home + "/.config/mu2edaq/cluster-tools/mu2e_daq.yaml",
                             "ok": True}},
        "git": {"version": "2.52.1", "gitconfig_managed": True, "user_block": False, "use_config_only": True,
                "gh": {"present": True, "version": "2.104.0", "hosts_yml": False}},
        "vault": {"addr": "https://mu2e-mgr-01.fnal.gov:8200", "reachable": None, "token_file": False,
                  "bao": "2.6.6", "login": "off", "secrets": "off"},
        "secrets_scan": {"files_scanned": 4, "findings": 0, "files": [],
                         "secrets_env": {"present": False, "mode": None, "mode_ok": None, "keys": 0}},
        "issues": [],
        "exit_code": 0,
    }
    return doc


def raw_record(status, host, account, groups=("DAQ Control",), host_class="mgr", reach="ok", absent=False,
               mode="login", facts=None, error=None, jump=None, jump_user=None, attempts=None):
    """A report-raw/1 record (what --out DIR/raw holds) around a status document."""
    short = host.split(".", 1)[0]
    if attempts is None:
        attempts = [{"mode": mode, "login": account if mode == "login" else "root", "reach": reach, "rc": 0,
                     "secs": 1.0}]
    return {
        "schema": "mu2edaq-dotfiles/report-raw/1",
        "key": "%s@%s" % (account, host),
        "host": {"fqdn": host, "short": short, "class": host_class, "groups": list(groups), "jump": jump,
                 "jump_user": jump_user},
        "account": account, "kind": None, "expected": False, "attempts": attempts, "reach": reach,
        "absent": absent, "payload_rc": 100 if absent else (0 if status is not None else None), "error": error,
        "facts": facts or {}, "status": status, "status_rc": 0 if status is not None else None, "stderr": "",
        "collected_at": status["collected_at"] if status else ("2026-12-08T15:04:05Z" if absent else None),
        "collector": {"via": "ssh", "mode": mode if reach == "ok" else None, "run": "fixture"},
    }


def write_json(path, doc):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    return Path(path)


def copy_stub_tree(dest):
    """A writable copy of the stub tree (tests may add files to it)."""
    shutil.copytree(str(STUB_TREE), str(dest))
    return Path(dest)
