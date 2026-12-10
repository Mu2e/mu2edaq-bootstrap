"""Contract 1.7: the pacing window kept across runs, jump hosts counted, connect timeouts judged, ssh's own error
text for direct sessions.

Live 2026-12-09: seven sandbox runs within 75 s, each pacing only itself; then a direct probe of g2gateway01 ended
with ssh exit 255 after 33 s and an *empty* stderr. The probe had attached to the ControlMaster that the previous
runs' ProxyJump hops (as mu2edaq) left behind (same ``%C``), and a ControlMaster client says nothing at LogLevel
INFO when its master dies. Direct sessions now use ``-o ControlPath=none``.

The executor tests run with a fast injected clock and a wall clock derived from it (``Pacer(clock=, wall=)``), so
the persisted window (epoch seconds) and the scheduler's window (clock seconds) agree.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.executor import (  # noqa: E402
    THROTTLED,
    Limits,
    Pacer,
    Pacing,
    Task,
    TaskResult,
    run_tasks,
    throttle_candidate,
)
from mu2edaq_bootstrap.inventory import Host  # noqa: E402
from mu2edaq_bootstrap.pacing_state import SCHEMA, PacingState, open_state, state_path  # noqa: E402
from mu2edaq_bootstrap.printer import _read_out, render_commands  # noqa: E402
from mu2edaq_bootstrap.sshcmd import MasterProbe, render_ssh_config, ssh_argv  # noqa: E402

TIMED_OUT = "ssh: connect to host %s port 22: Connection timed out\n"
JUMP_TIMED_OUT = "ssh: connect to host gw.fnal.gov port 22: Connection timed out\nConnection closed by UNKNOWN port 65535\n"
REFUSED = "ssh: connect to host %s port 22: Connection refused\n"
EPOCH = 1796800000.0


class Clocks(object):
    """A fast monotonic clock (``factor`` clock seconds per real second) and a wall clock that moves with it."""

    def __init__(self, factor=400.0):
        self.factor = factor
        self.t0 = time.monotonic()

    def clock(self):
        return (time.monotonic() - self.t0) * self.factor

    def wall(self):
        return EPOCH + self.clock()


def ok(task, _timeout, _cancel):
    time.sleep(0.002)
    return 0, "", ""


def recorder(clocks, sink, lock):
    def fn(task, _timeout, _cancel):
        with lock:
            sink.append((task.host, task.jump, clocks.clock()))
        time.sleep(0.002)
        return 0, "", ""
    return fn


def max_in_window(stamps, window):
    stamps = sorted(stamps)
    best = 0
    for i, start in enumerate(stamps):
        best = max(best, sum(1 for t in stamps[i:] if t < start + window))
    return best


# --------------------------------------------------------------------------------------------------------------
# the persisted window
# --------------------------------------------------------------------------------------------------------------
def test_back_to_back_runs_share_the_window(tmp_path):
    clocks = Clocks()
    path = tmp_path / "state" / "pacing.json"
    seen, lock = [], threading.Lock()
    for run in ("A", "B"):
        pacer = Pacer(Pacing(rate=3, window=60.0), clock=clocks.clock, wall=clocks.wall,
                      state=PacingState(path, wall=clocks.wall), owner="run-%s" % run)
        tasks = [Task("%s%d" % (run, i), host="mgr", fn=recorder(clocks, seen, lock)) for i in range(3)]
        results = run_tasks(tasks, Limits(per_host=3), 30, pacer=pacer)
        assert [r.reach for r in results] == ["ok"] * 3
    stamps = [t for _h, _j, t in seen]
    assert max_in_window(stamps, 60.0) <= 3, stamps
    assert min(stamps[3:]) >= min(stamps[:3]) + 60.0  # run B waited for run A's window
    doc = json.loads(path.read_text())
    assert doc["schema"] == SCHEMA
    owners = [owner for _t, owner in doc["hosts"]["mgr"]["starts"]]
    assert owners.count("run-A") == 3 and owners.count("run-B") == 3
    assert os.stat(str(path)).st_mode & 0o777 == 0o600 and os.stat(str(path.parent)).st_mode & 0o777 == 0o700


def test_concurrent_runs_claim_under_the_lock(tmp_path):
    clocks = Clocks()
    path = tmp_path / "pacing.json"
    seen, lock = [], threading.Lock()

    def one(run):
        pacer = Pacer(Pacing(rate=2, window=60.0), clock=clocks.clock, wall=clocks.wall,
                      state=PacingState(path, wall=clocks.wall), owner=run)
        run_tasks([Task("%s%d" % (run, i), host="mgr", fn=recorder(clocks, seen, lock)) for i in range(3)],
                  Limits(per_host=3), 30, pacer=pacer)

    threads = [threading.Thread(target=one, args=("run-%d" % n,)) for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    stamps = [t for _h, _j, t in seen]
    assert len(stamps) == 9 and max_in_window(stamps, 60.0) <= 2, sorted(stamps)


def test_state_file_problems_never_stop_a_run(tmp_path):
    clocks = Clocks()
    bad = tmp_path / "pacing.json"
    bad.write_text("{not json")
    state = PacingState(bad, wall=clocks.wall)
    pacer = Pacer(Pacing(rate=5), clock=clocks.clock, wall=clocks.wall, state=state)
    assert [r.reach for r in run_tasks([Task("a", host="h", fn=ok)], Limits(), 30, pacer=pacer)] == ["ok"]
    assert any("not a %s" % SCHEMA in w for w in state.warnings)
    assert json.loads(bad.read_text())["schema"] == SCHEMA  # rewritten
    locked = tmp_path / "ro"
    locked.mkdir()
    os.chmod(str(locked), 0o500)
    try:
        state = PacingState(locked / "sub" / "pacing.json", wall=clocks.wall)
        pacer = Pacer(Pacing(rate=5), clock=clocks.clock, wall=clocks.wall, state=state)
        results = run_tasks([Task("b%d" % i, host="h", fn=ok) for i in range(3)], Limits(), 30, pacer=pacer)
        assert [r.reach for r in results] == ["ok"] * 3
        if os.geteuid() != 0:  # root writes anyway
            assert state.error and not state.enabled and pacer.state is None
            assert pacer.starts("h") and len(pacer.starts("h")) == 3  # the run's own window went on
    finally:
        os.chmod(str(locked), 0o700)


def test_state_path_setting(tmp_path):
    assert state_path(types.SimpleNamespace()) is None  # a run recorded before 1.7, or a test's namespace
    for off in ("none", "off", ""):
        assert open_state(types.SimpleNamespace(pacing_state=off)) is None
    got = state_path(types.SimpleNamespace(pacing_state="~/x/p.json"))
    assert got == Path(os.path.expanduser("~/x/p.json"))
    state = PacingState(tmp_path / "missing" / "p.json")
    assert state.load() == {} and not (tmp_path / "missing").exists()  # a read creates nothing


# --------------------------------------------------------------------------------------------------------------
# jump hosts
# --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("live", [False, True])
def test_sessions_through_a_jump_host_count_on_it_unless_a_master_carries_them(live):
    clocks = Clocks()
    seen, lock = [], threading.Lock()
    asked = []

    def jump_live(jump, user):
        asked.append((jump, user))
        return live

    pacer = Pacer(Pacing(rate=2, window=60.0), clock=clocks.clock, jump_live=jump_live)
    tasks = [Task("w%d" % i, host="w%d.fnal.gov" % i, jump="gw.fnal.gov", jump_user="mu2edaq",
                  fn=recorder(clocks, seen, lock)) for i in range(6)]
    results = run_tasks(tasks, Limits(per_jump=8), 30, pacer=pacer)
    assert [r.reach for r in results] == ["ok"] * 6
    stamps = [t for _h, _j, t in seen]
    assert ("gw.fnal.gov", "mu2edaq") in asked
    if live:
        assert max_in_window(stamps, 60.0) == 6 and pacer.jump_starts == 0 and not pacer.starts("gw.fnal.gov")
    else:
        assert max_in_window(stamps, 60.0) <= 2 and pacer.jump_starts == 6 and len(pacer.starts("gw.fnal.gov")) == 6


def test_a_direct_session_to_the_jump_host_counts_once():
    clocks = Clocks()
    pacer = Pacer(Pacing(rate=2, window=60.0), clock=clocks.clock, jump_live=lambda j, u: False)
    task = Task("gw", host="gw.fnal.gov", jump="gw.fnal.gov", fn=ok)  # deploy's cap_jump of a gateway target
    assert pacer.counted(task) == ["gw.fnal.gov"]
    run_tasks([task], Limits(), 30, pacer=pacer)
    assert pacer.starts("gw.fnal.gov") == pacer.starts("gw.fnal.gov")[:1] and pacer.jump_starts == 0


def test_a_failing_probe_counts_as_no_master():
    def broken(jump, user):
        raise OSError("no ssh")

    pacer = Pacer(Pacing(rate=2), jump_live=broken)
    assert pacer.counted(Task("w", host="w", jump="gw")) == ["w", "gw"]


# --------------------------------------------------------------------------------------------------------------
# connect timeouts and refusals: which host failed, and is it the limit?
# --------------------------------------------------------------------------------------------------------------
def result(task, rc, stderr, timed_out=False):
    return TaskResult(task, rc, "", stderr, timed_out=timed_out)


def test_throttle_candidates():
    direct = Task("d", host="h.fnal.gov")
    jumped = Task("j", host="w.fnal.gov", jump="gw.fnal.gov")
    assert throttle_candidate(direct, result(direct, 255, TIMED_OUT % "h.fnal.gov")) == ("timeout", "h.fnal.gov")
    assert throttle_candidate(direct, result(direct, 255, REFUSED % "h.fnal.gov")) == ("refusal", "h.fnal.gov")
    assert throttle_candidate(direct, result(direct, 255, "Connection timed out during banner exchange\n"
                                                         "Connection to 10.1.2.3 port 22 timed out\n")) == (
        "timeout", "h.fnal.gov")
    assert throttle_candidate(jumped, result(jumped, 255, JUMP_TIMED_OUT)) == ("timeout", "gw.fnal.gov")
    assert throttle_candidate(jumped, result(jumped, 255, (REFUSED % "gw.fnal.gov") +
                                             "Connection closed by UNKNOWN port 65535\n")) == ("refusal", "gw.fnal.gov")
    channel = "channel 0: open failed: connect failed: Connection timed out\nstdio forwarding failed\n" \
              "Connection closed by UNKNOWN port 65535\n"
    assert throttle_candidate(jumped, result(jumped, 255, channel)) == ("timeout", "w.fnal.gov")
    # never: the executor's own timeout, a denial, a name, a payload exit, ssh 255 without a message
    assert throttle_candidate(direct, result(direct, None, "", timed_out=True)) is None
    assert throttle_candidate(direct, result(direct, 255, "u@h.fnal.gov: Permission denied (gssapi-with-mic).\n")) \
        is None
    assert throttle_candidate(direct, result(direct, 255, "ssh: Could not resolve hostname h: nodename nor "
                                                         "servname provided, or not known\n")) is None
    assert throttle_candidate(direct, result(direct, 3, "")) is None
    assert throttle_candidate(direct, result(direct, 255, "")) is None


class Flaky(object):
    """Fails with ``message`` ``failures`` times, then answers."""

    def __init__(self, message, failures):
        self.message, self.left, self.lock = message, failures, threading.Lock()

    def fn(self, task, _timeout, _cancel):
        with self.lock:
            fail = self.left > 0
            self.left -= 1 if fail else 0
        if fail:
            return 255, "", self.message % task.host if "%s" in self.message else self.message
        return 0, "", ""


def test_connect_timeout_after_an_acceptance_in_the_window_is_throttled_and_retried():
    clocks = Clocks()
    pacer = Pacer(Pacing(rate=0, window=60.0, backoff=65.0, retries=2), clock=clocks.clock)
    pacer.accept("g2gateway01.fnal.gov")
    flaky = Flaky(TIMED_OUT, 1)
    (res,) = run_tasks([Task("probe", host="g2gateway01.fnal.gov", fn=flaky.fn)], Limits(), 30, pacer=pacer)
    assert res.reach == "ok" and len(res.throttles) == 1
    attempt = res.throttles[0].to_json()
    assert (attempt["reach"], attempt["rc"], attempt["host"], attempt["backoff"]) == (
        "timeout", 255, "g2gateway01.fnal.gov", 65.0)
    assert "Connection timed out" in attempt["stderr"]
    # Each attempt is judged by its own start: after the 65 s backoff the acceptance is older than the 60 s window,
    # so a host that stays silent ends as a timeout, with the throttled attempt recorded.
    (res,) = run_tasks([Task("probe2", host="g2gateway01.fnal.gov", fn=Flaky(TIMED_OUT, 99).fn)], Limits(), 30,
                       pacer=pacer)
    assert res.reach == "timeout" and len(res.throttles) == 1 and not res.throttled
    # With a window longer than the backoffs every retry still has the evidence: throttled for good.
    long_window = Pacer(Pacing(rate=0, window=300.0, backoff=65.0, retries=2), clock=clocks.clock)
    long_window.accept("g2gateway01.fnal.gov")
    (res,) = run_tasks([Task("probe3", host="g2gateway01.fnal.gov", fn=Flaky(TIMED_OUT, 99).fn)], Limits(), 30,
                       pacer=long_window)
    assert res.reach == THROTTLED and res.throttle_count == 3 and res.throttle_on == "g2gateway01.fnal.gov"


def test_connect_timeout_without_a_recent_acceptance_stays_a_timeout():
    clocks = Clocks(factor=1000.0)
    pacer = Pacer(Pacing(rate=0, window=60.0, backoff=65.0, retries=2), clock=clocks.clock)
    pacer.accept("h.fnal.gov")
    time.sleep(0.1)  # 100 clock seconds: the acceptance is older than the window
    (res,) = run_tasks([Task("t", host="h.fnal.gov", fn=Flaky(TIMED_OUT, 1).fn)], Limits(), 30, pacer=pacer)
    assert res.reach == "timeout" and not res.throttles
    # a refusal needs only an acceptance earlier in this run (contract 1.6)
    (res,) = run_tasks([Task("r", host="h.fnal.gov", fn=Flaky(REFUSED, 1).fn)], Limits(), 30, pacer=pacer)
    assert res.reach == "ok" and len(res.throttles) == 1


def test_the_executors_own_timeout_is_never_throttled():
    pacer = Pacer(Pacing(rate=0, backoff=0.1, retries=2))
    pacer.accept("h")

    def hang(task, timeout, cancel):
        cancel.wait(timeout + 1)
        return 255, "", ""

    tasks = [Task("hang", host="h", fn=hang, timeout=0.2)]
    (res,) = run_tasks(tasks, Limits(), 0.2, pacer=pacer)
    assert not res.throttles and res.reach != THROTTLED


def test_a_dead_jump_hop_is_judged_on_the_jump_host():
    clocks = Clocks()
    pacer = Pacer(Pacing(rate=0, window=60.0, backoff=65.0, retries=1), clock=clocks.clock)
    pacer.accept("w.fnal.gov")  # the target answered before, the jump host did not: not the jump's limit
    (res,) = run_tasks([Task("a", host="w.fnal.gov", jump="gw.fnal.gov", fn=Flaky(JUMP_TIMED_OUT, 1).fn)],
                       Limits(), 30, pacer=pacer)
    assert res.reach == "jump_down" and not res.throttles
    pacer.accept("gw.fnal.gov")
    (res,) = run_tasks([Task("b", host="w.fnal.gov", jump="gw.fnal.gov", fn=Flaky(JUMP_TIMED_OUT, 1).fn)],
                       Limits(), 30, pacer=pacer)
    assert res.reach == "ok" and res.throttles[0].host == "gw.fnal.gov"


def test_a_jumped_session_that_reached_the_target_proves_the_jump_host():
    pacer = Pacer(Pacing(rate=0))
    run_tasks([Task("a", host="w.fnal.gov", jump="gw.fnal.gov", fn=ok)], Limits(), 30, pacer=pacer)
    assert pacer.accepted("w.fnal.gov") and pacer.accepted("gw.fnal.gov")


def test_an_acceptance_in_another_run_counts_within_the_window(tmp_path):
    """The g2gateway01 case: the previous runs' hops were accepted 16 s before the probe. The window is 600 clock
    seconds (1.5 s real at the 400x clock): with 60 a slow CI runner took longer than 150 ms between the two runs
    (CI run 48484002384, macOS)."""
    clocks = Clocks()
    path = tmp_path / "pacing.json"
    first = Pacer(Pacing(rate=0), clock=clocks.clock, wall=clocks.wall, state=PacingState(path, wall=clocks.wall))
    run_tasks([Task("hop", host="w.fnal.gov", jump="g2gateway01.fnal.gov", fn=ok)], Limits(), 30, pacer=first)
    second = Pacer(Pacing(rate=0, window=600.0, backoff=65.0, retries=2), clock=clocks.clock, wall=clocks.wall,
                   state=PacingState(path, wall=clocks.wall))
    (res,) = run_tasks([Task("probe", host="g2gateway01.fnal.gov", fn=Flaky(TIMED_OUT, 1).fn)], Limits(), 30,
                       pacer=second)
    assert res.reach == "ok" and res.throttles and res.throttles[0].reach == "timeout"
    alone = Pacer(Pacing(rate=0, window=600.0, backoff=65.0, retries=2), clock=clocks.clock)  # no state: 1.6
    (res,) = run_tasks([Task("probe", host="g2gateway01.fnal.gov", fn=Flaky(TIMED_OUT, 1).fn)], Limits(), 30,
                       pacer=alone)
    assert res.reach == "timeout" and not res.throttles


def test_ssh_255_with_an_empty_stderr_is_an_error_not_a_throttle():
    """The live signature (rc 255, 33 s, nothing on stderr): there is no evidence of what failed."""
    pacer = Pacer(Pacing(rate=0, backoff=0.1, retries=2))
    pacer.accept("g2gateway01.fnal.gov")
    (res,) = run_tasks([Task("probe", host="g2gateway01.fnal.gov", fn=lambda t, to, c: (255, "", ""))], Limits(), 30,
                       pacer=pacer)
    assert res.reach == "error" and not res.throttles


# --------------------------------------------------------------------------------------------------------------
# direct sessions and the master probe
# --------------------------------------------------------------------------------------------------------------
def test_a_direct_session_never_shares_a_master(tmp_path):
    gw = Host("g2gateway01.fnal.gov", "g2gateway01", (), "mc1-gateway", None, None)
    worker = Host("mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-05", (), "mc1-worker", "g2gateway01.fnal.gov",
                  "mu2edaq")
    cfg = tmp_path / "ssh_config"
    argv = ssh_argv(cfg, gw, "mu2edaq", None)
    assert argv[3:5] == ["-o", "ControlPath=none"] and "-J" not in argv
    assert "ControlPath=none" not in ssh_argv(cfg, worker, "root", "mu2edaq")
    real = shutil.which("ssh")
    if real is None or "fakes" in real:
        return
    control = Path(tempfile.mkdtemp(prefix="mdq", dir="/tmp"))
    try:
        cfg.write_text(render_ssh_config(["g2gateway01.fnal.gov"], control, 15))
        resolved = subprocess.run([real, "-G"] + argv[1:-1], capture_output=True, text=True).stdout
        assert "controlpath" not in {line.split(" ", 1)[0] for line in resolved.splitlines()}
        hop = subprocess.run([real, "-G", "-F", str(cfg), "-l", "mu2edaq", "g2gateway01.fnal.gov"],
                             capture_output=True, text=True).stdout
        assert "controlpath %s/" % control in hop and "controlmaster auto" in hop
    finally:
        shutil.rmtree(str(control), ignore_errors=True)


@pytest.mark.skipif(shutil.which("ssh") is None, reason="no ssh client for -G")
def test_master_probe_sees_a_listening_control_socket(tmp_path):
    control = Path(tempfile.mkdtemp(prefix="mdq", dir="/tmp"))
    try:
        cfg = tmp_path / "ssh_config"
        cfg.write_text(render_ssh_config(["gw.example.org"], control, 15))
        probe = MasterProbe(cfg, ttl=0.0)
        path = probe.control_path("gw.example.org", "mu2edaq")
        assert path and path.startswith(str(control) + "/")
        assert probe.alive("gw.example.org", "mu2edaq") is False
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(path)
        listener.listen(1)
        try:
            assert probe.alive("gw.example.org", "mu2edaq") is True
            assert probe.alive("gw.example.org", "mu2eshift") is False  # another hop, another %C
        finally:
            listener.close()
        assert probe.alive("gw.example.org", "mu2edaq") is False  # a stale socket file is not a master
        assert MasterProbe(tmp_path / "missing_config").alive("gw.example.org", "u") is False
    finally:
        shutil.rmtree(str(control), ignore_errors=True)


# --------------------------------------------------------------------------------------------------------------
# commands.sh (print mode)
# --------------------------------------------------------------------------------------------------------------
TIMEOUT_ONCE = """import sys
from pathlib import Path
counter = Path(sys.argv[1])
left = int(counter.read_text()) if counter.exists() else 0
if left > 0:
    counter.write_text(str(left - 1))
    sys.stderr.write("ssh: connect to host mgr.fnal.gov port 22: Connection timed out\\n")
    sys.exit(255)
print("payload output")
"""


def make_round(tmp_path, argv, host, cap_jump=None):
    run = tmp_path / "run"
    rdir = run / "rounds" / "001-probe"
    (rdir / "payload").mkdir(parents=True)
    (rdir / "out").mkdir()
    (rdir / "payload" / "0000").write_text("")
    stored = [{"index": 0, "argv": argv, "local": False, "host": {"fqdn": host}, "timeout": 30, "key": "probe:0",
               "cap_jump": cap_jump}]
    return run, rdir, stored


def run_commands(run, text):
    (run / "commands.sh").write_text(text)
    fake = run.parent / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "klist").write_text("#!/bin/sh\nexit 0\n")
    os.chmod(str(fake / "klist"), 0o755)
    env = dict(os.environ, PATH="%s:%s" % (fake, os.environ.get("PATH", "/usr/bin:/bin")))
    return subprocess.run(["bash", str(run / "commands.sh")], capture_output=True, text=True, timeout=120, env=env)


@pytest.mark.shell
@pytest.mark.parametrize("seen_age, expect", [(0, "1 0"), (None, None), (3600, None)])
def test_commands_sh_retries_a_connect_timeout_after_a_recent_acceptance(tmp_path, seen_age, expect):
    script = tmp_path / "timeout.py"
    script.write_text(TIMEOUT_ONCE)
    counter = tmp_path / "counter"
    counter.write_text("1")
    run, rdir, stored = make_round(tmp_path, [sys.executable, str(script), str(counter)], "mgr.fnal.gov")
    seen = {} if seen_age is None else {"mgr.fnal.gov": int(time.time()) - seen_age}
    text = render_commands(run, "001-probe", stored, Limits(), "test",
                           pacing=Pacing(rate=0, window=60.0, backoff=0.2, retries=2), seen=seen)
    proc = run_commands(run, text)
    assert proc.returncode == 0, proc.stderr
    marker = rdir / "out" / "0000.throttled"
    if expect is None:
        assert not marker.exists() and (rdir / "out" / "0000.rc").read_text().strip() == "255"
    else:
        assert marker.read_text().strip() == expect and (rdir / "out" / "0000.rc").read_text().strip() == "0"
        assert "throttled by mgr.fnal.gov (rate limit); retry 1 of 2 in 0.2 s (timeout)" in proc.stderr
        assert _read_out(rdir / "out", 0)[7] == (1, False, [])
    assert (run / "rate" / "mgr.fnal.gov.seen").read_text().strip().isdigit() if expect else True


@pytest.mark.shell
def test_commands_sh_seeds_the_other_runs_and_gates_the_jump_host(tmp_path):
    argv = ["ssh", "-F", "/r/ssh_config", "-J", "mu2edaq@gw.fnal.gov", "root@w.fnal.gov", "exec /bin/sh -s"]
    run, _rdir, stored = make_round(tmp_path, argv, "w.fnal.gov", cap_jump="gw.fnal.gov")
    now = int(time.time())
    text = render_commands(run, "001-probe", stored, Limits(), "test", pacing=Pacing(rate=2, window=60.0),
                           seed={"gw.fnal.gov": [now - 5, now - 3]}, seen={"gw.fnal.gov": now - 4})
    assert "jump=gw.fnal.gov; juser=mu2edaq; cfg=/r/ssh_config;" in text
    assert "printf '%%s\\n' %d %d >rate/gw.fnal.gov.seed" % (now - 5, now - 3) in text
    assert "[ -s rate/gw.fnal.gov.seen ] || printf '%%s\\n' %d >rate/gw.fnal.gov.seen" % (now - 4) in text
    assert 'ssh -F "$cfg" -O check ${juser:+-l "$juser"} "$jump"' in text
    path = tmp_path / "c.sh"
    path.write_text(text)
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        proc = subprocess.run([shellcheck, "-s", "bash", str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout
