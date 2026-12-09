"""Stream A1: kill switches and safe mode of the sh/bash stubs (INTERFACES section 3, DESIGN B.3,
B.11).

Order, first match wins: MU2EDAQ_DOTFILES_DISABLE (not empty, not 0) -> "env"; the bash command
line containing MU2EDAQ_DOTFILES_DISABLE=1 -> "cmdline"; ~/.mu2edaq/disable -> "file";
~/.mu2edaq/disable.<short host> -> "host-file"; an unreadable entry file -> "no-runtime".
Safe mode: builtins only; PATH gets ~/.local/bin in front and ~/bin, ~/.mu2edaq/current/bin at the
end (each only if absent); one stderr line in interactive shells, nothing otherwise; nothing of the
runtime runs (no local file, no helper). Checked for every entry: ~/.bashrc (bash), ~/.bash_profile
(bash -l), ~/.profile (sh -l, dash -l, bash --posix) and init/shrc.sh ($ENV of dash -i and
bash --posix -i on bash 4+).
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

SHOW = a1.print_vars(["A1_LOCAL_ENV", "MANPATH", "ENV", "PATH"])
HOST = "mu2e-a1test-07"


def _dash_reads_profile(home):
    """EL9/EL10: dash -l aborts in /etc/profile (profile.d/lang.sh) and never reads ~/.profile."""
    return "SURVIVED" in run_shell("dash", home, ". /etc/profile; echo SURVIVED").out


#: Interactive entries: id, kind, login, extra env ({home} substituted).
ENTRIES = [
    ("bashrc", "bash", False, {}),
    ("bash_profile", "bash", True, {}),
    ("profile-sh", "sh", True, {}),
    ("profile-dash", "dash", True, {}),
    ("shrc-dash", "dash", False, {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
    ("shrc-posix", "posix", False, {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
]
ENTRY_IDS = [e[0] for e in ENTRIES]


def _home(tmp_path):
    home = a1.install(tmp_path)
    a1.local(home, "env.sh", "A1_LOCAL_ENV=ran\n")
    return home


def _env(entry, home, tmp_path, extra=None):
    env = a1.stub_env(tmp_path, {"HOSTNAME": HOST + ".fnal.gov"})
    for k, v in entry[3].items():
        env[k] = v.format(home=home)
    env.update(extra or {})
    return env


def _run_entry(entry, home, tmp_path, extra=None, interactive=True):
    _id, kind, login, _extra = entry
    if kind == "dash" and login and not _dash_reads_profile(home):
        pytest.skip("this platform's /etc/profile stops dash -l before ~/.profile (EL9/EL10)")
    env = _env(entry, home, tmp_path, extra)
    return run_shell(kind, home, SHOW, interactive=interactive, login=login, env=env), env


def _seen_host(entry, home, tmp_path):
    """The short host name the stub of this entry sees. The tests pass HOSTNAME=HOST..., but EL's
    /etc/profile sets HOSTNAME again in login shells (to the real name, as in production)."""
    _id, kind, login, _extra = entry
    if kind == "dash" and login and not _dash_reads_profile(home):
        pytest.skip("this platform's /etc/profile stops dash -l before ~/.profile (EL9/EL10)")
    env = _env(entry, home, tmp_path, {"MU2EDAQ_DOTFILES_DISABLE": "1"})
    r = run_shell(kind, home, 'h=${HOSTNAME:-}; echo "A1:H=${h%%.*}"', login=login, env=env)
    return a1.kv_lines(r.out).get("H") or HOST


def _safe_lines(err):
    return [l for l in err.splitlines() if l.startswith("mu2edaq-dotfiles: SAFE MODE")]


SWITCHES = [
    # id, environment, files to create under ~/.mu2edaq, expected reason
    ("env-1", {"MU2EDAQ_DOTFILES_DISABLE": "1"}, [], "env"),
    ("env-yes", {"MU2EDAQ_DOTFILES_DISABLE": "yes"}, [], "env"),
    ("file", {}, ["disable"], "file"),
    ("host-file", {}, ["disable." + HOST], "host-file"),
    ("env-before-file", {"MU2EDAQ_DOTFILES_DISABLE": "1"}, ["disable", "disable." + HOST], "env"),
    ("file-before-host", {}, ["disable", "disable." + HOST], "file"),
]


@pytest.mark.parametrize("switch", SWITCHES, ids=[s[0] for s in SWITCHES])
@pytest.mark.parametrize("entry", ENTRIES, ids=ENTRY_IDS)
def test_switch_selects_safe_mode_with_one_line(entry, switch, tmp_path):
    if entry[1] == "posix" and a1.bash_version() < (4,):
        pytest.skip("bash 3.2 --posix -i reads ~/.bashrc, not $ENV (covered by test_A1_platform)")
    home = _home(tmp_path)
    host = _seen_host(entry, home, tmp_path)
    for name in switch[2]:
        (home / ".mu2edaq" / name.replace(HOST, host)).write_text("")
    r, _env_used = _run_entry(entry, home, tmp_path, switch[1])
    got = a1.kv_lines(r.out)
    assert _safe_lines(r.err) == [a1.SAFE_LINE % switch[3]], r
    assert r.err.strip() == a1.SAFE_LINE % switch[3], "nothing but the one line: %r" % r.err
    assert got["A1_LOCAL_ENV"] == "<unset>", "safe mode runs no local file"
    assert a1.stub_calls(_env_used) == [], "safe mode runs no helper"
    path = got["PATH"].split(":")
    assert path[0] == "%s/.local/bin" % home
    assert path[-2:] == ["%s/bin" % home, "%s/.mu2edaq/current/bin" % home]


@pytest.mark.parametrize("entry", ENTRIES, ids=ENTRY_IDS)
@pytest.mark.parametrize("value", ["", "0"], ids=["empty", "zero"])
def test_disable_empty_or_zero_is_normal_mode(entry, value, tmp_path):
    if entry[1] == "posix" and a1.bash_version() < (4,):
        pytest.skip("bash 3.2 --posix -i reads ~/.bashrc, not $ENV")
    home = _home(tmp_path)
    r, env = _run_entry(entry, home, tmp_path, {"MU2EDAQ_DOTFILES_DISABLE": value})
    assert _safe_lines(r.err) == [] and r.err == "", r
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "ran"
    assert any(c.startswith("mu2edaq-tail ") for c in a1.stub_calls(env)), "normal mode ran the tail"


@pytest.mark.parametrize("breakage", ["dangling-current", "no-current", "no-init"])
@pytest.mark.parametrize("entry", ENTRIES, ids=ENTRY_IDS)
def test_missing_runtime_is_safe_mode_no_runtime(entry, breakage, tmp_path):
    """B.11: current missing or dangling -> safe mode + one line (interactive). Under shrc.sh a
    dangling current means $ENV itself is gone: the shell then reads nothing (no line)."""
    if entry[1] == "posix" and a1.bash_version() < (4,):
        pytest.skip("bash 3.2 --posix -i reads ~/.bashrc, not $ENV")
    home = _home(tmp_path)
    a1.break_install(home, breakage)
    r, _used = _run_entry(entry, home, tmp_path)
    got = a1.kv_lines(r.out)
    assert got["A1_LOCAL_ENV"] == "<unset>"
    if entry[0].startswith("shrc") and breakage != "no-init":
        assert r.err == "", "the $ENV file is gone with current: nothing to say it"
    elif entry[0].startswith("shrc"):
        assert r.err == "", "no init/: shrc.sh is gone too"
    else:
        assert r.err.strip() == a1.SAFE_LINE % "no-runtime", r


@pytest.mark.parametrize("entry", ENTRIES[:4], ids=ENTRY_IDS[:4])
def test_switches_are_silent_when_not_interactive(entry, tmp_path):
    home = _home(tmp_path)
    (home / ".mu2edaq" / "disable").write_text("")
    if entry[0] == "bashrc":  # a non-interactive bash reads ~/.bashrc only when sshd starts it
        r = run_shell("bash", home, SHOW, env=_env(entry, home, tmp_path, {"SSH_CLIENT": "192.0.2.1 1 22"}))
    else:
        r, _used = _run_entry(entry, home, tmp_path, interactive=False)
    assert (r.rc, r.err) == (0, ""), r
    got = a1.kv_lines(r.out)
    assert got["A1_LOCAL_ENV"] == "<unset>" and got["MANPATH"] == "<unset>"
    assert got["PATH"].split(":")[0] == "%s/.local/bin" % home


def test_cmdline_switch_out_of_band_recovery(tmp_path):
    """ssh -t acct@host 'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l': the bash sshd starts reads
    ~/.bashrc with the command in BASH_EXECUTION_STRING (cmdline, silent); the login bash it execs
    has the variable in its environment (env, one line)."""
    home = _home(tmp_path)
    env = a1.stub_env(tmp_path, {"SSH_CLIENT": "192.0.2.1 50000 22"})
    # Outer shell only: the switch is seen in the command line.
    r = run_shell("bash", home, ": MU2EDAQ_DOTFILES_DISABLE=1; " + SHOW, env=env)
    assert (r.rc, r.err) == (0, "")
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "<unset>", "cmdline switch in the sshd bash"
    # Without it the same shell runs the ENV phase.
    r = run_shell("bash", home, SHOW, env=env)
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "ran"
    # The whole recovery command; the inner shell is an interactive login shell.
    inner = "MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l -i -c %s" % a1.sq(SHOW)
    r = run_shell("bash", home, inner, env=env)
    assert layout.strip_jobctl_noise(r.err).strip() == a1.SAFE_LINE % "env", r
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "<unset>"
    assert a1.stub_calls(env) == []


def test_cmdline_switch_env1_recovery_form(tmp_path):
    """The documented recovery line, ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1
    bash -l' (C-3: every login shell parses it; tcsh is covered end to end in tests/integration):
    the sshd bash takes the cmdline switch, the login bash env(1) starts takes the env switch."""
    home = _home(tmp_path)
    env = a1.stub_env(tmp_path, {"SSH_CLIENT": "192.0.2.1 50000 22"})
    inner = "exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l -i -c %s" % a1.sq(SHOW)
    r = run_shell("bash", home, inner, env=env)
    assert layout.strip_jobctl_noise(r.err).strip() == a1.SAFE_LINE % "env", r
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "<unset>"
    assert a1.stub_calls(env) == []


def test_no_stub_or_runtime_file_names_the_tcsh_breaking_recovery_line():
    """BS-001: the home/bashrc comment named 'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l', which a tcsh
    login shell answers with "Command not found" (C-3). Every stub and runtime file that names a
    recovery line names the env(1) form."""
    good = "'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'"
    assert good in (a1.REPO / "home" / "bashrc").read_text()
    files = [p for d in ("home", "runtime") for p in sorted((a1.REPO / d).rglob("*")) if p.is_file()]
    bad = [str(p) for p in files if "'MU2EDAQ_DOTFILES_DISABLE=1 exec" in p.read_text(errors="replace")]
    assert bad == []


def test_cmdline_switch_comes_after_env_and_before_file(tmp_path):
    home = _home(tmp_path)
    (home / ".mu2edaq" / "disable").write_text("")
    env = a1.stub_env(tmp_path)
    cmd = "MU2EDAQ_DOTFILES_DISABLE=1 true; . ~/.bashrc"
    r = run_shell("bash", home, "bash -i -c %s" % a1.sq(cmd), env=env)
    # the inner interactive bash reads ~/.bashrc itself: BASH_EXECUTION_STRING holds cmd.
    lines = _safe_lines(layout.strip_jobctl_noise(r.err))
    assert lines and set(lines) == {a1.SAFE_LINE % "cmdline"}, r
    r = run_shell("bash", home, "bash -i -c %s" % a1.sq(cmd),
                  env=dict(env, MU2EDAQ_DOTFILES_DISABLE="1"))
    lines = _safe_lines(layout.strip_jobctl_noise(r.err))
    assert lines and set(lines) == {a1.SAFE_LINE % "env"}, r


def test_host_file_order_and_empty_host(tmp_path):
    """host-file comes before no-runtime; an empty short host name skips the host check."""
    home = _home(tmp_path)
    (home / ".mu2edaq" / ("disable." + HOST)).write_text("")
    a1.break_install(home, "dangling-current")
    r = run_shell("bash", home, SHOW, interactive=True, env={"HOSTNAME": HOST + ".fnal.gov"})
    assert r.err.strip() == a1.SAFE_LINE % "host-file"
    (home / ".mu2edaq" / "disable.").write_text("")
    r = run_shell("bash", home, SHOW, interactive=True, env={"HOSTNAME": ".fnal.gov"})
    assert r.err.strip() == a1.SAFE_LINE % "no-runtime", "'disable.' never matches an empty host"


@pytest.mark.skipif(a1.kernel_short_hostname() is None, reason="needs /proc/sys/kernel/hostname (Linux)")
@pytest.mark.parametrize("entry", ["profile-dash", "shrc-dash"])
def test_host_file_under_dash_uses_the_kernel_hostname(entry, tmp_path):
    """dash sets no HOSTNAME: ~/.profile and init/shrc.sh read /proc/sys/kernel/hostname, builtins
    only, so disable.<host> works there too (INTERFACES 3 names ${HOSTNAME%%.*}; this extends it
    to shells without HOSTNAME)."""
    ent = dict((e[0], e) for e in ENTRIES)[entry]
    home = _home(tmp_path)
    (home / ".mu2edaq" / ("disable." + a1.kernel_short_hostname())).write_text("")
    if ent[2] and not _dash_reads_profile(home):
        r = run_shell("dash", home, ". ~/.profile; " + SHOW, interactive=True, env={"HOSTNAME": None})
    else:
        env = {"HOSTNAME": None}
        for k, v in ent[3].items():
            env[k] = v.format(home=home)
        r = run_shell("dash", home, SHOW, interactive=True, login=ent[2], env=env)
    assert r.err.strip() == a1.SAFE_LINE % "host-file", r


def test_safe_mode_path_adds_only_what_is_missing(tmp_path):
    home = _home(tmp_path)
    (home / ".mu2edaq" / "disable").write_text("")
    start = "%s/bin:/usr/bin:/bin:%s/.local/bin" % (home, home)
    r = run_shell("bash", home, SHOW, interactive=True, env={"PATH": start})
    assert a1.kv_lines(r.out)["PATH"] == start + ":%s/.mu2edaq/current/bin" % home
    r = run_shell("bash", home, SHOW, interactive=True, env={"PATH": ""})
    path = a1.kv_lines(r.out)["PATH"]
    assert path == "%s/.local/bin:%s/bin:%s/.mu2edaq/current/bin" % (home, home, home), \
        "an empty PATH gets no empty element (that would mean the working directory)"


def test_safe_mode_leaves_environment_alone(tmp_path):
    """System defaults only: no MANPATH, ENV, PAGER, aliases, functions or prompt from us."""
    home = _home(tmp_path)
    (home / ".mu2edaq" / "disable").write_text("")
    cmd = ('%s; echo "A1:PAGER=${PAGER-<unset>}"; alias | wc -l | tr -d " " | sed "s/^/A1:ALIASES=/"; '
           'declare -F | grep -c mu2e | sed "s/^/A1:FUNCS=/"' % SHOW)
    r = run_shell("bash", home, cmd, interactive=True, env={"PAGER": None})
    got = a1.kv_lines(r.out)
    assert got["MANPATH"] == got["ENV"] == got["PAGER"] == "<unset>"
    assert got["FUNCS"] == "0"


def test_bash_profile_without_bashrc(tmp_path):
    """.bash_profile with ~/.bashrc missing runs the same safe-mode block (reason no-bashrc)."""
    home = _home(tmp_path)
    (home / ".bashrc").unlink()
    r = run_shell("bash", home, SHOW, interactive=True, login=True)
    assert r.err.strip() == a1.SAFE_LINE % "no-bashrc", r
    got = a1.kv_lines(r.out)
    assert got["A1_LOCAL_ENV"] == "<unset>"
    assert got["PATH"].split(":")[0] == "%s/.local/bin" % home
    r = run_shell("bash", home, SHOW, login=True)
    assert r.err == "", "silent when not interactive"


def test_profile_hands_bash_over_to_bashrc(tmp_path):
    """bash -l without ~/.bash_profile reads ~/.profile, which runs ~/.bashrc (bash flavour)."""
    home = _home(tmp_path)
    (home / ".bash_profile").unlink()
    env = a1.stub_env(tmp_path)
    r = run_shell("bash", home, SHOW + '; type mu2e-identity | head -1', interactive=True, login=True,
                  env=env)
    assert r.err == "", r
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "ran"
    assert "mu2e-identity is a function" in r.out, "the bash flavour (30-identity.bash) ran"
    assert any(c.startswith("mu2edaq-tail --shell=bash --login=1") for c in a1.stub_calls(env))
    # with ~/.bashrc gone too, ~/.profile runs the runtime itself (still the bash flavour)
    (home / ".bashrc").unlink()
    (tmp_path / "2").mkdir()
    env = a1.stub_env(tmp_path / "2")
    r = run_shell("bash", home, SHOW, interactive=True, login=True, env=env)
    assert r.err == "" and a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "ran", r
    assert any(c.startswith("mu2edaq-tail --shell=bash --login=1") for c in a1.stub_calls(env))


def test_reentry_guard_variable(tmp_path):
    """_mu2edaq_rc set (a login file being read) makes every stub do nothing."""
    home = _home(tmp_path)
    for kind, src in (("bash", ". ~/.bashrc"), ("bash", ". ~/.bash_profile"), ("sh", ". ~/.profile"),
                      ("dash", ". ~/.profile")):
        r = run_shell(kind, home, "_mu2edaq_rc=1; %s; %s" % (src, SHOW))
        got = a1.kv_lines(r.out)
        assert got["A1_LOCAL_ENV"] == "<unset>" and got["MANPATH"] == "<unset>", (kind, src, r)


def test_stubs_need_home(tmp_path):
    """Without HOME the stubs do nothing (no path can be trusted)."""
    home = _home(tmp_path)
    for kind, src in (("bash", ". %s/.bashrc" % home), ("bash", ". %s/.bash_profile" % home),
                      ("dash", ". %s/.profile" % home), ("bash", ". %s/.bash_logout" % home)):
        r = run_shell(kind, home, "unset HOME; %s; echo \"A1:PATH=$PATH\"" % src)
        assert r.err == "" and a1.kv_lines(r.out)["PATH"] == layout.BASE_PATH, (kind, src, r)


def test_stub_files_start_with_the_header():
    for name in a1.HOME_STUBS:
        first = (a1.REPO / "home" / name).read_text().splitlines()[0]
        assert first == layout.STUB_HEADER, name


def test_logout_stub_respects_switches(tmp_path):
    home = _home(tmp_path)
    a1.local(home, "logout.sh", "echo A1-LOGOUT-RAN\n")
    r = run_shell("bash", home, "exit 0", interactive=True, login=True)
    assert "A1-LOGOUT-RAN" in r.out
    (home / ".mu2edaq" / "disable").write_text("")
    r = run_shell("bash", home, "exit 0", interactive=True, login=True)
    assert "A1-LOGOUT-RAN" not in r.out
    # bash itself says "logout" when an interactive login shell exits
    err = [l for l in r.err.splitlines() if l != "logout"]
    assert err == [a1.SAFE_LINE % "file"], "the logout stub adds no second line"
    os.unlink(str(home / ".mu2edaq" / "disable"))
    r = run_shell("bash", home, "exit 0", interactive=True, login=True, env={"MU2EDAQ_DOTFILES_DISABLE": "1"})
    assert "A1-LOGOUT-RAN" not in r.out
