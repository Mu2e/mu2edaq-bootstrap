"""Discovery: read-only facts about hosts and accounts before any plan is made (DESIGN C.1 steps 1-2).

**Preflight ticket check.** :func:`check_ticket` runs ``klist -s`` and then ``klist`` (``LC_ALL=C``) and reads the
expiry of the ``krbtgt/`` line, so the run starts with at least ``min_ticket_minutes`` of ticket left. MIT
(``12/08/2026 15:04:05``, ``12/08/26 15:04:05``), ISO and Heimdal (``Dec  8 15:04:05 2026``) timestamps are
understood; local time, as klist prints it.

**Probe sessions** run ``share/remote/probe.sh`` (schema ``mu2edaq-bootstrap/probe/1``). Per host, the attempts
are tried in this order, one round each, and each later attempt only after the previous one ended in
``auth_denied`` (never after a timeout, a dead jump or any other failure: those mark the host unreachable):

1. login as each of ``probe_accounts`` (``[mu2edaq, mu2eshift]``), when the host's access order has ``login``;
   the probe describes every selected account (existence, home, stat, filesystem) and, for its own account,
   the inside of the home;
2. root, when the access order has ``root``: ``runuser`` runs the probe as each selected account, so every
   account gets its own (self) view; a missing account answers with the reserved status 100 (absent);
   reserved 103/104 (no runuser, not uid 0) count like ``auth_denied``;
3. login as each selected account that is not a probe account, all in one round: each session covers only its
   own account.

Checking existence first means fewer failed logins: an account that ``getent`` does not know is never logged
into. Every session is journaled by the runner; :func:`discover` adds one ``discovery`` record per host. The
runner's pacer spans every round, so the probe and the per-account logins of one host stay within
``connect_rate_per_host`` new connections per ``connect_rate_window_s``; a session the host's rate limit refused
after all its retries has the reach ``throttled`` (never a reason for the next access mode).

Python 3.9, standard library only.
"""

from __future__ import annotations

import calendar
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import access
from .executor import THROTTLED
from .inventory import Host
from .payload import RC_ABSENT, RC_NO_RUNUSER, RC_NOT_ROOT
from .printer import Session, SessionSpec

__all__ = [
    "HostDiscovery",
    "PROBE_SCHEMA",
    "TicketStatus",
    "attempt_chain",
    "check_ticket",
    "discover",
    "parse_probe",
    "ticket_expiry",
]

PROBE_SCHEMA = "mu2edaq-bootstrap/probe/1"
_MONTHS = {name: index for index, name in enumerate(calendar.month_abbr) if name}
_STAMP = re.compile(
    r"(?P<mdY>(?P<m1>\d{2})/(?P<d1>\d{2})/(?P<Y1>\d{4}) (?P<H1>\d{2}):(?P<M1>\d{2}):(?P<S1>\d{2}))"
    r"|(?P<mdy>(?P<m2>\d{2})/(?P<d2>\d{2})/(?P<y2>\d{2}) (?P<H2>\d{2}):(?P<M2>\d{2}):(?P<S2>\d{2}))"
    r"|(?P<iso>(?P<Y3>\d{4})-(?P<m3>\d{2})-(?P<d3>\d{2})[ T](?P<H3>\d{2}):(?P<M3>\d{2}):(?P<S3>\d{2}))"
    r"|(?P<bdY>(?P<b4>[A-Z][a-z]{2}) +(?P<d4>\d{1,2}) (?P<H4>\d{2}):(?P<M4>\d{2}):(?P<S4>\d{2}) (?P<Y4>\d{4}))"
)


# --------------------------------------------------------------------------------------------------------------
# Kerberos preflight
# --------------------------------------------------------------------------------------------------------------
@dataclass
class TicketStatus:
    """``ok``: ``klist -s`` succeeded and enough lifetime is left (or the lifetime could not be read).

    :ivar minutes: remaining lifetime of the krbtgt ticket in minutes, ``None`` when it could not be read.
    :ivar message: what went wrong, or a warning, or ``""``.
    """

    ok: bool
    minutes: Optional[float]
    message: str


def ticket_expiry(klist_text: str) -> Optional[float]:
    """Epoch of the expiry of the first ``krbtgt/`` ticket in ``klist`` output, or ``None``."""
    for line in klist_text.splitlines():
        if "krbtgt/" not in line:
            continue
        stamps = list(_STAMP.finditer(line))
        if len(stamps) < 2:
            continue
        match = stamps[1]
        try:
            if match.group("mdY"):
                parts = (int(match.group("Y1")), int(match.group("m1")), int(match.group("d1")),
                         int(match.group("H1")), int(match.group("M1")), int(match.group("S1")))
            elif match.group("mdy"):
                parts = (2000 + int(match.group("y2")), int(match.group("m2")), int(match.group("d2")),
                         int(match.group("H2")), int(match.group("M2")), int(match.group("S2")))
            elif match.group("iso"):
                parts = (int(match.group("Y3")), int(match.group("m3")), int(match.group("d3")),
                         int(match.group("H3")), int(match.group("M3")), int(match.group("S3")))
            else:
                month = _MONTHS.get(match.group("b4"))
                if month is None:
                    continue
                parts = (int(match.group("Y4")), month, int(match.group("d4")), int(match.group("H4")),
                         int(match.group("M4")), int(match.group("S4")))
            return time.mktime(parts + (0, 0, -1))
        except (OverflowError, ValueError):
            continue
    return None


def check_ticket(min_minutes: float, env: Optional[Dict[str, str]] = None, now: Optional[float] = None,
                 timeout: float = 15) -> TicketStatus:
    """``klist -s`` and the remaining lifetime (see the module documentation)."""
    run_env = dict(os.environ if env is None else env)
    run_env["LC_ALL"] = "C"
    try:
        silent = subprocess.run(["klist", "-s"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=run_env, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return TicketStatus(False, None, "cannot run klist: %s" % exc)
    if silent.returncode != 0:
        return TicketStatus(False, None, "no valid Kerberos ticket (klist -s failed): run kinit")
    try:
        listing = subprocess.run(["klist"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=run_env, timeout=timeout,
                                 universal_newlines=True)
    except (OSError, subprocess.SubprocessError) as exc:
        return TicketStatus(True, None, "cannot read the ticket lifetime: %s" % exc)
    expiry = ticket_expiry(listing.stdout)
    if expiry is None:
        return TicketStatus(True, None, "cannot read the ticket lifetime from klist; continuing")
    minutes = (expiry - (time.time() if now is None else now)) / 60.0
    if minutes < min_minutes:
        return TicketStatus(False, minutes, "the Kerberos ticket expires in %.0f minutes; at least %s are needed: "
                            "run kinit" % (minutes, _num(min_minutes)))
    return TicketStatus(True, minutes, "")


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


# --------------------------------------------------------------------------------------------------------------
# probe output
# --------------------------------------------------------------------------------------------------------------
def parse_probe(body: str) -> Dict[str, Any]:
    """Parse and check one probe frame body; raises ``ValueError`` when it is not a probe/1 object."""
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("schema") != PROBE_SCHEMA:
        raise ValueError("not a %s object" % PROBE_SCHEMA)
    if not isinstance(data.get("accounts"), dict) or not isinstance(data.get("host"), dict):
        raise ValueError("probe object without host or accounts")
    return data


@dataclass
class HostDiscovery:
    """What discovery found out about one host.

    :ivar reach: ``ok`` when some probe ran; else the failure (``classify.REACH``), or ``no_access`` when the
        host's access order is empty.
    :ivar mode/login: the access that worked (the first successful attempt).
    :ivar attempts: every attempt: ``{"mode", "login", "reach", "rc"}`` in order.
    :ivar facts: the probe's ``host`` object.
    :ivar accounts: account -> the probe's account object; a self view replaces a foreign one.
    :ivar denied: accounts whose own login was denied in the per-account step.
    :ivar unreached: accounts no attempt could describe, with the reason.
    """

    host: Host
    reach: str = "pending"
    mode: Optional[str] = None
    login: Optional[str] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    facts: Dict[str, Any] = field(default_factory=dict)
    accounts: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    denied: List[str] = field(default_factory=list)
    unreached: Dict[str, str] = field(default_factory=dict)
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.reach == "ok"

    def account(self, name: str) -> Optional[Dict[str, Any]]:
        return self.accounts.get(name)

    def merge(self, data: Dict[str, Any]) -> None:
        if not self.facts:
            self.facts = dict(data.get("host") or {})
        for name, facts in sorted((data.get("accounts") or {}).items()):
            if not isinstance(facts, dict):
                continue
            old = self.accounts.get(name)
            if old is None or (facts.get("view") == "self" and old.get("view") != "self"):
                self.accounts[name] = facts

    def to_journal(self) -> Dict[str, Any]:
        seen = {}
        for name, facts in sorted(self.accounts.items()):
            seen[name] = {"exists": facts.get("exists"), "home_exists": facts.get("home_exists"),
                          "view": facts.get("view")}
        return {"host": self.host.fqdn, "class": self.host.host_class, "reach": self.reach, "mode": self.mode,
                "login": self.login, "attempts": self.attempts, "accounts": seen, "denied": sorted(self.denied),
                "unreached": dict(sorted(self.unreached.items())), "detail": self.detail}


def attempt_chain(order: Sequence[str], probe_accounts: Sequence[str], accounts: Sequence[str]) \
        -> List[Tuple[str, Tuple[str, ...]]]:
    """The probe attempts for one host: ``[(mode, logins)]``; ``mode`` is ``login``, ``root`` or ``each``."""
    chain: List[Tuple[str, Tuple[str, ...]]] = []
    seen = []
    for mode in order:
        if mode == "login":
            for name in probe_accounts:
                if name not in seen:
                    seen.append(name)
                    chain.append(("login", (name,)))
        elif mode == "root":
            chain.append(("root", ("root",)))
    if "login" in order:
        rest = tuple(name for name in accounts if name not in seen)
        if rest:
            chain.append(("each", rest))
    return chain


def discover(hosts: Sequence[Host], accounts_by_host: Dict[str, Sequence[str]], settings: Any,
             run_round: Callable[[str, List[SessionSpec]], List[Session]], journal: Any,
             probe_args: Sequence[str] = (), local: Optional[str] = None,
             local_account: Optional[str] = None) -> Dict[str, HostDiscovery]:
    """Probe every host (see the module documentation); returns ``fqdn -> HostDiscovery``.

    :param accounts_by_host: the selected accounts per host FQDN (probe arguments).
    :param run_round: the runner's ``run_round``.
    :param probe_args: extra probe arguments (``url=URL`` for the reachability check).
    :param local: ``"login"`` or ``"root"`` for ``--local`` / ``--local-accounts``: one local session, no ssh.
    :param local_account: the current account for ``--local``.
    """
    timeout = float(getattr(settings, "command_timeout", None) or getattr(settings, "probe_timeout", 60) or 60)
    results: Dict[str, HostDiscovery] = {}
    chains: Dict[str, List[Tuple[str, Tuple[str, ...]]]] = {}
    position: Dict[str, int] = {}
    for host in sorted(hosts, key=lambda h: h.fqdn):
        results[host.fqdn] = HostDiscovery(host)
        names = tuple(accounts_by_host.get(host.fqdn) or ())
        if local == "login":
            chains[host.fqdn] = [("login", (local_account or "",))]
        elif local == "root":
            chains[host.fqdn] = [("root", ("root",))]
        else:
            order = access.access_order(host, settings)
            if not order:
                results[host.fqdn].reach = "no_access"
                results[host.fqdn].detail = "no access path for host class %s" % host.host_class
                continue
            chains[host.fqdn] = attempt_chain(order, tuple(getattr(settings, "probe_accounts", ()) or ()), names)
            if not chains[host.fqdn]:
                results[host.fqdn].reach = "no_access"
                results[host.fqdn].detail = "no probe attempt possible"
                continue
        position[host.fqdn] = 0

    step = 0
    while position:
        step += 1
        specs: List[SessionSpec] = []
        owners: List[Tuple[str, str, Tuple[str, ...]]] = []
        for fqdn in sorted(position):
            mode, logins = chains[fqdn][position[fqdn]]
            host = results[fqdn].host
            names = tuple(accounts_by_host.get(fqdn) or ())
            if mode == "each":
                for name in logins:
                    specs.append(_probe_spec(host, "login", name, (name,), probe_args, (), timeout, step, local))
                    owners.append((fqdn, mode, (name,)))
            elif mode == "root":
                accounts = names or tuple(getattr(settings, "probe_accounts", ()) or ())
                specs.append(_probe_spec(host, "root", "root", accounts, probe_args, (), timeout * max(1, len(accounts)),
                                         step, local))
                owners.append((fqdn, mode, accounts))
            else:
                specs.append(_probe_spec(host, "login", logins[0], logins, probe_args, names, timeout, step, local))
                owners.append((fqdn, mode, logins))
        sessions = run_round("probe", specs)
        by_host: Dict[str, List[Tuple[str, Tuple[str, ...], Session]]] = {}
        for (fqdn, mode, logins), session in zip(owners, sessions):
            by_host.setdefault(fqdn, []).append((mode, logins, session))
        for fqdn in sorted(by_host):
            state = results[fqdn]
            advance = _evaluate(state, by_host[fqdn], accounts_by_host.get(fqdn) or ())
            if advance and position[fqdn] + 1 < len(chains[fqdn]):
                position[fqdn] += 1
                continue
            if advance:
                state.reach = "auth_denied"
                state.detail = "every access attempt was denied"
                for name in accounts_by_host.get(fqdn) or ():
                    if name not in state.accounts:
                        state.unreached.setdefault(name, "auth_denied")
            del position[fqdn]
    for fqdn in sorted(results):
        journal.write("discovery", **results[fqdn].to_journal())
    return results


def _probe_spec(host: Host, mode: str, login: str, accounts: Tuple[str, ...], probe_args: Sequence[str],
                described: Sequence[str], timeout: float, step: int, local: Optional[str]) -> SessionSpec:
    args = tuple(probe_args) + (tuple(described) if mode == "login" else ())
    return SessionSpec(key="probe:%d:%s:%s@%s" % (step, mode, login, host.fqdn), kind="probe", host=host, mode=mode,
                       login=login, accounts=tuple(accounts), args=args, tree=None, timeout=timeout,
                       account_timeout=max(10, int(timeout)), local=bool(local),
                       meta={"step": "probe", "attempt": step})


def _reach_text(session: Session) -> str:
    """The reach of a failed session with ssh's own last message (contract 1.7); a throttled one says how often
    the rate limit refused it. An ssh exit 255 without any message is said as such."""
    if session.reach == THROTTLED:
        return "throttled (the host's new-connection rate limit refused %d attempt(s))" % max(1, session.throttled)
    if session.reach in ("ok", "auth_denied"):
        return session.reach
    lines = [line.strip() for line in (session.stderr or "").splitlines() if line.strip()]
    if lines:
        return "%s: %s" % (session.reach, lines[-1][:200])
    if session.rc == 255 and not session.timed_out:
        return "%s: ssh exited 255 without a message" % session.reach
    return session.reach


def _evaluate(state: HostDiscovery, attempts: List[Tuple[str, Tuple[str, ...], Session]],
              selected: Sequence[str]) -> bool:
    """Record one round's attempts for a host. Returns True when the next attempt should be tried."""
    mode = attempts[0][0]
    if mode == "each":
        reaches = []
        for _mode, logins, session in attempts:
            name = logins[0]
            state.attempts.append({"mode": "login", "login": name, "reach": session.reach, "rc": session.rc})
            reaches.append(session.reach)
            if session.reach == "ok":
                frame = session.frame(name)
                if frame is None or not frame.complete or frame.rc != 0:
                    state.unreached[name] = "probe failed (%s)" % (frame.reason if frame else "no frame")
                    continue
                try:
                    state.merge(parse_probe(frame.body))
                except ValueError as exc:
                    state.unreached[name] = "invalid probe output: %s" % exc
                    continue
                if state.mode is None:
                    state.mode, state.login = "login", name
            elif session.reach == "auth_denied":
                state.denied.append(name)
                state.unreached[name] = "auth_denied"
            else:
                state.unreached[name] = _reach_text(session)
        if any(r == "ok" for r in reaches):
            state.reach = "ok"
        elif all(r == "auth_denied" for r in reaches):
            state.reach = "auth_denied"
            state.detail = "every access attempt was denied"
        else:
            state.reach = next(r for r in reaches if r != "auth_denied")
            state.detail = "the host did not answer (%s)" % state.reach
            if state.reach == THROTTLED:
                state.detail = "the host's new-connection rate limit refused the sessions (throttled)"
        return False

    _mode, logins, session = attempts[0]
    state.attempts.append({"mode": mode, "login": logins[0] if mode == "login" else "root", "reach": session.reach,
                           "rc": session.rc})
    if session.reach == "auth_denied":
        return True
    if session.reach != "ok":
        state.reach = session.reach
        state.detail = "the host did not answer (%s)" % _reach_text(session)
        for name in selected:
            state.unreached.setdefault(name, _reach_text(session))
        return False
    if mode == "root":
        codes = {name: (frame.rc if frame.complete else None) for name, frame in session.frames.items()}
        if codes and all(code in (RC_NOT_ROOT, RC_NO_RUNUSER) for code in codes.values()):
            state.attempts[-1]["reach"] = "root_unusable"
            return True
        good = False
        for name in logins:
            frame = session.frame(name)
            if frame is None or not frame.complete:
                state.unreached[name] = "no probe frame"
                continue
            if frame.rc == RC_ABSENT:
                state.accounts[name] = {"exists": False, "view": "self"}
                good = True
                continue
            if frame.rc != 0:
                state.unreached[name] = "probe failed (%s)" % (frame.reason or "exit %s" % frame.rc)
                continue
            try:
                state.merge(parse_probe(frame.body))
                good = True
            except ValueError as exc:
                state.unreached[name] = "invalid probe output: %s" % exc
        if not good:
            state.reach = "error"
            state.detail = "the root probe returned no usable frame"
            return False
        state.reach, state.mode, state.login = "ok", "root", "root"
        return False
    frame = session.frame(logins[0])
    if frame is None or not frame.complete or frame.rc != 0:
        state.reach = "error"
        state.detail = "probe failed (%s)" % (frame.reason if frame else "no frame: payload not decoded?")
        for name in selected:
            state.unreached.setdefault(name, "probe failed")
        return False
    try:
        state.merge(parse_probe(frame.body))
    except ValueError as exc:
        state.reach = "error"
        state.detail = "invalid probe output: %s" % exc
        return False
    state.reach, state.mode, state.login = "ok", "login", logins[0]
    return False
