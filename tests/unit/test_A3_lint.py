"""Stream A3: static checks of runtime/lib/krb.sh and the four libexec helpers.

shellcheck at its default severity (INTERFACES 0: POSIX sh), parse checks with dash -n and
bash --posix -n, checkbashisms when installed, shebang and mode, --help/--version of every
helper, and grep-level guards for what the runtime must never contain (kdestroy -A, ssh-add,
a write to ~/.vault-token, set -e/-u, eval of anything but our own code).
"""

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

HELPERS = [h.RUNTIME / "libexec" / n for n in ("mu2edaq-session", "mu2edaq-identity", "mu2edaq-secrets",
                                                "mu2edaq-dotenv")]
LIB = h.RUNTIME / "lib" / "krb.sh"
FILES = HELPERS + [LIB]
FIXTURE_SCRIPTS = [h.FIXTURE_BIN / "tty", h.FIXTURE_BIN / "ssh-add", h.GKT_BIN / "get-kerberos-ticket"]
IDS = [p.name for p in FILES]


def _tool(name, *extra):
    found = shutil.which(name) or next((p for p in extra if os.access(p, os.X_OK)), None)
    if not found:
        pytest.skip("%s not installed" % name)
    return found


def _code_lines(path):
    """Non-comment lines (a line whose first non-blank character is # is a comment)."""
    return [(n, l) for n, l in enumerate(path.read_text().splitlines(), 1) if not l.lstrip().startswith("#")]


def test_shellcheck_is_clean():
    shellcheck = _tool("shellcheck", "/opt/homebrew/bin/shellcheck", "/usr/local/bin/shellcheck")
    res = subprocess.run([shellcheck, "-s", "sh", "-x"] + [str(f) for f in FILES + FIXTURE_SCRIPTS],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("path", FILES + FIXTURE_SCRIPTS, ids=[p.name for p in FILES + FIXTURE_SCRIPTS])
def test_posix_parse(path):
    argvs = [[h.find_bash()[0], "--posix", "-n"], ["/bin/sh", "-n"]]
    if h.find_dash():
        argvs.append([h.find_dash(), "-n"])
    for argv in argvs:
        res = subprocess.run(argv + [str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True)
        assert res.returncode == 0 and res.stderr == "", (argv, res.stderr)


def test_checkbashisms():
    tool = _tool("checkbashisms")
    res = subprocess.run([tool, "--posix", "--force"] + [str(f) for f in FILES], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, universal_newlines=True)
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.mark.parametrize("path", HELPERS, ids=[p.name for p in HELPERS])
def test_helper_shebang_mode_help_version(path, tmp_path):
    assert path.read_text().startswith("#!/bin/sh\n")
    assert stat.S_IMODE(path.stat().st_mode) & 0o755 == 0o755
    env = {"PATH": h.BASE_PATH, "HOME": str(tmp_path)}
    for arg in ("--help", "--version"):
        res = subprocess.run([str(path), arg], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             universal_newlines=True, timeout=30)
        assert res.returncode == 0 and res.stderr == "", (arg, res.stderr)
        assert res.stdout.startswith("usage: " + path.name if arg == "--help" else path.name + " ")


def test_lib_is_not_executable_and_only_defines():
    assert not stat.S_IMODE(LIB.stat().st_mode) & 0o111
    res = subprocess.run(["/bin/sh", "-c", ". %s; echo sourced" % h.sq(LIB)], env={"PATH": h.BASE_PATH},
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, timeout=30)
    assert (res.returncode, res.stdout, res.stderr) == (0, "sourced\n", "")


@pytest.mark.parametrize("path", FILES, ids=IDS)
def test_forbidden_constructs(path):
    for n, line in _code_lines(path):
        where = "%s:%d: %s" % (path.name, n, line)
        assert not re.search(r"\bkdestroy\b[^;|&#]*\s-A\b", line), where
        assert "ssh-add" not in line, where
        assert not re.search(r">>?\s*\S*vault-token", line), where
        assert not re.search(r"\btee\b.*vault-token", line), where
        assert not re.search(r"\b(bao|vault)\s+login\b", line), where
        assert not re.match(r"\s*set\s+-[a-z]*[eu]", line), where
        # eval only ever assigns to an internal (underscore) variable whose name was validated
        for m in re.finditer(r'(?<![\\])\beval\s+"([^"]*)"', line):
            assert re.match(r"^_[A-Za-z0-9_$]+=", m.group(1)), where


def test_kdestroy_only_through_guarded_paths():
    """mu2edaq-session destroys caches only through _s_destroy, which refuses ours/other."""
    session = HELPERS[0].read_text()
    uses = [l for _, l in _code_lines(HELPERS[0]) if re.search(r"df_timeout \S+ kdestroy\b", l)]
    assert len(uses) == 1 and "df_with_cc \"$1\"" in uses[0], uses
    body = session[session.index("_s_destroy() {"):]
    body = body[:body.index("\n}\n")]
    assert "shared | delegated) ;; *) return 1 ;;" in body
    assert uses[0].strip() in body
    # the new cache's name is secured before anything is destroyed
    main = session[session.index("_s_main() {"):]
    main = main[:main.index("\n}\n")]
    assert main.index("df_new_private_cc") < main.index("_s_destroy")


def test_password_kinit_is_never_under_df_timeout():
    """The two password kinits read /dev/tty and must not run under df_timeout (SIGTTIN)."""
    identity = HELPERS[1]
    pw = [l for _, l in _code_lines(identity) if re.search(r"\bkinit\b", l) and "/dev/tty" in l]
    assert len(pw) == 2, pw
    for l in pw:
        assert "df_timeout" not in l and "</dev/tty" in l
    others = [l for _, l in _code_lines(identity) if re.search(r"\bkinit -k -t\b", l)]
    assert others and all("df_timeout" in l for l in others)
