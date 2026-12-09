#!/usr/bin/env python3
"""Fake-fleet backend of the recording shims (tests/fakes/README.md). Owner: stream E.

The POSIX-sh shims in tests/fakes/bin record the call, then hand over to this module::

    $SHIM_PYTHON tests/fakes/lib/fakefleet.py COMMAND ARGS...

COMMAND is ``ssh``, ``runuser``, ``getent``, ``getent-local``, ``findmnt``, ``stat``, ``id`` or
``sandbox-home FLEET HOST ACCOUNT`` (prints, and creates, an account's sandbox home).

The topology comes from the YAML file named by $FAKE_FLEET (schema in tests/fakes/README.md).
Every host lives in a sandbox directory below the fleet root; homes are real directories there,
and NFS homes resolve to the exporting server's directory, so a server and its clients share one
home exactly as on the DAQ cluster. Paths reported to remote commands (getent, $HOME, findmnt
TARGET) are sandbox paths.

Python 3.9, standard library; PyYAML only when a topology is loaded. Tests may import this
module (tests/helpers/fleet.py does) for Fleet, Host, Account and the sandbox mapping.
"""

import fcntl
import fnmatch
import grp
import json
import os
import posixpath
import pwd
import re
import select
import shutil
import signal
import socket
import stat as statmod
import subprocess
import sys
import time
import zlib
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

FAKES_DIR = Path(__file__).resolve().parent.parent
FAKES_BIN = FAKES_DIR / "bin"

REACH_VALUES = ("ok", "dns", "refused", "timeout", "unreachable", "auth_denied")
TOP_KEYS = {"root", "defaults", "hosts"}
HOST_KEYS = {"aliases", "ip", "class", "os", "reach", "via", "logins", "connect_delay", "hang", "env",
             "path", "root_fs", "accounts", "shell", "fs", "rate_limit"}
RATE_LIMIT_KEYS = {"count", "window", "style"}
RATE_LIMIT_STYLES = ("channel", "mux", "drop")
ACCOUNT_KEYS = {"uid", "gid", "group", "gecos", "home", "shell", "home_exists", "mode", "owner", "store", "fs"}
FS_KEYS = {"source", "fstype", "target", "inode"}

DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
DEFAULT_SHELL = "/bin/bash"
DEFAULT_HOME_FS = {"source": "/dev/mapper/almalinux-home", "fstype": "xfs"}
DEFAULT_ROOT_FS = {"source": "/dev/mapper/almalinux-root", "fstype": "xfs", "target": "/"}
CLIENT_IP = "10.226.255.254"

AUTH_METHODS = "publickey,gssapi-keyex,gssapi-with-mic"
REASONS = {"dns": "Name or service not known", "refused": "Connection refused",
           "timeout": "Connection timed out", "unreachable": "No route to host"}


class FleetError(Exception):
    """Invalid topology or invocation; message goes to stderr."""


def die(rc, message):
    # type: (int, str) -> None
    sys.stderr.write(message.rstrip("\n") + "\n")
    sys.stderr.flush()
    sys.exit(rc)


# --------------------------------------------------------------------------------------------
# Topology
# --------------------------------------------------------------------------------------------

class FS(object):
    """A filesystem holding a home: findmnt SOURCE/FSTYPE/TARGET and an optional fake inode."""

    def __init__(self, source, fstype, target, inode=None):
        # type: (str, str, str, Optional[int]) -> None
        self.source = source
        self.fstype = fstype
        self.target = posixpath.normpath(target)
        self.inode = inode

    @property
    def is_nfs(self):
        # type: () -> bool
        return self.fstype.startswith("nfs") or bool(re.match(r"^[^/\s:]+:/", self.source))

    def nfs_server(self):
        # type: () -> Tuple[str, str]
        server, _, export = self.source.partition(":")
        return server, posixpath.normpath(export or "/")


class Account(object):
    def __init__(self, name, uid, gid, group, gecos, home, shell, home_exists, mode, owner, store, fs):
        # type: (str, int, int, str, str, str, str, bool, int, Optional[str], Optional[str], FS) -> None
        self.name, self.uid, self.gid, self.group, self.gecos = name, uid, gid, group, gecos
        self.home, self.shell, self.home_exists, self.mode = home, shell, home_exists, mode
        self.owner, self.store, self.fs = owner, store, fs

    def passwd_line(self, home_path):
        # type: (str) -> str
        return "%s:x:%d:%d:%s:%s:%s" % (self.name, self.uid, self.gid, self.gecos, home_path, self.shell)


class Host(object):
    def __init__(self, fqdn, data):
        # type: (str, dict) -> None
        self.fqdn = fqdn.lower()
        self.short = self.fqdn.split(".")[0]
        self.aliases = [str(a).lower() for a in data.get("aliases") or []]
        self.ip = str(data.get("ip") or _fake_ip(self.fqdn))
        self.klass = data.get("class")
        self.os = data.get("os")
        self.reach = str(data.get("reach") or "ok")
        if self.reach not in REACH_VALUES:
            raise FleetError("host %s: reach must be one of %s" % (fqdn, ", ".join(REACH_VALUES)))
        self.via = [str(v).lower() for v in data.get("via") or []]
        logins = data.get("logins")
        self.logins = None if logins is None else [str(x) for x in logins]
        self.connect_delay = float(data.get("connect_delay") or 0)
        self.hang = bool(data.get("hang"))
        self.rate_limit = None  # type: Optional[Tuple[int, float, str]]
        limit = data.get("rate_limit")
        if limit is not None:
            _check_keys(limit, RATE_LIMIT_KEYS, "host %s rate_limit" % fqdn)
            count, window = int(limit.get("count", 3)), float(limit.get("window", 60))
            style = str(limit.get("style") or "channel")
            if count < 1 or window <= 0 or style not in RATE_LIMIT_STYLES:
                raise FleetError("host %s: rate_limit needs count >= 1, window > 0 and style %s"
                                 % (fqdn, "|".join(RATE_LIMIT_STYLES)))
            self.rate_limit = (count, window, style)
        self.env = {str(k): str(v) for k, v in (data.get("env") or {}).items()}
        self.path = str(data.get("path") or DEFAULT_PATH)
        root_fs = dict(DEFAULT_ROOT_FS)
        root_fs.update(data.get("root_fs") or {})
        _check_keys(root_fs, FS_KEYS, "host %s root_fs" % fqdn)
        self.root_fs = FS(str(root_fs["source"]), str(root_fs["fstype"]), "/", root_fs.get("inode"))
        default_shell = str(data.get("shell") or DEFAULT_SHELL)
        default_fs = dict(DEFAULT_HOME_FS)
        default_fs.update(data.get("fs") or {})
        if "inode" in (data.get("fs") or {}):
            raise FleetError("host %s: fs.inode is per home; set it in an account's fs" % fqdn)
        self.accounts = {}  # type: Dict[str, Account]
        accounts = dict(data.get("accounts") or {})
        accounts.setdefault("root", {})
        for name, spec in accounts.items():
            self.accounts[str(name)] = _make_account(fqdn, str(name), spec or {}, default_shell, default_fs, root_fs)

    def names(self):
        # type: () -> List[str]
        return [self.fqdn, self.short] + self.aliases

    def account(self, name_or_uid):
        # type: (str) -> Optional[Account]
        acct = self.accounts.get(name_or_uid)
        if acct is not None:
            return acct
        if name_or_uid.isdigit():
            for acct in self.accounts.values():
                if acct.uid == int(name_or_uid):
                    return acct
        return None

    def can_login(self, user):
        # type: (str) -> bool
        if self.reach == "auth_denied":
            return False
        if self.logins is not None:
            return user in self.logins
        return user in self.accounts and user != "root"


def _check_keys(data, allowed, where):
    # type: (dict, set, str) -> None
    if not isinstance(data, dict):
        raise FleetError("%s must be a mapping" % where)
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise FleetError("%s: unknown key(s) %s (allowed: %s)" % (where, ", ".join(map(str, unknown)),
                                                                 ", ".join(sorted(allowed))))


def _fake_ip(name):
    # type: (str) -> str
    h = zlib.crc32(name.encode())
    return "10.226.%d.%d" % ((h >> 8) % 250 + 1, h % 250 + 2)


def _default_uid(name):
    # type: (str) -> int
    return 0 if name == "root" else 40000 + zlib.crc32(name.encode()) % 20000


def _make_account(fqdn, name, spec, default_shell, default_fs, root_fs):
    # type: (str, str, dict, str, dict, dict) -> Account
    where = "host %s account %s" % (fqdn, name)
    _check_keys(spec, ACCOUNT_KEYS, where)
    uid = int(spec.get("uid", _default_uid(name)))
    gid = int(spec.get("gid", uid))
    home = str(spec.get("home") or ("/root" if name == "root" else "/home/" + name))
    if not home.startswith("/"):
        raise FleetError("%s: home must be absolute" % where)
    fs_spec = dict(root_fs if name == "root" else default_fs)
    fs_spec.update(spec.get("fs") or {})
    _check_keys(fs_spec, FS_KEYS, where + " fs")
    target = str(fs_spec.get("target") or ("/" if name == "root" else posixpath.dirname(home)))
    fs = FS(str(fs_spec["source"]), str(fs_spec["fstype"]), target,
            None if fs_spec.get("inode") is None else int(fs_spec["inode"]))
    if posixpath.relpath(home, fs.target).startswith(".."):
        raise FleetError("%s: home %s is not below its mount target %s" % (where, home, fs.target))
    mode = spec.get("mode", 0o700)
    mode = int(mode, 8) if isinstance(mode, str) else int(mode)
    return Account(name=name, uid=uid, gid=gid, group=str(spec.get("group") or name),
                   gecos=str(spec.get("gecos") or ""), home=home,
                   shell=str(spec.get("shell") or default_shell),
                   home_exists=bool(spec.get("home_exists", True)), mode=mode,
                   owner=None if spec.get("owner") is None else str(spec.get("owner")),
                   store=None if spec.get("store") is None else str(spec.get("store")), fs=fs)


def _merge(defaults, host):
    # type: (dict, dict) -> dict
    merged = dict(defaults)
    for key, val in host.items():
        if key in ("accounts", "env") and isinstance(val, dict) and isinstance(merged.get(key), dict):
            combined = dict(merged[key])
            combined.update(val)
            merged[key] = combined
        else:
            merged[key] = val
    return merged


class Fleet(object):
    """A loaded topology plus its sandbox root."""

    def __init__(self, path, root=None):
        # type: (os.PathLike, Optional[os.PathLike]) -> None
        try:
            import yaml  # noqa: WPS433 (PyYAML only needed here)
        except ImportError:  # pragma: no cover
            raise FleetError("fakefleet: PyYAML is required to read $FAKE_FLEET (python: %s)" % sys.executable)
        self.path = Path(path).resolve()
        try:
            data = yaml.safe_load(self.path.read_text()) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise FleetError("fakefleet: cannot read %s: %s" % (self.path, exc))
        _check_keys(data, TOP_KEYS, "fleet")
        if root is None:
            root = os.environ.get("FAKE_FLEET_ROOT") or data.get("root") or "fleet-root"
        root = Path(root)
        self.root = (root if root.is_absolute() else self.path.parent / root).resolve()
        defaults = data.get("defaults") or {}
        _check_keys(defaults, HOST_KEYS, "defaults")
        self.hosts = {}  # type: Dict[str, Host]
        self._index = {}  # type: Dict[str, Host]
        for fqdn, spec in (data.get("hosts") or {}).items():
            spec = spec or {}
            _check_keys(spec, HOST_KEYS, "host %s" % fqdn)
            host = Host(str(fqdn), _merge(defaults, spec))
            self.hosts[host.fqdn] = host
            for name in host.names():
                self._index.setdefault(name, host)

    # -- lookup ------------------------------------------------------------------------------
    def host(self, name):
        # type: (Optional[str]) -> Optional[Host]
        if not name:
            return None
        return self._index.get(name.lower().rstrip("."))

    def require_host(self, name):
        # type: (str) -> Host
        host = self.host(name)
        if host is None:
            raise FleetError("fakefleet: host %s is not in %s" % (name, self.path))
        return host

    # -- sandbox mapping ---------------------------------------------------------------------
    def host_dir(self, host):
        # type: (Host) -> Path
        return self.root / "hosts" / host.fqdn

    def host_fs(self, host):
        # type: (Host) -> Path
        """The sandbox directory standing for the host's root filesystem ("/")."""
        return self.host_dir(host) / "fs"

    def _server_fs(self, server):
        # type: (str) -> Path
        known = self.host(server)
        return self.root / "hosts" / (known.fqdn if known else server.lower()) / "fs"

    def home_path(self, host, acct):
        # type: (Host, Account) -> Path
        if acct.store:
            return self.root / "stores" / acct.store / acct.home.lstrip("/")
        if acct.fs.is_nfs:
            server, export = acct.fs.nfs_server()
            rel = posixpath.relpath(acct.home, acct.fs.target)
            on_server = posixpath.normpath(posixpath.join(export, rel))
            return self._server_fs(server) / on_server.lstrip("/")
        return self.host_fs(host) / acct.home.lstrip("/")

    def target_path(self, host, acct):
        # type: (Host, Account) -> Path
        """Sandbox path of the mount target holding the account's home."""
        if acct.store:
            return self.root / "stores" / acct.store / acct.fs.target.lstrip("/")
        if acct.fs.is_nfs:
            server, export = acct.fs.nfs_server()
            return self._server_fs(server) / export.lstrip("/")
        return self.host_fs(host) / acct.fs.target.lstrip("/")

    def tmp_dir(self, host):
        # type: (Host) -> Path
        return self.host_fs(host) / "tmp"

    def ensure_host(self, host):
        # type: (Host) -> None
        """Create the host sandbox and every home that should exist (idempotent; an existing
        home keeps whatever mode a test gave it)."""
        tmp = self.tmp_dir(host)
        tmp.mkdir(parents=True, exist_ok=True)
        for acct in host.accounts.values():
            if not acct.home_exists:
                continue
            path = self.home_path(host, acct)
            if not path.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                os.chmod(str(path), acct.mode)

    def mounts(self, host):
        # type: (Host) -> List[Tuple[Path, FS]]
        """(sandbox target, FS) for the root fs and every account fs, deepest first."""
        seen = {}  # type: Dict[str, Tuple[Path, FS]]
        seen[str(self.host_fs(host))] = (self.host_fs(host), host.root_fs)
        for acct in host.accounts.values():
            target = self.target_path(host, acct)
            if acct.fs.target == "/" and not acct.fs.is_nfs and not acct.store:
                continue
            seen.setdefault(str(target), (target, acct.fs))
        return sorted(seen.values(), key=lambda m: len(str(m[0])), reverse=True)

    def mount_for(self, host, path):
        # type: (Host, str) -> Tuple[Path, FS]
        real = _real(path)
        for target, fs in self.mounts(host):
            if _under(real, str(target)):
                return target, fs
        return Path("/"), host.root_fs

    def account_for_path(self, host, path):
        # type: (Host, str) -> Optional[Tuple[Account, bool]]
        """The account whose sandbox home holds ``path`` (deepest), and whether it IS the home."""
        real = _real(path)
        best = None  # type: Optional[Tuple[Account, bool]]
        best_len = -1
        for acct in host.accounts.values():
            home = str(self.home_path(host, acct))
            if _under(real, home) and len(home) > best_len:
                best, best_len = (acct, real == home), len(home)
        return best


def _real(path):
    # type: (str) -> str
    return os.path.realpath(os.path.abspath(path))


def _under(path, top):
    # type: (str, str) -> bool
    top = os.path.realpath(top)
    return path == top or path.startswith(top.rstrip("/") + "/")


def load_context(require_host=True):
    # type: (bool) -> Tuple[Fleet, Optional[Host]]
    path = os.environ.get("FAKE_FLEET", "")
    if not path:
        raise FleetError("fakefleet: $FAKE_FLEET is not set")
    fleet = Fleet(path)
    host = None
    name = os.environ.get("FAKE_FLEET_HOST", "")
    if name:
        host = fleet.require_host(name)
    elif require_host:
        raise FleetError("fakefleet: $FAKE_FLEET_HOST is not set")
    return fleet, host


def fleet_vars(fleet, host, acct):
    # type: (Fleet, Host, Account) -> Dict[str, str]
    """The variables that put a process "on" a fleet host as an account."""
    return {
        "FAKE_FLEET": str(fleet.path), "FAKE_FLEET_ROOT": str(fleet.root), "FAKE_FLEET_HOST": host.fqdn,
        "FAKE_FLEET_IP": host.ip, "FAKE_FLEET_USER": acct.name, "FAKE_FLEET_UID": str(acct.uid),
        "FAKE_FLEET_GID": str(acct.gid), "FAKE_FLEET_GROUP": acct.group,
        "SHIM_KRB5_ROOT": str(fleet.host_fs(host)),
    }


def context_env(fleet, host, acct):
    # type: (Fleet, Host, Account) -> Dict[str, str]
    """fleet_vars plus every SHIM_* / FAKE_* variable of the caller (shim controls travel along)."""
    env = {k: v for k, v in os.environ.items() if k.startswith("SHIM_") or k.startswith("FAKE_")}
    env.update(fleet_vars(fleet, host, acct))
    return env


def find_real(name):
    # type: (str) -> Optional[str]
    """First ``name`` on PATH (then the standard dirs) that is not one of the fakes."""
    fakes = os.path.realpath(str(FAKES_BIN))
    dirs = os.environ.get("PATH", "").split(os.pathsep) + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    for d in dirs:
        if not d or os.path.realpath(d) == fakes:
            continue
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def local_shell(shell):
    # type: (str) -> Optional[str]
    if os.access(shell, os.X_OK):
        return shell
    return find_real(posixpath.basename(shell))


def log_event(record):
    # type: (dict) -> None
    path = os.environ.get("SHIM_LOG")
    if not path:
        return
    record.setdefault("pid", os.getpid())
    record.setdefault("t", int(time.time()))
    line = (json.dumps(record, sort_keys=True) + "\n").encode()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass


# --------------------------------------------------------------------------------------------
# ssh
# --------------------------------------------------------------------------------------------

SSH_WITH_ARG = set("BbcDEeFIiJLlmOoPpQRSWw")
SSH_FLAGS = set("46AaCfGgKkMNnqsTtVvXxYy")
GFORWARD_SKIP = set("EOSWfNnsMGVTtvq")


class SshArgs(object):
    def __init__(self):
        self.options = []  # type: List[Tuple[str, str]]
        self.flags = set()  # type: set
        self.dest = None  # type: Optional[str]
        self.command = []  # type: List[str]

    def opt(self, letter):
        # type: (str) -> List[str]
        return [v for k, v in self.options if k == letter]

    def ssh_option(self, key):
        # type: (str) -> Optional[str]
        """Value of ``-o Key=Value`` / ``-o Key Value`` (first wins, as in ssh)."""
        for val in self.opt("o"):
            m = re.match(r"^\s*([A-Za-z]+)\s*(?:=|\s)\s*(.*)$", val)
            if m and m.group(1).lower() == key.lower():
                return m.group(2).strip()
        return None


def parse_ssh(argv):
    # type: (Sequence[str]) -> SshArgs
    res = SshArgs()
    i, n = 0, len(argv)
    while i < n:
        arg = argv[i]
        if arg == "--":
            i += 1
            if res.dest is None and i < n:
                res.dest = argv[i]
                i += 1
            res.command = list(argv[i:])
            break
        if arg.startswith("-") and len(arg) > 1:
            j = 1
            while j < len(arg):
                c = arg[j]
                if c in SSH_WITH_ARG:
                    if j + 1 < len(arg):
                        val = arg[j + 1:]
                    elif i + 1 < n:
                        i += 1
                        val = argv[i]
                    else:
                        die(255, "ssh: option requires an argument -- %s" % c)
                    res.options.append((c, val))
                    break
                if c in SSH_FLAGS:
                    res.flags.add(c)
                    j += 1
                    continue
                die(255, "ssh: unknown option -- %s\nusage: ssh [-46AaCfGgKkMNnqsTtVvXxYy] destination [command]" % c)
            i += 1
            continue
        if res.dest is None:
            res.dest = arg
            i += 1
            continue
        res.command = list(argv[i:])
        break
    return res


def split_dest(dest):
    # type: (str) -> Tuple[Optional[str], str, Optional[str]]
    """``[user@]host`` or ``ssh://[user@]host[:port]`` -> (user, host, port)."""
    port = None
    if dest.startswith("ssh://"):
        dest = dest[6:].rstrip("/")
        if re.search(r":\d+$", dest):
            dest, port = dest.rsplit(":", 1)
    user, sep, host = dest.rpartition("@")
    return (user if sep else None), host, port


def _ssh_g(real, args, dest):
    # type: (str, SshArgs, str) -> Dict[str, str]
    cfg = (args.opt("F") or [None])[0]
    if cfg is None:
        home_cfg = os.path.join(os.environ.get("HOME", "/nonexistent"), ".ssh", "config")
        cfg = home_cfg if os.path.isfile(home_cfg) else "/dev/null"
    cmd = [real, "-G", "-F", cfg]
    for letter, val in args.options:
        if letter not in GFORWARD_SKIP and letter != "F":
            cmd += ["-" + letter, val]
    for flag in sorted(args.flags - GFORWARD_SKIP):
        cmd.append("-" + flag)
    cmd.append(dest)
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=20, check=False)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
        log_event({"event": "exit", "cmd": "ssh", "rc": 255, "result": "config_error", "dest": dest})
        sys.exit(255)
    conf = {}  # type: Dict[str, str]
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        key, _, val = line.partition(" ")
        conf.setdefault(key.lower(), val)
    return conf


def resolve(args):
    # type: (SshArgs) -> Tuple[str, str, List[Tuple[str, str]], str]
    """-> (login user, target host, [(jump user, jump host)...], port). Uses ``ssh -G`` with the
    caller's -F (default $HOME/.ssh/config, else /dev/null) when a real ssh exists, so Host
    blocks, User and ProxyJump from the config apply as they would for the real client."""
    d_user, d_host, d_port = split_dest(args.dest or "")
    local_user = os.environ.get("USER") or pwd.getpwuid(os.getuid()).pw_name
    real = find_real("ssh")
    if real:
        conf = _ssh_g(real, args, args.dest or "")
        user = conf.get("user") or local_user
        host = conf.get("hostname") or d_host
        port = conf.get("port") or "22"
        jumps_raw = conf.get("proxyjump", "")
        if conf.get("proxycommand", "none") not in ("none", ""):
            die(255, "fake ssh: ProxyCommand is not supported (use ProxyJump): %s" % conf["proxycommand"])
    else:
        user = (args.opt("l") or [None])[-1] or d_user or args.ssh_option("User") or local_user
        host = args.ssh_option("Hostname") or d_host
        port = (args.opt("p") or [None])[-1] or d_port or args.ssh_option("Port") or "22"
        jumps_raw = (args.opt("J") or [None])[-1] or args.ssh_option("ProxyJump") or ""
        if d_user and not args.opt("l"):
            user = d_user
    jumps = []  # type: List[Tuple[str, str]]
    if jumps_raw and jumps_raw.lower() != "none":
        for hop in jumps_raw.split(","):
            hop = hop.strip()
            if hop.startswith("ssh://"):
                hop = hop[6:]
            h_user, _, h_host = hop.rpartition("@")
            h_host = re.sub(r":\d+$", "", h_host)
            if not h_user:
                if real:
                    sub = SshArgs()
                    sub.options = [(k, v) for k, v in args.options if k == "F"]
                    h_user = _ssh_g(real, sub, h_host).get("user") or local_user
                else:
                    h_user = local_user
            jumps.append((h_user, h_host))
    return user, host, jumps, port


class Failure(object):
    def __init__(self, index, host, user, kind, is_target, style="channel"):
        # type: (int, str, str, str, bool, str) -> None
        self.index, self.host, self.user, self.kind, self.is_target = index, host, user, kind, is_target
        self.style = style

    def message(self, port):
        # type: (str) -> str
        if self.kind == "throttled":
            # A per-source new-connection rate limit answers with a TCP reset: "Connection refused" on the leg
            # that hit it. Behind a ControlMaster on the jump ("mux") the client sees only the dead forward. A limit
            # that drops the SYN instead ("drop", contract 1.7) reads as a connect timeout on the leg that hit it.
            if self.style == "drop":
                if self.index == 0:
                    msg = "ssh: connect to host %s port %s: Connection timed out" % (self.host, port)
                    return msg if self.is_target else msg + "\nConnection closed by UNKNOWN port 65535"
                return ("channel 0: open failed: connect failed: Connection timed out\nstdio forwarding failed\n"
                        "Connection closed by UNKNOWN port 65535")
            if self.index == 0:
                msg = "ssh: connect to host %s port %s: Connection refused" % (self.host, port)
                return msg if self.is_target else msg + "\nConnection closed by UNKNOWN port 65535"
            if self.style == "mux":
                return ("Stdio forwarding request failed: Session open refused by peer\n"
                        "Connection closed by UNKNOWN port 65535")
            return ("channel 0: open failed: connect failed: Connection refused\nstdio forwarding failed\n"
                    "Connection closed by UNKNOWN port 65535")
        if self.kind == "auth_denied":
            msg = "%s@%s: Permission denied (%s)." % (self.user, self.host, AUTH_METHODS)
            return msg if self.is_target else msg + "\nConnection closed by UNKNOWN port 65535"
        reason = REASONS[self.kind]
        if self.index == 0:
            if self.kind == "dns":
                msg = "ssh: Could not resolve hostname %s: %s" % (self.host, reason)
            else:
                msg = "ssh: connect to host %s port %s: %s" % (self.host, port, reason)
            return msg if self.is_target else msg + "\nConnection closed by UNKNOWN port 65535"
        return ("channel 0: open failed: connect failed: %s\nstdio forwarding failed\n"
                "Connection closed by UNKNOWN port 65535" % reason)


def rate_limited(fleet, host, source):
    # type: (Fleet, Host, str) -> bool
    """Count this connection to ``host`` from ``source`` (the previous hop, or "client") and say whether the
    host's ``rate_limit`` refuses it: refused when ``count`` connections from the same source arrived within the
    last ``window`` seconds, refused ones included (every attempt counts, as with iptables ``recent --update``).
    The state is shared by every fake ssh process: ``ROOT/ratelimit/<host>@<source>``."""
    if host.rate_limit is None:
        return False
    count, window, _style = host.rate_limit
    folder = fleet.root / "ratelimit"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("%s@%s" % (host.fqdn, source))
    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        now = time.time()
        try:
            stamps = [float(x) for x in path.read_text().split()]
        except (OSError, ValueError):
            stamps = []
        recent = [t for t in stamps if t > now - window]
        refused = len(recent) >= count
        path.write_text("".join("%.6f\n" % t for t in recent + [now]))
    return refused


def connect(fleet, user, host_name, jumps):
    # type: (Fleet, str, str, List[Tuple[str, str]]) -> Tuple[Optional[Host], Optional[Failure]]
    chain = list(jumps) + [(user, host_name)]
    prev = None  # type: Optional[Tuple[str, Host]]
    host = None  # type: Optional[Host]
    for index, (hop_user, hop_name) in enumerate(chain):
        is_target = index == len(chain) - 1
        host = fleet.host(hop_name)
        if host is not None and host.connect_delay > 0:
            time.sleep(host.connect_delay)
        kind = None
        if host is None:
            kind = "dns"
        elif host.reach in REASONS:
            kind = host.reach
        elif host.via and not _via_ok(fleet, host, prev):
            kind = "timeout"
        elif rate_limited(fleet, host, prev[1].fqdn if prev else "client"):
            kind = "throttled"
        elif not host.can_login(hop_user):
            kind = "auth_denied"
        if kind:
            style = host.rate_limit[2] if (host is not None and host.rate_limit) else "channel"
            return None, Failure(index, hop_name, hop_user, kind, is_target, style)
        prev = (hop_user, host)
    return host, None


def _via_ok(fleet, host, prev):
    # type: (Fleet, Host, Optional[Tuple[str, Host]]) -> bool
    if prev is None:
        return False
    prev_user, prev_host = prev
    for entry in host.via:
        e_user, sep, e_host = entry.rpartition("@")
        if fleet.host(e_host) is prev_host and (not sep or e_user == prev_user):
            return True
    return False


def _pdeathsig():  # pragma: no cover - runs in the child
    """Linux: the remote command gets SIGHUP when the fake ssh dies (even by SIGKILL), like a
    remote session whose connection drops."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(1, signal.SIGHUP)  # PR_SET_PDEATHSIG
    except Exception:  # noqa: BLE001 - best effort
        pass


def relay(argv, exe, env, cwd, feed_stdin):
    # type: (List[str], str, Dict[str, str], str, bool) -> int
    """Run the "remote" command with pipes and copy stdin/stdout/stderr through, so the caller's
    file descriptors are only held by this process (killing the fake ssh frees the caller)."""
    child = subprocess.Popen(argv, executable=exe, env=env, cwd=cwd,
                             stdin=subprocess.PIPE if feed_stdin else subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             preexec_fn=_pdeathsig if sys.platform.startswith("linux") else None)
    signals_seen = []

    def on_signal(signum, _frame):
        signals_seen.append(signum)
        try:
            child.send_signal(signal.SIGKILL if len(signals_seen) > 1 else signal.SIGHUP)
        except OSError:
            pass

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, on_signal)
    out_fd, err_fd = child.stdout.fileno(), child.stderr.fileno()
    sinks = {out_fd: 1, err_fd: 2}
    open_fds = {out_fd, err_fd}
    for fd in open_fds:
        os.set_blocking(fd, False)
    in_open = feed_stdin
    child_in = child.stdin.fileno() if feed_stdin else None
    if child_in is not None:
        os.set_blocking(child_in, False)
    pending = b""
    while open_fds:
        rlist = list(open_fds)
        if in_open and not pending:
            rlist.append(0)
        wlist = [child_in] if (child_in is not None and pending) else []
        try:
            readable, writable, _ = select.select(rlist, wlist, [], 1.0)
        except InterruptedError:
            continue
        except (OSError, ValueError):
            if not in_open:
                raise
            in_open = False  # our stdin is not selectable (closed): treat it as EOF
            if not pending and child_in is not None:
                child.stdin.close()
                child_in = None
            continue
        for fd in readable:
            if fd == 0:
                try:
                    data = os.read(0, 65536)
                except OSError:
                    data = b""
                if data:
                    pending += data
                else:
                    in_open = False
                    if not pending and child_in is not None:
                        child.stdin.close()
                        child_in = None
                continue
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            if not data:
                open_fds.discard(fd)
                continue
            try:
                os.write(sinks[fd], data)
            except BrokenPipeError:
                on_signal(signal.SIGPIPE, None)
        if writable and child_in is not None:
            try:
                n = os.write(child_in, pending)
                pending = pending[n:]
            except BlockingIOError:
                pass
            except OSError:
                pending = b""
                in_open = False
            if not pending and not in_open and child_in is not None:
                child.stdin.close()
                child_in = None
    rc = child.wait()
    return 255 if rc < 0 else rc


def cmd_ssh(argv):
    # type: (List[str]) -> int
    args = parse_ssh(argv)
    if args.flags & {"G", "V"} or args.opt("Q"):
        real = find_real("ssh")
        if real:
            os.execv(real, [real] + list(argv))
        if "V" in args.flags:
            sys.stderr.write("OpenSSH_8.7p1 (mu2edaq fake), OpenSSL 3.0.7\n")
            return 0
        die(255, "fake ssh: no real ssh for -G/-Q")
    ctl = args.opt("O")
    if ctl:
        sys.stderr.write("Master running (pid=%d)\n" % os.getpid() if ctl[-1] == "check" else "Exit request sent.\n")
        return 0
    if args.opt("W"):
        die(255, "fake ssh: -W (stdio forwarding) is not supported")
    if not args.dest:
        die(255, "usage: ssh [-46AaCfGgKkMNnqsTtVvXxYy] destination [command [argument ...]]")
    start = time.time()
    if not os.environ.get("FAKE_FLEET"):
        _, host, _ = split_dest(args.dest)
        log_event({"event": "exit", "cmd": "ssh", "rc": 255, "result": "dns", "host": host})
        die(255, "ssh: Could not resolve hostname %s: Name or service not known" % host)
    fleet = Fleet(os.environ["FAKE_FLEET"])
    user, host_name, jumps, port = resolve(args)
    host, failure = connect(fleet, user, host_name, jumps)
    record = {"event": "exit", "cmd": "ssh", "user": user, "host": host_name,
              "jumps": ["%s@%s" % j for j in jumps]}
    if failure is not None:
        record.update(rc=255, result=failure.kind, failed_at=failure.host)
        log_event(record)
        die(255, failure.message(port))
    assert host is not None
    record["host"] = host.fqdn
    acct = host.account(user)
    if acct is None:  # can_login() allowed a name with no account (explicit logins list)
        record.update(rc=255, result="auth_denied")
        log_event(record)
        die(255, "%s@%s: Permission denied (%s)." % (user, host_name, AUTH_METHODS))
    fleet.ensure_host(host)
    if host.hang:
        record.update(result="hang")
        log_event(dict(record, event="hang"))
        while True:
            time.sleep(3600)
    if "N" in args.flags:
        record.update(rc=0, result="ok", secs=round(time.time() - start, 3))
        log_event(record)
        return 0
    if posixpath.basename(acct.shell) in ("nologin", "false"):
        record.update(rc=1, result="nologin")
        log_event(record)
        sys.stdout.write("This account is currently not available.\n")
        return 1
    exe = local_shell(acct.shell)
    if exe is None:
        record.update(rc=127, result="no_shell")
        log_event(record)
        die(127, "fake ssh: the login shell %s of %s is not installed here" % (acct.shell, user))
    home = fleet.home_path(host, acct)
    cwd = str(home)
    if not home.is_dir():
        sys.stderr.write("Could not chdir to home directory %s: No such file or directory\n" % home)
        cwd = str(fleet.host_fs(host))
    env = {"HOME": str(home), "USER": acct.name, "LOGNAME": acct.name, "SHELL": acct.shell,
           "PATH": "%s:%s" % (FAKES_BIN, host.path), "TMPDIR": str(fleet.tmp_dir(host)),
           "SSH_CLIENT": "%s 50022 22" % CLIENT_IP, "SSH_CONNECTION": "%s 50022 %s 22" % (CLIENT_IP, host.ip)}
    if "t" in args.flags and os.environ.get("TERM"):
        env["TERM"] = os.environ["TERM"]
    env.update(context_env(fleet, host, acct))
    env.update(host.env)
    base = posixpath.basename(acct.shell)
    if args.command:
        child_argv = [base, "-c", " ".join(args.command)]
    else:
        child_argv = ["-" + base]
    rc = relay(child_argv, exe, env, cwd, feed_stdin="n" not in args.flags)
    record.update(rc=rc, result="ok", secs=round(time.time() - start, 3))
    log_event(record)
    return rc


# --------------------------------------------------------------------------------------------
# runuser
# --------------------------------------------------------------------------------------------

def rewrite_env_command(cmd, ctx):
    # type: (List[str], Dict[str, str]) -> List[str]
    """Keep the fakes and the fleet context alive through ``env -i NAME=VAL... CMD``: prefix the
    fakes directory to a PATH assignment (or add one) and add the context variables."""
    if not cmd or posixpath.basename(cmd[0]) != "env":
        return cmd
    out, i, clears = [cmd[0]], 1, False
    while i < len(cmd) and cmd[i].startswith("-"):
        opt = cmd[i]
        if opt in ("-i", "--ignore-environment", "-"):
            clears = True
        if opt in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") and i + 1 < len(cmd):
            out += [opt, cmd[i + 1]]
            i += 2
            continue
        out.append(opt)
        i += 1
        if opt == "--":
            break
    assigns = []  # type: List[str]
    have = set()
    while i < len(cmd) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", cmd[i]):
        key, _, val = cmd[i].partition("=")
        if key == "PATH" and val.split(":")[0] != str(FAKES_BIN):  # idempotent: runuser, then the env hook
            val = "%s:%s" % (FAKES_BIN, val)
        assigns.append("%s=%s" % (key, val))
        have.add(key)
        i += 1
    if clears:
        if "PATH" not in have:
            assigns.append("PATH=%s:/usr/bin:/bin" % FAKES_BIN)
        for key, val in sorted(ctx.items()):
            if key not in have:
                assigns.append("%s=%s" % (key, val))
    return out + assigns + cmd[i:]


def cmd_runuser(argv):
    # type: (List[str]) -> int
    fleet, host = load_context()
    assert host is not None
    if os.environ.get("FAKE_FLEET_USER", "") != "root":
        die(1, "runuser: may not be used by non-root users")
    user = None  # type: Optional[str]
    with_u = login = False
    command = shell = None  # type: Optional[str]
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-u", "--user") and i + 1 < len(argv):
            user, with_u, i = argv[i + 1], True, i + 2
            continue
        if arg.startswith("--user="):
            user, with_u, i = arg.split("=", 1)[1], True, i + 1
            continue
        if arg in ("-l", "--login", "-"):
            login, i = True, i + 1
            continue
        if arg in ("-c", "--command") and i + 1 < len(argv):
            command, i = argv[i + 1], i + 2
            continue
        if arg.startswith("--command="):
            command, i = arg.split("=", 1)[1], i + 1
            continue
        if arg in ("-s", "--shell") and i + 1 < len(argv):
            shell, i = argv[i + 1], i + 2
            continue
        if arg in ("-g", "--group", "-G", "--supp-group") and i + 1 < len(argv):
            i += 2
            continue
        if arg in ("-m", "-p", "--preserve-environment", "-f", "--fast"):
            i += 1
            continue
        if arg == "--":
            i += 1
            break
        if arg.startswith("-"):
            die(1, "runuser: unrecognized option '%s'" % arg)
        break
    rest = argv[i:]
    if not with_u:
        if not rest:
            die(1, "runuser: no user specified")
        user, rest = rest[0], rest[1:]
    acct = host.account(user or "")
    if acct is None:
        die(1, "runuser: user %s does not exist or the user entry does not contain all the required fields" % user)
    assert acct is not None
    fleet.ensure_host(host)
    home = fleet.home_path(host, acct)
    ctx = context_env(fleet, host, acct)
    ident = {"HOME": str(home), "USER": acct.name, "LOGNAME": acct.name, "SHELL": acct.shell}
    if with_u:
        if not rest:
            die(1, "runuser: no command was specified")
        env = dict(os.environ)
        env.update(ident)
        env.update(ctx)
        cmd = rewrite_env_command(list(rest), ctx)
        exe = shutil.which(cmd[0], path=env.get("PATH")) if "/" not in cmd[0] else cmd[0]
        if not exe:
            die(127, "runuser: failed to execute %s: No such file or directory" % cmd[0])
        os.execve(exe, cmd, env)
    sh = shell or acct.shell
    exe = local_shell(sh)
    if exe is None:
        die(127, "runuser: failed to execute %s: No such file or directory" % sh)
    if login:
        env = {k: v for k, v in os.environ.items() if k == "TERM"}
        env.update(ident)
        env["PATH"] = "%s:%s" % (FAKES_BIN, host.path)
        env.update(ctx)
        if home.is_dir():
            os.chdir(str(home))
    else:
        env = dict(os.environ)
        env.update(ident)
        env.update(ctx)
    child = [("-" if login else "") + posixpath.basename(sh)] + (["-c", command] if command else []) + rest
    os.execve(exe, child, env)
    return 0  # pragma: no cover


def cmd_env(argv):
    # type: (List[str]) -> int
    """tests/fakes/bin/env on a fleet host: env(1) with the fakes first on PATH and the fleet context kept
    through ``env -i`` (the same rewrite as the fake runuser's), then the system env."""
    ctx = {k: v for k, v in os.environ.items() if k.startswith(("SHIM_", "FAKE_"))}
    cmd = rewrite_env_command(["env"] + list(argv), ctx)
    real = "/usr/bin/env" if os.path.exists("/usr/bin/env") else "/bin/env"
    os.execv(real, [real] + cmd[1:])
    return 0  # pragma: no cover


# --------------------------------------------------------------------------------------------
# getent / findmnt / id / stat
# --------------------------------------------------------------------------------------------

def cmd_getent(argv):
    # type: (List[str]) -> int
    fleet, host = load_context()
    assert host is not None
    args = [a for a in argv if not a.startswith("-")]
    if not args:
        die(1, "Usage: getent [OPTION...] database [key ...]")
    db, keys = args[0], args[1:]
    fleet.ensure_host(host)
    accounts = sorted(host.accounts.values(), key=lambda a: (a.uid, a.name))
    if db == "passwd":
        lines = {a.name: a.passwd_line(str(fleet.home_path(host, a))) for a in accounts}
        if not keys:
            print("\n".join(lines[a.name] for a in accounts))
            return 0
        rc = 0
        for key in keys:
            acct = host.account(key)
            if acct is None:
                rc = 2
            else:
                print(lines[acct.name])
        return rc
    if db == "group":
        groups = {}  # type: Dict[str, int]
        for a in accounts:
            groups.setdefault(a.group, a.gid)
        if not keys:
            for name, gid in sorted(groups.items(), key=lambda g: g[1]):
                print("%s:x:%d:" % (name, gid))
            return 0
        rc = 0
        for key in keys:
            hit = [(n, g) for n, g in groups.items() if n == key or str(g) == key]
            if hit:
                print("%s:x:%d:" % hit[0])
            else:
                rc = 2
        return rc
    if db in ("hosts", "ahosts", "ahostsv4"):
        targets = [fleet.host(k) for k in keys] if keys else list(fleet.hosts.values())
        rc = 0
        for key, h in zip(keys or [None] * len(targets), targets):
            if h is None:
                rc = 2
                continue
            print("%-15s %s %s" % (h.ip, h.fqdn, h.short))
        return rc
    die(1, "Unknown database: %s\nTry `getent --help' or `getent --usage' for more information." % db)
    return 1


def cmd_getent_local(argv):
    # type: (List[str]) -> int
    """getent for hosts that have none (macOS), from pwd/grp/socket."""
    args = [a for a in argv if not a.startswith("-")]
    if not args:
        die(1, "Usage: getent [OPTION...] database [key ...]")
    db, keys = args[0], args[1:]

    def pw_line(p):
        return "%s:x:%d:%d:%s:%s:%s" % (p.pw_name, p.pw_uid, p.pw_gid, p.pw_gecos, p.pw_dir, p.pw_shell)

    rc = 0
    if db == "passwd":
        if not keys:
            for p in pwd.getpwall():
                print(pw_line(p))
        for key in keys:
            try:
                print(pw_line(pwd.getpwuid(int(key)) if key.isdigit() else pwd.getpwnam(key)))
            except KeyError:
                rc = 2
        return rc
    if db == "group":
        for key in keys:
            try:
                g = grp.getgrgid(int(key)) if key.isdigit() else grp.getgrnam(key)
                print("%s:x:%d:%s" % (g.gr_name, g.gr_gid, ",".join(g.gr_mem)))
            except KeyError:
                rc = 2
        return rc
    if db in ("hosts", "ahosts", "ahostsv4"):
        for key in keys:
            try:
                print("%-15s %s" % (socket.gethostbyname(key), key))
            except OSError:
                rc = 2
        return rc
    die(1, "Unknown database: %s" % db)
    return 1


FINDMNT_COLUMNS = ("SOURCE", "FSTYPE", "TARGET", "OPTIONS", "FSROOT")


def cmd_findmnt(argv):
    # type: (List[str]) -> int
    fleet, host = load_context()
    assert host is not None
    fleet.ensure_host(host)
    headings, columns, target, mountpoint = True, ["TARGET", "SOURCE", "FSTYPE", "OPTIONS"], None, None
    i = 0
    while i < len(argv):
        arg = argv[i]
        takes = {"-o": "o", "--output": "o", "-T": "T", "--target": "T", "-M": "M", "--mountpoint": "M"}
        if arg in takes and i + 1 < len(argv):
            key, val = takes[arg], argv[i + 1]
            i += 2
        elif arg.startswith("--") and "=" in arg:
            name, val = arg.split("=", 1)
            key = {"--output": "o", "--target": "T", "--mountpoint": "M"}.get(name, "")
            i += 1
        elif arg in ("-n", "--noheadings"):
            headings = False
            i += 1
            continue
        elif arg.startswith("-") and not arg.startswith("--") and len(arg) > 1:
            key = val = ""
            letters = arg[1:]
            for j, c in enumerate(letters):
                if c == "n":
                    headings = False
                elif c in "oTM":
                    key = c
                    val = letters[j + 1:] or (argv[i + 1] if i + 1 < len(argv) else "")
                    if not letters[j + 1:]:
                        i += 1
                    break
            i += 1
        elif arg.startswith("-"):
            i += 1
            continue
        else:
            key, val = "T", arg
            i += 1
        if key == "o":
            columns = [c.strip().upper() for c in val.split(",") if c.strip()]
        elif key == "T":
            target = val
        elif key == "M":
            mountpoint = val
    for col in columns:
        if col not in FINDMNT_COLUMNS:
            die(1, "findmnt: unknown column: %s" % col)
    rows = []  # type: List[Tuple[Path, FS]]
    if target is not None:
        rows = [fleet.mount_for(host, target)]
    else:
        rows = list(reversed(fleet.mounts(host)))
        if mountpoint is not None:
            rows = [r for r in rows if _real(str(r[0])) == _real(mountpoint)]
    if not rows:
        return 1

    def value(col, path, fs):
        return {"SOURCE": fs.source, "FSTYPE": fs.fstype, "TARGET": str(path),
                "OPTIONS": "rw,relatime", "FSROOT": "/"}[col]

    if headings:
        print(" ".join(columns))
    for path, fs in rows:
        print(" ".join(value(c, path, fs) for c in columns))
    return 0


def _id_flags(argv):
    # type: (List[str]) -> Tuple[str, bool, Optional[str]]
    want, names, operand = "", False, None
    for arg in argv:
        if arg in ("--user", "--group", "--groups"):
            want = {"--user": "u", "--group": "g", "--groups": "G"}[arg]
        elif arg == "--name":
            names = True
        elif arg.startswith("-") and not arg.startswith("--"):
            for c in arg[1:]:
                if c in "ugG":
                    want = c
                elif c == "n":
                    names = True
        elif not arg.startswith("-"):
            operand = arg
    return want, names, operand


def cmd_id(argv):
    # type: (List[str]) -> int
    fleet, host = load_context()
    assert host is not None
    want, names, operand = _id_flags(argv)
    acct = host.account(operand or os.environ.get("FAKE_FLEET_USER", "root"))
    if acct is None:
        die(1, "id: '%s': no such user" % operand)
    assert acct is not None
    if want == "u":
        print(acct.name if names else acct.uid)
    elif want in ("g", "G"):
        print(acct.group if names else acct.gid)
    else:
        print("uid=%d(%s) gid=%d(%s) groups=%d(%s)" % (acct.uid, acct.name, acct.gid, acct.group, acct.gid, acct.group))
    return 0


_FS_TYPE_NAMES = {"nfs": "nfs", "nfs4": "nfs", "xfs": "xfs", "ext4": "ext2/ext3", "ext3": "ext2/ext3",
                  "ext2": "ext2/ext3", "tmpfs": "tmpfs", "btrfs": "btrfs", "autofs": "autofs"}


def _file_type(mode, size):
    # type: (int, int) -> str
    if statmod.S_ISDIR(mode):
        return "directory"
    if statmod.S_ISREG(mode):
        return "regular file" if size else "regular empty file"
    if statmod.S_ISLNK(mode):
        return "symbolic link"
    if statmod.S_ISFIFO(mode):
        return "fifo"
    if statmod.S_ISSOCK(mode):
        return "socket"
    if statmod.S_ISCHR(mode):
        return "character special file"
    if statmod.S_ISBLK(mode):
        return "block special file"
    return "weird file"


def _human_time(t):
    # type: (float) -> str
    whole = int(t)
    frac = int(round((t - whole) * 1e9))
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(whole)) + ".%09d " % frac + time.strftime("%z", time.localtime(whole))


def _unescape(fmt):
    # type: (str) -> str
    return re.sub(r"\\(x[0-9a-fA-F]{1,2}|[0-7]{1,3}|.)", _unescape_one, fmt)


def _unescape_one(m):
    # type: (re.Match) -> str
    s = m.group(1)
    table = {"n": "\n", "t": "\t", "\\": "\\", '"': '"', "a": "\a", "b": "\b", "f": "\f", "r": "\r",
             "v": "\v", "e": "\x1b"}
    if s[0] == "x":
        return chr(int(s[1:], 16))
    if s[0] in "01234567":
        return chr(int(s, 8))
    return table.get(s, "\\" + s)


def cmd_stat(argv):
    # type: (List[str]) -> int
    """GNU stat -c/--format/--printf/-t/-f, with fleet owners and inodes for account homes."""
    fleet, host = load_context()
    assert host is not None
    follow, fsmode, fmt, printf, terse, files = False, False, None, False, False, []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-c", "--format") and i + 1 < len(argv):
            fmt, i = argv[i + 1], i + 2
            continue
        if arg.startswith("--format="):
            fmt = arg.split("=", 1)[1]
        elif arg.startswith("--printf="):
            fmt, printf = arg.split("=", 1)[1], True
        elif arg == "--printf" and i + 1 < len(argv):
            fmt, printf, i = argv[i + 1], True, i + 2
            continue
        elif arg in ("-L", "--dereference"):
            follow = True
        elif arg in ("-f", "--file-system"):
            fsmode = True
        elif arg in ("-t", "--terse"):
            terse = True
        elif arg.startswith("-") and len(arg) > 1 and not arg.startswith("--"):
            letters = arg[1:]
            for j, c in enumerate(letters):
                if c == "L":
                    follow = True
                elif c == "f":
                    fsmode = True
                elif c == "t":
                    terse = True
                elif c == "c":
                    fmt = letters[j + 1:] or (argv[i + 1] if i + 1 < len(argv) else "")
                    if not letters[j + 1:]:
                        i += 1
                    break
        else:
            files.append(arg)
        i += 1
    if not files:
        die(1, "stat: missing operand\nTry 'stat --help' for more information.")
    if fmt is None:
        if terse:
            fmt = "%n %l %s %f %b %c %d" if fsmode else "%n %s %b %f %u %g %D %i %h %t %T %X %Y %Z %W %o"
        elif fsmode:
            fmt = "  File: \"%n\"\n    ID: %i Namelen: %l     Type: %T"
        else:
            fmt = ("  File: %n\n  Size: %s\tBlocks: %b\tIO Block: %o   %F\nDevice: %Dh/%dd\tInode: %i\t"
                   "Links: %h\nAccess: (%a/%A)  Uid: (%u/%U)   Gid: (%g/%G)\nAccess: %x\nModify: %y\n"
                   "Change: %z\n Birth: %w")
    if printf:
        fmt = _unescape(fmt)
    rc = 0
    by_uid = {a.uid: a.name for a in host.accounts.values()}
    by_gid = {a.gid: a.group for a in host.accounts.values()}
    for name in files:
        try:
            st = os.stat(name) if (follow or fsmode) else os.lstat(name)
        except OSError as exc:
            sys.stderr.write("stat: cannot statx '%s': %s\n" % (name, exc.strerror))
            rc = 1
            continue
        uid, gid, inode = st.st_uid, st.st_gid, st.st_ino
        owner = fleet.account_for_path(host, name)
        if uid == os.getuid():
            if owner is not None:
                acct, is_home = owner
                uid, gid = acct.uid, acct.gid
                if is_home:
                    if acct.fs.inode is not None:
                        inode = acct.fs.inode
                    if acct.owner is not None:
                        o = host.account(acct.owner)
                        uid = o.uid if o is not None else (int(acct.owner) if acct.owner.isdigit() else 0)
                        gid = o.gid if o is not None else gid
            else:
                cur = host.account(os.environ.get("FAKE_FLEET_USER", "root"))
                if cur is not None:
                    uid, gid = cur.uid, cur.gid
        mount_path, fs = fleet.mount_for(host, name)

        def uname(u):
            if u in by_uid:
                return by_uid[u]
            try:
                return pwd.getpwuid(u).pw_name
            except KeyError:
                return "UNKNOWN"

        def gname(g):
            if g in by_gid:
                return by_gid[g]
            try:
                return grp.getgrgid(g).gr_name
            except KeyError:
                return "UNKNOWN"

        if fsmode:
            vfs = os.statvfs(name)
            values = {"a": vfs.f_bavail, "b": vfs.f_blocks, "c": vfs.f_files, "d": vfs.f_ffree,
                      "f": vfs.f_bfree, "i": "%x" % (zlib.crc32(str(mount_path).encode()) & 0xffffffff),
                      "l": vfs.f_namemax, "n": name, "s": vfs.f_bsize, "S": vfs.f_frsize,
                      "t": "0", "T": _FS_TYPE_NAMES.get(fs.fstype, fs.fstype)}
        else:
            target = ""
            if statmod.S_ISLNK(st.st_mode):
                try:
                    target = " -> '%s'" % os.readlink(name)
                except OSError:
                    pass
            values = {"a": format(st.st_mode & 0o7777, "o"), "A": statmod.filemode(st.st_mode),
                      "b": getattr(st, "st_blocks", 0), "B": 512, "d": st.st_dev, "D": "%x" % st.st_dev,
                      "f": "%x" % st.st_mode, "F": _file_type(st.st_mode, st.st_size), "g": gid,
                      "G": gname(gid), "h": st.st_nlink, "i": inode, "m": str(mount_path), "n": name,
                      "N": "'%s'%s" % (name, target), "o": getattr(st, "st_blksize", 4096),
                      "s": st.st_size, "t": "0", "T": "0", "u": uid, "U": uname(uid),
                      "w": "-", "W": "0", "x": _human_time(st.st_atime), "X": int(st.st_atime),
                      "y": _human_time(st.st_mtime), "Y": int(st.st_mtime), "z": _human_time(st.st_ctime),
                      "Z": int(st.st_ctime)}
        out = re.sub(r"%(.)", lambda m: "%" if m.group(1) == "%" else str(values.get(m.group(1), "?")), fmt)
        sys.stdout.write(out if printf else out + "\n")
    return rc


# --------------------------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------------------------

COMMANDS = {"ssh": cmd_ssh, "runuser": cmd_runuser, "env": cmd_env, "getent": cmd_getent,
            "getent-local": cmd_getent_local, "findmnt": cmd_findmnt, "stat": cmd_stat, "id": cmd_id}


def main(argv):
    # type: (List[str]) -> int
    if not argv:
        die(2, "usage: fakefleet.py {%s|sandbox-home FLEET HOST ACCOUNT} ARGS..." % "|".join(sorted(COMMANDS)))
    command, args = argv[0], list(argv[1:])
    try:
        if command == "sandbox-home":
            if len(args) != 3:
                die(2, "usage: fakefleet.py sandbox-home FLEET HOST ACCOUNT")
            fleet = Fleet(args[0])
            host = fleet.require_host(args[1])
            acct = host.account(args[2])
            if acct is None:
                die(1, "fakefleet: no account %s on %s" % (args[2], host.fqdn))
            fleet.ensure_host(host)
            print(fleet.home_path(host, acct))
            return 0
        if command not in COMMANDS:
            die(2, "fakefleet: unknown command %s" % command)
        return COMMANDS[command](args)
    except FleetError as exc:
        die(2, str(exc))
    return 2  # pragma: no cover


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
