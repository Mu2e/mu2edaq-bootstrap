"""Stream A4: lint of the installer's shell code and of the A4 test fixtures.

INTERFACES 0: runtime/bin/* with #!/bin/sh and runtime/lib/*.sh are POSIX sh and must run
under dash and bash --posix. Checked here: shellcheck at default severity (as CI runs it,
"-x -P SCRIPTDIR -s sh"), and the parsers of sh, dash and bash --posix; the csh fixtures with
tcsh -n. No Python on target hosts: the installer files contain no python invocation.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

ROOT = h.REPO_ROOT
A4_FILES = [ROOT / "runtime" / "bin" / "mu2edaq-dotfiles"] + [ROOT / "runtime" / "lib" / n for n in
                                                              ("install.sh", "status.sh", "packages.sh")]
FIXTURE_SH = sorted([h.TREE / "home" / n for n in ("bashrc", "bash_profile", "bash_logout", "profile")] +
                    list((h.TREE / "runtime" / "init").glob("*.sh*")) + list((h.TREE / "runtime" / "sh.d").glob("*.sh")) +
                    [h.TREE / "runtime" / "libexec" / "mu2edaq-verify-tag", h.HERE / "verify-tag-reject"])
FIXTURE_CSH = sorted([h.TREE / "home" / n for n in ("cshrc", "login", "logout")] +
                     list((h.TREE / "runtime" / "init").glob("*.csh*")) + list((h.TREE / "runtime" / "csh.d").glob("*.csh")))


def _which(name):
    return shutil.which(name, path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin:/bin:/usr/bin")


def test_shellcheck_clean():
    sc = _which("shellcheck")
    if not sc:
        pytest.skip("shellcheck is not installed")
    res = subprocess.run([sc, "-x", "-P", "SCRIPTDIR", "-S", "style", "-s", "sh"] +
                         [str(p) for p in A4_FILES + FIXTURE_SH], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         timeout=300)
    assert res.returncode == 0, res.stdout.decode()
    # Each file also passes alone, without following sources (plain "shellcheck FILE").
    res = subprocess.run([sc] + [str(p) for p in A4_FILES], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         timeout=300)
    assert res.returncode == 0, res.stdout.decode()


@pytest.mark.parametrize("parser", [["/bin/sh", "-n"], ["dash", "-n"], ["bash", "--posix", "-n"]],
                         ids=["sh", "dash", "bash-posix"])
def test_posix_parsers_accept_the_installer(parser):
    exe = parser[0] if parser[0].startswith("/") else _which(parser[0])
    if not exe:
        pytest.skip("%s is not installed" % parser[0])
    for path in A4_FILES + FIXTURE_SH:
        res = subprocess.run([exe] + parser[1:] + [str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=60)
        assert res.returncode == 0 and res.stderr == b"", (path, res.stderr.decode())


def test_tcsh_parses_the_csh_fixtures():
    tcsh = _which("tcsh")
    if not tcsh:
        pytest.skip("tcsh is not installed")
    for path in FIXTURE_CSH:
        res = subprocess.run([tcsh, "-f", "-n", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=60)
        assert res.returncode == 0 and res.stderr == b"", (path, res.stderr.decode())


def test_installer_is_pure_posix_sh():
    for path in A4_FILES:
        text = path.read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        assert not re.search(r"\bpython3?\b", code), path
        assert not re.search(r"^\s*local\s", code, re.M), path
        assert not re.search(r"\[\[\s", code) and "function " not in code, path
    assert A4_FILES[0].read_text().startswith("#!/bin/sh\n")
    assert os.access(str(A4_FILES[0]), os.X_OK)
