"""Stream A6: runtime/libexec/gh-credential, the git credential helper (INTERFACES 7).

It runs "gh auth git-credential <op>" with the system gh (first executable gh in an absolute PATH
directory outside $HOME), else ~/.local/bin/gh, and is a silent no-op (exit 0, no output) without
gh. Run here under /bin/sh, dash and bash --posix (POSIX sh, INTERFACES 0) and directly through its
shebang, with PATH and HOME under the test's control (gh may well be installed on the developer's
machine, e.g. Homebrew's). The fake gh records its arguments and the request it received.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A6"))
import a6_helpers as a6  # noqa: E402

REQUEST = "protocol=https\nhost=github.com\n\n"
FAKE_GH = """#!/bin/sh
# Fake gh: records which copy ran, its arguments and the request; answers a fixed credential.
printf '%s %s\\n' "$FAKE_GH_NAME" "$*" >> "$FAKE_GH_LOG"
while IFS= read -r line; do
  printf '%s\\n' "$line" >> "$FAKE_GH_LOG.stdin"
  [ -n "$line" ] || break
done
printf 'username=%s\\npassword=token-%s\\n' "$FAKE_GH_NAME" "$FAKE_GH_NAME"
exit "${FAKE_GH_RC:-0}"
"""


def _runners():
    """(id, argv prefix): the POSIX shells that must run the helper, plus its own shebang."""
    out = [("shebang", [])]
    for name, argv in (("sh", ["/bin/sh"]), ("dash", [shutil.which("dash") or "/bin/dash"]),
                       ("bash-posix", ["/bin/bash", "--posix"])):
        if os.access(argv[0], os.X_OK):
            out.append((name, argv))
    return out


RUNNERS = _runners()
# An empty or unset PATH makes the helper search /usr/bin:/bin, where a real gh may live.
REAL_SYSTEM_GH = any(os.access(os.path.join(d, "gh"), os.X_OK) for d in ("/usr/bin", "/bin"))


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home" / "mu2etest"
    home.mkdir(parents=True)
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    return {"tmp": tmp_path, "home": home, "empty": empty, "log": tmp_path / "gh.log"}


def _install_gh(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "gh"
    path.write_text(FAKE_GH.replace('"$FAKE_GH_NAME"', "'%s'" % name))
    os.chmod(str(path), 0o755)
    return path


def _run(runner, world, path, args=("get",), stdin=REQUEST, extra=None, cwd=None, home=True):
    env = {"PATH": path, "FAKE_GH_LOG": str(world["log"]), "LC_ALL": "C"}
    if home:
        env["HOME"] = str(world["home"])
    env.update(extra or {})
    argv = list(runner) + [str(a6.GH_CREDENTIAL)] + list(args)
    return subprocess.run(argv, env=env, input=stdin, capture_output=True, text=True, timeout=30,
                          cwd=str(cwd or world["tmp"]))


def _calls(world):
    return world["log"].read_text().splitlines() if world["log"].exists() else []


# ---------------------------------------------------------------------------------------------
# No gh: a silent no-op
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rid,runner", RUNNERS, ids=[r[0] for r in RUNNERS])
@pytest.mark.parametrize("op", ["get", "store", "erase"])
def test_no_gh_is_a_silent_noop(world, rid, runner, op):
    stdin = REQUEST if op == "get" else "protocol=https\nhost=github.com\nusername=u\npassword=p\n\n"
    res = _run(runner, world, str(world["empty"]), (op,), stdin=stdin)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), (rid, op)


@pytest.mark.parametrize("rid,runner", RUNNERS, ids=[r[0] for r in RUNNERS])
def test_no_gh_with_odd_input(world, rid, runner):
    for stdin in ("", "protocol=https\nhost=github.com", "\n", "a\nb\n\nafter-the-blank-line\n"):
        res = _run(runner, world, str(world["empty"]), stdin=stdin)
        assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), (rid, repr(stdin))
    res = _run(runner, world, str(world["empty"]), args=())
    assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), rid


@pytest.mark.skipif(REAL_SYSTEM_GH, reason="a real gh is installed in /usr/bin or /bin")
def test_no_gh_without_home_or_path(world):
    res = _run([], world, "", home=False)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


# ---------------------------------------------------------------------------------------------
# Which gh runs
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rid,runner", RUNNERS, ids=[r[0] for r in RUNNERS])
def test_system_gh_gets_the_operation_and_the_request(world, rid, runner):
    _install_gh(world["tmp"] / "sysbin", "system")
    res = _run(runner, world, "%s:%s" % (world["empty"], world["tmp"] / "sysbin"))
    assert res.returncode == 0 and res.stderr == "", res.stderr
    assert res.stdout == "username=system\npassword=token-system\n"
    assert _calls(world) == ["system auth git-credential get"]
    assert (world["tmp"] / "gh.log.stdin").read_text() == REQUEST


def test_gh_exit_status_and_output_pass_through(world):
    _install_gh(world["tmp"] / "sysbin", "system")
    res = _run([], world, str(world["tmp"] / "sysbin"), ("erase",), extra={"FAKE_GH_RC": "3"})
    assert res.returncode == 3
    assert _calls(world) == ["system auth git-credential erase"]


def test_local_gh_is_the_fallback(world):
    _install_gh(world["home"] / ".local" / "bin", "local")
    res = _run([], world, str(world["empty"]))
    assert res.returncode == 0 and res.stdout.startswith("username=local\n")
    assert _calls(world) == ["local auth git-credential get"]


def test_system_gh_wins_over_the_local_one(world):
    """Even when ~/.local/bin comes first on PATH, as the managed PATH puts it."""
    _install_gh(world["home"] / ".local" / "bin", "local")
    _install_gh(world["tmp"] / "sysbin", "system")
    path = "%s:%s" % (world["home"] / ".local" / "bin", world["tmp"] / "sysbin")
    res = _run([], world, path)
    assert res.stdout.startswith("username=system\n")
    assert _calls(world) == ["system auth git-credential get"]


def test_gh_under_home_is_not_a_system_gh(world):
    """$HOME/bin/gh is neither the system gh nor ~/.local/bin/gh: it is never used."""
    _install_gh(world["home"] / "bin", "home-bin")
    res = _run([], world, "%s:%s" % (world["home"] / "bin", world["empty"]))
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert _calls(world) == []
    _install_gh(world["home"] / ".local" / "bin", "local")
    res = _run([], world, "%s:%s" % (world["home"] / "bin", world["empty"]))
    assert _calls(world) == ["local auth git-credential get"]


def test_home_with_trailing_slash_and_a_prefix_sibling(world):
    """HOME=/x/mu2etest/ excludes /x/mu2etest/bin but not /x/mu2etest2/bin."""
    _install_gh(world["home"] / "bin", "home-bin")
    sibling = world["home"].parent / (world["home"].name + "2") / "bin"
    _install_gh(sibling, "sibling")
    path = "%s:%s" % (world["home"] / "bin", sibling)
    res = _run([], world, path, extra={"HOME": str(world["home"]) + "/"})
    assert _calls(world) == ["sibling auth git-credential get"], res.stderr


def test_relative_and_empty_path_entries_are_never_searched(world):
    """git runs credential helpers inside the repository: a gh there must not get credentials,
    whether PATH reaches it through ".", an empty entry or a relative directory."""
    repo = world["tmp"] / "repo"
    _install_gh(repo, "repo")
    _install_gh(repo / "bin", "repo-bin")
    paths = [".", ":%s" % world["empty"], "%s::" % world["empty"], "bin:.", "./bin"]
    if not REAL_SYSTEM_GH:
        paths.append("")  # empty PATH: the helper searches /usr/bin:/bin
    for path in paths:
        res = _run([], world, path, cwd=repo)
        assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), repr(path)
    assert _calls(world) == []


def test_relative_home_gets_no_fallback(world):
    repo = world["tmp"] / "repo"
    _install_gh(repo / "home" / ".local" / "bin", "relative")
    res = _run([], world, str(world["empty"]), extra={"HOME": "home"}, cwd=repo)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert _calls(world) == []


def test_non_executable_or_directory_gh_is_skipped(world):
    sysbin = world["tmp"] / "sysbin"
    os.chmod(str(_install_gh(sysbin, "noexec")), 0o644)
    (world["tmp"] / "dirbin" / "gh").mkdir(parents=True)
    _install_gh(world["tmp"] / "goodbin", "good")
    path = "%s:%s:%s" % (sysbin, world["tmp"] / "dirbin", world["tmp"] / "goodbin")
    res = _run([], world, path)
    assert _calls(world) == ["good auth git-credential get"], res.stderr


def test_unset_home_still_uses_the_system_gh(world):
    _install_gh(world["tmp"] / "sysbin", "system")
    res = _run([], world, str(world["tmp"] / "sysbin"), home=False)
    assert res.stdout.startswith("username=system\n")


# ---------------------------------------------------------------------------------------------
# Command line and lint
# ---------------------------------------------------------------------------------------------
def test_help_and_version(world, tmp_path):
    for flag in ("-h", "--help"):
        res = _run([], world, str(world["empty"]), (flag,))
        assert res.returncode == 0 and res.stdout.startswith("usage: gh-credential") and res.stderr == ""
    res = _run([], world, str(world["empty"]), ("--version",))
    assert (res.returncode, res.stdout) == (0, "gh-credential (mu2edaq-bootstrap) unknown\n")
    rel = tmp_path / "release"
    (rel / "libexec").mkdir(parents=True)
    shutil.copy2(str(a6.GH_CREDENTIAL), str(rel / "libexec" / "gh-credential"))
    (rel / "INSTALLED.sh").write_text("MU2EDAQ_DF_VERSION='v0.9.0'\nMU2EDAQ_DF_COMMIT='abc'\n")
    res = subprocess.run([str(rel / "libexec" / "gh-credential"), "--version"], capture_output=True,
                         text=True, env={"PATH": str(world["empty"])})
    assert (res.returncode, res.stdout, res.stderr) == (0, "gh-credential (mu2edaq-bootstrap) v0.9.0\n", "")


def test_executable_posix_script():
    assert os.access(str(a6.GH_CREDENTIAL), os.X_OK)
    first = a6.GH_CREDENTIAL.read_text().splitlines()[0]
    assert first == "#!/bin/sh"
    for argv in ([shutil.which("dash")] if shutil.which("dash") else []) + [["/bin/bash", "--posix"]]:
        argv = argv if isinstance(argv, list) else [argv]
        res = subprocess.run(argv + ["-n", str(a6.GH_CREDENTIAL)], capture_output=True, text=True)
        assert res.returncode == 0 and res.stderr == "", (argv, res.stderr)


def test_shellcheck_is_clean():
    shellcheck = next((p for p in (shutil.which("shellcheck"), "/opt/homebrew/bin/shellcheck",
                                   "/usr/local/bin/shellcheck") if p and os.access(p, os.X_OK)), None)
    if shellcheck is None:
        pytest.skip("shellcheck not installed")
    res = subprocess.run([shellcheck, "-s", "sh", str(a6.GH_CREDENTIAL)], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_tracked_as_executable_in_git():
    res = subprocess.run(["git", "-C", str(a6.REPO), "ls-files", "-s", "runtime/libexec/gh-credential"],
                         capture_output=True, text=True)
    if res.returncode != 0 or not res.stdout:
        pytest.skip("not a git checkout, or the file is not committed yet")
    assert res.stdout.split()[0] == "100755"
