"""Stream A2: non-interactive csh is silent, keeps stdin and has no side effects
(DESIGN B.1 I1, B.11 and B.14 items 1-3; INTERFACES sections 3 and 4).

Every non-interactive invocation must produce exactly what the same invocation produces with a
home that has no rc files at all (the system rc files may print, as EL10's /etc/csh.login does
in a container without systemd), keep the caller's stdin, run its command, and call no helper
and no Kerberos, network or gpg command. That must hold for a clean install and for broken
ones: fragments with syntax errors, noise, exit, stdin readers, unset variables, missing or
corrupt runtime pieces, helpers that hang, and with a KDC shim that sleeps.

Invocations: "tcsh -c CMD" (ssh host cmd, scp), a login shell with a command (su - -c, argv[0]
"-tcsh"), a csh script ("tcsh script.csh" reads ~/.cshrc), and commands read from stdin.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]

PAYLOAD = b"PAYLOAD line 1\nPAYLOAD line 2 \\ ' \" $HOME !x\n"


def _hang(home):
    rt = a2.release(home)
    for name in a2.STUB_NAMES:
        a2.write(rt / "libexec" / name, "#!/bin/sh\nexec sleep 30\n", mode=0o755)


def _chmod_entry(home):
    if os.geteuid() == 0:
        pytest.skip("root reads files regardless of their mode")
    os.chmod(str(a2.release(home) / "init" / "csh.csh"), 0)


def _dangling(home):
    link = home / ".mu2edaq" / "current"
    link.unlink()
    os.symlink("releases/gone", str(link))


BROKEN = {
    "clean": lambda h: None,
    "frag-syntax": lambda h: a2.write(a2.release(h) / "csh.d" / "13-broken.csh", 'if ( then\necho "oops\n'),
    "frag-noisy": lambda h: a2.write(a2.release(h) / "csh.d" / "11-noisy.csh",
                                     "echo NOISE-OUT\necho NOISE-ERR >> /dev/stderr\n"),
    "frag-exit": lambda h: a2.write(a2.release(h) / "csh.d" / "11-exit.csh", "exit 7\n"),
    "frag-stdin": lambda h: a2.write(a2.release(h) / "csh.d" / "11-stdin.csh",
                                     "set _a2_x = $<\ncat\nhead -c 1\n"),
    "frag-undefined": lambda h: a2.write(a2.release(h) / "csh.d" / "11-undef.csh", "echo $no_such_var_a2\n"),
    "local-env-broken": lambda h: a2.write(h / ".mu2edaq" / "local" / "env.csh",
                                           "echo LOCAL-NOISE\nset _a2_y = $<\ncat\necho $no_such_var_a2\n"),
    "local-interactive-broken": lambda h: a2.write(h / ".mu2edaq" / "local" / "interactive.csh",
                                                   "echo LOCAL-INT-NOISE\ncat\n"),
    "no-generated": lambda h: [p.unlink() for p in (a2.release(h) / "generated").glob("*.csh")],
    "no-frag-lib": lambda h: (a2.release(h) / "lib" / "frag.csh").unlink(),
    "no-knobs-lib": lambda h: (a2.release(h) / "lib" / "knobs.csh").unlink(),
    "corrupt-entry": lambda h: a2.write(a2.release(h) / "init" / "csh.csh", 'echo "unterminated\nexit\n'),
    "noisy-entry": lambda h: a2.write(a2.release(h) / "init" / "csh.csh", "echo ENTRY-NOISE\ncat\n"),
    "corrupt-login": lambda h: a2.write(a2.release(h) / "init" / "login.csh", "echo LOGIN-NOISE\ncat\n$<\n"),
    "unreadable-entry": _chmod_entry,
    "dangling-current": _dangling,
    "no-current": lambda h: (h / ".mu2edaq" / "current").unlink(),
    "helpers-hang": _hang,
    "kill-file": lambda h: a2.write(h / ".mu2edaq" / "disable", ""),
    "kill-host-file": lambda h: a2.write(h / ".mu2edaq" / ("disable." + a2.short_host()), ""),
}

MODES = ("c", "login-c", "script", "commands-on-stdin")


def invoke(mode, home, env):
    if mode == "c":
        return run_shell("tcsh", home, "cat; echo CMD-DONE", env=env, stdin=PAYLOAD)
    if mode == "login-c":
        return run_shell("tcsh", home, "cat; echo CMD-DONE", login=True, env=env, stdin=PAYLOAD)
    if mode == "script":
        script = a2.write(Path(home) / "a2-script.csh", "cat\necho CMD-DONE\n")
        return a2.run_script_file(home, script, env=env, stdin=PAYLOAD)
    return run_shell("tcsh", home, None, env=env, stdin=b"echo CMD-ONE\necho CMD-TWO\n")


@pytest.fixture(scope="module")
def baselines(tmp_path_factory):
    """What each invocation prints with a home that has no rc files at all."""
    cache = {}

    def get(mode, env):
        key = (mode, tuple(sorted(env.items())))
        if key not in cache:
            home = a2.empty_home(tmp_path_factory.mktemp("a2-base"))
            cache[key] = invoke(mode, home, env)
        return cache[key]
    return get


def _env(shim_env, tmp_path, **extra):
    env = dict(shim_env)
    env.update(a2.stub_env(tmp_path))
    env.update({"SHIM_KINIT_SLEEP": "30", "SHIM_KLIST_SLEEP": "30", "SHIM_CURL_SLEEP": "30"})
    env.update(extra)
    return env


def _baseline_env(env):
    return {k: v for k, v in env.items() if not k.startswith(("A2_STUB", "SHIM_LOG"))}


@pytest.mark.parametrize("broken", sorted(BROKEN))
@pytest.mark.parametrize("mode", MODES)
def test_non_interactive_is_silent_keeps_stdin_and_calls_nothing(mode, broken, tmp_path, shim_env,
                                                                  shim_calls, baselines):
    home = a2.a2_home(tmp_path)
    BROKEN[broken](home)
    env = _env(shim_env, tmp_path)
    res = invoke(mode, home, env)
    base = baselines(mode, _baseline_env(env))
    assert (res.rc, res.out, res.err) == (base.rc, base.out, base.err)
    if mode == "commands-on-stdin":
        assert "CMD-ONE\nCMD-TWO\n" in res.out
    else:
        assert PAYLOAD.decode() + "CMD-DONE\n" in res.out
    assert a2.stub_calls(env) == [], "no helper runs in a non-interactive shell"
    assert shim_calls() == [], "no Kerberos, network or gpg command runs"


@pytest.mark.parametrize("value", ["1", "yes", "multi\nline", "0", ""])
def test_disable_variable_non_interactive(value, tmp_path, shim_env, shim_calls, baselines):
    home = a2.a2_home(tmp_path)
    env = _env(shim_env, tmp_path, MU2EDAQ_DOTFILES_DISABLE=value)
    res = invoke("c", home, env)
    base = baselines("c", _baseline_env(env))
    assert (res.rc, res.out, res.err) == (base.rc, base.out, base.err)
    assert shim_calls() == [] and a2.stub_calls(env) == []


def test_non_interactive_environment_is_the_env_phase(tmp_path):
    """A non-interactive csh gets exactly the ENV phase: PATH, MANPATH, PAGER; no prompt, no
    aliases, no CETPKG_J (that needs getconf, a fork), no session or tool variables."""
    home = a2.a2_home(tmp_path)
    env = a2.stub_env(tmp_path)
    res = run_shell("tcsh", home, "printenv; echo ALIASES; alias", env=env)
    base = run_shell("tcsh", a2.empty_home(tmp_path), "printenv; echo ALIASES; alias", env=env)
    environ = a2.parse_env(res.out.split("ALIASES\n")[0])
    benv = a2.parse_env(base.out.split("ALIASES\n")[0])
    assert res.out.split("ALIASES\n")[1] == base.out.split("ALIASES\n")[1], "no alias is defined"
    changed = a2.delta(environ, benv)
    assert changed == {
        "PATH": a2.expected_path(str(home), benv["PATH"]),
        "MANPATH": a2.expected_manpath(str(home), benv.get("MANPATH")),
        "PAGER": "less",
    }


def test_frag_breadcrumb_is_gone_after_a_clean_start(tmp_path):
    home = a2.a2_home(tmp_path)
    res = run_shell("tcsh", home, "echo $?_mu2edaq_frag $?_mu2edaq_rc $?_mu2edaq_csh_ok $?_mu2edaq_rt")
    assert res.out == "0 0 1 1\n"


def test_fragment_error_aborts_the_rest_of_startup_silently(tmp_path):
    """tcsh semantics (see test_A2_tcsh_facts): an error in an ENV fragment unwinds the whole
    startup. Non-interactive: nothing is printed and the command runs; the fragments after the
    broken one did not run, and _mu2edaq_frag names the file that failed."""
    home = a2.a2_home(tmp_path)
    broken = a2.write(a2.release(home) / "csh.d" / "11-undef.csh", "echo $no_such_var_a2\n")
    res = run_shell("tcsh", home, 'echo "$_mu2edaq_frag"; printenv MANPATH; echo rc-ok')
    assert res.err == ""
    lines = res.out.splitlines()
    assert lines[0] == str(broken)
    assert lines[-1] == "rc-ok" and len(lines) == 2, "12-manpath did not run after the error"
