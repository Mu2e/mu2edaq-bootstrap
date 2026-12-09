"""Fleet inventory: the mu2edaq-cluster-tools ``mu2e_daq.yaml``, merged by host, with overrides and host classes.

The cluster-tools inventory is written for ``ssh-selector``: one entry per *menu item*, so a host can appear
several times (``mu2e-mgr-01`` is listed seven times: six VNC displays and the build node). This module turns it
into one :class:`Host` per distinct hostname (docs/DESIGN.md C.0):

- **Merge.** Entries are keyed by the lower-cased hostname. ``groups`` is the union of the entries' groups in
  first-seen order. The first entry decides ``proxy_jump`` and ``port``; a later entry that disagrees is recorded
  in ``Inventory.warnings`` (it never silently wins).
- **Jump host.** An entry's ``proxy_jump`` key, when present, beats its group's (``proxy_jump: null`` means a
  direct connection, as for ``mu2e-dl-01``). A host never jumps through itself.
- **Users are ignored.** The inventory's ``users`` lists (including the special ``default``) and ``proxy_user``
  are menu hints for ssh-selector. Target accounts come from ``config/accounts.yaml`` and the jump account from
  ``jump_users`` in ``config/fleet.yaml`` (``load_inventory(..., jump_users=settings.jump_users)``).
- **Overrides** (``config/inventory-overrides.yaml``, applied in the order given):
  ``add_hosts`` entries are parsed like inventory entries and merged on top (groups are unioned; an explicit
  ``proxy_jump`` or ``port`` in an override replaces the inventory's); ``exclude_hosts`` is a list of shell globs
  matched against the FQDN and the short name, applied after every file's additions; ``host_hints`` is passed
  through unchanged in ``Inventory.hints`` (keyed by FQDN when the key names a known host).
- **Host class** (``config/host-classes.yaml``): shell globs matched against the *short* name, first match wins,
  otherwise ``default_class``.

:func:`find_inventory` implements the search order: ``--inventory``, ``$MU2EDAQ_DOTFILES_INVENTORY``,
``<repo>/../mu2edaq-cluster-tools/config/mu2e_daq.yaml``, ``~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import yaml

__all__ = [
    "ENV_INVENTORY",
    "Host",
    "HostClassRules",
    "Inventory",
    "InventoryError",
    "find_inventory",
    "load_host_classes",
    "load_inventory",
    "normalize_hostname",
]

#: Environment variable naming the inventory file (second in the search order).
ENV_INVENTORY = "MU2EDAQ_DOTFILES_INVENTORY"
_SIBLING = Path("mu2edaq-cluster-tools") / "config" / "mu2e_daq.yaml"
_USER_COPY = Path(".local") / "share" / "mu2edaq-cluster-tools" / "config" / "mu2e_daq.yaml"

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_HOST_RE = re.compile(r"%s(?:\.%s)*" % (_LABEL, _LABEL))
_ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_ENTRY_KEYS = frozenset({"hostname", "nickname", "group", "port", "users", "proxy_jump", "proxy_user"})
_OVERRIDE_KEYS = frozenset({"add_hosts", "exclude_hosts", "host_hints"})


class InventoryError(ValueError):
    """The inventory, an override file or the host-class rules are malformed."""


@dataclass(frozen=True)
class Host:
    """One distinct host of the fleet.

    :ivar fqdn: lower-cased hostname as listed in the inventory (normally fully qualified).
    :ivar short: the first label of ``fqdn``.
    :ivar groups: inventory groups of every merged entry, first-seen order.
    :ivar host_class: class from ``config/host-classes.yaml`` (``mgr``, ``mc2``, ``mc1-worker``, ...).
    :ivar jump: ProxyJump host, or ``None`` for a direct connection.
    :ivar jump_user: account for the jump hop from ``jump_users`` (fleet.yaml), or ``None``.
    :ivar port: ssh port when the inventory names one, else ``None`` (22).
    """

    fqdn: str
    short: str
    groups: Tuple[str, ...]
    host_class: str
    jump: Optional[str]
    jump_user: Optional[str]
    port: Optional[int] = None


@dataclass
class Inventory:
    """The merged fleet.

    :ivar hosts: FQDN -> :class:`Host`, in order of first appearance (inventory, then overrides).
    :ivar source: the inventory file (``os.devnull`` when none was used).
    :ivar sha256: hex SHA-256 of the inventory file's bytes.
    :ivar overrides: override files applied, in order.
    :ivar warnings: non-fatal findings (disagreeing duplicate entries, unknown keys, excludes that matched nothing).
    :ivar hints: ``host_hints`` from the override files, passed through for the deploy tool.
    """

    hosts: Dict[str, Host]
    source: Path
    sha256: str
    overrides: Tuple[Path, ...] = ()
    warnings: List[str] = field(default_factory=list)
    hints: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def get(self, name: str) -> Optional[Host]:
        """Look a host up by FQDN or by short name (case-insensitive); ``None`` when absent or ambiguous."""
        key = name.strip().lower().rstrip(".")
        if key in self.hosts:
            return self.hosts[key]
        matches = [host for host in self.hosts.values() if host.short == key]
        return matches[0] if len(matches) == 1 else None

    @property
    def jumps(self) -> Tuple[str, ...]:
        """Sorted distinct jump hosts used by any host."""
        return tuple(sorted({host.jump for host in self.hosts.values() if host.jump}))


@dataclass(frozen=True)
class HostClassRules:
    """Ordered host-class rules: ``(class, patterns)`` pairs, first match wins, else ``default``.

    ``ssh_classes`` is the ``ssh_class`` map (host class -> ssh class) and ``rule_ssh`` the optional ``ssh_class`` of
    each rule, which overrides the map for the hosts that rule matches (the ssh class follows the home domain:
    ``mu2egateway*`` is class ``gateway`` with ssh class ``mc2``; INTERFACES 13, 17.1).
    """

    rules: Tuple[Tuple[str, Tuple[str, ...]], ...]
    default: str
    ssh_classes: Tuple[Tuple[str, str], ...] = ()
    rule_ssh: Tuple[Optional[str], ...] = ()

    def classify(self, short: str) -> str:
        """Return the class of a short hostname."""
        name = short.lower()
        for cls, patterns in self.rules:
            for pattern in patterns:
                if fnmatch.fnmatchcase(name, pattern.lower()):
                    return cls
        return self.default

    def ssh_class_of(self, short: str, host_class: Optional[str] = None) -> Optional[str]:
        """The ssh class a host's install takes, as the installer's ``df_host_class`` resolves it: the first rule
        of ``host_class`` (default: the class of ``short``) whose pattern matches ``short`` gives it (its own
        ``ssh_class``, else the map's), otherwise the map's entry for the class; ``None`` when the class has none."""
        name = short.lower()
        cls = host_class or self.classify(short)
        for index, (rule_class, patterns) in enumerate(self.rules):
            if rule_class != cls:
                continue
            if any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in patterns):
                own = self.rule_ssh[index] if index < len(self.rule_ssh) else None
                if own:
                    return own
                break
        return dict(self.ssh_classes).get(cls)

    @property
    def classes(self) -> Tuple[str, ...]:
        """Every class name, in rule order, then the default if not already listed."""
        names: List[str] = []
        for cls, _patterns in self.rules:
            if cls not in names:
                names.append(cls)
        if self.default not in names:
            names.append(self.default)
        return tuple(names)


# --------------------------------------------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------------------------------------------
def normalize_hostname(name: Any, where: str = "hostname") -> str:
    """Lower-case and validate a hostname (RFC 1123 labels); a trailing dot is dropped.

    :raises InventoryError: for anything that is not a plain hostname (no users, ports, spaces or options).
    """
    if not isinstance(name, str):
        raise InventoryError("%s: expected a hostname string, got %r" % (where, name))
    host = name.strip().lower().rstrip(".")
    if not host or len(host) > 253 or not _HOST_RE.fullmatch(host):
        raise InventoryError("%s: invalid hostname %r" % (where, name))
    return host


def load_host_classes(path: Path) -> HostClassRules:
    """Read ``config/host-classes.yaml`` (``classes: [{class, patterns[, ssh_class]}]``, ``default_class``,
    ``ssh_class``)."""
    doc = _read_mapping(Path(path))
    rules: List[Tuple[str, Tuple[str, ...]]] = []
    rule_ssh: List[Optional[str]] = []
    for index, item in enumerate(doc.get("classes") or []):
        where = "%s: classes[%d]" % (path, index)
        if not isinstance(item, dict) or not isinstance(item.get("class"), str) or not item["class"]:
            raise InventoryError("%s: expected {class: NAME, patterns: [GLOB, ...]}" % where)
        patterns = item.get("patterns")
        if not isinstance(patterns, list) or not patterns:
            raise InventoryError("%s: patterns must be a non-empty list" % where)
        for pattern in patterns:
            if not isinstance(pattern, str) or not pattern:
                raise InventoryError("%s: invalid pattern %r" % (where, pattern))
        rules.append((item["class"], tuple(patterns)))
        own = item.get("ssh_class")
        if own is not None and (not isinstance(own, str) or not own):
            raise InventoryError("%s: ssh_class must be a non-empty string" % where)
        rule_ssh.append(own)
    default = doc.get("default_class")
    if not isinstance(default, str) or not default:
        raise InventoryError("%s: default_class must be a non-empty string" % (path,))
    ssh_map = doc.get("ssh_class") or {}
    if not isinstance(ssh_map, dict):
        raise InventoryError("%s: ssh_class must be a mapping of host class to ssh class" % (path,))
    ssh_classes = tuple(sorted((str(k), str(v)) for k, v in ssh_map.items() if v))
    return HostClassRules(tuple(rules), default, ssh_classes, tuple(rule_ssh))


def find_inventory(cli: Optional[str], env: Mapping[str, str], repo_root: Path) -> Path:
    """Locate the inventory file.

    Order: ``cli`` (``--inventory``), ``env["MU2EDAQ_DOTFILES_INVENTORY"]``,
    ``<repo_root>/../mu2edaq-cluster-tools/config/mu2e_daq.yaml``,
    ``$HOME/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml`` (``HOME`` from ``env``, else the
    process's home). An explicit choice (the first two) that does not exist is an error, never skipped.

    :raises FileNotFoundError: naming the explicit path, or listing every candidate that was searched.
    """
    if cli:
        path = Path(cli).expanduser()
        if not path.is_file():
            raise FileNotFoundError("--inventory: no such file: %s" % path)
        return path
    from_env = env.get(ENV_INVENTORY)
    if from_env:
        path = Path(from_env).expanduser()
        if not path.is_file():
            raise FileNotFoundError("%s: no such file: %s" % (ENV_INVENTORY, path))
        return path
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    candidates = [Path(os.path.abspath(str(repo_root))).parent / _SIBLING, home / _USER_COPY]
    for path in candidates:
        if path.is_file():
            return path
    raise FileNotFoundError(
        "no inventory found; pass --inventory or set %s (searched: %s)"
        % (ENV_INVENTORY, ", ".join(str(p) for p in candidates))
    )


def load_inventory(
    path: Optional[Path],
    overrides: Sequence[Path],
    host_classes: Path,
    *,
    jump_users: Optional[Mapping[str, str]] = None,
) -> Inventory:
    """Load, merge and classify the fleet.

    :param path: the cluster-tools inventory, or ``None`` for an empty base (only the overrides' hosts).
    :param overrides: override files, applied in order; each must exist.
    :param host_classes: ``config/host-classes.yaml``.
    :param jump_users: jump host -> account (``jump_users`` in fleet.yaml). Keys are FQDNs; a key without a
        dot also matches a jump host by its short name. Hosts whose jump is not listed get ``jump_user=None``.
    :raises InventoryError: on malformed files or values.
    """
    rules = load_host_classes(host_classes)
    warnings: List[str] = []

    if path is None:
        source, digest, doc = Path(os.devnull), hashlib.sha256(b"").hexdigest(), {}
    else:
        source = Path(path)
        try:
            data = source.read_bytes()
        except OSError as exc:
            raise InventoryError("%s: cannot read inventory: %s" % (source, exc)) from None
        digest = hashlib.sha256(data).hexdigest()
        doc = _parse_mapping(data, source)

    group_cfg = doc.get("groups") or {}
    if not isinstance(group_cfg, dict):
        raise InventoryError("%s: groups must be a mapping" % (source,))
    entries = doc.get("hosts") or []
    if not isinstance(entries, list):
        raise InventoryError("%s: hosts must be a list" % (source,))

    drafts: Dict[str, Dict[str, Any]] = {}
    for index, raw in enumerate(entries):
        where = "%s: hosts[%d]" % (source, index)
        fqdn, group, jump, explicit_jump, port = _parse_entry(raw, group_cfg, where, warnings)
        _merge(drafts, fqdn, group, jump, explicit_jump, port, where, warnings, override=False)

    excludes: List[Tuple[str, Path]] = []
    hints_raw: Dict[str, Any] = {}
    applied: List[Path] = []
    for opath in overrides:
        opath = Path(opath)
        odoc = _read_mapping(opath)
        applied.append(opath)
        for key in odoc:
            if key not in _OVERRIDE_KEYS:
                warnings.append("%s: unknown key %r (ignored)" % (opath, key))
        adds = odoc.get("add_hosts") or []
        if not isinstance(adds, list):
            raise InventoryError("%s: add_hosts must be a list" % (opath,))
        for index, raw in enumerate(adds):
            where = "%s: add_hosts[%d]" % (opath, index)
            fqdn, group, jump, explicit_jump, port = _parse_entry(raw, group_cfg, where, warnings)
            _merge(drafts, fqdn, group, jump, explicit_jump, port, where, warnings, override=True)
        patterns = odoc.get("exclude_hosts") or []
        if not isinstance(patterns, list) or not all(isinstance(p, str) and p for p in patterns):
            raise InventoryError("%s: exclude_hosts must be a list of host globs" % (opath,))
        excludes.extend((p, opath) for p in patterns)
        hints = odoc.get("host_hints") or {}
        if not isinstance(hints, dict):
            raise InventoryError("%s: host_hints must be a mapping" % (opath,))
        hints_raw.update(hints)

    for pattern, opath in excludes:
        pat = pattern.lower()
        doomed = [
            fqdn
            for fqdn in drafts
            if fnmatch.fnmatchcase(fqdn, pat) or fnmatch.fnmatchcase(fqdn.split(".", 1)[0], pat)
        ]
        if not doomed:
            warnings.append("%s: exclude_hosts pattern %r matched no host" % (opath, pattern))
        for fqdn in doomed:
            del drafts[fqdn]

    users = _jump_user_table(jump_users or {})
    hosts: Dict[str, Host] = {}
    for fqdn, draft in drafts.items():
        short = fqdn.split(".", 1)[0]
        jump = draft["jump"]
        hosts[fqdn] = Host(
            fqdn=fqdn,
            short=short,
            groups=tuple(draft["groups"]),
            host_class=rules.classify(short),
            jump=jump,
            jump_user=_jump_user_for(jump, users) if jump else None,
            port=draft["port"],
        )

    inv = Inventory(hosts=hosts, source=source, sha256=digest, overrides=tuple(applied), warnings=warnings)
    for key, value in hints_raw.items():
        host = inv.get(str(key))
        inv.hints[host.fqdn if host else str(key)] = value
    return inv


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
def _parse_mapping(data: bytes, path: Path) -> Dict[str, Any]:
    try:
        doc = yaml.safe_load(data)
    except yaml.YAMLError as exc:
        raise InventoryError("%s: invalid YAML: %s" % (path, exc)) from None
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise InventoryError("%s: the top level must be a mapping" % (path,))
    return doc


def _read_mapping(path: Path) -> Dict[str, Any]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InventoryError("%s: cannot read: %s" % (path, exc)) from None
    return _parse_mapping(data, path)


def _parse_entry(raw: Any, group_cfg: Mapping[str, Any], where: str, warnings: List[str]):
    if not isinstance(raw, dict):
        raise InventoryError("%s: a host entry must be a mapping" % where)
    fqdn = normalize_hostname(raw.get("hostname"), where + ": hostname")
    group = raw.get("group")
    if group is not None and not isinstance(group, str):
        raise InventoryError("%s: group must be a string" % where)
    explicit = "proxy_jump" in raw
    if explicit:
        jump = raw["proxy_jump"]
    else:
        settings = group_cfg.get(group) if group else None
        jump = settings.get("proxy_jump") if isinstance(settings, dict) else None
    if jump is not None:
        jump = normalize_hostname(jump, where + ": proxy_jump")
    port = raw.get("port")
    if port is not None and (isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536):
        raise InventoryError("%s: invalid port %r" % (where, port))
    for key in raw:
        if key not in _ENTRY_KEYS:
            warnings.append("%s: unknown key %r (ignored)" % (where, key))
    return fqdn, group, jump, explicit, port


def _merge(drafts, fqdn, group, jump, explicit_jump, port, where, warnings, *, override: bool) -> None:
    if jump == fqdn:
        warnings.append("%s: %s cannot jump through itself; treated as direct" % (where, fqdn))
        jump = None
    draft = drafts.get(fqdn)
    if draft is None:
        drafts[fqdn] = {"groups": [group] if group else [], "jump": jump, "port": port, "where": where}
        return
    if group and group not in draft["groups"]:
        draft["groups"].append(group)
    if override:
        if explicit_jump:
            draft["jump"] = jump
        if port is not None:
            draft["port"] = port
        return
    if jump != draft["jump"]:
        warnings.append(
            "%s: proxy_jump %s disagrees with %s (%s) for %s; keeping the first"
            % (where, jump or "direct", draft["where"], draft["jump"] or "direct", fqdn)
        )
    if port is not None and port != draft["port"]:
        if draft["port"] is None:
            draft["port"] = port
        else:
            warnings.append(
                "%s: port %s disagrees with %s for %s; keeping the first" % (where, port, draft["where"], fqdn)
            )


def _jump_user_table(jump_users: Mapping[str, str]) -> Dict[str, str]:
    table: Dict[str, str] = {}
    for key, user in jump_users.items():
        host = normalize_hostname(key, "jump_users key")
        if not isinstance(user, str) or not _ACCOUNT_RE.fullmatch(user):
            raise InventoryError("jump_users[%s]: invalid account %r" % (key, user))
        table[host] = user
    return table


def _jump_user_for(jump: str, table: Mapping[str, str]) -> Optional[str]:
    """Exact FQDN key first; otherwise a dot-less key that equals the jump host's short name."""
    if jump in table:
        return table[jump]
    return table.get(jump.split(".", 1)[0])
