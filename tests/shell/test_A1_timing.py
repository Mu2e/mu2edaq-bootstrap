"""Stream A1: the ENV-path timing budget (DESIGN B.13 and B.14 item 13).

B.13 targets: the fork-free ENV path 1-3 ms, non-interactive shells "about 0 ms", interactive login
under 150 ms. The bounds here are deliberately loose (CI machines and emulated containers are
slow); they catch a fork, a sleep or a lock wait sneaking into the path, not a few milliseconds.
"""

import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

RUNS = 15
#: extra wall time allowed per non-interactive shell (median), seconds
ENV_PATH_BUDGET = 0.10
#: extra wall time allowed per interactive shell with the stub helpers (median), seconds
INTERACTIVE_BUDGET = 0.50
#: in-shell time of the ENV phase with $EPOCHREALTIME (bash 5), milliseconds
IN_SHELL_BUDGET_MS = 40.0


def _median(kind, home, cmd, env=None, interactive=False, runs=RUNS):
    times = []
    for _ in range(runs):
        r = run_shell(kind, home, cmd, env=env, interactive=interactive)
        assert r.rc == 0, r
        times.append(r.secs)
    return statistics.median(times)


def _baseline_home(tmp_path):
    base = (tmp_path / "base" / "home" / "mu2etest")
    base.mkdir(parents=True)
    # "if" rather than "&&": without /etc/bashrc (Debian/Ubuntu have /etc/bash.bashrc) the file must still
    # return 0, as the managed stub does.
    (base / ".bashrc").write_text("if [ -f /etc/bashrc ]; then . /etc/bashrc; fi\n")
    (base / ".profile").write_text(":\n")
    return base.resolve()


@pytest.mark.parametrize("kind,cmd", [("bash", ". ~/.bashrc"), ("dash", ". ~/.profile"),
                                      ("sh", ". ~/.profile")], ids=["bash", "dash", "sh"])
def test_env_path_budget(kind, cmd, tmp_path):
    home = a1.install(tmp_path)
    base = _baseline_home(tmp_path)
    run_shell(kind, home, cmd)  # warm the caches
    t_base = _median(kind, base, cmd)
    t_inst = _median(kind, home, cmd)
    assert t_inst - t_base < ENV_PATH_BUDGET, "ENV path costs %.1f ms (baseline %.1f ms)" % (
        1000 * (t_inst - t_base), 1000 * t_base)


@pytest.mark.needs_bash5
def test_env_phase_in_shell_time(tmp_path, bash_kind):
    home = a1.install(tmp_path)
    cmd = ('s=$EPOCHREALTIME; . ~/.mu2edaq/current/init/bash.sh; e=$EPOCHREALTIME; '
           'echo "A1:US=$(( (${e/[.,]/} - ${s/[.,]/}) ))"')
    samples = []
    for _ in range(RUNS):
        r = run_shell(bash_kind, home, cmd)
        samples.append(int(a1.kv_lines(r.out)["US"]) / 1000.0)
    assert statistics.median(samples) < IN_SHELL_BUDGET_MS, samples


def test_interactive_budget(tmp_path):
    home = a1.install(tmp_path)
    base = _baseline_home(tmp_path)
    t_base = _median("bash", base, "true", interactive=True, runs=7)
    t_inst = _median("bash", home, "true", interactive=True, runs=7)
    assert t_inst - t_base < INTERACTIVE_BUDGET, "interactive start costs %.1f ms" % (1000 * (t_inst - t_base))


def test_kdc_that_hangs_cannot_slow_the_env_path(tmp_path, shim_env):
    """Non-interactive shells never call Kerberos: a KDC (kinit, klist) that sleeps 30 s costs
    nothing."""
    home = a1.install(tmp_path)
    env = dict(shim_env, SHIM_KINIT_SLEEP="30", SHIM_KLIST_SLEEP="30", SSH_CLIENT="192.0.2.1 1 22")
    start = time.monotonic()
    r = run_shell("bash", home, "echo ok", env=env, timeout=10)
    assert (r.rc, r.out, r.err) == (0, "ok\n", "")
    assert time.monotonic() - start < 3
