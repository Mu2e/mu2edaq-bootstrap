"""share/remote account scripts: shellcheck (H-21), reserved codes, JSON helpers under every POSIX shell, usage
errors, the read-only probe, status/install preconditions and the kill switch."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from helpers.shims import FAKES_BIN

pytestmark = pytest.mark.shell

REPO = Path(__file__).resolve().parents[2]
REMOTE = REPO / "share" / "remote"
STUBTREE = REPO / "tests" / "fixtures" / "C" / "stubtree"
FIRSTRUN_BIN = REPO / "tests" / "fixtures" / "X" / "bin"  # a gh that writes into its home on any run
KINDS = ("probe", "status", "install", "sandbox", "verify", "uninstall", "disable", "enable")
SHELLS = {"sh": ["/bin/sh"], "dash": ["/bin/dash"], "posix": ["/bin/bash", "--posix"]}
AVAILABLE = {name: argv for name, argv in SHELLS.items() if os.path.exists(argv[0])}
SHELLCHECK = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                            if os.path.exists("/opt/homebrew/bin/shellcheck") else None)


def script(kind, tmp_path):
    text = (REMOTE / ("%s.sh" % kind)).read_text()
    if kind != "status":
        text = (REMOTE / "lib.sh").read_text() + "\n" + text
    path = tmp_path / ("%s.run.sh" % kind)
    path.write_text(text)
    return path


def run(kind, tmp_path, args=(), home=None, tree="", shell=("/bin/sh",), extra=None, timeout=120):
    home = home or (tmp_path / "home")
    home.mkdir(parents=True, exist_ok=True)
    pdir = tmp_path / "ptmp" / "mu2edaq-payload.0000"
    pdir.mkdir(parents=True, exist_ok=True)
    env = {"HOME": str(home), "USER": "mu2etest", "LOGNAME": "mu2etest", "SHELL": "/bin/sh",
           "PATH": "%s:/usr/bin:/bin" % FAKES_BIN, "LC_ALL": "C", "MU2EDAQ_PAYLOAD_DIR": str(pdir),
           "MU2EDAQ_PAYLOAD_TREE": str(tree), "MU2EDAQ_PAYLOAD_KIND": kind, "MU2EDAQ_PAYLOAD_MODE": "login",
           "MU2EDAQ_PAYLOAD_ACCOUNT": "mu2etest", "SHIM_PYTHON": sys.executable}
    env.update(extra or {})
    return subprocess.run(list(shell) + [str(script(kind, tmp_path))] + list(args), env=env, cwd="/",
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


@pytest.mark.skipif(SHELLCHECK is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    files = sorted(str(p) for p in REMOTE.glob("*.sh"))
    assert len(files) >= len(KINDS) + 1
    proc = subprocess.run([SHELLCHECK, "-x", "-s", "sh"] + files, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout
    fixtures = [str(STUBTREE / "runtime/bin/mu2edaq-dotfiles"), str(STUBTREE / "runtime/libexec/mu2edaq-verify-tag")]
    proc = subprocess.run([SHELLCHECK, "-s", "sh"] + fixtures, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


@pytest.mark.skipif(not os.path.exists("/bin/tcsh") and not shutil.which("tcsh"), reason="tcsh not installed")
def test_fixture_csh_stubs_parse():
    for name in ("cshrc", "login", "logout"):
        proc = subprocess.run([shutil.which("tcsh") or "/bin/tcsh", "-n", str(STUBTREE / "home" / name)],
                              capture_output=True, text=True)
        assert proc.returncode == 0, (name, proc.stderr)


def test_every_kind_has_a_script_and_reserved_codes_are_never_used():
    for kind in KINDS:
        assert (REMOTE / ("%s.sh" % kind)).is_file()
    for path in REMOTE.glob("*.sh"):
        text = path.read_text()
        assert not re.search(r"\b(exit|return)\s+10[0-5]\b", text), path
        assert "set -e" not in text and "set -u" not in text, path


@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_json_helpers_round_trip(tmp_path, shell):
    values = ["plain", "with space", 'quote " and \\ backslash', "tab\there", "two\nlines", "ctl\x01\x1f",
              "utf8 \u00e9\u2713", "", "$(touch PWNED)", "100%"]
    lib = tmp_path / "lib.sh"
    lib.write_text((REMOTE / "lib.sh").read_text() + '\nfor v in "$@"; do _mdq_jstr "$v"; printf "\\n"; done\n'
                   '_mdq_jint 0; _mdq_jint 0700; _mdq_jint 12a; _mdq_jint 42; printf "\\n"\n'
                   '_mdq_jopt ""; _mdq_jbool 1; _mdq_jbool 0; _mdq_jbool x; printf "\\n"\n')
    proc = subprocess.run(AVAILABLE[shell] + [str(lib)] + values, capture_output=True, text=True, cwd=str(tmp_path),
                          env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.split("\n")
    decoded = [json.loads(line) for line in lines[:len(values)]]
    assert decoded == values
    assert lines[len(values)] == "0nullnull42"
    assert lines[len(values) + 1] == "nulltruefalsenull"
    assert not (tmp_path / "PWNED").exists()


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "status"])
def test_unknown_arguments_are_usage_errors(tmp_path, kind):
    proc = run(kind, tmp_path, ["bogus=1"])
    assert proc.returncode == 2, (proc.stdout, proc.stderr)
    assert "unknown argument" in proc.stderr or "usage" in proc.stderr


def tree_hash(top):
    digest = hashlib.sha256()
    for path in sorted(Path(top).rglob("*")):
        digest.update(str(path.relative_to(top)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_probe_is_read_only_and_reports_json(tmp_path, shell):
    home = tmp_path / "home"
    (home / ".mu2edaq" / "state").mkdir(parents=True)
    (home / ".mu2edaq" / "state" / "home-id").write_text("uuid=u-1234567\nhost=h\npath=%s\ninode=1\ncreated=x\n" % home)
    (home / ".bashrc").write_text("# hand-written\n")
    before = tree_hash(home)
    # FIRSTRUN_BIN/gh writes ~/.local/state/gh/device-id on any run, as gh >= 2.80 does (CI run
    # 48218456379): the probe must run version probes outside the home.
    proc = run("probe", tmp_path, ["mu2etest", "nosuchaccount"], home=home, shell=AVAILABLE[shell],
               extra={"SHIM_ID_USER": "mu2etest", "SHIM_ID_UID": "5001",
                      "PATH": "%s:%s:/usr/bin:/bin" % (FIRSTRUN_BIN, FAKES_BIN)})
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["schema"] == "mu2edaq-bootstrap/probe/1" and data["self"] == "mu2etest"
    assert data["accounts"]["nosuchaccount"] == {"exists": False}
    assert set(data["host"]["tools"]) >= {"bash", "git", "ssh", "runuser", "findmnt"}
    assert data["host"]["tools"]["gh"]["version"].startswith("gh version 2.104.0")
    assert tree_hash(home) == before, "the probe wrote into the home"
    left = [p.name for p in (tmp_path / "ptmp").iterdir() if p.name != "mu2edaq-payload.0000"]
    assert not left, "scratch directories left behind: %s" % left


def test_status_without_a_tree_and_with_the_stub(tmp_path):
    proc = run("status", tmp_path)
    assert proc.returncode == 4 and json.loads(proc.stdout)["schema"] == "mu2edaq-bootstrap/error/1"
    proc = run("status", tmp_path, ["--no-network"], tree=STUBTREE)
    assert proc.returncode == 0, proc.stderr
    status = json.loads(proc.stdout)
    assert status["schema"] == "mu2edaq-dotfiles/status/1" and status["installed"] is False


def test_install_preconditions(tmp_path):
    args = ["version=v0.9.0", "commit=" + "0" * 40, "url=/nonexistent"]
    proc = run("install", tmp_path, args)
    assert proc.returncode == 4 and json.loads(proc.stdout)["code"] == "E_PAYLOAD"
    home = tmp_path / "ro-home"
    home.mkdir()
    home.chmod(0o555)
    try:
        if os.access(str(home), os.W_OK):
            pytest.skip("running as root: a mode 0555 home is still writable")
        proc = run("install", tmp_path, args, home=home, tree=STUBTREE)
        assert proc.returncode == 4 and json.loads(proc.stdout)["code"] == "E_HOME_NOT_WRITABLE"
        assert not (home / ".mu2edaq").exists()
    finally:
        home.chmod(0o755)
    proc = run("install", tmp_path, ["version=v0.9.0", "trust=XYZ"], tree=STUBTREE)
    assert proc.returncode == 2


def test_kill_switch(tmp_path):
    home = tmp_path / "home"
    (home / ".mu2edaq" / "state").mkdir(parents=True)
    extra = {"SHIM_HOSTNAME_FQDN": "mu2e-trk-01.fnal.gov"}
    proc = run("disable", tmp_path, ["run=R1", "who=operator"], home=home, extra=extra)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {"schema": "mu2edaq-bootstrap/switch/1", "action": "disable",
                                       "file": ".mu2edaq/disable", "present": True, "changed": True, "history": True,
                                       "short": "mu2e-trk-01"}
    assert (home / ".mu2edaq" / "disable").exists()
    proc = run("disable", tmp_path, [], home=home, extra=extra)
    assert json.loads(proc.stdout)["changed"] is False
    proc = run("disable", tmp_path, ["per_host=1"], home=home, extra=extra)
    assert json.loads(proc.stdout)["file"] == ".mu2edaq/disable.mu2e-trk-01"
    assert (home / ".mu2edaq" / "disable.mu2e-trk-01").exists()
    proc = run("enable", tmp_path, ["run=R2", "who=operator"], home=home, extra=extra)
    assert proc.returncode == 0 and not (home / ".mu2edaq" / "disable").exists()
    history = (home / ".mu2edaq" / "state" / "history.log").read_text().splitlines()
    assert len(history) == 3
    fields = history[0].split(" ")
    assert fields[1:] == ["disable", "-", "-", "operator@mu2e-trk-01", "R1"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", fields[0])
    proc = run("disable", tmp_path, ["who=a b"], home=home, extra=extra)
    assert proc.returncode == 2
    fresh = tmp_path / "fresh-home"
    proc = run("disable", tmp_path, [], home=fresh, extra=extra)
    assert proc.returncode == 0 and (fresh / ".mu2edaq" / "disable").exists()
    assert oct((fresh / ".mu2edaq").stat().st_mode & 0o777) == "0o750"
