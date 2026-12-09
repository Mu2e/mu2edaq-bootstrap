"""Per-run ssh client configuration and command lines (INTERFACES section 14.3, DESIGN C.0).

Every fleet session is ``ssh -F <run_dir>/ssh_config [-J <jump_user>@<jump>] <login>@<host> 'exec /bin/sh -s'``.
With ``-F`` OpenSSH reads neither ``~/.ssh/config`` nor ``/etc/ssh/ssh_config``, so the generated file is the
whole client configuration, and OpenSSH passes the same ``-F`` to the ProxyJump hop (verified with OpenSSH 9.9p1
on EL9 and 10.5p1 on macOS: ``Setting implicit ProxyCommand from ProxyJump: ssh -l <user> -F <cfg> -W ...``).

The file holds, in this order (``ssh_config`` uses the first value obtained for each keyword):

1. one ``Host`` block listing every jump host of the inventory, with ``ControlMaster auto``,
   ``ControlPath <control_dir>/%C`` and ``ControlPersist 120``: one master connection per (jump host, jump user)
   is shared by every session through that gateway, which keeps new connections well inside sshd's default
   ``MaxStartups 10:30:100`` on the gateways shifters share;
2. ``Host *`` with the GSSAPI-only options ported from trigger-cluster ``verify_mc1_access.py``: ``BatchMode yes``,
   ``PreferredAuthentications gssapi-with-mic``, ``GSSAPIAuthentication yes``, ``GSSAPIDelegateCredentials no``
   (never delegate the operator's ticket), ``PubkeyAuthentication no``, ``PasswordAuthentication no``,
   ``KbdInteractiveAuthentication no``, ``StrictHostKeyChecking accept-new``, ``UserKnownHostsFile
   ~/.ssh/known_hosts``, ``ServerAliveInterval 15``, ``ConnectTimeout <settings.connect_timeout>``, plus
   ``ControlMaster no`` (no multiplexing for targets), ``RequestTTY no`` and ``LogLevel INFO``.

``LogLevel INFO`` is deliberate: OpenSSH reports a dead ProxyJump hop as ``Connection closed by UNKNOWN port
65535`` through ``logdie()`` at INFO level, and ``classify`` relies on that line to tell a failed jump from a
failed target. ``LogLevel ERROR`` would hide it.

**Direct sessions never share a master** (contract 1.7). A direct session to a jump host matches the jump
block, and its ``%C`` (a hash of local host, host, port and user) is the same as that of the ProxyJump hop
``ssh -l <jump user> -F <cfg> -W ... <jump>``, so with ``ControlMaster auto`` it attached to the hop's master
(or became one). A ControlMaster client logs nothing at INFO when its master dies (OpenSSH's "Control master
terminated unexpectedly" is a ``debug2`` message), and a ``ControlPersist`` master detaches with its stderr on
``/dev/null``: the live probe of g2gateway01 on 2026-12-09 ended with ssh exit 255 after 33 s and an *empty*
stderr. :func:`ssh_argv` therefore gives every direct session ``-o ControlPath=none``; the hops of jumped sessions
still share one master per (jump host, jump user).

:class:`MasterProbe` tells whether a live master exists for a (jump host, jump user) hop: ``ssh -G`` (no
connection) gives the expanded ``ControlPath``, and a Unix-socket ``connect()`` to it shows whether a master
listens. The executor's pacer counts a jumped session as a new connection to its jump host only when there is
none (contract 1.7).

``control_dir`` (default ``~/.cache/mu2edaq-bootstrap/cm``) is created with mode 0700 and written to the file as
an absolute path. A Unix socket path must fit ``sun_path`` (104 bytes on macOS/BSD, 108 on Linux), and OpenSSH
binds the master at ``<path>.<16 random characters>`` before renaming it, so the directory may be at most 45
(macOS) or 49 (Linux) characters long; a longer one is refused with :class:`SshConfigError` instead of failing at
connect time. Because OpenSSH pastes the ``-F`` path unquoted into the jump's ProxyCommand, the run directory's
path must not contain spaces or shell metacharacters.
"""

from __future__ import annotations

import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from .inventory import Host, Inventory

__all__ = [
    "CONFIG_NAME",
    "DEFAULT_CONTROL_DIR",
    "DIRECT_OPTIONS",
    "JUMP_OPTIONS",
    "MasterProbe",
    "REMOTE_COMMAND",
    "SSH_OPTIONS",
    "SshConfigError",
    "control_dir",
    "render_ssh_config",
    "ssh_argv",
    "write_ssh_config",
]

#: File name of the per-run configuration inside the run directory.
CONFIG_NAME = "ssh_config"
#: Default ``ControlPath`` directory (``settings.control_dir`` overrides it).
DEFAULT_CONTROL_DIR = "~/.cache/mu2edaq-bootstrap/cm"
#: The only remote command the fleet tools run: a POSIX sh reading its payload from stdin.
REMOTE_COMMAND = "exec /bin/sh -s"

#: Options for every host, in file order. ``ConnectTimeout`` is appended from the settings.
SSH_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("BatchMode", "yes"),
    ("PreferredAuthentications", "gssapi-with-mic"),
    ("GSSAPIAuthentication", "yes"),
    ("GSSAPIDelegateCredentials", "no"),
    ("PubkeyAuthentication", "no"),
    ("PasswordAuthentication", "no"),
    ("KbdInteractiveAuthentication", "no"),
    ("StrictHostKeyChecking", "accept-new"),
    ("UserKnownHostsFile", "~/.ssh/known_hosts"),
    ("ServerAliveInterval", "15"),
)
#: Options for jump hosts only, in file order; the ``ControlPath`` value is ``<control_dir>/%C``.
JUMP_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("ControlMaster", "auto"),
    ("ControlPath", "<control_dir>/%C"),
    ("ControlPersist", "120"),
)
#: Options for every host, after ``ConnectTimeout``: no multiplexing for targets, no pty, INFO-level messages.
TAIL_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("ControlMaster", "no"),
    ("RequestTTY", "no"),
    ("LogLevel", "INFO"),
)

#: Command-line options of every direct session (no ``-J``): never attach to, or become, a ControlMaster.
DIRECT_OPTIONS: Tuple[str, ...] = ("-o", "ControlPath=none")

_SAFE_PATH_RE = re.compile(r"[A-Za-z0-9._/@+,:=-]+")
_LOGIN_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
# len(dir) + len("/") + 40 (%C, a SHA-1 hex digest) + 17 (".XXXXXXXXXXXXXXXX" bind suffix) + NUL <= sun_path
_SOCKET_OVERHEAD = 1 + 40 + 17 + 1


class SshConfigError(ValueError):
    """The ssh configuration or a command line cannot be built safely."""


def control_dir(settings: object) -> Path:
    """The absolute ControlPath directory: ``settings.control_dir`` (``~`` expanded) or the default."""
    raw = getattr(settings, "control_dir", None) or DEFAULT_CONTROL_DIR
    return Path(os.path.abspath(os.path.expanduser(str(raw))))


def render_ssh_config(jumps: Iterable[str], control_path_dir: Path, connect_timeout: int) -> str:
    """Return the text of the per-run ssh configuration (see the module documentation)."""
    timeout = _connect_timeout(connect_timeout)
    jump_hosts = sorted(set(jumps))
    for host in jump_hosts:
        _check_host(host)
    control_path = str(control_path_dir).replace("%", "%%") + "/%C"
    lines = [
        "# mu2edaq-bootstrap per-run ssh configuration (generated by sshcmd.write_ssh_config; do not edit).",
        "# Used only as 'ssh -F <this file>': ~/.ssh/config and /etc/ssh/ssh_config are not read, and",
        "# OpenSSH passes the same -F to the ProxyJump hop. GSSAPI only; the operator's ticket is never delegated.",
        "",
    ]
    if jump_hosts:
        lines.append("# Jump hosts: one shared master connection per (jump host, jump user).")
        lines.append("Host " + " ".join(jump_hosts))
        for key, value in JUMP_OPTIONS:
            lines.append("    %s %s" % (key, control_path if key == "ControlPath" else value))
        lines.append("")
    lines.append("Host *")
    lines.extend("    %s %s" % (key, value) for key, value in SSH_OPTIONS)
    lines.append("    ConnectTimeout %d" % timeout)
    lines.extend("    %s %s" % (key, value) for key, value in TAIL_OPTIONS)
    return "\n".join(lines) + "\n"


def write_ssh_config(run_dir: Path, inv: Inventory, settings: object) -> Path:
    """Write ``<run_dir>/ssh_config`` (mode 0600) for the inventory's jump hosts and return its path.

    Reads ``settings.connect_timeout`` (default 15) and ``settings.control_dir``. Creates ``run_dir`` (0700) and
    the control directory (0700) when missing.

    :raises SshConfigError: for an unsafe run-directory path, an over-long or foreign control directory, or an
        invalid timeout.
    """
    run_dir = Path(os.path.abspath(str(run_dir)))
    cfg = run_dir / CONFIG_NAME
    _check_cfg_path(cfg)
    cdir = control_dir(settings)
    limit = 104 if sys.platform == "darwin" or "bsd" in sys.platform else 108
    if len(str(cdir)) + _SOCKET_OVERHEAD > limit:
        raise SshConfigError(
            "control directory %s is too long for a Unix socket path (at most %d characters here); "
            "set MU2EDAQ_DOTFILES_CONTROL_DIR to a shorter directory" % (cdir, limit - _SOCKET_OVERHEAD)
        )
    _private_dir(run_dir)
    _private_dir(cdir)
    text = render_ssh_config(inv.jumps, cdir, getattr(settings, "connect_timeout", 15))
    tmp = cfg.with_name(".%s.%d.tmp" % (CONFIG_NAME, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(str(tmp), 0o600)
        os.replace(str(tmp), str(cfg))
    except BaseException:
        try:
            os.unlink(str(tmp))
        except OSError:
            pass
        raise
    return cfg


def ssh_argv(
    cfg: Path,
    host: Host,
    login: str,
    jump_user: Optional[str],
    remote_cmd: str = REMOTE_COMMAND,
) -> List[str]:
    """Build ``ssh -F <cfg> [-J [<jump_user>@]<jump> | -o ControlPath=none] [-p <port>] <login>@<fqdn> <remote_cmd>``.

    ``-J`` is added only when ``host.jump`` is set. With ``jump_user`` ``None`` the jump hop logs in with
    OpenSSH's default user; the fleet tools always pass the fleet.yaml jump account. A direct session (no jump)
    gets :data:`DIRECT_OPTIONS` (``-o ControlPath=none``, contract 1.7): it never shares a jump host's master, so
    every error it meets is printed by this ssh. ``-p`` is added only for a port other than 22. Hostnames,
    logins and the config path are validated, so no inventory value can be mistaken for an ssh option.

    :raises SshConfigError: on an invalid login, jump user, hostname or config path.
    """
    cfg_text = str(cfg)
    _check_cfg_path(Path(cfg_text))
    _check_login(login, "login")
    _check_host(host.fqdn)
    argv = ["ssh", "-F", cfg_text]
    if host.jump:
        _check_host(host.jump)
        if jump_user:
            _check_login(jump_user, "jump user")
            argv += ["-J", "%s@%s" % (jump_user, host.jump)]
        else:
            argv += ["-J", host.jump]
    else:
        argv += list(DIRECT_OPTIONS)
    if host.port and host.port != 22:
        argv += ["-p", str(int(host.port))]
    argv += ["%s@%s" % (login, host.fqdn), remote_cmd]
    return argv


class MasterProbe(object):
    """Whether a live ControlMaster exists for a (jump host, jump user) hop of a run's ssh configuration.

    :meth:`alive` resolves the hop's ``ControlPath`` once per run with ``ssh -G -F <cfg> [-l <user>] <jump>``
    (which reads the configuration and makes no connection), then tries a Unix-socket ``connect()`` to it: a
    master that listens accepts it (and drops the client that sends no hello). The answer is cached for ``ttl``
    seconds, so a scheduler that asks on every pass does not knock on the master each time. Anything that goes
    wrong (no ssh, ``ControlPath none``, no socket, a stale socket file) means "no live master", the conservative
    answer for pacing: the session counts as a new connection to the jump host.

    :param cfg: the run's ssh_config (``write_ssh_config``).
    :param ssh: the ssh client to ask for ``-G``.
    :param clock: monotonic seconds (tests inject one).
    """

    def __init__(self, cfg: Path, ssh: str = "ssh", ttl: float = 1.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.cfg = str(cfg)
        self.ssh = ssh
        self.ttl = float(ttl)
        self.clock = clock
        self._paths: Dict[Tuple[str, Optional[str]], Optional[str]] = {}
        self._seen: Dict[Tuple[str, Optional[str]], Tuple[float, bool]] = {}
        self._lock = threading.Lock()

    def control_path(self, jump: str, user: Optional[str]) -> Optional[str]:
        """The expanded ``ControlPath`` of the hop (``None``: no multiplexing, or ssh could not tell)."""
        key = (jump, user)
        with self._lock:
            if key in self._paths:
                return self._paths[key]
        path: Optional[str] = None
        try:
            _check_host(jump)
            argv = [self.ssh, "-G", "-F", self.cfg]
            if user:
                _check_login(user, "jump user")
                argv += ["-l", user]
            proc = subprocess.run(argv + [jump], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=10, check=False)
            if proc.returncode == 0:
                for line in proc.stdout.decode("utf-8", "replace").splitlines():
                    word, _sep, value = line.partition(" ")
                    if word.lower() == "controlpath" and value.strip() and value.strip().lower() != "none":
                        path = value.strip()
                        break
        except (OSError, ValueError, subprocess.SubprocessError):
            path = None
        with self._lock:
            self._paths[key] = path
        return path

    def alive(self, jump: str, user: Optional[str]) -> bool:
        """True when a master for (``jump``, ``user``) accepts a connection on its control socket now."""
        key = (jump, user)
        now = self.clock()
        with self._lock:
            seen = self._seen.get(key)
            if seen is not None and now - seen[0] < self.ttl:
                return seen[1]
        path = self.control_path(jump, user)
        live = False
        if path:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(0.5)
            try:
                sock.connect(path)
                live = True
            except OSError:
                live = False
            finally:
                sock.close()
        with self._lock:
            self._seen[key] = (now, live)
        return live


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
def _connect_timeout(value: object) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise SshConfigError("connect_timeout must be an integer number of seconds, got %r" % (value,)) from None
    if isinstance(value, bool) or not 1 <= number <= 600:
        raise SshConfigError("connect_timeout must be between 1 and 600 seconds, got %r" % (value,))
    return number


def _check_cfg_path(cfg: Path) -> None:
    if not _SAFE_PATH_RE.fullmatch(str(cfg)):
        raise SshConfigError(
            "ssh config path %r contains characters OpenSSH would mangle in the ProxyJump command "
            "(spaces or shell metacharacters); use a run directory with a plain path" % (str(cfg),)
        )


def _check_login(login: object, label: str) -> None:
    if not isinstance(login, str) or not _LOGIN_RE.fullmatch(login):
        raise SshConfigError("invalid %s %r" % (label, login))


def _check_host(host: object) -> None:
    if not isinstance(host, str) or not _HOST_RE.fullmatch(host) or ".." in host:
        raise SshConfigError("invalid hostname %r" % (host,))


def _private_dir(path: Path) -> None:
    """Create ``path`` (0700) if missing; refuse a symlink or a directory owned by someone else."""
    os.makedirs(str(path), mode=0o700, exist_ok=True)
    info = os.lstat(str(path))
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise SshConfigError("%s is not a plain directory" % path)
    if info.st_uid != os.getuid():
        raise SshConfigError("%s is owned by uid %d, not by this user" % (path, info.st_uid))
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.chmod(str(path), 0o700)
