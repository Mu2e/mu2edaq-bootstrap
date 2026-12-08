"""H-09: concurrency caps never exceeded (instrumented fake tasks), timeouts, cancel and Ctrl-C cleanup."""

import collections
import json
import os
import random
import signal
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.executor import MAX_PER_JUMP, Interrupted, Limits, Task, TaskResult, run_tasks  # noqa: E402


class Meter:
    """Counts tasks in flight per cap key and records the maxima (the instrument of the fake tasks)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.live = collections.Counter()
        self.peak = collections.Counter()
        self.starts = {}

    def keys(self, task):
        keys = [("total", "")]
        if task.jump:
            keys.append(("jump", task.jump))
        if task.host:
            keys.append(("host", task.host))
        if task.domain:
            keys.append(("domain", task.domain))
        return keys

    def fake(self, duration):
        def fn(task, timeout, cancel):
            with self.lock:
                self.starts[task.key] = time.monotonic()
                for key in self.keys(task):
                    self.live[key] += 1
                    self.peak[key] = max(self.peak[key], self.live[key])
            time.sleep(duration)
            with self.lock:
                for key in self.keys(task):
                    self.live[key] -= 1
            return 0, "out:" + task.key, ""
        return fn

    def max_of(self, kind):
        return max([v for (k, _name), v in self.peak.items() if k == kind] or [0])


def fleet_tasks(meter, count, seed):
    rng = random.Random(seed)
    jumps = [None, "g2gateway01.fnal.gov", "mu2egateway01.fnal.gov", "mu2edaq-gateway.fnal.gov"]
    tasks = []
    for i in range(count):
        number = rng.randrange(14)
        host = "host-%02d" % number
        jump = jumps[number % len(jumps)]  # every host has one fixed jump, as in the inventory
        domain = rng.choice([None, "nfs:mgr-01", "local:%s" % host, "marker:%d" % rng.randrange(4)])
        tasks.append(Task("t%03d" % i, host=host, jump=jump, domain=domain,
                          fn=meter.fake(rng.uniform(0.0005, 0.012))))
    return tasks


@pytest.mark.parametrize(
    "limits",
    [Limits(), Limits(total=3, per_jump=2, per_host=1, per_domain=1), Limits(total=20, per_jump=8, per_host=3,
                                                                              per_domain=2)],
    ids=["defaults", "tight", "wide"],
)
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_caps_are_never_exceeded(limits, seed):
    meter = Meter()
    tasks = fleet_tasks(meter, 300, seed)
    results = run_tasks(tasks, limits, timeout=30)
    assert [r.task for r in results] == tasks  # input order
    assert all(r.rc == 0 and r.stdout == "out:" + r.key and not r.cancelled for r in results)
    assert meter.max_of("total") <= limits.total
    assert meter.max_of("jump") <= limits.per_jump
    assert meter.max_of("host") <= limits.per_host
    assert meter.max_of("domain") <= limits.per_domain
    assert sum(meter.live.values()) == 0


def barrier_tasks(n_parties, n_tasks, timeout, **placement):
    barrier = threading.Barrier(n_parties, timeout=timeout)

    def fn(task, _timeout, _cancel):
        try:
            barrier.wait()
            return 0, "", ""
        except threading.BrokenBarrierError:
            return 1, "", "broken"

    return [Task("b%d" % i, fn=fn, **{k: (v(i) if callable(v) else v) for k, v in placement.items()})
            for i in range(n_tasks)]


@pytest.mark.parametrize(
    "cap,limits,placement",
    [
        ("total", Limits(total=12), {"host": lambda i: "h%d" % i}),
        ("per_jump", Limits(total=12, per_jump=4), {"host": lambda i: "h%d" % i, "jump": "gw"}),
        ("per_host", Limits(total=12, per_host=2), {"host": "same"}),
        ("per_domain", Limits(total=12, per_domain=3), {"host": lambda i: "h%d" % i, "domain": "nfs:mgr-01"}),
    ],
)
def test_each_cap_is_reached_but_not_passed(cap, limits, placement):
    allowed = {"total": limits.total, "per_jump": limits.per_jump, "per_host": limits.per_host,
               "per_domain": limits.per_domain}[cap]
    # exactly `allowed` tasks can meet at a barrier: the cap is reachable
    results = run_tasks(barrier_tasks(allowed, allowed, 10, **placement), limits, timeout=30)
    assert [r.rc for r in results] == [0] * allowed
    # one more party can never assemble: the cap is enforced
    results = run_tasks(barrier_tasks(allowed + 1, allowed + 1, 0.5, **placement), limits, timeout=30)
    assert [r.rc for r in results] == [1] * (allowed + 1)


def test_a_busy_host_does_not_block_other_hosts():
    meter = Meter()
    tasks = [Task("a%d" % i, host="A", fn=meter.fake(0.2)) for i in range(3)]
    tasks += [Task("b%d" % i, host="B", fn=meter.fake(0.01)) for i in range(3)]
    run_tasks(tasks, Limits(total=4, per_host=1), timeout=30)
    assert meter.starts["b0"] < meter.starts["a1"]  # B ran while A's tasks were still queued
    assert meter.max_of("host") == 1


def test_callbacks_run_in_the_calling_thread_once_per_task():
    seen = collections.Counter()
    caller = threading.current_thread()

    def on_start(task):
        assert threading.current_thread() is caller
        seen["start:" + task.key] += 1

    def on_done(result):
        assert threading.current_thread() is caller and isinstance(result, TaskResult)
        seen["done:" + result.key] += 1

    tasks = [Task("t%d" % i, host="h%d" % (i % 3), fn=lambda t, to, c: (0, "", "")) for i in range(20)]
    run_tasks(tasks, Limits(total=5), timeout=10, on_start=on_start, on_done=on_done)
    assert set(seen.values()) == {1} and len(seen) == 40


def test_subprocess_io_and_classification():
    tasks = [
        Task("io", ["sh", "-c", "cat; echo to-stderr >&2; exit 3"], stdin=b"payload bytes\n", host="h1"),
        Task("ssh-error", ["sh", "-c", "echo 'ssh: connect to host x port 22: Connection refused' >&2; exit 255"],
             host="h2"),
        Task("missing", ["/nonexistent/bin/ssh", "-V"], host="h3"),
        Task("empty", [], host="h4"),
        Task("raises", host="h5", fn=lambda t, to, c: 1 / 0),
    ]
    io_, ssh_error, missing, empty, raises = run_tasks(tasks, Limits(), timeout=30)
    assert (io_.rc, io_.stdout, io_.stderr, io_.reach) == (3, "payload bytes\n", "to-stderr\n", "ok")
    assert (ssh_error.rc, ssh_error.reach) == (255, "refused")
    assert missing.rc == 255 and missing.error and missing.reach == "error"
    assert "cannot run /nonexistent/bin/ssh" in missing.stderr
    assert empty.rc == 255 and empty.reach == "error"
    assert raises.rc == 255 and "ZeroDivisionError" in raises.error and raises.reach == "error"
    assert all(r.started is not None and r.elapsed >= 0 for r in (io_, ssh_error, missing, raises))


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


def wait_dead(pids, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and any(alive(p) for p in pids):
        time.sleep(0.05)
    return [p for p in pids if alive(p)]


def test_timeout_kills_the_whole_process_group(tmp_path):
    pidfile = tmp_path / "bg.pid"
    task = Task("slow", ["sh", "-c", 'sleep 30 & echo $! > "%s"; wait' % pidfile], host="h", timeout=0.5)
    started = time.monotonic()
    (result,) = run_tasks([task], Limits(), timeout=60)
    assert time.monotonic() - started < 10
    assert result.timed_out and not result.cancelled and result.reach == "timeout"
    assert result.rc is not None and result.rc < 0
    assert wait_dead([int(pidfile.read_text())]) == []  # the background child died with its group


def test_default_timeout_applies_when_the_task_has_none(tmp_path):
    (result,) = run_tasks([Task("slow", ["sleep", "30"], host="h")], Limits(), timeout=0.3)
    assert result.timed_out


def test_cancel_event_stops_running_and_queued_tasks(tmp_path):
    cancel = threading.Event()
    tasks = [Task("t%d" % i, ["sh", "-c", 'echo $$ > "%s/pid.%d"; exec sleep 30' % (tmp_path, i)], host="h%d" % i)
             for i in range(5)]
    timer = threading.Timer(1.0, cancel.set)
    timer.start()
    started = time.monotonic()
    results = run_tasks(tasks, Limits(total=2), timeout=60, cancel=cancel)
    timer.cancel()
    assert time.monotonic() - started < 15
    ran = [r for r in results if r.rc is not None]
    never = [r for r in results if r.rc is None]
    assert len(ran) == 2 and len(never) == 3
    assert all(r.cancelled for r in results)
    assert all(r.rc < 0 for r in ran)
    pids = [int(p.read_text()) for p in tmp_path.glob("pid.*")]
    assert len(pids) == 2 and wait_dead(pids) == []


DRIVER = textwrap.dedent("""
    import json, sys
    sys.path.insert(0, sys.argv[1])
    from mu2edaq_bootstrap.executor import Interrupted, Limits, Task, run_tasks
    piddir = sys.argv[2]
    tasks = [Task("t%d" % i, ["sh", "-c", 'echo $$ > "%s/pid.%d"; exec sleep 60' % (piddir, i)], host="h%d" % i)
             for i in range(5)]
    try:
        run_tasks(tasks, Limits(total=3), timeout=120)
        print(json.dumps({"interrupted": False}))
    except Interrupted as exc:
        print(json.dumps({"interrupted": True, "is_keyboard_interrupt": isinstance(exc, KeyboardInterrupt),
                          "results": [[r.key, r.rc, r.cancelled] for r in exc.results]}))
        sys.exit(130)
""")


def test_ctrl_c_stops_every_child_and_reports_partial_results(tmp_path):
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    piddir = tmp_path / "pids"
    piddir.mkdir()
    proc = subprocess.Popen([sys.executable, str(driver), str(REPO / "src"), str(piddir)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and len(list(piddir.glob("pid.*"))) < 3:
        time.sleep(0.05)
    pids = [int(p.read_text()) for p in piddir.glob("pid.*")]
    assert len(pids) == 3, "tasks did not start"
    proc.send_signal(signal.SIGINT)  # the operator's Ctrl-C reaches the tool, not its children (new sessions)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 130, err
    report = json.loads(out.strip().splitlines()[-1])
    assert report["interrupted"] and report["is_keyboard_interrupt"]
    results = {key: (rc, cancelled) for key, rc, cancelled in report["results"]}
    assert len(results) == 5 and all(cancelled for _rc, cancelled in results.values())
    assert sorted(k for k, (rc, _c) in results.items() if rc is None) == ["t3", "t4"]  # never started
    assert all(rc < 0 for k, (rc, _c) in results.items() if k in ("t0", "t1", "t2"))  # stopped by signal
    assert wait_dead(pids) == []


def test_interrupted_is_a_keyboard_interrupt():
    exc = Interrupted([])
    assert isinstance(exc, KeyboardInterrupt) and exc.results == []


@pytest.mark.parametrize(
    "kwargs",
    [{"total": 0}, {"per_jump": 0}, {"per_host": -1}, {"per_domain": 0}, {"per_jump": MAX_PER_JUMP + 1},
     {"total": 2.5}, {"total": True}],
)
def test_limits_validation(kwargs):
    with pytest.raises(ValueError):
        Limits(**kwargs)


def test_limits_from_settings():
    assert Limits.from_settings(types.SimpleNamespace()) == Limits(12, 4, 2, 1)
    assert Limits.from_settings(types.SimpleNamespace(parallel=6, per_jump=8, per_host=1, per_domain=1)) == Limits(
        6, 8, 1, 1)
    with pytest.raises(ValueError):
        Limits.from_settings(types.SimpleNamespace(per_jump=9))


@pytest.mark.parametrize("timeout", [0, -1, None, "10", True])
def test_run_tasks_timeout_validation(timeout):
    with pytest.raises(ValueError):
        run_tasks([], Limits(), timeout=timeout)


def test_no_tasks():
    assert run_tasks([], Limits(), timeout=1) == []
