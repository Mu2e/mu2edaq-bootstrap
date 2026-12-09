"""Aggregation: evaluate targets, group home domains, build the matrix and summary, compare, exit code.

**Home domains** (DESIGN C.1; INTERFACES 17.1 OD-9): one implementation for both tools,
:func:`mu2edaq_bootstrap.domains.build_domains`, fed with what each collected target's status shows (home,
inode, findmnt source and type, home-id). Keys: a valid home-id marker, unified with
``fs:<owner>:<inode>:<home basename>`` (the NFS server for an NFS home, else the host); two different valid
markers are never merged. The primary is the NFS server when it is a member, else the member ranked first in the
INTERFACES 13 class order, then alphabetically. Report ids stay ``marker:<uuid>``, ``nfs|local:<owner>:<inode>``
and ``unknown:<target>`` (a target without inode or marker). ``consistent`` means one installed version, one
release id and one marker across members. Domain issues: ``I_SHARED_HOME`` on every member of a multi-host domain,
``W_HOME_ID_CONFLICT`` when one valid marker appears in two different domains (a copied home).

**Matrix symbols** per target: ``-`` absent (or ``I_NO_HOME``); not collected: ``~`` jump down, ``N`` denied,
``x`` otherwise; collected: ``x`` any error, ``d`` drift, ``u`` update or install pending, ``.`` ok. A cell of the
group x account matrix shows the worst symbol of its targets (``x N ~ d u . -``); a blank cell had no target.

**Exit code** (DESIGN C.2): ``--fail-on never`` gives 0; otherwise 3 when coverage is incomplete (a selected
target is neither collected nor known to be absent), else 2 with errors, else 1 with warnings (``--fail-on
warn`` only), else 0. Usage errors (64) are the CLI's business.
"""

from __future__ import annotations

import re
from collections import Counter, OrderedDict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ..domains import CLASS_RANK as _DOMAIN_CLASS_ORDER
from ..domains import HomeView, build_domains, describe_ssh_classes, marker_key, mixed_ssh_classes
from ..versions import parse_vtag
from . import rules
from .model import (
    REACH_VALUES,
    SCHEMA_REPORT,
    SEVERITIES,
    SEVERITY_RANK,
    SYMBOL_RANK,
    RunInfo,
    Target,
)

__all__ = [
    "CLASS_RANK",
    "NO_GROUP",
    "build_context",
    "build_report",
    "compare",
    "compute_domains",
    "evaluate_all",
    "exit_code",
    "matrix",
    "symbol_of",
    "tool_version",
]

#: Primary-host preference by host class (lower is better), DESIGN C.1.
#: Host classes from best to worst primary: the INTERFACES 13 order of the one domain implementation (OD-9).
CLASS_RANK = {name: index for index, name in enumerate(_DOMAIN_CLASS_ORDER)}
#: Matrix row of hosts without an inventory group.
NO_GROUP = "(no group)"
_VERSION_TOKEN = re.compile(r"[0-9]+(?:\.[0-9]+)+[0-9A-Za-z.+~_-]*")


def tool_version(first_line: Optional[str]) -> Optional[str]:
    """The version token of a ``--version`` first line (``git version 2.52.1`` -> ``2.52.1``); ``None`` if absent."""
    if first_line is None or first_line == "":
        return None
    if first_line == "present":
        return "present"
    match = _VERSION_TOKEN.search(first_line)
    return match.group(0) if match else "present"


def build_context(targets: Sequence[Target], run: RunInfo, checks: Sequence[str]) -> rules.EvalContext:
    """The evaluation context: checks, the repository's releases and the host facts of every host."""
    releases: Dict[str, str] = {}
    for item in run.repo.get("release_commits") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            releases[str(item[0])] = str(item[1])
    latest = (run.repo.get("latest") or {}).get("tag") if isinstance(run.repo.get("latest"), dict) else None
    host_facts: Dict[str, Dict[str, str]] = {}
    for t in targets:
        if "os" in t.facts and t.host.fqdn not in host_facts:
            host_facts[t.host.fqdn] = t.facts
    return rules.EvalContext(checks=tuple(checks), releases=releases, latest=latest, host_facts=host_facts)


def evaluate_all(targets: Sequence[Target], ctx: rules.EvalContext, resolve_host=None,
                 ssh_class_of=None) -> List[Dict[str, Any]]:
    """Evaluate every target, compute domains, add domain issues, set symbols and severities.

    :param resolve_host: name -> FQDN for NFS server names (the inventory's ``get``); identity when ``None``.
    :param ssh_class_of: ``(short, host_class) -> ssh class`` (default: this checkout's ``config/host-classes.yaml``).
    :returns: the domain records.
    """
    for t in targets:
        t.issues = rules.evaluate(t, ctx)
    domains = compute_domains(targets, resolve_host, ctx.checks, ssh_class_of)
    for t in targets:
        t.issues = _sort_issues(t.issues)
        t.severity = rules.target_severity(t.issues)
        t.symbol = symbol_of(t)
    return domains


def symbol_of(t: Target) -> str:
    """The matrix symbol of one evaluated target (module documentation)."""
    if t.absent:
        return "-"
    codes = {i.code for i in t.issues}
    if t.status is None:
        if t.reach == "jump_down":
            return "~"
        if t.reach == "auth_denied":
            return "N"
        return "x"
    errors = any(i.severity == "error" for i in t.issues)
    if "I_NO_HOME" in codes and not errors:
        return "-"
    if errors:
        return "x"
    if "W_DRIFT" in codes:
        return "d"
    if codes & {"W_UPDATE_AVAILABLE", "W_NOT_INSTALLED"}:
        return "u"
    return "."


# --------------------------------------------------------------------------------------------------------------
# domains
# --------------------------------------------------------------------------------------------------------------
def _home_view(t: Target, resolve: Any) -> HomeView:
    """The domains module's view of a collected target, from its status document."""
    s = t.status or {}
    hs = s.get("home_stat") if isinstance(s.get("home_stat"), dict) else {}
    home = s.get("home") if isinstance(s.get("home"), str) else None
    inode = hs.get("inode") if isinstance(hs.get("inode"), int) and not isinstance(hs.get("inode"), bool) else None
    if hs.get("exists") is False:
        inode = None
    hid = s.get("home_id") if isinstance(s.get("home_id"), dict) else {}
    home_id = None
    if hid.get("present") and isinstance(hid.get("uuid"), str):
        home_id = {"uuid": hid["uuid"].lower(), "path": hid.get("path") or "",
                   "inode": "" if hid.get("inode") is None else str(hid.get("inode")),
                   "host": hid.get("host") or ""}
    source = hs.get("fs_source") if isinstance(hs.get("fs_source"), str) else None
    fstype = hs.get("fs_type") if isinstance(hs.get("fs_type"), str) else None
    return HomeView(host=t.host.fqdn, host_class=t.host.host_class or "", account=t.account, home=home,
                    inode=inode, fs_source=source, fs_type=fstype, home_id=home_id)


def repo_ssh_class_of():
    """``HostClassRules.ssh_class_of`` of this checkout's ``config/host-classes.yaml`` (the rules deploy plans with),
    or ``None`` when they cannot be read."""
    from pathlib import Path

    from ..inventory import InventoryError, load_host_classes
    try:
        return load_host_classes(Path(__file__).resolve().parents[3] / "config" / "host-classes.yaml").ssh_class_of
    except (InventoryError, OSError):
        return None


def compute_domains(targets: Sequence[Target], resolve_host=None,
                    checks: Iterable[str] = rules.DEFAULT_CHECKS, ssh_class_of=None) -> List[Dict[str, Any]]:
    """Group collected targets into home domains; set ``Target.domain``; add the domain issues (``I_SHARED_HOME``,
    ``W_HOME_ID_CONFLICT``, and ``W_DOMAIN_MIXED_SSH_CLASS`` when the member hosts map to different ssh classes:
    ``ssh_class_of(short, host_class)``, default this checkout's ``config/host-classes.yaml``)."""
    if ssh_class_of is None:
        ssh_class_of = repo_ssh_class_of()

    def resolve(name: str) -> str:
        return ((resolve_host(name) if resolve_host else None) or name).lower().rstrip(".")

    members: List[Target] = [t for t in targets if t.status is not None and not t.absent]
    by_key = {(t.account, t.host.fqdn): t for t in members}
    views = {t.key: _home_view(t, resolve) for t in members}
    groups: List[Tuple[Any, List[Target]]] = []
    placed: Set[str] = set()
    for dom in build_domains(list(views.values()), resolve):
        group = [by_key[(dom.account, h)] for h in dom.members if (dom.account, h) in by_key]
        if group:
            groups.append((dom, group))
            placed.update(t.key for t in group)
    for t in sorted(members, key=lambda x: (x.account, x.host.fqdn)):
        if t.key not in placed:
            groups.append((None, [t]))

    records: List[Dict[str, Any]] = []
    marker_domains: Dict[Tuple[str, str], Set[str]] = {}
    enabled = set(checks)
    for dom, group in groups:
        valid = {t.key: marker_key(views[t.key])[0] for t in group}
        markers = sorted({m.split(":", 1)[1] for m in valid.values() if m})
        fs_keys = [k for k in (dom.keys if dom else ()) if k.startswith("fs:")]
        owner, inode = None, None
        if fs_keys:
            _fs, owner, inode_text, _name = fs_keys[0].split(":", 3)
            inode = int(inode_text)
        paths = Counter(views[t.key].home for t in group if views[t.key].home and views[t.key].inode is not None)
        home_path = paths.most_common(1)[0][0] if paths else _status_home(group[0])
        if dom is None:
            kind, dom_id, server = "unknown", "unknown:%s" % group[0].key, None
        elif dom.kind == "marker":
            kind, dom_id = "marker", "marker:%s" % markers[0]
            server = dom.server or owner
        else:
            kind, server = dom.kind, (dom.server or owner)
            dom_id = "%s:%s:%s" % (kind, server, inode)
        hosts = sorted({t.host.fqdn for t in group})
        primary = (dom.primary if dom is not None else None) or hosts[0]
        versions = sorted({_version_label(t) for t in group})
        releases = {(t.status or {}).get("release_id") for t in group}
        uuids = {_marker_uuid(t) for t in group}
        record = OrderedDict([
            ("id", dom_id), ("kind", kind), ("server", server), ("home_path", home_path),
            ("inode", inode), ("account", group[0].account), ("primary", primary), ("members", hosts),
            ("home_id", markers[0] if len(markers) == 1 else None), ("versions", versions),
            ("consistent", len(versions) <= 1 and len(releases) <= 1 and len(uuids) <= 1),
        ])
        records.append(record)
        mixed = None
        if len(hosts) > 1 and ssh_class_of is not None:
            mixed = mixed_ssh_classes(sorted({(t.host.fqdn, t.host.short, t.host.host_class) for t in group}),
                                      ssh_class_of)
        for t in group:
            t.domain = dom_id
            if len(hosts) > 1 and "home" in enabled:
                others = [h for h in hosts if h != t.host.fqdn]
                t.issues.append(rules.make_issue("I_SHARED_HOME", "home shared with %d other host(s): %s (domain %s)"
                                                 % (len(others), ", ".join(_short(h) for h in others[:4]), dom_id)))
            if mixed and "home" in enabled:
                t.issues.append(rules.make_issue("W_DOMAIN_MIXED_SSH_CLASS", "domain %s spans ssh classes: %s"
                                                 % (dom_id, describe_ssh_classes(mixed))))
            uuid = valid[t.key]
            if uuid is not None:
                marker_domains.setdefault((t.account, uuid.split(":", 1)[1]), set()).add(dom_id)
    if "home" in enabled:
        for t in members:
            uuid = marker_key(views[t.key])[0]
            if uuid is None:
                continue
            doms = marker_domains.get((t.account, uuid.split(":", 1)[1]), set())
            if len(doms) > 1 and not any(i.code == "W_HOME_ID_CONFLICT" for i in t.issues):
                others = sorted(d for d in doms if d != t.domain)
                t.issues.append(rules.make_issue("W_HOME_ID_CONFLICT", "home-id %s is also used by domain %s"
                                                 % (uuid.split(":", 1)[1][:8], ", ".join(others))))
    records.sort(key=lambda r: (r["account"], r["id"]))
    return records


def _status_home(t: Target) -> Optional[str]:
    home = (t.status or {}).get("home")
    return home if isinstance(home, str) else None


def _marker_uuid(t: Target) -> Optional[str]:
    hid = (t.status or {}).get("home_id")
    if isinstance(hid, dict) and hid.get("present") and isinstance(hid.get("uuid"), str):
        return hid["uuid"].lower()
    return None


def _version_label(t: Target) -> str:
    s = t.status or {}
    if s.get("installed") is not True:
        return "not-installed"
    version = s.get("version")
    return version if isinstance(version, str) and version else "unknown"


def _short(fqdn: str) -> str:
    return fqdn.split(".", 1)[0]


def _sort_issues(issues: List[Any]) -> List[Any]:
    order = {code: index for index, code in enumerate(rules.RULES)}
    return sorted(issues, key=lambda i: (-SEVERITY_RANK[i.severity], order.get(i.code, 999)))


# --------------------------------------------------------------------------------------------------------------
# matrix, summary, compare
# --------------------------------------------------------------------------------------------------------------
def matrix(targets: Sequence[Target], account_order: Sequence[str]) -> Dict[str, Any]:
    """The group x account matrix: ``{accounts: [...], rows: [{group, cells: {account: symbol}}]}``."""
    accounts_present = {t.account for t in targets}
    accounts = [a for a in account_order if a in accounts_present]
    accounts += sorted(accounts_present - set(accounts))
    cells: Dict[str, Dict[str, List[str]]] = {}
    for t in targets:
        for group in t.host.groups or (NO_GROUP,):
            cells.setdefault(group, {}).setdefault(t.account, []).append(t.symbol)
    rows = []
    for group in sorted(cells, key=lambda g: (g == NO_GROUP, g.lower(), g)):
        row = OrderedDict()
        for account in accounts:
            symbols = cells[group].get(account)
            if symbols:
                row[account] = max(symbols, key=lambda s: SYMBOL_RANK.get(s, 0))
        rows.append({"group": group, "cells": row})
    return {"accounts": accounts, "rows": rows}


def _issue_summary(targets: Sequence[Target]) -> List[Dict[str, Any]]:
    per_code: Dict[str, List[Target]] = OrderedDict()
    for t in targets:
        for issue in t.issues:
            per_code.setdefault(issue.code, []).append(t)
    out = []
    for code, hits in per_code.items():
        rule = rules.RULES[code]
        out.append(OrderedDict([
            ("code", code), ("severity", rule.severity), ("count", len(hits)),
            ("hosts", len({t.host.fqdn for t in hits})), ("examples", sorted(t.key for t in hits)[:5]),
            ("hint", rule.hint),
        ]))
    out.sort(key=lambda i: (-SEVERITY_RANK[i["severity"]], -i["count"], i["code"]))
    return out


def summarize(targets: Sequence[Target], domains: Sequence[Mapping[str, Any]], run: RunInfo,
              account_order: Sequence[str]) -> "OrderedDict[str, Any]":
    by_sev = OrderedDict((s, 0) for s in SEVERITIES)
    for t in targets:
        for issue in t.issues:
            by_sev[issue.severity] += 1
    tsev = OrderedDict((s, 0) for s in ("ok", "info", "warn", "error"))
    for t in targets:
        tsev[t.severity] += 1
    versions = Counter(_version_label(t) for t in targets if t.status is not None)
    latest = (run.repo.get("latest") or {}).get("tag") if isinstance(run.repo.get("latest"), dict) else None
    reached = {t.host.fqdn for t in targets if t.reach == "ok"}
    incomplete = []
    for t in targets:
        if t.complete:
            continue
        errs = [i for i in t.issues if i.severity == "error"]
        incomplete.append(OrderedDict([("key", t.key), ("reach", t.reach if t.reach in REACH_VALUES else "error"),
                                       ("detail", errs[0].detail if errs else (t.error or t.reach))]))
    incomplete.sort(key=lambda i: i["key"])
    return OrderedDict([
        ("targets", len(targets)),
        ("collected", sum(1 for t in targets if t.collected)),
        ("absent", sum(1 for t in targets if t.absent)),
        ("incomplete", len(incomplete)),
        ("hosts", len({t.host.fqdn for t in targets})),
        ("hosts_reached", len(reached)),
        ("by_severity", by_sev),
        ("targets_by_severity", tsev),
        ("by_symbol", OrderedDict((s, n) for s, n in sorted(Counter(t.symbol for t in targets).items(),
                                                              key=lambda kv: -SYMBOL_RANK.get(kv[0], 0)))),
        ("versions", OrderedDict(sorted(versions.items(), key=_version_sort_key))),
        ("latest", latest),
        ("at_latest", sum(1 for t in targets if latest and _version_label(t) == latest)),
        ("drift", sum(1 for t in targets if any(i.code == "W_DRIFT" for i in t.issues))),
        ("issues", _issue_summary(targets)),
        ("matrix", matrix(targets, account_order)),
        ("incomplete_targets", incomplete),
        ("inconsistent_domains", sorted(d["id"] for d in domains if not d["consistent"])),
        ("changes", None),
        ("exit_code", 0),
    ])


def _version_sort_key(item: Tuple[str, int]) -> Tuple[int, Any]:
    parsed = parse_vtag(item[0])
    if parsed is not None:
        return (0, parsed)
    return (1, item[0])


def compare(current: Mapping[str, Any], previous: Mapping[str, Any]) -> "OrderedDict[str, Any]":
    """What changed between two fleet reports, per target key: version, symbol, issue codes."""
    prev = {t.get("key"): t for t in previous.get("targets") or [] if isinstance(t, dict) and t.get("key")}
    cur = {t["key"]: t for t in current.get("targets") or []}
    changed = []
    unchanged = 0
    for key in sorted(set(prev) & set(cur)):
        old, new = prev[key], cur[key]
        old_codes = {i.get("code") for i in old.get("issues") or [] if isinstance(i, dict)}
        new_codes = {i["code"] for i in new.get("issues") or []}
        old_v, new_v = _target_version(old), _target_version(new)
        if old_v == new_v and old.get("symbol") == new.get("symbol") and old_codes == new_codes:
            unchanged += 1
            continue
        changed.append(OrderedDict([
            ("key", key), ("version", [old_v, new_v]), ("symbol", [old.get("symbol"), new.get("symbol")]),
            ("new_issues", sorted(c for c in new_codes - old_codes if c)),
            ("resolved_issues", sorted(c for c in old_codes - new_codes if c)),
        ]))
    run = previous.get("run") if isinstance(previous.get("run"), dict) else {}
    return OrderedDict([
        ("against", run.get("id") if isinstance(run.get("id"), str) else None),
        ("added", sorted(set(cur) - set(prev))),
        ("removed", sorted(k for k in set(prev) - set(cur) if isinstance(k, str))),
        ("changed", changed),
        ("unchanged", unchanged),
    ])


def _target_version(t: Mapping[str, Any]) -> Optional[str]:
    dot = t.get("dotfiles")
    if not isinstance(dot, dict):
        return None
    if dot.get("installed") is not True:
        return "not-installed"
    return dot.get("version") if isinstance(dot.get("version"), str) else None


def exit_code(summary: Mapping[str, Any], fail_on: str) -> int:
    """DESIGN C.2: 0 clean, 1 warnings, 2 errors, 3 incomplete coverage; ``--fail-on`` sets the threshold."""
    if fail_on == "never":
        return 0
    if summary["incomplete"] > 0:
        return 3
    if summary["by_severity"]["error"] > 0:
        return 2
    if fail_on == "warn" and summary["by_severity"]["warn"] > 0:
        return 1
    return 0


# --------------------------------------------------------------------------------------------------------------
# the report document
# --------------------------------------------------------------------------------------------------------------
def _host_records(targets: Sequence[Target]) -> List[Dict[str, Any]]:
    by_host: "OrderedDict[str, List[Target]]" = OrderedDict()
    for t in sorted(targets, key=lambda x: x.host.fqdn):
        by_host.setdefault(t.host.fqdn, []).append(t)
    out = []
    for fqdn, group in by_host.items():
        host = group[0].host
        facts: Dict[str, str] = {}
        for t in group:
            if "os" in t.facts:
                facts = t.facts
                break
        reaches = [t.reach for t in group]
        if "ok" in reaches:
            reach = "ok"
        else:
            counts = Counter(reaches)
            reach = sorted(counts, key=lambda r: (-counts[r], REACH_VALUES.index(r) if r in REACH_VALUES else 99))[0]
        vias = {t.via for t in group}
        if "file" in vias:
            via = "file"
        elif "local" in vias:
            via = "local"
        elif any(t.mode == "root" and t.reach == "ok" for t in group):
            via = "root"
        elif any(t.reach == "ok" for t in group):
            via = "login"
        else:
            via = None
        tools = OrderedDict()
        for key in sorted(facts):
            if key.startswith("tool."):
                tools[key[5:]] = tool_version(facts[key])
        health = facts.get("vault.health") or None
        vault_reason, vault_rc = rules.vault_reason(facts)
        github = facts.get("github") or None
        out.append(OrderedDict([
            ("fqdn", fqdn), ("short", host.short), ("class", host.host_class), ("groups", list(host.groups)),
            ("jump", host.jump), ("jump_user", host.jump_user), ("reach", reach if reach in REACH_VALUES else "error"),
            ("via", via), ("reported_host", facts.get("hostname") or None), ("os", facts.get("os") or None),
            ("kernel", facts.get("kernel") or None), ("tools", tools),
            ("krb5", {"default_ccache": facts.get("krb5.default_ccache") or None}),
            ("vault", {"addr": facts.get("vault.addr") or None,
                       "health": health if health in ("ok", "standby", "sealed", "uninitialized", "unreachable",
                                                      "error", "skipped") else None,
                       "reason": vault_reason, "curl_rc": vault_rc}),
            ("github", github if github in ("ok", "unreachable", "skipped") else None),
            ("accounts_seen", sorted({t.account for t in group if t.collected or (t.reach == "ok" and not t.absent)})),
            ("accounts_absent", sorted({t.account for t in group if t.absent})),
            ("targets", len(group)),
        ]))
    return out


def _target_record(t: Target, ctx: rules.EvalContext) -> Dict[str, Any]:
    s = t.status
    checks = set(ctx.checks)

    def section(name: str, check: str) -> Any:
        if s is None or check not in checks:
            return None
        value = s.get(name)
        return value if isinstance(value, dict) else None

    dotfiles = None
    if s is not None and "dotfiles" in checks:
        integ = s.get("integrity") if isinstance(s.get("integrity"), dict) else {}
        safe = s.get("safe_mode") if isinstance(s.get("safe_mode"), dict) else None
        upd = s.get("update") if isinstance(s.get("update"), dict) else {}
        latest = upd.get("latest") if isinstance(upd.get("latest"), dict) else {}
        codes = {i.code for i in t.issues}
        update_available: Optional[bool] = "W_UPDATE_AVAILABLE" in codes
        if not update_available and s.get("installed") is not True:
            update_available = None
        dotfiles = OrderedDict([
            ("installed", s.get("installed") is True),
            ("version", _str(s.get("version"))), ("commit", _str(s.get("commit"))),
            ("release_id", _str(s.get("release_id"))), ("installed_at", _str(s.get("installed_at"))),
            ("installed_by", _str(s.get("installed_by"))),
            ("clone", s.get("clone") if isinstance(s.get("clone"), dict) else None),
            ("latest", ctx.latest), ("update_available", update_available),
            ("manifest", {"status": _str(integ.get("status")),
                          "sha256_ok": integ.get("manifest_sha256_ok") if isinstance(
                              integ.get("manifest_sha256_ok"), bool) else None}),
            ("drift", rules.drift_list(s)),
            ("legacy", s.get("legacy") if isinstance(s.get("legacy"), dict) else None),
            ("backups", s.get("backups") if isinstance(s.get("backups"), dict) else None),
            ("lock", s.get("lock") if isinstance(s.get("lock"), dict) else None),
            ("disabled", bool(safe and safe.get("reason") in ("file", "host-file"))),
            ("safe_mode", safe),
            ("update_check", {"status": _str(latest.get("status")),
                              "checked": latest.get("checked") if isinstance(latest.get("checked"), int)
                              and not isinstance(latest.get("checked"), bool) else None,
                              "failing": upd.get("check_failing") is True}),
        ])
    kerberos = None
    if s is not None and "kerberos" in checks:
        krb = s.get("kerberos") if isinstance(s.get("kerberos"), dict) else {}
        kinit = t.facts.get("kinit")
        kerberos = OrderedDict([
            ("k5login", krb.get("k5login") if isinstance(krb.get("k5login"), dict) else None),
            ("keytab", krb.get("keytab") if isinstance(krb.get("keytab"), dict) else None),
            ("ccache", krb.get("ccache") if isinstance(krb.get("ccache"), dict) else None),
            ("kinit", kinit if kinit in ("ok", "failed", "no-keytab", "skipped") else None),
        ])
    vault_token = None
    if s is not None and "vault" in checks:
        vault = s.get("vault") if isinstance(s.get("vault"), dict) else {}
        vault_token = {"file": vault.get("token_file") is True,
                       "reachable": vault.get("reachable") if isinstance(vault.get("reachable"), bool) else None}
    sessions = t.facts.get("sessions", "")
    return OrderedDict([
        ("key", t.key), ("host", t.host.fqdn), ("short", t.host.short), ("account", t.account), ("kind", t.kind),
        ("host_class", t.host.host_class), ("groups", list(t.host.groups)),
        ("access", [a.to_json() for a in t.attempts]),
        ("reach", t.reach if t.reach in REACH_VALUES else "error"), ("collected", t.collected), ("absent", t.absent),
        ("symbol", t.symbol), ("home", _str((s or {}).get("home"))), ("domain", t.domain),
        ("dotfiles", dotfiles), ("packages", section("packages", "packages")), ("shells", section("shells", "shells")),
        ("kerberos", kerberos), ("ssh", section("ssh", "ssh")), ("git", section("git", "git")),
        ("vault_token", vault_token), ("secrets_scan", section("secrets_scan", "secrets")),
        ("sessions", int(sessions) if sessions.isdigit() else None),
        ("issues", [i.to_json() for i in t.issues]), ("severity", t.severity),
        ("collected_at", t.collected_at if isinstance(t.collected_at, str) else None),
        ("collector", OrderedDict([("via", t.via if t.via in ("ssh", "local", "file") else "file"),
                                   ("mode", t.mode if t.mode in ("login", "root") else None), ("run", t.run)])),
    ])


def _str(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def build_report(run: RunInfo, targets: Sequence[Target], domains: Sequence[Dict[str, Any]],
                 ctx: rules.EvalContext, account_order: Sequence[str],
                 previous: Optional[Mapping[str, Any]] = None) -> "OrderedDict[str, Any]":
    """The ``mu2edaq-dotfiles/fleet-report/1`` document (not yet redacted; ``render_json`` does that)."""
    ordered = sorted(targets, key=lambda t: (t.host.fqdn, _account_rank(account_order, t.account), t.account))
    run.warnings.extend(w for w in ctx.warnings if w not in run.warnings)
    repo = OrderedDict((k, run.repo.get(k)) for k in ("url", "latest", "releases", "error"))
    doc = OrderedDict([
        ("schema", SCHEMA_REPORT),
        ("run", run.run_json()),
        ("repo", repo),
        ("inventory", run.inventory),
        ("hosts", _host_records(ordered)),
        ("domains", list(domains)),
        ("targets", [_target_record(t, ctx) for t in ordered]),
    ])
    summary = summarize(ordered, domains, run, account_order)
    if previous is not None:
        summary["changes"] = compare(doc, previous)
    summary["exit_code"] = exit_code(summary, run.fail_on)
    doc["summary"] = summary
    return doc


def _account_rank(order: Sequence[str], account: str) -> int:
    try:
        return list(order).index(account)
    except ValueError:
        return len(order)
