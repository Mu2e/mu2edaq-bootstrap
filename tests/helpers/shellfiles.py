#!/usr/bin/env python3
"""List shell files by dialect and run shellcheck on them (owner: stream E).

The dialect of a file follows docs/INTERFACES.md section 0:

* ``sh`` (POSIX):  ``*.sh`` and ``*.sh.in``; the ``home/`` stubs ``profile``, ``bashrc``,
  ``bash_profile`` and ``bash_logout``; scripts whose shebang is ``sh``/``dash``.
* ``bash``:        ``*.bash`` and ``*.bash.in``; ``runtime/libexec/mu2edaq-tail``; bash shebangs.
* ``csh`` (tcsh):  ``*.csh`` and ``*.csh.in``; the ``home/`` stubs ``cshrc``, ``login`` and
  ``logout``; csh/tcsh shebangs. shellcheck cannot read csh: these are listed, never checked.

Everything else (YAML, Python, TSV, ssh configs, docs ...) is ignored.

usage::

    python3 tests/helpers/shellfiles.py [--root DIR] [--dialect D] PATH...
    python3 tests/helpers/shellfiles.py --shellcheck [--severity style] PATH...

Without --shellcheck it prints ``<dialect><TAB><path>`` lines. With it, it runs
``shellcheck -x -P SCRIPTDIR -S <severity> -s <dialect>`` once per dialect and exits non-zero
when shellcheck reports anything (3 when shellcheck is not installed). Missing PATHs are skipped,
so CI can name directories that later streams create. Python 3.9, standard library only.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

SH_STUBS = {"profile", "bashrc", "bash_profile", "bash_logout"}
CSH_STUBS = {"cshrc", "login", "logout"}
BASH_FILES = {"runtime/libexec/mu2edaq-tail"}
SKIP_DIRS = {".git", "__pycache__", "venv", ".venv", "node_modules", "build", "dist", ".pytest_cache"}
INTERPRETERS = {"sh": "sh", "dash": "sh", "ash": "sh", "bash": "bash", "ksh": "ksh",
                "csh": "csh", "tcsh": "csh"}
VERSION = "1.0.0"


def shebang_dialect(path):
    # type: (Path) -> Optional[str]
    try:
        with open(str(path), "rb") as fh:
            first = fh.readline(256)
    except OSError:
        return None
    m = re.match(rb"^#!\s*(\S+)(?:\s+(\S+))?", first)
    if not m:
        return None
    prog = os.path.basename(m.group(1).decode("utf-8", "replace"))
    if prog == "env" and m.group(2):
        prog = os.path.basename(m.group(2).decode("utf-8", "replace"))
    return INTERPRETERS.get(prog)


def dialect(path, root):
    # type: (Path, Path) -> Optional[str]
    """The dialect of ``path`` (relative paths are judged against ``root``), or None."""
    try:
        rel = path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        rel = path.as_posix()
    name = path.name
    base = name[:-3] if name.endswith(".in") else name
    if rel in BASH_FILES:
        return "bash"
    parts = rel.split("/")
    if len(parts) == 2 and parts[0] == "home":
        if base in SH_STUBS:
            return "sh"
        if base in CSH_STUBS:
            return "csh"
    if base.endswith((".csh", ".tcsh")):
        return "csh"
    if base.endswith(".bash"):
        return "bash"
    if base.endswith(".sh"):
        return "sh"
    return shebang_dialect(path)


def iter_files(paths, root):
    # type: (Iterable[str], Path) -> List[Path]
    found = []  # type: List[Path]
    for p in paths:
        path = Path(p) if os.path.isabs(p) else root / p
        if path.is_file() and not path.is_symlink():
            found.append(path)
            continue
        if not path.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(path)):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                f = Path(dirpath) / fn
                if f.is_file() and not f.is_symlink():
                    found.append(f)
    return found


def classify(paths, root):
    # type: (Iterable[str], Path) -> List[Tuple[str, Path]]
    out = []
    for f in iter_files(paths, root):
        d = dialect(f, root)
        if d:
            out.append((d, f))
    return out


def run_shellcheck(files, severity, binary, root):
    # type: (List[Tuple[str, Path]], str, str, Path) -> int
    groups = {}  # type: Dict[str, List[str]]
    skipped = 0
    for d, f in files:
        if d == "csh":
            skipped += 1
            continue
        groups.setdefault(d, []).append(os.path.relpath(str(f), str(root)))
    rc = 0
    for d in sorted(groups):
        cmd = [binary, "-x", "-P", "SCRIPTDIR", "-S", severity, "-s", d] + groups[d]
        proc = subprocess.run(cmd, cwd=str(root))
        if proc.returncode != 0:
            rc = 1
    total = sum(len(v) for v in groups.values())
    summary = ", ".join("%s: %d" % (d, len(groups[d])) for d in sorted(groups)) or "none"
    print("shellcheck: %d file(s) checked (%s); %d csh file(s) left to tcsh -n" % (total, summary, skipped),
          file=sys.stderr)
    return rc


def main(argv=None):
    # type: (Optional[List[str]]) -> int
    ap = argparse.ArgumentParser(description="List shell files by INTERFACES section 0 dialect; "
                                             "optionally run shellcheck on them.")
    ap.add_argument("paths", nargs="*", help="files or directories (missing ones are skipped)")
    ap.add_argument("--root", default=None, help="repository root (default: two levels above this file)")
    ap.add_argument("--dialect", choices=("sh", "bash", "ksh", "csh"), help="only this dialect")
    ap.add_argument("--shellcheck", action="store_true", help="run shellcheck on the sh/bash files")
    ap.add_argument("--severity", default=os.environ.get("SHELLCHECK_SEVERITY", "style"),
                    choices=("error", "warning", "info", "style"), help="minimum severity (default style)")
    ap.add_argument("--shellcheck-bin", default=os.environ.get("SHELLCHECK", "shellcheck"))
    ap.add_argument("--version", action="version", version="%(prog)s " + VERSION)
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[2]
    files = classify(args.paths or ["."], root)
    if args.dialect:
        files = [(d, f) for d, f in files if d == args.dialect]
    if not args.shellcheck:
        for d, f in files:
            print("%s\t%s" % (d, os.path.relpath(str(f), str(root))))
        return 0
    binary = shutil.which(args.shellcheck_bin) or (args.shellcheck_bin if os.access(args.shellcheck_bin, os.X_OK) else None)
    if not binary:
        print("shellfiles: %s not found" % args.shellcheck_bin, file=sys.stderr)
        return 3
    return run_shellcheck(files, args.severity, binary, root)


if __name__ == "__main__":
    sys.exit(main())
