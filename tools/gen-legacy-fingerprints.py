#!/usr/bin/env python3
"""Generate share/legacy-fingerprints.json: sha256 of every historical legacy login file.

The installer's adoption step (INTERFACES section 12) and the report use this table to tell a
pristine legacy template (safe to replace; backed up anyway) from a hand-edited file (backed
up and listed for manual review in ~/.mu2edaq/local/).

Sources, read-only (only "git log", "git ls-tree" and "git cat-file" are run; no checkout,
fetch or index write; GIT_OPTIONAL_LOCKS=0):

  mu2edaq-shifter-tools   login/{bashrc,bash_profile,bash_logout,aliases,profile}
                          installed by install-login.sh as ~/.<name>
  Bootstrap               dotFiles/{.bashrc,.bash_profile}, copied to ~ by hand

Every commit reachable from any ref (git log --all --full-history) that touches one of those
paths is visited; the blob at that commit is hashed. A content version is attributed to the
earliest commit (committer time, then sha) that carries it.

Output: a JSON object keyed by sha256 hex:
  {"<sha256>": {"source": "mu2edaq-shifter-tools", "path": "login/bashrc",
                "commit": "<sha7>", "date": "YYYY-MM-DD", "installed_as": ".bashrc"}}
sorted keys, two-space indent, trailing newline. Deterministic for a given repo state.

Exit codes: 0 ok; 1 --check found a stale file; 2 usage, repo or schema error.
Python 3.9, standard library only (PyYAML not needed).
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = "share/legacy-fingerprints.json"

# source name -> (environment variable for the repo path, {path in repo: installed name in $HOME})
SOURCES = {
    "mu2edaq-shifter-tools": ("MU2EDAQ_SHIFTER_TOOLS_REPO", {
        "login/bashrc": ".bashrc",
        "login/bash_profile": ".bash_profile",
        "login/bash_logout": ".bash_logout",
        "login/aliases": ".aliases",
        # login/profile existed only in the first commit (b5c84d4) and was installed as ~/.profile.
        "login/profile": ".profile",
    }),
    "Bootstrap": ("MU2EDAQ_BOOTSTRAP_REPO", {
        "dotFiles/.bashrc": ".bashrc",
        "dotFiles/.bash_profile": ".bash_profile",
    }),
}

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA7_RE = re.compile(r"^[0-9a-f]{7}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ENTRY_KEYS = ("source", "path", "commit", "date", "installed_as")


class GitError(Exception):
    pass


def _git(repo, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_PAGER="cat", LC_ALL="C")
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    proc = subprocess.run(["git", "-C", str(repo), "--no-pager"] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, check=False)
    if proc.returncode != 0:
        raise GitError("git %s failed in %s: %s" % (" ".join(args), repo,
                                                     proc.stderr.decode("utf-8", "replace").strip()))
    return proc.stdout


def collect(source, repo, paths):
    """Return {sha256: (commit_time, entry)} for every historical version of PATHS in REPO."""
    if not (Path(repo) / ".git").exists() and not Path(repo, "HEAD").exists():
        raise GitError("%s is not a git repository" % repo)
    log = _git(repo, "log", "--all", "--full-history", "--date=short",
               "--format=%H %ct %cd", "--", *sorted(paths)).decode("ascii")
    found = {}
    blob_hash = {}
    for line in log.splitlines():
        if not line.strip():
            continue
        commit, ctime, date = line.split(" ")
        tree = _git(repo, "ls-tree", "-z", commit, "--", *sorted(paths)).decode("utf-8")
        for rec in tree.split("\0"):
            if not rec:
                continue
            meta, path = rec.split("\t", 1)
            mode, otype, blob = meta.split(" ")
            if otype != "blob" or path not in paths:
                continue
            if blob not in blob_hash:
                blob_hash[blob] = hashlib.sha256(_git(repo, "cat-file", "blob", blob)).hexdigest()
            digest = blob_hash[blob]
            key = (int(ctime), commit, source, path)
            entry = {"source": source, "path": path, "commit": commit[:7], "date": date,
                     "installed_as": paths[path]}
            if digest not in found or key < found[digest][0]:
                found[digest] = (key, entry)
    return found


def generate(repos):
    """REPOS: {source: path}. Returns the fingerprint table (a dict ready for JSON)."""
    merged = {}
    for source in sorted(repos):
        paths = SOURCES[source][1]
        for digest, (key, entry) in collect(source, repos[source], paths).items():
            if digest in merged:
                other_key, other = merged[digest]
                if (other["source"], other["path"], other["installed_as"]) != \
                        (entry["source"], entry["path"], entry["installed_as"]):
                    print("gen-legacy-fingerprints: note: %s is both %s:%s and %s:%s; keeping the earlier"
                          % (digest[:12], other["source"], other["path"], entry["source"], entry["path"]),
                          file=sys.stderr)
                if key < other_key:
                    merged[digest] = (key, entry)
            else:
                merged[digest] = (key, entry)
    return {digest: merged[digest][1] for digest in sorted(merged)}


def dumps(table):
    return json.dumps(table, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def validate(table):
    """Schema check of a fingerprint table. Returns a list of error strings."""
    errors = []
    if not isinstance(table, dict):
        return ["top level: expected a JSON object"]
    if not table:
        errors.append("top level: no fingerprints")
    for digest, entry in table.items():
        where = "%s" % digest[:16]
        if not SHA256_RE.match(digest):
            errors.append("%s: key is not a lower-case sha256 hex digest" % where)
        if not isinstance(entry, dict):
            errors.append("%s: entry is not an object" % where)
            continue
        keys = set(entry)
        if keys != set(ENTRY_KEYS):
            errors.append("%s: keys must be exactly %s (got %s)" % (where, ", ".join(ENTRY_KEYS),
                                                                  ", ".join(sorted(keys))))
            continue
        if not all(isinstance(entry[k], str) for k in ENTRY_KEYS):
            errors.append("%s: every value must be a string" % where)
            continue
        if entry["source"] not in SOURCES:
            errors.append("%s: unknown source %r" % (where, entry["source"]))
            continue
        paths = SOURCES[entry["source"]][1]
        if entry["path"] not in paths:
            errors.append("%s: unknown path %r for %s" % (where, entry["path"], entry["source"]))
        elif entry["installed_as"] != paths[entry["path"]]:
            errors.append("%s: installed_as %r does not match %s" % (where, entry["installed_as"], entry["path"]))
        if not SHA7_RE.match(entry["commit"]):
            errors.append("%s: commit %r is not a 7-character sha" % (where, entry["commit"]))
        if not DATE_RE.match(entry["date"]):
            errors.append("%s: date %r is not YYYY-MM-DD" % (where, entry["date"]))
    return errors


def default_repo(source):
    """Sibling checkout: next to this repo, or next to the superproject when run from wt/<name>."""
    for parent in (REPO_ROOT.parent, REPO_ROOT.parent.parent):
        cand = parent / source
        if cand.is_dir():
            return cand
    return REPO_ROOT.parent / source


def _version():
    try:
        return (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="gen-legacy-fingerprints.py",
        description="Hash every historical version of the legacy login files (read-only on the source repos).")
    ap.add_argument("--version", action="version", version="%(prog)s " + _version())
    ap.add_argument("--shifter-tools-repo", metavar="DIR",
                    help="mu2edaq-shifter-tools checkout (env MU2EDAQ_SHIFTER_TOOLS_REPO; default: sibling)")
    ap.add_argument("--bootstrap-repo", metavar="DIR",
                    help="collaboration Bootstrap checkout (env MU2EDAQ_BOOTSTRAP_REPO; default: sibling)")
    ap.add_argument("-o", "--output", metavar="FILE",
                    help="output JSON (env MU2EDAQ_FINGERPRINTS; default %s)" % DEFAULT_OUTPUT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="write nothing; exit 1 if the output file is stale")
    mode.add_argument("--stdout", action="store_true", help="print the JSON to stdout and write nothing")
    mode.add_argument("--validate", metavar="FILE", nargs="?", const="",
                      help="only schema-check FILE (default: the output file); needs no source repos")
    args = ap.parse_args(argv)

    if args.output:
        out = Path(args.output)
    elif os.environ.get("MU2EDAQ_FINGERPRINTS"):
        out = Path(os.environ["MU2EDAQ_FINGERPRINTS"])
    else:
        out = REPO_ROOT / DEFAULT_OUTPUT

    if args.validate is not None:
        target = Path(args.validate) if args.validate else out
        try:
            table = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print("gen-legacy-fingerprints: cannot read %s: %s" % (target, exc), file=sys.stderr)
            return 2
        errors = validate(table)
        for err in errors:
            print("gen-legacy-fingerprints: %s: %s" % (target, err), file=sys.stderr)
        return 2 if errors else 0

    cli = {"mu2edaq-shifter-tools": args.shifter_tools_repo, "Bootstrap": args.bootstrap_repo}
    repos = {}
    for source, (env_name, _paths) in SOURCES.items():
        repos[source] = Path(cli[source] or os.environ.get(env_name) or default_repo(source))
    try:
        table = generate(repos)
    except (GitError, OSError) as exc:
        print("gen-legacy-fingerprints: %s" % exc, file=sys.stderr)
        return 2
    errors = validate(table)
    if errors:
        for err in errors:
            print("gen-legacy-fingerprints: generated table invalid: %s" % err, file=sys.stderr)
        return 2
    text = dumps(table)
    if args.stdout:
        sys.stdout.write(text)
        return 0
    if args.check:
        try:
            current = out.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current != text:
            print("gen-legacy-fingerprints: stale: %s (run tools/gen-legacy-fingerprints.py)" % out,
                  file=sys.stderr)
            return 1
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(str(tmp), str(out))
    print("gen-legacy-fingerprints: wrote %d fingerprints to %s" % (len(table), out), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
