"""Stream A1: idempotence (DESIGN B.14 item 7). PATH and MANPATH (and the rest of what the runtime
sets) are unchanged after 3 re-sources and in 3 nested shells; the session helper and the tail run
once per process, every process.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

STATE_VARS = ["PATH", "MANPATH", "ENV", "PAGER", "PS1", "VAULT_ADDR", "BAO_ADDR", "CETPKG_J"]


def snapshot(tag):
    """sh code printing one line A1:<tag>=<state> with the variables, the alias names and the count
    of functions, the same way in bash and dash."""
    vars_part = "|".join('${%s-<unset>}' % v for v in STATE_VARS)
    return ('printf "A1:%s=%%s|%%s\\n" "%s" "$(alias | sed "s/^alias //; s/^\'//; s/=.*//" | sort | tr "\\n" ",")"'
            % (tag, vars_part))


@pytest.fixture
def home(tmp_path):
    return a1.install(tmp_path)


@pytest.mark.parametrize("kind,src,interactive,env", [
    ("bash", ". ~/.bashrc", True, {}),
    ("bash", ". ~/.bashrc", False, {}),
    ("bash", ". ~/.bash_profile", False, {}),
    ("sh", ". ~/.profile", False, {}),
    ("posix", ". ~/.profile", False, {}),
    ("dash", ". ~/.profile", False, {}),
    ("dash", ". ~/.mu2edaq/current/init/sh.sh", True, {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
], ids=["bash-i", "bash", "bash_profile", "sh", "posix", "dash", "dash-i"])
def test_three_resources(kind, src, interactive, env, home, tmp_path):
    env = dict((k, v.format(home=home)) for k, v in env.items())
    env.update(a1.stub_env(tmp_path))
    first = src + "; " if not interactive else ""
    cmd = first + snapshot("s0") + "; " + "; ".join("%s; %s" % (src, snapshot("s%d" % i)) for i in (1, 2, 3))
    r = run_shell(kind, home, cmd, interactive=interactive, env=env)
    assert r.rc == 0 and r.err == "", r
    got = a1.kv_lines(r.out)
    assert got["s0"] == got["s1"] == got["s2"] == got["s3"], r.out
    assert str(home) + "/.local/bin:" in got["s0"]
    if interactive:
        calls = a1.stub_calls(env)
        assert len([c for c in calls if c.startswith("mu2edaq-tail")]) == 1, calls
        assert len([c for c in calls if c.startswith("mu2edaq-session")]) == 1, calls


@pytest.mark.parametrize("kind,env", [
    ("bash", {}),
    ("dash", {"ENV": "{home}/.mu2edaq/current/init/shrc.sh"}),
], ids=["bash", "dash"])
def test_three_nested_shells(kind, env, home, tmp_path):
    env = dict((k, v.format(home=home)) for k, v in env.items())
    env.update(a1.stub_env(tmp_path))
    inner = snapshot("n3")
    for level in (2, 1):
        inner = "%s; %s -i -c %s" % (snapshot("n%d" % level), kind if kind == "dash" else "bash", a1.sq(inner))
    cmd = "%s; %s -i -c %s" % (snapshot("n0"), kind if kind == "dash" else "bash", a1.sq(inner))
    r = run_shell(kind, home, cmd, interactive=True, env=env)
    assert r.rc == 0, r
    got = a1.kv_lines(r.out)
    assert got["n0"] == got["n1"] == got["n2"] == got["n3"], r.out
    calls = a1.stub_calls(env)
    assert len([c for c in calls if c.startswith("mu2edaq-tail")]) == 4, "once per process: %r" % calls
    assert len([c for c in calls if c.startswith("mu2edaq-session")]) == 4, calls


def test_nested_login_shells_keep_our_order(home, tmp_path):
    """bash -l nested three times. The system /etc/profile runs again in each: on EL its pathmunge
    only appends what is missing, so ~/.local/bin stays first; macOS path_helper moves the system
    directories in front of everything, and 10-path never moves an entry that is already there.
    Everywhere: no duplicate, ~/bin and current/bin last, MANPATH prefix once, and the PATH of
    every nested login shell is the same."""
    env = a1.stub_env(tmp_path)
    show = 'echo "A1:P$((${A1_DEPTH:-0}))=$PATH"; echo "A1:M$((${A1_DEPTH:-0}))=$MANPATH"'
    cmd = show
    for depth in (3, 2, 1):
        cmd = "%s; A1_DEPTH=%d bash -l -i -c %s" % (show, depth, a1.sq(cmd))
    r = run_shell("bash", home, "export A1_DEPTH; " + cmd, interactive=True, login=True, env=env)
    got = a1.kv_lines(r.out)
    h = str(home)
    path_helper = os.path.exists("/usr/libexec/path_helper")
    for d in range(4):
        path = got["P%d" % d].split(":")
        if not path_helper:
            assert path[0] == h + "/.local/bin", (d, path)
        assert path.index(h + "/.local/bin") < path.index(h + "/bin"), (d, path)
        assert path[-2:] == [h + "/bin", h + "/.mu2edaq/current/bin"], (d, path)
        assert len(path) == len(set(path)), (d, path)
        man = got["M%d" % d].split(":")
        if not path_helper:  # path_helper puts the system man directories first as well
            assert man[:2] == [h + "/.local/share/man", h + "/man"], (d, man)
        assert man.count(h + "/.local/share/man") == man.count(h + "/man") == 1, (d, man)
        assert man.index(h + "/.local/share/man") < man.index(h + "/man"), (d, man)
    assert got["P1"] == got["P2"] == got["P3"] and got["M1"] == got["M2"] == got["M3"]
    calls = a1.stub_calls(env)
    assert [c for c in calls if c.startswith("mu2edaq-tail")] == ["mu2edaq-tail --shell=bash --login=1 tty=-"] * 4
