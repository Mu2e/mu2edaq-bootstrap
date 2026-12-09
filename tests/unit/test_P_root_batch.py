"""Root mode with several accounts in one session (contract 1.6, user decision 2026-12-09: root first on mgr and
mc1-worker): every file an account script writes belongs to that account, not to root.

Real ``runuser`` as root only (marker ``container``): ``docker run -u 0 ... python3 -m pytest -m container
tests/unit/test_P_root_batch.py``. The test creates two throwaway accounts and removes them again.
"""

import os
import pwd
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.payload import build_payload, new_nonce, parse_output  # noqa: E402

ACCOUNTS = ("mu2epbatch1", "mu2epbatch2")
SCRIPT = """umask 022
mkdir -p "$HOME/.mu2edaq/state" && printf '%s\\n' "$(id -un)" >"$HOME/.mu2edaq/state/owner"
printf '%s %s\\n' "$(id -u)" "$HOME"
"""


@pytest.mark.container
@pytest.mark.skipif(not (hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("runuser")
                         and shutil.which("useradd") and shutil.which("userdel")),
                    reason="needs root, runuser and useradd (container)")
def test_one_root_session_writes_each_accounts_files_as_that_account():
    created = []
    try:
        for name in ACCOUNTS:
            try:
                pwd.getpwnam(name)
            except KeyError:
                subprocess.run(["useradd", "-m", "-s", "/bin/bash", name], check=True)
                created.append(name)
        nonce = new_nonce()
        data = build_payload("install", nonce=nonce, accounts=list(ACCOUNTS), mode="root", tree_tar=None, args=[],
                             script=SCRIPT, account_timeout=30)
        proc = subprocess.run(["/bin/sh", "-s"], input=data, capture_output=True, timeout=120,
                              env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"})
        assert proc.returncode == 0, proc.stderr
        frames = parse_output(proc.stdout.decode(), nonce)
        assert sorted(frames) == sorted(ACCOUNTS)
        for name in ACCOUNTS:
            entry = pwd.getpwnam(name)
            assert frames[name].rc == 0, frames[name].stderr
            assert frames[name].body == "%d %s\n" % (entry.pw_uid, entry.pw_dir)  # byte-exact body
            for path in (Path(entry.pw_dir) / ".mu2edaq", Path(entry.pw_dir) / ".mu2edaq" / "state" / "owner"):
                info = path.stat()
                assert (info.st_uid, info.st_gid) == (entry.pw_uid, entry.pw_gid), path
            assert (Path(entry.pw_dir) / ".mu2edaq" / "state" / "owner").read_text() == name + "\n"
    finally:
        for name in created:
            subprocess.run(["userdel", "-r", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
