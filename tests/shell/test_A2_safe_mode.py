"""Stream A2: kill switches and safe mode of the csh stubs (INTERFACES section 3; DESIGN B.3, B.11).

The first matching switch selects safe mode and names the reason: MU2EDAQ_DOTFILES_DISABLE
(non-empty, not 0) -> env; ~/.mu2edaq/disable -> file; ~/.mu2edaq/disable.<short host> ->
host-file; an unreadable entry file -> no-runtime. Safe mode is builtins only: ~/.local/bin is
prepended and ~/bin and ~/.mu2edaq/current/bin appended (each only if missing); an interactive
shell prints exactly one line on stderr, a non-interactive one nothing. Nothing of the runtime
runs: no fragment, no helper, and ~/.login does not source init/login.csh.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_pty, run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]


def _dangling(home):
    link = home / ".mu2edaq" / "current"
    link.unlink()
    os.symlink("releases/gone", str(link))


def _unreadable(home):
    if os.geteuid() == 0:
        pytest.skip("root reads files regardless of their mode")
    os.chmod(str(a2.release(home) / "init" / "csh.csh"), 0)


SWITCHES = {
    # name: (setup(home), extra environment, reason)
    "env-1": (None, {"MU2EDAQ_DOTFILES_DISABLE": "1"}, "env"),
    "env-word": (None, {"MU2EDAQ_DOTFILES_DISABLE": "yes please"}, "env"),
    "env-newline": (None, {"MU2EDAQ_DOTFILES_DISABLE": "a\nb"}, "env"),
    "file": (lambda h: a2.write(h / ".mu2edaq" / "disable", ""), {}, "file"),
    "host-file": (lambda h: a2.write(h / ".mu2edaq" / ("disable." + a2.short_host()), ""), {}, "host-file"),
    "no-current": (lambda h: (h / ".mu2edaq" / "current").unlink(), {}, "no-runtime"),
    "dangling-current": (_dangling, {}, "no-runtime"),
    "unreadable-entry": (_unreadable, {}, "no-runtime"),
    "missing-entry": (lambda h: (a2.release(h) / "init" / "csh.csh").unlink(), {}, "no-runtime"),
    "env-beats-file": (lambda h: a2.write(h / ".mu2edaq" / "disable", ""),
                       {"MU2EDAQ_DOTFILES_DISABLE": "1"}, "env"),
    "file-beats-host-file": (lambda h: [a2.write(h / ".mu2edaq" / "disable", ""),
                                        a2.write(h / ".mu2edaq" / ("disable." + a2.short_host()), "")],
                             {}, "file"),
    "file-beats-no-runtime": (lambda h: [a2.write(h / ".mu2edaq" / "disable", ""),
                                         (h / ".mu2edaq" / "current").unlink()], {}, "file"),
}


def _setup(tmp_path, name):
    home = a2.a2_home(tmp_path)
    setup, extra, reason = SWITCHES[name]
    if setup:
        setup(home)
    env = a2.stub_env(tmp_path, **extra)
    return home, env, reason


def _safe_path(home, base):
    out = [str(home / ".local" / "bin")] if str(home / ".local" / "bin") not in base else []
    out += base
    for d in (str(home / "bin"), str(home / ".mu2edaq" / "current" / "bin")):
        if d not in out:
            out.append(d)
    return ":".join(out)


@pytest.mark.parametrize("name", sorted(SWITCHES))
def test_safe_mode_non_interactive(name, tmp_path):
    """Only the PATH differs from a home without rc files: no PAGER, MANPATH or alias of ours
    (the system rc files may define aliases even here, as EL's profile.d does)."""
    home, env, _ = _setup(tmp_path, name)
    cmd = "echo $PATH; printenv PAGER; printenv MANPATH; alias"
    res = run_shell("tcsh", home, cmd, env=env)
    base = run_shell("tcsh", a2.empty_home(tmp_path), cmd, env=env)
    assert res.err == base.err == ""
    lines, blines = res.out.splitlines(), base.out.splitlines()
    assert lines[0] == _safe_path(home, blines[0].split(":"))
    assert lines[1:] == blines[1:]
    assert a2.stub_calls(env) == []


@pytest.mark.pty
@pytest.mark.parametrize("name", sorted(SWITCHES))
def test_safe_mode_interactive_login(name, tmp_path):
    """One stderr line naming the reason, the safe PATH, nothing else of the runtime; ~/.login
    sees no _mu2edaq_csh_ok and does not run init/login.csh (no TAIL)."""
    home, env, reason = _setup(tmp_path, name)
    base = a2.empty_home(tmp_path)
    t0, benv, balias = a2.capture_interactive("tcsh", base, env=env, login=True)
    t, environ, aliases = a2.capture_interactive("tcsh", home, env=env, login=True)
    assert t.count("SAFE MODE") == 1
    assert (a2.SAFE_LINE % reason) in t
    assert a2.delta(environ, benv) == {"PATH": _safe_path(home, benv["PATH"].split(":"))}
    assert aliases == balias, "no alias is defined in safe mode"
    assert a2.stub_calls(env) == [], "no helper (session, dotenv, secrets, tail) runs"


def test_safe_path_does_not_duplicate(tmp_path):
    home, env, _ = _setup(tmp_path, "file")
    path = "%s/bin:/usr/bin:%s/.local/bin:/bin" % (home, home)
    res = run_shell("tcsh", home, "echo $PATH", env=dict(env, PATH=path))
    assert res.out.strip() == "%s:%s/.mu2edaq/current/bin" % (path, home)


@pytest.mark.parametrize("value", ["0", ""])
def test_disable_zero_or_empty_is_normal_mode(value, tmp_path):
    home = a2.a2_home(tmp_path)
    env = a2.stub_env(tmp_path, MU2EDAQ_DOTFILES_DISABLE=value)
    res = run_shell("tcsh", home, "printenv PAGER; echo $?_mu2edaq_csh_ok", env=env)
    assert (res.out, res.err) == ("less\n1\n", "")


@pytest.mark.pty
def test_disable_in_the_middle_of_a_session_reaches_logout(tmp_path):
    """~/.logout re-checks the switches: a disable file created during the session keeps
    local/logout.csh from running."""
    home = a2.a2_home(tmp_path)
    marker = tmp_path / "logout-ran"
    a2.write(home / ".mu2edaq" / "local" / "logout.csh", "echo ran >> %s\n" % marker)
    env = a2.stub_env(tmp_path)
    a2.run_interactive("tcsh", home, "touch ~/.mu2edaq/disable", env=env, login=True)
    assert not marker.exists()
    (home / ".mu2edaq" / "disable").unlink()
    a2.run_interactive("tcsh", home, "true", env=env, login=True)
    assert marker.read_text() == "ran\n"


@pytest.mark.pty
def test_safe_mode_login_shell_does_not_run_logout_csh(tmp_path):
    home, env, _ = _setup(tmp_path, "file")
    marker = tmp_path / "logout-ran"
    a2.write(home / ".mu2edaq" / "local" / "logout.csh", "echo ran >> %s\n" % marker)
    a2.run_interactive("tcsh", home, "true", env=env, login=True)
    assert not marker.exists()


@pytest.mark.pty
def test_safe_mode_line_goes_to_stderr(tmp_path):
    """On a pty stdout and stderr are one terminal, so run a nested interactive login shell
    with stdout and stderr in separate files: the line is on stderr only."""
    home, env, _ = _setup(tmp_path, "file")
    script = [(None, "(tcsh -l > ~/.a2-out) >& ~/.a2-err; echo A2-DONE-`expr 1 + 1`\n"),
              (None, "exit\n"),
              (r"A2-DONE-2", "exit\n")]
    run_pty("tcsh", home, script, env=env)
    out = (home / ".a2-out").read_text()
    err = (home / ".a2-err").read_text()
    assert "SAFE MODE" not in out
    assert err.count(a2.SAFE_LINE % "file") == 1
