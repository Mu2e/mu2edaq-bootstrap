"""The per-host new-connection window, kept across runs and tools (contract 1.7).

A host that rate-limits new connections per source address (mu2e-mgr-01: about four within seconds, then every
new connection from the gateway is refused for 50-60 s) counts the connections of *every* run from that source,
not of one run. Contract 1.6 paced connections within one tool run only, so back-to-back runs (seven sandbox runs
within 75 s on 2026-12-09) could open more than ``connect_rate_per_host`` connections to one host or jump host per
``connect_rate_window_s``. :class:`PacingState` keeps the window in one small JSON file that every run of either
fleet tool of the operator's account reads and updates:

- ``starts``: wall-clock times (epoch seconds) of new connections per host, each with the id of the run's pacer
  that made it, so a pacer can tell its own starts from the others';
- ``accepted``: per host, the last time a connection to it was accepted (its sshd answered), the evidence that
  makes a later refusal or connect timeout ``throttled`` (executor module documentation).

Every update is a read-modify-write under an exclusive ``flock`` of ``<file>.lock`` and replaces the file
atomically (temporary file and ``os.replace``), so concurrent runs see each other's starts: a start is recorded
only when, under the lock, the window of every host it counts against still has room (:meth:`claim`). Entries
older than ``max(3600 s, window)`` and more than :data:`MAX_STARTS` per host are dropped.

The file is a cache, never a reason to fail a run: an unreadable or malformed file counts as empty (and is
rewritten), and when the file or its lock cannot be written the state switches itself off (:attr:`error`), and
the pacer goes on with the run's own window (contract 1.6 behaviour).

Default location: ``~/.cache/mu2edaq-bootstrap/pacing-state.json`` (setting ``pacing_state``; ``none`` turns the
persistence off), next to the jump-host ControlMaster sockets: the rate limits are per source address, and the
connections of every checkout and runs directory of one operator account leave from the same one.

POSIX only (``fcntl``), as the fleet tools. Python 3.9, standard library only.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = ["DEFAULT_PATH", "KEEP_S", "MAX_STARTS", "SCHEMA", "PacingState", "open_state", "state_path"]

SCHEMA = "mu2edaq-bootstrap/pacing-state/1"
#: Default file (``settings.pacing_state``).
DEFAULT_PATH = "~/.cache/mu2edaq-bootstrap/pacing-state.json"
#: Entries younger than this (or than the window, when longer) are kept.
KEEP_S = 3600.0
#: Newest starts kept per host.
MAX_STARTS = 256
#: Seconds to wait for the lock before the state switches itself off.
LOCK_WAIT_S = 5.0

Start = Tuple[float, str]


def state_path(settings: Any) -> Optional[Path]:
    """The file named by ``settings.pacing_state``; ``None`` for ``none``/``off``/empty, and for a settings object
    without the attribute (a run recorded before contract 1.7, or a test's namespace). ``load_settings`` with
    ``FLEET_DEFAULTS`` always sets it (default :data:`DEFAULT_PATH`)."""
    raw = getattr(settings, "pacing_state", None)
    if raw is None:
        return None
    text = str(raw).strip()
    if text.lower() in ("", "none", "off", "0", "false", "no"):
        return None
    return Path(os.path.abspath(os.path.expanduser(text)))


def open_state(settings: Any, wall: Callable[[], float] = time.time) -> Optional["PacingState"]:
    """A :class:`PacingState` for ``settings.pacing_state``, or ``None`` when persistence is off."""
    path = state_path(settings)
    return PacingState(path, wall=wall) if path is not None else None


class PacingState(object):
    """The persisted window (module documentation).

    :param path: the JSON file; its directory is created (0700) on the first write.
    :param wall: epoch seconds (tests inject a clock).
    """

    def __init__(self, path: Path, wall: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.lock_path = Path(str(self.path) + ".lock")
        self.wall = wall
        #: Why the state switched itself off (``None`` while it works).
        self.error: Optional[str] = None
        #: Non-fatal notes (a malformed file that was reset).
        self.warnings: List[str] = []

    @property
    def enabled(self) -> bool:
        return self.error is None

    # -- reading ------------------------------------------------------------------------------------------------
    def load(self) -> Dict[str, Dict[str, Any]]:
        """Every host's entries: ``{host: {"starts": [(t, owner)...], "accepted": t or None}}`` (empty when off)."""
        if not self.enabled:
            return {}
        data = self._transact(None, shared=True)
        return data if data is not None else {}

    def starts(self, host: str, since: float) -> List[Start]:
        """The recorded starts of ``host`` at or after ``since`` (wall clock), oldest first."""
        entry = self.load().get(host) or {}
        return sorted(s for s in entry.get("starts", []) if s[0] >= since)

    def accepted_at(self, host: str) -> Optional[float]:
        """When ``host`` last accepted a connection (wall clock), by any run; ``None`` if never (or off)."""
        entry = self.load().get(host) or {}
        value = entry.get("accepted")
        return float(value) if isinstance(value, (int, float)) else None

    # -- writing ------------------------------------------------------------------------------------------------
    def claim(self, hosts: Sequence[str], now: float, rate: int, window: float,
              owner: str) -> Tuple[bool, float, Dict[str, List[float]]]:
        """Record a new connection at ``now`` to every host of ``hosts`` if each had fewer than ``rate`` starts in
        the last ``window`` seconds (``rate`` 0: always). Returns ``(claimed, ready, starts)``: ``ready`` is the
        earliest time the claim could succeed (``now`` when it did), ``starts`` every host's starts within the
        window after the claim, for the caller's in-memory window. Raises nothing: a state that cannot be written
        switches itself off and the claim reports ``(True, now, {})`` (the caller falls back to its own window)."""
        result: Dict[str, Any] = {"claimed": False, "ready": now, "starts": {}}

        def update(data: Dict[str, Dict[str, Any]]) -> bool:
            horizon = now - window
            ready = now
            for host in hosts:
                recent = sorted(t for t, _o in (data.get(host) or {}).get("starts", []) if t > horizon)
                if rate and len(recent) >= rate:
                    ready = max(ready, recent[len(recent) - rate] + window)
            if ready > now:
                result["ready"] = ready
            else:
                for host in hosts:
                    data.setdefault(host, {"starts": [], "accepted": None})["starts"].append((now, owner))
                result["claimed"] = True
            result["starts"] = {host: sorted(t for t, _o in (data.get(host) or {}).get("starts", []) if t > horizon)
                                for host in hosts}
            return bool(result["claimed"])

        if self._transact(update, keep=window) is None:
            return True, now, {}
        return bool(result["claimed"]), float(result["ready"]), result["starts"]

    def record(self, host: str, when: float, owner: str) -> None:
        """Record a start without the rate check (``Pacer.note_start``)."""
        def update(data: Dict[str, Dict[str, Any]]) -> bool:
            data.setdefault(host, {"starts": [], "accepted": None})["starts"].append((when, owner))
            return True

        self._transact(update)

    def accept(self, host: str, when: float) -> None:
        """``host`` accepted a connection at ``when``."""
        def update(data: Dict[str, Dict[str, Any]]) -> bool:
            entry = data.setdefault(host, {"starts": [], "accepted": None})
            previous = entry.get("accepted")
            if isinstance(previous, (int, float)) and previous >= when:
                return False
            entry["accepted"] = when
            return True

        self._transact(update)

    def merge(self, starts: Dict[str, Iterable[float]], accepted: Dict[str, float], owner: str) -> None:
        """Add starts and acceptances recorded elsewhere (``commands.sh``'s ``rate/`` files at ``ingest``); an
        entry already present (same time and owner) is not added twice."""
        def update(data: Dict[str, Dict[str, Any]]) -> bool:
            changed = False
            for host, times in starts.items():
                entry = data.setdefault(host, {"starts": [], "accepted": None})
                have = {(round(t, 3), o) for t, o in entry["starts"]}
                for t in times:
                    if (round(float(t), 3), owner) not in have:
                        entry["starts"].append((float(t), owner))
                        changed = True
            for host, when in accepted.items():
                entry = data.setdefault(host, {"starts": [], "accepted": None})
                previous = entry.get("accepted")
                if not isinstance(previous, (int, float)) or previous < when:
                    entry["accepted"] = float(when)
                    changed = True
            return changed

        self._transact(update)

    # -- internals ----------------------------------------------------------------------------------------------
    def _fail(self, what: str, exc: BaseException) -> None:
        if self.error is None:
            detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
            self.error = "%s %s: %s" % (what, self.path, detail)

    def _transact(self, update: Optional[Callable[[Dict[str, Dict[str, Any]]], bool]], shared: bool = False,
                  keep: float = 0.0) -> Optional[Dict[str, Dict[str, Any]]]:
        """Read the file under the lock, apply ``update`` (True: it changed the data) and write it back."""
        if not self.enabled:
            return None
        if update is None and not self.path.exists():
            return {}  # nothing to read, and a read never creates the directory or the lock
        try:
            os.makedirs(str(self.path.parent), mode=0o700, exist_ok=True)
            fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            self._fail("cannot open the lock of", exc)
            return None
        try:
            if not self._lock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX):
                self.error = "the lock of %s stayed held for %.0f s" % (self.path, LOCK_WAIT_S)
                return None
            data = self._read()
            if update is not None and update(data):
                try:
                    self._write(data, keep)
                except OSError as exc:
                    self._fail("cannot write", exc)
                    return None
            return data
        finally:
            os.close(fd)

    @staticmethod
    def _lock(fd: int, mode: int) -> bool:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                return True
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    raise
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def _read(self) -> Dict[str, Dict[str, Any]]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as exc:
            self.warnings.append("cannot read %s (%s): starting from an empty window" % (self.path, exc))
            return {}
        try:
            doc = json.loads(text)
        except ValueError:
            doc = None
        if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("hosts"), dict):
            self.warnings.append("%s is not a %s document: starting from an empty window" % (self.path, SCHEMA))
            return {}
        hosts: Dict[str, Dict[str, Any]] = {}
        for host, entry in doc["hosts"].items():
            if not isinstance(host, str) or not isinstance(entry, dict):
                continue
            starts: List[Start] = []
            for item in entry.get("starts") or []:
                if isinstance(item, list) and len(item) == 2 and isinstance(item[0], (int, float)) \
                        and not isinstance(item[0], bool) and isinstance(item[1], str):
                    starts.append((float(item[0]), item[1]))
            accepted = entry.get("accepted")
            hosts[host] = {"starts": starts,
                           "accepted": float(accepted) if isinstance(accepted, (int, float))
                           and not isinstance(accepted, bool) else None}
        return hosts

    def _write(self, data: Dict[str, Dict[str, Any]], keep: float) -> None:
        now = self.wall()
        horizon = now - max(KEEP_S, float(keep or 0.0))
        hosts: Dict[str, Any] = {}
        for host in sorted(data):
            entry = data[host]
            starts = sorted(s for s in entry.get("starts", []) if s[0] > horizon)[-MAX_STARTS:]
            accepted = entry.get("accepted")
            if accepted is not None and accepted <= horizon:
                accepted = None
            if starts or accepted is not None:
                hosts[host] = {"starts": [[round(t, 3), o] for t, o in starts],
                               "accepted": None if accepted is None else round(accepted, 3)}
        doc = {"schema": SCHEMA, "updated": round(now, 3), "hosts": hosts}
        tmp = self.path.with_name(".%s.%d.tmp" % (self.path.name, os.getpid()))
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(doc, sort_keys=True) + "\n")
            os.replace(str(tmp), str(self.path))
        except BaseException:
            try:
                os.unlink(str(tmp))
            except OSError:
                pass
            raise
