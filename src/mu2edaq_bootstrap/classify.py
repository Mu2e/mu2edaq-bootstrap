"""Classify the outcome of one fleet ssh session (ported from trigger-cluster ``verify_mc1_access.py``).

``classify(rc, stderr, timed_out)`` maps an ssh exit status and its stderr to one :data:`REACH` value:

==============  ===========================================================================================
``ok``          ssh connected and ran the remote command (any exit status except 255; the payload never
                exits 255). Whether the payload *succeeded* is decided from its framed output, not here
``auth_denied`` the **target** refused our credentials. The only outcome that permits the root fallback
``jump_down``   the ProxyJump hop failed: the jump host was unreachable, refused the jump account, or would
                not forward. The target was never tried, so this says nothing about the target
``timeout``     the executor killed the session (``timed_out``), or ssh reported a connect/banner timeout
``dns``         the name did not resolve (on this host, or on the jump host for the target)
``refused``     the target's port 22 refused the connection, or its sshd closed it before the banner
``unreachable`` no route / network unreachable / host down
``error``       anything else: host-key mismatch, bad configuration, killed by a signal, unknown messages
==============  ===========================================================================================

Rules, first match wins (stderr is split into lines, ``\\r`` stripped, compared case-insensitively; lines that
cannot carry a verdict such as ``Warning: Permanently added ...`` or ``Control socket connect(...)`` are
ignored):

1. ``timed_out`` -> ``timeout``. ``rc`` ``None`` or negative (killed by a signal) -> ``error``.
   ``rc`` other than 255 -> ``ok``.
2. ``channel N: open failed: <reason>``: the jump host answered and reported why it could not reach the target.
   ``connect failed: Connection refused`` -> ``refused``; ``... timed out`` -> ``timeout``;
   ``No route to host`` / ``Network is unreachable`` / ``Host is down`` -> ``unreachable``;
   ``Name or service not known`` / ``Temporary failure in name resolution`` / ``unknown host`` -> ``dns``;
   ``administratively prohibited`` (the jump will not forward for this account) -> ``jump_down``;
   any other reason -> ``error``.
3. ``Connection closed by UNKNOWN port 65535`` / ``Connection reset by UNKNOWN port 65535`` /
   ``stdio forwarding failed`` / ``Stdio forwarding request failed``: OpenSSH names a proxied peer
   ``UNKNOWN port 65535``, so the hop died before the target spoke SSH -> ``jump_down``, whatever the jump's own
   ssh printed before (its ``Permission denied``, ``Connection refused`` or ``Could not resolve hostname`` lines
   are about the *jump*). Through an existing ControlMaster the jump's reason is not reported at all
   (``Stdio forwarding request failed: Session open refused by peer``); :class:`JumpLedger` resolves those.
4. ``Connection timed out during banner exchange`` / ``Connection to <peer> port N timed out`` -> ``timeout``.
5. ``<user>@<host>: Permission denied (<methods>).`` (exact OpenSSH format, so a login banner saying
   "permission denied" does not match), ``Too many authentication failures``,
   ``No more authentication methods to try`` -> ``auth_denied``.
6. ``ssh: Could not resolve hostname ...`` -> ``dns``.
7. ``ssh: connect to host H port N: Connection refused`` -> ``refused``.
8. ``ssh: connect to host H port N: Connection timed out`` / ``Operation timed out`` -> ``timeout``.
9. ``ssh: connect to host H port N: No route to host`` / ``Network is unreachable`` / ``Host is down`` ->
   ``unreachable``.
10. ``Connection closed by <peer> port N`` / ``Connection reset by <peer> port N`` with a real peer (the target
    closed on us; OpenSSH 8.7 adds a ``kex_exchange_identification:`` line, 9.9 logs that one only at VERBOSE)
    -> ``refused``.
11. a bare ``kex_exchange_identification: ...`` / ``ssh_exchange_identification: ...`` without any peer line
    -> ``jump_down`` (at ``LogLevel INFO`` OpenSSH names a real peer, so a nameless early close is the proxy hop).
12. otherwise -> ``error``.

The per-run ssh_config keeps ``LogLevel INFO`` because rule 3 needs the INFO-level ``Connection closed by UNKNOWN
port 65535`` line (OpenSSH logs it with ``logdie()``).

Jump versus target (``annotate_reach`` in the original script): a ``jump_down`` can also be the target closing a
forwarded connection before its banner. :class:`JumpLedger` records which ``(jump host, jump user)`` hops are
proven to work (any attempt through them that reached the target, or a direct login to the gateway as the jump
user) and re-attributes ``jump_down`` through a proven hop to the target as ``refused``.
"""

from __future__ import annotations

import re
import threading
from typing import List, Optional, Set, Tuple

__all__ = ["HOP_PROVEN", "JumpLedger", "REACH", "classify", "may_fall_back_to_root"]

REACH = ("ok", "auth_denied", "jump_down", "timeout", "dns", "refused", "unreachable", "error")

#: Outcomes of a jumped attempt that prove the jump hop itself worked (the target answered or was judged).
HOP_PROVEN = frozenset({"ok", "auth_denied", "refused", "dns", "unreachable"})

_IGNORE = re.compile(
    r"^(warning: permanently added |pseudo-terminal will not be allocated|control ?socket |"
    r"mux_client_|muxclient: |debug\d: )"
)
_CHANNEL = re.compile(r"channel \d+: open failed: (?P<reason>.*)$")
_PROXY_CLOSED = re.compile(
    r"^(connection (closed|reset) by unknown port 65535|stdio forwarding failed|stdio forwarding request failed)"
)
_BANNER_TIMEOUT = re.compile(r"^(connection timed out during banner exchange|connection to \S+ port \d+ timed out)")
_AUTH = re.compile(
    r"^(\S+@\S+: )?permission denied \([a-z0-9@.+-]+(,[a-z0-9@.+-]+)*\)\.?$"
    r"|^received disconnect from .*too many authentication failures"
    r"|^no more authentication methods to try"
)
_DNS = re.compile(r"^ssh: could not resolve hostname ")
_CONNECT = re.compile(r"^ssh: connect to host \S+ port \d+: (?P<why>.*)$")
_EARLY_CLOSE = re.compile(r"^(kex|ssh)_exchange_identification: ")
_NAMED_PEER_CLOSE = re.compile(r"^connection (closed|reset) by (?!unknown port 65535)\S+ port \d+")

_DNS_WORDS = ("name or service not known", "nodename nor servname", "temporary failure in name resolution",
              "no address associated with hostname", "unknown host")
_UNREACH_WORDS = ("no route to host", "network is unreachable", "host is down", "host is unreachable")


def classify(rc: Optional[int], stderr: str, timed_out: bool) -> str:
    """Return the :data:`REACH` value for one session (rules in the module documentation)."""
    if timed_out:
        return "timeout"
    if rc is None or rc < 0:
        return "error"
    if rc != 255:
        return "ok"
    lines = _lines(stderr)

    for line in lines:
        match = _CHANNEL.search(line)
        if match:
            return _channel_reason(match.group("reason"))
    if any(_PROXY_CLOSED.match(line) for line in lines):
        return "jump_down"
    if any(_BANNER_TIMEOUT.match(line) for line in lines):
        return "timeout"
    if any(_AUTH.match(line) for line in lines):
        return "auth_denied"
    if any(_DNS.match(line) for line in lines):
        return "dns"
    for line in lines:
        match = _CONNECT.match(line)
        if match:
            why = match.group("why")
            if "connection refused" in why:
                return "refused"
            if "timed out" in why:
                return "timeout"
            if any(word in why for word in _UNREACH_WORDS):
                return "unreachable"
    if any(_NAMED_PEER_CLOSE.match(line) for line in lines):
        return "refused"
    if any(_EARLY_CLOSE.match(line) for line in lines):
        return "jump_down"
    return "error"


def may_fall_back_to_root(reach: str) -> bool:
    """Root fallback is allowed only after the target denied authentication (never on timeouts or dead jumps)."""
    return reach == "auth_denied"


class JumpLedger:
    """Thread-safe record of ProxyJump hops proven to work, for attributing ``jump_down`` (port of annotate_reach).

    A hop is the pair ``(jump host, jump user)``. It is proven by any attempt through it whose outcome is in
    :data:`HOP_PROVEN`, or by a successful direct login to the jump host as the jump user (the gateway tier).
    """

    def __init__(self) -> None:
        self._good: Set[Tuple[str, Optional[str]]] = set()
        self._lock = threading.Lock()

    def observe(self, jump: Optional[str], jump_user: Optional[str], reach: str) -> None:
        """Record the outcome of an attempt made through ``jump`` (ignored for direct attempts)."""
        if jump and reach in HOP_PROVEN:
            with self._lock:
                self._good.add((jump.lower(), jump_user))

    def observe_direct(self, host: str, login: str, reach: str) -> None:
        """Record a direct session to a (potential) jump host: ``ok`` proves the hop for ``login``."""
        if reach == "ok":
            with self._lock:
                self._good.add((host.lower(), login))

    def is_good(self, jump: Optional[str], jump_user: Optional[str]) -> bool:
        """True when the hop has been proven to work."""
        if not jump:
            return False
        with self._lock:
            return (jump.lower(), jump_user) in self._good

    def attribute(self, jump: Optional[str], jump_user: Optional[str], reach: str) -> str:
        """Re-attribute ``jump_down`` through a proven hop to the target (``refused``); other values unchanged."""
        if reach == "jump_down" and self.is_good(jump, jump_user):
            return "refused"
        return reach

    def proven(self) -> List[Tuple[str, Optional[str]]]:
        """The proven hops, sorted."""
        with self._lock:
            return sorted(self._good, key=lambda hop: (hop[0], hop[1] or ""))


def _lines(stderr: Optional[str]) -> List[str]:
    out: List[str] = []
    for raw in (stderr or "").splitlines():
        line = raw.strip().lower()
        if line and not _IGNORE.match(line):
            out.append(line)
    return out


def _channel_reason(reason: str) -> str:
    if "administratively prohibited" in reason:
        return "jump_down"
    if "connection refused" in reason:
        return "refused"
    if "timed out" in reason:
        return "timeout"
    if any(word in reason for word in _UNREACH_WORDS):
        return "unreachable"
    if any(word in reason for word in _DNS_WORDS):
        return "dns"
    return "error"
