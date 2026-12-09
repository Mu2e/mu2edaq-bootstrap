"""Contract 1.6: per-host pacing of new connections and throttle-aware retries in the executor.

Live 2026-12-09: about four new ssh connections to mu2e-mgr-01 within seconds (through the shared gateway) and every
later connection from that gateway was refused for 50-60 s. These tests run the scheduler with a fast injected
clock (``Pacer(clock=...)``: one real millisecond is several clock seconds), so the 60 s windows and 65 s backoffs
of the defaults cost well under a second, and with instrumented callable tasks that emulate a host's
new-connection rate limit (every attempt counts, refused ones included), refusing with OpenSSH's messages.
"""

import collections
import sys
import threading
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.access import may_fall_back  # noqa: E402
from mu2edaq_bootstrap.executor import (  # noqa: E402
    THROTTLED,
    Interrupted,
    Limits,
    Pacer,
    Pacing,
    Task,
    run_tasks,
)
from mu2edaq_bootstrap.settings import FLEET_DEFAULTS, load_settings  # noqa: E402

CHANNEL_REFUSED = ("channel 0: open failed: connect failed: Connection refused\nstdio forwarding failed\n"
                   "Connection closed by UNKNOWN port 65535\n")
MUX_REFUSED = "Stdio forwarding request failed: Session open refused by peer\nConnection closed by UNKNOWN port 65535\n"
DIRECT_REFUSED = "ssh: connect to host %s port 22: Connection refused\n"
DENIED = "mu2etrk@%s: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\n"


class FastClock(object):
    """Monotonic seconds times ``factor`` (the scheduler polls at least every 0.25 real seconds)."""

    def __init__(self, factor=400.0):
        self.factor = factor
        self.t0 = time.monotonic()

    def __call__(self):
        return (time.monotonic() - self.t0) * self.factor


class LimitedHost(object):
    """A host with a per-source new-connection rate limit: refuses when ``count`` attempts arrived within the last
    ``window`` clock seconds (refused attempts count too). Records the clock time of every attempt."""

    def __init__(self, clock, count=3, window=60.0, message=CHANNEL_REFUSED, down=False, work=0.002):
        self.clock, self.count, self.window, self.message, self.down = clock, count, window, message, down
        self.work = work
        self.lock = threading.Lock()
        self.hits = []
        self.attempts = []
        self.refusals = 0

    def fn(self, task, _timeout, _cancel):
        with self.lock:
            now = self.clock()
            self.attempts.append(now)
            recent = [t for t in self.hits if t > now - self.window]
            refused = self.down or len(recent) >= self.count
            self.hits = recent + [now]
            self.refusals += 1 if refused else 0
        if refused:
            return 255, "", self.message % task.host if "%s" in self.message else self.message
        time.sleep(self.work)
        return 0, "frames:" + task.key, ""


def max_in_window(stamps, window):
    """The largest number of ``stamps`` inside any half-open window of length ``window``."""
    stamps = sorted(stamps)
    best = 0
    for i, start in enumerate(stamps):
        best = max(best, sum(1 for t in stamps[i:] if t < start + window))
    return best


def test_defaults_match_the_settings_table():
    assert Pacing() == Pacing(rate=3, window=60.0, backoff=65.0, retries=2)
    s = load_settings(None, FLEET_DEFAULTS, {})
    assert Pacing.from_settings(s) == Pacing()
    assert Pacing.from_settings(types.SimpleNamespace()) == Pacing()
    assert Pacing.from_settings(types.SimpleNamespace(connect_rate_per_host=5, connect_rate_window_s=30,
                                                      throttle_backoff_s=0, throttle_retries=0)) == \
        Pacing(5, 30.0, 0.0, 0)
    assert Pacing().describe() == "3 new connections per 60 s" and Pacing(rate=0).describe() == "no pacing"


@pytest.mark.parametrize("kwargs", [{"rate": -1}, {"retries": -1}, {"window": 0}, {"window": -5}, {"backoff": -1},
                                    {"rate": 2.5}, {"rate": True}, {"window": float("inf")}, {"backoff": "x"}])
def test_pacing_validation(kwargs):
    with pytest.raises(ValueError):
        Pacing(**kwargs)
    with pytest.raises(ValueError):
        Pacing.from_settings(types.SimpleNamespace(connect_rate_per_host="many"))


def test_pacer_sliding_window():
    pacer = Pacer(Pacing(rate=2, window=10.0))
    assert pacer.ready_at("h", 0.0) == 0.0
    pacer.note_start("h", 0.0)
    pacer.note_start("h", 1.0)
    assert pacer.ready_at("h", 2.0) == 10.0  # the oldest of the last two starts leaves the window
    assert pacer.ready_at("other", 2.0) == 2.0
    assert pacer.ready_at("h", 10.0) == 10.0
    pacer.note_start("h", 10.0)
    assert pacer.ready_at("h", 10.5) == 11.0
    assert pacer.starts("h") == [0.0, 1.0, 10.0]
    assert Pacer(Pacing(rate=0)).ready_at("h", 5.0) == 5.0


def test_pacing_never_exceeds_the_rate_and_other_hosts_proceed():
    clock = FastClock()
    pacer = Pacer(Pacing(rate=3, window=60.0), clock=clock)
    mgr = LimitedHost(clock, count=3, window=60.0)
    other = LimitedHost(clock, count=100, window=60.0)  # six hosts, one connection each
    held = []
    tasks = [Task("mgr-%02d" % i, host="mu2e-mgr-01", fn=mgr.fn) for i in range(10)]
    tasks += [Task("trk-%02d" % i, host="mu2e-trk-0%d" % i, fn=other.fn) for i in range(6)]
    results = run_tasks(tasks, Limits(total=12, per_host=2), timeout=30, pacer=pacer,
                        on_hold=lambda task, secs: held.append((task.key, secs)))
    assert [r.reach for r in results] == ["ok"] * 16
    assert mgr.refusals == 0 and other.refusals == 0
    assert max_in_window(pacer.starts("mu2e-mgr-01"), 60.0) == 3
    assert max_in_window(mgr.attempts, 60.0) <= 3  # as the host saw them, too
    # the other hosts never waited for mu2e-mgr-01's window
    assert max(other.attempts) < sorted(mgr.attempts)[3]
    assert {key for key, _secs in held} == {"mgr-%02d" % i for i in range(3, 10)}
    assert all(0 < secs <= 60.0 for _key, secs in held)


def test_one_pacer_spans_every_round_of_a_run():
    """The discovery probe and the account sessions after it share one window (the live burst was a probe plus
    three account sessions)."""
    clock = FastClock()
    pacer = Pacer(Pacing(rate=3, window=60.0), clock=clock)
    host = LimitedHost(clock, count=3, window=60.0)
    (probe,) = run_tasks([Task("probe", host="mgr", fn=host.fn)], Limits(), 30, pacer=pacer)
    assert probe.reach == "ok"
    accounts = run_tasks([Task("acct-%02d" % i, host="mgr", fn=host.fn) for i in range(20)], Limits(per_host=2), 30,
                         pacer=pacer)
    assert [r.reach for r in accounts] == ["ok"] * 20 and host.refusals == 0
    assert len(pacer.starts("mgr")) == 21 and max_in_window(pacer.starts("mgr"), 60.0) == 3


def test_without_a_pacer_nothing_is_paced_or_retried():
    clock = FastClock()
    host = LimitedHost(clock, count=3, window=60.0)
    results = run_tasks([Task("t%d" % i, host="mgr", fn=host.fn) for i in range(6)], Limits(per_host=6), 30)
    assert sorted(r.reach for r in results) == ["ok"] * 3 + ["refused"] * 3
    assert all(not r.throttles and not r.throttled for r in results)


def test_rate_zero_turns_pacing_off_but_keeps_throttle_retries():
    clock = FastClock()
    pacer = Pacer(Pacing(rate=0, window=60.0, backoff=65.0, retries=2), clock=clock)
    host = LimitedHost(clock, count=3, window=60.0)
    throttled = []
    results = run_tasks([Task("t%d" % i, host="mgr", fn=host.fn) for i in range(6)], Limits(per_host=2), 30,
                        pacer=pacer, on_throttle=lambda r, n, b: throttled.append((r.key, n, b)))
    assert [r.reach for r in results] == ["ok"] * 6  # every refusal was a throttle and its retry succeeded
    assert host.refusals >= 1 and len(throttled) == host.refusals
    assert all(b == 65.0 for _k, _n, b in throttled)
    retried = [r for r in results if r.throttles]
    assert retried and all(r.throttle_count == len(r.throttles) and not r.throttled for r in retried)
    first = retried[0].throttles[0]
    assert (first.reach, first.rc, first.backoff) == ("refused", 255, 65.0)
    assert "Connection closed by UNKNOWN port 65535" in first.stderr
    assert pacer.throttles == host.refusals and pacer.accepted("mgr")


@pytest.mark.parametrize("message,raw", [(CHANNEL_REFUSED, "refused"), (MUX_REFUSED, "jump_down"),
                                         (DIRECT_REFUSED, "refused")])
def test_a_refusal_after_an_accepted_connection_is_throttled(message, raw):
    clock = FastClock()
    pacer = Pacer(Pacing(rate=0, backoff=65.0, retries=1), clock=clock)
    host = LimitedHost(clock, count=1, window=60.0, message=message)
    (first,) = run_tasks([Task("probe", host="mgr", fn=host.fn)], Limits(), 30, pacer=pacer)
    assert first.reach == "ok"
    (second,) = run_tasks([Task("acct", host="mgr", fn=host.fn)], Limits(), 30, pacer=pacer)
    # refused at once (1 per 60 s), retried after 65 s: accepted
    assert second.reach == "ok" and [a.reach for a in second.throttles] == [raw]


def test_retries_used_up_is_throttled_not_refused_and_never_a_root_fallback():
    clock = FastClock()
    pacer = Pacer(Pacing(rate=0, window=60.0, backoff=10.0, retries=2), clock=clock)
    host = LimitedHost(clock, count=1, window=1000.0)  # one connection per 1000 s: every retry is refused
    (probe,) = run_tasks([Task("probe", host="mgr", fn=host.fn)], Limits(), 30, pacer=pacer)
    (acct,) = run_tasks([Task("acct", host="mgr", fn=host.fn)], Limits(), 30, pacer=pacer)
    assert probe.reach == "ok"
    assert acct.reach == THROTTLED and acct.throttled and acct.raw_reach == "refused"
    assert len(acct.throttles) == 2 and acct.throttle_count == 3 and len(host.attempts) == 4
    assert not may_fall_back(acct.reach)  # only auth_denied moves to the next access mode


def test_a_host_that_refuses_from_its_first_connection_is_refused_without_waiting():
    """Real clock and the default 65 s backoff: a retry would be visible as a 65 s wait."""
    pacer = Pacer(Pacing())
    calls = collections.Counter()

    def down(task, _timeout, _cancel):
        calls[task.key] += 1
        time.sleep(0.05)
        return 255, "", DIRECT_REFUSED % task.host

    started = time.monotonic()
    results = run_tasks([Task("t%d" % i, host="mu2e-down-01", fn=down) for i in range(3)], Limits(per_host=2), 30,
                        pacer=pacer)
    assert time.monotonic() - started < 10
    assert [r.reach for r in results] == ["refused"] * 3 and all(not r.throttles for r in results)
    assert set(calls.values()) == {1} and not pacer.accepted("mu2e-down-01")


def test_concurrent_first_attempts_wait_for_each_other():
    """No accepted connection yet, but another session to the host started within the window is still running:
    the refusal waits for it. It succeeds, so the refusal was the rate limit (throttled, retried)."""
    clock = FastClock()
    pacer = Pacer(Pacing(rate=0, backoff=65.0, retries=2), clock=clock)
    slow_started = threading.Event()

    def slow_ok(task, _timeout, _cancel):
        slow_started.set()
        time.sleep(0.3)
        return 0, "", ""

    state = {"refused": False}

    def refused_once(task, _timeout, _cancel):
        slow_started.wait(5)
        if not state["refused"]:
            state["refused"] = True
            return 255, "", CHANNEL_REFUSED
        return 0, "", ""

    results = run_tasks([Task("a", host="mgr", fn=slow_ok), Task("b", host="mgr", fn=refused_once)],
                        Limits(per_host=2), 30, pacer=pacer)
    assert [r.reach for r in results] == ["ok", "ok"]
    assert [a.reach for a in results[1].throttles] == ["refused"]


def test_other_failures_are_never_throttled():
    clock = FastClock()
    pacer = Pacer(Pacing(rate=0, backoff=65.0, retries=2), clock=clock)
    pacer.accept("mgr")
    tasks = [Task("denied", host="mgr", fn=lambda t, to, c: (255, "", DENIED % t.host)),
             Task("timeout", host="mgr", fn=lambda t, to, c: (255, "", "ssh: connect to host mgr port 22: "
                                                                       "Connection timed out\n")),
             Task("dns", host="mgr", fn=lambda t, to, c: (255, "", "ssh: Could not resolve hostname mgr: Name or "
                                                                   "service not known\n")),
             Task("payload", host="mgr", fn=lambda t, to, c: (3, "", ""))]
    results = run_tasks(tasks, Limits(per_host=4), 30, pacer=pacer)
    assert [r.reach for r in results] == ["auth_denied", "timeout", "dns", "ok"]
    assert all(not r.throttles for r in results) and pacer.throttles == 0


def test_local_tasks_are_not_paced():
    clock = FastClock(factor=1.0)  # real time: a paced task would wait 60 s
    pacer = Pacer(Pacing(rate=1, window=60.0), clock=clock)
    started = time.monotonic()
    results = run_tasks([Task("l%d" % i, fn=lambda t, to, c: (0, "", "")) for i in range(5)], Limits(), 30,
                        pacer=pacer)
    assert [r.reach for r in results] == ["ok"] * 5 and time.monotonic() - started < 5


def test_cancel_during_a_backoff_keeps_the_throttled_attempts():
    pacer = Pacer(Pacing(rate=0, backoff=600.0, retries=2))  # real clock: the backoff never ends in this test
    pacer.accept("mgr")
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    try:
        (result,) = run_tasks([Task("t", host="mgr", fn=lambda t, to, c: (255, "", CHANNEL_REFUSED))], Limits(), 30,
                              pacer=pacer, cancel=cancel)
    finally:
        timer.cancel()
    assert result.cancelled and result.rc is None and [a.reach for a in result.throttles] == ["refused"]


def test_interrupted_carries_results_while_tasks_wait_for_the_window():
    clock = FastClock(factor=1.0)
    pacer = Pacer(Pacing(rate=1, window=600.0), clock=clock)
    calls = []

    def fn(task, _timeout, _cancel):
        calls.append(task.key)
        return 0, "", ""

    def interrupt(result):
        raise KeyboardInterrupt

    with pytest.raises(Interrupted) as info:
        run_tasks([Task("t%d" % i, host="mgr", fn=fn) for i in range(3)], Limits(), 30, pacer=pacer,
                  on_done=interrupt)
    assert calls == ["t0"]
    assert [r.cancelled for r in info.value.results] == [False, True, True]
