"""mu2edaq-dotfiles-deploy: deploy the managed login environment to one account or the whole fleet.

Design: docs/DESIGN.md C.0, C.1, C.4; contract: docs/INTERFACES.md 8, 9.4, 11, 14 (contract 1.1).

Subcommands (``plan`` is the default)::

    plan       read-only: preflight, discovery, home domains, the plan table
    install    plan, then per home domain: pre-state, install on the primary, verify, verify every member
    update     like install, for targets that already have an install
    verify     read-only: every in-scope target's staged status, installed verify and non-interactive shells
    sandbox    install into a throwaway home on every target, smoke logins measured against an empty-home baseline
               (gate G2, contract 1.7), uninstall; the real home unchanged
    canary     install and verify, print the checklist (DESIGN C.6), then wait for go / no-go / rollback
    rollback   --run ID: walk the run's journal backwards: install --version <before>, or uninstall --restore
    uninstall  per home domain: mu2edaq-dotfiles uninstall [--restore latest|UTC]
    disable    the kill switch ~/.mu2edaq/disable through the root path (no rc file is read)
    enable     removes it
    ingest     RUN_DIR: continue a --print-commands run with the outputs of its commands.sh
    show-run   ID: show a run's plan, progress and outcome

Exit status: 0 every target at the target version (or the operation done everywhere), 1 some targets blocked,
skipped or with warnings, 2 failures, 3 precondition failed, 4 aborted (declined, interrupted, canary no-go),
5 waiting for the operator (``--print-commands``: run the printed ``! bash`` line; ``canary``: decide), 64 usage.

Connection pacing (contract 1.6): a host may rate-limit new connections per source (mu2e-mgr-01 refused every new
connection through the shared gateway for 50-60 s after about four within seconds). Every run paces new ssh
connections per target host (``--connect-rate-per-host`` per ``--connect-rate-window-s``, default 3 per 60 s) across
all its rounds, and a refusal by a host that accepted a connection before is ``throttled``: the session is retried
after ``--throttle-backoff-s`` (65 s), at most ``--throttle-retries`` (2) times, and is then blocked
``E_UNREACHABLE``; throttling never triggers the root fallback. For hosts with many accounts whose class allows the
root path (mgr, mc1-worker), ``--access root`` does ``plan``, ``verify`` and ``status``-like steps for every account
of a host in one session (``runuser``) instead of one login per account. Since contract 1.7 the window is shared by
every run of both tools (``--pacing-state``), jump hosts are counted, a connect timeout after an accepted connection
is throttled too, and direct sessions never use a ControlMaster (executor and pacing_state module documentation).

Configuration precedence: command line > ``MU2EDAQ_DOTFILES_*`` environment > ``.env`` (``--env-file``,
``<repo>/.env``, ``~/.config/mu2edaq/bootstrap/.env``) > YAML (``--config``,
``~/.config/mu2edaq/bootstrap/fleet.yaml``, ``<repo>/config/fleet.yaml``) > built-in defaults. ``--show-config``
prints every value with its origin. Deploy-only settings (never in fleet.yaml, which the report tool shares):
``checkout`` (release source checkout, default this repository), ``runs_dir`` (default ``<repo>/runs``),
``lock_retries`` (3) and ``lock_retry_delay`` (15 s).

Python 3.9, standard library plus PyYAML.
"""

from __future__ import annotations

import argparse
import getpass
import gzip
import io
import json
import os
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import __version__, access, selectors, versions
from .accounts import Account, AccountsError, load_accounts
from .classify import JumpLedger
from .discovery import HostDiscovery, check_ticket, discover
from .domains import Domain, HomeView, build_domains, class_rank, describe_ssh_classes, mixed_ssh_classes
from .executor import THROTTLED, Interrupted, Limits, Pacing
from .inventory import Host, Inventory, InventoryError, find_inventory, load_host_classes, load_inventory
from .journal import Journal, RunDir, RunError, iso_now
from .payload import RC_ABSENT, RC_NO_RUNUSER, RC_NOT_ROOT, RC_REASONS, AccountResult
from .printer import (DirectRunner, Payloads, Pending, PrintRunner, ReplayError, Session, SessionSpec,
                      host_from_json, host_to_json)
from .selectors import SelectionError, Target
from .settings import DEPLOY_OPTIONS, FLEET_DEFAULTS, Option, SettingsError, describe, load_settings, standard_paths
from .sshcmd import REMOTE_COMMAND, SshConfigError, write_ssh_config

__all__ = ["DEPLOY_DEFAULTS", "EXIT", "StatusView", "build_parser", "main"]

REPO_ROOT = Path(__file__).resolve().parents[2]
EXIT = {"ok": 0, "partial": 1, "failed": 2, "precondition": 3, "aborted": 4, "pending": 5, "usage": 64}
SUBCOMMANDS = ("plan", "install", "update", "verify", "sandbox", "canary", "rollback", "uninstall", "disable",
               "enable", "ingest", "show-run")
INSTALL_LIKE = ("install", "update", "canary")
NEEDS_RELEASE = ("plan", "install", "update", "canary", "verify", "sandbox", "uninstall")
TREE_PATHS = ("VERSION", "runtime", "home", "ssh", "config", "keys")
#: Remote command of the disable/enable login fallback: the stubs' out-of-band switch (INTERFACES 3: bash's
#: BASH_EXECUTION_STRING contains MU2EDAQ_DOTFILES_DISABLE=1), written through env(1) so that every login shell
#: parses it; csh and tcsh reject the POSIX "VAR=value command" prefix ("Command not found"), and the payload
#: would never run for an account whose login shell is tcsh.
OOB_REMOTE_COMMAND = "exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 /bin/sh -s"
#: The same switch for a person at a terminal (any login shell; the kill switch then holds for the new bash -l).
OOB_LOGIN_HINT = "ssh -t %s@%s 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'"
STATUS_SCHEMA = "mu2edaq-dotfiles/status/1"
_FPR_RE = re.compile(r"[0-9A-Fa-f]{40}")
_UTC_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")
_LEGACY_NAMES = (".bashrc", ".bash_profile", ".bash_logout", ".aliases", ".profile")
#: Upper bound of ``sandbox_samples`` (sandbox.sh accepts samples=1..20).
MAX_SANDBOX_SAMPLES = 20
#: Smoke commands whose added time counts against the G2 login budget (DESIGN C.5; contract 1.7).
SANDBOX_INTERACTIVE = ("bash -l -i", "tcsh -l")
#: Bytes of a smoke command's stdout and stderr kept in the step record, and the token length the redactor removes.
SANDBOX_HEAD_BYTES = 512
SANDBOX_TOKEN_CHARS = 24

#: The fleet table (which includes the report's two settings, INTERFACES 17.1 OD-10) plus the deploy-only settings
#: (environment / .env / command line; kept out of the shared fleet.yaml). DEPLOY_OPTIONS lives in settings.py, so
#: the report does not warn about deploy's keys either (C-6/D-5).
DEPLOY_DEFAULTS: Dict[str, Option] = dict(FLEET_DEFAULTS, **DEPLOY_OPTIONS)

CHECKLIST = (
    "Login prints no errors and shows the banner and version.",
    "PATH contains ~/bin and ~/.local/bin; manpath contains the user man directories.",
    "klist shows the group ticket in a private cache.",
    "mu2e-whoami shows your identity, and git var GIT_AUTHOR_IDENT is yours.",
    "mu2e-identity <other> and then --clear behave as expected.",
    "ssh-selector --version works, and ssh -G mu2e-trk-01 shows the expected options.",
    "mu2edaq-dotfiles status and verify are clean.",
    "sh -l and tcsh -l start (where tcsh is installed).",
    "A new tmux window and a VNC terminal start.",
    "scp prints nothing extra.",
    "After the signed v0.9.1, the next login offers the update, and accepting it works.",
)


class UsageError(Exception):
    """Exit 64."""


class PreconditionError(Exception):
    """Exit 3."""

    def __init__(self, message: str, code: str = "E_PRECONDITION") -> None:
        super().__init__(message)
        self.code = code


class Aborted(Exception):
    """Exit 4."""


# ==============================================================================================================
# command line
# ==============================================================================================================
class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT["usage"], "%s: error: %s\n" % (self.prog, message))


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def _non_negative_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be an integer >= 0")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if not value > 0 or value != value or value == float("inf"):
        raise argparse.ArgumentTypeError("must be a positive number of seconds")
    return value


def _samples(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_SANDBOX_SAMPLES:
        raise argparse.ArgumentTypeError("must be between 1 and %d" % MAX_SANDBOX_SAMPLES)
    return value


def _non_negative_float(text: str) -> float:
    value = float(text)
    if not value >= 0 or value == float("inf"):
        raise argparse.ArgumentTypeError("must be a number of seconds >= 0")
    return value


def build_parser() -> _Parser:
    """The argparse parser (settings-managed options default to ``None``, see settings.py)."""
    top = _Parser(prog="mu2edaq-dotfiles-deploy",
                  description="Deploy the mu2edaq-bootstrap login environment (DESIGN C.1). "
                              "The default subcommand is plan.",
                  epilog="Exit: 0 ok, 1 blocked/skipped/warnings, 2 failures, 3 precondition, 4 aborted, "
                         "5 waiting for the operator, 64 usage.")
    top.add_argument("--version", action="version", version="mu2edaq-dotfiles-deploy %s" % __version__)
    sub = top.add_subparsers(dest="command", parser_class=_Parser, metavar="COMMAND")

    config = _Parser(add_help=False)
    group = config.add_argument_group("configuration")
    group.add_argument("--config", help="YAML settings file (highest YAML precedence)")
    group.add_argument("--env-file", dest="env_file", help="dotenv file (highest dotenv precedence)")
    group.add_argument("--inventory", help="cluster-tools inventory (mu2e_daq.yaml)")
    group.add_argument("--inventory-override", dest="inventory_override", action="append", default=[],
                       help="extra inventory override file (repeatable)")
    group.add_argument("--checkout", default=None, help="release source checkout (default: this repository)")
    group.add_argument("--runs-dir", dest="runs_dir", default=None, help="run directories (default <repo>/runs)")
    group.add_argument("--show-config", dest="show_config", action="store_true",
                       help="print every setting with its origin and exit")

    select = _Parser(add_help=False)
    selectors.add_arguments(select)
    group = select.add_argument_group("local modes")
    group.add_argument("--local", action="store_true", help="this host, the current account, no ssh")
    group.add_argument("--local-accounts", dest="local_accounts", action="append", metavar="TERMS",
                       help="this host as root, these accounts (runuser)")

    reach = _Parser(add_help=False)
    group = reach.add_argument_group("access and concurrency")
    group.add_argument("--access", choices=("auto", "login", "root"), default=None)
    group.add_argument("--jump-user", dest="jump_user", default=None, help="account for every jump hop")
    group.add_argument("--connect-timeout", dest="connect_timeout", type=_positive_int, default=None)
    group.add_argument("--command-timeout", dest="command_timeout", type=float, default=None,
                       help="seconds for every session (replaces the per-kind timeouts)")
    group.add_argument("--parallel", type=_positive_int, default=None, help="sessions at once (default 12)")
    group.add_argument("--per-jump", dest="per_jump", type=_positive_int, default=None,
                       help="sessions through one jump host (default 4, at most 8)")
    group.add_argument("--per-host", dest="per_host", type=_positive_int, default=None,
                       help="sessions to one host (default 2)")
    group.add_argument("--connect-rate-per-host", dest="connect_rate_per_host", type=_non_negative_int, default=None,
                       metavar="N", help="new ssh connections to one host per --connect-rate-window-s "
                                         "(default 3; 0 = no pacing)")
    group.add_argument("--connect-rate-window-s", dest="connect_rate_window_s", type=_positive_float, default=None,
                       metavar="S", help="pacing window in seconds (default 60)")
    group.add_argument("--throttle-backoff-s", dest="throttle_backoff_s", type=_non_negative_float, default=None,
                       metavar="S", help="wait before a throttled session is tried again (default 65)")
    group.add_argument("--throttle-retries", dest="throttle_retries", type=_non_negative_int, default=None,
                       metavar="N", help="retries of a throttled session before it is unreachable (default 2)")
    group.add_argument("--pacing-state", dest="pacing_state", default=None, metavar="FILE",
                       help="new-connection window shared by every run of both tools "
                            "(default ~/.cache/mu2edaq-bootstrap/pacing-state.json; none = this run only)")

    release = _Parser(add_help=False)
    group = release.add_argument_group("release")
    group.add_argument("--version", dest="release", default=None, metavar="vX.Y.Z",
                       help="release tag (default: the latest strict tag of repo_url)")
    group.add_argument("--transport", choices=("auto", "git", "bundle"), default=None)
    group.add_argument("--on-drift", dest="on_drift", choices=("abort", "backup", "keep"), default=None)

    control = _Parser(add_help=False)
    group = control.add_argument_group("run control")
    group.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    group.add_argument("--json", action="store_true", help="one JSON object on stdout; text on stderr")
    group.add_argument("--print-commands", dest="print_commands", action="store_true",
                       help="write runs/<id>/commands.sh and print one '! bash' line per round; then ingest")
    group.add_argument("--wave", default=None, help="wave label recorded in the run id and journal (W1 ...)")
    group.add_argument("--allow-other-host", dest="allow_other_host", action="store_true",
                       help="rollback, --resume or ingest of a --local/--local-accounts run on another host "
                            "or as another uid than the run's (a shared home)")

    dry = _Parser(add_help=False)
    dry.add_argument("--dry-run", dest="dry_run", action="store_true",
                     help="no change: stage the release and run install --dry-run remotely")
    resume = _Parser(add_help=False)
    resume.add_argument("--resume", default=None, metavar="ID", help="continue run ID (same targets and release)")

    common = [config, select, reach, control]
    sub.add_parser("plan", parents=common + [release], help="read-only plan (default)")
    helps = {"install": "install the release, per home domain",
             "update": "install the release where an install already exists",
             "canary": "install, verify, print the checklist and pause for go / no-go / rollback"}
    for name in INSTALL_LIKE:
        p = sub.add_parser(name, parents=common + [release, dry, resume], help=helps[name])
        if name == "canary":
            p.add_argument("--decision", choices=("go", "no-go", "rollback"), default=None,
                           help="with --resume ID: continue a paused canary")
    sub.add_parser("verify", parents=common + [release], help="read-only verification of every target")
    p = sub.add_parser("sandbox", parents=common + [release], help="install into a throwaway home and smoke-test")
    group = p.add_argument_group("sandbox measurement (gate G2)")
    group.add_argument("--sandbox-samples", dest="sandbox_samples", type=_samples, default=None, metavar="N",
                       help="timed samples per smoke command, with an empty home and installed (1-20, default 5)")
    group.add_argument("--sandbox-login-budget-ms", dest="sandbox_login_budget_ms", type=_positive_int, default=None,
                       metavar="MS", help="budget for the added p95 of an interactive smoke login (default 250)")
    p = sub.add_parser("rollback", parents=[config, reach, control, dry], help="roll back a run (--run ID)")
    p.add_argument("--run", dest="run_id", required=True, metavar="ID")
    p.add_argument("--transport", choices=("auto", "git", "bundle"), default=None)
    p = sub.add_parser("uninstall", parents=common + [dry], help="uninstall per home domain")
    p.add_argument("--restore", default=None, metavar="latest|UTC", help="restore a backup after the uninstall")
    for name in ("disable", "enable"):
        p = sub.add_parser(name, parents=common + [dry], help="%s ~/.mu2edaq/disable through the root path" % (
            "create" if name == "disable" else "remove"))
        p.add_argument("--host-only", dest="host_switch", action="store_true",
                       help="~/.mu2edaq/disable.<shorthost> (only the selected hosts) instead of ~/.mu2edaq/disable "
                            "(every host that shares the home)")
    p = sub.add_parser("ingest", help="continue a --print-commands run")
    p.add_argument("run_dir", metavar="RUN_DIR")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--allow-other-host", dest="allow_other_host", action="store_true",
                   help="ingest a --local run on another host or uid than the run's")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show-run", help="show a run")
    p.add_argument("run_ref", metavar="ID")
    p.add_argument("--json", action="store_true")
    p.add_argument("--runs-dir", dest="runs_dir", default=None)
    return top


def _with_default_command(argv: List[str]) -> List[str]:
    if not argv:
        return ["plan"]
    if argv[0] in SUBCOMMANDS or argv[0] in ("-h", "--help") or argv == ["--version"]:
        return argv
    return ["plan"] + argv


# ==============================================================================================================
# output
# ==============================================================================================================
class Output:
    """Human text on stdout (stderr with ``--json``); one JSON object on stdout with ``--json``."""

    def __init__(self, json_mode: bool) -> None:
        self.json_mode = json_mode

    def say(self, text: str = "") -> None:
        stream = sys.stderr if self.json_mode else sys.stdout
        stream.write(text + "\n")
        stream.flush()

    def warn(self, text: str) -> None:
        sys.stderr.write("mu2edaq-dotfiles-deploy: %s\n" % text)
        sys.stderr.flush()

    def emit(self, obj: Dict[str, Any]) -> None:
        if self.json_mode:
            sys.stdout.write(json.dumps(obj, sort_keys=True) + "\n")
            sys.stdout.flush()


def _table(rows: Sequence[Sequence[str]]) -> str:
    if not rows:
        return ""
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows)


# ==============================================================================================================
# status of a home (INTERFACES 9.4), read loosely
# ==============================================================================================================
@dataclass
class StatusView:
    """The fields of ``status --json`` (schema mu2edaq-dotfiles/status/1) that the deploy logic uses.

    INTERFACES 9.4 fixes the top-level keys; the inner shapes are those of stream D's
    ``share/schema/status-v1.json``: ``integrity {status, modified, missing, unexpected}``, ``lock {install:
    {state free|held|stale, owner, age_s}, check: {...}, staging}``, ``backups {count, bytes, latest}`` (the
    newest backup set only, never a list), ``legacy {files: [{path, class, sha256}]}``, ``home_id {uuid ...}``,
    ``home_stat {writable ...}``, ``safe_mode {active ...}``. Inner values are read tolerantly, so a flatter
    shape works too: ``integrity`` may be a string; ``lock`` a string or ``{state}``; ``backups`` a list of
    names or of objects with ``ts``/``name``/``id``, or an object holding such a list. ``backups`` collects
    every backup name the status shows (with D's shape only ``latest``, plus a ``legacy_latest`` if present);
    ``backup_count`` is ``backups.count`` (or the length of a list), ``None`` when unknown.
    """

    raw: Dict[str, Any]
    installed: bool
    version: Optional[str]
    release_id: Optional[str]
    commit: Optional[str]
    drift: bool
    drift_paths: List[str]
    lock: str
    legacy: List[str]
    backups: List[str]
    home_id: Optional[str]
    writable: Optional[bool]
    disabled: bool
    exit_code: Optional[int]
    backup_count: Optional[int] = None

    @property
    def backups_listed(self) -> bool:
        """True when ``backups`` names every backup set of the home (so a name not in it does not exist)."""
        return self.backup_count is not None and len(self.backups) >= self.backup_count

    @classmethod
    def parse(cls, text: Optional[str]) -> "StatusView":
        if not text:
            raise ValueError("empty status output")
        raw = json.loads(text)
        if not isinstance(raw, dict) or raw.get("schema") != STATUS_SCHEMA:
            raise ValueError("not a %s object" % STATUS_SCHEMA)
        integrity = raw.get("integrity")
        drift_paths: List[str] = []
        if isinstance(integrity, dict):
            for key in ("modified", "missing", "unexpected"):
                drift_paths += [str(p) for p in integrity.get(key) or [] if p]
            state = str(integrity.get("status") or "")
            drift = bool(drift_paths) or state in ("drift", "modified")
        elif isinstance(integrity, str):
            drift = integrity not in ("clean", "ok", "not-installed", "")
        else:
            drift = False
        lock_raw = raw.get("lock")
        if isinstance(lock_raw, dict) and isinstance(lock_raw.get("install"), dict):
            lock_raw = lock_raw["install"]  # D's schema: the install lock; the check lock never blocks an install
        lock_text = str(lock_raw.get("state") if isinstance(lock_raw, dict) else lock_raw or "free")
        lock = "stale" if "stale" in lock_text else "held" if "held" in lock_text else "free"
        legacy_raw = raw.get("legacy")
        files = legacy_raw.get("files") if isinstance(legacy_raw, dict) else legacy_raw
        legacy = []
        for item in files or []:
            name = item.get("path") if isinstance(item, dict) else item
            if name:
                legacy.append(str(name))
        home_id = raw.get("home_id")
        uuid = None
        if isinstance(home_id, dict) and home_id.get("uuid"):
            uuid = str(home_id["uuid"])
        home_stat = raw.get("home_stat") if isinstance(raw.get("home_stat"), dict) else {}
        writable = home_stat.get("writable") if isinstance(home_stat.get("writable"), bool) else None
        safe = raw.get("safe_mode")
        disabled = bool(safe.get("active")) if isinstance(safe, dict) else bool(safe)
        version = raw.get("version") if isinstance(raw.get("version"), str) else None
        installed = bool(raw.get("installed")) if raw.get("installed") is not None else bool(version)
        exit_code = raw.get("exit_code") if isinstance(raw.get("exit_code"), int) else None
        backups_raw = raw.get("backups")
        backups = _backup_names(backups_raw)
        backup_count = None
        if isinstance(backups_raw, dict) and isinstance(backups_raw.get("count"), int) \
                and not isinstance(backups_raw.get("count"), bool) and backups_raw["count"] >= 0:
            backup_count = backups_raw["count"]
        elif isinstance(backups_raw, list):
            backup_count = len(backups)
        return cls(raw=raw, installed=installed, version=version,
                   release_id=raw.get("release_id") if isinstance(raw.get("release_id"), str) else None,
                   commit=raw.get("commit") if isinstance(raw.get("commit"), str) else None, drift=drift,
                   drift_paths=sorted(set(drift_paths)), lock=lock, legacy=sorted(set(legacy)),
                   backups=backups, home_id=uuid, writable=writable, disabled=disabled,
                   exit_code=exit_code, backup_count=backup_count)

    def state(self) -> Dict[str, Any]:
        """The journal's ``before``/``after`` object."""
        return {"installed": self.installed, "version": self.version, "release_id": self.release_id,
                "drift": self.drift, "legacy": list(self.legacy), "backups": list(self.backups),
                "home_id": self.home_id}


def _backup_names(value: Any) -> List[str]:
    names = set()

    def visit(item: Any) -> None:
        if isinstance(item, str):
            match = _UTC_RE.search(item)
            if match:
                names.add(match.group(0))
        elif isinstance(item, dict):
            for key in ("ts", "name", "id", "utc", "path", "latest", "legacy_latest"):
                if isinstance(item.get(key), str):
                    visit(item[key])
            for key in ("list", "entries", "items", "backups"):
                if isinstance(item.get(key), list):
                    for sub in item[key]:
                        visit(sub)
        elif isinstance(item, list):
            for sub in item:
                visit(sub)

    visit(value)
    return sorted(names)


def _vcmp(a: Optional[str], b: Optional[str]) -> Optional[int]:
    pa, pb = versions.parse_vtag(a or ""), versions.parse_vtag(b or "")
    if pa is None or pb is None:
        return None
    return (pa > pb) - (pa < pb)


# ==============================================================================================================
# run context
# ==============================================================================================================
@dataclass
class TargetResult:
    target: Target
    status: str = "pending"
    code: Optional[str] = None
    detail: str = ""
    domain: Optional[str] = None
    role: Optional[str] = None
    access: Optional[str] = None
    version: Optional[str] = None
    release_id: Optional[str] = None
    facts: Dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return self.target.key

    def set(self, status: str, code: Optional[str] = None, detail: str = "") -> None:
        self.status, self.code, self.detail = status, code, detail

    def to_json(self) -> Dict[str, Any]:
        return {"target": self.key, "host": self.target.host.fqdn, "account": self.target.account,
                "class": self.target.host.host_class, "status": self.status, "code": self.code,
                "detail": self.detail, "domain": self.domain, "role": self.role, "access": self.access,
                "version": self.version, "release_id": self.release_id}


@dataclass
class Ctx:
    command: str
    run: RunDir
    meta: Dict[str, Any]
    settings: Any
    out: Output
    journal: Journal
    runner: Any
    hosts: Dict[str, Host]
    targets: List[Target]
    results: Dict[str, TargetResult] = field(default_factory=dict)
    domains: List[Domain] = field(default_factory=list)
    access_cache: Dict[str, str] = field(default_factory=dict)
    ingest: bool = False

    @property
    def release(self) -> Optional[Dict[str, Any]]:
        return self.meta.get("release")

    @property
    def opts(self) -> Dict[str, Any]:
        return self.meta.get("options") or {}

    @property
    def local(self) -> Optional[str]:
        return (self.meta.get("selection") or {}).get("local")

    def replaying(self) -> bool:
        """True while the journal records being written already exist (ingest of a printed run)."""
        return self.journal.replaying

    def say(self, text: str = "") -> None:
        if not self.replaying():
            self.out.say(text)

    def timeout(self, kind: str) -> float:
        override = getattr(self.settings, "command_timeout", None)
        if override:
            return float(override)
        name = {"probe": "probe_timeout", "install": "install_timeout", "sandbox": "install_timeout",
                "uninstall": "install_timeout"}.get(kind, "verify_timeout")
        return float(getattr(self.settings, name, 60) or 60)

    def resolve_server(self, name: str) -> str:
        key = name.strip().lower().rstrip(".")
        if key in self.hosts:
            return key
        matches = [h.fqdn for h in self.hosts.values() if h.short == key]
        return matches[0] if len(matches) == 1 else key


# ==============================================================================================================
# main
# ==============================================================================================================
def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _with_default_command(list(sys.argv[1:] if argv is None else argv))
    parser = build_parser()
    try:
        ns = parser.parse_args(args)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else EXIT["usage"]
    out = Output(bool(getattr(ns, "json", False)))
    try:
        if ns.command == "show-run":
            return cmd_show_run(ns, out)
        if ns.command == "ingest":
            return cmd_ingest(ns, out)
        if ns.command == "canary" and getattr(ns, "decision", None):
            return cmd_canary_decision(ns, out)
        return cmd_new_run(ns, args, out)
    except UsageError as exc:
        out.warn("error: %s" % exc)
        return EXIT["usage"]
    except PreconditionError as exc:
        out.warn("precondition failed (%s): %s" % (exc.code, exc))
        out.emit({"schema": "mu2edaq-bootstrap/deploy-result/1", "exit_code": EXIT["precondition"],
                  "error": str(exc), "code": exc.code})
        return EXIT["precondition"]
    except Aborted as exc:
        out.warn("aborted: %s" % exc)
        return EXIT["aborted"]
    except (Interrupted, KeyboardInterrupt):
        out.warn("interrupted")
        return EXIT["aborted"]
    except (RunError, OSError) as exc:
        # A run directory that cannot be created or read (permissions, a torn journal line, a
        # malformed meta.json): a precondition, never exit 1 ("some targets blocked").
        return _internal_exit(out, exc, "E_PRECONDITION")
    except Exception as exc:  # noqa: BLE001 - the last resort: never let exit 1 mean a crash
        return _internal_exit(out, exc, "E_INTERNAL")


def _internal_exit(out: Output, exc: BaseException, code: str) -> int:
    """One line (and the JSON error document) for an error that ends the tool; exit 3, so it never
    reads as 1 = "some targets blocked, skipped or with a warning". MU2EDAQ_DOTFILES_DEBUG=1
    prints the traceback as well."""
    out.warn("error (%s): %s: %s" % (code, type(exc).__name__, exc))
    if os.environ.get("MU2EDAQ_DOTFILES_DEBUG"):
        import traceback
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
    out.emit({"schema": "mu2edaq-bootstrap/deploy-result/1", "exit_code": EXIT["precondition"],
              "error": "%s: %s" % (type(exc).__name__, exc), "code": code})
    return EXIT["precondition"]


def _settings(ns: argparse.Namespace, out: Output) -> Any:
    try:
        yaml_paths, dotenv_paths = standard_paths(REPO_ROOT, Path.home(), config=getattr(ns, "config", None),
                                                  env_file=getattr(ns, "env_file", None))
        settings = load_settings(ns, DEPLOY_DEFAULTS, os.environ, dotenv_paths, yaml_paths)
    except SettingsError as exc:
        raise UsageError(str(exc)) from None
    for warning in settings.warnings:
        out.warn("warning: %s" % warning)
    return settings


def _snapshot(settings: Any) -> Dict[str, Any]:
    out = {}
    for name in DEPLOY_DEFAULTS:
        value = getattr(settings, name, None)
        if isinstance(value, tuple):
            value = list(value)
        elif isinstance(value, dict):
            value = {k: list(v) if isinstance(v, tuple) else v for k, v in value.items()}
        out[name] = value
    return out


def _check_sandbox_settings(settings: Any) -> None:
    """``sandbox_samples`` 1-20 and ``sandbox_login_budget_ms`` >= 1, from any source (``ValueError``)."""
    samples = getattr(settings, "sandbox_samples", 5)
    budget = getattr(settings, "sandbox_login_budget_ms", 250)
    if isinstance(samples, bool) or not isinstance(samples, int) or not 1 <= samples <= MAX_SANDBOX_SAMPLES:
        raise ValueError("sandbox_samples must be between 1 and %d, got %r" % (MAX_SANDBOX_SAMPLES, samples))
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
        raise ValueError("sandbox_login_budget_ms must be a positive number of milliseconds, got %r" % (budget,))


def _apply_run_settings(settings: Any, snapshot: Any) -> None:
    """Overlay the settings snapshot of an earlier run (meta.json) on ``settings``, except the options
    given on this command line and runs_dir (the run was found through the current one)."""
    if not isinstance(snapshot, dict):
        return
    for name, value in snapshot.items():
        if name not in DEPLOY_DEFAULTS or name == "runs_dir" or settings.sources.get(name) == "cli":
            continue
        if isinstance(value, list):
            value = tuple(value)
        elif isinstance(value, dict):
            value = {k: tuple(v) if isinstance(v, list) else v for k, v in value.items()}
        setattr(settings, name, value)
        settings.sources[name] = "run"


def _source_transports(source: RunDir) -> Dict[str, str]:
    """Per target (``account@fqdn``), the transport the run's install sessions used (tasks.json)."""
    found: Dict[str, str] = {}
    for rdir in source.round_dirs():
        doc = read_json_safe(rdir / "tasks.json") or {}
        for task in doc.get("tasks") or []:
            if task.get("kind") != "install":
                continue
            transport = next((a.split("=", 1)[1] for a in task.get("args") or []
                              if isinstance(a, str) and a.startswith("transport=")), None)
            host = (task.get("host") or {}).get("fqdn")
            if transport in ("git", "bundle") and host:
                for account in task.get("accounts") or []:
                    found["%s@%s" % (account, host)] = transport
    return found


def _settings_from_snapshot(snapshot: Dict[str, Any]) -> Any:
    values = dict(snapshot)
    return types.SimpleNamespace(**values, sources={k: "run" for k in values}, origins={k: "meta.json" for k in values},
                                 files=[], warnings=[])


def cmd_new_run(ns: argparse.Namespace, argv: List[str], out: Output) -> int:
    command = ns.command
    settings = _settings(ns, out)
    if getattr(ns, "show_config", False):
        sys.stdout.write(describe(settings))
        return EXIT["ok"]
    try:
        limits = Limits.from_settings(settings)
        Pacing.from_settings(settings)
        _check_sandbox_settings(settings)
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    checkout = Path(os.path.abspath(os.path.expanduser(settings.checkout or str(REPO_ROOT))))
    runs_dir = Path(os.path.abspath(os.path.expanduser(settings.runs_dir or str(REPO_ROOT / "runs"))))

    if getattr(ns, "resume", None):
        return _resume(ns, settings, runs_dir, out)

    source_run: Optional[RunDir] = None
    if command == "rollback":
        try:
            source_run = RunDir.open(ns.run_id, runs_dir)
        except RunError as exc:
            raise UsageError(str(exc)) from None
        # Undo a run with the settings of that run (INTERFACES 14.4: meta.json stores them for this);
        # only what the command line gives explicitly overrides them.
        _apply_run_settings(settings, (read_json_safe(source_run.file("meta.json")) or {}).get("settings"))
        try:
            limits = Limits.from_settings(settings)
            Pacing.from_settings(settings)
        except ValueError as exc:
            raise UsageError(str(exc)) from None
        checkout = Path(os.path.abspath(os.path.expanduser(settings.checkout or str(REPO_ROOT))))
        inv_hosts, targets, selection = _rollback_selection(source_run)
        _check_local_origin(source_run, read_json_safe(source_run.file("meta.json")) or {}, ns, settings)
        inventory_info = (read_json_safe(source_run.file("meta.json")) or {}).get("inventory") or {}
    else:
        inv_hosts, targets, selection, inventory_info = _select(ns, settings, out)
    if not targets:
        out.warn("the selection is empty: nothing to do")
    local = selection.get("local")

    preflight: Dict[str, Any] = {"checks": []}
    if not local and targets:
        _preflight_ticket(settings, preflight, out, print_mode=bool(getattr(ns, "print_commands", False)))
    release = None
    trust: List[str] = []
    trees: Dict[str, bytes] = {}
    rollback_releases: Dict[str, Dict[str, Any]] = {}
    if command in NEEDS_RELEASE and targets:
        release = _resolve_release(settings, checkout, getattr(ns, "release", None), preflight)
        trust = _read_trust(checkout, preflight)
        trees["plain"] = _build_tree(checkout, release["tag"], bundle=False)
        if command in ("install", "update", "canary", "sandbox") and settings.transport == "bundle":
            trees["bundle"] = _build_tree(checkout, release["tag"], bundle=True)
    elif command == "rollback" and source_run is not None:
        trust = _read_trust(checkout, preflight)
        wanted = sorted({t["before"]["version"] for t in selection["rollback"]
                         if t["action"] == "install" and t["before"].get("version")})
        for tag in wanted:
            rollback_releases[tag] = _resolve_release(settings, checkout, tag, preflight)
        if source_run.has("tree.tar.gz"):
            trees["plain"] = source_run.read_bytes("tree.tar.gz")
        if source_run.has("tree-bundle.tar.gz"):
            trees["bundle"] = source_run.read_bytes("tree-bundle.tar.gz")
        elif (settings.transport == "bundle" or any(t.get("transport") == "bundle" for t in selection["rollback"])) \
                and wanted:
            trees["bundle"] = _build_tree(checkout, wanted[-1], bundle=True, extra_tags=wanted)

    try:
        run = RunDir.create(runs_dir, command, getattr(ns, "wave", None))
    except RunError as exc:
        raise UsageError(str(exc)) from None
    except OSError as exc:
        raise PreconditionError("cannot create a run directory in %s: %s" % (runs_dir, exc)) from None
    for name, data in trees.items():
        run.write_bytes("tree.tar.gz" if name == "plain" else "tree-%s.tar.gz" % name, data)
    cfg = None
    if not local and targets:
        try:
            cfg = write_ssh_config(run.path, Inventory(hosts=inv_hosts, source=Path(os.devnull), sha256=""), settings)
        except SshConfigError as exc:
            raise PreconditionError(str(exc), "E_SSH_CONFIG") from None
    meta = {
        "schema": "mu2edaq-bootstrap/run-meta/1",
        "id": run.id,
        "command": command,
        "created": iso_now(),
        "tool_version": __version__,
        "argv": argv,
        "operator": _operator(),
        "settings": _snapshot(settings),
        "selection": selection,
        "inventory": inventory_info,
        "hosts": {fqdn: host_to_json(host) for fqdn, host in sorted(inv_hosts.items())},
        "release": release,
        "rollback_releases": rollback_releases,
        "trust": trust,
        "trees": sorted(trees),
        "checkout": str(checkout),
        "preflight": preflight,
        "ssh_config": str(cfg) if cfg else None,
        "options": {
            "dry_run": bool(getattr(ns, "dry_run", False)),
            "yes": bool(getattr(ns, "yes", False)),
            "json": bool(getattr(ns, "json", False)),
            "print": bool(getattr(ns, "print_commands", False)),
            "wave": getattr(ns, "wave", None),
            "restore": getattr(ns, "restore", None),
            "host_switch": bool(getattr(ns, "host_switch", False)),
            "rollback_of": source_run.id if source_run else None,
        },
    }
    if meta["options"]["restore"] and not (meta["options"]["restore"] == "latest"
                                            or _UTC_RE.fullmatch(meta["options"]["restore"])):
        raise UsageError("--restore takes latest or a UTC backup name (YYYYMMDDTHHMMSSZ)")
    run.write("meta.json", meta)
    return _run(run, meta, out, ingest=False)


def read_json_safe(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _operator() -> str:
    name = os.environ.get("MU2EDAQ_PERSON") or os.environ.get("USER") or ""
    if not name:
        try:
            name = getpass.getuser()
        except Exception:  # noqa: BLE001 - any failure means unknown
            name = ""
    name = re.sub(r"[^A-Za-z0-9._-]", "", name)[:32]
    return name or "unknown"


# --------------------------------------------------------------------------------------------------------------
# selection
# --------------------------------------------------------------------------------------------------------------
def _select(ns: argparse.Namespace, settings: Any, out: Output):
    try:
        accounts = load_accounts(REPO_ROOT / "config" / "accounts.yaml")
    except AccountsError as exc:
        raise PreconditionError(str(exc), "E_CONFIG") from None
    local_terms = selectors.split_terms(getattr(ns, "local_accounts", None))
    local_login = bool(getattr(ns, "local", False))
    if local_login and local_terms:
        raise UsageError("--local and --local-accounts are mutually exclusive")
    host_options = any(getattr(ns, name, None) for name in ("hosts", "groups", "host_class", "targets", "accounts",
                                                            "all_accounts", "exclude_hosts", "exclude_groups",
                                                            "exclude_host_class", "exclude_targets"))
    if local_login or local_terms:
        if host_options:
            raise UsageError("--local/--local-accounts cannot be combined with host or account selection options")
        host = _local_host(ns, settings)
        if local_login:
            account = _current_account()
            # --local acts on the account running the tool: a managed account only, never root
            # (an operator in a root shell meant --local-accounts) or a personal account.
            if account == "root" or os.geteuid() == 0:
                raise UsageError("--local installs into the home of the account running the tool; as root, name "
                                 "the accounts with --local-accounts")
            if account not in accounts:
                raise UsageError("--local: %r is not an account of config/accounts.yaml" % account)
            targets = [Target(host, account)]
        else:
            fake = types.SimpleNamespace(accounts=local_terms)
            try:
                targets = selectors.select(Inventory(hosts={host.fqdn: host}, source=Path(os.devnull), sha256=""),
                                           accounts, fake)
            except SelectionError as exc:
                raise UsageError(str(exc)) from None
        selection = {"local": "login" if local_login else "root", "local_account": _current_account(),
                     "local_uid": os.geteuid(),
                     "targets": [{"host": host.fqdn, "account": t.account} for t in targets]}
        return {host.fqdn: host}, targets, selection, {"path": None, "sha256": None, "overrides": []}
    inv = _load_inventory(ns, settings, out)
    try:
        targets = selectors.select(inv, accounts, ns)
    except SelectionError as exc:
        raise UsageError(str(exc)) from None
    selection = {"local": None, "local_account": None,
                 "targets": [{"host": t.host.fqdn, "account": t.account} for t in targets]}
    info = {"path": str(inv.source), "sha256": inv.sha256, "overrides": [str(p) for p in inv.overrides]}
    return dict(inv.hosts), targets, selection, info


def _load_inventory(ns: argparse.Namespace, settings: Any, out: Output) -> Inventory:
    try:
        path = find_inventory(getattr(ns, "inventory", None), os.environ, REPO_ROOT)
    except FileNotFoundError as exc:
        raise PreconditionError(str(exc), "E_INVENTORY") from None
    overrides = [REPO_ROOT / "config" / "inventory-overrides.yaml"] + [Path(p) for p in
                                                                       getattr(ns, "inventory_override", []) or []]
    try:
        inv = load_inventory(path, overrides, REPO_ROOT / "config" / "host-classes.yaml",
                             jump_users=settings.jump_users)
    except (InventoryError, OSError) as exc:
        raise PreconditionError(str(exc), "E_INVENTORY") from None
    for warning in inv.warnings:
        out.warn("inventory: %s" % warning)
    return inv


def _current_account() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return os.environ.get("USER", "")


def _local_host(ns: argparse.Namespace, settings: Any) -> Host:
    name = ""
    try:
        proc = subprocess.run(["hostname"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, universal_newlines=True, timeout=10)
        name = proc.stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        pass
    name = name or socket.getfqdn().lower()
    try:
        inv = _load_inventory(ns, settings, Output(True))
        known = inv.get(name) or inv.get(name.split(".", 1)[0])
        if known is not None:
            return Host(known.fqdn, known.short, known.groups, known.host_class, None, None, known.port)
    except PreconditionError:
        pass
    short = name.split(".", 1)[0]
    rules = load_host_classes(REPO_ROOT / "config" / "host-classes.yaml")
    return Host(name, short, (), rules.classify(short), None, None)


def _check_local_origin(run: RunDir, meta: Dict[str, Any], ns: argparse.Namespace, settings: Any) -> None:
    """A --local or --local-accounts run acts on the machine running the tool: its rollback, --resume or
    ingest must run on the host it recorded (and, for --local, as the same uid), or it changes another
    host's home and reports it under the recorded name. --allow-other-host overrides (a home shared by
    both hosts)."""
    selection = meta.get("selection") or {}
    if not selection.get("local") or getattr(ns, "allow_other_host", False):
        return
    recorded = {str(t.get("host") or "") for t in selection.get("targets") or []} - {""}
    if recorded:
        here = _local_host(ns, settings)
        names = {here.fqdn, here.short}
        if not any(r in names or r.split(".", 1)[0] == here.short for r in recorded):
            raise PreconditionError("run %s was a --local run on %s; this host is %s (--allow-other-host if "
                                    "they share the home)" % (run.id, ", ".join(sorted(recorded)), here.fqdn))
    uid = selection.get("local_uid")
    if selection.get("local") == "login" and isinstance(uid, int) and uid != os.geteuid():
        raise PreconditionError("run %s was a --local run as uid %d; this is uid %d" % (run.id, uid, os.geteuid()))


def _rollback_selection(source: RunDir):
    meta = read_json_safe(source.file("meta.json")) or {}
    hosts = {fqdn: host_from_json(data) for fqdn, data in (meta.get("hosts") or {}).items()}
    steps = []
    for record in source.records():
        # An install whose outcome is unknown (the session ended before its frame) may have run: undo it too.
        if record.get("event") == "step" and record.get("step") == "install" and (
                record.get("outcome") == "installed" or record.get("code") == "E_OUTCOME_UNKNOWN"):
            steps.append(record)
    transports = _source_transports(source)
    plan = []
    seen = set()
    for record in reversed(steps):
        key = record.get("target")
        if key in seen:
            continue
        seen.add(key)
        before = record.get("before") or {}
        after = record.get("after") or {}
        if before.get("installed") and versions.parse_vtag(before.get("version") or ""):
            action = "install"
        elif before.get("installed"):
            action = "manual"
        else:
            action = "uninstall"
        restore = None
        if action == "uninstall":
            # the backup set this run's install wrote; when the install displaced legacy files but its backup id
            # is unknown, "latest" (the tool's own choice of the legacy files) rather than restoring nothing
            restore = after.get("backup") or ("latest" if before.get("legacy") else None)
        plan.append({"target": key, "host": record.get("host"), "account": record.get("account"),
                     "access": record.get("access"), "domain": record.get("domain"), "before": before,
                     "after": after, "action": action, "restore": restore, "seq": record.get("seq"),
                     "transport": transports.get(key)})
    targets = []
    for item in plan:
        host = hosts.get(item["host"])
        if host is not None:
            targets.append(Target(host, item["account"]))
    selection = {"local": (meta.get("selection") or {}).get("local"),
                 "local_account": (meta.get("selection") or {}).get("local_account"),
                 "local_uid": (meta.get("selection") or {}).get("local_uid"),
                 "targets": [{"host": t.host.fqdn, "account": t.account} for t in targets], "rollback": plan}
    return hosts, targets, selection


# --------------------------------------------------------------------------------------------------------------
# preflight (DESIGN C.1 step 1)
# --------------------------------------------------------------------------------------------------------------
def _preflight_ticket(settings: Any, preflight: Dict[str, Any], out: Output, print_mode: bool) -> None:
    status = check_ticket(float(settings.min_ticket_minutes))
    check = {"check": "ticket", "ok": status.ok, "minutes": None if status.minutes is None else int(status.minutes),
             "message": status.message}
    preflight["checks"].append(check)
    if status.ok:
        if status.message:
            out.warn(status.message)
        return
    if print_mode:
        out.warn("%s (print mode: commands.sh checks the ticket again before any session)" % status.message)
        return
    raise PreconditionError(status.message, "E_TICKET")


def _git(checkout: Path, *args: str, binary: bool = False, timeout: float = 120):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    try:
        proc = subprocess.run(["git", "-C", str(checkout)] + list(args), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PreconditionError("git %s: %s" % (" ".join(args[:2]), exc), "E_GIT_MISSING") from None
    if proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise PreconditionError("git %s failed in %s: %s" % (" ".join(args[:3]), checkout,
                                                              message[-1] if message else "exit %d" % proc.returncode))
    return proc.stdout if binary else proc.stdout.decode("utf-8", "replace").strip()


def _resolve_release(settings: Any, checkout: Path, wanted: Optional[str], preflight: Dict[str, Any]) \
        -> Dict[str, Any]:
    url = settings.repo_url
    try:
        releases = versions.remote_releases(url)
    except versions.VersionsError as exc:
        raise PreconditionError(str(exc), "E_NETWORK") from None
    if wanted:
        if versions.parse_vtag(wanted) is None:
            raise UsageError("--version must be a strict vX.Y.Z tag, got %r" % wanted)
        match = [r for r in releases if r.tag == wanted]
        if not match:
            raise PreconditionError("release %s is not a strict annotated tag of %s" % (wanted, url), "E_TAG_MISMATCH")
        release = match[0]
    else:
        release = versions.latest(releases)
        if release is None:
            raise PreconditionError("%s has no strict annotated release tag" % url, "E_TAG_MISMATCH")
    if not (checkout / ".git").exists():
        raise PreconditionError("%s is not a git checkout (set --checkout)" % checkout, "E_CHECKOUT")
    try:
        local_commit = _git(checkout, "rev-parse", "--verify", "-q", "refs/tags/%s^{commit}" % release.tag)
    except PreconditionError:
        raise PreconditionError("the tag %s is not in the local checkout %s: git fetch --tags"
                                % (release.tag, checkout), "E_TAG_MISMATCH") from None
    if local_commit != release.commit:
        raise PreconditionError("%s is %s in %s but %s in the local checkout" % (release.tag, release.commit, url,
                                                                               local_commit), "E_TAG_MISMATCH")
    info = {"tag": release.tag, "commit": release.commit, "tag_object": release.tag_object, "url": url}
    preflight["checks"].append({"check": "release", "ok": True, "tag": release.tag, "commit": release.commit})
    return info


def _read_trust(checkout: Path, preflight: Dict[str, Any]) -> List[str]:
    path = checkout / "config" / "release-signers.fpr"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise PreconditionError("cannot read %s: %s" % (path, exc), "E_TRUST") from None
    fprs = []
    for number, line in enumerate(lines, 1):
        text = line.split("#", 1)[0].strip().replace(" ", "")
        if not text:
            continue
        if not _FPR_RE.fullmatch(text):
            raise PreconditionError("%s:%d: not a 40-hex fingerprint" % (path, number), "E_TRUST")
        fprs.append(text.upper())
    if not fprs:
        raise PreconditionError("%s lists no fingerprint" % path, "E_TRUST")
    preflight["checks"].append({"check": "trust", "ok": True, "fingerprints": len(fprs)})
    return fprs


def _build_tree(checkout: Path, tag: str, bundle: bool, extra_tags: Sequence[str] = ()) -> bytes:
    """``git archive`` of the release paths of ``tag`` (gzip, deterministic); with ``bundle``, plus
    ``bundle/mu2edaq-bootstrap.bundle`` holding every strict release tag of the checkout."""
    names = set(_git(checkout, "ls-tree", "--name-only", tag).split())
    paths = [p for p in TREE_PATHS if p in names]
    if "runtime" not in paths:
        raise PreconditionError("%s has no runtime/ directory" % tag, "E_TAG_MISMATCH")
    data = _git(checkout, "archive", "--format=tar", tag, "--", *paths, binary=True)
    if bundle:
        tags = [t for t in _git(checkout, "tag", "--list", "v*").split() if versions.parse_vtag(t)]
        tags = sorted(set(tags) | set(extra_tags) | {tag}, key=lambda t: versions.parse_vtag(t) or (0, 0, 0))
        with tempfile.TemporaryDirectory(prefix="mu2edaq-bundle.") as tmp:
            target = Path(tmp) / "mu2edaq-bootstrap.bundle"
            _git(checkout, "bundle", "create", str(target), *["refs/tags/%s" % t for t in tags])
            blob = target.read_bytes()
        source = tarfile.open(fileobj=io.BytesIO(data), mode="r:")
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:", format=tarfile.PAX_FORMAT) as dest:
            for member in source.getmembers():
                dest.addfile(member, source.extractfile(member) if member.isfile() else None)
            info = tarfile.TarInfo("bundle")
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            dest.addfile(info)
            info = tarfile.TarInfo("bundle/mu2edaq-bootstrap.bundle")
            info.size, info.mode = len(blob), 0o644
            dest.addfile(info, io.BytesIO(blob))
        data = buffer.getvalue()
    return gzip.compress(data, compresslevel=6, mtime=0)


# --------------------------------------------------------------------------------------------------------------
# resume, ingest
# --------------------------------------------------------------------------------------------------------------
def _bundle_tree(run: RunDir, meta: Dict[str, Any]) -> bytes:
    """The bundle-transport tree, built on first use (transport auto chose bundle for some host) and kept."""
    if run.has("tree-bundle.tar.gz"):
        return run.read_bytes("tree-bundle.tar.gz")
    data = _build_tree(Path(meta["checkout"]), meta["release"]["tag"], bundle=True)
    run.write_bytes("tree-bundle.tar.gz", data)
    return data


def _resume(ns: argparse.Namespace, settings: Any, runs_dir: Path, out: Output) -> int:
    try:
        run = RunDir.open(ns.resume, runs_dir)
    except RunError as exc:
        raise UsageError(str(exc)) from None
    meta = run.read("meta.json")
    if meta.get("command") != ns.command:
        raise UsageError("run %s is a %s run, not %s" % (run.id, meta.get("command"), ns.command))
    if (meta.get("options") or {}).get("print"):
        raise UsageError("run %s prints its commands: continue it with ingest %s" % (run.id, run.path))
    _check_local_origin(run, meta, ns, settings)
    meta.setdefault("resumed", []).append(iso_now())
    meta["options"]["yes"] = bool(getattr(ns, "yes", False)) or meta["options"].get("yes", False)
    run.write("meta.json", meta)
    return _run(run, meta, out, ingest=False, append=True)


def cmd_ingest(ns: argparse.Namespace, out: Output) -> int:
    path = Path(os.path.abspath(os.path.expanduser(ns.run_dir)))
    if not (path / "meta.json").is_file():
        raise UsageError("%s is not a run directory (no meta.json)" % path)
    run = RunDir(path)
    meta = run.read("meta.json")
    if not (meta.get("options") or {}).get("print"):
        raise UsageError("run %s was not started with --print-commands" % run.id)
    _check_local_origin(run, meta, ns, _settings_from_snapshot(meta.get("settings") or {}))
    if ns.yes:
        meta["options"]["yes"] = True
    return _run(run, meta, Output(bool(ns.json) or bool(meta["options"].get("json"))), ingest=True)


def _run(run: RunDir, meta: Dict[str, Any], out: Output, ingest: bool, append: bool = False) -> int:
    settings = _settings_from_snapshot(meta["settings"])
    hosts = {fqdn: host_from_json(data) for fqdn, data in (meta.get("hosts") or {}).items()}
    targets = [Target(hosts[item["host"]], item["account"]) for item in meta["selection"]["targets"]
               if item["host"] in hosts]
    print_mode = bool(meta["options"].get("print"))
    journal = run.journal(replay=print_mode)
    trees: Dict[str, Callable[[], bytes]] = {}
    for name in meta.get("trees") or []:
        filename = "tree.tar.gz" if name == "plain" else "tree-%s.tar.gz" % name
        trees[name] = (lambda f=filename: run.read_bytes(f))
    if "bundle" not in trees and meta.get("release") and meta.get("checkout"):
        trees["bundle"] = lambda: _bundle_tree(run, meta)
    payloads = Payloads(REPO_ROOT / "share", Path(meta["ssh_config"]) if meta.get("ssh_config") else None, settings,
                        sorted({h.jump for h in hosts.values() if h.jump}), trees)
    limits = Limits.from_settings(settings)
    first_round = 1
    if append:
        first_round = len(list(run.round_dirs())) + 1
    pacing = Pacing.from_settings(settings)
    if print_mode:
        runner = PrintRunner(run, payloads, journal, settings, limits, JumpLedger(), version=__version__,
                             pacing=pacing)
    else:
        runner = DirectRunner(run, payloads, journal, settings, limits, JumpLedger(), first_round=first_round,
                              pacing=pacing, notify=out.warn)
    ctx = Ctx(command=meta["command"], run=run, meta=meta, settings=settings, out=out, journal=journal,
              runner=runner, hosts=hosts, targets=targets, ingest=ingest)
    for target in targets:
        ctx.results[target.key] = TargetResult(target)
    try:
        return _operate(ctx)
    except Pending as pending:
        line = "! bash %s" % pending.commands
        if pending.missing < pending.total:
            out.warn("round %s: %d of %d sessions have no output yet" % (pending.round_dir.name, pending.missing,
                                                                          pending.total))
        if out.json_mode:
            out.emit({"schema": "mu2edaq-bootstrap/deploy-result/1", "run": run.id, "status": "pending",
                      "exit_code": EXIT["pending"], "commands": str(pending.commands), "line": line,
                      "round": pending.round_dir.name})
        else:
            sys.stderr.write("Run %s waits for round %s (%d sessions): run the line below, then "
                             "mu2edaq-dotfiles-deploy ingest %s\n" % (run.id, pending.round_dir.name, pending.total,
                                                                        run.path))
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        return EXIT["pending"]
    except (ReplayError, RunError) as exc:
        raise PreconditionError(str(exc), "E_REPLAY") from None
    except Interrupted as exc:
        journal.write("end", exit_code=EXIT["aborted"], interrupted=True,
                      sessions_done=sum(1 for r in exc.results if not r.cancelled))
        raise


# ==============================================================================================================
# the operation
# ==============================================================================================================
def _operate(ctx: Ctx) -> int:
    meta = ctx.meta
    ctx.journal.write("run", run=ctx.run.id, command=ctx.command, tool_version=meta.get("tool_version"),
                      operator=meta.get("operator"), wave=ctx.opts.get("wave"), release=ctx.release,
                      targets=len(ctx.targets), dry_run=ctx.opts.get("dry_run"), print=ctx.opts.get("print"),
                      rollback_of=ctx.opts.get("rollback_of"))
    ctx.journal.write("preflight", **meta.get("preflight", {}))
    if not ctx.targets:
        return _finish(ctx)
    if ctx.command in ("disable", "enable"):
        _op_switch(ctx)
    elif ctx.command == "rollback":
        _op_rollback(ctx)
    else:
        discovery = _discovery(ctx)
        _seed_access(ctx, discovery)
        _plan(ctx, discovery)
        if ctx.command == "plan":
            return _finish(ctx)
        if ctx.command == "verify":
            _op_verify(ctx)
        elif ctx.command == "sandbox":
            _op_sandbox(ctx, discovery)
        else:
            _confirm(ctx)
            if ctx.command == "uninstall":
                _op_uninstall(ctx)
            else:
                _op_install(ctx, discovery)
    code = _finish(ctx)
    if ctx.command == "canary" and not ctx.opts.get("dry_run"):
        return _canary_pause(ctx, code)
    return code


def _seed_access(ctx: Ctx, discovery: Dict[str, HostDiscovery]) -> None:
    """Start each target's later sessions with the access mode its host's discovery used: on a root-first host
    that denied root, the steps go straight to login instead of paying one denied root connection per step (the
    host's new-connection budget is small, contract 1.6). The full order stays behind it as the fallback."""
    for target in ctx.targets:
        disc = discovery.get(target.host.fqdn)
        if disc is not None and disc.ok and disc.mode in access.MODES:
            ctx.access_cache.setdefault(target.key, disc.mode)


def _discovery(ctx: Ctx) -> Dict[str, HostDiscovery]:
    by_host: Dict[str, List[str]] = {}
    for target in ctx.targets:
        by_host.setdefault(target.host.fqdn, []).append(target.account)
    hosts = [ctx.hosts[fqdn] for fqdn in sorted(by_host)]
    probe_args: List[str] = []
    if ctx.command in ("install", "update", "canary", "sandbox") and getattr(ctx.settings, "transport", "auto") == "auto" \
            and ctx.release:
        probe_args.append("url=%s" % ctx.release["url"])
    return discover(hosts, by_host, ctx.settings, ctx.runner.run_round, ctx.journal, probe_args,
                    local=ctx.local, local_account=(ctx.meta.get("selection") or {}).get("local_account"))


# --------------------------------------------------------------------------------------------------------------
# plan (DESIGN C.1 step 3)
# --------------------------------------------------------------------------------------------------------------
def _accounts_table() -> Dict[str, Account]:
    try:
        return load_accounts(REPO_ROOT / "config" / "accounts.yaml")
    except AccountsError:
        return {}


#: Commands whose plan refuses a home domain whose member hosts map to different ssh classes: one install writes one
#: ~/.ssh for every member (INTERFACES 13, 14.4, 17.1). verify and uninstall do not write the ssh configuration.
SSH_CLASS_GUARDED = ("plan", "install", "update", "canary", "sandbox")


def _mixed_ssh_domains(ctx: Ctx) -> Dict[int, Dict[str, Optional[str]]]:
    """``{id(domain): {fqdn: ssh class}}`` of the domains whose member hosts resolve to more than one ssh class
    (``config/host-classes.yaml``, as the installer resolves it); empty when the rules cannot be read."""
    try:
        rules = load_host_classes(REPO_ROOT / "config" / "host-classes.yaml")
    except (InventoryError, OSError):
        return {}
    out: Dict[int, Dict[str, Optional[str]]] = {}
    for domain in ctx.domains:
        hosts = [(fqdn, ctx.hosts[fqdn].short, ctx.hosts[fqdn].host_class) for fqdn in domain.members
                 if fqdn in ctx.hosts]
        mixed = mixed_ssh_classes(hosts, rules.ssh_class_of)
        if mixed:
            out[id(domain)] = mixed
    return out


def _absence_trusted(facts: Dict[str, Any], disc: HostDiscovery, expected_here: bool) -> bool:
    """Whether "this account does not exist" may take a target out of scope: always for an account that
    accounts.yaml does not expect on the host's class (an absence is normal there); for an expected one only from
    its own view or the root path, never from another account's login session, which ran that account's rc
    files before the probe and so could say anything (review fleet-tools-5)."""
    if not expected_here:
        return True
    return facts.get("view") == "self" or disc.mode == "root"


def _plan(ctx: Ctx, discovery: Dict[str, HostDiscovery]) -> None:
    accounts = _accounts_table()
    needs_git = ctx.command in ("install", "update", "canary", "sandbox") and not ctx.opts.get("dry_run")
    views: List[HomeView] = []
    for target in ctx.targets:
        result = ctx.results[target.key]
        disc = discovery.get(target.host.fqdn)
        facts = disc.account(target.account) if disc else None
        result.facts = facts or {}
        if disc is None or not disc.ok:
            reach = disc.reach if disc else "error"
            code = "E_AUTH_DENIED" if reach == "auth_denied" else "E_UNREACHABLE"
            result.set("blocked", code, (disc.detail if disc else "") or reach)
            continue
        if facts is None:
            why = disc.unreached.get(target.account, "not described by any probe")
            result.set("blocked", "E_AUTH_DENIED" if why == "auth_denied" else "E_UNREACHABLE", why)
            continue
        expected = accounts.get(target.account)
        expected_here = bool(expected and expected.expected(target.host.host_class))
        if not facts.get("exists") and not _absence_trusted(facts, disc, expected_here):
            # Only another account's login session says so, and that session ran the other account's rc files
            # first (anyone who can log in as the probe account controls its output): an account that
            # accounts.yaml expects here is not taken out of scope on that word (review fleet-tools-5).
            result.set("blocked", "E_UNREACHABLE", "absent according to %s's session only; not confirmed (its own "
                       "login or the root path decides)" % (disc.login or "the probe account"))
            continue
        if not facts.get("exists"):
            # out of scope; info, or a warning where accounts.yaml expects the account (DESIGN C.1 step 3)
            if expected_here:
                result.set("skipped", "I_ACCOUNT_ABSENT", "account absent (expected on %s)" % target.host.host_class)
            else:
                result.set("absent", "I_ACCOUNT_ABSENT", "account absent")
            continue
        if not facts.get("home_exists"):
            if expected_here:
                result.set("skipped", "E_HOME_MISSING", "home %s does not exist" % facts.get("home"))
            else:
                result.set("absent", "I_NO_HOME", "home %s does not exist" % facts.get("home"))
            continue
        if facts.get("shell_ok") is False:
            result.set("blocked", "E_SHELL_INVALID", "login shell %s" % facts.get("shell"))
            continue
        if facts.get("owner_ok") is False:
            owner = (facts.get("home_stat") or {}).get("uid")
            result.set("blocked", "E_HOME_NOT_OWNED", "home owned by uid %s, not %s" % (owner, facts.get("uid")))
            continue
        if facts.get("writable") is False:
            result.set("blocked", "E_HOME_NOT_WRITABLE", "home not writable by %s" % target.account)
            continue
        tools = (disc.facts or {}).get("tools") or {}
        if needs_git and isinstance(tools.get("git"), dict) and not tools["git"].get("path"):
            result.set("blocked", "E_GIT_MISSING", "git is not installed on %s" % target.host.short)
            continue
        lock = facts.get("lock") or {}
        if isinstance(lock, dict) and lock.get("state") == "held" and isinstance(lock.get("age_s"), int) \
                and lock["age_s"] > 1800:
            result.set("blocked", "E_LOCK_STALE", "install.lock held for %d s" % lock["age_s"])
            continue
        installed = facts.get("installed") or {}
        result.version = installed.get("version") if isinstance(installed, dict) else None
        result.set("in-scope", "W_DISABLED" if facts.get("disabled") else None,
                   "kill switch present" if facts.get("disabled") else "")
        stat = facts.get("home_stat") or {}
        fs = facts.get("fs") or {}
        hid = facts.get("home_id") if facts.get("view") == "self" else None
        views.append(HomeView(host=target.host.fqdn, host_class=target.host.host_class, account=target.account,
                              home=facts.get("home"), inode=stat.get("inode") if isinstance(stat.get("inode"), int)
                              else None, fs_source=fs.get("source"), fs_type=fs.get("fstype"),
                              fs_target=fs.get("target"), home_id=hid if isinstance(hid, dict) else None))
    ctx.domains = build_domains(views, ctx.resolve_server)
    in_domain = set()
    ordered = sorted(ctx.domains, key=lambda d: (d.account, d.primary or ""))
    for number, domain in enumerate(ordered, 1):
        domain.label = "D%d" % number
        for fqdn in domain.members:
            key = "%s@%s" % (domain.account, fqdn)
            in_domain.add(key)
            result = ctx.results[key]
            result.domain = domain.label
            result.role = "primary" if fqdn == domain.primary else "member"
    for result in ctx.results.values():
        if result.status == "in-scope" and result.key not in in_domain:
            result.set("blocked", "E_UNREACHABLE", "no inode for the home: cannot place it in a home domain")
    mixed = _mixed_ssh_domains(ctx) if ctx.command in SSH_CLASS_GUARDED else {}
    for domain in ordered:
        classes = mixed.get(id(domain))
        if not classes:
            continue
        detail = ("home domain %s spans ssh classes (%s): one install would write one ~/.ssh for all of them; give "
                  "these hosts one ssh class in config/host-classes.yaml (the ssh class follows the home domain)"
                  % (domain.label, describe_ssh_classes(classes)))
        for fqdn in domain.members:
            result = ctx.results["%s@%s" % (domain.account, fqdn)]
            if result.status == "in-scope":
                result.set("blocked", "E_DOMAIN_MIXED_SSH_CLASS", detail)
    if mixed:
        ctx.domains = [d for d in ctx.domains if id(d) not in mixed]  # no session for a refused domain
    plan = {
        "schema": "mu2edaq-bootstrap/plan/1", "run": ctx.run.id, "command": ctx.command, "created": iso_now(),
        "release": ctx.release, "inventory": ctx.meta.get("inventory"), "options": ctx.opts,
        "targets": [ctx.results[t.key].to_json() for t in ctx.targets],
        "domains": [d.to_json() for d in ordered],
        "discovery": {fqdn: disc.to_journal() for fqdn, disc in sorted(discovery.items())},
    }
    if not ctx.replaying():
        ctx.run.write("plan.json", plan)
    counts = _counts(ctx)
    ctx.journal.write("plan", targets=len(ctx.targets), domains=len(ctx.domains), counts=counts,
                      domain_ids=[d.id for d in ordered])
    _print_plan(ctx, ordered)


def _counts(ctx: Ctx) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for result in ctx.results.values():
        counts[result.status] = counts.get(result.status, 0) + 1
    return dict(sorted(counts.items()))


def _print_plan(ctx: Ctx, ordered: List[Domain]) -> None:
    if ctx.replaying():
        return
    release = ctx.release or {}
    ctx.out.say("Run %s: %s%s, release %s (%s)" % (
        ctx.run.id, ctx.command, " --dry-run" if ctx.opts.get("dry_run") else "", release.get("tag", "-"),
        (release.get("commit") or "-")[:12]))
    rows = [("TARGET", "CLASS", "DOMAIN", "ROLE", "INSTALLED", "PLAN", "NOTE")]
    absent = 0
    for target in sorted(ctx.targets, key=lambda t: (t.account, class_rank(t.host.host_class), t.host.fqdn)):
        result = ctx.results[target.key]
        if result.status == "absent":
            absent += 1
            continue
        plan = result.status if result.status != "in-scope" else (
            "act" if result.role == "primary" or ctx.command in ("verify", "sandbox") else "verify")
        rows.append(("%s@%s" % (target.account, target.host.short), target.host.host_class, result.domain or "-",
                     result.role or "-", result.version or ("?" if result.status == "in-scope" else "-"), plan,
                     " ".join(x for x in (result.code or "", result.detail) if x)))
    ctx.out.say(_table(rows))
    if absent:
        ctx.out.say("(%d selected account/host pair(s) not shown: the account or its home does not exist there)"
                    % absent)
    for domain in ordered:
        if len(domain.members) > 1 or domain.flags:
            ctx.out.say("%s %s: %s home %s, primary %s, members %s%s" % (
                domain.label, domain.account, domain.kind, domain.home, domain.primary, ", ".join(domain.members),
                (" [%s]" % ", ".join(domain.flags)) if domain.flags else ""))


def _confirm(ctx: Ctx) -> None:
    """Without --yes the operator confirms the plan. The answer is journaled; ingest reuses the recorded one."""
    if ctx.opts.get("dry_run"):
        return
    acting = sum(1 for d in ctx.domains if d.primary)
    covered = sum(len(d.members) for d in ctx.domains)
    question = "%s on %d home domain(s) covering %d target(s)?" % (ctx.command, acting, covered)
    if ctx.replaying():
        answer = ctx.journal.write("confirm", question=question).get("answer")
    else:
        if ctx.opts.get("yes"):
            answer = "yes"
        elif not acting:
            answer = "nothing"
        elif sys.stdin.isatty():
            ctx.out.say(question + " [y/N] ")
            reply = sys.stdin.readline().strip().lower()
            answer = "yes" if reply in ("y", "yes") else "no"
        else:
            answer = "no"
        ctx.journal.write("confirm", question=question, answer=answer)
    if answer not in ("yes", "nothing"):
        raise Aborted("not confirmed (use --yes for a non-interactive run)")


# --------------------------------------------------------------------------------------------------------------
# sessions with access fallback
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Outcome:
    """The final session of one item after access fallback."""

    session: Optional[Session]
    frame: Optional[AccountResult]
    mode: Optional[str]
    attempts: List[Dict[str, Any]]
    failure: Optional[str] = None  # reach or reserved-code reason when no frame could be had
    code: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.frame is not None and self.frame.complete

    def body(self) -> Dict[str, Any]:
        if self.frame is None:
            return {}
        try:
            data = json.loads(self.frame.body)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


@dataclass
class Item:
    ident: str
    target: Target
    kind: str
    args: Tuple[str, ...] = ()
    tree: Optional[str] = None
    domain: Optional[str] = None
    modes: Optional[Tuple[str, ...]] = None
    remote_cmd: str = REMOTE_COMMAND


def _modes_for(ctx: Ctx, target: Target, preferred: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
    if ctx.local:
        return (ctx.local,)
    order = tuple(preferred) if preferred else access.access_order(target.host, ctx.settings)
    cached = ctx.access_cache.get(target.key)
    if cached and cached in order:
        return (cached,) + tuple(m for m in order if m != cached)
    return order


def _sessions(ctx: Ctx, step: str, items: Sequence[Item]) -> Dict[str, Outcome]:
    """Run ``items``, falling back to the next access mode only after ``auth_denied`` (or a root path that cannot
    be used: reserved statuses 103/104).

    A login-mode item is one session as its account. Root-mode items of one round that go to the same host with
    the same payload (kind, arguments, tree, remote command) share **one** session: ``runuser`` runs the account
    script for each of their accounts in turn (each account's files are written by that account), so a
    multi-account host costs one ssh connection per step instead of one per account (contract 1.6: mu2e-mgr-01
    throttles new connections from the shared gateway). The shared session's time limit is the per-account limit
    times the number of accounts; each account keeps its own remote limit."""
    outcomes: Dict[str, Outcome] = {}
    state = {}
    for item in items:
        modes = item.modes if item.modes is not None else _modes_for(ctx, item.target)
        if not modes:
            outcomes[item.ident] = Outcome(None, None, None, [], "no_access", "E_UNREACHABLE")
            continue
        state[item.ident] = (item, list(modes), 0)
    connect = int(getattr(ctx.settings, "connect_timeout", 15) or 15)
    attempt = 0
    while state:
        attempt += 1
        groups: "Dict[Any, List[str]]" = {}
        order: List[Any] = []
        for ident in sorted(state):
            item, modes, index = state[ident]
            mode = modes[index]
            if mode == "root" and not ctx.local:
                group = ("root", item.target.host.fqdn, item.kind, item.args, item.tree, item.remote_cmd)
            else:
                group = ("one", ident)
            if group not in groups:
                groups[group] = []
                order.append(group)
            groups[group].append(ident)
        specs, owners = [], []
        used_keys: Dict[str, int] = {}
        for group in order:
            idents = groups[group]
            item, modes, index = state[idents[0]]
            mode = modes[index]
            accounts = tuple(state[ident][0].target.account for ident in idents)
            kind_timeout = ctx.timeout(item.kind)
            # The remote limit must fire before the local one: the local timer counts from the ssh spawn
            # (connect, jump, GSSAPI, payload transfer), the remote one from the script's start.
            account_timeout = max(10, int(kind_timeout) - (10 + 2 * connect + 30))
            if len(idents) == 1:
                key = "%s:%d:%s:%s" % (step, attempt, mode, item.target.key)
                meta: Dict[str, Any] = {"step": step, "target": item.target.key, "attempt": attempt}
                domain, domains = item.domain, ()  # type: Optional[str], Tuple[str, ...]
            else:
                key = "%s:%d:%s:%s[%d]" % (step, attempt, mode, item.target.host.fqdn, len(idents))
                meta = {"step": step, "targets": [state[i][0].target.key for i in idents], "attempt": attempt}
                domain = None
                domains = tuple(sorted({state[i][0].domain for i in idents if state[i][0].domain}))
            used_keys[key] = used_keys.get(key, 0) + 1
            if used_keys[key] > 1:
                key = "%s#%d" % (key, used_keys[key])
            specs.append(SessionSpec(
                key=key, kind=item.kind, host=item.target.host, mode=mode,
                login=access.login_user(mode, item.target.account), accounts=accounts, args=item.args,
                tree=item.tree, timeout=kind_timeout * len(idents), account_timeout=account_timeout,
                domain=domain, domains=domains, remote_cmd=item.remote_cmd, local=bool(ctx.local), meta=meta))
            owners.append(idents)
        sessions = ctx.runner.run_round(step, specs)
        for ident, session in ((i, session) for idents, session in zip(owners, sessions) for i in idents):
            item, modes, index = state[ident]
            frame = session.frame(item.target.account)
            record = {"mode": modes[index], "reach": session.reach, "rc": session.rc,
                      "frame_rc": frame.rc if frame else None}
            previous = outcomes.get(ident)
            attempts = (previous.attempts if previous else []) + [record]
            denied = session.reach == "auth_denied" or (
                session.reach == "ok" and frame is not None and frame.rc in (RC_NO_RUNUSER, RC_NOT_ROOT))
            if denied and index + 1 < len(modes):
                outcomes[ident] = Outcome(None, None, None, attempts, "auth_denied", "E_AUTH_DENIED")
                state[ident] = (item, modes, index + 1)
                continue
            del state[ident]
            if session.reach == "ok" and frame is not None and frame.complete and frame.rc not in (
                    RC_NO_RUNUSER, RC_NOT_ROOT):
                ctx.access_cache[item.target.key] = modes[index]
                outcomes[ident] = Outcome(session, frame, modes[index], attempts)
            elif session.reach == "ok":
                reason = frame.reason if frame else "no frame (payload not decoded)"
                outcomes[ident] = Outcome(session, frame, modes[index], attempts, reason or "error", "E_UNREACHABLE")
            else:
                code = "E_AUTH_DENIED" if session.reach == "auth_denied" else "E_UNREACHABLE"
                failure = session.reach
                if session.reach == THROTTLED:
                    failure = "throttled: the host's new-connection rate limit refused %d attempt(s)" % (
                        session.throttled)
                outcomes[ident] = Outcome(session, None, modes[index], attempts, failure, code)
    return outcomes


#: Reach values of a session that ended before its remote command could start: nothing was attempted.
#: ``throttled``: a host's new-connection rate limit refused every attempt (executor.THROTTLED).
NEVER_STARTED = ("auth_denied", "dns", "refused", "unreachable", "jump_down", THROTTLED)


def _not_reached(outcome: Outcome) -> bool:
    """True when no account script ran (no access path, denied, unreachable): nothing was attempted.
    A session killed by the local timeout, or one that died with a generic ssh error after the payload
    was sent (``Timeout, server ... not responding``, ``Broken pipe``), may have run the account script to
    its end: its outcome is unknown, not "not reached" (review fleet-tools-2)."""
    if outcome.frame is not None:
        return False
    session = outcome.session
    if session is None:
        return True
    if session.timed_out:
        return False
    return session.reach in NEVER_STARTED or (session.reach == "timeout" and session.rc == 255)


def _outcome_unknown(outcome: Outcome) -> bool:
    """A session without a frame that may have run its account script (see _not_reached)."""
    return outcome.frame is None and not _not_reached(outcome)


def _failure_status(outcome: Outcome) -> str:
    return "blocked" if _not_reached(outcome) else "failed"


def _failure_code(outcome: Outcome, mutating: bool) -> Optional[str]:
    """E_OUTCOME_UNKNOWN for a mutating step whose session may have run (rollback treats such an install as
    possibly done), else the outcome's own code."""
    return "E_OUTCOME_UNKNOWN" if mutating and _outcome_unknown(outcome) else outcome.code


def _failure_text(outcome: Outcome) -> str:
    path = " -> ".join("%s:%s" % (a["mode"], a["reach"]) for a in outcome.attempts)
    return "%s (%s)" % (outcome.failure or "failed", path) if path else (outcome.failure or "failed")


# --------------------------------------------------------------------------------------------------------------
# install / update / canary (DESIGN C.1 step 4)
# --------------------------------------------------------------------------------------------------------------
@dataclass
class DState:
    domain: Domain
    index: int = 0
    pre: Optional[StatusView] = None
    post: Optional[StatusView] = None
    outcome: str = "pending"
    code: Optional[str] = None
    detail: str = ""
    lock_tries: int = 0
    access: Optional[str] = None
    depth: int = 0
    install: Dict[str, Any] = field(default_factory=dict)

    @property
    def host(self) -> Optional[str]:
        members = self.domain.members
        return members[self.index] if self.index < len(members) else None


def _transport_for(ctx: Ctx, fqdn: str, discovery: Dict[str, HostDiscovery]) -> str:
    choice = getattr(ctx.settings, "transport", "auto")
    if choice in ("git", "bundle"):
        return choice
    facts = (discovery.get(fqdn).facts if discovery.get(fqdn) else {}) or {}
    return "bundle" if facts.get("url_reachable") is False else "git"


def _install_args(ctx: Ctx, transport: str, host: Host, version: Optional[str] = None, commit: Optional[str] = None,
                  allow_downgrade: bool = False, on_drift: Optional[str] = None) -> Tuple[str, ...]:
    release = ctx.release or {}
    args = ["version=%s" % (version or release.get("tag")), "commit=%s" % (commit or release.get("commit")),
            "url=%s" % release.get("url", ctx.settings.repo_url), "transport=%s" % transport,
            "on_drift=%s" % (on_drift or ctx.settings.on_drift), "run=%s" % ctx.run.id,
            "host_class=%s" % host.host_class]
    args += ["trust=%s" % fpr for fpr in ctx.meta.get("trust") or []]
    if allow_downgrade:
        args.append("allow_downgrade=1")
    if ctx.opts.get("dry_run"):
        args.append("dry_run=1")
    return tuple(args)


def _decide(ctx: Ctx, ds: DState, view: StatusView) -> None:
    target_version = (ctx.release or {}).get("tag")
    ds.pre = view
    if ctx.command == "update" and not view.installed:
        ds.outcome, ds.code, ds.detail = "skipped", "W_NOT_INSTALLED", "not installed (update needs an install)"
    elif view.writable is False:
        ds.outcome, ds.code, ds.detail = "blocked", "E_HOME_NOT_WRITABLE", "home not writable"
    elif view.lock == "stale":
        ds.outcome, ds.code, ds.detail = "blocked", "E_LOCK_STALE", "install.lock is stale"
    elif view.lock == "held":
        ds.outcome, ds.code, ds.detail = "lock", None, "install.lock is held"
    elif view.installed and view.version == target_version and not view.drift:
        ds.outcome, ds.code, ds.detail = "current", None, "already at %s" % target_version
        ds.post = view
    elif view.installed and (_vcmp(view.version, target_version) or 0) > 0:
        ds.outcome, ds.code, ds.detail = "blocked", "E_DOWNGRADE", "installed %s is newer than %s (use rollback)" % (
            view.version, target_version)
    elif view.drift and ctx.settings.on_drift == "abort":
        ds.outcome, ds.code, ds.detail = "blocked", "W_DRIFT", "drift (%s) with --on-drift abort" % (
            ", ".join(view.drift_paths) or "integrity")
    else:
        ds.outcome, ds.code, ds.detail = "install", None, ""


def _op_install(ctx: Ctx, discovery: Dict[str, HostDiscovery]) -> None:
    dry = bool(ctx.opts.get("dry_run"))
    states = [DState(d) for d in sorted(ctx.domains, key=lambda d: d.id)]
    by_id = {ds.domain.id: ds for ds in states}
    queue_pre = [ds for ds in states if ds.host]
    queue_install: List[DState] = []
    splits_done = 0
    lock_delay = float(getattr(ctx.settings, "lock_retry_delay", 15) or 0)
    lock_retries = int(getattr(ctx.settings, "lock_retries", 3) or 0)
    while queue_pre or queue_install:
        # (a) pre-state on the current primary candidate
        if queue_pre:
            items = [Item(ds.domain.id, Target(ctx.hosts[ds.host], ds.domain.account), "status", ("--no-network",),
                          "plain", None) for ds in queue_pre]
            outcomes = _sessions(ctx, "pre-state", items)
            again: List[DState] = []
            for ds in queue_pre:
                outcome = outcomes[ds.domain.id]
                target = Target(ctx.hosts[ds.host], ds.domain.account)
                if not outcome.ok:
                    _step(ctx, ds, target, "pre-state", "failed", outcome.code, _failure_text(outcome), outcome)
                    ds.index += 1
                    if ds.host:
                        again.append(ds)
                    else:
                        ds.outcome, ds.code, ds.detail = "blocked", outcome.code, "no usable primary: %s" % \
                            _failure_text(outcome)
                    continue
                ds.access = outcome.mode
                try:
                    view = StatusView.parse(outcome.frame.body if outcome.frame else None)
                except ValueError as exc:
                    ds.outcome, ds.code, ds.detail = "failed", "E_TOOL_BROKEN", "status: %s" % exc
                    _step(ctx, ds, target, "pre-state", "failed", ds.code, ds.detail, outcome)
                    continue
                _decide(ctx, ds, view)
                _step(ctx, ds, target, "pre-state", ds.outcome, ds.code, ds.detail, outcome, before=view.state())
                if ds.outcome == "lock":
                    if ds.lock_tries < lock_retries:
                        ds.lock_tries += 1
                        again.append(ds)
                    else:
                        ds.outcome, ds.code, ds.detail = "blocked", "E_LOCK_HELD", "install.lock still held"
                elif ds.outcome == "install":
                    queue_install.append(ds)
            if again and any(ds.outcome == "lock" for ds in again):
                ctx.runner.pause(lock_delay)
            queue_pre = again
            if queue_pre and not queue_install:
                continue
        # (b) install on the primary
        if queue_install:
            items = []
            for ds in queue_install:
                host = ctx.hosts[ds.host]
                items.append(Item(ds.domain.id, Target(host, ds.domain.account), "install",
                                  _install_args(ctx, _transport_for(ctx, host.fqdn, discovery), host),
                                  "bundle" if _transport_for(ctx, host.fqdn, discovery) == "bundle" else "plain",
                                  ds.domain.id, modes=(ds.access,) if ds.access else None))
            outcomes = _sessions(ctx, "install", items)
            for ds in queue_install:
                outcome = outcomes[ds.domain.id]
                target = Target(ctx.hosts[ds.host], ds.domain.account)
                _install_result(ctx, ds, target, outcome, dry)
                if ds.outcome == "lock":
                    if ds.lock_tries < lock_retries:
                        ds.lock_tries += 1
                        queue_pre.append(ds)
                    else:
                        ds.outcome, ds.code, ds.detail = "blocked", "E_LOCK_HELD", "install.lock still held"
            if any(ds.outcome == "lock" for ds in queue_pre):
                ctx.runner.pause(lock_delay)
            queue_install = []
        # (d) verify the other members of domains that are now current or installed
        candidates = [ds for ds in states if ds.outcome in ("current", "installed") and not ds.install.get("verified")
                      and len(ds.domain.members) > 1]
        if candidates and not dry:
            new_states = _verify_members(ctx, candidates, splits_done)
            if new_states:
                splits_done += 1
            for ns_ in new_states:
                states.append(ns_)
                by_id[ns_.domain.id] = ns_
                if ns_.outcome == "install":
                    queue_install.append(ns_)
        for ds in candidates:
            ds.install["verified"] = True
    _apply_domain_outcomes(ctx, states)


def _install_result(ctx: Ctx, ds: DState, target: Target, outcome: Outcome, dry: bool) -> None:
    if not outcome.ok:
        ds.outcome, ds.code, ds.detail = _failure_status(outcome), _failure_code(outcome, not dry), \
            _failure_text(outcome)
        if ds.code == "E_OUTCOME_UNKNOWN":
            ds.detail = "the session ended before the account script reported; the install may have run " \
                        "(mu2edaq-dotfiles-deploy verify shows the state): %s" % ds.detail
        _step(ctx, ds, target, "install", ds.outcome, ds.code, ds.detail, outcome,
              before=ds.pre.state() if ds.pre else None)
        return
    body = outcome.body()
    frame = outcome.frame
    result = body.get("result")
    if frame is not None and frame.rc == RC_ABSENT:
        ds.outcome, ds.code, ds.detail = "absent", "I_ACCOUNT_ABSENT", "account absent"
    elif result == "lock-busy" or (frame is not None and frame.rc == 3):
        ds.outcome, ds.code, ds.detail = "lock", None, "install.lock is held"
    elif result == "precondition":
        ds.outcome, ds.code, ds.detail = "blocked", body.get("code") or "E_PRECONDITION", body.get("error") or ""
    elif dry and result == "dry-run":
        ds.outcome, ds.code, ds.detail = "would-install", None, "install --dry-run ok"
    elif result == "installed":
        post = None
        try:
            post = StatusView.parse((body.get("post_status") or {}).get("json"))
        except ValueError as exc:
            ds.detail = "post-install status unreadable: %s" % exc
        ds.post = post
        info = _json_text((body.get("install") or {}).get("json"))
        backup = info.get("backup") if isinstance(info.get("backup"), str) else None
        if backup and not _UTC_RE.fullmatch(backup):
            match = _UTC_RE.search(backup)
            backup = match.group(0) if match else None
        if backup is None and post is not None and ds.pre is not None:
            fresh = sorted(set(post.backups) - set(ds.pre.backups))
            backup = fresh[-1] if fresh else None
        ds.install.update(backup=backup, rc=frame.rc if frame else None)
        verify_rc = (body.get("verify") or {}).get("rc")
        tag = (ctx.release or {}).get("tag")
        if post is None or post.version != tag:
            ds.outcome, ds.code = "failed", "E_INSTALL_FAILED"
            ds.detail = "after the install the status shows %s, not %s" % (post.version if post else "nothing", tag)
        elif verify_rc not in (0, None) or post.drift:
            ds.outcome, ds.code, ds.detail = "installed", "W_DRIFT", "installed; integrity reports drift (%s)" % (
                ", ".join(post.drift_paths) or "verify exit %s" % verify_rc)
        else:
            # Exit 1 of install means "drift or warnings" (INTERFACES 8): drift is judged from the post-state and
            # the installed verify above; anything else is a warning of the install itself (a missing tool, a
            # package that failed), reported but not counted as drift.
            warnings = [str(w) for w in info.get("warnings") or [] if w] if isinstance(info.get("warnings"), list) \
                else []
            ds.outcome, ds.code = "installed", None
            ds.detail = "installed %s" % post.release_id
            if warnings or (frame is not None and frame.rc == 1):
                ds.detail += "; install warnings: %s" % ("; ".join(warnings[:3]) or "exit 1")
    else:
        ds.outcome = "failed"
        ds.code = body.get("code") or ("E_INSTALL_FAILED" if frame is None or frame.rc not in RC_REASONS
                                       else "E_UNREACHABLE")
        ds.detail = body.get("error") or (frame.reason if frame else "") or "install session exit %s" % (
            frame.rc if frame else "?")
    _step(ctx, ds, target, "install", ds.outcome, ds.code, ds.detail, outcome,
          before=ds.pre.state() if ds.pre else None,
          after=dict(ds.post.state(), backup=ds.install.get("backup")) if ds.post else None)


def _json_text(text: Any) -> Dict[str, Any]:
    if not isinstance(text, str):
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _shell_problems(body: Dict[str, Any]) -> List[str]:
    problems = []
    for name, check in sorted((body.get("shells") or {}).items()):
        if not isinstance(check, dict):
            continue
        if check.get("rc") not in (0,) or check.get("stdout_bytes") or check.get("stderr_bytes"):
            problems.append("%s: rc=%s stdout=%s stderr=%s%s" % (
                name, check.get("rc"), check.get("stdout_bytes"), check.get("stderr_bytes"),
                (" (%s)" % check["stderr_head"]) if check.get("stderr_head") else ""))
    return problems


def _verify_members(ctx: Ctx, candidates: List[DState], splits_done: int) -> List[DState]:
    """DESIGN C.1 step 4d: every other member must show the primary's home-id and release; working shells."""
    items, owner = [], {}
    for ds in candidates:
        for fqdn in ds.domain.members:
            if fqdn == ds.host:
                continue
            ident = "%s|%s" % (ds.domain.id, fqdn)
            items.append(Item(ident, Target(ctx.hosts[fqdn], ds.domain.account), "verify", ("--no-network",), "plain"))
            owner[ident] = (ds, fqdn)
    outcomes = _sessions(ctx, "member-verify", items)
    created: List[DState] = []
    for ident in sorted(outcomes):
        ds, fqdn = owner[ident]
        outcome = outcomes[ident]
        target = Target(ctx.hosts[fqdn], ds.domain.account)
        result = ctx.results[target.key]
        result.access = outcome.mode
        if not outcome.ok:
            result.set(_failure_status(outcome), outcome.code, "member verification: %s" % _failure_text(outcome))
            _step(ctx, ds, target, "member-verify", result.status, outcome.code, result.detail, outcome)
            continue
        body = outcome.body()
        try:
            view = StatusView.parse((body.get("status") or {}).get("json"))
        except ValueError as exc:
            result.set("failed", "E_TOOL_BROKEN", "member status: %s" % exc)
            _step(ctx, ds, target, "member-verify", "failed", "E_TOOL_BROKEN", result.detail, outcome)
            continue
        primary = ds.post or ds.pre
        same = primary is not None and view.installed == primary.installed and \
            view.release_id == primary.release_id and view.home_id == primary.home_id
        if not same:
            if splits_done >= 3:
                result.set("failed", "W_HOME_ID_CONFLICT", "member still differs after 3 split rounds")
                _step(ctx, ds, target, "member-verify", "failed", result.code, result.detail, outcome,
                      after=view.state())
                continue
            new = DState(ds.domain.split(fqdn), depth=ds.depth + 1)
            new.domain.label = "%s.%s" % (ds.domain.label, target.host.short)
            new.access = outcome.mode
            _decide(ctx, new, view)
            result.domain, result.role = new.domain.label, "primary"
            _step(ctx, ds, target, "split", "split", "W_HOME_ID_CONFLICT",
                  "home-id %s / release %s differ from the primary's %s / %s" % (
                      view.home_id, view.release_id, primary.home_id if primary else None,
                      primary.release_id if primary else None), outcome, after=view.state(),
                  new_domain=new.domain.id)
            if new.outcome == "lock":
                new.outcome = "install"
            created.append(new)
            continue
        problems = _shell_problems(body)
        verify_rc = (body.get("verify") or {}).get("rc")
        if problems:
            result.set("failed", "E_RC_SYNTAX", "non-interactive shells on this host: %s" % "; ".join(problems))
        elif verify_rc not in (0, None) or view.drift:
            result.set("verified", "W_DRIFT", "same home as %s; integrity reports drift" % ds.host)
        else:
            result.set("verified", None, "same home as %s" % ds.host)
        result.version, result.release_id = view.version, view.release_id
        _step(ctx, ds, target, "member-verify", result.status, result.code, result.detail, outcome,
              after=view.state())
    return created


def _apply_domain_outcomes(ctx: Ctx, states: List[DState]) -> None:
    for ds in states:
        if ds.outcome == "lock":
            ds.outcome, ds.code, ds.detail = "blocked", "E_LOCK_HELD", "install.lock still held"
        status = {"current": "current", "installed": "installed", "would-install": "would-install",
                  "install": "failed", "pending": "failed"}.get(ds.outcome, ds.outcome)
        hosts = [ds.host] if ds.host else []
        if ds.outcome in ("blocked", "skipped", "failed", "absent") and not ds.host:
            hosts = list(ds.domain.members)
        for fqdn in hosts:
            result = ctx.results.get("%s@%s" % (ds.domain.account, fqdn))
            if result is None:
                continue
            result.set(status, ds.code, ds.detail)
            result.access = ds.access
            view = ds.post or ds.pre
            if view is not None:
                result.version, result.release_id = view.version, view.release_id
        for fqdn in ds.domain.members:
            result = ctx.results.get("%s@%s" % (ds.domain.account, fqdn))
            if result is None or result.status != "in-scope":
                continue
            if ds.outcome in ("blocked", "failed", "skipped", "absent"):
                result.set(ds.outcome, ds.code, "domain %s: %s" % (ds.domain.label, ds.detail))
            elif ds.outcome == "would-install":
                result.set("would-install", None, "through %s" % ds.host)
            else:
                result.set(status, ds.code, ds.detail)


def _step(ctx: Ctx, ds: Optional[DState], target: Target, step: str, outcome: str, code: Optional[str], detail: str,
          session: Optional[Outcome], before: Optional[Dict[str, Any]] = None,
          after: Optional[Dict[str, Any]] = None, **extra: Any) -> None:
    fields = {"step": step, "target": target.key, "host": target.host.fqdn, "account": target.account,
              "domain": ds.domain.id if ds else None, "label": ds.domain.label if ds else None, "outcome": outcome,
              "code": code, "detail": detail,
              "access": session.mode if session else None,
              "attempts": session.attempts if session else []}
    if before is not None:
        fields["before"] = before
    if after is not None:
        fields["after"] = after
    fields.update(extra)
    ctx.journal.write("step", **fields)


# --------------------------------------------------------------------------------------------------------------
# verify, sandbox, uninstall
# --------------------------------------------------------------------------------------------------------------
def _in_scope(ctx: Ctx) -> List[Target]:
    return [t for t in ctx.targets if ctx.results[t.key].status == "in-scope"]


def _op_verify(ctx: Ctx) -> None:
    targets = _in_scope(ctx)
    outcomes = _sessions(ctx, "verify", [Item(t.key, t, "verify", ("--no-network",), "plain") for t in targets])
    tag = (ctx.release or {}).get("tag")
    for target in targets:
        result = ctx.results[target.key]
        outcome = outcomes[target.key]
        result.access = outcome.mode
        if not outcome.ok:
            result.set(_failure_status(outcome), outcome.code, _failure_text(outcome))
            _step(ctx, None, target, "verify", result.status, outcome.code, result.detail, outcome)
            continue
        body = outcome.body()
        try:
            view = StatusView.parse((body.get("status") or {}).get("json"))
        except ValueError as exc:
            result.set("failed", "E_TOOL_BROKEN", "status: %s" % exc)
            _step(ctx, None, target, "verify", "failed", "E_TOOL_BROKEN", result.detail, outcome)
            continue
        result.version, result.release_id = view.version, view.release_id
        problems = _shell_problems(body) if view.installed else []
        if problems:
            result.set("failed", "E_RC_SYNTAX", "; ".join(problems))
        elif not view.installed:
            result.set("verified", "W_NOT_INSTALLED", "not installed")
        elif view.drift or (body.get("verify") or {}).get("rc") not in (0, None):
            result.set("verified", "W_DRIFT", "drift: %s" % (", ".join(view.drift_paths) or "integrity"))
        elif tag and view.version != tag:
            result.set("verified", "W_UPDATE_AVAILABLE" if (_vcmp(view.version, tag) or 0) < 0 else "W_VERSION",
                       "installed %s, release %s" % (view.version, tag))
        else:
            result.set("verified", None, "clean at %s" % view.version)
        _step(ctx, None, target, "verify", result.status, result.code, result.detail, outcome, after=view.state())


def _op_sandbox(ctx: Ctx, discovery: Dict[str, HostDiscovery]) -> None:
    """Throwaway-home install, verify, smoke logins with an empty-home baseline (contract 1.7), uninstall.

    The account script (``share/remote/sandbox.sh``, ``mu2edaq-bootstrap/sandbox/2``) times ``sandbox_samples``
    runs of every smoke command, with an empty home first (the baseline: system rc files only) and then in the
    installed home; :func:`_sandbox_measure` turns them into the step's measurement and the G2 budget verdict."""
    targets = _in_scope(ctx)
    samples = int(getattr(ctx.settings, "sandbox_samples", 5) or 5)
    budget = int(getattr(ctx.settings, "sandbox_login_budget_ms", 250) or 250)
    redactor = _head_redactor()
    items = []
    for target in targets:
        transport = _transport_for(ctx, target.host.fqdn, discovery)
        release = ctx.release or {}
        args = ["version=%s" % release["tag"], "commit=%s" % release["commit"], "url=%s" % release["url"],
                "transport=%s" % transport, "run=%s" % ctx.run.id, "samples=%d" % samples] + [
                    "trust=%s" % f for f in ctx.meta.get("trust") or []]
        items.append(Item(target.key, target, "sandbox", tuple(args), "bundle" if transport == "bundle" else "plain"))
    outcomes = _sessions(ctx, "sandbox", items)
    for target in targets:
        result = ctx.results[target.key]
        outcome = outcomes[target.key]
        result.access = outcome.mode
        if not outcome.ok:
            result.set(_failure_status(outcome), outcome.code, _failure_text(outcome))
            _step(ctx, None, target, "sandbox", result.status, outcome.code, result.detail, outcome)
            continue
        body = outcome.body()
        real = (body.get("real_home") or {}).get("unchanged")
        smoke, verdict = _sandbox_measure(body.get("smoke") or [], budget, redactor)
        measured = _sandbox_text(smoke, verdict)
        if real is False:
            result.set("failed", "E_SANDBOX_LEAK", "the real home changed during the sandbox run")
        elif outcome.frame is not None and outcome.frame.rc == 0:
            result.set("passed", "W_LOGIN_BUDGET" if verdict["ok"] is False else None, measured)
        else:
            rc = outcome.frame.rc if outcome.frame else None
            failed = _sandbox_failures(smoke) if rc == 7 else ""
            if failed:
                result.set("failed", "E_RC_SYNTAX", "sandbox smoke logins failed (exit 7): %s" % failed)
            else:
                result.set("failed", "E_RC_SYNTAX" if rc == 7 else "E_INSTALL_FAILED", "sandbox stage %s, exit %s" % (
                    body.get("stage"), "?" if rc is None else rc))
        _step(ctx, None, target, "sandbox", result.status, result.code, result.detail, outcome,
              sandbox={"stage": body.get("stage"), "smoke": smoke, "real_home_unchanged": real,
                       "transport": body.get("transport"), "samples": body.get("samples", samples),
                       "budget": verdict})


def _head_redactor() -> Any:
    """The redactor of the smoke output heads: the report's rules plus every run of 24+ token characters."""
    from .report.redact import Redactor  # deferred: deploy needs it only for the sandbox
    principals: List[str] = []
    try:
        path = REPO_ROOT / "runtime" / "generated" / "kerberos-principals.txt"
        principals = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        pass
    return Redactor(accounts=list(_accounts_table()), group_principals=principals, long_tokens=SANDBOX_TOKEN_CHARS)


def _rank(values: Sequence[int], percent: int) -> Optional[int]:
    """Nearest-rank percentile: the ceil(percent/100 x n)-th smallest of the n values (None for none)."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, -(-percent * len(ordered) // 100)) - 1]


def _ints(values: Any) -> List[int]:
    return [int(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)] \
        if isinstance(values, list) else []


def _head(redactor: Any, value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return redactor.text(value.encode("utf-8", "replace")[:SANDBOX_HEAD_BYTES].decode("utf-8", "replace"))


def _sandbox_measure(smoke: Sequence[Any], budget_ms: int,
                     redactor: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Per smoke command: the samples, their median and p95 (nearest rank), the baseline's, and ``added_ms_p95`` =
    p95(installed) - median(baseline); the G2 verdict over the interactive commands (``bash -l -i``, ``tcsh -l``):
    ``added_ms_p95 < budget_ms``. Accepts the sandbox/1 shape too (one ``ms`` per command, no baseline)."""
    entries: List[Dict[str, Any]] = []
    verdict: Dict[str, Any] = {"limit_ms": budget_ms, "ok": True, "over": [], "unknown": []}
    for raw in smoke:
        if not isinstance(raw, dict) or not isinstance(raw.get("cmd"), str):
            continue
        cmd = raw["cmd"]
        interactive = bool(raw.get("interactive", cmd in SANDBOX_INTERACTIVE))
        entry: Dict[str, Any] = {"cmd": cmd, "interactive": interactive}
        if raw.get("available") is False:
            entry["available"] = False
            entries.append(entry)
            continue
        samples = _ints(raw.get("samples_ms")) or _ints([raw.get("ms")])
        entry.update(available=True, rc=raw.get("rc"), samples=len(samples), samples_ms=samples,
                     median_ms=_rank(samples, 50), p95_ms=_rank(samples, 95), stdout_bytes=raw.get("stdout_bytes"),
                     stderr_bytes=raw.get("stderr_bytes"), stdout_head=_head(redactor, raw.get("stdout_head")),
                     stderr_head=_head(redactor, raw.get("stderr_head")))
        base = raw.get("baseline") if isinstance(raw.get("baseline"), dict) else None
        base_samples = _ints(base.get("samples_ms")) if base else []
        entry["baseline_median_ms"] = _rank(base_samples, 50)
        entry["baseline_p95_ms"] = _rank(base_samples, 95)
        entry["baseline"] = None if base is None else {
            "rc": base.get("rc"), "samples": len(base_samples), "samples_ms": base_samples,
            "stdout_bytes": base.get("stdout_bytes"), "stderr_bytes": base.get("stderr_bytes"),
            "stdout_head": _head(redactor, base.get("stdout_head")),
            "stderr_head": _head(redactor, base.get("stderr_head"))}
        added = None
        if entry["p95_ms"] is not None and entry["baseline_median_ms"] is not None:
            added = entry["p95_ms"] - entry["baseline_median_ms"]
        entry["added_ms_p95"] = added
        entry["over_budget"] = None
        if interactive:
            if added is None:
                verdict["unknown"].append(cmd)
            else:
                entry["over_budget"] = added >= budget_ms
                if entry["over_budget"]:
                    verdict["over"].append(cmd)
        entries.append(entry)
    if verdict["over"]:
        verdict["ok"] = False
    elif verdict["unknown"]:
        verdict["ok"] = None
    return entries, verdict


def _sandbox_text(smoke: Sequence[Dict[str, Any]], verdict: Dict[str, Any]) -> str:
    """The step detail: the G2 verdict first, then per command ``p95 (+added)`` or ``not installed``."""
    parts = []
    for entry in smoke:
        if entry.get("available") is False:
            parts.append("%s: not installed" % entry["cmd"])
            continue
        added = entry.get("added_ms_p95")
        parts.append("%s p95 %sms (%s)" % (entry["cmd"], _ms(entry.get("p95_ms")),
                                         "added unknown" if added is None else "%+dms" % added))
    limit = verdict.get("limit_ms")
    if verdict.get("ok") is False:
        head = "over the G2 login budget (%sms): %s" % (limit, ", ".join(verdict.get("over") or []))
    elif verdict.get("ok") is None:
        head = "G2 login budget (%sms) not judged, no baseline: %s" % (limit, ", ".join(verdict.get("unknown") or []))
    else:
        head = "G2 login budget %sms ok" % limit
    return "; ".join([head] + parts)


def _sandbox_failures(smoke: Sequence[Dict[str, Any]]) -> str:
    """Why the smoke stage failed: commands with a non-zero exit, non-interactive shells with output."""
    found = []
    for entry in smoke:
        if entry.get("available") is False:
            continue
        if entry.get("rc") not in (0, None):
            found.append("%s exit %s" % (entry["cmd"], entry["rc"]))
        elif not entry.get("interactive") and ((entry.get("stdout_bytes") or 0) + (entry.get("stderr_bytes") or 0)):
            found.append("%s printed %s+%s bytes (non-interactive)" % (entry["cmd"], entry.get("stdout_bytes") or 0,
                                                                       entry.get("stderr_bytes") or 0))
    return "; ".join(found)


def _ms(value: Any) -> str:
    return "?" if value is None else str(value)


def _op_uninstall(ctx: Ctx) -> None:
    """Per home domain: pre-state, then mu2edaq-dotfiles uninstall [--restore latest|UTC] on the primary.

    ``--restore latest`` is passed through: what "latest" restores is the tool's definition (INTERFACES 8), and
    it is not one backup set (A4: the legacy files over all backups, newest copy of each path; the newest set may
    hold drifted managed files from an ``--on-drift backup`` install instead). The exact sets restored are in the
    session's recorded output. A home whose status shows no backup at all is uninstalled without a restore. A
    named backup blocks the domain when the status proves it absent (no backups, or a complete list without it);
    otherwise the tool checks it, before it changes anything."""
    restore = ctx.opts.get("restore")
    states = [DState(d) for d in sorted(ctx.domains, key=lambda d: d.id)]
    items = [Item(ds.domain.id, Target(ctx.hosts[ds.host], ds.domain.account), "status", ("--no-network",), "plain")
             for ds in states if ds.host]
    outcomes = _sessions(ctx, "pre-state", items)
    todo = []
    for ds in states:
        outcome = outcomes.get(ds.domain.id)
        if outcome is None:
            continue
        target = Target(ctx.hosts[ds.host], ds.domain.account)
        if not outcome.ok:
            ds.outcome, ds.code, ds.detail = _failure_status(outcome), outcome.code, _failure_text(outcome)
            _step(ctx, ds, target, "pre-state", ds.outcome, ds.code, ds.detail, outcome)
            continue
        try:
            ds.pre = StatusView.parse(outcome.frame.body if outcome.frame else None)
        except ValueError as exc:
            ds.outcome, ds.code, ds.detail = "failed", "E_TOOL_BROKEN", str(exc)
            _step(ctx, ds, target, "pre-state", ds.outcome, ds.code, ds.detail, outcome)
            continue
        ds.access = outcome.mode
        chosen = None
        if restore == "latest":
            chosen = None if ds.pre.backup_count == 0 else "latest"
        elif restore:
            absent = ds.pre.backup_count == 0 or (ds.pre.backups_listed and restore not in ds.pre.backups)
            chosen = None if absent else restore
        ds.install["restore"] = chosen
        if restore and restore != "latest" and chosen is None:
            ds.outcome, ds.code, ds.detail = "blocked", "E_PRECONDITION", "no backup %s in this home" % restore
        elif not ds.pre.installed and chosen is None:
            ds.outcome, ds.detail = "current", "not installed"
            ds.post = ds.pre
        elif ctx.opts.get("dry_run"):
            ds.outcome, ds.detail = "would-install", "would uninstall%s" % (" and restore %s" % chosen if chosen else "")
        else:
            ds.outcome = "uninstall"
            todo.append(ds)
        _step(ctx, ds, target, "pre-state", ds.outcome, ds.code, ds.detail, outcome, before=ds.pre.state(),
              restore=chosen)
    items = []
    for ds in todo:
        args = ("run=%s" % ctx.run.id,) + (("restore=%s" % ds.install["restore"],) if ds.install.get("restore") else ())
        items.append(Item(ds.domain.id, Target(ctx.hosts[ds.host], ds.domain.account), "uninstall", args, "plain",
                          ds.domain.id, modes=(ds.access,) if ds.access else None))
    outcomes = _sessions(ctx, "uninstall", items)
    for ds in todo:
        outcome = outcomes[ds.domain.id]
        target = Target(ctx.hosts[ds.host], ds.domain.account)
        body = outcome.body()
        try:
            ds.post = StatusView.parse((body.get("post_status") or {}).get("json"))
        except ValueError:
            ds.post = None
        chosen = ds.install.get("restore")
        if outcome.ok and outcome.frame is not None and outcome.frame.rc == 0 and ds.post is not None \
                and not ds.post.installed:
            ds.outcome, ds.detail = "uninstalled", "uninstalled%s" % (" (restored %s)" % chosen if chosen else "")
        elif not outcome.ok:
            ds.outcome, ds.code, ds.detail = _failure_status(outcome), _failure_code(outcome, True), _failure_text(outcome)
        else:
            ds.outcome, ds.code = "failed", "E_INSTALL_FAILED"
            ds.detail = "uninstall exit %s" % (outcome.frame.rc if outcome.frame else "?")
            said = outcome.frame.stderr.strip().splitlines() if outcome.frame and outcome.frame.stderr else []
            if said:
                ds.detail += ": %s" % said[-1][:200]
        _step(ctx, ds, target, "uninstall", ds.outcome, ds.code, ds.detail, outcome,
              before=ds.pre.state() if ds.pre else None, after=ds.post.state() if ds.post else None, restore=chosen)
    _apply_domain_outcomes(ctx, states)


# --------------------------------------------------------------------------------------------------------------
# disable / enable (DESIGN C.1 "Rollback and emergencies")
# --------------------------------------------------------------------------------------------------------------
def _op_switch(ctx: Ctx) -> None:
    """One root session per host for every selected account (runuser reads no rc file); where the host class
    has no root path, or root is refused, one login session per account whose remote command carries the stubs'
    out-of-band switch. No discovery and no release: an emergency must not depend on GitHub."""
    action = ctx.command
    args = ["run=%s" % ctx.run.id, "who=%s" % ctx.meta.get("operator", "unknown")]
    if ctx.opts.get("host_switch"):
        args.append("per_host=1")
    if ctx.opts.get("dry_run"):
        for target in ctx.targets:
            ctx.results[target.key].set("would-%s" % action, None, "dry run")
        return
    by_host: Dict[str, List[Target]] = {}
    for target in ctx.targets:
        by_host.setdefault(target.host.fqdn, []).append(target)
    login_items: List[Item] = []
    root_specs, root_hosts = [], []
    for fqdn in sorted(by_host):
        host = ctx.hosts[fqdn]
        order = (ctx.local,) if ctx.local else access.access_order(host, ctx.settings)
        accounts = tuple(t.account for t in by_host[fqdn])
        if "root" in order:
            timeout = ctx.timeout("verify")
            root_specs.append(SessionSpec(key="%s:root:%s" % (action, fqdn), kind=action, host=host, mode="root",
                                          login="root", accounts=accounts, args=tuple(args), tree=None,
                                          timeout=timeout * max(1, len(accounts)), account_timeout=max(10, int(timeout)),
                                          local=bool(ctx.local), meta={"step": action}))
            root_hosts.append((fqdn, "login" in order))
        elif "login" in order:
            login_items += [Item(t.key, t, action, tuple(args), None, None, ("login",), OOB_REMOTE_COMMAND)
                            for t in by_host[fqdn]]
        else:
            for target in by_host[fqdn]:
                ctx.results[target.key].set("blocked", "E_UNREACHABLE", "no access path; use the out-of-band switch: "
                                            + OOB_LOGIN_HINT % (target.account, fqdn))
    sessions = ctx.runner.run_round(action, root_specs)
    for (fqdn, login_ok), session in zip(root_hosts, sessions):
        for target in by_host[fqdn]:
            result = ctx.results[target.key]
            frame = session.frame(target.account)
            unusable = session.reach == "auth_denied" or (session.reach == "ok" and frame is not None and
                                                          frame.rc in (RC_NO_RUNUSER, RC_NOT_ROOT))
            if unusable and login_ok:
                login_items.append(Item(target.key, target, action, tuple(args), None, None, ("login",),
                                        OOB_REMOTE_COMMAND))
                continue
            outcome = Outcome(session, frame, "root", [{"mode": "root", "reach": session.reach, "rc": session.rc,
                                                       "frame_rc": frame.rc if frame else None}],
                              None if session.reach == "ok" else session.reach,
                              None if session.reach == "ok" else ("E_AUTH_DENIED" if session.reach == "auth_denied"
                                                                  else "E_UNREACHABLE"))
            _switch_result(ctx, target, outcome, action)
    outcomes = _sessions(ctx, action + "-login", login_items)
    for item in login_items:
        _switch_result(ctx, item.target, outcomes[item.ident], action, oob=True)


def _switch_result(ctx: Ctx, target: Target, outcome: Outcome, action: str, oob: bool = False) -> None:
    result = ctx.results[target.key]
    result.access = ("login+oob" if oob else outcome.mode) if outcome.mode else None
    frame = outcome.frame
    if frame is not None and frame.rc == RC_ABSENT:
        result.set("absent", "I_ACCOUNT_ABSENT", "account absent")
    elif outcome.ok and frame is not None and frame.rc == 0:
        body = outcome.body()
        result.set("%sd" % action if action.endswith("e") else action, None, "%s %s" % (
            body.get("file"), "present" if body.get("present") else "absent"))
    elif frame is not None and frame.complete:
        result.set("failed", "E_SWITCH_FAILED", "%s exit %s: %s" % (action, frame.rc, frame.stderr.strip()[:200]))
    else:
        hint = ""
        if oob and outcome.code == "E_AUTH_DENIED":
            hint = "; the login was refused (absent account or no access): on MC-2 use mu2e-mgr-01's root path"
        result.set("blocked", outcome.code or "E_UNREACHABLE", _failure_text(outcome) + hint)
    _step(ctx, None, target, action, result.status, result.code, result.detail, outcome)


# --------------------------------------------------------------------------------------------------------------
# rollback (DESIGN C.1 "Rollback and emergencies")
# --------------------------------------------------------------------------------------------------------------
def _op_rollback(ctx: Ctx) -> None:
    plan = (ctx.meta.get("selection") or {}).get("rollback") or []
    releases = ctx.meta.get("rollback_releases") or {}
    items = []
    for entry in plan:
        key = entry["target"]
        result = ctx.results.get(key)
        if result is None:
            continue
        target = result.target
        result.domain = entry.get("domain")
        if entry["action"] == "manual":
            result.set("blocked", "E_ROLLBACK_MANUAL", "the previous install %s is not a release tag: use "
                       "mu2edaq-dotfiles rollback --to %s on the host" % (entry["before"].get("version"),
                                                                           entry["before"].get("release_id")))
            continue
        if ctx.opts.get("dry_run"):
            result.set("would-rollback", None, entry["action"])
            continue
        preferred = (entry["access"],) + tuple(m for m in access.access_order(target.host, ctx.settings)
                                                if m != entry["access"]) if entry.get("access") else None
        if entry["action"] == "install":
            tag = entry["before"]["version"]
            rel = releases.get(tag) or {}
            # An explicit --transport wins; else the transport this target's install used (a bundle-only
            # host cannot fetch from the repository); else git.
            transport = getattr(ctx.settings, "transport", "auto")
            if transport not in ("git", "bundle"):
                transport = entry.get("transport") if entry.get("transport") in ("git", "bundle") else "git"
            args = _install_args(ctx, transport, target.host, version=tag, commit=rel.get("commit"),
                                 allow_downgrade=True, on_drift="backup")
            items.append(Item(key, target, "install", args, "bundle" if transport == "bundle" else "plain",
                              entry.get("domain"), modes=preferred))
        else:
            args = ("run=%s" % ctx.run.id,) + (("restore=%s" % entry["restore"],) if entry.get("restore") else ())
            items.append(Item(key, target, "uninstall", args, "plain", entry.get("domain"), modes=preferred))
    outcomes = _sessions(ctx, "rollback", items)
    by_key = {entry["target"]: entry for entry in plan}
    for item in items:
        entry = by_key[item.ident]
        result = ctx.results[item.ident]
        outcome = outcomes[item.ident]
        result.access = outcome.mode
        body = outcome.body()
        post = None
        try:
            post = StatusView.parse((body.get("post_status") or {}).get("json"))
        except ValueError:
            pass
        if not outcome.ok:
            result.set(_failure_status(outcome), _failure_code(outcome, True), _failure_text(outcome))
        elif entry["action"] == "install":
            want = entry["before"].get("version")
            if body.get("result") == "installed" and post is not None and post.version == want:
                result.set("rolled-back", None, "back at %s" % want)
            else:
                result.set("failed", body.get("code") or "E_INSTALL_FAILED", body.get("error") or
                           "status after the rollback shows %s, not %s" % (post.version if post else None, want))
        else:
            if outcome.frame is not None and outcome.frame.rc == 0 and post is not None and not post.installed:
                result.set("rolled-back", None, "uninstalled%s" % (" and restored %s" % entry["restore"]
                                                                  if entry.get("restore") else ""))
            else:
                result.set("failed", "E_INSTALL_FAILED", "uninstall exit %s" % (
                    outcome.frame.rc if outcome.frame else "?"))
        if post is not None:
            result.version, result.release_id = post.version, post.release_id
        _step(ctx, None, result.target, "rollback", result.status, result.code, result.detail, outcome,
              action=entry["action"], source_seq=entry.get("seq"), restore=entry.get("restore"),
              before=entry.get("after"), after=post.state() if post else None)


# --------------------------------------------------------------------------------------------------------------
# finish, canary, show-run
# --------------------------------------------------------------------------------------------------------------
OK_STATUSES = ("current", "installed", "verified", "passed", "uninstalled", "rolled-back", "disabled", "enabled",
               "would-install", "would-rollback", "would-disable", "would-enable", "in-scope", "absent")


def _exit_code(ctx: Ctx) -> int:
    statuses = [r for r in ctx.results.values()]
    if any(r.status in ("failed", "pending", "install") for r in statuses):
        return EXIT["failed"]
    if any(r.status in ("blocked", "skipped") for r in statuses):
        return EXIT["partial"]
    if any((r.code or "").startswith(("W_", "E_")) for r in statuses if r.status != "absent"):
        return EXIT["partial"]
    return EXIT["ok"]


def _finish(ctx: Ctx) -> int:
    if ctx.command != "plan":
        for result in ctx.results.values():
            if result.status in ("in-scope", "pending"):
                result.set("failed", "E_NOT_PROCESSED", "the run ended before this target was handled")
    code = _exit_code(ctx)
    counts = _counts(ctx)
    result = {
        "schema": "mu2edaq-bootstrap/deploy-result/1", "run": ctx.run.id, "command": ctx.command,
        "dry_run": bool(ctx.opts.get("dry_run")), "release": ctx.release, "exit_code": code,
        "summary": {"targets": len(ctx.targets), "domains": len(ctx.domains), "by_status": counts},
        "targets": [ctx.results[t.key].to_json() for t in ctx.targets],
        "domains": [d.to_json() for d in sorted(ctx.domains, key=lambda d: d.id)],
        "run_dir": str(ctx.run.path),
    }
    throttled = getattr(ctx.runner, "throttled_sessions", 0)
    gave_up = getattr(ctx.runner, "throttled_final", 0)
    if throttled:
        result["summary"]["throttled_sessions"] = throttled
    ctx.run.write("result.json", result)
    ctx.journal.write("end", exit_code=code, counts=counts, throttled=throttled)
    _print_summary(ctx, code, counts)
    if throttled and not ctx.replaying():
        ctx.out.warn("%d session(s) met a host's new-connection rate limit (throttled; see the journal); %d gave up "
                     "after their retries (E_UNREACHABLE). Fewer sessions per host: --access root where the class "
                     "has a root path; slower pacing: --connect-rate-per-host / --connect-rate-window-s."
                     % (throttled, gave_up))
    ctx.out.emit(result)
    return code


def _print_summary(ctx: Ctx, code: int, counts: Dict[str, int]) -> None:
    ctx.out.say("")
    ctx.out.say("Run %s (%s): %s; exit %d" % (ctx.run.id, ctx.command,
                                               ", ".join("%d %s" % (n, s) for s, n in counts.items()) or "no targets",
                                               code))
    rows = [("TARGET", "STATUS", "ACCESS", "VERSION", "CODE", "DETAIL")]
    for target in ctx.targets:
        result = ctx.results[target.key]
        if result.status == "absent":
            continue
        rows.append(("%s@%s" % (target.account, target.host.short), result.status, result.access or "-",
                     result.version or "-", result.code or "-", result.detail[:100]))
    if len(rows) > 1:
        ctx.out.say(_table(rows))
    ctx.out.say("Journal: %s" % ctx.run.journal_path)


def _canary_pause(ctx: Ctx, code: int) -> int:
    existing = read_json_safe(ctx.run.file("canary.json"))
    if existing and existing.get("state") != "paused":
        ctx.out.say("Canary %s: already decided (%s)" % (ctx.run.id, existing.get("state")))
        return code
    state = {"run": ctx.run.id, "state": "paused", "install_exit": code, "paused_at": iso_now(),
             "targets": [ctx.results[t.key].to_json() for t in ctx.targets], "decision": None}
    ctx.run.write("canary.json", state)
    ctx.out.say("")
    ctx.out.say("Canary checklist (DESIGN C.6):")
    for number, line in enumerate(CHECKLIST, 1):
        ctx.out.say("  %2d. %s" % (number, line))
    ctx.out.say("Then: mu2edaq-dotfiles-deploy canary --resume %s --decision go|no-go|rollback" % ctx.run.id)
    interactive = sys.stdin.isatty() and not ctx.out.json_mode and not ctx.opts.get("print") and not ctx.replaying()
    if code == EXIT["failed"] or not interactive:
        return EXIT["failed"] if code == EXIT["failed"] else EXIT["pending"]
    sys.stderr.write("Decision [go/no-go/rollback, empty: pause]: ")
    sys.stderr.flush()
    decision = sys.stdin.readline().strip().lower()
    if decision not in ("go", "no-go", "rollback"):
        return EXIT["pending"]
    return _decide_canary(ctx.run, decision, ctx.out)


def cmd_canary_decision(ns: argparse.Namespace, out: Output) -> int:
    if not ns.resume:
        raise UsageError("--decision needs --resume ID")
    settings = _settings(ns, out)
    runs_dir = Path(os.path.abspath(os.path.expanduser(settings.runs_dir or str(REPO_ROOT / "runs"))))
    try:
        run = RunDir.open(ns.resume, runs_dir)
    except RunError as exc:
        raise UsageError(str(exc)) from None
    return _decide_canary(run, ns.decision, out, ns=ns)


def _decide_canary(run: RunDir, decision: str, out: Output, ns: Optional[argparse.Namespace] = None) -> int:
    if not run.has("canary.json"):
        raise UsageError("run %s is not a paused canary" % run.id)
    state = run.read("canary.json")
    if state.get("state") != "paused":
        raise UsageError("canary %s is not paused (state %s)" % (run.id, state.get("state")))
    state.update(state=decision, decision=decision, decided_at=iso_now(), decided_by=_operator())
    run.write("canary.json", state)
    run.journal().write("decision", decision=decision, operator=_operator())
    out.say("Canary %s: %s" % (run.id, decision))
    if decision == "go":
        return EXIT["ok"]
    if decision == "no-go":
        return EXIT["aborted"]
    args = ["rollback", "--run", run.path.as_posix(), "--yes"]
    if ns is not None and getattr(ns, "json", False):
        args.append("--json")
    return main(args)


def cmd_show_run(ns: argparse.Namespace, out: Output) -> int:
    settings = _settings(ns, out)
    runs_dir = Path(os.path.abspath(os.path.expanduser(settings.runs_dir or str(REPO_ROOT / "runs"))))
    try:
        run = RunDir.open(ns.run_ref, runs_dir)
    except RunError as exc:
        raise UsageError(str(exc)) from None
    meta = run.read("meta.json")
    records = run.records()
    result = read_json_safe(run.file("result.json"))
    events: Dict[str, int] = {}
    for record in records:
        events[record.get("event", "?")] = events.get(record.get("event", "?"), 0) + 1
    rounds = [path.name for path in run.round_dirs()]
    pending = None
    if (meta.get("options") or {}).get("print") and rounds:
        last = run.path / "rounds" / rounds[-1]
        if not (last / "out" / ".complete").exists() and result is None:
            pending = rounds[-1]
    sandbox = _sandbox_records(records)
    info = {"schema": "mu2edaq-bootstrap/show-run/1", "run": run.id, "path": str(run.path),
            "command": meta.get("command"), "created": meta.get("created"), "operator": meta.get("operator"),
            "release": meta.get("release"), "options": meta.get("options"), "events": events, "rounds": rounds,
            "pending_round": pending, "result": result,
            "canary": read_json_safe(run.file("canary.json"))}
    if sandbox:
        info["sandbox"] = sandbox
    if out.json_mode:
        out.emit(info)
        return EXIT["ok"]
    release = meta.get("release") or {}
    out.say("Run %s: %s by %s at %s, release %s" % (run.id, meta.get("command"), meta.get("operator"),
                                                     meta.get("created"), release.get("tag", "-")))
    out.say("Rounds: %d; journal events: %s" % (len(rounds), ", ".join("%s=%d" % kv for kv in sorted(events.items()))))
    if pending:
        out.say("Waiting for round %s: ! bash %s, then ingest %s" % (pending, run.file("commands.sh"), run.path))
    if result:
        out.say("Exit %s: %s" % (result.get("exit_code"), ", ".join(
            "%d %s" % (n, s) for s, n in sorted(((result.get("summary") or {}).get("by_status") or {}).items()))))
        rows = [("TARGET", "STATUS", "ACCESS", "VERSION", "CODE", "DETAIL")]
        for target in result.get("targets") or []:
            rows.append((target["target"], target["status"], target.get("access") or "-",
                         target.get("version") or "-", target.get("code") or "-", (target.get("detail") or "")[:90]))
        out.say(_table(rows))
    else:
        out.say("No result yet.")
    if sandbox:
        _print_sandbox(out, sandbox)
    canary = info["canary"]
    if canary:
        out.say("Canary: %s" % canary.get("state"))
    return EXIT["ok"]


def _sandbox_records(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The last ``sandbox`` step record of every target that has a measurement: ``{target, outcome, code,
    sandbox}``."""
    found: Dict[str, Dict[str, Any]] = {}
    for record in records:
        if record.get("event") == "step" and record.get("step") == "sandbox" and isinstance(record.get("sandbox"),
                                                                                              dict):
            found[record.get("target") or "?"] = {"target": record.get("target"), "outcome": record.get("outcome"),
                                                  "code": record.get("code"), "sandbox": record["sandbox"]}
    return [found[key] for key in sorted(found)]


def _print_sandbox(out: Output, records: Sequence[Dict[str, Any]]) -> None:
    """show-run: the smoke measurement per target (contract 1.7) and the interactive commands' stderr heads."""
    for record in records:
        box = record["sandbox"]
        smoke = [s for s in box.get("smoke") or [] if isinstance(s, dict)]
        verdict = box.get("budget") if isinstance(box.get("budget"), dict) else None
        if verdict is None:  # a run before contract 1.7: one sample per command, no baseline
            smoke, verdict = _sandbox_measure(smoke, 0, _PlainText())
            verdict = {"limit_ms": None, "ok": None, "over": [], "unknown": []}
        state = {True: "ok", False: "OVER", None: "not judged"}[verdict.get("ok")]
        out.say("")
        out.say("Sandbox %s: %s%s; G2 login budget %s ms: %s; %s sample(s) per command (ms, nearest rank; "
                "added = p95 - baseline median)" % (
                    record["target"], record.get("outcome"), " " + record["code"] if record.get("code") else "",
                    _ms(verdict.get("limit_ms")), state, _ms(box.get("samples"))))
        rows = [("COMMAND", "N", "MEDIAN", "P95", "BASE-MED", "BASE-P95", "ADDED", "RC", "OUT/ERR B", "BASE OUT/ERR B")]
        absent = [entry["cmd"] for entry in smoke if entry.get("available") is False]
        for entry in smoke:
            if entry.get("available") is False:
                continue
            base = entry.get("baseline") or {}
            added = entry.get("added_ms_p95")
            rows.append((entry["cmd"], _ms(entry.get("samples")), _ms(entry.get("median_ms")), _ms(entry.get("p95_ms")),
                         _ms(entry.get("baseline_median_ms")), _ms(entry.get("baseline_p95_ms")),
                         "?" if added is None else "%+d%s" % (added, " OVER" if entry.get("over_budget") else ""),
                         _ms(entry.get("rc")), "%s/%s" % (_ms(entry.get("stdout_bytes")), _ms(entry.get("stderr_bytes"))),
                         "%s/%s" % (_ms(base.get("stdout_bytes")), _ms(base.get("stderr_bytes"))) if base else "-"))
        out.say("  " + _table(rows).replace("\n", "\n  "))
        for cmd in absent:
            out.say("  %s: not installed" % cmd)
        for entry in smoke:
            if not entry.get("interactive") or entry.get("available") is False:
                continue
            base = entry.get("baseline") or {}
            for label, text in (("installed", entry.get("stderr_head")), ("baseline", base.get("stderr_head"))):
                if text is None:
                    continue
                out.say("  %s stderr, %s (first %d bytes, redacted):%s" % (entry["cmd"], label, SANDBOX_HEAD_BYTES,
                                                                         "" if text else " (empty)"))
                for line in text.rstrip("\n").split("\n") if text else []:
                    out.say("    | %s" % _visible(line))


def _visible(text: str) -> str:
    """Control characters (escape sequences, carriage returns) as ``\\xNN``, so a head cannot drive the terminal."""
    return "".join(c if (c >= " " and c != "\x7f") or c == "\t" else "\\x%02x" % ord(c) for c in text)


class _PlainText(object):
    """A redactor that changes nothing (show-run of records that were redacted when they were written)."""

    @staticmethod
    def text(value: str) -> str:
        return value


if __name__ == "__main__":
    sys.exit(main())
