"""Stream R-FIX: one integrity rule set (INTERFACES 17.1 OD-3; review
performance-failure-modes-2; contract 1.4).

The TAIL used libexec/mu2edaq-integrity (A5) and status/verify/repair used A4's
df_integrity_scan, with different rules. Now df_integrity_scan runs mu2edaq-integrity, which
takes the stricter side of each point. One corpus, every case checked through both entry points:

1. an edited but well-formed MANIFEST (its sha256 differs from INSTALLED.json) is corrupt;
2. a symlink in a scanned release directory is unexpected (the drivers' [ -f ] follows it);
3. a FIFO in place of a managed file is missing and never opened (A4 hashed it and hung);
4. absolute, "." and ".." MANIFEST paths make it corrupt.

And the MANIFEST loop is linear: it appended to a string and to "$@" per line (quadratic).
"""

import json
import os
import subprocess
import time

import pytest

from helpers import layout

pytestmark = [pytest.mark.shell]


def _home(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    return home, home / ".mu2edaq" / "releases" / "test"


def _integrity(home, timeout=30):
    rel = home / ".mu2edaq" / "current"
    p = subprocess.run(["/bin/sh", str(rel / "libexec" / "mu2edaq-integrity"), "--json"], timeout=timeout,
                       env=layout.shell_env(home), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    return p.returncode, json.loads(p.stdout.decode())


def _verify(home, timeout=60):
    tool = home / ".mu2edaq" / "current" / "bin" / "mu2edaq-dotfiles"
    p = subprocess.run(["/bin/sh", str(tool), "verify", "--json"], timeout=timeout, env=layout.shell_env(home),
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, json.loads(p.stdout.decode())


def _rewrite_manifest(rel, lines, keep_hash=True):
    (rel / "MANIFEST").write_text("".join(l + "\n" for l in lines))
    if keep_hash:
        layout.set_manifest_sha256(rel)


def test_an_edited_well_formed_manifest_is_corrupt_everywhere(tmp_path, repo_root):
    home, rel = _home(tmp_path, repo_root)
    with open(str(home / ".bashrc"), "a") as fh:
        fh.write("alias mine=true\n")
    # Whoever edits .bashrc also "fixes" its MANIFEST line: well-formed, but not the installed one.
    lines = [l for l in (rel / "MANIFEST").read_text().splitlines()]
    lines = [("%s  .bashrc" % layout.sha256_file(home / ".bashrc")) if l.endswith("  .bashrc") else l for l in lines]
    _rewrite_manifest(rel, lines, keep_hash=False)
    rc, doc = _integrity(home)
    assert (rc, doc["status"]) == (4, "manifest-corrupt"), doc
    rc, doc = _verify(home)
    assert (rc, doc["state"]) == (1, "manifest-corrupt"), doc


def test_a_symlink_in_a_release_directory_is_unexpected_everywhere(tmp_path, repo_root):
    home, rel = _home(tmp_path, repo_root)
    os.symlink("/etc/hosts", str(rel / "sh.d" / "45-planted.sh"))
    want = ".mu2edaq/releases/test/sh.d/45-planted.sh"
    rc, doc = _integrity(home)
    assert rc == 1 and {"status": "unexpected", "path": want} in doc["files"], doc
    rc, doc = _verify(home)
    assert rc == 1 and doc["unexpected"] == [want], doc


def test_a_fifo_in_place_of_a_stub_is_missing_and_never_opened(tmp_path, repo_root):
    home, rel = _home(tmp_path, repo_root)
    (home / ".logout").unlink()
    os.mkfifo(str(home / ".logout"))
    rc, doc = _integrity(home, timeout=20)
    assert rc == 1 and {"status": "missing", "path": ".logout"} in doc["files"], doc
    rc, doc = _verify(home, timeout=30)       # a hashed FIFO blocks forever
    assert rc == 1 and doc["missing"] == [".logout"], doc


@pytest.mark.parametrize("bad", ["/etc/passwd", "../outside", ".mu2edaq/./x", "a//b"])
def test_a_bad_manifest_path_is_corrupt_everywhere(bad, tmp_path, repo_root):
    home, rel = _home(tmp_path, repo_root)
    lines = (rel / "MANIFEST").read_text().splitlines() + ["%s  %s" % ("0" * 64, bad)]
    lines.sort(key=lambda l: l[66:].encode())
    _rewrite_manifest(rel, lines)
    rc, doc = _integrity(home)
    assert (rc, doc["status"]) == (4, "manifest-corrupt"), doc
    rc, doc = _verify(home)
    assert doc["state"] == "manifest-corrupt", doc


def test_the_manifest_check_is_linear(tmp_path, repo_root):
    """2000 extra managed files: the quadratic loop needed seconds for this (bash as sh: 217 ms at
    400 lines in alma9, growing with the square); the linear one well under one."""
    home, rel = _home(tmp_path, repo_root)
    extra = rel / "host.d" / "many"
    extra.mkdir(parents=True)
    for i in range(2000):
        (extra / ("f%04d.sh" % i)).write_text("# %d\n" % i)
    layout.write_manifest(home, rel)
    t0 = time.monotonic()
    rc, doc = _integrity(home, timeout=120)
    secs = time.monotonic() - t0
    assert (rc, doc["status"]) == (0, "clean"), doc
    assert secs < 3.0, secs
