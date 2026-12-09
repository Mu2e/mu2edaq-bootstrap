"""Home domains: which (host, account) targets share one home directory (DESIGN C.1 "Home domains").

A home domain is a set of targets of one account whose home is the same directory, so one install on one host
(the *primary*) covers all of them. On MC-2 every host mounts mu2e-mgr-01's ``/home`` over NFS, so an account's
targets on mgr-01 and on every MC-2 host form one domain; MC-1 homes are local, one domain per host.

**Keys**, from what discovery saw of each target (:class:`HomeView`), in order of preference:

1. ``marker:<uuid>``: the home's ``state/home-id`` is visible (the account's own view) and *valid*: its
   ``inode=`` equals the inode ``stat`` reports for the home and its ``path=`` equals the home path. A home-id
   that is present but invalid was copied from another home (rsync, restored backup); it is flagged
   (``W_HOME_ID_CONFLICT``) and not used.
2. ``fs:<owner>:<inode>:<name>``: ``<owner>`` is the NFS server for an NFS home (``server:/export`` in
   findmnt's SOURCE, or an ``nfs*`` FSTYPE), resolved to its inventory FQDN, and the host itself for a local
   home; ``<inode>`` is the home's inode; ``<name>`` is the last component of the home path. On mgr-01's
   clients the NFS file id equals the XFS inode, so the server's local key and its clients' NFS keys are the
   same key. The last path component, not the full path, is used because the full server-side path cannot
   be reconstructed reliably on a client (the export can be mounted anywhere; the test fleet's sandbox paths
   differ the same way); the server and the inode carry the identity.

Every target gets every key it has; targets that share any key are one domain (union-find), except that two
different valid markers are never merged (two markers mean two homes; the ``fs`` key collided). Domains are
per account.

**Primary:** the domain's NFS server when it is a member, otherwise the member with the best-ranked host class
(:data:`CLASS_RANK`), then alphabetical order. :meth:`Domain.candidates` lists every member in that order; the
deploy tool falls over to the next candidate when the primary turns out to be unusable for the account.

**Mistakes are harmless:** grouping two separate homes by mistake is caught when a member's own status does not
show the primary's home-id and release after the install; that member is split into its own domain
(:meth:`Domain.split`) and installed separately (at most 3 rounds). Splitting one home by mistake makes the
second install a no-op, and concurrent installs on one NFS home are serialised by the remote install lock.

Python 3.9, standard library only.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "CLASS_RANK",
    "Domain",
    "HomeView",
    "build_domains",
    "class_rank",
    "describe_ssh_classes",
    "fs_key",
    "marker_key",
    "mixed_ssh_classes",
    "nfs_server",
]

#: Host classes from best to worst primary (INTERFACES 13 order); unknown classes rank last.
CLASS_RANK: Tuple[str, ...] = ("mgr", "mc2", "mc1-worker", "mc1-console", "gateway", "mc1-gateway", "teststand")

_NFS_SOURCE_RE = re.compile(r"^(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9][A-Za-z0-9.-]*):(/.*)$")


@dataclass(frozen=True)
class HomeView:
    """What discovery saw of one target's home.

    :ivar host: target host FQDN; :ivar host_class: its class; :ivar account: account name.
    :ivar home: home path as the host reports it (``getent passwd``).
    :ivar inode: the home's inode (``stat -L``); ``None`` when unknown.
    :ivar fs_source/fs_type/fs_target: ``findmnt -no SOURCE,FSTYPE,TARGET -T <home>``.
    :ivar home_id: the parsed ``state/home-id`` (keys ``uuid host path inode created``) when the account's own
        view read it, else ``None``.
    """

    host: str
    host_class: str
    account: str
    home: Optional[str]
    inode: Optional[int]
    fs_source: Optional[str] = None
    fs_type: Optional[str] = None
    fs_target: Optional[str] = None
    home_id: Optional[Dict[str, str]] = None

    @property
    def key(self) -> str:
        """``account@host``."""
        return "%s@%s" % (self.account, self.host)


@dataclass
class Domain:
    """One home domain.

    :ivar id: stable identifier, ``<account>:marker:<uuid>`` or ``<account>:fs:<owner>:<inode>:<name>``.
    :ivar label: short display label assigned by the caller (``D1``, ``D2`` ...).
    :ivar kind: ``marker`` (a valid home-id was seen), ``nfs`` or ``local``.
    :ivar keys: every key of every member, sorted.
    :ivar server: the NFS server FQDN (``nfs`` homes, or a marker domain with NFS members), else ``None``.
    :ivar members: member host FQDNs in primary-candidate order (see :meth:`candidates`).
    :ivar flags: findings such as ``copied-marker@<host>`` and ``marker-conflict@<host>``.
    :ivar parent: the id of the domain this one was split from.
    """

    id: str
    account: str
    kind: str
    keys: Tuple[str, ...]
    server: Optional[str]
    home: Optional[str]
    inode: Optional[int]
    members: List[str]
    classes: Dict[str, str] = field(default_factory=dict)
    flags: List[str] = field(default_factory=list)
    label: str = ""
    parent: Optional[str] = None

    @property
    def primary(self) -> Optional[str]:
        """The first candidate (``None`` for an empty domain)."""
        return self.members[0] if self.members else None

    def candidates(self) -> List[str]:
        """Members in primary order: the NFS server first when it is a member, then by host class rank, then
        alphabetically."""
        return list(self.members)

    def split(self, host: str) -> "Domain":
        """Remove ``host`` from this domain and return it as a domain of its own (DESIGN C.1 step 4d)."""
        if host not in self.members:
            raise ValueError("%s is not a member of %s" % (host, self.id))
        self.members.remove(host)
        return Domain(
            id="%s+split:%s" % (self.id, host),
            account=self.account,
            kind="local",
            keys=(),
            server=None,
            home=self.home,
            inode=None,
            members=[host],
            classes={host: self.classes.get(host, "")},
            flags=["split-from:%s" % self.id],
            parent=self.id,
        )

    def to_json(self) -> Dict[str, object]:
        return {
            "id": self.id,
            "label": self.label,
            "account": self.account,
            "kind": self.kind,
            "keys": list(self.keys),
            "server": self.server,
            "home": self.home,
            "inode": self.inode,
            "primary": self.primary,
            "members": list(self.members),
            "flags": list(self.flags),
            "parent": self.parent,
        }


def class_rank(host_class: str) -> int:
    """Position of ``host_class`` in :data:`CLASS_RANK` (unknown classes after every known one)."""
    try:
        return CLASS_RANK.index(host_class)
    except ValueError:
        return len(CLASS_RANK)


def nfs_server(source: Optional[str], fstype: Optional[str]) -> Optional[str]:
    """The server name of an NFS mount (``server:/export`` or ``[addr]:/export``), else ``None``.

    A SOURCE of the ``server:/export`` form counts as NFS whatever the FSTYPE; an ``nfs*`` FSTYPE without that
    form yields ``None`` (the server is unknown).
    """
    if not source:
        return None
    match = _NFS_SOURCE_RE.match(source)
    if match is None:
        return None
    if source.startswith("/"):
        return None
    if fstype and not fstype.startswith("nfs") and fstype not in ("autofs", "fuse.sshfs"):
        # a "host:/path" SOURCE on a non-network filesystem type is not an NFS export
        return None
    return match.group(1).strip("[]").lower()


def marker_key(view: HomeView) -> Tuple[Optional[str], Optional[str]]:
    """``(key, flag)``: the marker key of a valid home-id, or a ``copied-marker@<host>`` flag for an invalid one."""
    hid = view.home_id
    if not hid or not hid.get("uuid"):
        return None, None
    uuid = str(hid.get("uuid"))
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", uuid):
        return None, "copied-marker@%s" % view.host
    inode_ok = view.inode is not None and str(hid.get("inode", "")).strip() == str(view.inode)
    path_ok = bool(view.home) and posixpath.normpath(str(hid.get("path", ""))) == posixpath.normpath(view.home or "")
    if inode_ok and path_ok:
        return "marker:%s" % uuid, None
    return None, "copied-marker@%s" % view.host


def fs_key(view: HomeView, resolve: Callable[[str], str] = lambda name: name) -> Optional[str]:
    """``fs:<owner>:<inode>:<name>`` (see the module documentation), or ``None`` without an inode or home."""
    if view.inode is None or not view.home:
        return None
    server = nfs_server(view.fs_source, view.fs_type)
    owner = resolve(server) if server else view.host
    name = posixpath.basename(posixpath.normpath(view.home)) or "/"
    return "fs:%s:%d:%s" % (owner.lower(), view.inode, name)


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def mixed_ssh_classes(hosts: Iterable[Tuple[str, str, Optional[str]]], ssh_class_of: Callable[[str, Optional[str]],
                      Optional[str]]) -> Optional[Dict[str, Optional[str]]]:
    """The ssh classes of one home domain's member hosts when they are not all the same, else ``None``.

    One install writes one ``~/.ssh/config``, chosen by the installing host's ssh class, for every host of the
    domain, so a domain whose members map to different ssh classes cannot be served by any install (INTERFACES
    13, 17.1: the ssh class follows the home domain). Deploy refuses such a domain (``E_DOMAIN_MIXED_SSH_CLASS``)
    and the report flags it (``W_DOMAIN_MIXED_SSH_CLASS``).

    :param hosts: ``(fqdn, short name, host class)`` of each member.
    :param ssh_class_of: ``(short, host_class) -> ssh class``, e.g. ``HostClassRules.ssh_class_of``; ``None``
        (no ssh class for that host class) counts as a class of its own.
    :returns: ``{fqdn: ssh class}`` of every member when two or more differ.
    """
    classes = {fqdn: ssh_class_of(short, host_class) for fqdn, short, host_class in hosts}
    return classes if len(set(classes.values())) > 1 else None


def describe_ssh_classes(classes: Dict[str, Optional[str]]) -> str:
    """``mu2e-mgr-01 mc2, mu2edaq-gateway01 gateway``: the short host names with their ssh classes, by class."""
    return ", ".join("%s %s" % (fqdn.split(".", 1)[0], cls or "(none)")
                     for fqdn, cls in sorted(classes.items(), key=lambda item: (item[1] or "", item[0])))


def build_domains(views: Sequence[HomeView], resolve: Callable[[str], str] = lambda name: name) -> List[Domain]:
    """Group targets into home domains (see the module documentation).

    :param views: one view per in-scope target; views without any key (no inode) get no domain.
    :param resolve: maps an NFS server name from findmnt to the inventory FQDN (identity by default).
    :returns: domains sorted by id; members in primary-candidate order.
    """
    items = sorted(views, key=lambda v: (v.account, v.host))
    markers: List[Optional[str]] = []
    fskeys: List[Optional[str]] = []
    flags: Dict[int, List[str]] = {}
    for index, view in enumerate(items):
        mkey, flag = marker_key(view)
        markers.append(mkey)
        fskeys.append(fs_key(view, resolve))
        if flag:
            flags.setdefault(index, []).append(flag)

    uf = _UnionFind(len(items))
    # 1. one marker, one home
    by_marker: Dict[Tuple[str, str], List[int]] = {}
    for index, mkey in enumerate(markers):
        if mkey:
            by_marker.setdefault((items[index].account, mkey), []).append(index)
    for members in by_marker.values():
        for other in members[1:]:
            uf.union(members[0], other)

    # 2. fs keys join targets, but never two components that carry different valid markers
    def component_markers(root: int) -> set:
        return {markers[i] for i in range(len(items)) if uf.find(i) == root and markers[i]}

    by_fs: Dict[Tuple[str, str], List[int]] = {}
    for index, fkey in enumerate(fskeys):
        if fkey:
            by_fs.setdefault((items[index].account, fkey), []).append(index)
    for _key, members in sorted(by_fs.items()):
        for other in members[1:]:
            a, b = uf.find(members[0]), uf.find(other)
            if a == b:
                continue
            ma, mb = component_markers(a), component_markers(b)
            if ma and mb and ma != mb:
                flags.setdefault(other, []).append("marker-conflict@%s" % items[other].host)
                continue
            uf.union(a, b)

    groups: Dict[int, List[int]] = {}
    for index in range(len(items)):
        if markers[index] or fskeys[index]:
            groups.setdefault(uf.find(index), []).append(index)

    domains: List[Domain] = []
    for indices in groups.values():
        views_in = [items[i] for i in indices]
        account = views_in[0].account
        keys = sorted({k for i in indices for k in (markers[i], fskeys[i]) if k})
        servers = sorted({resolve(s) for v in views_in for s in [nfs_server(v.fs_source, v.fs_type)] if s})
        server = servers[0] if len(servers) == 1 else None
        marker_keys = sorted({markers[i] for i in indices if markers[i]})
        if marker_keys:
            kind = "marker"
            ident = marker_keys[0]
        else:
            kind = "nfs" if servers else "local"
            ident = sorted({fskeys[i] for i in indices if fskeys[i]})[0]
        classes = {v.host: v.host_class for v in views_in}
        members = sorted(classes, key=lambda h: (0 if h == server else 1, class_rank(classes[h]), h))
        inodes = sorted({v.inode for v in views_in if v.inode is not None})
        home = sorted({v.home for v in views_in if v.home})
        domain_flags = sorted({f for i in indices for f in flags.get(i, [])})
        if len(servers) > 1:
            domain_flags.append("several-nfs-servers:%s" % ",".join(servers))
        domains.append(
            Domain(
                id="%s:%s" % (account, ident),
                account=account,
                kind=kind,
                keys=tuple(keys),
                server=server,
                home=home[0] if home else None,
                inode=inodes[0] if len(inodes) == 1 else None,
                members=members,
                classes=classes,
                flags=domain_flags,
            )
        )
    domains.sort(key=lambda d: d.id)
    return domains
