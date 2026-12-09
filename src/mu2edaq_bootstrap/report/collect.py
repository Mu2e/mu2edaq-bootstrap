"""Collection: stage ``status``, run the report payload on every target, turn the frames into observations.

**Staging.** :func:`stage_tree` packs the status implementation (``VERSION``, ``runtime/``, ``home/``, ``ssh/``,
``config/``, ``keys/`` and ``share/`` without ``share/report`` and ``share/schema``) of ``--source`` (default:
this checkout) into a deterministic gzip tar. Every payload carries it, so each target runs *this* status
(``/bin/sh $MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles status --json --source $MU2EDAQ_PAYLOAD_TREE
--no-network``, INTERFACES 14.3), whatever is installed there, and never-installed homes answer too.

**Sessions** (DESIGN C.1/C.2: same selection, access and precedence rules as deploy). For each host the access
modes come from ``access.access_order``; the next mode is tried only after ``auth_denied``.

- *root* mode: one session as root runs the account script for every pending account through ``runuser``;
  the payload reports absent accounts itself (exit 100). A root path that cannot be used (reserved 103 no
  ``runuser``, 104 not uid 0) moves the accounts to the next mode, like ``auth_denied`` (deploy does the same).
  ``config/fleet.yaml`` orders ``[root, login]`` for mgr and mc1-worker (user decision 2026-12-09), so a
  multi-account host costs one connection.
- *login* mode, more than one pending account: first a **probe** session as one of ``probe_accounts``
  (``mu2edaq``, ``mu2eshift``): it collects that account if it is a target and lists which of the other accounts
  exist (``getent``), so absent accounts cost no failed login (DESIGN C.1 discovery). A host the probe cannot
  reach at all (timeout, dead jump, dns, refused) is not tried again: every target of that host gets that reach.
  Then one session per existing account, logged in as that account.
- *login* mode, one pending account: that account's own session.

Every session goes through the bounded executor (``Limits.from_settings``: total, per jump host, per host) with
the per-run ssh_config of ``sshcmd.write_ssh_config``, and one ``executor.Pacer`` for the whole collection
(``Pacing.from_settings``): at most ``connect_rate_per_host`` new connections per host per
``connect_rate_window_s``, the probe included; a refusal by a host that accepted a connection before is
``throttled`` and retried after ``throttle_backoff_s`` (at most ``throttle_retries`` times). Each throttled attempt
is recorded as an attempt with reach ``throttled`` (rule ``I_THROTTLED``); a target whose attempts were all
throttled ends with reach ``throttled`` (``E_UNREACHABLE``). Throttling never moves a target to the next access
mode. ``classify.JumpLedger`` re-attributes ``jump_down`` through a jump hop that is proven to work to the target
(``refused``). Since contract 1.7 the pacer keeps its window in the pacing state shared with deploy and earlier
runs (``pacing_state``), counts a session through a jump host without a live ControlMaster as a new connection to
the jump host (``sshcmd.MasterProbe``), and judges a connect timeout on a host (or its jump host) that accepted a
connection within the window as ``throttled`` too (executor module documentation).

``--local`` runs the same payload on this machine through ``/bin/sh -s`` (login mode as the current user, root
mode as root).

The account script (``share/report/collect.sh``) prints ``@@facts``, ``@@exists`` and ``@@status rc=N`` sections;
:func:`parse_body` reads them. Status documents pass through ``redact.Redactor.status`` before they are stored.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ..access import access_order, jump_login, may_fall_back
from ..classify import JumpLedger
from ..executor import Interrupted, Limits, Pacer, Pacing, Task, TaskResult, run_tasks
from ..inventory import Host, Inventory
from ..pacing_state import open_state
from ..payload import (
    RC_ABSENT,
    RC_NO_RUNUSER,
    RC_NOT_ROOT,
    RC_REASONS,
    RC_SETUP,
    RC_WRONG_LOGIN,
    AccountResult,
    build_payload,
    new_nonce,
    parse_output,
)
from ..sshcmd import MasterProbe, ssh_argv
from .model import SCHEMA_STATUS, STATUS_KEYS, Attempt, HostInfo, Target, utc_iso
from .redact import Redactor

__all__ = [
    "CollectOptions",
    "Collector",
    "STAGED_ITEMS",
    "SessionFn",
    "account_script",
    "host_info",
    "parse_body",
    "stage_tree",
]

#: Top-level items of the source tree that are staged (``share`` minus ``share/report`` and ``share/schema``).
STAGED_ITEMS = ("VERSION", "runtime", "home", "ssh", "config", "keys", "share")
_STAGE_EXCLUDE = ("share/report", "share/schema")
_JUNK = {".DS_Store", "__pycache__", ".git", ".gitkeep"}
_JUNK_SUFFIXES = ("~", ".pyc", ".pyo", ".swp", ".swo", ".orig", ".rej")
#: Refuse to stage more than this many bytes (uncompressed): a wrong --source must not ship a huge tree.
MAX_STAGE_BYTES = 32 * 1024 * 1024
_SHARE_REPORT = Path(__file__).resolve().parents[3] / "share" / "report"
_ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
#: Exit status of the account script when ``timeout -k 10`` killed it on the target.
RC_REMOTE_TIMEOUT = 124

#: Test seam: ``fn(host, mode, login, accounts, payload_args, nonce, payload) -> (rc, stdout, stderr)`` replaces
#: the ssh command of a session (the executor calls it in a worker thread).
SessionFn = Callable[[Host, str, str, Sequence[str], Sequence[str], str, bytes], Tuple[int, str, str]]


def account_script() -> str:
    """The text of ``share/report/collect.sh``."""
    return (_SHARE_REPORT / "collect.sh").read_text(encoding="utf-8")


def stage_tree(source: Path) -> Tuple[bytes, Dict[str, Any]]:
    """Pack the status implementation of ``source`` into a deterministic gzip tar.

    Only regular files (symlinks are followed when they stay inside ``source``) and their directories; owner
    root/root, mode 0644 or 0755 (executable bit kept), mtime 0. Returns ``(tar_bytes, info)`` with
    ``info = {path, version, files, sha256}`` (``sha256`` of the uncompressed tar).

    :raises ValueError: when ``source`` has no ``runtime/`` directory or the tree is too large.
    """
    source = Path(source).resolve()
    if not (source / "runtime").is_dir():
        raise ValueError("%s has no runtime/ directory: not a mu2edaq-bootstrap tree" % source)
    files: List[Tuple[str, Path]] = []
    for item in STAGED_ITEMS:
        top = source / item
        if top.is_file():
            files.append((item, top))
            continue
        if not top.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(str(top)):
            rel_dir = Path(dirpath).relative_to(source).as_posix()
            dirnames[:] = sorted(d for d in dirnames if not _junk(d) and
                                 "%s/%s" % (rel_dir, d) not in _STAGE_EXCLUDE)
            for name in sorted(filenames):
                if _junk(name):
                    continue
                path = Path(dirpath) / name
                real = path.resolve()
                if not real.is_file() or not str(real).startswith(str(source) + os.sep):
                    continue
                files.append(("%s/%s" % (rel_dir, name), path))
    files.sort(key=lambda item: item[0].encode())
    raw = io.BytesIO()
    total = 0
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        dirs_done = set()
        for rel, path in files:
            parts = rel.split("/")[:-1]
            for depth in range(1, len(parts) + 1):
                d = "/".join(parts[:depth])
                if d not in dirs_done:
                    dirs_done.add(d)
                    info = tarfile.TarInfo(d)
                    info.type = tarfile.DIRTYPE
                    _normalize(info, 0o755)
                    tar.addfile(info)
            data = path.read_bytes()
            total += len(data)
            if total > MAX_STAGE_BYTES:
                raise ValueError("%s: the staged tree is larger than %d bytes" % (source, MAX_STAGE_BYTES))
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            _normalize(info, 0o755 if os.access(str(path), os.X_OK) else 0o644)
            tar.addfile(info, io.BytesIO(data))
    tar_bytes = raw.getvalue()
    version = None
    try:
        version = (source / "VERSION").read_text(encoding="utf-8").strip() or None
    except OSError:
        pass
    packed = gzip.compress(tar_bytes, mtime=0)
    return packed, {"path": str(source), "version": version, "files": len(files),
                    "sha256": hashlib.sha256(tar_bytes).hexdigest()}


def _normalize(info: tarfile.TarInfo, mode: int) -> None:
    info.mode = mode
    info.mtime = 0
    info.uid = info.gid = 0
    info.uname = info.gname = "root"


def _junk(name: str) -> bool:
    return name in _JUNK or name.startswith(".#") or name.endswith(_JUNK_SUFFIXES)


def parse_body(body: str) -> Dict[str, Any]:
    """Parse the account script's stdout.

    Returns ``{"marker": bool, "facts": {..}, "exists": {acct: (state, home, shell)} | None, "status_rc": int |
    None, "status_text": str | None}``; ``state`` is ``"1"``, ``"0"`` or ``"?"``.
    """
    out: Dict[str, Any] = {"marker": False, "facts": {}, "exists": None, "status_rc": None, "status_text": None}
    lines = body.split("\n")
    section = ""
    status_lines: List[str] = []
    end_index = None
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].rstrip("\r") == "@@end":
            end_index = index
            break
    for index, raw in enumerate(lines):
        line = raw.rstrip("\r")
        if section == "status":
            if index == end_index:
                section = "end"
                continue
            status_lines.append(raw)
            continue
        if line == "@@mu2edaq-report 1":
            out["marker"] = True
            continue
        if line == "@@facts":
            section = "facts"
            continue
        if line == "@@exists":
            section = "exists"
            out["exists"] = {}
            continue
        match = re.fullmatch(r"@@status rc=(-?[0-9]+)", line)
        if match:
            section = "status"
            out["status_rc"] = int(match.group(1))
            continue
        if line == "@@end":
            section = "end"
            continue
        if section == "facts" and "=" in line:
            key, _sep, value = line.partition("=")
            out["facts"][key.strip()] = value.strip()
        elif section == "exists" and line:
            fields = line.split("\t")
            if _ACCOUNT_RE.fullmatch(fields[0]) and len(fields) >= 2 and fields[1] in ("0", "1", "?"):
                home = fields[2] if len(fields) > 2 else ""
                shell = fields[3] if len(fields) > 3 else ""
                out["exists"][fields[0]] = (fields[1], home, shell)
    if out["status_rc"] is not None:
        out["status_text"] = "\n".join(status_lines).strip()
    return out


def host_info(host: Host) -> HostInfo:
    """The model's view of an inventory host."""
    return HostInfo(fqdn=host.fqdn, short=host.short, host_class=host.host_class, groups=tuple(host.groups),
                    jump=host.jump, jump_user=host.jump_user)


@dataclass
class CollectOptions:
    """Collection parameters.

    :ivar checks: enabled check names (``network``, ``keytab-kinit`` and ``ssh-probe`` change the account script).
    :ivar timeout: seconds per account on the target (remote ``timeout -k 10``) and the basis of session timeouts.
    :ivar connect_timeout: ssh ConnectTimeout, added to every session timeout.
    :ivar operator_principal: passed to status as ``--operator-principal`` (never stored in any output).
    :ivar vault_addr: Vault address for the host health probe (``network``).
    :ivar github_url: release repository for the host reachability probe (``network``).
    :ivar realm: Kerberos realm (``keytab-kinit``).
    :ivar ssh_probe_dests: destinations of the ``ssh-probe`` check.
    :ivar probe_accounts: login accounts used for the existence probe (settings ``probe_accounts``).
    """

    checks: Tuple[str, ...] = ()
    timeout: int = 60
    connect_timeout: int = 15
    operator_principal: Optional[str] = None
    vault_addr: Optional[str] = None
    github_url: Optional[str] = None
    realm: str = "FNAL.GOV"
    ssh_probe_dests: Tuple[str, ...] = ()
    probe_accounts: Tuple[str, ...] = ("mu2edaq", "mu2eshift")

    def script_args(self, facts_account: Optional[str], exists: Sequence[str] = (),
                    skip_status: bool = False) -> List[str]:
        args = ["--checks", ",".join(self.checks), "--probe-timeout", str(min(max(self.connect_timeout, 1), 30)),
                "--realm", self.realm]
        if facts_account:
            args += ["--facts-account", facts_account]
        if self.vault_addr:
            args += ["--vault-addr", self.vault_addr]
        if self.github_url:
            args += ["--github-url", self.github_url]
        if self.operator_principal:
            args += ["--operator-principal", self.operator_principal]
        if exists:
            args += ["--exists", ",".join(exists)]
        if skip_status:
            args.append("--skip-status")
        for dest in self.ssh_probe_dests:
            args += ["--ssh-probe", dest]
        return args


@dataclass
class _HostState:
    host: Host
    accounts: List[str]
    order: Tuple[str, ...]
    mode_index: int = 0
    pending: List[str] = field(default_factory=list)
    exists: Optional[Dict[str, Tuple[str, str, str]]] = None
    probe_index: int = 0
    probing_done: bool = False
    denied: List[str] = field(default_factory=list)


@dataclass
class _Session:
    host_state: _HostState
    kind: str  # probe | login | root
    mode: str
    login: str
    accounts: List[str]
    nonce: str


#: Facts that describe the host rather than the account (copied to every target of the host).
HOST_FACT_PREFIXES = ("os", "kernel", "tool.", "krb5.", "vault.", "github", "hostname")


class Collector(object):
    """Runs the report payload on targets and fills :class:`~mu2edaq_bootstrap.report.model.Target` objects.

    :param targets: ``Target`` objects to fill (host, account, kind and expected already set).
    :param inv_hosts: FQDN -> inventory :class:`~mu2edaq_bootstrap.inventory.Host` for every target host.
    :param settings: fleet settings (access, access_order, jump_user, limits).
    :param opts: :class:`CollectOptions`.
    :param tree: the staged tree (:func:`stage_tree`).
    :param redactor: applied to every status document, error and stderr tail.
    :param ssh_config: the per-run ssh_config (``sshcmd.write_ssh_config``); unused with ``session_fn``.
    :param run_id: recorded in every target's ``collector``.
    :param session_fn: replaces the ssh command of every session (``--local``, and tests; see :data:`SessionFn`).
    :param via: ``ssh`` or ``local``, recorded in every target's ``collector``.
    :param progress: called with a one-line message per finished session (and per pacing hold or throttle).
    :param pacer: the run's :class:`~mu2edaq_bootstrap.executor.Pacer`; default one from ``settings`` (with the
        pacing state of ``settings.pacing_state`` and the jump-host master probe of ``ssh_config``), none for
        ``via="local"`` (no connection is made).
    """

    def __init__(self, targets: Sequence[Target], inv_hosts: Mapping[str, Host], settings: Any,
                 opts: CollectOptions, tree: bytes, redactor: Redactor, ssh_config: Optional[Path] = None,
                 run_id: Optional[str] = None, session_fn: Optional[SessionFn] = None, via: str = "ssh",
                 progress: Optional[Callable[[str], None]] = None, pacer: Optional[Pacer] = None) -> None:
        self.settings = settings
        self.opts = opts
        self.tree = tree
        self.redactor = redactor
        self.ssh_config = ssh_config
        self.run_id = run_id
        self.session_fn = session_fn
        self.via = via
        self.progress = progress
        if pacer is None and via != "local":
            self.state = open_state(settings) if session_fn is None else None
            probe = MasterProbe(ssh_config).alive if ssh_config is not None and session_fn is None else None
            pacer = Pacer(Pacing.from_settings(settings), state=self.state, jump_live=probe,
                          owner="report:%s" % (run_id or os.getpid()))
        else:
            self.state = None
        self.pacer = pacer
        #: Sessions with a throttled attempt, and those whose every attempt was throttled.
        self.throttled_sessions = 0
        self.throttled_final = 0
        self.script = account_script()
        self.ledger = JumpLedger()
        self.warnings: List[str] = []
        self.interrupted = False
        self.host_facts: Dict[str, Dict[str, str]] = {}
        self.by_key: Dict[Tuple[str, str], Target] = {(t.host.fqdn, t.account): t for t in targets}
        self.hosts: Dict[str, _HostState] = {}
        for t in targets:
            state = self.hosts.get(t.host.fqdn)
            if state is None:
                host = inv_hosts[t.host.fqdn]
                state = self.hosts[t.host.fqdn] = _HostState(host=host, accounts=[], order=access_order(host, settings))
            state.accounts.append(t.account)
            state.pending.append(t.account)
        # The jump hosts of this selection: a session TO one of them counts against its per_jump cap
        # as well (deploy's Payloads.cap_jump), so hops through it plus logins to it stay inside the
        # gateway's sshd MaxStartups (INTERFACES 14.3: per_jump <= 8).
        self.jumps = {state.host.jump for state in self.hosts.values() if state.host.jump}

    # -- driver ---------------------------------------------------------------------------------------------------
    def run(self) -> None:
        """Collect every target; afterwards every target has its final ``reach``."""
        for state in self.hosts.values():
            if not state.order:
                for account in list(state.pending):
                    self._finish(state, account, reach="skipped", error="no access path: access_order lists no mode "
                                 "for host class %s" % (state.host.host_class or "?"))
        while True:
            sessions: List[_Session] = []
            for state in self.hosts.values():
                sessions.extend(self._plan(state))
            if not sessions:
                break
            results = self._execute(sessions)
            if results is None:
                break
            touched: Dict[str, _HostState] = {}
            for session, result in results:
                self._absorb(session, result)
                if session.kind != "probe":
                    touched[session.host_state.host.fqdn] = session.host_state
            for state in touched.values():
                if state.pending:  # every account still pending was denied in this mode
                    self._advance_mode(state)
        if self.state is not None:
            self.warnings.extend("pacing state: %s" % w for w in self.state.warnings)
            if self.state.error:
                self.warnings.append("pacing state: %s; pacing counted this run's connections only" % self.state.error)
        if self.throttled_sessions and self.pacer is not None:
            self.warnings.append(
                "%d session(s) met a host's new-connection rate limit (throttled) and were retried after %s s; %d "
                "gave up after %d retries. Fewer connections: --access root for hosts with many accounts (mgr, "
                "mc1-worker); slower pacing: --connect-rate-per-host / --connect-rate-window-s"
                % (self.throttled_sessions, _num(self.pacer.pacing.backoff), self.throttled_final,
                   self.pacer.pacing.retries))
        for (fqdn, _account), t in self.by_key.items():
            if t.reach == "jump_down":
                host = self.hosts[fqdn].host
                t.reach = self.ledger.attribute(host.jump, jump_login(host, self.settings), t.reach)
            facts = self.host_facts.get(fqdn)
            if facts and (t.status is not None or t.facts):
                merged = dict(facts)
                merged.update(t.facts)
                t.facts = merged

    def _plan(self, state: _HostState) -> List[_Session]:
        if not state.pending or state.mode_index >= len(state.order):
            return []
        mode = state.order[state.mode_index]
        if mode == "root":
            return [_Session(state, "root", "root", "root", list(state.pending), new_nonce())]
        if not state.probing_done and len(state.pending) > 1:
            probes = [p for p in self.opts.probe_accounts if _ACCOUNT_RE.fullmatch(p)]
            if state.probe_index < len(probes):
                probe = probes[state.probe_index]
                return [_Session(state, "probe", "login", probe, [probe], new_nonce())]
            state.probing_done = True
        logins = [a for a in state.pending if a not in state.denied]
        if not logins:  # every pending account was already denied while probing
            if self._advance_mode(state):
                return self._plan(state)
            return []
        return [_Session(state, "login", "login", account, [account], new_nonce()) for account in logins]

    def _advance_mode(self, state: _HostState) -> bool:
        """Next access mode for the pending (denied) accounts; False (and finished as denied) when none is left."""
        state.mode_index += 1
        state.denied = []
        if state.mode_index < len(state.order):
            return True
        for account in list(state.pending):
            self._finish(state, account, reach="auth_denied")
        return False

    def _execute(self, sessions: List[_Session]) -> Optional[List[Tuple[_Session, TaskResult]]]:
        tasks = [self._task(index, session) for index, session in enumerate(sessions)]
        limits = Limits.from_settings(self.settings)

        def done(result: TaskResult) -> None:
            if self.progress is not None:
                session = sessions[result.task.meta["index"]]
                self.progress("%s %s@%s: %s" % (session.kind, session.login, session.host_state.host.fqdn,
                                                result.reach))

        def hold(task: Task, seconds: float) -> None:
            if self.progress is not None and self.pacer is not None:
                blocker = self.pacer.blocker or task.host
                what = "" if blocker == task.host else " (jump host %s)" % blocker
                self.progress("pacing: %s waits %.0f s%s (%s)" % (task.key, seconds + 0.5, what,
                                                                   self.pacer.pacing.describe()))

        def throttled(result: TaskResult, retry: int, backoff: float) -> None:
            if self.progress is not None and self.pacer is not None:
                how = "connect timeout" if result.raw_reach == "timeout" else "refused"
                self.progress("throttled: %s: %s by %s after an accepted connection (rate limit); retry %d of %d in "
                              "%.0f s" % (result.key, how, result.throttle_on or result.task.host, retry,
                                          self.pacer.pacing.retries, backoff))

        try:
            results = run_tasks(tasks, limits, float(self.opts.timeout + self.opts.connect_timeout + 15),
                                on_done=done, pacer=self.pacer, on_hold=hold, on_throttle=throttled)
        except Interrupted as exc:
            self.interrupted = True
            self.warnings.append("interrupted: unfinished sessions were cancelled")
            for result in exc.results:
                self._absorb(sessions[result.task.meta["index"]], result, final=True)
            for state in self.hosts.values():
                for account in list(state.pending):
                    self._finish(state, account, reach="error", error="interrupted before collection")
            return None
        return [(sessions[r.task.meta["index"]], r) for r in results]

    def _task(self, index: int, session: _Session) -> Task:
        state = session.host_state
        host = state.host
        if session.kind == "probe":
            others = [a for a in state.pending if a != session.login]
            args = self.opts.script_args(session.login, exists=others, skip_status=session.login not in state.pending)
        else:
            preferred = [a for a in session.accounts if a in self.opts.probe_accounts]
            args = self.opts.script_args((preferred or session.accounts)[0])
        payload = build_payload("status", nonce=session.nonce, accounts=session.accounts, mode=session.mode,
                                tree_tar=self.tree, args=args, script=self.script,
                                account_timeout=max(1, int(self.opts.timeout)))
        timeout = float(self.opts.timeout * len(session.accounts) + self.opts.connect_timeout + 15)
        key = "%s:%s@%s" % (session.kind, session.login, host.fqdn)
        meta = {"index": index}
        if self.session_fn is not None:
            fn = self.session_fn

            def call(task: Task, limit: float, cancel: Any, _s: _Session = session, _a: List[str] = args,
                     _p: bytes = payload) -> Tuple[int, str, str]:
                return fn(_s.host_state.host, _s.mode, _s.login, _s.accounts, _a, _s.nonce, _p)

            return Task(key=key, host=host.fqdn, jump=self._cap_jump(host), timeout=timeout, fn=call, meta=meta,
                        jump_user=jump_login(host, self.settings) if host.jump else None)
        if self.ssh_config is None:
            raise ValueError("Collector needs ssh_config (or session_fn)")
        argv = ssh_argv(self.ssh_config, host, session.login, jump_login(host, self.settings))
        return Task(key=key, argv=argv, stdin=payload, host=host.fqdn, jump=self._cap_jump(host), timeout=timeout,
                    meta=meta, jump_user=jump_login(host, self.settings) if host.jump else None)

    def _cap_jump(self, host: Host) -> Optional[str]:
        """The jump host whose per_jump cap a session to ``host`` counts against."""
        if host.jump:
            return host.jump
        return host.fqdn if host.fqdn in self.jumps else None

    # -- results ----------------------------------------------------------------------------------------------
    def _absorb(self, session: _Session, result: TaskResult, final: bool = False) -> None:
        state = session.host_state
        host = state.host
        reach = result.reach
        if host.jump:
            self.ledger.observe(host.jump, jump_login(host, self.settings), reach)
        else:
            self.ledger.observe_direct(host.fqdn, session.login, reach)
        attempt = Attempt(mode=session.mode, login=session.login, reach=reach, rc=result.rc,
                          secs=round(result.elapsed, 3))
        throttles = [Attempt(session.mode, session.login, "throttled", a.rc, round(a.elapsed, 3))
                     for a in result.throttles]
        if result.throttle_count:
            self.throttled_sessions += 1
            self.throttled_final += 1 if result.throttled else 0
        frames = parse_output(result.stdout, session.nonce) if reach == "ok" else {}
        if session.kind == "probe":
            self._absorb_probe(session, result, attempt, frames, final, throttles)
            return
        for account in session.accounts:
            if account not in state.pending:
                continue
            target = self.by_key[(host.fqdn, account)]
            target.attempts.extend(Attempt(a.mode, a.login, a.reach, a.rc, a.secs) for a in throttles)
            target.attempts.append(Attempt(attempt.mode, attempt.login, reach, attempt.rc, attempt.secs))
            frame = frames.get(account)
            if reach == "ok" and session.mode == "root" and frame is not None and frame.complete and \
                    frame.rc in (RC_NO_RUNUSER, RC_NOT_ROOT) and not final and state.mode_index + 1 < len(state.order):
                continue  # the root path cannot be used here: the round's end moves it to the next access mode
            if reach == "ok":
                self._from_frame(state, account, frame, session.mode, result)
            elif may_fall_back(reach) and not final and state.mode_index + 1 < len(state.order):
                continue  # stays pending; the round's end moves it to the next access mode
            else:
                self._finish(state, account, reach=reach, error=_ssh_error(result) if reach == "error" else None)

    def _absorb_probe(self, session: _Session, result: TaskResult, attempt: Attempt,
                      frames: Dict[str, AccountResult], final: bool, throttles: Sequence[Attempt] = ()) -> None:
        state = session.host_state
        probe = session.login
        is_target = probe in state.pending
        if is_target:
            self.by_key[(state.host.fqdn, probe)].attempts.extend(throttles)
            self.by_key[(state.host.fqdn, probe)].attempts.append(attempt)
        reach = attempt.reach
        if reach == "ok":
            state.probing_done = True
            frame = frames.get(probe)
            parsed = parse_body(frame.body) if frame is not None and frame.complete else None
            if parsed is not None:
                self._note_host_facts(state, parsed["facts"])
            if parsed is not None and parsed["exists"] is not None:
                state.exists = parsed["exists"]
                for account in list(state.pending):
                    known = state.exists.get(account)
                    if account == probe or known is None or known[0] != "0":
                        continue
                    t = self.by_key[(state.host.fqdn, account)]
                    if t.expected:
                        # The probe account's session ran that account's rc files before the script, so its
                        # word is a hint only: an account accounts.yaml expects here gets its own login (an
                        # absent one is then denied: coverage incomplete, never an info; fleet-tools-5).
                        continue
                    t.attempts.append(Attempt("login", probe, "ok", attempt.rc, attempt.secs))
                    self._finish(state, account, reach="ok", absent=True, mode="login")
            if is_target:
                self._from_frame(state, probe, frame, "login", result)
            return
        if may_fall_back(reach) and not final:
            if is_target:
                state.denied.append(probe)
            state.probe_index += 1
            return  # the next probe account, or one login per account
        # the host itself is not reachable: every pending target shares the outcome of the probe
        error = _ssh_error(result) if reach == "error" else None
        for account in list(state.pending):
            if account != probe:
                t = self.by_key[(state.host.fqdn, account)]
                t.attempts.extend(Attempt(a.mode, probe, a.reach, a.rc, a.secs) for a in throttles)
                t.attempts.append(Attempt(attempt.mode, probe, reach, attempt.rc, attempt.secs))
            self._finish(state, account, reach=reach, error=error)

    def _note_host_facts(self, state: _HostState, facts: Mapping[str, str]) -> None:
        host_part = {k: v for k, v in facts.items() if k.startswith(HOST_FACT_PREFIXES)}
        if "os" in host_part and state.host.fqdn not in self.host_facts:
            self.host_facts[state.host.fqdn] = {k: self.redactor.text(v) for k, v in host_part.items()}

    def _from_frame(self, state: _HostState, account: str, frame: Optional[AccountResult], mode: str,
                    result: TaskResult) -> None:
        t = self.by_key[(state.host.fqdn, account)]
        t.mode = mode
        if frame is None:
            rc = result.rc
            why = "the payload printed no frame for %s (payload exit %s%s)" % (
                account, rc, ": not decoded" if rc == 4 else "")
            self._finish(state, account, reach="ok", error=why, mode=mode)
            return
        t.payload_rc = frame.rc
        t.stderr = self._tail(frame.stderr)
        if not frame.complete:
            self._finish(state, account, reach="ok", error="the frame of %s ended early (output cut)" % account,
                         mode=mode)
            return
        if frame.rc == RC_ABSENT:
            self._finish(state, account, reach="ok", absent=True, mode=mode)
            return
        if frame.rc in (RC_WRONG_LOGIN, RC_NO_RUNUSER, RC_NOT_ROOT):
            self._finish(state, account, reach="error", mode=mode,
                         error="%s path: %s" % (mode, RC_REASONS.get(frame.rc, "rc %s" % frame.rc)))
            return
        if frame.rc == RC_SETUP:
            self._finish(state, account, reach="ok", mode=mode,
                         error="payload setup failed: %s" % (self._tail(frame.stderr, 1) or "?"))
            return
        if frame.rc == RC_REMOTE_TIMEOUT:
            self._finish(state, account, reach="ok", mode=mode,
                         error="the account script timed out on the host after %ss" % self.opts.timeout)
            return
        parsed = parse_body(frame.body)
        self._note_host_facts(state, parsed["facts"])
        t.facts = {k: self.redactor.text(v) for k, v in parsed["facts"].items()
                   if k != "account" and not k.startswith(HOST_FACT_PREFIXES)}
        if not parsed["marker"]:
            self._finish(state, account, reach="ok", mode=mode,
                         error="the account script printed no report (exit %s)" % frame.rc)
            return
        doc, problem = _load_status(parsed["status_text"], parsed["status_rc"])
        t.status_rc = parsed["status_rc"]
        if doc is None:
            self._finish(state, account, reach="ok", mode=mode, error=problem)
            return
        missing = [k for k in STATUS_KEYS if k not in doc]
        if missing:
            self.warnings.append("%s@%s: status lacks key(s) %s" % (account, state.host.fqdn, ", ".join(missing)))
        t.status = self.redactor.status(doc)
        t.collected_at = doc.get("collected_at") if isinstance(doc.get("collected_at"), str) else utc_iso()
        self._finish(state, account, reach="ok", mode=mode)

    def _finish(self, state: _HostState, account: str, reach: str, error: Optional[str] = None,
                absent: bool = False, mode: Optional[str] = None) -> None:
        t = self.by_key[(state.host.fqdn, account)]
        t.reach = reach
        t.absent = t.absent or absent
        if error:
            t.error = self.redactor.text(error)
        if mode:
            t.mode = mode
        t.via = self.via
        t.run = self.run_id
        if t.collected_at is None and (t.status is not None or t.absent):
            t.collected_at = utc_iso()
        if account in state.pending:
            state.pending.remove(account)

    def _tail(self, text: str, lines: int = 3) -> str:
        kept = [line.strip() for line in (text or "").splitlines() if line.strip()][-lines:]
        return self.redactor.text(" | ".join(kept))[:500]


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _load_status(text: Optional[str], rc: Optional[int]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if rc is None:
        return None, "the account script did not run status"
    if rc == 127 and not text:
        return None, "the staged tree has no runtime/bin/mu2edaq-dotfiles"
    if not text:
        return None, "mu2edaq-dotfiles status printed nothing (exit %s)" % rc
    try:
        doc = json.loads(text)
    except ValueError:
        return None, "mu2edaq-dotfiles status printed invalid JSON (exit %s)" % rc
    if not isinstance(doc, dict):
        return None, "mu2edaq-dotfiles status printed JSON that is not an object (exit %s)" % rc
    if doc.get("schema") != SCHEMA_STATUS:
        return None, "unsupported status schema %r (expected %s)" % (doc.get("schema"), SCHEMA_STATUS)
    return doc, None


def _ssh_error(result: TaskResult) -> str:
    if result.cancelled:
        return "cancelled"
    if result.error:
        return result.error
    lines = [line.strip() for line in (result.stderr or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else "ssh exit %s" % result.rc


def local_session(timeout_s: float) -> SessionFn:
    """A :data:`SessionFn` that runs the payload on this machine with ``/bin/sh -s`` (``--local``)."""
    import subprocess

    def run(host: Host, mode: str, login: str, accounts: Sequence[str], args: Sequence[str], nonce: str,
            payload: bytes) -> Tuple[int, str, str]:
        proc = subprocess.run(["/bin/sh", "-s"], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout_s, cwd="/", start_new_session=True)
        return (proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace"))

    return run


def wait_seconds(start: float) -> float:
    """Seconds since ``start`` (monotonic); a helper for progress messages."""
    return time.monotonic() - start
