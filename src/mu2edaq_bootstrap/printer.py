"""Sessions and their runners: direct execution, or printed commands plus ``ingest`` (DESIGN C.1 "Modes").

The deploy logic works in *rounds*: a round is a list of :class:`SessionSpec` (one ssh or local session each:
``exec /bin/sh -s`` with a POSIX payload on stdin, INTERFACES 14.3) whose results the logic needs before it can
decide the next round. A *runner* turns a round into :class:`Session` results:

- :class:`DirectRunner` runs the round now through ``executor.run_tasks`` (caps: total, per jump host, per host,
  per home domain), with one ``executor.Pacer`` for the whole run: new connections to a host are paced
  (``connect_rate_per_host`` per ``connect_rate_window_s``) across rounds, so a discovery probe and the sessions
  after it share one window, and a refusal by a host that accepted a connection before is ``throttled`` and retried
  after ``throttle_backoff_s`` (at most ``throttle_retries`` times);
- :class:`PrintRunner` (``--print-commands``) writes the round's payloads and ``<run>/commands.sh`` and raises
  :class:`Pending`; the tool prints one line, ``! bash <run>/commands.sh``. The operator runs it (from a shell
  that holds the Kerberos ticket), then ``mu2edaq-dotfiles-deploy ingest <run>``. ``ingest`` runs the same deploy
  logic again from the start: rounds that are already recorded are answered from their recorded outputs, so
  the logic takes exactly the decisions it takes in direct mode, and the first unrecorded round becomes the
  next ``commands.sh``. A run that needs several rounds therefore prints one ``! bash`` line per round.

Both runners store each round under ``rounds/NNN-name/``: ``tasks.json`` (specs, nonces and argv) and
``out/<i>.{stdout,stderr,rc,secs,timedout,throttled}``. Both post-process results the same way: ``classify`` of
the ssh status and stderr (``throttled`` when the executor, or ``commands.sh``, gave up on a rate-limited
session), then the jump ledger (``classify.JumpLedger``: a ``jump_down`` through a hop that other sessions proved
to work is the target's fault, ``refused``), then ``payload.parse_output`` of the frames. Journal ``session``
records are written in spec order after the whole round, never in completion order; each carries ``throttled``,
the number of its attempts that a host's rate limit refused.

**commands.sh** (bash): sessions through one jump host run under one ``xargs -P <per_jump>``, direct sessions under
one ``xargs -P`` with the rest of the total cap; ``mkdir`` slot directories bound the sessions per host. With
pacing on, a session starts only when its host had fewer than ``connect_rate_per_host`` starts in the last
``connect_rate_window_s`` (whole seconds, ``<run>/rate/<host>``, shared by every round of the run, plus
``rate/<host>.seed``: the other runs' starts from the pacing state, written when the script is generated), and a
session through a jump host without a live master (``ssh -O check``) passes the jump host's gate as well (1.7). An
ssh exit 255 that looks like a refusal on a host that accepted a session before (in an earlier round, or in this
one), or like a connect timeout on a host that accepted one within the window (``rate/<host>.seen``: epoch of the
last acceptance, by this run or, seeded, by another), is retried after ``throttle_backoff_s``, at most
``throttle_retries`` times (``out/<i>.throttled``: ``N FINAL``); the failing host is the jump host when the hop's own
ssh names it. ``ingest`` adds the script's starts and acceptances to the pacing state. Each session has a watchdog
(TERM to its process group at the timeout, KILL 2 s later) and writes its exit status last, so ``ingest`` sees a
session either complete or not at all. The script refuses to run a round twice.

Python 3.9, standard library only.
"""

from __future__ import annotations

import math
import os
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import access
from .classify import JumpLedger, classify
from .executor import ACCEPTED, THROTTLED, Limits, Pacer, Pacing, Task, TaskResult, run_tasks
from .inventory import Host
from .journal import Journal, RunDir, read_json, write_json
from .pacing_state import PacingState, open_state
from .payload import AccountResult, build_payload, new_nonce, parse_output
from .sshcmd import REMOTE_COMMAND, MasterProbe, ssh_argv

__all__ = [
    "DirectRunner",
    "Payloads",
    "Pending",
    "PrintRunner",
    "ReplayError",
    "Session",
    "SessionSpec",
    "host_from_json",
    "host_to_json",
    "render_commands",
]

LOCAL_ARGV = ("/bin/sh", "-s")


class Pending(Exception):
    """The round waits for the operator to run ``commands.sh`` (print mode)."""

    def __init__(self, round_dir: Path, commands: Path, missing: int, total: int) -> None:
        super().__init__("round %s waits for %s" % (round_dir.name, commands))
        self.round_dir = round_dir
        self.commands = commands
        self.missing = missing
        self.total = total


class ReplayError(RuntimeError):
    """A recorded round does not match the round the deploy logic asks for (the run cannot be continued)."""


def host_to_json(host: Host) -> Dict[str, Any]:
    return {"fqdn": host.fqdn, "short": host.short, "groups": list(host.groups), "host_class": host.host_class,
            "jump": host.jump, "jump_user": host.jump_user, "port": host.port}


def host_from_json(data: Dict[str, Any]) -> Host:
    return Host(fqdn=data["fqdn"], short=data["short"], groups=tuple(data.get("groups") or ()),
                host_class=data["host_class"], jump=data.get("jump"), jump_user=data.get("jump_user"),
                port=data.get("port"))


@dataclass
class SessionSpec:
    """One session: a payload of ``kind`` for ``accounts``, run on ``host`` as ``login``.

    :ivar key: unique within the run (journal and file names derive from it).
    :ivar mode: ``login`` (one account, the session's own) or ``root`` (runuser per account).
    :ivar tree: ``None``, ``"plain"`` or ``"bundle"``: which staged tree the payload carries.
    :ivar timeout: seconds for the whole session; ``account_timeout``: remote ``timeout`` per account.
    :ivar domain: home domain id for the executor's ``per_domain`` cap (mutating sessions only).
    :ivar domains: the home domains of a root session shared by several accounts (each counts against
        ``per_domain``; ``domain`` is then ``None``).
    :ivar remote_cmd: the ssh remote command (``exec /bin/sh -s``; the disable/enable login fallback uses
        ``deploy.OOB_REMOTE_COMMAND``, which carries the stubs' out-of-band switch ``MU2EDAQ_DOTFILES_DISABLE=1``).
    :ivar local: run ``/bin/sh -s`` on this host instead of ssh (``--local`` modes).
    :ivar meta: caller data, journaled with the session (target, step ...).
    """

    key: str
    kind: str
    host: Host
    mode: str
    login: str
    accounts: Tuple[str, ...]
    args: Tuple[str, ...] = ()
    tree: Optional[str] = None
    timeout: float = 60.0
    account_timeout: Optional[int] = None
    domain: Optional[str] = None
    remote_cmd: str = REMOTE_COMMAND
    local: bool = False
    meta: Dict[str, Any] = field(default_factory=dict)
    domains: Tuple[str, ...] = ()

    def to_json(self) -> Dict[str, Any]:
        data = {"key": self.key, "kind": self.kind, "host": host_to_json(self.host), "mode": self.mode,
                "login": self.login, "accounts": list(self.accounts), "args": list(self.args), "tree": self.tree,
                "timeout": self.timeout, "account_timeout": self.account_timeout, "domain": self.domain,
                "remote_cmd": self.remote_cmd, "local": self.local, "meta": self.meta}
        if self.domains:
            data["domains"] = list(self.domains)
        return data


@dataclass
class Session:
    """The result of one session.

    :ivar reach: ``classify.REACH`` after jump attribution (``ok`` means the remote command ran), or
        ``executor.THROTTLED`` when a host's new-connection rate limit refused every attempt.
    :ivar rc: ssh's exit status (the payload's: 0, 3 setup failed, 4 not decoded), ``None`` if it never ran.
    :ivar frames: the per-account frames (``payload.AccountResult``).
    :ivar stderr: the session's own stderr (ssh messages, rc-file noise).
    :ivar throttled: attempts of this session that the rate limit refused (each earlier one was retried).
    :ivar throttles: the retried attempts (``executor.ThrottledAttempt.to_json``; direct mode only).
    """

    spec: SessionSpec
    reach: str
    rc: Optional[int]
    timed_out: bool
    secs: float
    stderr: str
    frames: Dict[str, AccountResult]
    error: Optional[str] = None
    throttled: int = 0
    throttles: List[Dict[str, Any]] = field(default_factory=list)

    def frame(self, account: str) -> Optional[AccountResult]:
        return self.frames.get(account)

    def journal_fields(self, round_index: int, round_name: str) -> Dict[str, Any]:
        spec = self.spec
        tail = [line for line in self.stderr.splitlines() if line.strip()][-2:] if self.reach != "ok" else []
        record = {"round": round_index, "name": round_name, "key": spec.key, "kind": spec.kind,
                  "host": spec.host.fqdn, "login": spec.login, "mode": spec.mode, "accounts": list(spec.accounts),
                  "jump": spec.host.jump, "domain": spec.domain, "local": spec.local, "reach": self.reach,
                  "rc": self.rc, "timed_out": self.timed_out, "secs": round(self.secs, 3),
                  "frames": {name: frame.rc for name, frame in sorted(self.frames.items())},
                  "stderr_tail": tail, "meta": spec.meta, "throttled": self.throttled}
        if spec.domains:
            record["domains"] = list(spec.domains)
        if self.throttles:
            record["throttles"] = list(self.throttles)
        return record


class Payloads:
    """Builds the payload bytes and the command line of a session.

    :param share_dir: the ``share/`` directory holding ``remote/<kind>.sh`` and ``remote/lib.sh``.
    :param cfg: the run's ssh_config (``None`` for local-only runs).
    :param settings: for ``jump_user`` (``access.jump_login``).
    :param jumps: FQDNs of the inventory's jump hosts (a direct session to one of them counts against its
        ``per_jump`` cap).
    :param trees: tree variant name -> tar.gz bytes, or a callable returning them (loaded on first use).
    """

    def __init__(self, share_dir: Path, cfg: Optional[Path], settings: Any, jumps: Sequence[str],
                 trees: Dict[str, Callable[[], bytes]]) -> None:
        self.share_dir = Path(share_dir)
        self.cfg = cfg
        self.settings = settings
        self.jumps = frozenset(jumps)
        self._tree_loaders = dict(trees)
        self._trees: Dict[str, bytes] = {}
        self._scripts: Dict[str, str] = {}

    def script(self, kind: str) -> str:
        """The account script: ``status.sh`` as it is, any other kind with ``lib.sh`` prepended."""
        if kind not in self._scripts:
            remote = self.share_dir / "remote"
            text = (remote / ("%s.sh" % kind)).read_text(encoding="utf-8")
            if kind != "status":
                text = (remote / "lib.sh").read_text(encoding="utf-8") + "\n" + text
            self._scripts[kind] = text
        return self._scripts[kind]

    def tree(self, name: str) -> bytes:
        if name not in self._trees:
            if name not in self._tree_loaders:
                raise KeyError("no staged tree %r for this run" % name)
            self._trees[name] = self._tree_loaders[name]()
        return self._trees[name]

    def payload(self, spec: SessionSpec, nonce: str) -> bytes:
        return build_payload(spec.kind, nonce=nonce, accounts=list(spec.accounts), mode=spec.mode,
                             tree_tar=self.tree(spec.tree) if spec.tree else None, args=list(spec.args),
                             script=self.script(spec.kind), account_timeout=spec.account_timeout)

    def argv(self, spec: SessionSpec) -> List[str]:
        if spec.local:
            return list(LOCAL_ARGV)
        if self.cfg is None:
            raise ValueError("no ssh configuration for a remote session")
        return ssh_argv(self.cfg, spec.host, spec.login, access.jump_login(spec.host, self.settings),
                        spec.remote_cmd)

    def cap_jump(self, spec: SessionSpec) -> Optional[str]:
        """The jump host whose ``per_jump`` cap the session counts against."""
        if spec.local:
            return None
        if spec.host.jump:
            return spec.host.jump
        return spec.host.fqdn if spec.host.fqdn in self.jumps else None


class _Runner:
    """Common bookkeeping: round numbering, result post-processing and journaling.

    :param pacing: new-connection pacing and throttle retries (default ``Pacing.from_settings(settings)``).
    :param notify: called with one line when pacing holds a host back or a session is throttled (direct mode).
    :param state: the pacing window shared with other runs (1.7); default ``pacing_state.open_state(settings)``
        for a run with an ssh configuration and the real clock, ``False`` for none.
    """

    def __init__(self, run: RunDir, payloads: Payloads, journal: Journal, settings: Any,
                 limits: Limits, ledger: Optional[JumpLedger] = None, first_round: int = 1,
                 pacing: Optional[Pacing] = None, notify: Optional[Callable[[str], None]] = None,
                 clock: Optional[Callable[[], float]] = None, state: Any = None) -> None:
        self.run = run
        self.payloads = payloads
        self.journal = journal
        self.settings = settings
        self.limits = limits
        self.ledger = ledger or JumpLedger()
        self.index = first_round - 1
        self.pacing = pacing if pacing is not None else Pacing.from_settings(settings)
        if state is None:
            state = open_state(settings) if payloads.cfg is not None and clock is None else None
        self.state: Optional[PacingState] = state or None
        probe = MasterProbe(payloads.cfg).alive if payloads.cfg is not None else None
        kwargs: Dict[str, Any] = {"state": self.state, "jump_live": probe, "owner": "deploy:%s" % run.id}
        if clock is not None:
            kwargs["clock"] = clock
        self.pacer = Pacer(self.pacing, **kwargs)
        self.notify = notify
        self._state_noted = False
        #: Hosts that accepted a session in this run (``commands.sh`` retries refusals only on these).
        self.accepted: Set[str] = set()
        #: Sessions of this run with at least one throttled attempt, and those that gave up throttled.
        self.throttled_sessions = 0
        self.throttled_final = 0

    def _round_dir(self, name: str) -> Tuple[int, Path]:
        self.index += 1
        return self.index, self.run.rounds_dir() / ("%03d-%s" % (self.index, name))

    def _stored(self, spec: SessionSpec, index: int, nonce: str, argv: List[str]) -> Dict[str, Any]:
        data = spec.to_json()
        data.update(index=index, nonce=nonce, argv=argv, cap_jump=self.payloads.cap_jump(spec))
        return data

    def _finish(self, round_index: int, name: str, specs: Sequence[SessionSpec], nonces: Sequence[str],
                raw: Sequence[Tuple[Any, ...]]) -> List[Session]:
        """raw: (rc, stdout, stderr, timed_out, secs, error, cancelled[, throttle]) per spec, in spec order;
        ``throttle`` is ``(retried attempts, final attempt throttled, [attempt records])``."""
        reaches = []
        for spec, item in zip(specs, raw):
            rc, _out, err, timed_out, _secs, _error, cancelled = item[:7]
            reach = "error" if cancelled or rc is None else classify(rc, err, timed_out)
            if not cancelled and _throttle_of(item)[1]:
                reach = THROTTLED
            reaches.append(reach)
            jump_user = access.jump_login(spec.host, self.settings)
            if spec.host.jump and not spec.local:
                self.ledger.observe(spec.host.jump, jump_user, reach)
            elif not spec.local and spec.host.fqdn in self.payloads.jumps:
                self.ledger.observe_direct(spec.host.fqdn, spec.login, reach)
            if reach in ACCEPTED and not spec.local:
                self.accepted.add(spec.host.fqdn)
        sessions = []
        for spec, nonce, reach, item in zip(specs, nonces, reaches, raw):
            rc, out, err, timed_out, secs, error, _c = item[:7]
            retried, final, attempts = _throttle_of(item)
            if spec.host.jump and not spec.local:
                reach = self.ledger.attribute(spec.host.jump, access.jump_login(spec.host, self.settings), reach)
            frames = parse_output(out, nonce) if reach == "ok" else {}
            session = Session(spec, reach, rc, timed_out, secs, err, frames, error,
                              throttled=retried + (1 if final and reach == THROTTLED else 0), throttles=attempts)
            if session.throttled:
                self.throttled_sessions += 1
                self.throttled_final += 1 if reach == THROTTLED else 0
            sessions.append(session)
            self.journal.write("session", **session.journal_fields(round_index, name))
        return sessions

    def note_state(self) -> None:
        """Say once why the pacing state is not used, or that it was reset (direct mode notifies)."""
        if self._state_noted or self.state is None or self.notify is None:
            return
        notes = list(self.state.warnings)
        if self.state.error:
            notes.append("%s; pacing counts this run's connections only" % self.state.error)
        for note in notes:
            self.notify("pacing state: %s" % note)
        self._state_noted = bool(notes)

    def pause(self, seconds: float) -> None:  # pragma: no cover - trivial
        raise NotImplementedError

    def run_round(self, name: str, specs: Sequence[SessionSpec]) -> List[Session]:  # pragma: no cover
        raise NotImplementedError


class DirectRunner(_Runner):
    """Runs every round at once through ``executor.run_tasks`` with the run's pacer (``executor.Interrupted``
    propagates)."""

    def pause(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)

    def run_round(self, name: str, specs: Sequence[SessionSpec]) -> List[Session]:
        specs = list(specs)
        if not specs:
            return []
        round_index, rdir = self._round_dir(name)
        os.makedirs(str(rdir / "out"), mode=0o700, exist_ok=True)
        tasks, stored, nonces = [], [], []
        for index, spec in enumerate(specs):
            nonce = new_nonce()
            argv = self.payloads.argv(spec)
            tasks.append(Task(key=spec.key, argv=argv, stdin=self.payloads.payload(spec, nonce),
                              host=None if spec.local else spec.host.fqdn, jump=self.payloads.cap_jump(spec),
                              domain=spec.domain, domains=tuple(spec.domains), timeout=spec.timeout,
                              meta={"index": index},
                              jump_user=access.jump_login(spec.host, self.settings) if spec.host.jump else None))
            stored.append(self._stored(spec, index, nonce, argv))
            nonces.append(nonce)
        write_json(rdir / "tasks.json", {"round": round_index, "name": name, "tasks": stored})
        default = max(spec.timeout for spec in specs)
        results: List[TaskResult] = run_tasks(tasks, self.limits, default, pacer=self.pacer,
                                              on_hold=self._on_hold, on_throttle=self._on_throttle)
        self.note_state()
        raw = []
        for index, result in enumerate(results):
            throttle = (len(result.throttles), result.throttled, [a.to_json() for a in result.throttles])
            _write_out(rdir / "out", index, result.rc, result.stdout, result.stderr, result.timed_out,
                       result.elapsed, throttle)
            raw.append((result.rc, result.stdout, result.stderr, result.timed_out, result.elapsed, result.error,
                        result.cancelled, throttle))
        return self._finish(round_index, name, specs, nonces, raw)

    def _on_hold(self, task: Task, seconds: float) -> None:
        if self.notify is not None:
            host = self.pacer.blocker or task.host
            what = "" if host == task.host else " (jump host of %s)" % task.host
            self.notify("pacing: %s%s holds %s for %.0f s (%s)" % (host, what, task.key, math.ceil(seconds),
                                                                   self.pacing.describe()))

    def _on_throttle(self, result: TaskResult, retry: int, backoff: float) -> None:
        if self.notify is not None:
            host = result.throttle_on or result.task.host
            how = ("did not answer (connect timeout) after accepting a connection within %s s" % _seconds(
                self.pacing.window)) if result.raw_reach == "timeout" else "refused after an accepted connection"
            self.notify("throttled: %s: %s %s (rate limit); retry %d of %d in %.0f s"
                        % (result.key, host, how, retry, self.pacing.retries, backoff))


class PrintRunner(_Runner):
    """``--print-commands`` and ``ingest``: recorded rounds are replayed; the first new round is printed."""

    def __init__(self, *args: Any, version: str = "", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.version = version

    def pause(self, seconds: float) -> None:
        """No waiting: the operator decides when to run the next round."""

    def run_round(self, name: str, specs: Sequence[SessionSpec]) -> List[Session]:
        specs = list(specs)
        if not specs:
            return []
        round_index, rdir = self._round_dir(name)
        tasks_file = rdir / "tasks.json"
        if tasks_file.exists():
            recorded = read_json(tasks_file)
            stored = recorded.get("tasks") or []
            keys = [item.get("key") for item in stored]
            if recorded.get("name") != name or keys != [spec.key for spec in specs]:
                raise ReplayError("round %s was recorded with other sessions than the deploy logic asks for now "
                                  "(%d recorded, %d asked); the run cannot be continued" % (rdir.name, len(keys),
                                                                                            len(specs)))
            raw = []
            missing = 0
            for index in range(len(stored)):
                loaded = _read_out(rdir / "out", index)
                if loaded is None:
                    missing += 1
                raw.append(loaded)
            if missing:
                commands = self.run.file("commands.sh")
                if not commands.exists():
                    self._write_commands(rdir, round_index, name, stored)
                raise Pending(rdir, commands, missing, len(stored))
            nonces = [item["nonce"] for item in stored]
            self._merge_rate_files()
            return self._finish(round_index, name, specs, nonces, raw)
        os.makedirs(str(rdir / "out"), mode=0o700, exist_ok=True)
        os.makedirs(str(rdir / "payload"), mode=0o700, exist_ok=True)
        stored = []
        for index, spec in enumerate(specs):
            nonce = new_nonce()
            argv = self.payloads.argv(spec)
            data = self.payloads.payload(spec, nonce)
            path = rdir / "payload" / ("%04d" % index)
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            stored.append(self._stored(spec, index, nonce, argv))
        write_json(rdir / "tasks.json", {"round": round_index, "name": name, "tasks": stored})
        commands = self._write_commands(rdir, round_index, name, stored)
        raise Pending(rdir, commands, len(stored), len(stored))

    def _owner(self) -> str:
        return "commands:%s" % self.run.id

    def _merge_rate_files(self) -> None:
        """Add the starts and acceptances ``commands.sh`` wrote under ``<run>/rate/`` to the pacing state (once:
        entries already there are skipped, so every ``ingest`` may do it)."""
        if self.state is None:
            return
        rate = self.run.path / "rate"
        if not rate.is_dir():
            return
        starts: Dict[str, List[float]] = {}
        seen: Dict[str, float] = {}
        for path in sorted(rate.iterdir()):
            name = path.name
            if name.endswith((".lock", ".ok", ".seed")) or not path.is_file():
                continue
            try:
                words = path.read_text(encoding="utf-8").split()
            except OSError:
                continue
            numbers = [float(w) for w in words if w.isdigit()]
            if name.endswith(".seen"):
                if numbers:
                    seen[name[:-len(".seen")]] = max(numbers)
            elif numbers:
                starts[name] = numbers
        if starts or seen:
            self.state.merge(starts, seen, self._owner())

    def _seeds(self, stored: List[Dict[str, Any]]) -> Tuple[Dict[str, List[int]], Dict[str, int]]:
        """The other runs' starts and last acceptances (pacing state) of the round's hosts and jump hosts."""
        if self.state is None:
            return {}, {}
        names: Set[str] = set()
        for item in stored:
            if not item.get("local"):
                names.add(item["host"]["fqdn"])
                if item.get("cap_jump"):
                    names.add(item["cap_jump"])
        starts: Dict[str, List[int]] = {}
        seen: Dict[str, int] = {}
        for host, entry in self.state.load().items():
            if host not in names:
                continue
            times = sorted(int(t) for t, owner in entry.get("starts", []) if owner != self._owner())
            if times:
                starts[host] = times
            if entry.get("accepted") is not None:
                seen[host] = int(entry["accepted"])
        return starts, seen

    def _write_commands(self, rdir: Path, round_index: int, name: str, stored: List[Dict[str, Any]]) -> Path:
        seed, seen = self._seeds(stored)
        text = render_commands(self.run.path, rdir.name, stored, self.limits, self.version, pacing=self.pacing,
                               accepted=sorted(self.accepted), seed=seed, seen=seen)
        own = rdir / "commands.sh"
        for path in (own, self.run.file("commands.sh")):
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.chmod(str(path), 0o700)
        return self.run.file("commands.sh")


def _throttle_of(item: Sequence[Any]) -> Tuple[int, bool, List[Dict[str, Any]]]:
    """The ``(retried, final, attempts)`` part of a raw result tuple (absent in old recordings)."""
    if len(item) > 7 and item[7]:
        retried, final, attempts = item[7]
        return int(retried), bool(final), list(attempts or [])
    return 0, False, []


def _write_out(out: Path, index: int, rc: Optional[int], stdout: str, stderr: str, timed_out: bool,
               secs: float, throttle: Optional[Tuple[int, bool, List[Dict[str, Any]]]] = None) -> None:
    base = out / ("%04d" % index)
    for suffix, text in ((".stdout", stdout), (".stderr", stderr), (".secs", "%.3f\n" % secs)):
        with open(str(base) + suffix, "w", encoding="utf-8") as handle:
            handle.write(text)
    if timed_out:
        open(str(base) + ".timedout", "w").close()
    if throttle is not None and (throttle[0] or throttle[1]):
        with open(str(base) + ".throttled", "w", encoding="utf-8") as handle:
            handle.write("%d %d\n" % (throttle[0] + (1 if throttle[1] else 0), 1 if throttle[1] else 0))
    with open(str(base) + ".rc", "w", encoding="utf-8") as handle:
        handle.write("%s\n" % ("" if rc is None else rc))


def _read_out(out: Path, index: int):
    """(rc, stdout, stderr, timed_out, secs, error, cancelled) of a recorded session, or None if incomplete."""
    base = str(out / ("%04d" % index))
    try:
        rc_text = Path(base + ".rc").read_text(encoding="utf-8").strip()
    except OSError:
        return None

    def text(suffix: str) -> str:
        try:
            return Path(base + suffix).read_bytes().decode("utf-8", "replace")
        except OSError:
            return ""

    try:
        secs = float(text(".secs").strip() or 0)
    except ValueError:
        secs = 0.0
    rc: Optional[int] = int(rc_text) if rc_text.lstrip("-").isdigit() else None
    timed_out = os.path.exists(base + ".timedout")
    throttle = None
    words = text(".throttled").split()
    if len(words) == 2 and words[0].isdigit() and words[1] in ("0", "1"):
        count, final = int(words[0]), words[1] == "1"
        throttle = (count - (1 if final else 0), final, [])
    return rc, text(".stdout"), text(".stderr"), timed_out, secs, None, rc is None, throttle


_COMMANDS_HEAD = r"""#!/usr/bin/env bash
# mu2edaq-dotfiles-deploy @VERSION@: the sessions of run @RUN@, round @ROUND@ (@COUNT@ sessions).
# Generated; do not edit. Run it as printed:   bash @SELF@
# then continue the run:                     mu2edaq-dotfiles-deploy ingest @RUNDIR@
# Limits: @PER_JUMP@ sessions at a time through one jump host (xargs -P), @PER_HOST@ per host and
# @TOTAL@ in all (slot directories). Each session has a watchdog; its exit status is written last.
# Pacing: at most @RATE@ new connections per host in @WINDOW@ s (0 = off; rate/<host>, every round of the run, and
# rate/<host>.seed, the other runs' starts); a session through a jump host without a live master passes the jump
# host's gate too. A refusal by a host that accepted a session before, or a connect timeout on a host that
# accepted one within the window (rate/<host>.seen), is retried after @BACKOFF@ s, at most @RETRIES@ times.
set -u
run_dir=@RUNDIR_Q@
round=@ROUND_Q@
per_host=@PER_HOST@
total=@TOTAL@
rate=@RATE@
window=@WINDOW@
backoff=@BACKOFF@
retries=@RETRIES@
cd "$run_dir" || exit 3
d=rounds/$round

task() {
    case $1 in
@CASES@
    *) return 1 ;;
    esac
}

rate_gate() {
    # Start a connection to host $1 only when it had fewer than $rate starts in the last $window seconds
    # (this run's rate/$1 and the other runs' rate/$1.seed).
    [ "$rate" -gt 0 ] && [ -n "$1" ] || return 0
    rf=rate/$1
    while :; do
        if mkdir "$rf.lock" 2>/dev/null; then
            now=$(date +%s)
            n=0
            for f in "$rf" "$rf.seed"; do
                [ -f "$f" ] || continue
                while read -r t; do
                    case $t in '' | *[!0-9]*) continue ;; esac
                    [ $((t + window)) -lt "$now" ] || n=$((n + 1))
                done <"$f"
            done
            if [ "$n" -lt "$rate" ]; then
                printf '%s\n' "$now" >>"$rf"
                rmdir "$rf.lock"
                return 0
            fi
            rmdir "$rf.lock"
        fi
        sleep 1
    done
}

throttled_like() {
    # ssh exit 255 that a new-connection rate limit produces: a refusal or a dead jump-to-target forward
    # (not a denial, a name, a timeout or a route).
    grep -Eiq 'permission denied|too many authentication|could not resolve|timed out|no route to host|network is unreachable|host is down' "$1" && return 1
    grep -Eiq 'connection refused|unknown port 65535|stdio forwarding (request )?failed|connection (closed|reset) by' "$1"
}

timeout_like() {
    # ssh's own connect or banner timeout (a per-source limit that drops instead of refusing).
    grep -Eiq 'permission denied|too many authentication|could not resolve|no route to host|network is unreachable|host is down' "$1" && return 1
    grep -Eiq 'timed out' "$1"
}

candidate() {
    # Sets ckind (refusal|timeout) and chost (the host that failed: the jump host when the hop's own ssh names
    # it) for the stderr file $1; returns 1 when the failure is not a rate limit's.
    ckind=
    chost=$host
    if [ -n "$jump" ] && grep -iqF -e "ssh: connect to host $jump port " -e "connection to $jump port " "$1"; then
        chost=$jump
        if grep -iF -e "ssh: connect to host $jump port " "$1" | grep -iq 'refused'; then
            ckind=refusal
        elif grep -iF -e "ssh: connect to host $jump port " -e "connection to $jump port " "$1" | grep -iq 'timed out'; then
            ckind=timeout
        fi
    elif throttled_like "$1"; then
        ckind=refusal
    elif timeout_like "$1"; then
        ckind=timeout
    fi
    [ -n "$ckind" ]
}

evidence() {
    # evidence KIND HOST START: HOST accepted a connection in this run (a refusal) or within $window seconds
    # before START (any run, rate/HOST.seen).
    [ "$1" = refusal ] && [ -e "rate/$2.ok" ] && return 0
    [ -s "rate/$2.seen" ] || return 1
    read -r seen <"rate/$2.seen" || return 1
    case $seen in '' | *[!0-9]*) return 1 ;; esac
    [ $(($3 - seen)) -le "$window" ]
}

accepted() {
    # accepted HOST: it accepted a connection now.
    : >"rate/$1.ok"
    date +%s >"rate/$1.seen.tmp" && mv -f "rate/$1.seen.tmp" "rate/$1.seen"
}

one() {
    i=$1
    task "$i" || { echo "commands.sh: no task $i" >&2; return 1; }
    # One of the $total slots of the whole round first: the groups run side by side, so their
    # xargs widths alone do not bound the total.
    tslot=
    while :; do
        n=1
        while [ "$n" -le "$total" ]; do
            if mkdir "$d/slots/total.$n" 2>/dev/null; then
                tslot=$d/slots/total.$n
                break 2
            fi
            n=$((n + 1))
        done
        sleep 0.2
    done
    slot=
    if [ -n "$host" ]; then
        while :; do
            n=1
            while [ "$n" -le "$per_host" ]; do
                if mkdir "$d/slots/$host.$n" 2>/dev/null; then
                    slot=$d/slots/$host.$n
                    break 2
                fi
                n=$((n + 1))
            done
            sleep 0.2
        done
    fi
    tries=0
    final=0
    rm -f "$d/out/$i.throttled"
    while :; do
        rate_gate "$host"
        if [ -n "$jump" ] && ! ssh -F "$cfg" -O check ${juser:+-l "$juser"} "$jump" >/dev/null 2>&1; then
            rate_gate "$jump" # no live master for the hop: a new connection to the jump host
        fi
        start=$SECONDS
        t0=$(date +%s)
        rm -f "$d/out/$i.timedout"
        set -m
        "${argv[@]}" <"$d/payload/$i" >"$d/out/$i.stdout" 2>"$d/out/$i.stderr" &
        pid=$!
        set +m
        deadline=$((SECONDS + timeout))
        while kill -0 "$pid" 2>/dev/null; do
            if [ "$SECONDS" -ge "$deadline" ]; then
                : >"$d/out/$i.timedout"
                kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
                sleep 2
                kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null
                break
            fi
            sleep 0.2
        done
        wait "$pid"
        rc=$?
        if [ -n "$host" ] && [ "$rc" -ne 255 ]; then
            accepted "$host"
            [ -z "$jump" ] || accepted "$jump"
        fi
        if [ -n "$host" ] && [ "$rc" -eq 255 ] && [ ! -e "$d/out/$i.timedout" ] &&
            candidate "$d/out/$i.stderr" && evidence "$ckind" "$chost" "$t0"; then
            tries=$((tries + 1))
            if [ "$tries" -le "$retries" ]; then
                printf 'commands.sh: %s %s throttled by %s (rate limit); retry %s of %s in %s s (%s)\n' \
                    "$i" "$label" "$chost" "$tries" "$retries" "$backoff" "$ckind" >&2
                sleep "$backoff"
                continue
            fi
            final=1
        fi
        break
    done
    [ "$tries" -eq 0 ] || printf '%s %s\n' "$tries" "$final" >"$d/out/$i.throttled"
    printf '%s\n' "$((SECONDS - start))" >"$d/out/$i.secs"
    printf '%s\n' "$rc" >"$d/out/$i.rc.tmp" && mv -f "$d/out/$i.rc.tmp" "$d/out/$i.rc"
    [ -z "$slot" ] || rmdir "$slot"
    rmdir "$tslot"
    printf 'commands.sh: %s %s rc=%s\n' "$i" "$label" "$rc" >&2
}

if [ "${1:-}" = --one ]; then
    one "$2"
    exit 0
fi
if [ -e "$d/out/.complete" ]; then
    echo "commands.sh: round $round has already run; continue with: mu2edaq-dotfiles-deploy ingest $run_dir" >&2
    exit 0
fi
"""

_COMMANDS_TAIL = r"""rm -rf "$d/slots" rate/*.lock
mkdir -p "$d/out" "$d/slots" rate || exit 3
@ACCEPTED@
@SEEDS@
@GROUPS@
wait
: >"$d/out/.complete"
echo "commands.sh: round $round done; now run: mu2edaq-dotfiles-deploy ingest $run_dir" >&2
"""

_TICKET_CHECK = r"""if ! klist -s 2>/dev/null; then
    echo "commands.sh: no valid Kerberos ticket: run kinit, then run this file again" >&2
    exit 3
fi
"""


def render_commands(run_dir: Path, round_name: str, stored: List[Dict[str, Any]], limits: Limits,
                    version: str, pacing: Optional[Pacing] = None, accepted: Sequence[str] = (),
                    seed: Optional[Dict[str, List[int]]] = None, seen: Optional[Dict[str, int]] = None) -> str:
    """The bash text of ``commands.sh`` for one recorded round (see the module documentation).

    :param pacing: new-connection pacing and throttle retries; ``None`` turns both off.
    :param accepted: hosts that accepted a session in an earlier round (their refusals may be throttles).
    :param seed: per host, the other runs' connection starts (epoch seconds) from the pacing state (1.7).
    :param seen: per host, the last time any run saw it accept a connection (epoch seconds; 1.7).
    """
    cases = []
    groups: Dict[Optional[str], List[str]] = {}
    remote = False
    for item in stored:
        ident = "%04d" % item["index"]
        argv = item["argv"]
        host = "" if item.get("local") else item["host"]["fqdn"]
        remote = remote or not item.get("local")
        jump, juser, cfg = _hop_of(argv)
        if jump == host:
            jump, juser = "", ""
        cases.append("    %s) host=%s; jump=%s; juser=%s; cfg=%s; timeout=%d; label=%s; argv=(%s) ;;" % (
            ident, shlex.quote(host), shlex.quote(jump), shlex.quote(juser), shlex.quote(cfg),
            max(1, int(round(float(item["timeout"])))), shlex.quote(item["key"]),
            " ".join(shlex.quote(str(arg)) for arg in argv)))
        groups.setdefault(item.get("cap_jump"), []).append(ident)
    jump_groups = sorted(key for key in groups if key)
    used = sum(min(limits.per_jump, len(groups[key])) for key in jump_groups)
    lines = []
    for key in jump_groups + ([None] if None in groups else []):
        width = min(limits.per_jump, len(groups[key])) if key else max(1, limits.total - used)
        width = max(1, min(width, limits.total))
        label = key or "direct"
        lines.append("# %s: %d session(s), at most %d at a time" % (label, len(groups[key]), width))
        lines.append("printf '%%s\\n' %s | xargs -P %d -n 1 bash %s --one &" % (
            " ".join(groups[key]), width, shlex.quote(str(Path(run_dir) / "commands.sh"))))
    head = (_COMMANDS_HEAD.replace("@VERSION@", version or "?").replace("@RUN@", Path(run_dir).name)
            .replace("@ROUND@", round_name).replace("@COUNT@", str(len(stored)))
            .replace("@SELF@", str(Path(run_dir) / "commands.sh")).replace("@RUNDIR@", str(run_dir))
            .replace("@RUNDIR_Q@", shlex.quote(str(run_dir))).replace("@ROUND_Q@", shlex.quote(round_name))
            .replace("@PER_JUMP@", str(limits.per_jump)).replace("@PER_HOST@", str(limits.per_host))
            .replace("@TOTAL@", str(limits.total)).replace("@CASES@", "\n".join(cases))
            .replace("@RATE@", str(pacing.rate if pacing else 0))
            .replace("@WINDOW@", str(int(math.ceil(pacing.window)) if pacing else 0))
            .replace("@BACKOFF@", _seconds(pacing.backoff) if pacing else "0")
            .replace("@RETRIES@", str(pacing.retries if pacing else 0)))
    body = _TICKET_CHECK if remote else ""
    # Hosts that accepted a session in an earlier round: a refusal from them may be the rate limit.
    marks = "\n".join(": >%s" % shlex.quote("rate/%s.ok" % h) for h in accepted if h and "/" not in h) \
        if pacing else ""
    seeds = []
    if pacing:
        for h, times in sorted((seed or {}).items()):
            if h and "/" not in h and times:
                seeds.append("printf '%%s\\n' %s >%s" % (" ".join(str(int(t)) for t in times),
                                                          shlex.quote("rate/%s.seed" % h)))
        for h, when in sorted((seen or {}).items()):
            if h and "/" not in h:
                seeds.append("[ -s %s ] || printf '%%s\\n' %d >%s" % (
                    shlex.quote("rate/%s.seen" % h), int(when), shlex.quote("rate/%s.seen" % h)))
    return head + body + _COMMANDS_TAIL.replace("@ACCEPTED@", marks).replace("@SEEDS@", "\n".join(seeds)) \
        .replace("@GROUPS@", "\n".join(lines))


def _hop_of(argv: Sequence[Any]) -> Tuple[str, str, str]:
    """``(jump host, jump user, ssh config)`` of an ssh command line (``-J [user@]jump``, ``-F cfg``)."""
    jump = juser = cfg = ""
    words = [str(a) for a in argv]
    for flag, value in zip(words, words[1:]):
        if flag == "-J" and not jump:
            juser, _sep, jump = value.rpartition("@")
        elif flag == "-F" and not cfg:
            cfg = value
    return jump, juser, cfg


def _seconds(value: float) -> str:
    """A ``sleep`` argument: an integer when whole, else a decimal."""
    return str(int(value)) if float(value).is_integer() else ("%.3f" % value).rstrip("0").rstrip(".")
