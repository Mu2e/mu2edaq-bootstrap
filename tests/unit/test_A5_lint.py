"""Stream A5: static checks of the A5 shell files (INTERFACES 0 and 7).

shellcheck at its default severity through the CI helper (tests/helpers/shellfiles.py, which
gives mu2edaq-tail the bash dialect and the rest POSIX sh); parse checks with dash -n,
bash --posix -n and /bin/sh -n for the POSIX files and with every bash for the tail;
checkbashisms when installed; shebangs and executable bits; -h/--help and --version.
"""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402

POSIX_EXECS = [a5.LIBEXEC / n for n in ("mu2edaq-verify-tag", "mu2edaq-integrity", "mu2edaq-update-check")]
POSIX_FILES = [a5.LIB / "trust.sh"] + POSIX_EXECS
TAIL = a5.LIBEXEC / "mu2edaq-tail"
ALL = POSIX_FILES + [TAIL]
SHELLFILES = a5.TESTS / "helpers" / "shellfiles.py"


def _shellcheck():
    for cand in (shutil.which("shellcheck"), "/opt/homebrew/bin/shellcheck", "/usr/local/bin/shellcheck",
                 "/usr/bin/shellcheck"):
        if cand and os.path.exists(cand):
            return cand
    pytest.skip("shellcheck is not installed")


def test_shellcheck_default_severity():
    sc = _shellcheck()
    env = dict(os.environ, PATH=os.path.dirname(sc) + os.pathsep + os.environ.get("PATH", ""))
    res = subprocess.run([sys.executable, str(SHELLFILES), "--root", str(a5.REPO), "--shellcheck"]
                         + [str(p) for p in ALL], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = res.stdout.decode()
    assert res.returncode == 0, out
    assert "(bash: 1, sh: 4)" in out, out
    res = subprocess.run([sc, "-s", "sh", str(a5.SLOWGIT_DIR / "git")], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    assert res.returncode == 0, res.stdout.decode()


@pytest.mark.parametrize("path", POSIX_FILES, ids=lambda p: p.name)
def test_posix_parse(path):
    argvs = [["/bin/sh"]] + [s[1] for s in a5.POSIX_SHELLS if s[0] in ("dash",) or s[0].startswith("posix-")]
    for argv in argvs:
        res = subprocess.run(list(argv) + ["-n", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert res.returncode == 0 and res.stderr == b"", (argv, res.stderr)


def test_tail_parses_with_every_bash():
    bashes = [s[1] for s in a5.POSIX_SHELLS if s[0].startswith("bash")]
    assert bashes
    for argv in bashes:
        res = subprocess.run(list(argv) + ["-n", str(TAIL)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert res.returncode == 0 and res.stderr == b"", (argv, res.stderr)


def test_checkbashisms():
    tool = shutil.which("checkbashisms")
    if not tool:
        pytest.skip("checkbashisms is not installed")
    res = subprocess.run([tool, "--posix", "--force"] + [str(p) for p in POSIX_FILES],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert res.returncode == 0, res.stdout.decode()


def test_shebangs_and_modes():
    for path in POSIX_EXECS:
        assert path.read_text().startswith("#!/bin/sh\n"), path
        assert os.stat(str(path)).st_mode & stat.S_IXUSR, path
    assert TAIL.read_text().startswith("#!/bin/bash\n")
    assert os.stat(str(TAIL)).st_mode & stat.S_IXUSR
    assert not (os.stat(str(a5.LIB / "trust.sh")).st_mode & stat.S_IXUSR)
    # the git index records the executables as 100755
    out = subprocess.run(["git", "-C", str(a5.REPO), "ls-files", "-s", "--"] + [str(p) for p in ALL],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode()
    for line in out.splitlines():
        mode, _, _, name = line.split(None, 3)
        assert mode == ("100644" if name.endswith("trust.sh") else "100755"), line


@pytest.mark.parametrize("path", POSIX_EXECS + [TAIL], ids=lambda p: p.name)
def test_help_and_version(path, tmp_path):
    env = a5.helper_env(tmp_path, tmp_path / "shim.log")
    for flag in ("-h", "--help"):
        res = a5.run([path, flag], env)
        assert res.returncode == 0 and res.stdout.startswith("usage: %s" % path.name) and res.stderr == ""
    res = a5.run([path, "--version"], env)
    assert res.returncode == 0 and res.stdout.startswith(path.name + " ") and res.stderr == ""
