"""``mu2edaq-dotfiles-report``: read-only diagnostics of the managed login environment across the fleet.

Usage (``mu2edaq-dotfiles-report -h`` for every option)::

    mu2edaq-dotfiles-report [selection] [access] [--checks all|LIST] [--out DIR] [--fail-on never|warn|error]
    mu2edaq-dotfiles-report --local [--accounts LIST] [--out DIR]
    mu2edaq-dotfiles-report --from-dir DIR [--compare PREV.json] [--out DIR]

Modes:

- **fleet** (default): every selected ``account@host``, through ssh with the payload protocol of INTERFACES 14.3
  (``collect.py``). Selection, access and settings work exactly as for ``mu2edaq-dotfiles-deploy`` (B's
  ``selectors``, ``access`` and ``settings``); without ``--accounts``, ``--all-accounts`` or ``--targets`` the
  report selects every account (``--all-accounts``).
- **--local**: this host only, without ssh: the current account (login mode) or, as root, the selected accounts
  (root mode through runuser).
- **--from-dir DIR**: offline aggregation of the raw records of an earlier ``--out DIR`` (``DIR/raw/*.json``), or
  of bare ``status --json`` documents (``*.json``) collected some other way. Nothing is contacted.

Connections (contract 1.6): new ssh connections are paced per host (``--connect-rate-per-host`` per
``--connect-rate-window-s``, default 3 per 60 s; mu2e-mgr-01 refuses every new connection from the shared gateway for
50-60 s after a burst), and a refusal by a host that accepted a connection before is retried after
``--throttle-backoff-s`` (65 s), at most ``--throttle-retries`` (2) times (``I_THROTTLED``; then ``E_UNREACHABLE``).
In root mode one session collects every account of a host through ``runuser``; ``config/fleet.yaml`` orders
``[root, login]`` for mgr and mc1-worker, and ``--access root`` forces it for the whole selection.

Settings precedence (DESIGN C.1): command line > ``MU2EDAQ_DOTFILES_*`` environment > ``.env`` > YAML
(``--config``, ``~/.config/mu2edaq/bootstrap/fleet.yaml``, ``config/fleet.yaml``) > built-in. The report's two
settings are part of the shared fleet table (``settings.FLEET_DEFAULTS``, INTERFACES 17.1 OD-10):
``report.checks`` (``MU2EDAQ_DOTFILES_REPORT_CHECKS``) and ``report.fail_on`` (``MU2EDAQ_DOTFILES_REPORT_FAIL_ON``).

Output: the text summary on stdout (``--json``: the JSON document instead); with ``--out DIR`` also
``report.json``, ``report.txt``, ``report.html`` and ``raw/`` (one redacted raw record per target plus
``raw/_run.json``) in DIR (created mode 0700).

Exit codes (DESIGN C.2): 0 clean, 1 warnings, 2 errors, 3 incomplete coverage (or the run could not complete),
64 usage. ``--fail-on`` sets the threshold: ``warn`` (default) gives all of them, ``error`` ignores warnings,
``never`` always exits 0 once a report was produced.

Environment for reproducible output: ``SOURCE_DATE_EPOCH`` fixes the run's timestamps (and the default run id).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .. import __version__
from ..access import access_order
from ..accounts import AccountsError, load_accounts
from ..executor import Limits, Pacing
from ..inventory import Host, Inventory, InventoryError, find_inventory, load_host_classes, load_inventory
from ..selectors import SelectionError, add_arguments, select
from ..settings import FLEET_DEFAULTS, SettingsError, describe, load_settings, standard_paths
from ..sshcmd import SshConfigError, write_ssh_config
from ..versions import VersionsError, latest, remote_releases
from . import aggregate, render_html, render_json, render_text, rules
from .collect import CollectOptions, Collector, host_info, local_session, stage_tree
from .model import (
    SCHEMA_RAW,
    SCHEMA_RAW_RUN,
    SCHEMA_REPORT,
    SCHEMA_STATUS,
    HostInfo,
    RunInfo,
    Target,
    target_from_raw,
    target_to_raw,
    utc_compact,
    utc_iso,
)
from .redact import Redactor

__all__ = ["EXIT_INCOMPLETE", "EXIT_USAGE", "REPORT_DEFAULTS", "build_parser", "main"]

PROG = "mu2edaq-dotfiles-report"
EXIT_INCOMPLETE = 3
EXIT_USAGE = 64
REPO_ROOT = Path(__file__).resolve().parents[3]

#: The fleet option table, which holds report_checks and report_fail_on as well (INTERFACES 17.1 OD-10); only the
#: help text of report_checks is the report's own (it names the checks of rules.py).
REPORT_DEFAULTS: Dict[str, Any] = dict(FLEET_DEFAULTS)
REPORT_DEFAULTS["report_checks"] = dataclasses.replace(
    FLEET_DEFAULTS["report_checks"],
    help="checks: all (= %s) plus the opt-ins %s" % (",".join(rules.DEFAULT_CHECKS), ",".join(rules.OPT_IN_CHECKS)))
_ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_DEST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,252}")
_RAW_NAME_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}@[a-z0-9][a-z0-9.-]*\.json")


class UsageError(Exception):
    """Bad command line or configuration: exit 64."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        sys.stderr.write("%s: error: %s\n" % (self.prog, message))
        sys.exit(EXIT_USAGE)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog=PROG, description="Read-only report of the managed mu2edaq dotfiles across the fleet "
                     "(DESIGN C.2). Exit: 0 clean, 1 warnings, 2 errors, 3 incomplete coverage, 64 usage.")
    parser.add_argument("--version", action="version", version="%s %s" % (PROG, __version__))
    mode = parser.add_argument_group("mode")
    mode.add_argument("--local", action="store_true", help="this host only, without ssh")
    mode.add_argument("--from-dir", dest="from_dir", metavar="DIR",
                      help="offline: aggregate DIR/raw/*.json (an earlier --out DIR) or status --json files")
    mode.add_argument("--compare", metavar="PREV.json", help="list what changed since an earlier report.json")
    add_arguments(parser)
    access = parser.add_argument_group("access")
    access.add_argument("--access", choices=("auto", "login", "root"), default=None,
                        help="access mode (default: per host class from fleet.yaml access_order, which is "
                             "[root, login] for mgr and mc1-worker). root: one session per host collects every "
                             "account through runuser (one connection instead of one per account)")
    access.add_argument("--jump-user", dest="jump_user", default=None, metavar="ACCOUNT", help="account for jump hosts")
    access.add_argument("--connect-timeout", dest="connect_timeout", type=int, default=None, metavar="S")
    access.add_argument("--command-timeout", dest="command_timeout", type=float, default=None, metavar="S",
                        help="seconds per account on a target (default: timeouts.verify)")
    access.add_argument("--parallel", type=int, default=None, metavar="N", help="concurrent sessions (default 12)")
    access.add_argument("--per-jump", dest="per_jump", type=int, default=None, metavar="N",
                        help="sessions per jump host (default 4, at most 8)")
    access.add_argument("--per-host", dest="per_host", type=int, default=None, metavar="N")
    access.add_argument("--connect-rate-per-host", dest="connect_rate_per_host", type=int, default=None, metavar="N",
                        help="new ssh connections to one host per --connect-rate-window-s (default 3; 0 = no pacing)")
    access.add_argument("--connect-rate-window-s", dest="connect_rate_window_s", type=float, default=None,
                        metavar="S", help="pacing window in seconds (default 60)")
    access.add_argument("--throttle-backoff-s", dest="throttle_backoff_s", type=float, default=None, metavar="S",
                        help="wait before a throttled session is tried again (default 65)")
    access.add_argument("--throttle-retries", dest="throttle_retries", type=int, default=None, metavar="N",
                        help="retries of a throttled session before the target is unreachable (default 2)")
    access.add_argument("--pacing-state", dest="pacing_state", default=None, metavar="FILE",
                        help="new-connection window shared by every run of both tools "
                             "(default ~/.cache/mu2edaq-bootstrap/pacing-state.json; none = this run only)")
    report = parser.add_argument_group("report")
    report.add_argument("--checks", dest="report_checks", action="append", default=None, metavar="LIST",
                        help="all (default), or a comma list of %s" % ", ".join(rules.CHECKS))
    report.add_argument("--fail-on", dest="report_fail_on", choices=("never", "warn", "error"), default=None,
                        help="exit-code threshold (default warn)")
    report.add_argument("--out", metavar="DIR", help="write report.json, report.txt, report.html and raw/ to DIR")
    report.add_argument("--json", action="store_true", help="print the JSON document instead of the text summary")
    report.add_argument("--source", metavar="DIR",
                        help="tree whose runtime/ provides the staged status (default: this checkout)")
    report.add_argument("--operator-principal", dest="operator_principal", metavar="P",
                        help="check ~/.k5login for P ('auto': the default principal of klist); never written out")
    report.add_argument("--ssh-probe-dest", dest="ssh_probe_dest", action="append", default=None, metavar="DEST",
                        help="destination for the ssh-probe check (repeatable)")
    report.add_argument("--skip-release-check", dest="skip_release_check", action="store_true",
                        help="do not ask the release repository for its tags (git ls-remote)")
    report.add_argument("--run-id", dest="run_id", metavar="ID", help="run id (default: UTC start time)")
    report.add_argument("-v", "--verbose", action="store_true", help="one line per finished session on stderr")
    config = parser.add_argument_group("configuration")
    config.add_argument("--config", metavar="FILE", help="extra fleet.yaml (highest YAML precedence)")
    config.add_argument("--env-file", dest="env_file", metavar="FILE", help="extra .env file")
    config.add_argument("--inventory", metavar="FILE", help="mu2edaq-cluster-tools mu2e_daq.yaml")
    config.add_argument("--inventory-override", dest="inventory_override", action="append", default=[],
                        metavar="FILE", help="extra inventory override file (repeatable)")
    config.add_argument("--show-config", dest="show_config", action="store_true",
                        help="print the resolved settings with their sources and exit")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        return _main(ns)
    except UsageError as exc:
        sys.stderr.write("%s: error: %s\n" % (PROG, exc))
        return EXIT_USAGE
    except KeyboardInterrupt:
        sys.stderr.write("%s: interrupted\n" % PROG)
        return EXIT_INCOMPLETE
    except Exception:  # noqa: BLE001 - an internal error must not look like "warnings" (exit 1)
        sys.stderr.write("%s: internal error; no report was produced\n%s" % (PROG, traceback.format_exc()))
        return EXIT_INCOMPLETE


def _now() -> float:
    sde = os.environ.get("SOURCE_DATE_EPOCH", "")
    if sde.isdigit():
        return float(sde)
    return time.time()


def _main(ns: argparse.Namespace) -> int:
    try:
        yaml_paths, dotenv_paths = standard_paths(REPO_ROOT, Path.home(),
                                                  config=Path(ns.config) if ns.config else None,
                                                  env_file=Path(ns.env_file) if ns.env_file else None)
        settings = load_settings(ns, REPORT_DEFAULTS, os.environ, dotenv_paths, yaml_paths)
    except SettingsError as exc:
        raise UsageError(str(exc))
    if ns.show_config:
        sys.stdout.write(describe(settings))
        return 0
    try:
        checks = rules.parse_checks(settings.report_checks)
    except ValueError as exc:
        raise UsageError("--checks: %s" % exc)
    fail_on = settings.report_fail_on
    if ns.local and ns.from_dir:
        raise UsageError("--local and --from-dir are mutually exclusive")
    selection_given = any(getattr(ns, name, None) for name in (
        "hosts", "groups", "host_class", "targets", "exclude_hosts", "exclude_groups", "exclude_host_class",
        "exclude_targets"))
    if ns.from_dir and (selection_given or ns.accounts or ns.all_accounts or ns.exclude_accounts):
        raise UsageError("--from-dir aggregates every record in DIR; selection options do not apply")
    if ns.local and selection_given:
        raise UsageError("--local acts on this host: only --accounts/--all-accounts/--exclude-accounts apply")
    for dest in ns.ssh_probe_dest or ():
        if not _DEST_RE.fullmatch(dest):
            raise UsageError("--ssh-probe-dest: invalid destination %r" % dest)
    if ns.run_id is not None and not re.fullmatch(r"[A-Za-z0-9._@+:-]{1,64}", ns.run_id):
        raise UsageError("--run-id: use letters, digits and ._@+:- only")
    previous = _load_previous(ns.compare) if ns.compare else None

    started = _now()
    try:
        accounts = load_accounts(REPO_ROOT / "config" / "accounts.yaml")
    except AccountsError as exc:
        raise UsageError(str(exc))
    run = RunInfo(id=ns.run_id or utc_compact(started), started_at=utc_iso(started),
                  mode="from-dir" if ns.from_dir else ("local" if ns.local else "fleet"), tool_version=__version__,
                  collector_host=socket.gethostname().split(".", 1)[0].lower() or None, checks=checks,
                  fail_on=fail_on, access="none" if ns.from_dir else (settings.access or "auto"))
    operator = _operator_principal(ns.operator_principal) if not ns.from_dir else None
    redactor = Redactor(accounts=list(accounts), group_principals=_group_principals(REPO_ROOT),
                        extra=[operator] if operator else [])
    if previous is not None:
        prun = previous.get("run") if isinstance(previous.get("run"), dict) else {}
        run.compare = prun.get("id") if isinstance(prun.get("id"), str) else None

    names: Dict[str, str] = {}
    if ns.from_dir:
        targets = _load_dir(Path(ns.from_dir), run, accounts, redactor)
    else:
        targets = _collect(ns, settings, run, accounts, checks, operator, redactor, names)
    for t in targets:
        names.setdefault(t.host.fqdn, t.host.fqdn)
        names.setdefault(t.host.short, t.host.fqdn)

    run.finished_at = utc_iso(_now())
    ctx = aggregate.build_context(targets, run, checks)
    domains = aggregate.evaluate_all(targets, ctx, resolve_host=names.get)
    doc = aggregate.build_report(run, targets, domains, ctx, list(accounts), previous)
    doc = redactor.deep(doc)
    text = render_text.render(doc)
    if ns.out:
        _write_outputs(Path(ns.out), doc, text, targets, run, redactor)
    sys.stdout.write(render_json.render(doc) if ns.json else text)
    return int(doc["summary"]["exit_code"])


# --------------------------------------------------------------------------------------------------------------
# collection modes
# --------------------------------------------------------------------------------------------------------------
def _collect(ns: argparse.Namespace, settings: Any, run: RunInfo, accounts: Dict[str, Any], checks: Sequence[str],
             operator: Optional[str], redactor: Redactor, names: Dict[str, str]) -> List[Target]:
    host_classes = REPO_ROOT / "config" / "host-classes.yaml"
    inv = None
    try:
        inv_path = find_inventory(ns.inventory, os.environ, REPO_ROOT)
        overrides = [REPO_ROOT / "config" / "inventory-overrides.yaml"] + [Path(p) for p in ns.inventory_override]
        inv = load_inventory(inv_path, overrides, host_classes, jump_users=settings.jump_users)
    except FileNotFoundError as exc:
        if not ns.local or ns.inventory:
            raise UsageError(str(exc))
    except InventoryError as exc:
        raise UsageError(str(exc))
    if inv is not None:
        run.inventory = {"source": str(inv.source), "sha256": inv.sha256, "hosts": len(inv.hosts),
                         "overrides": [str(p) for p in inv.overrides], "warnings": list(inv.warnings)}
        for host in inv.hosts.values():
            names[host.fqdn] = host.fqdn
            names.setdefault(host.short, host.fqdn)

    source = Path(ns.source).expanduser() if ns.source else REPO_ROOT
    try:
        tree, info = stage_tree(source)
    except (OSError, ValueError) as exc:
        raise UsageError("--source: %s" % exc)
    run.source = info

    if ns.local:
        targets, inv_hosts, root_mode = _local_targets(ns, inv, accounts, host_classes)
        run.access = "root" if root_mode else "login"
    else:
        if not (ns.accounts or ns.all_accounts or ns.targets):
            ns.all_accounts = True  # the report defaults to every account (the selector refuses implicit "all")
        try:
            selected = select(inv, accounts, ns)
        except SelectionError as exc:
            raise UsageError(str(exc))
        inv_hosts = {t.host.fqdn: t.host for t in selected}
        targets = [_new_target(host_info(t.host), t.account, accounts) for t in selected]
        root_mode = False

    try:  # configuration mistakes are usage errors, found before any session starts
        Limits.from_settings(settings)
        Pacing.from_settings(settings)
        for host in inv_hosts.values():
            access_order(host, _LocalSettings(settings, run.access) if ns.local else settings)
    except (TypeError, ValueError) as exc:
        raise UsageError(str(exc))
    if not ns.skip_release_check:
        _releases(run, settings)
    else:
        run.repo = {"url": settings.repo_url, "latest": None, "releases": [], "error": "release check skipped",
                    "release_commits": []}
    if not targets:
        run.warnings.append("the selection is empty: nothing to collect")
        return targets

    timeout = int(settings.command_timeout or settings.verify_timeout or 60)
    opts = CollectOptions(
        checks=tuple(checks), timeout=max(1, timeout), connect_timeout=int(settings.connect_timeout or 15),
        operator_principal=operator, vault_addr=_vault_addr(source), github_url=settings.repo_url,
        realm=_realm(source), ssh_probe_dests=tuple(ns.ssh_probe_dest or ()),
        probe_accounts=tuple(settings.probe_accounts or ()))
    if "ssh-probe" in checks and not opts.ssh_probe_dests:
        run.warnings.append("ssh-probe: no destination given (--ssh-probe-dest); nothing probed")
    progress = (lambda line: sys.stderr.write("%s: %s\n" % (PROG, line))) if ns.verbose else None
    workdir = Path(tempfile.mkdtemp(prefix="mu2edaq-report-"))
    try:
        if ns.local:
            local_settings = _LocalSettings(settings, "root" if root_mode else "login")
            collector = Collector(targets, inv_hosts, local_settings, opts, tree, redactor, run_id=run.id,
                                  session_fn=local_session(float(opts.timeout * max(1, len(targets)) + 30)),
                                  via="local", progress=progress)
        else:
            try:
                cfg = write_ssh_config(workdir / "run", _InventoryView(inv_hosts), settings)
            except SshConfigError as exc:
                raise UsageError(str(exc))
            collector = Collector(targets, inv_hosts, settings, opts, tree, redactor, ssh_config=cfg, run_id=run.id,
                                  progress=progress)
        collector.run()
    finally:
        shutil.rmtree(str(workdir), ignore_errors=True)
    run.interrupted = collector.interrupted
    run.warnings.extend(collector.warnings)
    return targets


class _InventoryView(object):
    """The part of an Inventory that ``write_ssh_config`` reads: the jump hosts of the selected hosts."""

    def __init__(self, hosts: Dict[str, Host]) -> None:
        self.jumps = tuple(sorted({h.jump for h in hosts.values() if h.jump}))


class _LocalSettings(object):
    """Settings for ``--local``: one access mode, no fallback."""

    def __init__(self, settings: Any, mode: str) -> None:
        self._settings = settings
        self.access = mode

    def __getattr__(self, name: str) -> Any:
        return getattr(self._settings, name)


def _local_targets(ns: argparse.Namespace, inv: Any, accounts: Dict[str, Any],
                   host_classes: Path) -> Tuple[List[Target], Dict[str, Host], bool]:
    fqdn = _local_fqdn()
    known = inv.get(fqdn) if inv is not None else None
    if known is None:
        short = fqdn.split(".", 1)[0]
        host = Host(fqdn=fqdn, short=short, groups=(), host_class=load_host_classes(host_classes).classify(short),
                    jump=None, jump_user=None)
    else:  # this host, reached without ssh: no jump
        host = Host(fqdn=known.fqdn, short=known.short, groups=known.groups, host_class=known.host_class, jump=None,
                    jump_user=None, port=known.port)
    root = os.geteuid() == 0
    if root:
        local_inv = Inventory(hosts={host.fqdn: host}, source=Path(os.devnull), sha256="")
        if not (ns.accounts or ns.all_accounts):
            ns.all_accounts = True
        try:
            names = [t.account for t in select(local_inv, accounts, ns)]
        except SelectionError as exc:
            raise UsageError(str(exc))
    else:
        me = _current_user()
        if ns.accounts and me not in [a.strip() for a in ",".join(ns.accounts).split(",")]:
            raise UsageError("--local without root collects only the current account (%s)" % me)
        drop = {a.strip() for a in ",".join(ns.exclude_accounts or []).split(",")}
        names = [] if me in drop else [me]
    for name in names:
        if not _ACCOUNT_RE.fullmatch(name):
            raise UsageError("--local: %r is not a valid account name" % name)
    targets = [_new_target(host_info(host), name, accounts) for name in names]
    return targets, {host.fqdn: host}, root


def _new_target(host: HostInfo, account: str, accounts: Dict[str, Any]) -> Target:
    acct = accounts.get(account)
    return Target(host=host, account=account, kind=acct.kind if acct else None,
                  expected=bool(acct and acct.expected(host.host_class or "")))


def _local_fqdn() -> str:
    try:
        proc = subprocess.run(["hostname", "-f"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        name = proc.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    name = (name or socket.getfqdn() or "localhost").lower().rstrip(".")
    return name if re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", name) else "localhost"


def _current_user() -> str:
    try:
        proc = subprocess.run(["id", "-un"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        name = proc.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        name = ""
    return name or os.environ.get("USER", "") or "unknown"


def _releases(run: RunInfo, settings: Any) -> None:
    url = settings.repo_url
    repo: Dict[str, Any] = {"url": url, "latest": None, "releases": [], "error": None, "release_commits": []}
    try:
        found = remote_releases(url, timeout=20)
    except (VersionsError, OSError) as exc:
        repo["error"] = str(exc)[:300]
        run.warnings.append("release lookup failed: %s" % repo["error"])
    else:
        repo["releases"] = [r.tag for r in found]
        repo["release_commits"] = [[r.tag, r.commit] for r in found]
        newest = latest(found) if found else None
        if newest is not None:
            repo["latest"] = {"tag": newest.tag, "commit": newest.commit, "tag_object": newest.tag_object}
    run.repo = repo


def _operator_principal(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    if value != "auto":
        if not re.fullmatch(r"[A-Za-z0-9._/+-]+@[A-Za-z0-9.-]+", value):
            raise UsageError("--operator-principal: not a Kerberos principal")
        return value
    try:
        proc = subprocess.run(["klist"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise UsageError("--operator-principal auto: klist failed")
    match = re.search(r"^Default principal:\s*(\S+)", proc.stdout.decode("utf-8", "replace"), re.M)
    if not match:
        raise UsageError("--operator-principal auto: no Kerberos ticket (run kinit)")
    return match.group(1)


def _group_principals(root: Path) -> List[str]:
    path = root / "runtime" / "generated" / "kerberos-principals.txt"
    try:
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def _vault_addr(source: Path) -> Optional[str]:
    return _knob(source, "VAULT_ADDR")


def _realm(source: Path) -> str:
    return _knob(source, "KRB_REALM") or "FNAL.GOV"


def _knob(source: Path, name: str) -> Optional[str]:
    """A knob default from the *staged* tree's runtime/generated/config.sh (the value the hosts get).

    There is deliberately no fallback to this checkout: a tree without the knob gets no probe of that kind, so a
    test tree can never make a host contact the production Vault.
    """
    path = source / "runtime" / "generated" / "config.sh"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(r'MU2EDAQ_DOTFILES_%s="([^"$]*)"' % re.escape(name), text)
    return (match.group(1) or None) if match else None


# --------------------------------------------------------------------------------------------------------------
# --from-dir and --compare
# --------------------------------------------------------------------------------------------------------------
def _load_previous(path: str) -> Dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError("--compare: cannot read %s: %s" % (path, exc))
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA_REPORT:
        raise UsageError("--compare: %s is not a %s document" % (path, SCHEMA_REPORT))
    return doc


def _load_dir(directory: Path, run: RunInfo, accounts: Dict[str, Any], redactor: Redactor) -> List[Target]:
    if not directory.is_dir():
        raise UsageError("--from-dir: no such directory: %s" % directory)
    run.from_dir = str(directory)
    raw_dir = directory / "raw" if (directory / "raw").is_dir() else directory
    run_file = raw_dir / "_run.json"
    if run_file.is_file():
        try:
            prev_run = json.loads(run_file.read_text(encoding="utf-8"))
        except ValueError:
            prev_run = {}
        if isinstance(prev_run, dict) and prev_run.get("schema") == SCHEMA_RAW_RUN:
            if isinstance(prev_run.get("repo"), dict):
                run.repo = prev_run["repo"]
            if isinstance(prev_run.get("inventory"), dict):
                run.inventory = prev_run["inventory"]
            if isinstance(prev_run.get("source"), dict):
                run.source = prev_run["source"]
    targets: Dict[str, Target] = {}
    for path in sorted(raw_dir.glob("*.json")):
        if path.name == "_run.json":
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            run.warnings.append("%s: unreadable (%s); skipped" % (path.name, exc.__class__.__name__))
            continue
        target = _record_to_target(doc, accounts, redactor, path.name, run)
        if target is None:
            continue
        if target.key in targets:
            run.warnings.append("%s: a second record for %s; skipped" % (path.name, target.key))
            continue
        targets[target.key] = target
    if not targets:
        run.warnings.append("--from-dir: no raw record or status document in %s" % raw_dir)
    return list(targets.values())


def _record_to_target(doc: Any, accounts: Dict[str, Any], redactor: Redactor, name: str,
                      run: RunInfo) -> Optional[Target]:
    if isinstance(doc, dict) and doc.get("schema") == SCHEMA_RAW:
        try:
            t = target_from_raw(doc)
        except ValueError as exc:
            run.warnings.append("%s: %s; skipped" % (name, exc))
            return None
        t.status = redactor.status(t.status)
        t.via = "file"
        acct = accounts.get(t.account)
        if acct is not None:
            t.kind = acct.kind
            t.expected = acct.expected(t.host.host_class or "")
        return t
    if isinstance(doc, dict) and doc.get("schema") == SCHEMA_STATUS:
        fqdn = str(doc.get("host") or "").lower().rstrip(".")
        account = doc.get("account")
        if not fqdn or not isinstance(account, str) or not _ACCOUNT_RE.fullmatch(account):
            run.warnings.append("%s: status document without host or account; skipped" % name)
            return None
        cls = doc.get("host_class") if isinstance(doc.get("host_class"), str) else None
        host = HostInfo(fqdn=fqdn, short=str(doc.get("short") or fqdn.split(".", 1)[0]), host_class=cls)
        t = _new_target(host, account, accounts)
        t.reach = "ok"
        t.via = "file"
        t.status = redactor.status(doc)
        t.status_rc = doc.get("exit_code") if isinstance(doc.get("exit_code"), int) else None
        t.collected_at = doc.get("collected_at") if isinstance(doc.get("collected_at"), str) else None
        return t
    run.warnings.append("%s: neither a %s record nor a %s document; skipped" % (name, SCHEMA_RAW, SCHEMA_STATUS))
    return None


# --------------------------------------------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------------------------------------------
def _write_outputs(out: Path, doc: Dict[str, Any], text: str, targets: Sequence[Target], run: RunInfo,
                   redactor: Redactor) -> None:
    raw = out / "raw"
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        raw.mkdir(mode=0o700, exist_ok=True)
    except OSError as exc:
        raise UsageError("--out: cannot create %s: %s" % (out, exc))
    _atomic(out / "report.json", render_json.render(doc))
    _atomic(out / "report.txt", text)
    _atomic(out / "report.html", render_html.render(doc))
    keep = set()
    for t in targets:
        record = redactor.deep(target_to_raw(t))
        name = "%s.json" % t.key
        keep.add(name)
        _atomic(raw / name, json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    run_doc = redactor.deep(run.to_raw())
    _atomic(raw / "_run.json", json.dumps(run_doc, indent=2, ensure_ascii=False) + "\n")
    # raw records of targets that are not part of this run would pollute a later --from-dir DIR
    for stale in raw.glob("*@*.json"):
        if stale.name not in keep and _RAW_NAME_RE.fullmatch(stale.name):
            try:
                stale.unlink()
            except OSError:
                pass


def _atomic(path: Path, text: str) -> None:
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(str(tmp), str(path))
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise


if __name__ == "__main__":
    sys.exit(main())
