"""Stream A1: bash 3.2 and 5.x behaviour and the platform facts the runtime relies on.

Measured facts (macOS bash 3.2.57, EL9 bash 5.1.8, EL10 bash 5.2.26; E hand-off and this stream):
* bash --posix -i and POSIXLY_CORRECT=1 bash -i read $ENV on bash 4 and later, but ~/.bashrc on
  bash 3.2 (in posix mode). Both roads end in the sh flavour of the driver.
* bash --posix -l -c reads no profile at all. bash --posix -l -i reads ~/.bash_profile on 3.2 and
  only $ENV on 5.x.
* bash started as "sh" (/bin/sh on EL and macOS) reads ~/.profile and $ENV *before* it enters
  posix mode, so the driver sees plain bash there and takes the bash flavour.
* EL9/EL10: dash -l aborts in /etc/profile (profile.d/lang.sh has bash-only syntax) and never
  reads ~/.profile; macOS dash -l reads it.
* bash 5 has $EPOCHREALTIME: the TRACE knob prints per-fragment times; bash 3.2 prints labels.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

SHOW = a1.print_vars(["A1_LOCAL_ENV", "ENV", "MANPATH"]) + \
    '; case $(type mu2e-identity 2>/dev/null) in *function*) echo A1:ID=function;; ' \
    '*alias*) echo A1:ID=alias;; *) echo A1:ID=none;; esac; echo "A1:PS1=$PS1"'


@pytest.fixture
def home(tmp_path):
    h = a1.install(tmp_path)
    a1.local(h, "env.sh", "A1_LOCAL_ENV=ran\n")
    return h


def _tail(env):
    return [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-tail")]


@pytest.mark.parametrize("how", ["--posix", "POSIXLY_CORRECT"])
def test_posix_bash_interactive_gets_the_sh_flavour(how, home, tmp_path):
    env = a1.stub_env(tmp_path, {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home})
    if how == "POSIXLY_CORRECT":
        env["POSIXLY_CORRECT"] = "1"
        r = run_shell("bash", home, SHOW, interactive=True, env=env)
    else:
        r = run_shell("posix", home, SHOW, interactive=True, env=env)
    got = a1.kv_lines(r.out)
    assert r.err == "", r
    assert got["A1_LOCAL_ENV"] == "ran" and got["ID"] == "alias", (a1.bash_version(), r)
    assert got["PS1"].startswith("[${USER:-${LOGNAME:-}}"), "the plain prompt"
    assert _tail(env) == ["mu2edaq-tail --shell=sh --login=0 tty=-"]


def test_bash32_posix_reads_bashrc_bash5_reads_env(home, tmp_path):
    """Which file bash --posix -i reads; whichever it is, the result is the same."""
    a1.write(home / ".a1-env-marker.sh", 'echo A1:READ=ENV\n. "$HOME/.mu2edaq/current/init/shrc.sh"\n')
    env = a1.stub_env(tmp_path, {"ENV": "%s/.a1-env-marker.sh" % home})
    r = run_shell("posix", home, SHOW, interactive=True, env=env)
    got = a1.kv_lines(r.out)
    if a1.bash_version() >= (4,):
        assert got.get("READ") == "ENV"
    else:
        assert "READ" not in got, "bash 3.2 reads ~/.bashrc instead"
    assert got["A1_LOCAL_ENV"] == "ran" and got["ID"] == "alias" and r.err == ""


def test_posix_login(home, tmp_path):
    env = a1.stub_env(tmp_path, {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home})
    r = run_shell("posix", home, SHOW, login=True, env=dict(env, ENV=None))
    assert a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "<unset>" and r.err == "", "bash --posix -l -c reads nothing"
    r = run_shell("posix", home, SHOW, interactive=True, login=True, env=env)
    got = a1.kv_lines(r.out)
    assert r.err == "" and got["A1_LOCAL_ENV"] == "ran" and got["ID"] == "alias", r
    assert _tail(env) == ["mu2edaq-tail --shell=sh --login=1 tty=-"], "login known from shopt"


def test_bin_sh_reads_startup_files_before_posix_mode(home, tmp_path):
    """sh -l and sh -i where /bin/sh is bash: the bash flavour (see the module doc)."""
    is_bash = run_shell("sh", home, 'echo "${BASH_VERSION:+bash}"').out == "bash\n"
    flavour = "bash" if is_bash else "sh"
    env = a1.stub_env(tmp_path)
    r = run_shell("sh", home, SHOW + '; echo "A1:SO=$SHELLOPTS"', interactive=True, login=True, env=env)
    got = a1.kv_lines(r.out)
    assert r.err == "" and got["A1_LOCAL_ENV"] == "ran", r
    assert _tail(env) == ["mu2edaq-tail --shell=%s --login=1 tty=-" % flavour]
    if is_bash:
        assert got["ID"] == "function" and got["PS1"] == a1.LEGACY_PS1
        assert ":posix" in got["SO"], "posix mode starts after the startup files"
    (tmp_path / "2").mkdir()
    env = a1.stub_env(tmp_path / "2", {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home})
    r = run_shell("sh", home, SHOW, interactive=True, env=env)
    assert r.err == "" and a1.kv_lines(r.out)["A1_LOCAL_ENV"] == "ran"
    assert _tail(env) == ["mu2edaq-tail --shell=%s --login=0 tty=-" % flavour]


def test_dash_login_and_the_system_profile(home, tmp_path, in_container):
    survives = "SURVIVED" in run_shell("dash", home, ". /etc/profile; echo SURVIVED").out
    if in_container:
        assert not survives, "EL9/EL10 /etc/profile stops dash (E hand-off)"
    r = run_shell("dash", home, SHOW, login=True)
    got = a1.kv_lines(r.out)
    if survives:
        assert got["A1_LOCAL_ENV"] == "ran" and got["ENV"].endswith("/init/shrc.sh"), r
    else:
        assert r.rc == 2 and "A1:" not in r.out, "dash exits in /etc/profile before ~/.profile and the command"
        assert "/etc/profile" in r.err and str(home) not in r.err, "the error is the system's, not ours"


@pytest.mark.parametrize("kind,login,interactive", [
    ("bash", False, False), ("bash", True, False), ("bash", False, True), ("bash", True, True),
    ("posix", False, True), ("sh", True, True), ("sh", True, False),
])
def test_no_errors_in_any_bash_mode(kind, login, interactive, home, tmp_path):
    """bash 3.2 (macOS) must not produce errors; neither may 5.x."""
    env = a1.stub_env(tmp_path, {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home,
                                 "SSH_CLIENT": "192.0.2.1 1 22"})
    r = run_shell(kind, home, "echo A1:OK=1", login=login, interactive=interactive, env=env)
    assert r.err == "" and a1.kv_lines(r.out)["OK"] == "1", (a1.bash_version(), r)


@pytest.mark.needs_bash5
def test_trace_times_with_epochrealtime(home, tmp_path, bash_kind):
    r = run_shell(bash_kind, home, "true", interactive=True, env={"MU2EDAQ_DOTFILES_TRACE": "1"})
    lines = [l for l in r.err.splitlines() if l.startswith("mu2edaq-dotfiles: trace")]
    assert len(lines) >= 14, r.err
    for line in lines:
        assert re.match(r"mu2edaq-dotfiles: trace +\d+\.\d{3} ms  \S+", line), line


def test_trace_labels_only_without_epochrealtime(home, tmp_path):
    """dash has no $EPOCHREALTIME: labels only."""
    env = {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home, "MU2EDAQ_DOTFILES_TRACE": "1"}
    r = run_shell("dash", home, "true", interactive=True, env=env)
    lines = [l for l in r.err.splitlines() if l.startswith("mu2edaq-dotfiles: trace")]
    assert lines and not any(re.search(r"\d\.\d{3} ms", l) for l in lines), r.err


@pytest.mark.skipif(a1.kernel_short_hostname() is None, reason="needs /proc/sys/kernel/hostname (Linux)")
def test_dash_learns_the_host_from_proc(home, tmp_path):
    """dash sets no HOSTNAME: the driver reads /proc/sys/kernel/hostname for 60-prompt/80-host."""
    host = a1.kernel_short_hostname()
    a1.write(a1.release(home) / "host.d" / (host + ".sh"), "A1_HOSTFILE=ran\n")
    env = {"ENV": "%s/.mu2edaq/current/init/shrc.sh" % home, "HOSTNAME": None}
    r = run_shell("dash", home, 'echo "A1:PS1=$PS1"; echo "A1:HF=${A1_HOSTFILE-<unset>}"',
                  interactive=True, env=env)
    got = a1.kv_lines(r.out)
    assert ("@%s:" % host) in got["PS1"] and got["HF"] == "ran", r


def test_bash_sets_hostname_itself(home, tmp_path):
    """bash takes HOSTNAME from the environment when it is there, else from the kernel: the tests
    use the first to pretend to be a host, production gets the second."""
    r = run_shell("bash", home, 'echo "A1:H=$HOSTNAME"', env={"HOSTNAME": "mu2e-dcs-01.fnal.gov"})
    assert a1.kv_lines(r.out)["H"] == "mu2e-dcs-01.fnal.gov"
    r = run_shell("bash", home, 'echo "A1:H=$HOSTNAME"', env={"HOSTNAME": None})
    assert a1.kv_lines(r.out)["H"] not in ("", "<unset>")
