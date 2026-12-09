"""Installed-home builder and shell runners (docs/INTERFACES.md section 15; owner: stream E).

Binding API (section 15)::

    make_installed_home(tmp_path, repo_root, account="mu2etest", release_id="test") -> Path
    run_shell(kind, home, cmd=None, interactive=False, login=False, env=None, stdin=b"", timeout=10)
        -> Result(rc, out, err, secs)
    run_pty(kind, home, script, env=None, timeout=20) -> Transcript

``run_pty`` also takes the keyword-only extension ``login=False`` (a login shell on the pty, needed
for the login-only banner); every call written against section 15 behaves exactly as specified.

Everything else in this module (``find_bash``, ``shell_env``, ``write_manifest``,
``check_manifest``, ``strip_ansi`` ...) is a supporting helper that tests may also use.
Python 3.9 compatible, standard library only.
"""

import codecs
import errno
import fcntl
import functools
import hashlib
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple, Union

# --------------------------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------------------------

#: Shell kinds accepted by run_shell / run_pty.
SHELL_KINDS = ("bash", "sh", "posix", "dash", "tcsh")

#: PATH given to every shell unless the caller's ``env`` provides one (shim_env puts the fakes first).
BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

#: First line of every stub (INTERFACES section 3).
STUB_HEADER = "# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/"

#: Repo ``home/<name>`` -> installed path relative to $HOME (INTERFACES section 2, stub API 1).
STUB_MAP = (
    ("bashrc", ".bashrc"),
    ("bash_profile", ".bash_profile"),
    ("bash_logout", ".bash_logout"),
    ("profile", ".profile"),
    ("cshrc", ".cshrc"),
    ("login", ".login"),
    ("logout", ".logout"),
    ("gitconfig.in", ".gitconfig"),
    ("ssh_config.in", ".ssh/config"),
)

#: Installed path -> mode (INTERFACES section 2).
STUB_MODES = {".ssh/config": 0o600}

#: User-owned companions created empty, only if absent, when their managed file is installed.
LOCAL_COMPANIONS = ((".gitconfig", ".gitconfig.local", 0o644), (".ssh/config", ".ssh/config.local", 0o600))

#: Release files written by the harness (not copied from runtime/).
INSTALLED_FILES = ("INSTALLED.sh", "INSTALLED.csh", "INSTALLED.json")

#: Keys of INSTALLED.* in order (INTERFACES section 9.2).
INSTALLED_KEYS = ("VERSION", "COMMIT", "RELEASE_ID", "INSTALLED_AT", "INSTALLED_BY", "ACCOUNT",
                  "HOST_CLASS", "STUB_API", "SIGNER_FPR", "DEPLOY_RUN")

#: Never covered by MANIFEST (section 9.1); it carries manifest_sha256 instead (section 9.2).
MANIFEST_EXCLUDED = ("INSTALLED.json",)

#: Host class the harness pretends to install for (selects ssh fragments, recorded in INSTALLED.*).
DEFAULT_HOST_CLASS = "mc2"

#: Fixed commit recorded for harness releases (they are not built from a tag).
HARNESS_COMMIT = "0" * 40

#: Charset of managed relative paths (INTERFACES section 0).
MANAGED_PATH_RE = re.compile(r"^[A-Za-z0-9._/@+-]+$")
RELEASE_ID_RE = re.compile(r"^[A-Za-z0-9._@+-]+$")

#: Directories of a release that the integrity check scans for unexpected files (section 9.1).
SCANNED_RELEASE_DIRS = ("sh.d", "csh.d", "functions.d", "host.d", "account.d", "init", "lib", "libexec", "bin")

#: Working-tree debris never copied into a release.
_JUNK_NAMES = {".DS_Store", "__pycache__", ".git", ".gitkeep"}
_JUNK_SUFFIXES = ("~", ".pyc", ".pyo", ".swp", ".swo", ".orig", ".rej")

_ENV_TOKENS = (b"@ID@", b"@RT@", b"@HOME@")


# --------------------------------------------------------------------------------------------
# Results and errors
# --------------------------------------------------------------------------------------------

class Result(NamedTuple):
    """Outcome of run_shell: exit status, decoded stdout/stderr, wall-clock seconds."""

    rc: int
    out: str
    err: str
    secs: float


class ShellTimeout(AssertionError):
    """run_shell exceeded its timeout. ``.result`` holds the partial output (rc is -9)."""

    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


class ShellUnavailable(RuntimeError):
    """A shell kind is required (MU2EDAQ_TEST_REQUIRE_SHELLS) but is not installed."""


class PtyTimeout(AssertionError):
    """A run_pty step did not see its expected output in time (or the shell exited first)."""

    def __init__(self, message, transcript):
        super().__init__(message)
        self.transcript = transcript


class Transcript(str):
    """Text seen on the pty, with ANSI escapes stripped and CR/LF normalised.

    Attributes: ``raw`` (decoded, unmodified output), ``rc`` (exit status, or None if the shell
    was still running when the harness killed it), ``secs`` (wall-clock seconds).
    """

    raw = ""
    rc = None  # type: Optional[int]
    secs = 0.0


class ShellKind(str):
    """A run_shell kind name that also carries the interpreter it resolves to.

    ``ShellKind("bash", "/usr/bin/bash", (5, 1, 8))`` compares equal to ``"bash"`` and can be passed
    as ``kind`` to run_shell / run_pty.
    """

    path = ""
    version = ()  # type: Tuple[int, ...]

    def __new__(cls, kind, path="", version=()):
        obj = str.__new__(cls, kind)
        obj.path = path
        obj.version = tuple(version)
        return obj


# --------------------------------------------------------------------------------------------
# Generic file helpers
# --------------------------------------------------------------------------------------------

def sha256_file(path):
    # type: (Union[str, Path]) -> str
    """Hex sha256 of a file's bytes."""
    h = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def render_bytes(data, rt, home):
    # type: (bytes, Union[str, Path], Union[str, Path]) -> bytes
    """Replace the @ID@ (the base name of ``rt``), @RT@ and @HOME@ tokens (INTERFACES section 2;
    contract 1.4: the drivers carry only @ID@ and build $HOME/.mu2edaq/releases/<id>)."""
    return (data.replace(b"@ID@", os.fsencode(Path(str(rt)).name))
            .replace(b"@RT@", os.fsencode(str(rt))).replace(b"@HOME@", os.fsencode(str(home))))


def _write_bytes(path, data, mode):
    # type: (Path, bytes, int) -> None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-harness")
    with open(str(tmp), "wb") as fh:
        fh.write(data)
    os.chmod(str(tmp), mode)
    os.replace(str(tmp), str(path))


def _is_junk(name):
    # type: (str) -> bool
    return name in _JUNK_NAMES or name.startswith(".#") or name.endswith(_JUNK_SUFFIXES)


def _tree_files(top):
    # type: (Path) -> List[Path]
    """Regular files under ``top`` (symlinks followed), sorted, skipping working-tree debris."""
    found = []  # type: List[Path]
    if not top.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(str(top), followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if not _is_junk(d))
        for name in sorted(filenames):
            if _is_junk(name):
                continue
            path = Path(dirpath) / name
            if path.is_file():
                found.append(path)
    return found


def _check_managed(rel):
    # type: (str) -> str
    if not MANAGED_PATH_RE.match(rel) or "/../" in "/" + rel + "/" or rel.startswith("/"):
        raise ValueError("managed path %r is outside the INTERFACES section 0 charset "
                         "[A-Za-z0-9._/@+-]" % rel)
    return rel


def _utc_compact(epoch=None):
    # type: (Optional[float]) -> str
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(epoch))


def _utc_iso(epoch=None):
    # type: (Optional[float]) -> str
    """INSTALLED_AT format (section 9.2): ISO-8601 UTC, e.g. 2026-12-08T15:04:05Z."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


# --------------------------------------------------------------------------------------------
# make_installed_home
# --------------------------------------------------------------------------------------------

def make_installed_home(tmp_path, repo_root, account="mu2etest", release_id="test"):
    # type: (Union[str, Path], Union[str, Path], str, str) -> Path
    """Build an installed account home without the installer (INTERFACES section 15).

    Layout (``H = tmp_path/home/<account>``; an existing H is kept and its other content preserved):

    * ``H/.mu2edaq/releases/<release_id>/`` gets a copy of ``repo_root/runtime/`` (whatever exists;
      an absent or partly empty runtime/ is fine). Files keep only their executable bit
      (0755 or 0644). Editor debris (``*~``, ``.#*``, ``.DS_Store``, ``__pycache__``) is skipped.
    * ``init/*.in`` are rendered (``@ID@`` = release_id, ``@RT@`` = the absolute release
      directory, ``@HOME@`` = H)
      into ``init/*``; the ``.in`` files are not kept.
    * The ``home/`` stubs are rendered the same way and written as dotfiles
      (``bashrc`` -> ``.bashrc`` ... ``gitconfig.in`` -> ``.gitconfig``, ``ssh_config.in`` ->
      ``.ssh/config``; ``.ssh`` 0700, ``.ssh/config`` 0600, the rest 0644). The release's ``home/``
      holds the same rendered bytes under the source names without ``.in``.
      ``.gitconfig.local`` / ``.ssh/config.local`` are created empty if absent.
    * ``ssh/config`` is the concatenation of ``repo_root/ssh/config.d/NN-*.conf`` selected for
      the ssh class DEFAULT_HOST_CLASS through ``runtime/generated/ssh-classes.tsv`` when that
      exists, otherwise all fragments (see ``select_ssh_fragments``); absent without fragments.
    * ``trust/signers.fpr`` and ``trust/release-signers.asc`` come from ``config/release-signers.fpr``
      and ``keys/release-signers.asc`` when present.
    * ``INSTALLED.{sh,csh,json}`` per section 9.2, then ``MANIFEST`` per section 9.1, then the
      relative symlink ``H/.mu2edaq/current -> releases/<release_id>`` (swapped atomically).
      MANIFEST covers INSTALLED.sh and INSTALLED.csh but not INSTALLED.json; only the JSON carries
      ``manifest_sha256``, the sha256 of the complete MANIFEST file (contract 1.1, section 9.2).
    * ``state/`` and ``local/`` (0750) exist; ``.mu2edaq`` is 0750.

    Building the same ``release_id`` twice replaces that release. Returns H (an absolute path).
    """
    repo_root = Path(repo_root).resolve()
    if not RELEASE_ID_RE.match(release_id):
        raise ValueError("release id %r is outside [A-Za-z0-9._@+-]" % release_id)
    if not RELEASE_ID_RE.match(account):
        raise ValueError("account %r is not a plain name" % account)
    home = Path(tmp_path).resolve() / "home" / account
    home.mkdir(parents=True, exist_ok=True)
    mu = home / ".mu2edaq"
    for sub, mode in ((mu, 0o750), (mu / "releases", 0o755), (mu / "state", 0o750), (mu / "local", 0o750)):
        sub.mkdir(parents=True, exist_ok=True)
        os.chmod(str(sub), mode)

    final = mu / "releases" / release_id
    stage = mu / "releases" / (release_id + ".tmp")
    if stage.exists():
        shutil.rmtree(str(stage))
    stage.mkdir(mode=0o755)

    # 1. runtime/ -> release (init/*.in rendered with the FINAL release path, as the installer does).
    runtime = repo_root / "runtime"
    for src in _tree_files(runtime):
        rel = src.relative_to(runtime).as_posix()
        _check_managed(rel)
        data = src.read_bytes()
        mode = 0o755 if os.access(str(src), os.X_OK) else 0o644
        if rel.startswith("init/") and rel.endswith(".in"):
            rel = rel[:-3]
            data = render_bytes(data, final, home)
        _write_bytes(stage / rel, data, mode)

    # 2. ssh/config from the selected ssh/config.d fragments.
    fragments = select_ssh_fragments(repo_root, DEFAULT_HOST_CLASS)
    if fragments:
        _write_bytes(stage / "ssh" / "config", b"".join(f.read_bytes() for f in fragments), 0o644)

    # 3. stubs: rendered once, written to the release's home/ and to $HOME.
    stubs = []  # type: List[Tuple[str, bytes]]
    for src_name, dest in STUB_MAP:
        src = repo_root / "home" / src_name
        if not src.is_file():
            continue
        data = render_bytes(src.read_bytes(), final, home)
        _write_bytes(stage / "home" / (src_name[:-3] if src_name.endswith(".in") else src_name), data, 0o644)
        stubs.append((dest, data))

    # 4. trust material.
    for src, dest in ((repo_root / "config" / "release-signers.fpr", "trust/signers.fpr"),
                      (repo_root / "keys" / "release-signers.asc", "trust/release-signers.asc")):
        if src.is_file():
            _write_bytes(stage / dest, src.read_bytes(), 0o644)

    # 5. stubs into $HOME (real files; .ssh is 0700).
    for dest, data in stubs:
        path = home / dest
        if dest.startswith(".ssh/"):
            path.parent.mkdir(mode=0o700, exist_ok=True)
            os.chmod(str(path.parent), 0o700)
        _write_bytes(path, data, STUB_MODES.get(dest, 0o644))
    installed = {dest for dest, _ in stubs}
    for managed, companion, mode in LOCAL_COMPANIONS:
        path = home / companion
        if managed in installed and not path.exists():
            _write_bytes(path, b"", mode)

    # 6. rename the stage into place (replacing an older build of the same id).
    if final.exists() or final.is_symlink():
        shutil.rmtree(str(final))
    os.rename(str(stage), str(final))

    # 7. INSTALLED.* and MANIFEST.
    version = _repo_version(repo_root)
    values = {
        "VERSION": "v" + version if version else "",
        "COMMIT": HARNESS_COMMIT,
        "RELEASE_ID": release_id,
        "INSTALLED_AT": _utc_iso(),
        "INSTALLED_BY": "%s@harness" % account,
        "ACCOUNT": account,
        "HOST_CLASS": DEFAULT_HOST_CLASS,
        "STUB_API": "1",
        "SIGNER_FPR": "",
        "DEPLOY_RUN": "",
    }
    write_installed(final, values)
    manifest = write_manifest(home, final)
    write_installed(final, values, manifest_sha256=sha256_file(manifest))

    # 8. swap current atomically.
    link = mu / "current"
    tmp_link = mu / ("current.tmp-harness")
    if tmp_link.is_symlink() or tmp_link.exists():
        tmp_link.unlink()
    os.symlink("releases/" + release_id, str(tmp_link))
    os.replace(str(tmp_link), str(link))
    return home


def _repo_version(repo_root):
    # type: (Path) -> str
    path = repo_root / "VERSION"
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def select_ssh_fragments(repo_root, ssh_class=DEFAULT_HOST_CLASS):
    # type: (Union[str, Path], str) -> List[Path]
    """ssh/config.d fragments for an ssh class (INTERFACES section 13), in file-name order.

    The list comes from the ``ssh_class`` row of ``runtime/generated/ssh-classes.tsv``
    (contract 1.1: ``sshclass<TAB>frag,frag,...``; a fragment may be named with or without
    ``.conf``), in the listed order, which is the concatenation order. Without that file every
    fragment is selected; a file without the row selects none. The default class ``mc2`` is both
    a host class and the ssh class of ``mgr``/``mc2`` (config/host-classes.yaml).
    """
    repo_root = Path(repo_root)
    frag_dir = repo_root / "ssh" / "config.d"
    fragments = sorted(p for p in frag_dir.glob("*.conf") if p.is_file()) if frag_dir.is_dir() else []
    if not fragments:
        return []
    table = _tsv_lines(repo_root / "runtime" / "generated" / "ssh-classes.tsv")
    if not table:
        return fragments
    by_name = {f.name: f for f in fragments}
    for line in table:
        if line and line[0] == ssh_class:
            names = [n if n.endswith(".conf") else n + ".conf"
                     for field in line[1:] for n in field.split(",") if n]
            return [by_name[n] for n in names if n in by_name]
    return []


def _tsv_lines(path):
    # type: (Path) -> List[List[str]]
    try:
        text = path.read_text()
    except OSError:
        return []
    rows = []
    for raw in text.splitlines():
        raw = raw.strip()
        if raw and not raw.startswith("#"):
            rows.append(raw.split())
    return rows


def write_installed(release_dir, values, manifest_sha256=None):
    # type: (Union[str, Path], Dict[str, str], Optional[str]) -> None
    """Write INSTALLED.sh / .csh / .json for ``values`` (keys from INSTALLED_KEYS; section 9.2).
    ``manifest_sha256`` (sha256 of the complete MANIFEST) goes into the JSON only; null until known."""
    release_dir = Path(release_dir)
    sh_lines, csh_lines = [], []
    for key in INSTALLED_KEYS:
        val = str(values.get(key, ""))
        if "\n" in val or "'" in val:
            raise ValueError("INSTALLED value for %s must not contain quotes or newlines" % key)
        sh_lines.append("MU2EDAQ_DF_%s='%s'" % (key, val))
        csh_lines.append("set MU2EDAQ_DF_%s='%s'" % (key, val))
    doc = {"schema": "mu2edaq-dotfiles/installed/1"}
    doc.update({key.lower(): str(values.get(key, "")) for key in INSTALLED_KEYS})
    for key in ("signer_fpr", "deploy_run"):     # section 9.2: empty is JSON null (D hand-off D-4)
        if doc[key] == "":
            doc[key] = None
    doc["manifest_sha256"] = manifest_sha256
    _write_bytes(release_dir / "INSTALLED.sh", ("\n".join(sh_lines) + "\n").encode(), 0o644)
    _write_bytes(release_dir / "INSTALLED.csh", ("\n".join(csh_lines) + "\n").encode(), 0o644)
    _write_bytes(release_dir / "INSTALLED.json",
                 (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode(), 0o644)


# --------------------------------------------------------------------------------------------
# MANIFEST (section 9.1)
# --------------------------------------------------------------------------------------------

def release_stub_copy(release_dir, dest):
    # type: (Union[str, Path], str) -> Optional[Path]
    """The release's ``home/`` copy of the stub installed at ``dest`` (e.g. ``.bashrc``)."""
    for src_name, stub_dest in STUB_MAP:
        if stub_dest == dest:
            return Path(release_dir) / "home" / (src_name[:-3] if src_name.endswith(".in") else src_name)
    return None


def _manifest_entries(home, release_dir, exclude=()):
    # type: (Path, Path, Sequence[str]) -> List[Tuple[str, str]]
    """Stub entries are hashed from the release's home/ copies (what the stubs must contain), so a
    hand-edited stub in $HOME is reported as modified by check_manifest."""
    home = home.resolve()
    release_dir = release_dir.resolve()
    rel_release = release_dir.relative_to(home).as_posix()
    entries = []  # type: List[Tuple[str, str]]
    for _, dest in STUB_MAP:
        copy = release_stub_copy(release_dir, dest)
        if copy is not None and copy.is_file():
            entries.append((sha256_file(copy), _check_managed(dest)))
    for path in _tree_files(release_dir):
        sub = path.relative_to(release_dir).as_posix()
        if sub == "MANIFEST" or sub in exclude:
            continue
        entries.append((sha256_file(path), _check_managed(rel_release + "/" + sub)))
    entries.sort(key=lambda e: e[1].encode())
    return entries


def _manifest_text(entries):
    # type: (Iterable[Tuple[str, str]]) -> str
    return "".join("%s  %s\n" % (digest, rel) for digest, rel in entries)


def write_manifest(home, release_dir):
    # type: (Union[str, Path], Union[str, Path]) -> Path
    """(Re)write ``release_dir/MANIFEST`` covering the stubs, .gitconfig, .ssh/config and every
    regular file of the release except MANIFEST and INSTALLED.json, as ``<sha256>  <path relative to $HOME>`` lines
    sorted by path in byte order (LC_ALL=C). Returns the MANIFEST path."""
    home = Path(home)
    release_dir = Path(release_dir)
    path = release_dir / "MANIFEST"
    _write_bytes(path, _manifest_text(_manifest_entries(home, release_dir,
                                                        exclude=MANIFEST_EXCLUDED)).encode(), 0o644)
    set_manifest_sha256(release_dir)
    return path


def set_manifest_sha256(release_dir):
    # type: (Union[str, Path]) -> None
    """Make INSTALLED.json's manifest_sha256 name the current MANIFEST, as the installer does
    whenever it writes one (a MANIFEST whose hash differs is corrupt: INTERFACES 9.1, 1.4)."""
    release_dir = Path(release_dir)
    ij = release_dir / "INSTALLED.json"
    if not ij.is_file() or not (release_dir / "MANIFEST").is_file():
        return
    doc = json.loads(ij.read_text())
    doc["manifest_sha256"] = sha256_file(release_dir / "MANIFEST")
    _write_bytes(ij, (json.dumps(doc, separators=(",", ":")) + "\n").encode(), 0o644)


def read_manifest(path):
    # type: (Union[str, Path]) -> List[Tuple[str, str]]
    """Parse a MANIFEST into ``(sha256, relpath)`` tuples; raises ValueError on a malformed line."""
    entries = []
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        m = re.match(r"^([0-9a-f]{64})  ([A-Za-z0-9._/@+-]+)$", line)
        if not m:
            raise ValueError("%s:%d: malformed MANIFEST line %r" % (path, n, line))
        entries.append((m.group(1), m.group(2)))
    return entries


def current_release(home):
    # type: (Union[str, Path]) -> Path
    """The release directory that ``H/.mu2edaq/current`` points to (resolved)."""
    return (Path(home) / ".mu2edaq" / "current").resolve()


def check_manifest(home, release_dir=None):
    # type: (Union[str, Path], Optional[Union[str, Path]]) -> List[Tuple[str, str]]
    """Reference integrity check (section 9.1), usable as an oracle for mu2edaq-integrity.

    Returns sorted ``(status, relpath)`` pairs with status ``missing``, ``modified`` or
    ``unexpected`` (files in the scanned release directories that are not in MANIFEST, and
    ``.tcshrc`` in $HOME). An empty list means clean.
    """
    home = Path(home).resolve()
    release_dir = Path(release_dir).resolve() if release_dir is not None else current_release(home)
    found = []  # type: List[Tuple[str, str]]
    listed = set()
    for digest, rel in read_manifest(release_dir / "MANIFEST"):
        listed.add(rel)
        path = home / rel
        try:
            actual = sha256_file(path)
        except OSError:
            found.append(("missing", rel))
            continue
        if actual != digest:
            found.append(("modified", rel))
    rel_release = release_dir.relative_to(home).as_posix()
    for sub in SCANNED_RELEASE_DIRS:
        for path in _tree_files(release_dir / sub):
            rel = rel_release + "/" + path.relative_to(release_dir).as_posix()
            if rel not in listed:
                found.append(("unexpected", rel))
    if (home / ".tcshrc").exists():
        found.append(("unexpected", ".tcshrc"))
    return sorted(found, key=lambda f: (f[1].encode(), f[0]))


# --------------------------------------------------------------------------------------------
# Shell discovery
# --------------------------------------------------------------------------------------------

def _bash_version(path):
    # type: (str) -> Tuple[int, ...]
    try:
        out = subprocess.run(
            [path, "-c", 'printf "%s %s %s" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}" "${BASH_VERSINFO[2]}"'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": BASE_PATH}, timeout=10, check=False).stdout.decode()
        return tuple(int(x) for x in out.split()[:3])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ()


@functools.lru_cache(maxsize=None)
def find_bash():
    # type: () -> Tuple[str, Tuple[int, ...]]
    """The bash used for kinds ``bash`` and ``posix``: ``(path, version tuple)``.

    Order: ``$MU2EDAQ_TEST_BASH`` (used as given, any version); the first bash >= 4 on the
    pytest process's PATH; ``/bin/bash`` (macOS: 3.2).
    """
    explicit = os.environ.get("MU2EDAQ_TEST_BASH", "")
    if explicit:
        if not os.access(explicit, os.X_OK):
            raise ShellUnavailable("MU2EDAQ_TEST_BASH=%s is not executable" % explicit)
        return explicit, _bash_version(explicit)
    seen = set()
    for d in os.environ.get("PATH", "").split(os.pathsep):
        cand = os.path.join(d or ".", "bash")
        real = os.path.realpath(cand)
        if real in seen or not (os.path.isfile(cand) and os.access(cand, os.X_OK)):
            continue
        seen.add(real)
        version = _bash_version(cand)
        if version and version[0] >= 4:
            return cand, version
    return "/bin/bash", _bash_version("/bin/bash")


def _which(name):
    # type: (str) -> Optional[str]
    path = os.environ.get("PATH", "") + os.pathsep + "/bin:/usr/bin:/usr/local/bin:/opt/homebrew/bin"
    return shutil.which(name, path=path)


@functools.lru_cache(maxsize=None)
def shell_path(kind):
    # type: (str) -> Optional[str]
    """Interpreter for a shell kind, or None when it is not installed."""
    if kind in ("bash", "posix"):
        path = find_bash()[0]
        return path if os.access(path, os.X_OK) else None
    if kind == "sh":
        return "/bin/sh" if os.access("/bin/sh", os.X_OK) else None
    if kind in ("dash", "tcsh"):
        return _which(kind)
    raise ValueError("unknown shell kind %r (expected one of %s)" % (kind, ", ".join(SHELL_KINDS)))


def require_shell(kind):
    # type: (str) -> str
    """Interpreter path for ``kind``; skips the calling test when the shell is not installed,
    unless ``kind`` is listed in ``$MU2EDAQ_TEST_REQUIRE_SHELLS`` (the container sets it), in
    which case ShellUnavailable is raised so a broken image cannot pass by skipping."""
    path = shell_path(kind)
    if path:
        return path
    required = os.environ.get("MU2EDAQ_TEST_REQUIRE_SHELLS", "").split()
    if kind in required:
        raise ShellUnavailable("%s is required here (MU2EDAQ_TEST_REQUIRE_SHELLS) but not installed" % kind)
    import pytest  # local import: the module stays importable without pytest
    pytest.skip("%s is not installed on this host" % kind)
    raise AssertionError("unreachable")  # pragma: no cover


# --------------------------------------------------------------------------------------------
# Environment and argv
# --------------------------------------------------------------------------------------------

def shell_env(home, env=None, term="dumb"):
    # type: (Union[str, Path], Optional[Dict[str, Optional[str]]], str) -> Dict[str, str]
    """The ``env -i`` environment for a test shell.

    HOME, USER and LOGNAME (= the basename of HOME), PATH (BASE_PATH) and TERM, then ``env`` on
    top (a value of None removes the variable). On macOS BASH_SILENCE_DEPRECATION_WARNING=1 is
    added so /bin/bash 3.2 does not print its zsh notice in interactive shells.
    """
    home = str(home)
    user = os.path.basename(home.rstrip("/")) or "mu2etest"
    result = {"HOME": home, "USER": user, "LOGNAME": user, "PATH": BASE_PATH, "TERM": term}
    if sys.platform == "darwin":
        result["BASH_SILENCE_DEPRECATION_WARNING"] = "1"
    for key, val in (env or {}).items():
        if val is None:
            result.pop(key, None)
        else:
            result[key] = str(val)
    return result


def shell_argv(kind, cmd=None, interactive=False, login=False):
    # type: (str, Optional[str], bool, bool) -> Tuple[List[str], str, bytes]
    """``(argv, executable, stdin_prefix)`` for a shell invocation.

    * bash: ``bash [-l] [-i] [-c CMD]``; posix: ``bash --posix ...``; sh: ``/bin/sh ...``;
      dash: ``dash [-l] [+m -i] ...`` (``+m``: no job control without a terminal, so dash prints
      no "can't access tty" line).
    * tcsh: login is emulated with argv[0] = ``-tcsh`` (subprocess ``executable=``), which is how
      login(1) and sshd start login shells; ``tcsh -l`` is unusable because it must be the only
      flag. Non-interactive: ``-c CMD``. Interactive: ``-i`` with CMD fed as the first stdin line
      (``stdin_prefix``), because tcsh never sets ``$prompt`` together with ``-c``.
    Without CMD every shell reads its commands from stdin.
    """
    exe = require_shell(kind)
    prefix = b""
    if kind == "tcsh":
        argv = ["-tcsh" if login else "tcsh"]
        if interactive:
            argv.append("-i")
            if cmd is not None:
                prefix = cmd.encode() + b"\n"
        elif cmd is not None:
            argv += ["-c", cmd]
        return argv, exe, prefix
    argv = {"bash": ["bash"], "posix": ["bash", "--posix"], "sh": ["sh"], "dash": ["dash"]}[kind]
    if login:
        argv.append("-l")
    if interactive:
        argv += (["+m", "-i"] if kind == "dash" else ["-i"])
    if cmd is not None:
        argv += ["-c", cmd]
    return argv, exe, prefix


#: Lines a shell prints about job control when it is interactive without a terminal. run_shell
#: removes exactly these lines from interactive runs (they are artefacts of running over pipes).
_JOBCTL_NOISE = re.compile(
    r"^(?:[^\n:]*: cannot set terminal process group \(-?\d+\): [^\n]*"
    r"|[^\n:]*: no job control in this shell"
    r"|[^\n]*: \d+: can't access tty; job control turned off"
    r"|Warning: no access to tty \([^\n]*\)\."
    r"|Thus no job control in this shell\.)\n?", re.MULTILINE)


def strip_jobctl_noise(text):
    # type: (str) -> str
    """Remove the job-control warnings shells print when interactive without a terminal."""
    return _JOBCTL_NOISE.sub("", text)


def _decode(data):
    # type: (bytes) -> str
    return data.decode("utf-8", "backslashreplace")


def _kill_group(proc):
    # type: (subprocess.Popen) -> None
    for sig in (signal.SIGKILL,):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


def _pump(proc, data, deadline, feed=True):
    # type: (subprocess.Popen, bytes, float, bool) -> Tuple[bytes, bytes, bool]
    """Feed ``data`` to stdin (when ``feed``) and collect stdout/stderr until EOF on both or
    ``deadline``. Returns ``(out, err, eof)``; ``eof`` is False when the deadline came first."""
    outs = {proc.stdout.fileno(): bytearray(), proc.stderr.fileno(): bytearray()}
    open_fds = set(outs)
    for fd in open_fds:
        os.set_blocking(fd, False)
    in_fd = proc.stdin.fileno() if (feed and proc.stdin and not proc.stdin.closed) else None
    view = memoryview(data)
    if in_fd is not None:
        if not data:
            proc.stdin.close()
            in_fd = None
        else:
            os.set_blocking(in_fd, False)
    while open_fds:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return bytes(outs[proc.stdout.fileno()]), bytes(outs[proc.stderr.fileno()]), False
        wfds = [in_fd] if in_fd is not None else []
        try:
            readable, writable, _ = select.select(list(open_fds), wfds, [], min(remaining, 0.5))
        except InterruptedError:
            continue
        for fd in readable:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                continue
            if chunk:
                outs[fd].extend(chunk)
            else:
                open_fds.discard(fd)
        if writable and in_fd is not None:
            try:
                n = os.write(in_fd, view[:65536])
                view = view[n:]
            except BlockingIOError:
                pass
            except (BrokenPipeError, OSError):
                view = view[len(view):]
            if not len(view):
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                in_fd = None
    return bytes(outs[proc.stdout.fileno()]), bytes(outs[proc.stderr.fileno()]), True


def run_shell(kind, home, cmd=None, interactive=False, login=False, env=None, stdin=b"", timeout=10):
    # type: (str, Union[str, Path], Optional[str], bool, bool, Optional[Dict[str, Optional[str]]], Union[bytes, str], float) -> Result
    """Run a shell of ``kind`` (bash, sh, posix, dash, tcsh) in ``home`` (INTERFACES section 15).

    The child gets exactly ``shell_env(home, env)`` (``env -i`` semantics: HOME, USER, LOGNAME,
    PATH, TERM=dumb, then ``env``), cwd ``home``, ``stdin`` on its standard input (closed after
    it is written; ``b""`` means immediate EOF), and its own session and process group, so it
    has no controlling terminal and cannot touch the developer's terminal. See ``shell_argv``
    for the argv of each kind (tcsh login: argv[0] ``-tcsh``).

    With ``interactive=True`` the job-control warnings that shells print when interactive over
    pipes are removed from out/err (``strip_jobctl_noise``); prompts are not removed (a tcsh
    interactive run reads its command from stdin and prints its prompts on stdout). Use run_pty
    for exact terminal behaviour.

    On timeout the whole process group is killed and ShellTimeout (an AssertionError) is raised
    with the partial Result; it says so when the shell itself had exited but something it
    started still held stdout/stderr open (that would hang ``ssh host cmd`` in production).
    """
    if kind not in SHELL_KINDS:
        raise ValueError("unknown shell kind %r (expected one of %s)" % (kind, ", ".join(SHELL_KINDS)))
    argv, exe, prefix = shell_argv(str(kind), cmd, interactive, login)
    data = prefix + (stdin.encode() if isinstance(stdin, str) else bytes(stdin or b""))
    child_env = shell_env(home, env)
    start = time.monotonic()
    proc = subprocess.Popen(argv, executable=exe, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=child_env, cwd=str(home), start_new_session=True)
    try:
        out, err, eof = _pump(proc, data, start + timeout)
        if eof:
            try:
                rc = proc.wait(timeout=max(0.1, start + timeout - time.monotonic()))
            except subprocess.TimeoutExpired:
                eof = False
        if not eof:
            exited = proc.poll() is not None
            _kill_group(proc)
            more_out, more_err, _ = _pump(proc, b"", time.monotonic() + 2.0, feed=False)
            out, err = out + more_out, err + more_err
            secs = time.monotonic() - start
            partial = Result(-9, _decode(out), _decode(err), secs)
            if exited:
                why = ("%s exited (rc=%s) but a process it started still holds stdout/stderr open "
                       "after %.1fs" % (kind, proc.returncode, timeout))
            else:
                why = "%s did not finish within %.1fs" % (kind, timeout)
            raise ShellTimeout("%s: argv=%r cmd=%r\n--- stdout ---\n%s\n--- stderr ---\n%s"
                               % (why, argv, cmd, partial.out[-2000:], partial.err[-2000:]), partial)
    finally:
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        if proc.poll() is None:
            _kill_group(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    secs = time.monotonic() - start
    out_s, err_s = _decode(out), _decode(err)
    if interactive:
        out_s, err_s = strip_jobctl_noise(out_s), strip_jobctl_noise(err_s)
    return Result(rc, out_s, err_s, secs)


# --------------------------------------------------------------------------------------------
# run_pty
# --------------------------------------------------------------------------------------------

_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"          # CSI ... final byte
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC ... BEL or ST
    r"|\x1b[()*+][0-9A-Za-z]"           # charset designation
    r"|\x1b[@-Z\\-_=>]"                 # other two-byte escapes
)


def strip_ansi(text):
    # type: (str) -> str
    """Remove ANSI escape sequences and BEL, normalise CR LF to LF and drop lone CRs."""
    text = _ANSI.sub("", text).replace("\x07", "")
    return text.replace("\r\n", "\n").replace("\r", "")


def _set_ctty():  # pragma: no cover - runs in the child between fork and exec
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def run_pty(kind, home, script, env=None, timeout=20, login=False):
    # type: (str, Union[str, Path], Sequence[tuple], Optional[Dict[str, Optional[str]]], float, bool) -> Transcript
    """Drive an interactive shell on a pseudo-terminal (INTERFACES section 15).

    ``script`` is a list of ``(expect, send)`` or ``(expect, send, step_timeout)`` tuples:
    wait until the regex ``expect`` (str or compiled; None = do not wait) matches the cleaned
    output after the previous match, then write ``send`` (str or bytes, sent verbatim: add
    ``"\\n"`` yourself; ``"\\x03"`` is Ctrl-C, ``"\\x04"`` Ctrl-D; None = send nothing).
    After the script the shell must exit (EOF) within the overall ``timeout``.
    Text typed before the shell is ready is buffered by the terminal, but a control character
    sent during start-up signals the shell itself: expect a marker first (e.g. send
    ``echo READY-`expr 0 + 1```, expect ``READY-1``; the echoed input never matches). To
    interrupt a foreground command, let the command itself print a marker and expect that
    before sending ``"\\x03"``.

    The pair comes from ``pty.openpty()``; the shell is started with subprocess (no fork of
    the Python interpreter) in its own session with the pty as controlling terminal (24x200), cwd
    ``home``, environment ``shell_env(home, env, term="xterm")`` (TERM=xterm unless ``env``
    sets it, so terminal-gated code such as the update prompt is active). ``login=True``
    (extension) starts a login shell: ``-l`` for the sh family, argv[0] ``-tcsh`` for tcsh.

    Returns a Transcript (cleaned text; ``.raw``, ``.rc``, ``.secs``). Raises PtyTimeout
    (an AssertionError carrying the transcript) when a step times out or the shell exits first;
    the process group is always killed before returning or raising.
    """
    if kind not in SHELL_KINDS:
        raise ValueError("unknown shell kind %r (expected one of %s)" % (kind, ", ".join(SHELL_KINDS)))
    exe = require_shell(str(kind))
    if kind == "tcsh":
        argv = ["-tcsh" if login else "tcsh"]
    else:
        argv = {"bash": ["bash"], "posix": ["bash", "--posix"], "sh": ["sh"], "dash": ["dash"]}[str(kind)]
        if login:
            argv.append("-l")
        argv.append("-i")
    merged_env = dict(env or {})
    child_env = shell_env(home, merged_env, term="xterm")
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 200, 0, 0))
    start = time.monotonic()
    deadline = start + timeout
    try:
        proc = subprocess.Popen(argv, executable=exe, stdin=slave, stdout=slave, stderr=slave,
                                env=child_env, cwd=str(home), start_new_session=True,
                                preexec_fn=_set_ctty, close_fds=True)
    except BaseException:
        os.close(master)
        os.close(slave)
        raise
    os.close(slave)
    os.set_blocking(master, False)
    raw = bytearray()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    text_parts = []  # type: List[str]
    eof = False

    def transcript():
        # type: () -> Transcript
        rawtext = "".join(text_parts)
        t = Transcript(strip_ansi(rawtext))
        t.raw = rawtext
        t.rc = proc.poll()
        t.secs = time.monotonic() - start
        return t

    def read_some(wait):
        # type: (float) -> bool
        """Read what is available within ``wait`` seconds; False on EOF."""
        try:
            ready, _, _ = select.select([master], [], [], max(0.0, wait))
        except InterruptedError:
            return True
        if not ready:
            return True
        try:
            chunk = os.read(master, 65536)
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in (errno.EIO, errno.EBADF):
                return False
            raise
        if not chunk:
            return False
        raw.extend(chunk)
        text_parts.append(decoder.decode(chunk))
        return True

    def write_all(index, payload):
        # type: (int, bytes) -> bool
        """Write ``payload`` before the deadline, draining output meanwhile (a shell that stops
        reading must not block the harness); False when the shell has gone."""
        view = memoryview(payload)
        while len(view):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                t = transcript()
                raise PtyTimeout("run_pty(%s) step %d: could not send %d more byte(s) within %.1fs\n"
                                 "--- transcript (cleaned, tail) ---\n%s"
                                 % (kind, index, len(view), timeout, str(t)[-3000:]), t)
            try:
                _, writable, _ = select.select([], [master], [], min(remaining, 0.25))
            except InterruptedError:
                continue
            if not writable:
                if not read_some(0):
                    return False
                continue
            try:
                view = view[os.write(master, view[:4096]):]
            except BlockingIOError:
                if not read_some(0):
                    return False
            except OSError:
                return False
        return True

    try:
        pos = 0
        for index, step in enumerate(script):
            if len(step) == 3:
                expect, send, step_timeout = step
            elif len(step) == 2:
                expect, send = step
                step_timeout = None
            else:
                raise ValueError("script step %d must be (expect, send[, timeout])" % index)
            if expect is not None:
                rx = re.compile(expect) if isinstance(expect, str) else expect
                step_deadline = deadline if step_timeout is None else min(deadline, time.monotonic() + step_timeout)
                while True:
                    clean = strip_ansi("".join(text_parts))
                    match = rx.search(clean, pos)
                    if match:
                        pos = match.end()
                        break
                    remaining = step_deadline - time.monotonic()
                    if eof or remaining <= 0:
                        t = transcript()
                        what = "the shell exited" if eof else "timed out after %.1fs" % (time.monotonic() - start)
                        raise PtyTimeout("run_pty(%s) step %d: %s waiting for %r\n--- transcript (cleaned, tail) ---\n%s"
                                         % (kind, index, what, rx.pattern, str(t)[-3000:]), t)
                    if not read_some(min(remaining, 0.25)):
                        eof = True
            if send is not None and not eof:
                payload = send.encode() if isinstance(send, str) else bytes(send)
                if not write_all(index, payload):
                    eof = True
        while not eof:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                t = transcript()
                raise PtyTimeout("run_pty(%s): the shell did not exit within %.1fs after the script\n"
                                 "--- transcript (cleaned, tail) ---\n%s" % (kind, timeout, str(t)[-3000:]), t)
            if not read_some(min(remaining, 0.25)):
                eof = True
        try:
            proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        return transcript()
    finally:
        if proc.poll() is None:
            _kill_group(proc)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        try:
            os.close(master)
        except OSError:
            pass
