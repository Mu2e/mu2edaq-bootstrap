"""The rules table (every issue code of DESIGN C.2, each with a remediation hint) and per-target evaluation.

``RULES`` maps a code to its :class:`Rule`: fixed severity (the C.2 table: ``E_`` error, ``W_`` warn, ``I_`` info),
the *check* that enables it, a one-line title and the remediation hint. :func:`evaluate` turns one collected
:class:`~mu2edaq_bootstrap.report.model.Target` into issues:

1. **Coverage first.** An absent account gives ``I_ACCOUNT_ABSENT`` (info even where ``expected_on`` lists the host
   class; the detail says so). A target that was not collected gives ``E_UNREACHABLE`` (dns, refused, timeout,
   unreachable, jump down, throttled, no access path, cancelled), ``E_AUTH_DENIED`` (every access mode was
   denied), or ``E_TOOL_BROKEN`` (the host was reached but the payload or the staged status failed). A target
   with an attempt the host's new-connection rate limit refused gets ``I_THROTTLED`` as well (contract 1.6).
   A status whose ``home_stat.exists`` is false (the home does not exist; status exits 4 with its document) gives
   only ``E_HOME_MISSING`` where ``expected_on`` lists the host class, else ``I_NO_HOME``, plus the host facts of
   step 4; one whose ``home_stat.enterable`` is false (the account cannot enter its home: the MC-1 root:root 0750
   provisioning bug) gives only ``E_HOME_NOT_OWNED`` / ``E_HOME_NOT_WRITABLE`` and the host facts. Steps 2 and 3
   are skipped then, as deploy's plan skips or blocks the target.
2. **Issues the staged status reported** (``issues`` of status/1) are kept, with the table's severity; unknown
   codes are dropped and reported as run warnings.
3. **Issues derived from the status fields**, so the report does not depend on the status emitting every code.
   When both exist for a code, the status's own detail wins.
4. **Issues derived from operator-side knowledge**: the release list of the repository (``W_UPDATE_AVAILABLE``,
   ``E_TAG_MISMATCH``), host facts from the collector (``I_ACTIVE_SESSIONS``, the opt-in ``keytab-kinit`` and
   ``ssh-probe`` checks, Vault health from the ``network`` check).

Domain-level issues (``I_SHARED_HOME``, ``W_HOME_ID_CONFLICT`` for a marker seen on two different homes,
``W_DOMAIN_MIXED_SSH_CLASS`` for a domain whose hosts map to different ssh classes) are
added by ``aggregate.py`` through :func:`make_issue`.

``--checks`` selects check groups (:data:`CHECKS`); ``all`` means :data:`DEFAULT_CHECKS`, the opt-ins
(:data:`OPT_IN_CHECKS`) must be named. ``core`` rules (coverage, root path, broken tools, active sessions) always
apply.
"""

from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

from ..versions import parse_vtag
from .model import SEVERITY_RANK, Issue, Target

__all__ = [
    "BACKUPS_LARGE_BYTES",
    "BACKUPS_LARGE_COUNT",
    "CHECKS",
    "DEFAULT_CHECKS",
    "EvalContext",
    "OPT_IN_CHECKS",
    "RULES",
    "Rule",
    "drift_list",
    "evaluate",
    "make_issue",
    "parse_checks",
    "target_severity",
    "vault_reason",
]

#: Check groups that ``all`` selects.
DEFAULT_CHECKS = ("dotfiles", "home", "packages", "shells", "kerberos", "ssh", "git", "vault", "secrets", "network")
#: Checks that run only when named: a keytab kinit into a ``MEMORY:`` cache, and real ssh connections.
OPT_IN_CHECKS = ("keytab-kinit", "ssh-probe")
#: Every check name ``--checks`` accepts (besides ``all``).
CHECKS = DEFAULT_CHECKS + OPT_IN_CHECKS

#: ``W_BACKUPS_LARGE`` thresholds: total size of ``~/.mu2edaq/backups`` or number of backup sets.
BACKUPS_LARGE_BYTES = 256 * 1024 * 1024
BACKUPS_LARGE_COUNT = 30


@dataclass(frozen=True)
class Rule:
    code: str
    severity: str
    check: str
    title: str
    hint: str


_R = Rule
#: The rules table: every issue code of DESIGN C.2, in C.2 order.
RULES: "OrderedDict[str, Rule]" = OrderedDict((r.code, r) for r in (
    # ---- error -------------------------------------------------------------------------------------------------
    _R("E_UNREACHABLE", "error", "core", "host or account not reachable",
       "Check that the host is up and reachable from this machine (ssh -v), and for jumped hosts the jump host and "
       "--jump-user; then rerun the report for it (--hosts HOST)."),
    _R("E_AUTH_DENIED", "error", "core", "every access mode was denied",
       "Get a valid Kerberos ticket (kinit) and make sure your principal is in the account's ~/.k5login; where the "
       "host class allows it, use --access root."),
    _R("E_HOME_MISSING", "error", "home", "the account's home directory does not exist",
       "Create the home with the right owner (Ansible fix_home_ownership, or mkhomedir_helper ACCOUNT); deploy skips "
       "the target until then."),
    _R("E_HOME_NOT_OWNED", "error", "home", "the home directory is not owned by the account",
       "chown ACCOUNT: HOME (Ansible fix_home_ownership); until then deploy can only use the root path."),
    _R("E_HOME_NOT_WRITABLE", "error", "home", "the account cannot write its home directory",
       "Check the home's mode, a read-only mount or a full filesystem (df -h HOME)."),
    _R("E_SHELL_INVALID", "error", "shells", "the login shell is missing or does not allow logins",
       "Give the account a valid login shell (/bin/bash) in its passwd/LDAP entry."),
    _R("E_GIT_MISSING", "error", "git", "git is not installed",
       "Install git on the host (dnf install git): install, update and the update check need it."),
    _R("E_CLONE_BROKEN", "error", "dotfiles", "~/.mu2edaq/bootstrap is not a usable clone",
       "Move ~/.mu2edaq/bootstrap aside and reinstall (mu2edaq-dotfiles-deploy install --targets ACCOUNT@HOST); "
       "the clone is recreated."),
    _R("E_TAG_MISMATCH", "error", "dotfiles", "installed or cloned commit differs from the signed release tag",
       "Do not trust this install: run mu2edaq-dotfiles verify, then reinstall the release from its verified tag."),
    _R("E_MANIFEST_CORRUPT", "error", "dotfiles", "MANIFEST missing, unreadable or not matching INSTALLED.json",
       "Run ~/.mu2edaq/current/bin/mu2edaq-dotfiles repair (restores MANIFEST and the managed files; an "
       "installed release's tool, never the clone's)."),
    _R("E_RC_SYNTAX", "error", "shells", "a login file has a syntax error",
       "Run mu2edaq-dotfiles doctor; fix the file under ~/.mu2edaq/local/ or run mu2edaq-dotfiles repair."),
    _R("E_LOCK_STALE", "error", "dotfiles", "a stale install or check lock (interrupted run)",
       "A previous install was interrupted: run mu2edaq-dotfiles repair (it clears the stale lock)."),
    _R("E_TOOL_BROKEN", "error", "core", "a tool (or the staged status itself) is present but fails",
       "Run mu2edaq-dotfiles doctor on the host; reinstall the tool (mu2edaq-dotfiles install --packages-only) "
       "or fix what the detail names."),
    _R("E_INSTALL_FAILED", "error", "dotfiles", "the last install did not complete",
       "current is dangling or a release staging directory was left behind: run mu2edaq-dotfiles repair, or "
       "mu2edaq-dotfiles rollback."),
    _R("E_TRUST", "error", "dotfiles", "release signature trust failed",
       "Do not install: check ~/.mu2edaq/state/trust-pinned and the release signing key (docs/OPERATIONS.md); "
       "reinstall with --trust-fingerprint only after verifying the key out of band."),
    # ---- warn --------------------------------------------------------------------------------------------------
    _R("W_NOT_INSTALLED", "warn", "dotfiles", "the managed dotfiles are not installed",
       "Install with mu2edaq-dotfiles-deploy install --targets ACCOUNT@HOST --version vX.Y.Z."),
    _R("W_UPDATE_AVAILABLE", "warn", "dotfiles", "a newer release is available",
       "Update with mu2edaq-dotfiles-deploy update (or accept the update prompt at the next login)."),
    _R("W_DRIFT", "warn", "dotfiles", "managed files differ from the MANIFEST",
       "Review with mu2edaq-dotfiles diff; move local changes to ~/.mu2edaq/local/ and run mu2edaq-dotfiles repair."),
    _R("W_LEGACY_BLOCK", "warn", "dotfiles", "a mu2edaq-controlroom block is still in a login file",
       "Move the '# >>> mu2edaq-controlroom >>>' block to ~/.mu2edaq/local/env.sh (install does this itself)."),
    _R("W_LEGACY_FILES", "warn", "dotfiles", "legacy login files need manual review",
       "Hand-edited legacy files are listed for review: move wanted content to ~/.mu2edaq/local/; install backs the "
       "originals up under ~/.mu2edaq/backups/."),
    _R("W_KEYTAB_MISSING", "warn", "kerberos", "the group keytab is missing",
       "Install the group keytab as ~/.krb5/ACCOUNT.keytab (mode 0600) or set KRB_FALLBACK_KEYTAB; the group "
       "kinit is skipped until then."),
    _R("W_KEYTAB_PERMS", "warn", "kerberos", "a keytab is readable by others or not owned by the account",
       "chmod 0600 the keytab and make the account its owner."),
    _R("W_KEYTAB_PRINCIPAL_UNKNOWN", "warn", "kerberos", "a keytab holds principals that are not known group principals",
       "Check where the keytab came from; only the principals of config/kerberos-principals.yaml belong there."),
    _R("W_KEYTAB_KINIT_FAILED", "warn", "keytab-kinit", "kinit with the group keytab failed",
       "Compare the keytab's key version (klist -k) with the KDC and refresh the keytab from Vault."),
    _R("W_K5LOGIN_MISSING", "warn", "kerberos", "~/.k5login is missing",
       "Create ~/.k5login (owned by the account, mode 0644 or stricter) listing the operators' principals."),
    _R("W_K5LOGIN_PERMS", "warn", "kerberos", "~/.k5login has unsafe ownership or mode",
       "Make ~/.k5login owned by the account and not writable by group or others (chmod 0644)."),
    _R("W_K5LOGIN_MALFORMED", "warn", "kerberos", "~/.k5login has malformed or duplicate lines",
       "Fix the listed lines: one principal@REALM per line, no duplicates."),
    _R("W_SSH_PERMS", "warn", "ssh", "~/.ssh, its config or private keys have unsafe permissions",
       "chmod 0700 ~/.ssh and 0600 ~/.ssh/config and the private keys; the account must own them."),
    _R("W_SSH_CONFIG_PARSE", "warn", "ssh", "ssh -G rejects ~/.ssh/config",
       "Check ~/.ssh/config.local for syntax errors, then run mu2edaq-dotfiles repair."),
    _R("W_SSH_EXPECTATION", "warn", "ssh", "ssh does not resolve as expected",
       "Compare ssh -G DEST with config/ssh-expectations.yaml; look for overrides in ~/.ssh/config.local."),
    _R("W_SSH_SELECTOR", "warn", "packages", "ssh-selector or its inventory is missing",
       "Install mu2edaq-cluster-tools (mu2edaq-dotfiles install --packages-only); it provides ssh-selector and "
       "~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml."),
    _R("W_TOOL_MISSING", "warn", "packages", "a required tool or package is missing",
       "Install it with mu2edaq-dotfiles install --packages-only (user space) or from the OS packages."),
    _R("W_SECRET_IN_DOTFILE", "warn", "secrets", "secret-looking values in login files, or an open secrets.env",
       "Move the exports to ~/.mu2edaq/secrets.env (mode 0600) or Vault, remove them from the login file and "
       "rotate the exposed secret."),
    _R("W_SHARED_VAULT_TOKEN", "warn", "vault", "a shared ~/.vault-token exists in the group account",
       "Remove ~/.vault-token; mu2e-vault-login keeps the token in the shell environment only."),
    _R("W_VAULT_UNREACHABLE", "warn", "vault", "Vault (openbao on mu2e-mgr-01:8200) is not reachable",
       "Check that openbao is up and that port 8200 on mu2e-mgr-01 is reachable from the host; the network check's "
       "detail names the reason (dns, refused, timeout, tls) and its hint who fixes it."),
    _R("W_UPDATE_CHECK_FAILING", "warn", "dotfiles", "the background update check fails",
       "Check GitHub reachability from the host, then run mu2edaq-dotfiles update --check."),
    _R("W_BACKUPS_LARGE", "warn", "dotfiles", "~/.mu2edaq/backups is large",
       "Prune old backup sets under ~/.mu2edaq/backups/ after review."),
    _R("W_HOME_ID_CONFLICT", "warn", "home", "the home-id marker does not belong to this home",
       "The home was copied or moved: remove ~/.mu2edaq/state/home-id; the next install writes a new one."),
    _R("W_DOMAIN_MIXED_SSH_CLASS", "warn", "home", "the hosts of one home domain map to different ssh classes",
       "One install writes one ~/.ssh for every host of a home domain, so deploy refuses this domain "
       "(E_DOMAIN_MIXED_SSH_CLASS): give these hosts one ssh class in config/host-classes.yaml (a rule's own "
       "ssh_class; the ssh class follows the home domain), run tools/render-config.py, then deploy."),
    _R("W_CCACHE_SHARED", "warn", "kerberos", "a person's ticket sits in the shared credential cache",
       "kdestroy that cache, or run mu2edaq-dotfiles doctor --clean-caches."),
    _R("W_STALE_CACHES", "warn", "kerberos", "stale private credential caches",
       "Remove them with mu2edaq-dotfiles doctor --clean-caches."),
    _R("W_DISABLED", "warn", "dotfiles", "the dotfiles are disabled by a kill switch",
       "Run mu2edaq-dotfiles enable [--host] once the reason for disabling is fixed."),
    _R("W_TCSHRC_SHADOW", "warn", "shells", "~/.tcshrc shadows the managed ~/.cshrc",
       "Move the content of ~/.tcshrc to ~/.mu2edaq/local/ and remove the file."),
    # ---- info --------------------------------------------------------------------------------------------------
    _R("I_ACCOUNT_ABSENT", "info", "core", "the account does not exist on the host",
       "No action, unless config/accounts.yaml expected_on lists this host class: then create the account."),
    _R("I_NO_HOME", "info", "home", "the account has no home on this host (not expected there)",
       "No action: deploy skips the target."),
    _R("I_ROOT_PATH_USED", "info", "core", "login as the account was denied; the root path was used",
       "Add the operator principal to ~/.k5login if login access is wanted."),
    _R("I_SHARED_HOME", "info", "home", "the home is shared with other hosts (one home domain)",
       "Install once per home domain; the other members see the same files."),
    _R("I_K5LOGIN_OPERATOR_ABSENT", "info", "kerberos", "the operator principal is not in ~/.k5login",
       "Add it if this operator needs login access to the account."),
    _R("I_ACTIVE_SESSIONS", "info", "core", "the account has active login sessions",
       "Coordinate with the users before installing; running shells keep the old environment."),
    _R("I_THROTTLED", "info", "core", "the host's new-connection rate limit refused a session (retried)",
       "Use --access root for hosts with many accounts (one session per host), or slow the pacing down "
       "(--connect-rate-per-host, --connect-rate-window-s); the limit counts every user's connections through the "
       "same gateway."),
))
del _R


def make_issue(code: str, detail: str, hint: Optional[str] = None) -> Issue:
    """An :class:`Issue` for ``code`` with the table's severity and (unless given) hint.

    :raises KeyError: for a code that is not in :data:`RULES`.
    """
    rule = RULES[code]
    return Issue(code=code, severity=rule.severity, detail=_clip(detail), hint=hint or rule.hint)


def parse_checks(values: Optional[Sequence[str]]) -> Tuple[str, ...]:
    """Expand ``--checks`` values (comma lists; ``all`` = :data:`DEFAULT_CHECKS`) into an ordered tuple.

    :raises ValueError: for an unknown check name.
    """
    words: List[str] = []
    for value in values or ("all",):
        words.extend(w.strip() for w in str(value).split(",") if w.strip())
    chosen: List[str] = []
    for word in words or ["all"]:
        names = DEFAULT_CHECKS if word == "all" else (word,)
        for name in names:
            if name not in CHECKS:
                raise ValueError("unknown check %r (choose from all, %s)" % (name, ", ".join(CHECKS)))
            if name not in chosen:
                chosen.append(name)
    return tuple(c for c in CHECKS if c in chosen)


def target_severity(issues: Iterable[Issue]) -> str:
    """The worst severity of ``issues``; ``ok`` when there is none."""
    worst = "ok"
    for issue in issues:
        if SEVERITY_RANK.get(issue.severity, 0) > SEVERITY_RANK[worst]:
            worst = issue.severity
    return worst


@dataclass
class EvalContext:
    """Operator-side knowledge used by :func:`evaluate`.

    :ivar checks: enabled check groups.
    :ivar releases: release tag -> commit, from the repository (empty when unknown).
    :ivar latest: latest release tag, or ``None``.
    :ivar host_facts: host FQDN -> collector facts of the host (``vault.health``, ...).
    :ivar warnings: run-level warnings collected during evaluation (unknown status issue codes, ...).
    """

    checks: Tuple[str, ...] = DEFAULT_CHECKS
    releases: Dict[str, str] = field(default_factory=dict)
    latest: Optional[str] = None
    host_facts: Dict[str, Dict[str, str]] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)


class _Issues(object):
    """Ordered issue set, one issue per code. The status's own issues come first and win over the report's
    derivations; a code the status reports more than once gets its distinct details joined with "; " (the rule
    mu2edaq-dotfiles status itself applies, A4 hand-off 2.4), so no detail of the host is lost."""

    def __init__(self, checks: Set[str]) -> None:
        self.checks = checks
        self.items: "OrderedDict[str, Issue]" = OrderedDict()

    def enabled(self, check: str) -> bool:
        return check == "core" or check in self.checks

    def add(self, code: str, detail: str, check: Optional[str] = None, hint: Optional[str] = None,
            merge: bool = False) -> None:
        rule = RULES[code]
        if not self.enabled(check or rule.check):
            return
        if code in self.items:
            if merge:
                old = self.items[code]
                parts = [d for d in old.detail.split("; ") if d]
                if detail and detail not in parts:
                    self.items[code] = make_issue(code, "; ".join(parts + [detail]), old.hint)
            return
        self.items[code] = make_issue(code, detail, hint)


def evaluate(t: Target, ctx: EvalContext) -> List[Issue]:
    """Return the issues of one target (see the module documentation), sorted by severity, then code."""
    out = _Issues(set(ctx.checks))
    reach_detail = _reach_detail(t)
    if t.absent:
        where = "no passwd entry for %s on %s" % (t.account, t.host.short)
        if t.expected:
            where += " (config/accounts.yaml expects it on %s hosts)" % (t.host.host_class or "this class")
        out.add("I_ACCOUNT_ABSENT", where)
        return _sorted(out)
    if t.root_used and any(a.reach == "auth_denied" for a in t.attempts):
        out.add("I_ROOT_PATH_USED", "login as %s was denied; collected through root/runuser" % t.account)
    throttled = sum(1 for a in t.attempts if a.reach == "throttled")
    if throttled:
        out.add("I_THROTTLED", "%s's new-connection rate limit refused %d session(s)%s" % (
            t.host.short, throttled, "; collected after the backoff" if t.reach == "ok" else ""))
    if t.status is None:
        if t.reach == "auth_denied":
            modes = ", ".join(sorted({a.mode for a in t.attempts})) or "login"
            out.add("E_AUTH_DENIED", "access denied (%s)" % modes)
        elif t.reach == "ok":
            out.add("E_TOOL_BROKEN", t.error or "no usable status output from the staged mu2edaq-dotfiles status")
        else:
            out.add("E_UNREACHABLE", reach_detail)
        return _sorted(out)

    s = t.status
    home_stat = _dict(s.get("home_stat"))
    if home_stat.get("exists") is False or home_stat.get("enterable") is False:
        # A home that does not exist, or that the account cannot enter (status/1 describes it, exit 4; INTERFACES
        # 9.4): E_HOME_MISSING or I_NO_HOME, or E_HOME_NOT_OWNED / E_HOME_NOT_WRITABLE, says it all, as deploy's
        # plan skips or blocks the target; nothing else in the document describes the home. Host facts (Vault
        # health, sessions, the opt-in probes) still apply.
        _derive_home(out, t, s)
        _derive_facts(out, t, ctx)
        return _sorted(out)
    _status_issues(out, t, s, ctx)
    _derive_home(out, t, s)
    _derive_shells(out, s)
    _derive_dotfiles(out, t, s, ctx)
    _derive_git(out, s)
    _derive_packages(out, s)
    _derive_kerberos(out, t, s)
    _derive_ssh(out, s)
    _derive_vault(out, s)
    _derive_secrets(out, s)
    _derive_facts(out, t, ctx)
    return _sorted(out)


# --------------------------------------------------------------------------------------------------------------
# derivations
# --------------------------------------------------------------------------------------------------------------
def _status_issues(out: _Issues, t: Target, s: Mapping[str, Any], ctx: EvalContext) -> None:
    for raw in _list(s.get("issues")):
        if not isinstance(raw, dict):
            continue
        code = raw.get("code")
        if code not in RULES:
            ctx.warnings.append("%s: status reported an unknown issue code %r (ignored)" % (t.key, code))
            continue
        detail = raw.get("detail") if isinstance(raw.get("detail"), str) else ""
        hint = raw.get("hint") if isinstance(raw.get("hint"), str) and raw.get("hint") else None
        out.add(code, detail or RULES[code].title, hint=hint, merge=True)


def _derive_home(out: _Issues, t: Target, s: Mapping[str, Any]) -> None:
    hs = _dict(s.get("home_stat"))
    if hs.get("exists") is False:
        if t.expected:
            out.add("E_HOME_MISSING", "%s does not exist" % (s.get("home") or "the home directory"))
        else:
            out.add("I_NO_HOME", "%s does not exist; the account is not expected on %s hosts"
                    % (s.get("home") or "the home directory", t.host.host_class or "these"))
        return
    if hs.get("owner_ok") is False:
        out.add("E_HOME_NOT_OWNED", "%s is owned by %s, not %s" % (s.get("home") or "home", hs.get("owner") or "?",
                                                                   t.account))
    if hs.get("enterable") is False:
        out.add("E_HOME_NOT_WRITABLE", "%s cannot even be entered by %s (mode %s, owner %s): nothing in it was read"
                % (s.get("home") or "home", t.account, hs.get("mode") or "?", hs.get("owner") or "?"))
    elif hs.get("writable") is False:
        out.add("E_HOME_NOT_WRITABLE", "%s is not writable by %s" % (s.get("home") or "home", t.account))
    hid = s.get("home_id")
    if isinstance(hid, dict) and hid.get("present") and hid.get("valid") is False:
        out.add("W_HOME_ID_CONFLICT", "home-id %s was written for %s (inode %s) on %s"
                % (_short_uuid(hid.get("uuid")), hid.get("path") or "?", hid.get("inode"), hid.get("host") or "?"))


def _derive_shells(out: _Issues, s: Mapping[str, Any]) -> None:
    sh = _dict(s.get("shells"))
    if sh.get("login_ok") is False:
        out.add("E_SHELL_INVALID", "login shell %s" % (sh.get("login") or "(none)"))
    bad = ["%s (%s -n)" % (e.get("file"), e.get("shell")) for e in _list(sh.get("syntax"))
           if isinstance(e, dict) and e.get("ok") is False]
    if bad:
        out.add("E_RC_SYNTAX", _join(bad))
    if sh.get("tcshrc"):
        out.add("W_TCSHRC_SHADOW", "~/.tcshrc exists")


def _derive_dotfiles(out: _Issues, t: Target, s: Mapping[str, Any], ctx: EvalContext) -> None:
    installed = s.get("installed") is True
    version = s.get("version") if isinstance(s.get("version"), str) else None
    safe = _dict(s.get("safe_mode"))
    lock = _dict(s.get("lock"))
    if safe.get("current") == "dangling":
        out.add("E_INSTALL_FAILED", "~/.mu2edaq/current points to a missing release")
    staging = [p for p in _list(lock.get("staging")) if isinstance(p, str)]
    if staging and _dict(lock.get("install")).get("state", "free") == "free":
        out.add("E_INSTALL_FAILED", "release staging left behind: %s" % _join(staging))
    stale = ["%s lock held by %s for %ss" % (name, _dict(lock.get(name)).get("owner") or "?",
                                              _dict(lock.get(name)).get("age_s"))
             for name in ("install", "check") if _dict(lock.get(name)).get("state") == "stale"]
    if stale:
        out.add("E_LOCK_STALE", _join(stale))
    if not installed:
        if safe.get("current") != "dangling":
            out.add("W_NOT_INSTALLED", "no managed release in ~/.mu2edaq/current")
    integ = _dict(s.get("integrity"))
    status = integ.get("status")
    if status in ("manifest-missing", "manifest-corrupt"):
        out.add("E_MANIFEST_CORRUPT", "MANIFEST: %s" % status)
    elif integ.get("manifest_sha256_ok") is False:
        out.add("E_MANIFEST_CORRUPT", "MANIFEST does not match manifest_sha256 of INSTALLED.json")
    elif status == "error":
        out.add("E_TOOL_BROKEN", "the integrity check failed")
    # ~/.tcshrc is an "unexpected" integrity finding (INTERFACES 9.1), but status reports it once, as
    # W_TCSHRC_SHADOW, and leaves it out of W_DRIFT (A4 hand-off 2.4); the report does the same.
    full = _drift(s)
    drift = [(p, k) for p, k in full if p != ".tcshrc"]
    if drift or (status == "drift" and not full):
        counts = []
        for kind in ("modified", "missing", "unexpected"):
            n = sum(1 for _p, k in drift if k == kind)
            if n:
                counts.append("%d %s" % (n, kind))
        out.add("W_DRIFT", "%s: %s" % (", ".join(counts) or "drift", _join([p for p, _k in drift])))
    clone = _dict(s.get("clone"))
    if clone.get("present") and clone.get("ok") is False:
        out.add("E_CLONE_BROKEN", "~/.mu2edaq/bootstrap is not a usable git clone")
    # operator-side release knowledge
    commit = s.get("commit") if isinstance(s.get("commit"), str) else None
    if installed and version and parse_vtag(version) and version in ctx.releases and commit \
            and commit != ctx.releases[version]:
        out.add("E_TAG_MISMATCH", "installed %s is commit %s; the release tag points at %s"
                % (version, commit[:12], ctx.releases[version][:12]))
    ctag, chead = clone.get("tag"), clone.get("head")
    if isinstance(ctag, str) and ctag in ctx.releases and isinstance(chead, str) and chead != ctx.releases[ctag]:
        out.add("E_TAG_MISMATCH", "clone HEAD %s is not the commit of %s (%s)"
                % (chead[:12], ctag, ctx.releases[ctag][:12]))
    upd = _dict(s.get("update"))
    if installed and version and parse_vtag(version):
        newer = None
        if ctx.latest and parse_vtag(ctx.latest) and parse_vtag(ctx.latest) > parse_vtag(version):
            newer = ctx.latest
        elif not ctx.latest and upd.get("available") is True:
            newer = _dict(upd.get("latest")).get("tag") or "a newer release"
        if newer:
            out.add("W_UPDATE_AVAILABLE", "%s installed, %s released" % (version, newer))
    latest = _dict(upd.get("latest"))
    lstatus = latest.get("status") if isinstance(latest.get("status"), str) else ""
    if upd.get("check_failing") is True or lstatus.startswith("error:"):
        out.add("W_UPDATE_CHECK_FAILING", "state/latest: %s" % (lstatus or "error"))
    if lstatus.startswith("rejected:"):
        out.add("E_TRUST", "update candidate %s was rejected (%s)" % (latest.get("tag") or "?", lstatus[9:] or "?"))
    trust = _dict(s.get("trust"))
    if installed and parse_vtag(version or "") and not _list(trust.get("pinned")):
        out.add("E_TRUST", "no pinned signer list (state/trust-pinned/signers.fpr)")
    if trust.get("signer_pinned") is False:
        out.add("E_TRUST", "release signer %s is not in the pinned list" % (trust.get("signer_fpr") or "?"))
    backups = _dict(s.get("backups"))
    nbytes, count = backups.get("bytes"), backups.get("count")
    if (_is_int(nbytes) and nbytes > BACKUPS_LARGE_BYTES) or (_is_int(count) and count > BACKUPS_LARGE_COUNT):
        out.add("W_BACKUPS_LARGE", "%s backup sets, %s" % (count, _human_bytes(nbytes)))
    if safe.get("reason") in ("file", "host-file"):
        out.add("W_DISABLED", "~/.mu2edaq/disable%s exists" % (".<host>" if safe.get("reason") == "host-file" else ""))
    legacy = _dict(s.get("legacy"))
    blocks = [p for p in _list(legacy.get("controlroom_block")) if isinstance(p, str)]
    if blocks:
        out.add("W_LEGACY_BLOCK", "controlroom block in %s" % _join(blocks))
    files = [f for f in _list(legacy.get("files")) if isinstance(f, dict)]
    edited = [str(f.get("path")) for f in files if f.get("class") == "hand-edited"]
    leftover = [str(f.get("path")) for f in files if f.get("class") == "pristine"] if installed else []
    helpers = [p for p in _list(legacy.get("helpers")) if isinstance(p, str)]
    parts = []
    if edited:
        parts.append("hand-edited: %s" % _join(edited))
    if leftover:
        parts.append("legacy files left: %s" % _join(leftover))
    if helpers:
        parts.append("stale helpers: %s" % _join(helpers))
    if parts:
        out.add("W_LEGACY_FILES", "; ".join(parts))


def _derive_git(out: _Issues, s: Mapping[str, Any]) -> None:
    git = _dict(s.get("git"))
    if "version" in git and git.get("version") is None:
        out.add("E_GIT_MISSING", "git not found on PATH")


#: The supporting package that provides ssh-selector (config/packages.yaml).
SELECTOR_PACKAGE = "mu2edaq-cluster-tools"


def _derive_packages(out: _Issues, s: Mapping[str, Any]) -> None:
    pk = _dict(s.get("packages"))
    missing, broken = [], []
    for tool in _list(pk.get("tools")):
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "?")
        if tool.get("required") and tool.get("found") is False:
            missing.append(name)
        elif tool.get("found") and tool.get("ok") is False:
            want = tool.get("min_version")
            broken.append("%s %s%s" % (name, tool.get("version") or "", " (needs %s)" % want if want else ""))
    drift = []
    # ssh-selector is expected only where packages.tsv releases mu2edaq-cluster-tools (a package with a ref), the
    # condition status applies (A4 hand-off 2.4, INTERFACES 17.1 OD-11).
    selector_expected = False
    for pkg in _list(pk.get("packages")):
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name") or "?")
        if name == SELECTOR_PACKAGE and pkg.get("ref"):
            selector_expected = True
        state = pkg.get("status")
        if state == "not-installed" and pkg.get("ref"):
            missing.append("package %s" % name)
        elif state == "error":
            broken.append("package %s (status failed)" % name)
        elif state == "drift":
            drift.append(name)
    if missing:
        out.add("W_TOOL_MISSING", _join(missing))
    if broken:
        out.add("E_TOOL_BROKEN", _join([b.strip() for b in broken]))
    if drift:
        out.add("W_DRIFT", "package drift: %s" % _join(drift), check="packages")
    sel = _dict(_dict(s.get("ssh")).get("selector"))
    if sel and selector_expected:
        if sel.get("present") is False:
            out.add("W_SSH_SELECTOR", "ssh-selector is not installed")
        elif sel.get("config") is None and "config" in sel:
            out.add("W_SSH_SELECTOR", "no mu2e_daq.yaml for ssh-selector (SSH_SELECTOR_CONFIG)")
        elif sel.get("ok") is False:
            out.add("W_SSH_SELECTOR", "ssh-selector fails")


def _derive_kerberos(out: _Issues, t: Target, s: Mapping[str, Any]) -> None:
    krb = _dict(s.get("kerberos"))
    k5 = _dict(krb.get("k5login"))
    # A missing .k5login or group keytab matters only for the group accounts of config/accounts.yaml (a target
    # with a kind); status gates both codes on generated/accounts.tsv, the same table (A4 hand-off R12).
    group = t.kind is not None
    if k5.get("present") is False:
        if group:
            out.add("W_K5LOGIN_MISSING", "~/.k5login does not exist")
    elif k5:
        if k5.get("owner_ok") is False or _mode_bits(k5.get("mode")) & 0o022:
            out.add("W_K5LOGIN_PERMS", "~/.k5login mode %s, owner %s" % (k5.get("mode") or "?",
                                                                        "ok" if k5.get("owner_ok") else "wrong"))
        bad, dup = k5.get("malformed") or 0, k5.get("duplicates") or 0
        if (_is_int(bad) and bad > 0) or (_is_int(dup) and dup > 0):
            out.add("W_K5LOGIN_MALFORMED", "%s malformed, %s duplicate line(s)" % (bad, dup))
        if k5.get("operator_listed") is False:
            out.add("I_K5LOGIN_OPERATOR_ABSENT", "the operator principal is not listed")
    kt = _dict(krb.get("keytab"))
    if kt.get("present") is False and group:
        out.add("W_KEYTAB_MISSING", "no %s in %s" % (kt.get("expected") or "keytab", kt.get("dir") or "~/.krb5"))
    perms, unknown = [], []
    for item in _list(kt.get("files")):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "?")
        if item.get("owner_ok") is False or _mode_bits(item.get("mode")) & 0o077:
            perms.append("%s (%s)" % (name, item.get("mode") or "?"))
        if _is_int(item.get("unknown")) and item.get("unknown") > 0:
            unknown.append("%s: %d" % (name, item.get("unknown")))
    if perms:
        out.add("W_KEYTAB_PERMS", _join(perms))
    if unknown:
        out.add("W_KEYTAB_PRINCIPAL_UNKNOWN", "unknown principals in %s" % _join(unknown))
    cc = _dict(krb.get("ccache"))
    if cc.get("shared_has_person") is True:
        out.add("W_CCACHE_SHARED", "the shared cache %s holds a person's ticket" % (cc.get("default") or ""))
    if _is_int(cc.get("stale_count")) and cc.get("stale_count") > 0:
        out.add("W_STALE_CACHES", "%d stale private cache(s)" % cc.get("stale_count"))


def _derive_ssh(out: _Issues, s: Mapping[str, Any]) -> None:
    ssh = _dict(s.get("ssh"))
    perms = []
    if ssh.get("dir_ok") is False:
        perms.append("~/.ssh mode %s" % (ssh.get("dir_mode") or "?"))
    if ssh.get("config_ok") is False:
        perms.append("~/.ssh/config mode %s" % (ssh.get("config_mode") or "?"))
    if _is_int(ssh.get("keys_perms_bad")) and ssh.get("keys_perms_bad") > 0:
        perms.append("%d private key(s) readable by others" % ssh.get("keys_perms_bad"))
    if perms:
        out.add("W_SSH_PERMS", _join(perms))
    if ssh.get("config_parse_ok") is False:
        out.add("W_SSH_CONFIG_PARSE", "ssh -G fails on ~/.ssh/config")
    exp = _dict(ssh.get("expectations"))
    fails = ["%s %s: expected %s, got %s" % (f.get("dest"), f.get("key"), f.get("expected"), f.get("actual"))
             for f in _list(exp.get("failures")) if isinstance(f, dict)]
    if fails or (_is_int(exp.get("failed")) and exp.get("failed") > 0):
        out.add("W_SSH_EXPECTATION", _join(fails) or "%s expectation(s) failed" % exp.get("failed"))


def _derive_vault(out: _Issues, s: Mapping[str, Any]) -> None:
    vault = _dict(s.get("vault"))
    if vault.get("token_file") is True:
        out.add("W_SHARED_VAULT_TOKEN", "~/.vault-token exists")
    if vault.get("reachable") is False:
        out.add("W_VAULT_UNREACHABLE", "%s did not answer" % (vault.get("addr") or "VAULT_ADDR"))


def _derive_secrets(out: _Issues, s: Mapping[str, Any]) -> None:
    scan = _dict(s.get("secrets_scan"))
    found = scan.get("findings")
    if _is_int(found) and found > 0:
        files = ["%s (%s)" % (f.get("path"), f.get("count")) for f in _list(scan.get("files")) if isinstance(f, dict)]
        out.add("W_SECRET_IN_DOTFILE", "%d secret-like assignment(s)%s" % (found, ": " + _join(files) if files else ""))
    env = _dict(scan.get("secrets_env"))
    if env.get("present") and (env.get("mode_ok") is False or _mode_bits(env.get("mode")) & 0o077):
        out.add("W_SECRET_IN_DOTFILE", "~/.mu2edaq/secrets.env has mode %s (expected 0600)" % (env.get("mode") or "?"))


def _derive_facts(out: _Issues, t: Target, ctx: EvalContext) -> None:
    sessions = t.facts.get("sessions", "")
    if sessions.isdigit() and int(sessions) > 0:
        out.add("I_ACTIVE_SESSIONS", "%s active session(s)" % sessions)
    kinit = t.facts.get("kinit", "")
    if kinit == "failed":
        out.add("W_KEYTAB_KINIT_FAILED", "kinit -k into a MEMORY: cache failed", check="keytab-kinit")
    probes = sorted(k[len("ssh_probe."):] + ": " + v for k, v in t.facts.items()
                    if k.startswith("ssh_probe.") and v != "ok")
    if probes:
        out.add("W_SSH_EXPECTATION", "ssh-probe %s" % _join(probes), check="ssh-probe")
    host = ctx.host_facts.get(t.host.fqdn, {})
    if host.get("vault.health") == "unreachable":
        addr = host.get("vault.addr") or ""
        reason, rc = vault_reason(host)
        detail = "%s not reachable from %s" % (addr or "Vault", t.host.short)
        if reason:
            detail += ": %s%s" % (reason, " (curl exit %d)" % rc if rc is not None else "")
        out.add("W_VAULT_UNREACHABLE", detail, hint=_vault_hint(reason, rc, addr, t.host.short), check="network")


#: ``vault.reason`` values of the collector (share/report/collect.sh).
_VAULT_REASON = re.compile(r"^(dns|refused|timeout|tls|http:[1-9][0-9]{2}|other:[0-9]+)$")


def vault_reason(facts: Mapping[str, str]) -> Tuple[Optional[str], Optional[int]]:
    """``(vault.reason, vault.curl_rc)`` of a host's collector facts: why the Vault health probe failed (curl's exit
    status mapped to ``dns``, ``refused``, ``timeout``, ``tls``, ``http:<code>`` or ``other:<rc>``). Both are
    ``None`` unless the health is ``unreachable`` or ``error``, and each is ``None`` when absent or malformed (an
    older collector)."""
    if facts.get("vault.health") not in ("unreachable", "error"):
        return None, None
    reason = facts.get("vault.reason") or ""
    rc = facts.get("vault.curl_rc") or ""
    return (reason if _VAULT_REASON.match(reason) else None), (int(rc) if rc.isdigit() else None)


def _vault_hint(reason: Optional[str], rc: Optional[int], addr: str, short: str) -> Optional[str]:
    """The remediation of an unreachable Vault, by reason: refused and timeout are the network path (firewalld on
    the server, or a network ACL), tls is the host's CA trust, dns its resolver. ``None`` (the table's hint) without
    a reason."""
    if not reason:
        return None
    try:
        parts = urlsplit(addr)
        server = parts.hostname or "the Vault server"
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme, 8200)
    except ValueError:
        server, port = "the Vault server", 8200
    check = "test from %s with curl -sv %s/v1/sys/health" % (short, addr or "VAULT_ADDR")
    if reason == "refused":
        return ("Port %s/tcp on %s refuses or rejects connections from %s: open it to this host in the server's "
                "firewalld (or the network ACL between the two) and check that openbao listens on it; then %s."
                % (port, server, short, check))
    if reason == "timeout":
        return ("Nothing answered on port %s/tcp of %s in time: a firewall drops the packets from %s (firewalld on "
                "the server, or a network ACL): open the port to this host; then %s." % (port, server, short, check))
    if reason == "tls":
        return ("The TLS handshake or certificate check failed: %s does not trust the certificate of %s. Install "
                "the issuing CA in the host's trust store (/etc/pki/ca-trust/source/anchors/, then update-ca-trust) "
                "or fix the server certificate; %s." % (short, server, check))
    if reason == "dns":
        return ("%s does not resolve on %s: fix the host's resolver (/etc/resolv.conf; getent hosts %s)."
                % (server, short, server))
    return ("curl exited %s (curl(1), EXIT CODES); %s." % (rc if rc is not None else reason, check))


# --------------------------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------------------------
def _reach_detail(t: Target) -> str:
    reach = t.reach
    if reach == "jump_down":
        return "jump host %s is down or refused the jump account %s" % (t.host.jump or "?", t.host.jump_user or "?")
    if reach == "skipped":
        return t.error or "no access path for host class %s (access_order)" % (t.host.host_class or "?")
    if t.error:
        return "%s: %s" % (reach, t.error)
    return {"timeout": "connection timed out", "dns": "name does not resolve", "refused": "connection refused",
            "unreachable": "no route to host", "error": "ssh failed",
            "throttled": "the host's new-connection rate limit refused every attempt (throttled; retries used up)"
            }.get(reach, reach)


def _drift(s: Mapping[str, Any]) -> List[Tuple[str, str]]:
    integ = _dict(s.get("integrity"))
    out = []
    for kind in ("modified", "missing", "unexpected"):
        out.extend((str(p), kind) for p in _list(integ.get(kind)) if isinstance(p, str))
    return out


def drift_list(s: Optional[Mapping[str, Any]]) -> List[Dict[str, str]]:
    """``[{path, kind}]`` of a status document's integrity lists."""
    return [{"path": p, "kind": k} for p, k in _drift(s or {})]


def _sorted(out: _Issues) -> List[Issue]:
    order = {code: i for i, code in enumerate(RULES)}
    return sorted(out.items.values(), key=lambda i: (-SEVERITY_RANK[i.severity], order.get(i.code, 999)))


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _mode_bits(mode: Any) -> int:
    try:
        return int(str(mode), 8) if mode is not None else 0
    except ValueError:
        return 0


def _join(items: Sequence[str], limit: int = 4) -> str:
    items = [str(i) for i in items]
    if len(items) <= limit:
        return ", ".join(items)
    return "%s and %d more" % (", ".join(items[:limit]), len(items) - limit)


def _short_uuid(value: Any) -> str:
    return str(value)[:8] if value else "?"


def _human_bytes(value: Any) -> str:
    if not _is_int(value):
        return "size unknown"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return "%.0f %s" % (size, unit) if unit == "B" else "%.1f %s" % (size, unit)
        size /= 1024
    return "%d B" % value  # pragma: no cover


def _clip(text: str, limit: int = 1000) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."
