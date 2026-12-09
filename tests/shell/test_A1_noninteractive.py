"""Stream A1: the non-interactive invocations (DESIGN B.14 items 1, 2 and 3; invariant I1).

Every way a non-interactive sh-family shell reaches the login files (bash run by sshd, ". ~/.bashrc",
bash -l, ~/.profile under bash, sh, bash --posix and dash, login and not, ENV inherited) must:

1. produce exactly the command's own output, also with a broken install (B.11 fixtures: dangling
   or missing current, a release without init/ or lib/core.sh or generated/, a fragment with a
   syntax error, one that calls exit, one that turns on set -e/-u, a local env.sh that prints,
   reads stdin, sets -x and changes directory, an unreadable dotfiles.env);
2. leave stdin to the command (it is read by "cat") and finish in time, with a KDC that hangs;
3. call nothing: no recording shim (kinit, klist, ...) and no helper (mu2edaq-session, -tail,
   -secrets, -identity) runs.

"Exactly the command's own output" is checked against a baseline home whose rc files only do what
the system expects (~/.bashrc sources /etc/bashrc, ~/.bash_profile sources ~/.bashrc, an empty
~/.profile), so system noise (for example the EL9 /etc/profile that dash cannot parse) cancels.
"""

import collections
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

#: The command every invocation runs. A leaked "set -e" stops it at "false", a leaked "set -u" at
#: the unset variable, a leaked "set -x" writes on stderr, a changed directory breaks "cwd=home",
#: a consumed stdin empties "cat", a fragment's exit means it never runs.
CMD = 'false; echo "u=${A1_UNSET_VAR}"; [ "$PWD" = "$HOME" ] && echo cwd=home; cat; echo; echo end; exit 3'
PAYLOAD = b"PAYLOAD-\x01-bytes"
EXPECTED_OUT = "u=\ncwd=home\nPAYLOAD-\x01-bytes\nend\n"

#: id, shell kind, login, command template ({cmd}), extra environment ({home} is substituted).
INVOCATIONS = [
    ("bash-sshd", "bash", False, "{cmd}", {"SSH_CLIENT": "192.0.2.1 50000 22"}),
    ("bash-dot-bashrc", "bash", False, ". ~/.bashrc; {cmd}", {}),
    ("bash-login", "bash", True, "{cmd}", {}),
    ("bash-dot-bash_profile", "bash", False, ". ~/.bash_profile; {cmd}", {}),
    ("bash-dot-profile", "bash", False, ". ~/.profile; {cmd}", {}),
    ("sh-login", "sh", True, "{cmd}", {}),
    ("sh-dot-profile", "sh", False, ". ~/.profile; {cmd}", {}),
    ("posix-dot-profile", "posix", False, ". ~/.profile; {cmd}", {}),
    ("posix-dot-bashrc", "posix", False, ". ~/.bashrc; {cmd}", {}),
    ("posix-login", "posix", True, "{cmd}", {}),
    ("dash-login", "dash", True, "{cmd}", {}),
    ("dash-dot-profile", "dash", False, ". ~/.profile; {cmd}", {}),
    ("sh-inherited-ENV", "sh", False, "{cmd}", {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
    ("dash-inherited-ENV", "dash", False, "{cmd}", {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
    ("posix-inherited-ENV", "posix", False, "{cmd}", {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
]
INV_IDS = [i[0] for i in INVOCATIONS]

#: A KDC and Vault that hang: any Kerberos or network call would blow the time limit.
HANGING = {"SHIM_KINIT_SLEEP": "30", "SHIM_KLIST_SLEEP": "30", "SHIM_KDESTROY_SLEEP": "30",
           "SHIM_CURL_SLEEP": "30", "SHIM_BAO_SLEEP": "30", "SHIM_SSH_SLEEP": "30"}

BASELINE_RC = {
    ".bashrc": "[ -f /etc/bashrc ] && . /etc/bashrc\n",
    ".bash_profile": "[ -f ~/.bashrc ] && . ~/.bashrc\n",
    ".profile": ":\n",
}


def _baseline_home(tmp_path):
    home = (tmp_path / "baseline" / "home" / "mu2etest")
    home.mkdir(parents=True, exist_ok=True)
    home = home.resolve()
    for name, text in BASELINE_RC.items():
        (home / name).write_text(text)
    return home


def _run(inv, home, shim_env, logdir):
    _id, kind, login, template, env_extra = inv
    logdir.mkdir(parents=True, exist_ok=True)
    env = dict(shim_env)
    env.update(HANGING)
    env.update(a1.stub_env(logdir))
    env["SHIM_LOG"] = str(logdir / "shim.log")
    for k, v in env_extra.items():
        env[k] = v.format(home=home)
    Path(env["SHIM_LOG"]).write_text("")
    r = run_shell(kind, home, template.format(cmd=CMD), login=login, env=env, stdin=PAYLOAD, timeout=10)
    return r, env


def _shim_calls(path):
    from helpers.shims import read_shim_log
    return collections.Counter((c["cmd"], tuple(c["argv"])) for c in read_shim_log(path))


def _check(inv, tmp_path, shim_env, breakage):
    base = _baseline_home(tmp_path)
    r0, env0 = _run(inv, base, shim_env, tmp_path / "log-baseline")
    calls0 = _shim_calls(env0["SHIM_LOG"])

    home = a1.install(tmp_path / "inst")
    if breakage != "ok":
        a1.break_install(home, breakage)
    r1, env1 = _run(inv, home, shim_env, tmp_path / "log-installed")
    calls1 = _shim_calls(env1["SHIM_LOG"])

    ctx = "%s/%s\n--- baseline ---\n%r\n--- installed ---\n%r" % (inv[0], breakage, r0, r1)
    assert (r1.rc, r1.out, r1.err) == (r0.rc, r0.out, r0.err), ctx
    if r0.out:  # the baseline ran the command: so did the installed home, unchanged
        assert r1.out == EXPECTED_OUT and r1.rc == 3, ctx
    assert calls1 == calls0, "shim calls differ from the baseline: %s" % ctx
    assert a1.stub_calls(env1) == [], "a helper ran in a non-interactive shell: %s" % ctx
    assert r1.secs < 5, ctx


@pytest.mark.parametrize("inv", INVOCATIONS, ids=INV_IDS)
def test_zero_output_stdin_and_no_calls(inv, tmp_path, shim_env):
    _check(inv, tmp_path, shim_env, "ok")


@pytest.mark.parametrize("breakage", a1.BREAKAGES)
@pytest.mark.parametrize("inv", INVOCATIONS, ids=INV_IDS)
def test_broken_installs_stay_silent(inv, breakage, tmp_path, shim_env):
    if breakage == "unreadable-dotfiles-env" and a1.is_root():
        pytest.skip("root reads a mode-000 file")
    _check(inv, tmp_path, shim_env, breakage)


@pytest.mark.parametrize("kind,cmd", [
    ("bash", ". ~/.bashrc; cat"),
    ("sh", ". ~/.profile; cat"),
    ("posix", ". ~/.profile; cat"),
    ("dash", ". ~/.profile; cat"),
], ids=["bash", "sh", "posix", "dash"])
def test_b14_2_payload_passes_through(kind, cmd, installed_home):
    """B.14 item 2 literally: printf PAYLOAD | bash -c '. ~/.bashrc; cat' prints PAYLOAD in time."""
    home = a1.install(installed_home.parent.parent.parent / "b14")
    r = run_shell(kind, home, cmd, stdin=b"PAYLOAD", timeout=5)
    assert (r.rc, r.out, r.err) == (0, "PAYLOAD", "")
    assert r.secs < 2


NOISY_LOCAL_ENV = ("echo local-env-out\necho local-env-err >&2\nread -r _a1_line\n"
                   "set -x\ncd /\n")


@pytest.mark.parametrize("breakage", ["ok", "syntax-error", "exit", "set-e", "noisy-local"])
def test_env_phase_still_applies_with_broken_fragments(breakage, tmp_path):
    """One fragment failing never stops the next (I6): with a broken 15-* fragment the ENV phase
    still sets MANPATH and ENV and local/env.sh still runs; the options and cwd come back clean."""
    home = a1.install(tmp_path)
    if breakage not in ("ok", "noisy-local"):
        a1.break_install(home, breakage)
    a1.local(home, "env.sh", (NOISY_LOCAL_ENV if breakage == "noisy-local" else "") + "A1_LOCAL_ENV=ran\n")
    show = a1.print_vars(["A1_LOCAL_ENV", "MANPATH", "ENV"])
    for kind, src in (("bash", ". ~/.bashrc"), ("sh", ". ~/.profile"), ("posix", ". ~/.profile"),
                      ("dash", ". ~/.profile")):
        r = run_shell(kind, home, '%s; %s; case $- in *e*|*u*|*x*) echo "A1:OPTS=bad $-";; esac; '
                                  '[ "$PWD" = "$HOME" ] && echo A1:CWD=home' % (src, show))
        got = a1.kv_lines(r.out)
        assert r.err == "" and r.rc == 0, (kind, r)
        assert got["A1_LOCAL_ENV"] == "ran", (kind, r)
        assert got["MANPATH"].endswith("/man:"), (kind, r)
        assert got["ENV"] == "%s/.mu2edaq/current/init/shrc.sh" % home, (kind, r)
        assert "OPTS" not in got and got.get("CWD") == "home", (kind, r)


def test_noninteractive_leaves_no_driver_state(tmp_path):
    """After a non-interactive run only the documented variables remain: the knobs, _df_frag and
    _df_trace_prev (lib/core.sh), _mu2edaq_sh_done after init/sh.sh (tells init/shrc.sh the
    process has run the runtime); no other _mu2edaq_* variable, no helper function, no alias, no
    exit shadow."""
    home = a1.install(tmp_path)
    allowed = {"_df_frag", "_df_trace_prev", "_mu2edaq_sh_done"}
    for kind, src in (("bash", ". ~/.bashrc"), ("posix", ". ~/.profile"), ("dash", ". ~/.profile"),
                      ("sh", ". ~/.profile")):
        # The markers are split in the command text, so the BASH_EXECUTION_STRING value in the
        # output of "set" cannot contain them.
        r = run_shell(kind, home, "%s; set; echo AL''IASES; alias; echo E''ND" % src)
        assert r.rc == 0 and r.err == "", (kind, r)
        head, tail = r.out.split("ALIASES\n", 1)
        names = {l.split("=", 1)[0] for l in head.splitlines() if "=" in l}
        leaked = sorted(n for n in names if (n.startswith("_mu2edaq") or n.startswith("_df_"))
                        and n not in allowed)
        assert leaked == [], (kind, leaked)
        assert ("_mu2edaq_sh_done" in names) == (kind != "bash"), kind
        # the system may define aliases (EL /etc/bashrc -> profile.d/colorgrep.sh): none of ours
        aliases = tail.split("END")[0]
        ours = set(a1.LEGACY_ALIASES + a1.TOOL_ALIASES + a1.IDENTITY_NAMES + ("exit", "logout"))
        names = {re.sub(r"^(alias |')", "", l).split("=", 1)[0] for l in aliases.splitlines() if "=" in l}
        assert not names & ours, (kind, sorted(names & ours))
    r = run_shell("bash", home, ". ~/.bashrc; declare -F | grep -E ' (exit|logout|_mu2edaq_[a-z_]+)$' || echo none")
    assert r.out == "none\n"
    r = run_shell("dash", home, ". ~/.profile; command -v _mu2edaq_noexit; command -v _mu2edaq_after || echo gone")
    assert r.out == "_mu2edaq_noexit\ngone\n", "sh flavour: only the exit delegate stays"


#: Breakages after which the stubs find no entry file (safe mode, no-runtime): no ENV from us.
NO_ENTRY_BREAKAGES = ("dangling-current", "no-current", "no-init")


@pytest.mark.parametrize("kind,src", [
    ("bash", ". ~/.bashrc"), ("bash", ". ~/.bash_profile"), ("bash", ". ~/.profile"),
    ("sh", ". ~/.profile"), ("posix", ". ~/.profile"), ("posix", ". ~/.bashrc"), ("dash", ". ~/.profile"),
], ids=["bash-bashrc", "bash-bash_profile", "bash-profile", "sh", "posix", "posix-bashrc", "dash"])
@pytest.mark.parametrize("breakage", ("ok",) + a1.BREAKAGES)
def test_scripts_with_set_eu_can_source_the_login_files(kind, src, breakage, tmp_path):
    """Scripts often run "set -eu" and then source ~/.bashrc for the environment: they must
    survive it (the system bashrc reads unset variables), keep their options, and get the ENV
    phase, also with every broken install of B.11."""
    if breakage == "unreadable-dotfiles-env" and a1.is_root():
        pytest.skip("root reads a mode-000 file")
    home = a1.install(tmp_path)
    if breakage != "ok":
        a1.break_install(home, breakage)
    r = run_shell(kind, home, 'set -eu; %s; echo "A1:OPTS=$-"; echo "A1:ENV=${ENV-}"; echo A1:END=1' % src)
    got = a1.kv_lines(r.out)
    assert (r.rc, r.err) == (0, ""), r
    assert got.get("END") == "1" and "e" in got["OPTS"] and "u" in got["OPTS"], r
    if breakage in NO_ENTRY_BREAKAGES:
        assert got["ENV"] == "", r
    elif breakage != "no-core":  # without lib/core.sh: init/sh.sh exported ENV, init/bash.sh did not
        assert got["ENV"] == "%s/.mu2edaq/current/init/shrc.sh" % home, r
