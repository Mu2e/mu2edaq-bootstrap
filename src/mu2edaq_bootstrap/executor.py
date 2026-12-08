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

Not supported on Windows (process groups); the fleet tools run on Linux and macOS.
"""

from __future__ import annotations

import os
import queue
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .classify import classify

__all__ = [
    "Interrupted",
    "KILL_GRACE",
    "Limits",
    "MAX_PER_JUMP",
    "RC_EXEC_FAILED",
    "Task",
    "TaskResult",
    "run_tasks",
]

#: Hard ceiling for ``Limits.per_jump`` (DESIGN C.1: ``--per-jump`` is refused above 8).
MAX_PER_JUMP = 8
#: Seconds between SIGTERM and SIGKILL when a task is stopped.
KILL_GRACE = 2.0
#: ``rc`` reported when a task could not be started or its callable raised (classified as ``error``).
RC_EXEC_FAILED = 255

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
class Task:
    """One unit of work.

    :ivar key: identifier for logs and journals (for example ``status:mu2eshift@mu2e-trk-01.fnal.gov``).
    :ivar argv: command to run (``sshcmd.ssh_argv``); ignored when ``fn`` is set.
    :ivar stdin: bytes written to the command's stdin, then EOF (the payload).
    :ivar host: target host (``per_host`` cap).
    :ivar jump: jump host (``per_jump`` cap).
    :ivar domain: home domain (``per_domain`` cap).
    :ivar timeout: seconds for this task; ``None`` uses ``run_tasks``' timeout.
    :ivar fn: callable run instead of ``argv``: ``fn(task, timeout, cancel_event) -> (rc, stdout, stderr)``.
    :ivar meta: free-form caller data, carried through to the result.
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

    @property
    def key(self) -> str:
        """The task's key."""
        return self.task.key

    @property
    def reach(self) -> str:
        """``classify.classify`` of this result; ``error`` for cancelled or never-run tasks."""
        if self.cancelled or self.rc is None:
            return "error"
        return classify(self.rc, self.stderr, self.timed_out)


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
) -> List[TaskResult]:
    """Run ``tasks`` within ``limits``; return their results in input order.

    :param timeout: default per-task timeout in seconds (``Task.timeout`` overrides it).
    :param on_start: called in the calling thread just before a task starts.
    :param on_done: called in the calling thread when a task's result is collected.
    :param cancel: event that stops the run when set (results are returned, unstarted tasks ``cancelled``).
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

    def collect(index: int, result: TaskResult, notify: bool) -> None:
        results[index] = result
        _thread, held = running.pop(index)
        sched.release(held)
        if notify and on_done is not None:
            on_done(result)

    try:
        while (pending or running) and not stop.is_set():
            waiting: List[int] = []
            for index in pending:
                task = items[index]
                held = None if stop.is_set() else sched.try_acquire(task)
                if held is None:
                    waiting.append(index)
                    continue
                if on_start is not None:
                    try:
                        on_start(task)
                    except BaseException:
                        sched.release(held)
                        raise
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
            try:
                index, result = done.get(timeout=0.25)
            except queue.Empty:
                continue
            collect(index, result, True)
            while True:
                try:
                    index, result = done.get_nowait()
                except queue.Empty:
                    break
                collect(index, result, True)
    except BaseException as exc:
        stop.set()
        _shutdown(items, pending, running, results, procs, done, collect)
        if isinstance(exc, KeyboardInterrupt) and not isinstance(exc, Interrupted):
            raise Interrupted(_complete(items, results)) from None
        raise
    if pending or running:
        _shutdown(items, pending, running, results, procs, done, collect)
    return _complete(items, results)


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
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
        if task.domain:
            wanted.append(self._sem("domain", task.domain, self.limits.per_domain))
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
