"""Data model of the fleet report: issues, access attempts, hosts, targets, and the raw-record file format.

A *target* is one ``account@host`` pair. Collection produces one :class:`Target` per selected pair with what was
observed (access attempts, reach, the staged ``status --json`` document, host facts); evaluation adds ``issues``,
``symbol``, ``severity`` and ``domain``. The observed part round-trips through *raw records*
(``<out>/raw/<account>@<fqdn>.json``, schema ``mu2edaq-dotfiles/report-raw/1``), which ``--from-dir`` reads back,
so a report can be re-aggregated offline with newer rules. Raw records are written after redaction.

Matrix symbols (DESIGN C.2): ``.`` ok, ``u`` update (or install) pending, ``d`` drift, ``x`` error, ``~`` jump host
down, ``N`` access denied, ``-`` account absent (or no home where none is expected).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "Attempt",
    "HostInfo",
    "Issue",
    "REACH_VALUES",
    "RunInfo",
    "SCHEMA_RAW",
    "SCHEMA_RAW_RUN",
    "SCHEMA_REPORT",
    "SCHEMA_STATUS",
    "SEVERITIES",
    "SEVERITY_RANK",
    "STATUS_KEYS",
    "SYMBOLS",
    "SYMBOL_LEGEND",
    "SYMBOL_RANK",
    "Target",
    "target_from_raw",
    "target_to_raw",
    "utc_compact",
    "utc_iso",
]

SCHEMA_STATUS = "mu2edaq-dotfiles/status/1"
SCHEMA_REPORT = "mu2edaq-dotfiles/fleet-report/1"
SCHEMA_RAW = "mu2edaq-dotfiles/report-raw/1"
SCHEMA_RAW_RUN = "mu2edaq-dotfiles/report-run/1"

#: Top-level keys of ``status --json`` (INTERFACES 9.4), in contract order.
STATUS_KEYS = (
    "schema", "collected_at", "host", "short", "account", "uid", "home", "home_stat", "home_id", "installed",
    "version", "commit", "release_id", "installed_at", "installed_by", "host_class", "stub_api", "safe_mode",
    "integrity", "legacy", "clone", "update", "lock", "backups", "trust", "packages", "shells", "kerberos", "ssh",
    "git", "vault", "secrets_scan", "issues", "exit_code",
)

#: Issue severities, most severe first.
SEVERITIES = ("error", "warn", "info")
#: Rank of a target's overall severity (``ok`` = no issue).
SEVERITY_RANK = {"ok": 0, "info": 1, "warn": 2, "error": 3}

#: Matrix symbols and their legend, in legend order.
SYMBOL_LEGEND = (
    (".", "ok"), ("u", "update"), ("d", "drift"), ("x", "error"), ("~", "jump down"), ("N", "denied"), ("-", "absent"),
)
SYMBOLS = tuple(sym for sym, _label in SYMBOL_LEGEND)
#: Aggregation order of a matrix cell (the worst symbol of its targets wins; ``-`` only if every target is absent).
SYMBOL_RANK = {"-": 0, ".": 1, "u": 2, "d": 3, "~": 4, "N": 5, "x": 6}

#: Reach values: classify.REACH, ``throttled`` (executor.THROTTLED: a host's new-connection rate limit refused
#: the attempt) and ``skipped`` (no access path, or never attempted).
REACH_VALUES = ("ok", "auth_denied", "jump_down", "timeout", "dns", "refused", "unreachable", "error", "throttled",
                "skipped")


def utc_iso(epoch: Optional[float] = None) -> str:
    """ISO-8601 UTC with ``Z`` (INTERFACES section 0)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def utc_compact(epoch: Optional[float] = None) -> str:
    """Compact UTC ``YYYYMMDDTHHMMSSZ`` (INTERFACES section 0)."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(epoch))


@dataclass
class Issue:
    """One finding: ``{code, severity, detail, hint}`` (INTERFACES 9.4)."""

    code: str
    severity: str
    detail: str
    hint: str

    def to_json(self) -> Dict[str, str]:
        return {"code": self.code, "severity": self.severity, "detail": self.detail, "hint": self.hint}


@dataclass
class Attempt:
    """One access attempt for a target: mode, ssh login, outcome."""

    mode: str  # login | root | local | file
    login: Optional[str]
    reach: str
    rc: Optional[int] = None
    secs: Optional[float] = None

    def to_json(self) -> Dict[str, Any]:
        return {"mode": self.mode, "login": self.login, "reach": self.reach, "rc": self.rc,
                "secs": None if self.secs is None else round(float(self.secs), 3)}

    @classmethod
    def from_json(cls, doc: Dict[str, Any]) -> "Attempt":
        return cls(mode=str(doc.get("mode") or "file"), login=doc.get("login"), reach=str(doc.get("reach") or "error"),
                   rc=_int_or_none(doc.get("rc")), secs=_float_or_none(doc.get("secs")))


@dataclass
class HostInfo:
    """Identity of a host as the operator side knows it (inventory)."""

    fqdn: str
    short: str
    host_class: Optional[str]
    groups: Tuple[str, ...] = ()
    jump: Optional[str] = None
    jump_user: Optional[str] = None

    def to_json(self) -> Dict[str, Any]:
        return {"fqdn": self.fqdn, "short": self.short, "class": self.host_class, "groups": list(self.groups),
                "jump": self.jump, "jump_user": self.jump_user}

    @classmethod
    def from_json(cls, doc: Dict[str, Any]) -> "HostInfo":
        fqdn = str(doc.get("fqdn") or "").lower()
        return cls(fqdn=fqdn, short=str(doc.get("short") or fqdn.split(".", 1)[0]), host_class=doc.get("class"),
                   groups=tuple(str(g) for g in doc.get("groups") or ()), jump=doc.get("jump"),
                   jump_user=doc.get("jump_user"))


@dataclass
class Target:
    """One ``account@host``: what collection observed, then what evaluation concluded."""

    host: HostInfo
    account: str
    kind: Optional[str] = None
    expected: bool = False
    attempts: List[Attempt] = field(default_factory=list)
    reach: str = "skipped"
    absent: bool = False
    payload_rc: Optional[int] = None
    error: Optional[str] = None
    facts: Dict[str, str] = field(default_factory=dict)
    status: Optional[Dict[str, Any]] = None
    status_rc: Optional[int] = None
    stderr: str = ""
    collected_at: Optional[str] = None
    via: str = "ssh"  # ssh | local | file
    mode: Optional[str] = None  # login | root (the mode that produced the frame)
    run: Optional[str] = None
    # evaluation
    issues: List[Issue] = field(default_factory=list)
    symbol: str = "x"
    severity: str = "ok"
    domain: Optional[str] = None

    @property
    def key(self) -> str:
        return "%s@%s" % (self.account, self.host.fqdn)

    @property
    def collected(self) -> bool:
        """A status document was obtained (it may still be partial)."""
        return self.status is not None

    @property
    def complete(self) -> bool:
        """Coverage: the target's state is known (collected, or the account is known to be absent)."""
        return self.absent or self.collected

    @property
    def root_used(self) -> bool:
        return self.mode == "root"


def target_to_raw(t: Target) -> Dict[str, Any]:
    """The raw record of a target (observations only; evaluation is redone on load)."""
    return {
        "schema": SCHEMA_RAW,
        "key": t.key,
        "host": t.host.to_json(),
        "account": t.account,
        "kind": t.kind,
        "expected": t.expected,
        "attempts": [a.to_json() for a in t.attempts],
        "reach": t.reach,
        "absent": t.absent,
        "payload_rc": t.payload_rc,
        "error": t.error,
        "facts": dict(sorted(t.facts.items())),
        "status": t.status,
        "status_rc": t.status_rc,
        "stderr": t.stderr,
        "collected_at": t.collected_at,
        "collector": {"via": t.via, "mode": t.mode, "run": t.run},
    }


def target_from_raw(doc: Dict[str, Any]) -> Target:
    """Rebuild a target from :func:`target_to_raw` output.

    :raises ValueError: when ``doc`` is not a raw record.
    """
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_RAW:
        raise ValueError("not a %s record" % SCHEMA_RAW)
    host = HostInfo.from_json(doc.get("host") or {})
    if not host.fqdn or not doc.get("account"):
        raise ValueError("raw record without host or account")
    collector = doc.get("collector") or {}
    facts = doc.get("facts") or {}
    status = doc.get("status")
    return Target(
        host=host,
        account=str(doc["account"]),
        kind=doc.get("kind"),
        expected=bool(doc.get("expected")),
        attempts=[Attempt.from_json(a) for a in doc.get("attempts") or () if isinstance(a, dict)],
        reach=str(doc.get("reach") or "skipped"),
        absent=bool(doc.get("absent")),
        payload_rc=_int_or_none(doc.get("payload_rc")),
        error=doc.get("error"),
        facts={str(k): str(v) for k, v in facts.items()} if isinstance(facts, dict) else {},
        status=status if isinstance(status, dict) else None,
        status_rc=_int_or_none(doc.get("status_rc")),
        stderr=str(doc.get("stderr") or ""),
        collected_at=doc.get("collected_at"),
        via=str(collector.get("via") or "file"),
        mode=collector.get("mode"),
        run=collector.get("run"),
    )


@dataclass
class RunInfo:
    """Run-level facts: identity, options, the staged source, the release repository and the inventory."""

    id: str
    started_at: str
    finished_at: str = ""
    mode: str = "fleet"  # fleet | local | from-dir
    tool_version: str = "0.0.0"
    collector_host: Optional[str] = None
    checks: Tuple[str, ...] = ()
    fail_on: str = "warn"
    access: str = "auto"
    source: Optional[Dict[str, Any]] = None
    from_dir: Optional[str] = None
    compare: Optional[str] = None
    interrupted: bool = False
    warnings: List[str] = field(default_factory=list)
    repo: Dict[str, Any] = field(default_factory=lambda: {"url": None, "latest": None, "releases": [], "error": None})
    inventory: Dict[str, Any] = field(
        default_factory=lambda: {"source": None, "sha256": None, "hosts": 0, "overrides": [], "warnings": []})

    def run_json(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "started_at": self.started_at,
            "finished_at": self.finished_at or self.started_at,
            "mode": self.mode,
            "tool": "mu2edaq-dotfiles-report",
            "tool_version": self.tool_version,
            "collector_host": self.collector_host,
            "checks": list(self.checks),
            "fail_on": self.fail_on,
            "access": self.access,
            "source": self.source,
            "from_dir": self.from_dir,
            "compare": self.compare,
            "interrupted": self.interrupted,
            "warnings": list(self.warnings),
        }

    def to_raw(self) -> Dict[str, Any]:
        doc = {"schema": SCHEMA_RAW_RUN}
        doc.update(self.run_json())
        doc["repo"] = self.repo
        doc["inventory"] = self.inventory
        return doc


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
