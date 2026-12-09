"""Stream X (integration) helpers: the REAL installer, the REAL runtime and the REAL helpers together.

Every stream before X tested against contract stubs of the others. These helpers install this very tree with
the real ``runtime/bin/mu2edaq-dotfiles`` into a temporary home and drive the installed account the way a
person, sshd, scp and the fleet tools do. Nothing here reaches the network, a DAQ host or the real home:

- HOME is ``<tmp>/home/<account>``; TMPDIR is ``<tmp>/tmp``; Kerberos caches live below ``<tmp>/krb``
  (``SHIM_KRB5_ROOT`` relocates ``/tmp/krb5cc*``); the uid, account and host name are fake
  (``SHIM_ID_UID``, ``SHIM_ID_USER``, ``SHIM_HOSTNAME_FQDN``).
- The recording shims of ``tests/fakes/bin`` are first on PATH. macOS login shells run ``path_helper``
  (``/etc/profile``, ``/etc/csh.login``), which moves every PATH entry behind the system directories, so
  ``/usr/bin/kinit`` (Heimdal) would win there. ``Rig.wrap_shims`` therefore also puts tiny wrappers that
  exec the shims into ``~/.local/bin``, which fragment ``10-path`` prepends in every shell: the shims are
  first again before ``20-session`` runs, on every platform.
- The update check is switched off (``MU2EDAQ_DOTFILES_UPDATE_MODE=off``) unless a test points
  ``UPDATE_REMOTE`` at a local repository.

Python 3.9, standard library plus PyYAML (through the stream E harness).
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
for _p in (str(REPO / "src"), str(TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from helpers import layout  # noqa: E402
from helpers.layout import BASE_PATH  # noqa: E402
from helpers.shims import FAKES_BIN, read_shim_log, shim_environment  # noqa: E402

INSTALLER = REPO / "runtime" / "bin" / "mu2edaq-dotfiles"
SCHEMA_DIR = REPO / "share" / "schema"

ACCOUNT = "mu2eshift"
#: The real uid: status and doctor compare file owners with it (a fake uid would make every file of the home
#: "not owned"). Cache paths stay fake all the same: SHIM_KRB5_ROOT relocates /tmp/krb5cc*.
UID = str(os.getuid())
REALM = "FNAL.GOV"
#: A made-up person (never a real principal: this repository is public).
PERSON = "xtestperson"
PERSON_P = PERSON + "@" + REALM
OTHER = "xotherperson"
GROUP_P = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
HOST_FQDN = "mu2e-mgr-01.fnal.gov"
HOST_SHORT = HOST_FQDN.split(".")[0]
#: Commands that must resolve to the shims in every shell (see the module documentation).
WRAPPED = ("kinit", "klist", "kdestroy", "curl", "bao", "id", "hostname")
#: The person and git identity variables of INTERFACES 10.
PERSON_VARS = ("MU2EDAQ_PERSON", "MU2EDAQ_PERSON_SRC", "MU2EDAQ_PERSON_TTY", "GIT_AUTHOR_NAME",
               "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
OURS_RE = re.compile(r"^FILE:/tmp/krb5cc_%s_mu2e_[0-9a-f]{16}$" % UID)


def git_path() -> str:
    """git as the shells find it on BASE_PATH (Apple's /usr/bin/git on macOS)."""
    found = shutil.which("git", path=BASE_PATH)
    if not found:
        raise RuntimeError("git is not on %s" % BASE_PATH)
    return found


def gpg_dir() -> Optional[str]:
    """The directory of the real gpg (Homebrew's lives outside BASE_PATH on macOS), else None."""
    found = shutil.which("gpg", path=os.environ.get("PATH", "") + os.pathsep + BASE_PATH + os.pathsep +
                         "/opt/homebrew/bin:/usr/local/bin")
    return os.path.dirname(found) if found else None


class Run(NamedTuple):
    rc: int
    out: str
    err: str

    def json(self) -> dict:
        return json.loads(self.out)


class Rig:
    """One temporary account: home, Kerberos root, shim log and the environment of its shells."""

    def __init__(self, tmp_path: Path, account: str = ACCOUNT, host: str = HOST_FQDN, name: str = "x") -> None:
        self.tmp = Path(tmp_path) / name
        self.account = account
        self.host = host
        self.home = self.tmp / "home" / account
        self.home.mkdir(parents=True)
        os.chmod(str(self.home), 0o750)
        self.krb = self.tmp / "krb"
        (self.krb / "tmp").mkdir(parents=True)
        self.tmpdir = self.tmp / "tmp"
        self.tmpdir.mkdir()
        self.log = self.tmp / "shim.log"
        self.log.write_text("")
        self.extra = {}  # type: Dict[str, Optional[str]]

    # -- environment --------------------------------------------------------------------------------------
    def env(self, **extra: Optional[str]) -> Dict[str, Optional[str]]:
        """The ``env`` argument of run_shell/run_pty (HOME, USER, LOGNAME, PATH come from shell_env)."""
        env = dict(shim_environment(self.log))  # type: Dict[str, Optional[str]]
        env.update({
            "SHIM_ID_UID": UID, "SHIM_ID_USER": self.account, "SHIM_ID_GID": UID, "SHIM_ID_GROUP": self.account,
            "SHIM_KRB5_ROOT": str(self.krb), "SHIM_HOSTNAME_FQDN": self.host, "TMPDIR": str(self.tmpdir),
            "LC_ALL": "C", "MU2EDAQ_DOTFILES_UPDATE_MODE": "off",
            "MU2EDAQ_DOTFILES_VAULT_ADDR": "https://vault.invalid:8200",
            # Hermetic: the installer's packages step and status never reach github.com or a Vault (file://
            # remotes and local paths still work, A4 hand-off 3.12-3.13).
            "MU2EDAQ_DOTFILES_NO_NETWORK": "1",
        })
        env.update(self.extra)
        env.update(extra)
        return env

    def proc_env(self, **extra: Optional[str]) -> Dict[str, str]:
        """A complete environment for subprocess (what shell_env builds for the shells)."""
        return layout.shell_env(self.home, self.env(**extra))

    def wrap_shims(self, names: Sequence[str] = WRAPPED) -> None:
        """Wrappers in ~/.local/bin that exec the shims (see the module documentation)."""
        local_bin = self.home / ".local" / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        for name in names:
            path = local_bin / name
            path.write_text("#!/bin/sh\nexec '%s/%s' \"$@\"\n" % (FAKES_BIN, name))
            os.chmod(str(path), 0o755)

    # -- the tool -----------------------------------------------------------------------------------------
    def df(self, *args: str, script: Optional[Path] = None, env: Optional[Dict[str, Optional[str]]] = None,
           stdin: str = "", timeout: float = 600) -> Run:
        """``/bin/sh <script> ARGS`` (default: the installed ~/.mu2edaq/current/bin/mu2edaq-dotfiles)."""
        if script is None:
            script = self.home / ".mu2edaq" / "current" / "bin" / "mu2edaq-dotfiles"
        full = layout.shell_env(self.home, self.env(**(env or {})))
        proc = subprocess.run(["/bin/sh", str(script)] + list(args), env=full, cwd=str(self.home),
                              input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=timeout)
        return Run(proc.returncode, proc.stdout, proc.stderr)

    def install(self, *extra: str, source: Path = REPO, env: Optional[Dict[str, Optional[str]]] = None,
                script: Path = INSTALLER) -> Run:
        """The real dev install of this tree: ``install --source <repo> --home <home> --allow-unsigned-dev --yes
        --no-packages --json`` (A4 hand-off 2.1), plus ``extra``."""
        args = ["install", "--source", str(source), "--home", str(self.home), "--allow-unsigned-dev", "--yes",
                "--no-packages", "--json"] + list(extra)
        return self.df(*args, script=script, env=env)

    # -- Kerberos -----------------------------------------------------------------------------------------
    def keytab(self, principal: str = GROUP_P, name: Optional[str] = None) -> Path:
        """A fake keytab (text, one principal per line) at ~/.krb5/<account>.keytab."""
        kdir = self.home / ".krb5"
        kdir.mkdir(exist_ok=True)
        os.chmod(str(kdir), 0o700)
        path = kdir / (name or "%s.keytab" % self.account)
        path.write_text("# fake keytab (tests/fakes/README.md)\n3 %s\n" % principal)
        os.chmod(str(path), 0o600)
        return path

    def cache_file(self, ccname: str) -> Path:
        """Where the shims keep the cache KRB5CCNAME=ccname (below SHIM_KRB5_ROOT)."""
        name = ccname[len("FILE:"):] if ccname.startswith("FILE:") else ccname
        assert name.startswith("/tmp/krb5cc"), name
        return self.krb / name.lstrip("/")

    def cache(self, ccname: str, principal: str, lifetime: int = 86400) -> Path:
        """A fake credential cache (the shims' text format) for KRB5CCNAME=ccname."""
        import time
        now = int(time.time())
        path = self.cache_file(ccname)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n" % (principal, now, now + lifetime))
        os.chmod(str(path), 0o600)
        return path

    def caches(self) -> List[str]:
        """The cache files below SHIM_KRB5_ROOT/tmp, as FILE: names."""
        return sorted("FILE:/tmp/" + p.name for p in (self.krb / "tmp").iterdir() if p.name.startswith("krb5cc"))

    # -- logs -----------------------------------------------------------------------------------------------
    def calls(self, cmd=None) -> List[dict]:
        return read_shim_log(self.log, cmd=cmd)

    def clear(self) -> None:
        self.log.write_text("")

    # -- installed state ------------------------------------------------------------------------------------
    @property
    def current(self) -> Path:
        return self.home / ".mu2edaq" / "current"

    def installed_json(self) -> dict:
        return json.loads((self.current / "INSTALLED.json").read_text())


def snapshot(root: Path, skip: Sequence[str] = ()) -> Dict[str, tuple]:
    """{relative path: (mode, size, mtime_ns, sha-ish content)} of every entry below ``root`` (symlinks not
    followed). ``skip`` lists relative path prefixes to leave out."""
    out = {}  # type: Dict[str, tuple]
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(str(root)):
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            rel = str(path.relative_to(root))
            if any(rel == s or rel.startswith(s.rstrip("/") + "/") for s in skip):
                continue
            st = path.lstat()
            if path.is_symlink():
                out[rel] = ("link", os.readlink(str(path)))
            elif path.is_file():
                out[rel] = (st.st_mode, st.st_size, st.st_mtime_ns, path.read_bytes())
            else:
                out[rel] = (st.st_mode, None, st.st_mtime_ns, None)
    return out


def diff(before: Dict[str, tuple], after: Dict[str, tuple]) -> List[str]:
    changes = []
    for key in sorted(set(before) | set(after)):
        if key not in after:
            changes.append("removed %s" % key)
        elif key not in before:
            changes.append("created %s" % key)
        elif before[key] != after[key]:
            changes.append("changed %s" % key)
    return changes


def load_validator():
    """D's stdlib draft-07 validator (tests/fixtures/D/jsonschema_lite.py)."""
    sys.path.insert(0, str(TESTS / "fixtures" / "D"))
    try:
        import jsonschema_lite  # noqa: E402
    finally:
        sys.path.pop(0)
    return jsonschema_lite


# ------------------------------------------------------------------------------------------------------------
# Interactive shells on a pseudo-terminal
# ------------------------------------------------------------------------------------------------------------
def marker(kind: str, n: int) -> str:
    """A command whose OUTPUT is "XMARK-<n>" (the echoed input never matches)."""
    if kind == "tcsh":
        return "echo XMARK-`expr %d + 0`" % n
    return "echo XMARK-$((%d + 0))" % n


def pty_session(kind: str, rig: Rig, commands: Sequence[str], env: Optional[Dict[str, Optional[str]]] = None,
                login: bool = False, timeout: float = 60):
    """Start an interactive ``kind`` shell on a pty, wait until it reads commands, run each of ``commands``
    (one line each, waiting for its completion marker), then exit. Returns the Transcript."""
    script = [(None, marker(kind, 1) + "\n")]
    n = 1
    for command in commands:
        n += 1
        script.append((r"XMARK-%d\b" % (n - 1), "%s; %s\n" % (command, marker(kind, n))))
    script.append((r"XMARK-%d\b" % n, "exit\n"))
    return layout.run_pty(kind, rig.home, script, env=env if env is not None else rig.env(), timeout=timeout,
                          login=login)


def parse_env(text: str) -> Dict[str, str]:
    """``env``/``printenv`` output -> {name: value}; continuation lines of multi-line values are dropped."""
    out = {}  # type: Dict[str, str]
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def parse_names(text: str, kind: str) -> Dict[str, str]:
    """Alias and function names: tcsh ``alias`` (name TAB value), sh/bash ``alias`` (``[alias ]name='v'``),
    bash ``declare -F`` (``declare -f name`` -> "()")."""
    out = {}  # type: Dict[str, str]
    for line in text.splitlines():
        if kind == "tcsh":
            name, _, value = line.partition("\t")
            if name:
                out[name] = value
            continue
        m = re.match(r"^declare -f[a-z]* (\S+)$", line)
        if m:
            out[m.group(1)] = "()"
            continue
        m = re.match(r"^(?:alias )?([^=\s]+)=(.*)$", line)
        if m:
            value = m.group(2)
            if len(value) >= 2 and value[0] == value[-1] == "'":
                value = value[1:-1].replace("'\\''", "'")
            out[m.group(1)] = value
    return out


def capture(kind: str, rig: Rig, env: Optional[Dict[str, Optional[str]]] = None, login: bool = False,
            extra: Sequence[str] = (), tag: str = "cap"):
    """(transcript, environment, names) of an interactive ``kind`` shell at its first prompt (after ``extra``
    commands). The data travel through files outside the home (``<rig.tmp>/<tag>.*``)."""
    envf = rig.tmp / ("%s.env" % tag)
    namef = rig.tmp / ("%s.names" % tag)
    for f in (envf, namef):
        if f.exists():
            f.unlink()
    if kind == "tcsh":
        dump = "printenv > %s; alias > %s" % (envf, namef)
    else:
        # bash started as sh defines real functions too; dash has no declare (its error is dropped)
        dump = "env > %s; { alias; declare -F; } > %s 2>/dev/null" % (envf, namef)
    tr = pty_session(kind, rig, list(extra) + [dump], env=env, login=login)
    environ = parse_env(envf.read_text()) if envf.exists() else {}
    names = parse_names(namef.read_text(), kind) if namef.exists() else {}
    return tr, environ, names


# ------------------------------------------------------------------------------------------------------------
# Signed release repositories (throwaway keys only; never the release key)
# ------------------------------------------------------------------------------------------------------------
#: What a release commit carries for the installer's git archive (INTERFACES 8 step 2: runtime home ssh
#: keys config man VERSION; man/ since contract 1.5). Deploy's payload tree is narrower (no man/).
RELEASE_PATHS = ("runtime", "home", "ssh", "config", "keys", "man")


def _junk(_dir: str, names: List[str]) -> List[str]:
    return [n for n in names if n in ("__pycache__", ".DS_Store") or n.endswith((".pyc", "~"))]


def a5():
    """Stream A5's key and repository fixtures (tests/fixtures/A5/a5_helpers.py)."""
    sys.path.insert(0, str(TESTS / "fixtures" / "A5"))
    try:
        import a5_helpers  # noqa: E402
    finally:
        sys.path.pop(0)
    return a5_helpers


def release_tree(repo, version: str, signers_asc: str, fprs: Sequence[str], mutate=None) -> None:
    """Write this tree's release content into the work tree of an A5 ReleaseRepo: runtime/ home/ ssh/
    config/ keys/ man/ and VERSION, with the throwaway signers in config/release-signers.fpr and
    keys/release-signers.asc. ``mutate(work, version)`` may change files before the commit."""
    for name in RELEASE_PATHS:
        dest = repo.work / name
        if dest.exists():
            shutil.rmtree(str(dest))
        shutil.copytree(str(REPO / name), str(dest), ignore=_junk)
    (repo.work / "config" / "release-signers.fpr").write_text(
        "# throwaway test signers (stream X); never the release key\n" + "".join(f + "\n" for f in fprs))
    (repo.work / "keys" / "release-signers.asc").write_text(signers_asc)
    (repo.work / "VERSION").write_text(version + "\n")
    if mutate is not None:
        mutate(repo.work, version)
