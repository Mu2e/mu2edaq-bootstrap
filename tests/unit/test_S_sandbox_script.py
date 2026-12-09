"""Contract 1.7: share/remote/sandbox.sh measures (mu2edaq-bootstrap/sandbox/2), under every POSIX shell the DAQ
hosts have (sh, dash, bash --posix).

- an empty-home baseline of the same smoke commands before the install (system rc files only; the account's own
  and legacy rc files never run: they hold Kerberos code that can destroy shared caches);
- ``samples=N`` timed runs per command, installed and baseline, with the first 512 bytes of the first sample's
  stdout and stderr;
- ``tcsh -l`` on a host without tcsh is reported as ``available: false`` (every surveyed DAQ host);
- the non-interactive ``sh -l`` and ``bash -c true`` must print 0 bytes on both streams in the installed home
  (exit 7 otherwise); the baseline never fails the run.

The script runs directly here (not through ssh), with the stand-in release of tests/fixtures/C and a PATH that has
every tool of /usr/bin and /bin except tcsh and csh.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = pytest.mark.shell

REMOTE = REPO / "share" / "remote"
SHELLS = {"sh": ["/bin/sh"], "dash": ["/bin/dash"], "posix": ["/bin/bash", "--posix"]}
AVAILABLE = {name: argv for name, argv in SHELLS.items() if os.path.exists(argv[0])}
NO_TCSH = ("tcsh", "csh")


@pytest.fixture(scope="module")
def no_tcsh_bin(tmp_path_factory):
    """A PATH directory with every command of /usr/bin and /bin except tcsh and csh."""
    path = tmp_path_factory.mktemp("bin")
    for top in ("/bin", "/usr/bin"):
        for name in sorted(os.listdir(top)):
            source = os.path.join(top, name)
            if name in NO_TCSH or (path / name).exists() or not os.access(source, os.X_OK):
                continue
            os.symlink(source, str(path / name))
    return path


def release(tmp_path, mutate=None):
    repo = cfleet.make_release_repo(tmp_path / "release", ("0.9.0",), mutate)
    commit = cfleet.git(repo, "rev-parse", "v0.9.0^{commit}")
    return repo, commit


def run_sandbox(tmp_path, shell, path_dir, repo, commit, samples=2):
    script = tmp_path / "sandbox.run.sh"
    script.write_text((REMOTE / "lib.sh").read_text() + "\n" + (REMOTE / "sandbox.sh").read_text())
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / ".bashrc").write_text("echo legacy-rc-file-must-not-run >&2\n")
    ptmp = tmp_path / "ptmp"
    pdir = ptmp / "mu2edaq-payload.0000"
    pdir.mkdir(parents=True, exist_ok=True)
    env = {"HOME": str(home), "USER": "mu2etest", "LOGNAME": "mu2etest", "SHELL": "/bin/sh", "PATH": str(path_dir),
           "LC_ALL": "C", "MU2EDAQ_PAYLOAD_DIR": str(pdir), "MU2EDAQ_PAYLOAD_KIND": "sandbox",
           "MU2EDAQ_PAYLOAD_MODE": "login", "MU2EDAQ_PAYLOAD_ACCOUNT": "mu2etest", "SHIM_PYTHON": sys.executable}
    args = ["version=v0.9.0", "commit=%s" % commit, "url=%s" % repo, "transport=git", "run=test-run",
            "samples=%d" % samples, "trust=%s" % cfleet.FPR]
    proc = subprocess.run(list(shell) + [str(script)] + args, env=env, cwd="/", stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300)
    leftovers = sorted(p.name for p in ptmp.iterdir() if p.name != "mu2edaq-payload.0000")
    return proc, leftovers


@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_baseline_samples_heads_and_absent_tcsh(tmp_path, shell, no_tcsh_bin):
    repo, commit = release(tmp_path)
    proc, leftovers = run_sandbox(tmp_path, AVAILABLE[shell], no_tcsh_bin, repo, commit, samples=2)
    assert proc.returncode == 0, proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["schema"] == "mu2edaq-bootstrap/sandbox/2" and doc["samples"] == 2
    assert doc["real_home"]["unchanged"] is True and doc["stage"] == "uninstall"
    smoke = {s["cmd"]: s for s in doc["smoke"]}
    assert [s["cmd"] for s in doc["smoke"]] == ["bash -l -i", "sh -l", "tcsh -l", "bash -c true"]
    assert smoke["tcsh -l"] == {"cmd": "tcsh -l", "interactive": True, "available": False}
    assert smoke["bash -l -i"]["interactive"] is True and smoke["sh -l"]["interactive"] is False
    for cmd in ("bash -l -i", "sh -l", "bash -c true"):
        entry = smoke[cmd]
        assert entry["available"] is True and entry["rc"] == 0
        assert len(entry["samples_ms"]) == 2 and all(isinstance(ms, int) and ms >= 0 for ms in entry["samples_ms"])
        base = entry["baseline"]
        assert len(base["samples_ms"]) == 2 and set(base) == {"rc", "samples_ms", "stdout_bytes", "stderr_bytes",
                                                              "stdout_head", "stderr_head"}
        assert isinstance(entry["stdout_head"], str) and isinstance(entry["stderr_head"], str)
    for cmd in ("sh -l", "bash -c true"):
        assert smoke[cmd]["stdout_bytes"] == 0 and smoke[cmd]["stderr_bytes"] == 0
    # the stand-in stubs are silent: whatever bash -l -i prints without a tty, the empty home prints too (bash on
    # Linux names its process group: "cannot set terminal process group (23601)", another number in every run)
    def same(text):
        return re.sub(r"\(-?[0-9]+\)", "(N)", text)

    assert same(smoke["bash -l -i"]["stderr_head"]) == same(smoke["bash -l -i"]["baseline"]["stderr_head"])
    assert "legacy-rc-file-must-not-run" not in proc.stdout + proc.stderr
    assert leftovers == [], "sandbox, baseline or scratch directory left: %s" % leftovers


def test_heads_are_the_first_512_bytes_and_noise_fails_a_non_interactive_shell(tmp_path, no_tcsh_bin):
    """A release whose .profile prints: sh -l (non-interactive) has output in the installed home only: exit 7,
    with the bytes and the head recorded; the baseline (empty home) stays silent."""
    noise = "N" * 300 + "\n" + "M" * 400 + "\n"

    def noisy(path, _version):
        (path / "home" / "profile").write_text("# Managed by mu2edaq-bootstrap (stub API 1)\nprintf '%s'\n" % noise)

    repo, commit = release(tmp_path, noisy)
    shell = AVAILABLE.get("sh") or next(iter(AVAILABLE.values()))
    proc, leftovers = run_sandbox(tmp_path, shell, no_tcsh_bin, repo, commit, samples=1)
    assert proc.returncode == 7, proc.stderr
    doc = json.loads(proc.stdout)
    sh = {s["cmd"]: s for s in doc["smoke"]}["sh -l"]
    assert sh["stdout_bytes"] == len(noise) and sh["rc"] == 0
    assert sh["stdout_head"] == noise[:512] and len(sh["stdout_head"]) == 512
    assert sh["baseline"]["stdout_bytes"] == 0 and sh["baseline"]["stdout_head"] == ""
    assert doc["real_home"]["unchanged"] is True and leftovers == []


def test_samples_argument_is_checked(tmp_path, no_tcsh_bin):
    repo, commit = release(tmp_path)
    shell = next(iter(AVAILABLE.values()))
    script = tmp_path / "s.sh"
    script.write_text((REMOTE / "lib.sh").read_text() + "\n" + (REMOTE / "sandbox.sh").read_text())
    for bad in ("samples=0", "samples=21", "samples=x"):
        proc = subprocess.run(list(shell) + [str(script), "version=v0.9.0", "commit=%s" % commit, "url=%s" % repo,
                                             bad], env={"PATH": str(no_tcsh_bin), "HOME": str(tmp_path)},
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 2 and "unknown argument" in proc.stderr, bad
