"""Stream A0: static checks of the A0 shell files.

shellcheck (POSIX sh dialect; every warning fixed or disabled with a justification in place),
parse checks with dash -n and bash --posix -n, tcsh -n for the csh files, and checkbashisms
when it is installed. Skipped individually when a tool is missing.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

SH_FILES = [h.LIB / n for n in ("core.sh", "common.sh", "emit.sh")] + \
    [d / n for d in (h.GENERATED, h.GOLDEN) for n in ("env.sh", "config.sh", "hostgroups.sh")]
CSH_FILES = [d / n for d in (h.GENERATED, h.GOLDEN) for n in ("env.csh", "config.csh",
                                                              "hostgroups.csh")]


def _tool(name, *extra):
    found = shutil.which(name)
    if found:
        return found
    for p in extra:
        if os.path.exists(p):
            return p
    pytest.skip("%s not installed" % name)


def test_shellcheck_is_clean():
    shellcheck = _tool("shellcheck", "/opt/homebrew/bin/shellcheck", "/usr/local/bin/shellcheck")
    res = subprocess.run([shellcheck, "-s", "sh", "-x"] + [str(f) for f in SH_FILES],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("path", SH_FILES, ids=lambda p: "%s/%s" % (p.parent.name, p.name))
def test_posix_parse(path):
    for argv in ([h.find_dash()] if h.find_dash() else []) + [["/bin/bash", "--posix"]]:
        argv = argv if isinstance(argv, list) else [argv]
        res = subprocess.run(argv + ["-n", str(path)], capture_output=True, text=True)
        assert res.returncode == 0 and res.stderr == "", (argv, res.stderr)


@pytest.mark.parametrize("path", CSH_FILES, ids=lambda p: "%s/%s" % (p.parent.name, p.name))
def test_tcsh_parse(path):
    tcsh = h.find_tcsh() or pytest.skip("tcsh not installed")
    res = subprocess.run([tcsh, "-n", str(path)], capture_output=True, text=True)
    assert res.returncode == 0 and res.stderr == "", res.stderr


def test_checkbashisms():
    tool = _tool("checkbashisms")
    res = subprocess.run([tool, "--posix", "--force"] + [str(f) for f in SH_FILES],
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
