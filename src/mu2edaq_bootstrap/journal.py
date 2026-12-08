"""Run directories and the deploy journal (DESIGN C.1 steps 1 and 4e).

Every deploy run gets ``<runs_dir>/<id>/`` (mode 0700; files 0600). The id is
``<UTC compact>-<command>[-<wave>]-<4 hex>``, for example ``20261208T150405Z-install-W1-3fa2``; it is also the
``--deploy-run`` value recorded in each account's ``INSTALLED.json`` and ``history.log``.

=====================  =================================================================================
``meta.json``          identity of the run and everything needed to continue it without the original
                       command line: command, selection, settings, release, trust list, run options
``plan.json``          the plan (schema ``mu2edaq-bootstrap/plan/1``): targets, domains, release
``journal.jsonl``      append-only, one JSON object per line: ``seq``, ``t`` (ISO-8601 UTC), ``event``,
                       then the event's fields (see :class:`Journal`)
``ssh_config``         the per-run ssh configuration (``sshcmd.write_ssh_config``)
``tree.tar.gz``        the staged payload tree (``git archive`` of the release tag); with the bundle
                       transport also ``tree-bundle.tar.gz``
``rounds/NN-name/``    one directory per round of sessions: ``tasks.json`` and ``out/<i>.{stdout,stderr,
                       rc,secs,timedout}`` (and ``payload/<i>`` when the commands are printed)
``commands.sh``        ``--print-commands``: the commands of the round that waits for the operator
``result.json``        the outcome: summary, per-target results, exit code
``canary.json``        ``canary`` runs: the pause state and the decision
=====================  =================================================================================

**Replay.** ``ingest`` re-runs the deploy logic from the start over the recorded rounds, so it regenerates the
journal records it wrote before. :class:`Journal` opened with ``replay=True`` numbers records from 1 and writes
only those past the records already in the file, so the file never holds a record twice. The logic is
deterministic for given round results (everything is sorted; nonces are stored), so the regenerated prefix is
the same sequence of events.

Python 3.9, standard library only.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

__all__ = [
    "Journal",
    "RunDir",
    "RunError",
    "iso_now",
    "new_run_id",
    "read_journal",
    "read_json",
    "utc_compact",
    "write_json",
]

_RUN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-z][a-z-]*(?:-[A-Za-z0-9_]+)?-[0-9a-f]{4}")
_LABEL_RE = re.compile(r"[A-Za-z0-9_]{1,16}")


class RunError(ValueError):
    """A run directory is missing, malformed, or not a run directory."""


def utc_compact(epoch: Optional[float] = None) -> str:
    """``YYYYMMDDTHHMMSSZ`` (INTERFACES 0)."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(time.time() if epoch is None else epoch))


def iso_now(epoch: Optional[float] = None) -> str:
    """ISO-8601 UTC with ``Z``."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if epoch is None else epoch))


def new_run_id(command: str, wave: Optional[str] = None) -> str:
    """A new run id; ``wave`` (``W1`` ...) must match ``[A-Za-z0-9_]{1,16}``."""
    if not re.fullmatch(r"[a-z][a-z-]*", command or ""):
        raise RunError("invalid command name %r" % (command,))
    parts = [utc_compact(), command]
    if wave:
        if not _LABEL_RE.fullmatch(wave):
            raise RunError("--wave must match [A-Za-z0-9_]{1,16}, got %r" % (wave,))
        parts.append(wave)
    parts.append(secrets.token_hex(2))
    return "-".join(parts)


def write_json(path: Path, obj: Any) -> None:
    """Write ``obj`` as indented JSON to ``path`` atomically (temporary file, then rename), mode 0600."""
    path = Path(path)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(obj, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(str(tmp), str(path))
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise


def read_json(path: Path) -> Any:
    """Read a JSON file; :class:`RunError` when it is missing or malformed."""
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        raise RunError("%s: %s" % (path, exc)) from None


def read_journal(path: Path) -> List[Dict[str, Any]]:
    """All records of a ``journal.jsonl`` (an empty list when the file does not exist)."""
    path = Path(path)
    if not path.exists():
        return []
    records = []
    with open(str(path), "r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except ValueError as exc:
                raise RunError("%s:%d: malformed journal record: %s" % (path, number, exc)) from None
    return records


class Journal:
    """The append-only ``journal.jsonl`` of a run.

    Every record is ``{"seq": N, "t": ISO, "event": NAME, ...fields}``. Events written by the deploy tool:

    ==============  ==========================================================================================
    ``run``         start: command, run id, tool version, operator, release, selection summary
    ``preflight``   the checks of step 1 (ticket, release, local tag, trust list)
    ``session``     one per ssh (or local) session: round, kind, host, login, mode, accounts, jump, reach,
                    ssh exit status, timed_out, seconds, per-account frame statuses
    ``discovery``   one per host: reach, access mode and login used, accounts seen
    ``plan``        plan summary (the plan itself is ``plan.json``)
    ``step``        one per target and step (``pre-state``, ``install``, ``verify``, ``member-verify``,
                    ``split``, ``sandbox``, ``uninstall``, ``disable``, ``enable``, ``rollback``):
                    target, domain, access, outcome, code, detail, and ``before``/``after`` states
    ``decision``    canary decision (go, no-go, rollback)
    ``end``         exit code and summary
    ==============  ==========================================================================================

    :param replay: number records from 1 and skip those the file already holds (``ingest``);
        otherwise continue the numbering after the existing records (a new segment, ``--resume``).
    """

    def __init__(self, path: Path, *, replay: bool = False) -> None:
        self.path = Path(path)
        self._recorded = read_journal(self.path)
        self.existing = len(self._recorded)
        self.replay = replay
        self.seq = 0 if replay else self.existing
        self.records: List[Dict[str, Any]] = []

    @property
    def replaying(self) -> bool:
        """True when the next record to be written is already in the file (replay mode only)."""
        return self.replay and self.seq < self.existing

    def write(self, event: str, **fields: Any) -> Dict[str, Any]:
        """Record one event and return the record (also kept in ``records``).

        In replay mode a record that the file already holds is not written again: the recorded one is returned
        (so a decision recorded earlier, such as a confirmation, is reused). A different event name at that
        position means the deploy logic took another path than the recorded run: :class:`RunError`.
        """
        self.seq += 1
        record: Dict[str, Any] = {"seq": self.seq, "t": iso_now(), "event": event}
        record.update(fields)
        if self.replay and self.seq <= self.existing:
            old = self._recorded[self.seq - 1]
            if old.get("event") != event:
                raise RunError("journal replay diverged at record %d: recorded %r, now %r"
                               % (self.seq, old.get("event"), event))
            self.records.append(old)
            return old
        self.records.append(record)
        line = json.dumps(record, sort_keys=True, default=_default) + "\n"
        fd = os.open(str(self.path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)
        return record


def _default(obj: Any) -> Any:
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (set, frozenset, tuple)):
        return sorted(obj) if isinstance(obj, (set, frozenset)) else list(obj)
    raise TypeError("not JSON serialisable: %r" % (obj,))


class RunDir:
    """One run directory (see the module documentation for its files)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.id = self.path.name

    # -- creation and lookup ------------------------------------------------------------------------------
    @classmethod
    def create(cls, runs_dir: Path, command: str, wave: Optional[str] = None) -> "RunDir":
        """Create ``<runs_dir>/<new id>/`` (and ``runs_dir``) with mode 0700."""
        runs_dir = Path(os.path.abspath(os.path.expanduser(str(runs_dir))))
        os.makedirs(str(runs_dir), mode=0o700, exist_ok=True)
        for _attempt in range(20):
            run_id = new_run_id(command, wave)
            path = runs_dir / run_id
            try:
                os.mkdir(str(path), 0o700)
            except FileExistsError:
                continue
            os.chmod(str(path), 0o700)
            return cls(path)
        raise RunError("cannot create a new run directory in %s" % runs_dir)

    @classmethod
    def open(cls, ref: str, runs_dir: Path) -> "RunDir":
        """Open a run by id (looked up in ``runs_dir``) or by directory path."""
        candidates = [Path(ref)]
        if "/" not in ref:
            candidates.insert(0, Path(os.path.expanduser(str(runs_dir))) / ref)
        for path in candidates:
            if (path / "meta.json").is_file():
                return cls(Path(os.path.abspath(str(path))))
        raise RunError("no run %r (looked in %s)" % (ref, ", ".join(str(p) for p in candidates)))

    @staticmethod
    def valid_id(run_id: str) -> bool:
        """True for a well-formed run id."""
        return bool(_RUN_ID_RE.fullmatch(run_id or ""))

    # -- files ---------------------------------------------------------------------------------------------
    def file(self, name: str) -> Path:
        return self.path / name

    @property
    def journal_path(self) -> Path:
        return self.path / "journal.jsonl"

    def journal(self, *, replay: bool = False) -> Journal:
        return Journal(self.journal_path, replay=replay)

    def records(self) -> List[Dict[str, Any]]:
        return read_journal(self.journal_path)

    def write(self, name: str, obj: Any) -> Path:
        path = self.path / name
        write_json(path, obj)
        return path

    def read(self, name: str) -> Any:
        return read_json(self.path / name)

    def has(self, name: str) -> bool:
        return (self.path / name).exists()

    def write_bytes(self, name: str, data: bytes) -> Path:
        path = self.path / name
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        return path

    def read_bytes(self, name: str) -> bytes:
        return (self.path / name).read_bytes()

    def rounds_dir(self) -> Path:
        path = self.path / "rounds"
        os.makedirs(str(path), mode=0o700, exist_ok=True)
        return path

    def round_dirs(self) -> Iterator[Path]:
        """Existing round directories in order."""
        path = self.path / "rounds"
        if path.is_dir():
            for child in sorted(path.iterdir()):
                if child.is_dir():
                    yield child
