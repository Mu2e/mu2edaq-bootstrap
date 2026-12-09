"""Bounded parallel execution of fleet sessions: threads, bounded semaphores, timeouts and Ctrl-C cleanup.

:func:`run_tasks` runs :class:`Task` objects with four concurrency caps (:class:`Limits`):

- ``total``: sessions at once;
- ``per_jump``: sessions through one ProxyJump host (``Task.jump``), at most :data:`MAX_PER_JUMP` = 8, so the
  shared gateways stay inside sshd's default ``MaxStartups 10:30:100``;
- ``per_host``: sessions to one target host (``Task.host``);
- ``per_domain``: sessions in one home domain (``Task.domain``; 1 = one install per NFS home at a time).

A task whose ``jump``/``host``/``domain`` is ``None`` is not limited by that cap.

**Scheduling.** Only the calling thread schedules. Each cap is a :class:`threading.BoundedSemaphore` (one per
jump host, host and domain, created on first use). The scheduler takes a task's semaphores *without blocking*,
all or none, and starts a daemon worker thread only when it got all of them; otherwise the task stays queued and
later tasks may start. Semaphores are released when the scheduler collects the finished task. So no cap can be
exceeded, the scheduler can never deadlock on a partial acquisition, and a task blocked on one busy host does not
hold up tasks for other hosts. Queued tasks start in input order whenever their caps allow.

**Subprocess tasks** (``Task.argv``) run with ``stdin`` fed from ``Task.stdin``, stdout/stderr captured, in their
own session (``start_new_session``), so a terminal Ctrl-C does not reach them and the executor can signal the
whole process group (ssh and its ProxyJump child). On the per-task timeout the group receives SIGTERM, then
SIGKILL after :data:`KILL_GRACE` seconds, and the result has ``timed_out=True``. A ControlPersist master detaches
into its own session and stays up for the next session, as intended.

**Callable tasks** (``Task.fn``) are called as ``fn(task, timeout, cancel_event)`` and return
``(rc, stdout, stderr)``; they run in the worker thread and must honour the timeout and the event themselves (a
thread cannot be killed). Tests use them as instrumented fakes.

**Ctrl-C.** A ``KeyboardInterrupt`` in the scheduler sets the cancel event, sends SIGTERM and then SIGKILL to
every running process group, waits for the workers, marks unstarted tasks ``cancelled``, and raises
:class:`Interrupted` (a ``KeyboardInterrupt`` subclass) carrying the results so far. Setting the ``cancel``
event from outside does the same but returns the results instead of raising.

**Pacing of new connections** (contract 1.6). A target host may rate-limit *new* connections per source address
(live 2026-12-09: about 4 new ssh connections to mu2e-mgr-01 within seconds, through the shared gateway, and every
later connection from that gateway was refused for 50-60 s; the throttled source is the gateway, so a burst blocks
every user's new connections into the host). :class:`Pacing` (``connect_rate_per_host`` new connections per
``connect_rate_window_s``, defaults 3 per 60 s) is independent of the concurrency caps: a :class:`Pacer` keeps one
sliding window of connection *starts* per target host (``Task.host``), and the scheduler does not start a task
whose host has had ``rate`` starts within the last ``window`` seconds. Such a task stays queued, which holds back
only that host's queue; tasks for other hosts start as their caps allow. Every attempt counts, retries included.
One pacer serves every ``run_tasks`` call of a tool run (pass the same ``pacer``), so a discovery probe and the
account sessions that follow it share one window. The clock is injected (``Pacer(clock=...)``, monotonic by
default) so tests can run the windows fast.

**Throttle-aware classification.** With a pacer, a session to host H that ``classify`` calls ``refused`` or
``jump_down`` (a refusal on the jump-to-target leg, or, through a ControlMaster, a dead stdio forward) is
:data:`THROTTLED` when H has *accepted* a connection in this run (an earlier session to H reached its sshd:
``ok`` or ``auth_denied``). When H has no accepted connection yet but other sessions to H that started within the
window are still running, the decision waits for them (a refusal next to an accepted connection is the rate
limit; a host that refuses every connection is ``refused``). A throttled task goes back to the queue after
``throttle_backoff_s`` (default 65), at most ``throttle_retries`` times (default 2); its earlier attempts are
listed in ``TaskResult.throttles``. When the retries are used up, the result's ``throttled`` flag makes its
``reach`` :data:`THROTTLED` (the target counts as unreachable). A host that refuses from its first connection
is never retried. Throttling is not ``auth_denied``, so it never permits the root fallback.

**Across runs, jump hosts and connect timeouts** (contract 1.7). Seven sandbox runs within 75 s on 2026-12-09 each
paced only their own connections, and the window counted target hosts only, never the jump host a session
connects to first. Now:

- a :class:`Pacer` with a ``state`` (:class:`~mu2edaq_bootstrap.pacing_state.PacingState`) keeps its window in a
  file shared by every run of the operator's account: it starts with the other runs' recent starts, and each start
  is *claimed* under the file's lock (:meth:`Pacer.claim`), so back-to-back or concurrent runs together keep within
  ``rate`` per ``window`` per host;
- a session through a jump host J counts as a new connection to J as well, unless a live ControlMaster for
  (J, jump user) will carry it (``jump_live``, ``sshcmd.MasterProbe``); ``Task.jump_user`` names the hop's
  account. A direct session to J is one new connection to J (``-o ControlPath=none``, ``sshcmd``);
- the failed attempt is judged on the host that failed (:func:`throttle_candidate`): the jump host when the hop's
  own ssh says it could not connect to J (``ssh: connect to host J port N: ...``), else the target. Besides a
  refusal, a *connect timeout* (ssh's own ``Connection timed out``, ``... port N timed out`` or a jump's
  ``channel N: open failed: ... timed out``; never the executor's own timeout) is ``throttled`` when that host
  accepted a connection within ``window`` seconds before the attempt started, in this run or, through the state,
  in another one: a per-source limit that drops instead of refusing. A refusal still needs only one accepted
  connection in this run (1.6), or one within the window in another run;
- a session with ssh's exit status 255 and an empty stderr (OpenSSH's silent ControlMaster client, 1.7) is judged
  as before (``error``).

Not supported on Windows (process groups); the fleet tools run on Linux and macOS.
"""

from __future__ import annotations

import bisect
import collections
import math
import os
import queue
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Set, Tuple

from .classify import HOP_PROVEN, classify

__all__ = [
    "ACCEPTED",
    "Interrupted",
    "KILL_GRACE",
    "Limits",
    "MAX_PER_JUMP",
    "Pacer",
    "Pacing",
    "RC_EXEC_FAILED",
    "THROTTLED",
    "THROTTLE_CANDIDATES",
    "Task",
    "TaskResult",
    "ThrottledAttempt",
    "run_tasks",
    "throttle_candidate",
]

#: Hard ceiling for ``Limits.per_jump`` (DESIGN C.1: ``--per-jump`` is refused above 8).
MAX_PER_JUMP = 8
#: Seconds between SIGTERM and SIGKILL when a task is stopped.
KILL_GRACE = 2.0
#: ``rc`` reported when a task could not be started or its callable raised (classified as ``error``).
RC_EXEC_FAILED = 255

#: Reach of a session refused by a target host's new-connection rate limit (see the module documentation). Not a
#: value ``classify.classify`` returns: only the scheduler, which knows the run's history, assigns it.
THROTTLED = "throttled"
#: ``classify`` outcomes that may be the rate limit: a refused connection, or a dead jump-to-target forward.
THROTTLE_CANDIDATES = frozenset({"refused", "jump_down"})
#: ``classify`` outcomes that prove the target's sshd accepted a connection.
ACCEPTED = frozenset({"ok", "auth_denied"})
#: Kinds of throttle candidates (:func:`throttle_candidate`).
REFUSAL, CONNECT_TIMEOUT = "refusal", "timeout"
_HOP_CONNECT = re.compile(r"^ssh: connect to host (?P<host>\S+) port \d+: (?P<why>.*)$", re.I)
_HOP_TIMEOUT = re.compile(r"^connection to (?P<host>\S+) port \d+ timed out", re.I)

TaskFn = Callable[["Task", float, threading.Event], Tuple[int, str, str]]


@dataclass
class Limits:
    """Concurrency caps; validated on construction (``ValueError``)."""

    total: int = 12
    per_jump: int = 4
    per_host: int = 2
    per_domain: int = 1

    def __post_init__(self) -> None:
        for name in ("total", "per_jump", "per_host", "per_domain"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Limits.%s must be a positive integer, got %r" % (name, value))
        if self.per_jump > MAX_PER_JUMP:
            raise ValueError("Limits.per_jump must be at most %d, got %d" % (MAX_PER_JUMP, self.per_jump))

    @classmethod
    def from_settings(cls, settings: Any) -> "Limits":
        """Build from ``settings.parallel``, ``per_jump``, ``per_host``, ``per_domain`` (defaults 12/4/2/1)."""
        return cls(
            total=int(getattr(settings, "parallel", 12)),
            per_jump=int(getattr(settings, "per_jump", 4)),
            per_host=int(getattr(settings, "per_host", 2)),
            per_domain=int(getattr(settings, "per_domain", 1)),
        )


@dataclass
class Pacing:
    """New-connection pacing and throttle retries; validated on construction (``ValueError``).

    :ivar rate: new connections per target host within ``window`` seconds (``connect_rate_per_host``); 0 turns
        pacing off (throttle classification and retries still apply).
    :ivar window: length of the sliding window in seconds (``connect_rate_window_s``).
    :ivar backoff: seconds a throttled task waits before it is queued again (``throttle_backoff_s``).
    :ivar retries: how often one task is queued again after a throttle (``throttle_retries``).
    """

    rate: int = 3
    window: float = 60.0
    backoff: float = 65.0
    retries: int = 2

    def __post_init__(self) -> None:
        for name in ("rate", "retries"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("Pacing.%s must be an integer >= 0, got %r" % (name, value))
        for name, low_ok in (("window", False), ("backoff", True)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or \
                    value < 0 or (value == 0 and not low_ok):
                raise ValueError("Pacing.%s must be a number of seconds %s 0, got %r"
                                 % (name, ">=" if low_ok else ">", value))
        self.window = float(self.window)
        self.backoff = float(self.backoff)

    @classmethod
    def from_settings(cls, settings: Any) -> "Pacing":
        """Build from ``connect_rate_per_host``, ``connect_rate_window_s``, ``throttle_backoff_s`` and
        ``throttle_retries`` (defaults 3, 60, 65, 2, as in ``settings.FLEET_DEFAULTS``)."""

        def get(name: str, default: Any) -> Any:
            value = getattr(settings, name, None)
            return default if value is None else value

        rate, retries = get("connect_rate_per_host", 3), get("throttle_retries", 2)
        window, backoff = get("connect_rate_window_s", 60.0), get("throttle_backoff_s", 65.0)
        try:
            rate, retries = int(rate), int(retries)
            window, backoff = float(window), float(backoff)
        except (TypeError, ValueError):
            raise ValueError("pacing settings must be numbers: connect_rate_per_host=%r connect_rate_window_s=%r "
                             "throttle_backoff_s=%r throttle_retries=%r" % (rate, window, backoff, retries)) from None
        return cls(rate=rate, window=window, backoff=backoff, retries=retries)

    def describe(self) -> str:
        """One line for progress messages: ``3 new connections per 60 s``."""
        if not self.rate:
            return "no pacing"
        return "%d new connection%s per %s s" % (self.rate, "" if self.rate == 1 else "s", _num(self.window))


class Pacer(object):
    """Per-run state of :class:`Pacing`: one sliding window of connection starts per host (targets and, since
    1.7, jump hosts), and the hosts that accepted a connection (the evidence for :data:`THROTTLED`).

    Create one per tool run and pass it to every :func:`run_tasks` call. It is used from the scheduling thread
    only. ``clock`` returns seconds (monotonic); tests inject a fast clock.

    :param state: the persisted window shared with other runs (:class:`~mu2edaq_bootstrap.pacing_state.
        PacingState`); ``None``: this run's window only (1.6).
    :param wall: epoch seconds, for the state (tests inject one with ``clock``).
    :param jump_live: ``(jump host, jump user) -> bool``: a live ControlMaster will carry a session through that
        hop, so it opens no new connection to the jump host (``sshcmd.MasterProbe.alive``). ``None``: every
        jumped session counts as a new connection to its jump host.
    :param owner: the id this pacer's starts carry in the state (default: pid and random hex).
    """

    def __init__(self, pacing: Optional[Pacing] = None, clock: Callable[[], float] = time.monotonic, *,
                 state: Any = None, wall: Callable[[], float] = time.time,
                 jump_live: Optional[Callable[[str, Optional[str]], bool]] = None,
                 owner: Optional[str] = None) -> None:
        self.pacing = pacing if pacing is not None else Pacing()
        self.clock = clock
        self.wall = wall
        self.state = state if state is not None and getattr(state, "enabled", False) else None
        self.jump_live = jump_live
        self.owner = owner or "%d-%s" % (os.getpid(), os.urandom(3).hex())
        self._window: Dict[str, Deque[float]] = {}
        self._history: Dict[str, List[float]] = {}
        self._accepted: Set[str] = set()
        self._accepted_at: Dict[str, float] = {}
        #: Number of tasks the window held back (counted once per task and hold), and throttled attempts seen.
        self.holds = 0
        self.throttles = 0
        #: New connections counted on jump hosts (sessions without a live master on their hop).
        self.jump_starts = 0
        #: The host whose window held the last task back (``ready_for``).
        self.blocker: Optional[str] = None
        if self.state is not None:
            self._seed()

    # -- the window ---------------------------------------------------------------------------------------------
    def _to_clock(self, wall_time: float) -> float:
        return self.clock() - (self.wall() - wall_time)

    def _seed(self) -> None:
        """Start from the other runs' starts within the window (the state's file)."""
        assert self.state is not None
        horizon = self.wall() - self.pacing.window
        for host, entry in self.state.load().items():
            times = sorted(self._to_clock(t) for t, _owner in entry.get("starts", []) if t > horizon)
            if times:
                self._window[host] = collections.deque(times)
        if not self.state.enabled:
            self.state = None

    def ready_at(self, host: str, now: float) -> float:
        """The earliest time at which a new connection to ``host`` keeps within the rate (``<= now``: now)."""
        rate = self.pacing.rate
        if not rate:
            return now
        starts = self._window.get(host)
        if not starts:
            return now
        horizon = now - self.pacing.window
        while starts and starts[0] <= horizon:
            starts.popleft()
        if len(starts) < rate:
            return now
        return starts[len(starts) - rate] + self.pacing.window

    def counted(self, task: "Task") -> List[str]:
        """The hosts a new session of ``task`` opens a connection to: its host, and its jump host unless the jump
        is the host itself or a live master carries the hop (``jump_live``)."""
        hosts = [task.host] if task.host else []
        jump = task.jump
        if jump and jump != task.host and task.host:
            live = False
            if self.jump_live is not None:
                try:
                    live = bool(self.jump_live(jump, task.jump_user))
                except Exception:  # a probe must never stop the run; no answer counts the connection
                    live = False
            if not live:
                hosts.append(jump)
        return hosts

    def ready_for(self, task: "Task", now: float) -> float:
        """:meth:`ready_at` over every host :meth:`counted` gives for ``task`` (sets :attr:`blocker`)."""
        ready, self.blocker = now, None
        for host in self.counted(task):
            at = self.ready_at(host, now)
            if at > ready:
                ready, self.blocker = at, host
        return ready

    def claim(self, task: "Task", now: float) -> Optional[float]:
        """Record a new connection of ``task`` at ``now`` to every host it counts against, if each window has room;
        with a state, under the state's lock, so other runs' starts count too. Returns ``None`` when recorded, else
        the time at which to try again."""
        hosts = self.counted(task)
        if not hosts:
            return None
        if self.state is not None:
            claimed, ready_wall, views = self.state.claim(hosts, self.wall(), self.pacing.rate, self.pacing.window,
                                                          self.owner)
            if self.state.enabled:
                for host, times in views.items():
                    self._window[host] = collections.deque(sorted(self._to_clock(t) for t in times))
                if not claimed:
                    rate = self.pacing.rate
                    self.blocker = next((h for h in hosts if rate and len(views.get(h, ())) >= rate), hosts[0])
                    return now + max(0.0, ready_wall - self.wall())
                for host in hosts:
                    self._history.setdefault(host, []).append(now)
                self.jump_starts += 1 if len(hosts) > 1 else 0
                return None
            self.state = None  # the file failed: this run's own window from here on
        ready = now
        for host in hosts:
            ready = max(ready, self.ready_at(host, now))
        if ready > now:
            return ready
        for host in hosts:
            self._window.setdefault(host, collections.deque()).append(now)
            self._history.setdefault(host, []).append(now)
        self.jump_starts += 1 if len(hosts) > 1 else 0
        return None

    def note_start(self, host: str, now: float) -> None:
        """Record a new connection to ``host`` at ``now`` (no rate check; also in the state)."""
        self._window.setdefault(host, collections.deque()).append(now)
        self._history.setdefault(host, []).append(now)
        if self.state is not None:
            self.state.record(host, self.wall() - (self.clock() - now), self.owner)

    def starts(self, host: str) -> List[float]:
        """Every recorded start for ``host`` in this run, in order (for tests and diagnostics)."""
        return list(self._history.get(host, ()))

    # -- acceptance ---------------------------------------------------------------------------------------------
    def accept(self, host: str) -> None:
        """``host`` accepted a connection (its sshd answered)."""
        now = self.clock()
        self._accepted.add(host)
        self._accepted_at[host] = now
        if self.state is not None:
            self.state.accept(host, self.wall())

    def accepted(self, host: str) -> bool:
        """True when ``host`` accepted a connection in this run."""
        return host in self._accepted

    def accepted_within(self, host: str, since: float) -> bool:
        """True when ``host`` accepted a connection at clock time ``since`` or later: in this run, or in another
        run of the state."""
        if self._accepted_at.get(host, -math.inf) >= since:
            return True
        if self.state is not None:
            when = self.state.accepted_at(host)
            if when is not None and self._to_clock(when) >= since:
                return True
        return False

    def evidence(self, host: str, kind: str, started: float) -> bool:
        """Whether a failed attempt of ``kind`` (``refusal`` or ``timeout``, :func:`throttle_candidate`) on
        ``host`` that started at ``started`` is the host's rate limit: the host accepted a connection within the
        window before the attempt (any run), or, for a refusal, at any time earlier in this run (1.6)."""
        if kind == REFUSAL and self.accepted(host):
            return True
        return self.accepted_within(host, started - self.pacing.window)


@dataclass
class Task:
    """One unit of work.

    :ivar key: identifier for logs and journals (for example ``status:mu2eshift@mu2e-trk-01.fnal.gov``).
    :ivar argv: command to run (``sshcmd.ssh_argv``); ignored when ``fn`` is set.
    :ivar stdin: bytes written to the command's stdin, then EOF (the payload).
    :ivar host: target host (``per_host`` cap).
    :ivar jump: jump host (``per_jump`` cap).
    :ivar domain: home domain (``per_domain`` cap).
    :ivar domains: further home domains of a session shared by several accounts (each one counts against
        ``per_domain``).
    :ivar timeout: seconds for this task; ``None`` uses ``run_tasks``' timeout.
    :ivar fn: callable run instead of ``argv``: ``fn(task, timeout, cancel_event) -> (rc, stdout, stderr)``.
    :ivar meta: free-form caller data, carried through to the result.
    :ivar jump_user: the account of the ProxyJump hop (1.7: the pacer asks whether a live master carries it).
    """

    key: str
    argv: Sequence[str] = ()
    stdin: bytes = b""
    host: Optional[str] = None
    jump: Optional[str] = None
    domain: Optional[str] = None
    timeout: Optional[float] = None
    fn: Optional[TaskFn] = None
    meta: Dict[str, Any] = field(default_factory=dict)
    domains: Tuple[str, ...] = ()
    jump_user: Optional[str] = None


@dataclass
class TaskResult:
    """Outcome of one task.

    :ivar rc: exit status (negative: killed by that signal); ``None`` if the task never ran.
    :ivar stdout: captured stdout (UTF-8, undecodable bytes replaced).
    :ivar stderr: captured stderr.
    :ivar timed_out: the executor stopped it at its timeout.
    :ivar cancelled: Ctrl-C or the cancel event stopped it, or it never started.
    :ivar started: wall-clock start (epoch seconds), ``None`` if it never ran.
    :ivar elapsed: seconds from start to finish.
    :ivar error: why the executor could not run it (spawn failure, exception), else ``None``.
    :ivar throttles: earlier attempts of this task that the target's rate limit refused (each was retried).
    :ivar throttled: this (last) attempt was throttled as well and no retry was left: ``reach`` is
        :data:`THROTTLED`.
    :ivar throttle_on: the host whose rate limit the last throttled attempt met (the target or its jump host).
    """

    task: Task
    rc: Optional[int]
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False
    started: Optional[float] = None
    elapsed: float = 0.0
    error: Optional[str] = None
    throttles: List["ThrottledAttempt"] = field(default_factory=list)
    throttled: bool = False
    throttle_on: Optional[str] = None

    @property
    def key(self) -> str:
        """The task's key."""
        return self.task.key

    @property
    def raw_reach(self) -> str:
        """``classify.classify`` of this attempt alone; ``error`` for cancelled or never-run tasks."""
        if self.cancelled or self.rc is None:
            return "error"
        return classify(self.rc, self.stderr, self.timed_out)

    @property
    def reach(self) -> str:
        """:data:`THROTTLED` when the retries were used up, else :attr:`raw_reach`."""
        if self.throttled and not self.cancelled:
            return THROTTLED
        return self.raw_reach

    @property
    def throttle_count(self) -> int:
        """Attempts the rate limit refused: the retried ones, plus this one when ``throttled``."""
        return len(self.throttles) + (1 if self.throttled else 0)


@dataclass
class ThrottledAttempt:
    """An attempt a host's rate limit refused or dropped: ``classify``'s view of it (``refused`` / ``jump_down`` /
    ``timeout``), ssh's exit status, seconds, its last stderr line, the backoff before the next attempt, and
    (1.7) the host whose limit it met (the target, or the jump host)."""

    reach: str
    rc: Optional[int]
    elapsed: float
    stderr: str
    backoff: float
    host: Optional[str] = None

    def to_json(self) -> Dict[str, Any]:
        data = {"reach": self.reach, "rc": self.rc, "secs": round(self.elapsed, 3), "stderr": self.stderr,
                "backoff": self.backoff}
        if self.host:
            data["host"] = self.host
        return data


def throttle_candidate(task: Task, result: TaskResult) -> Optional[Tuple[str, str]]:
    """``(kind, host)`` when a failed attempt may be a host's new-connection rate limit, else ``None``.

    ``kind`` is :data:`REFUSAL` (``classify`` says ``refused`` or ``jump_down``) or :data:`CONNECT_TIMEOUT` (ssh's
    own connect or banner timeout; a session the executor stopped at its timeout is never a candidate, nor one
    that ssh did not end with 255). ``host`` is the one that failed: the jump host when the hop's own ssh reports
    ``ssh: connect to host <jump> port N: ...`` (or ``Connection to <jump> port N timed out``), else the target."""
    if result.cancelled or result.timed_out or result.rc != 255 or not task.host:
        return None
    jump = task.jump if task.jump and task.jump != task.host else None
    if jump:
        name = jump.lower()
        for raw in (result.stderr or "").splitlines():
            line = raw.strip()
            match = _HOP_CONNECT.match(line)
            if match and match.group("host").lower() == name:
                why = match.group("why").lower()
                if "refused" in why:
                    return REFUSAL, jump
                if "timed out" in why:
                    return CONNECT_TIMEOUT, jump
                return None
            match = _HOP_TIMEOUT.match(line)
            if match and match.group("host").lower() == name:
                return CONNECT_TIMEOUT, jump
    reach = result.raw_reach
    if reach in THROTTLE_CANDIDATES:
        return REFUSAL, task.host
    if reach == "timeout":
        return CONNECT_TIMEOUT, task.host
    return None


class Interrupted(KeyboardInterrupt):
    """Ctrl-C during :func:`run_tasks`. ``results`` holds every task's result (unfinished ones ``cancelled``)."""

    def __init__(self, results: List[TaskResult]) -> None:
        super().__init__("interrupted")
        self.results = results


def run_tasks(
    tasks: Sequence[Task],
    limits: Limits,
    timeout: float,
    *,
    on_start: Optional[Callable[[Task], None]] = None,
    on_done: Optional[Callable[[TaskResult], None]] = None,
    cancel: Optional[threading.Event] = None,
    pacer: Optional[Pacer] = None,
    on_hold: Optional[Callable[[Task, float], None]] = None,
    on_throttle: Optional[Callable[[TaskResult, int, float], None]] = None,
) -> List[TaskResult]:
    """Run ``tasks`` within ``limits``; return their results in input order.

    :param timeout: default per-task timeout in seconds (``Task.timeout`` overrides it).
    :param on_start: called in the calling thread just before a task (or a retry of it) starts.
    :param on_done: called in the calling thread when a task's final result is collected.
    :param cancel: event that stops the run when set (results are returned, unstarted tasks ``cancelled``).
    :param pacer: the run's :class:`Pacer` (per-host pacing of new connections, throttle classification and
        retries; module documentation). ``None``: neither.
    :param on_hold: called in the calling thread when the pacer first holds a task back: ``(task, seconds)``.
    :param on_throttle: called in the calling thread when an attempt is throttled and the task is queued again:
        ``(result, retry number, backoff seconds)``.
    :raises Interrupted: on Ctrl-C, after every child process has been stopped.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout must be a positive number of seconds")
    items = list(tasks)
    stop = cancel if cancel is not None else threading.Event()
    sched = _Scheduler(limits)
    procs = _ProcessTable()
    done: "queue.Queue[Tuple[int, TaskResult]]" = queue.Queue()
    results: List[Optional[TaskResult]] = [None] * len(items)
    running: Dict[int, Tuple[threading.Thread, List[threading.BoundedSemaphore]]] = {}
    pending = list(range(len(items)))
    clock = pacer.clock if pacer is not None else time.monotonic
    started_at: Dict[int, float] = {}  # clock time of each task's latest attempt
    delayed: Dict[int, float] = {}  # throttled tasks: index -> clock time at which they are queued again
    parked: Dict[str, List[Tuple[int, TaskResult, str]]] = {}  # host -> candidates waiting for its other sessions
    throttles: Dict[int, List[ThrottledAttempt]] = {}
    held_back: Set[int] = set()

    def finish(index: int, result: TaskResult, notify: bool) -> None:
        result.throttles = list(throttles.get(index, ()))
        results[index] = result
        if notify and on_done is not None:
            on_done(result)

    def release(index: int) -> None:
        _thread, held = running.pop(index)
        sched.release(held)

    def collect(index: int, result: TaskResult, notify: bool) -> None:
        release(index)
        finish(index, result, notify)

    def busy(name: str, since: float, exclude: int) -> bool:
        """Another session to ``name`` (or through it, as its jump host) that started at ``since`` or later is
        still running."""
        return any((items[i].host == name or items[i].jump == name) and started_at.get(i, since) >= since
                   for i in running if i != exclude)

    def throttle(index: int, result: TaskResult, name: str) -> None:
        assert pacer is not None
        pacer.throttles += 1
        result.throttle_on = name
        attempts = throttles.setdefault(index, [])
        if len(attempts) < pacer.pacing.retries:
            backoff = pacer.pacing.backoff
            attempts.append(ThrottledAttempt(result.raw_reach, result.rc, result.elapsed, _last_line(result.stderr),
                                             backoff, name))
            delayed[index] = clock() + backoff
            if on_throttle is not None:
                on_throttle(result, len(attempts), backoff)
            return
        result.throttled = True
        finish(index, result, True)

    def settle(name: str) -> None:
        """Decide the parked candidates of ``name``: throttled once it has the evidence (``Pacer.evidence``),
        final once no session to or through it that could still prove acceptance is running."""
        assert pacer is not None
        waiting = parked.pop(name, [])
        keep = []
        for index, result, kind in waiting:
            if pacer.evidence(name, kind, started_at[index]):
                throttle(index, result, name)
            elif busy(name, started_at[index] - pacer.pacing.window, index):
                keep.append((index, result, kind))
            else:
                finish(index, result, True)
        if keep:
            parked[name] = keep

    def absorb(index: int, result: TaskResult) -> None:
        release(index)
        task = items[index]
        host = task.host
        if pacer is None or not host or result.cancelled or stop.is_set():
            finish(index, result, True)
            return
        raw = result.raw_reach
        if raw in ACCEPTED:
            pacer.accept(host)
        if task.jump and task.jump != host and raw in HOP_PROVEN:
            pacer.accept(task.jump)  # the hop reached the target: the jump host accepted a connection
        candidate = throttle_candidate(task, result)
        if candidate is not None:
            kind, name = candidate
            if pacer.evidence(name, kind, started_at[index]):
                throttle(index, result, name)
            elif busy(name, started_at[index] - pacer.pacing.window, index):
                parked.setdefault(name, []).append((index, result, kind))
            else:
                finish(index, result, True)
        else:
            finish(index, result, True)
        settle(host)
        if task.jump and task.jump != host:
            settle(task.jump)

    def hold(index: int, task: Task, ready: float, now: float) -> None:
        if index not in held_back:
            assert pacer is not None
            held_back.add(index)
            pacer.holds += 1
            if on_hold is not None:
                on_hold(task, ready - now)

    try:
        while (pending or running or delayed or parked) and not stop.is_set():
            now = clock()
            due = sorted(i for i, when in delayed.items() if when <= now)
            for index in due:
                del delayed[index]
                bisect.insort(pending, index)
            next_due = min(delayed.values()) if delayed else None
            waiting: List[int] = []
            for index in pending:
                task = items[index]
                if stop.is_set():
                    waiting.append(index)
                    continue
                if pacer is not None and task.host:
                    ready = pacer.ready_for(task, now)
                    if ready > now:
                        hold(index, task, ready, now)
                        waiting.append(index)
                        next_due = ready if next_due is None else min(next_due, ready)
                        continue
                held = sched.try_acquire(task)
                if held is None:
                    waiting.append(index)
                    continue
                start = clock()
                if pacer is not None and task.host:
                    ready = pacer.claim(task, start)  # under the state's lock: another run may have taken the room
                    if ready is not None:
                        sched.release(held)
                        hold(index, task, ready, start)
                        waiting.append(index)
                        next_due = ready if next_due is None else min(next_due, ready)
                        continue
                if on_start is not None:
                    try:
                        on_start(task)
                    except BaseException:
                        sched.release(held)
                        raise
                held_back.discard(index)
                started_at[index] = start
                limit = task.timeout if task.timeout is not None else timeout
                worker = threading.Thread(
                    target=_worker,
                    args=(index, task, float(limit), stop, procs, done),
                    name="mu2edaq-task-%d" % index,
                    daemon=True,
                )
                worker.start()
                running[index] = (worker, held)
            pending = waiting
            wait = _POLL
            if next_due is not None:
                wait = max(_POLL_MIN, min(_POLL, next_due - clock()))
            try:
                index, result = done.get(timeout=wait)
            except queue.Empty:
                continue
            absorb(index, result)
            while True:
                try:
                    index, result = done.get_nowait()
                except queue.Empty:
                    break
                absorb(index, result)
    except BaseException as exc:
        stop.set()
        _stop_queues(pending, delayed, parked, finish)
        _shutdown(items, pending, running, results, procs, done, collect)
        _attach_throttles(results, throttles)
        if isinstance(exc, KeyboardInterrupt) and not isinstance(exc, Interrupted):
            raise Interrupted(_complete(items, results)) from None
        raise
    if pending or running or delayed or parked:
        _stop_queues(pending, delayed, parked, finish)
        _shutdown(items, pending, running, results, procs, done, collect)
        _attach_throttles(results, throttles)
    return _complete(items, results)


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
#: Longest wait of the scheduler for a finished task before it looks at its queues again (seconds).
_POLL = 0.25
_POLL_MIN = 0.005


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _stop_queues(pending: List[int], delayed: Dict[int, float],
                 parked: Dict[str, List[Tuple[int, TaskResult, str]]],
                 finish: Callable[[int, TaskResult, bool], None]) -> None:
    """On a stop: throttled tasks waiting for their backoff join the unstarted ones (they end ``cancelled``), and
    parked candidates keep the result they have."""
    for index in delayed:
        bisect.insort(pending, index)
    delayed.clear()
    for entries in parked.values():
        for index, result, _kind in entries:
            finish(index, result, False)
    parked.clear()


def _attach_throttles(results: List[Optional[TaskResult]], throttles: Dict[int, List["ThrottledAttempt"]]) -> None:
    for index, attempts in throttles.items():
        result = results[index]
        if result is not None and not result.throttles:
            result.throttles = list(attempts)


class _Scheduler:
    """Bounded semaphores for the four caps; used only from the scheduling thread."""

    def __init__(self, limits: Limits) -> None:
        self.limits = limits
        self.total = threading.BoundedSemaphore(limits.total)
        self.keyed: Dict[Tuple[str, str], threading.BoundedSemaphore] = {}

    def _sem(self, kind: str, key: str, cap: int) -> threading.BoundedSemaphore:
        sem = self.keyed.get((kind, key))
        if sem is None:
            sem = self.keyed[(kind, key)] = threading.BoundedSemaphore(cap)
        return sem

    def try_acquire(self, task: Task) -> Optional[List[threading.BoundedSemaphore]]:
        wanted = [self.total]
        if task.jump:
            wanted.append(self._sem("jump", task.jump, self.limits.per_jump))
        if task.host:
            wanted.append(self._sem("host", task.host, self.limits.per_host))
        for domain in sorted({d for d in (task.domain,) + tuple(task.domains) if d}):
            wanted.append(self._sem("domain", domain, self.limits.per_domain))
        held: List[threading.BoundedSemaphore] = []
        for sem in wanted:
            if not sem.acquire(blocking=False):
                self.release(held)
                return None
            held.append(sem)
        return held

    @staticmethod
    def release(held: List[threading.BoundedSemaphore]) -> None:
        for sem in reversed(held):
            sem.release()


class _ProcessTable:
    """Running child processes by task index, so the scheduler can stop them on Ctrl-C."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: Dict[int, subprocess.Popen] = {}

    def add(self, index: int, proc: subprocess.Popen) -> None:
        with self._lock:
            self._procs[index] = proc

    def remove(self, index: int) -> None:
        with self._lock:
            self._procs.pop(index, None)

    def stop_all(self, grace: float) -> None:
        with self._lock:
            procs = list(self._procs.values())
        for proc in procs:
            _signal_group(proc, signal.SIGTERM)
        deadline = time.monotonic() + grace
        while time.monotonic() < deadline and any(proc.poll() is None for proc in procs):
            time.sleep(0.05)
        for proc in procs:
            _signal_group(proc, signal.SIGKILL)


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _stop_group(proc: subprocess.Popen, grace: float) -> None:
    _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    _signal_group(proc, signal.SIGKILL)


def _decode(data: Optional[bytes]) -> str:
    return data.decode("utf-8", "replace") if data else ""


def _worker(index: int, task: Task, timeout: float, stop: threading.Event, procs: _ProcessTable, done) -> None:
    started = time.time()
    t0 = time.monotonic()
    try:
        if task.fn is not None:
            rc, out, err = task.fn(task, timeout, stop)
            result = TaskResult(task, rc, out, err, started=started, cancelled=stop.is_set())
        else:
            result = _run_process(index, task, timeout, stop, procs, started)
    except BaseException as exc:  # a worker must always report back
        result = TaskResult(
            task,
            RC_EXEC_FAILED,
            "",
            "mu2edaq executor: %s: %s" % (type(exc).__name__, exc),
            started=started,
            error=repr(exc),
        )
    result.elapsed = time.monotonic() - t0
    done.put((index, result))


def _run_process(index, task, timeout, stop, procs, started) -> TaskResult:
    argv = [str(arg) for arg in task.argv]
    if not argv:
        return TaskResult(task, RC_EXEC_FAILED, "", "mu2edaq executor: empty command", started=started,
                          error="empty command")
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        message = "mu2edaq executor: cannot run %s: %s" % (argv[0], exc.strerror or exc)
        return TaskResult(task, RC_EXEC_FAILED, "", message, started=started, error=message)
    procs.add(index, proc)
    timed_out = False
    try:
        try:
            out, err = proc.communicate(input=task.stdin or None, timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _stop_group(proc, KILL_GRACE)
            try:
                out, err = proc.communicate(timeout=KILL_GRACE + 3)
            except subprocess.TimeoutExpired:  # a detached descendant kept the pipes open
                _signal_group(proc, signal.SIGKILL)
                out, err = b"", b""
    finally:
        procs.remove(index)
    cancelled = stop.is_set() and not timed_out and proc.returncode is not None and proc.returncode < 0
    return TaskResult(
        task,
        proc.returncode,
        _decode(out),
        _decode(err),
        timed_out=timed_out,
        cancelled=cancelled,
        started=started,
    )


def _complete(items: List[Task], results: List[Optional[TaskResult]]) -> List[TaskResult]:
    """One result per task, in input order; a task without one never ran (``cancelled``)."""
    return [r if r is not None else TaskResult(items[i], None, cancelled=True) for i, r in enumerate(results)]


def _shutdown(items, pending, running, results, procs, done, collect) -> None:
    """Stop every running process group, collect what finished, and mark the rest cancelled."""
    procs.stop_all(KILL_GRACE)
    deadline = time.monotonic() + KILL_GRACE + 5
    for index, (worker, _held) in list(running.items()):
        worker.join(max(0.0, deadline - time.monotonic()))
    while True:
        try:
            index, result = done.get_nowait()
        except queue.Empty:
            break
        if index in running:
            collect(index, result, False)
    for index in list(running):
        collect(
            index,
            TaskResult(items[index], None, cancelled=True, error="did not stop within the grace period"),
            False,
        )
    for index in pending:
        if results[index] is None:
            results[index] = TaskResult(items[index], None, cancelled=True)
    del pending[:]
