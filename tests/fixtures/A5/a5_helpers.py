"""Shared helpers for the stream A5 tests (tests/shell/test_A5_*.py, tests/unit/test_A5_*.py).

Trust material is created at test time only. Every OpenPGP key is a throwaway ed25519 key in a
private GNUPGHOME with a short path under /tmp (gpg-agent's socket must fit in sun_path); the real
release key and the developer's keyring are never touched. Every git command run here uses
GIT_CONFIG_GLOBAL=/dev/null, GIT_CONFIG_NOSYSTEM=1, a throwaway HOME and explicit
commit.gpgSign=false / tag.gpgSign=false, because a developer's global configuration may sign tags
with the real release key. Release "remotes" are local bare repositories used through file:// URLs.

Import with::

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
    import a5_helpers as a5
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from helpers import layout  # noqa: E402
from helpers.shims import FAKES_BIN  # noqa: E402

RUNTIME = REPO / "runtime"
LIBEXEC = RUNTIME / "libexec"
LIB = RUNTIME / "lib"
SLOWGIT_DIR = HERE / "slowgit"

#: Directories searched for gpg/git/gpgconf besides PATH (Homebrew puts gpg in /opt/homebrew/bin).
_EXTRA_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")

#: Host name the hostname shim reports (short name mu2e-a5test-01).
FQDN = "mu2e-a5test-01.fnal.gov"
SHORT = "mu2e-a5test-01"
ACCOUNT = "mu2etest"

ZERO = "0" * 40


def which(name):
    # type: (str) -> Optional[str]
    path = os.environ.get("PATH", "") + os.pathsep + os.pathsep.join(_EXTRA_DIRS)
    return shutil.which(name, path=path)


GPG = which("gpg")
GPGCONF = which("gpgconf")
GIT = which("git")


def missing_tools(*names):
    # type: (str) -> List[str]
    return [n for n in names if not which(n)]


def runtime_path():
    # type: () -> str
    """PATH for the runtime helpers: the recording shims first, then the system path, then the
    directories of the real gpg and git when they are elsewhere (Homebrew gpg on macOS)."""
    dirs = [str(FAKES_BIN)] + layout.BASE_PATH.split(":")
    for tool in (GPG, GIT):
        if tool:
            d = os.path.dirname(tool)
            if d not in dirs:
                dirs.append(d)
    return ":".join(dirs)


def helper_env(home, shim_log, tmpdir=None, **extra):
    # type: (Path, Path, Optional[Path], str) -> Dict[str, str]
    """A clean environment (nothing of the developer's leaks in) for running runtime helpers."""
    env = {
        "HOME": str(home),
        "USER": ACCOUNT,
        "LOGNAME": ACCOUNT,
        "PATH": runtime_path(),
        "LC_ALL": "C",
        "TERM": "dumb",
        "SHIM_LOG": str(shim_log),
        "SHIM_PYTHON": sys.executable,
        "SHIM_GPG_PASSTHROUGH": "1",
        "SHIM_HOSTNAME_FQDN": FQDN,
        "SHIM_RECORD_ENV": "GNUPGHOME GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM GIT_TERMINAL_PROMPT",
    }
    if tmpdir is not None:
        Path(tmpdir).mkdir(parents=True, exist_ok=True)
        env["TMPDIR"] = str(tmpdir)
    if sys.platform == "darwin":
        env["BASH_SILENCE_DEPRECATION_WARNING"] = "1"
    for key, val in extra.items():
        if val is None:
            env.pop(key, None)
        else:
            env[key] = str(val)
    return env


def run(argv, env, timeout=120, input=None, cwd=None):
    # type: (Sequence[str], Dict[str, str], float, Optional[bytes], Optional[Path]) -> subprocess.CompletedProcess
    """Run argv with exactly ``env``; stdout/stderr decoded (UTF-8, backslashreplace)."""
    kw = {"input": input} if input is not None else {"stdin": subprocess.DEVNULL}
    res = subprocess.run([str(a) for a in argv], env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=timeout, cwd=None if cwd is None else str(cwd),
                         **kw)
    res.stdout = res.stdout.decode("utf-8", "backslashreplace")
    res.stderr = res.stderr.decode("utf-8", "backslashreplace")
    return res


# ---------------------------------------------------------------------------------------------
# Shells
# ---------------------------------------------------------------------------------------------

def _bash_major(path):
    # type: (str) -> Optional[int]
    try:
        out = subprocess.run([path, "-c", 'echo "${BASH_VERSINFO[0]}"'], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=10, env={"PATH": layout.BASE_PATH})
        return int(out.stdout.decode().strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def posix_shells():
    # type: () -> List[tuple]
    """(id, argv prefix) for every POSIX sh flavour present: each bash, bash --posix, dash, /bin/sh."""
    seen = {}
    for cand in (shutil.which("bash"), "/bin/bash", "/usr/bin/bash", "/opt/homebrew/bin/bash",
                 "/usr/local/bin/bash"):
        if cand and os.path.exists(cand):
            real = os.path.realpath(cand)
            if real not in seen:
                major = _bash_major(cand)
                if major:
                    seen[real] = (cand, major)
    bashes = sorted(seen.values(), key=lambda pm: pm[1])
    shells = [("bash%d" % m, [p]) for p, m in bashes]
    shells += [("posix-bash%d" % m, [p, "--posix"]) for p, m in bashes]
    dash = which("dash")
    if dash:
        shells.append(("dash", [dash]))
    if os.path.exists("/bin/sh"):
        shells.append(("sh", ["/bin/sh"]))
    return shells


POSIX_SHELLS = posix_shells()
POSIX_IDS = [s[0] for s in POSIX_SHELLS]


def sq(s):
    # type: (object) -> str
    return "'" + str(s).replace("'", "'\\''") + "'"


# ---------------------------------------------------------------------------------------------
# Throwaway OpenPGP keys
# ---------------------------------------------------------------------------------------------

class Signer(object):
    """One test key of a Keyring: fingerprint, armored public key, revocation certificate."""

    def __init__(self, keyring, name, fpr):
        self.keyring = keyring
        self.name = name
        self.fpr = fpr

    @property
    def pub(self):
        # type: () -> str
        return self.keyring.gpg("--armor", "--export", self.fpr).stdout

    @property
    def revocation(self):
        # type: () -> str
        """The revocation certificate gpg wrote at key generation, made importable (gpg prefixes
        its armor header with ':' so that it cannot be imported by accident)."""
        text = (Path(self.keyring.home) / "openpgp-revocs.d" / (self.fpr + ".rev")).read_text()
        return text.replace(":-----BEGIN PGP PUBLIC KEY BLOCK-----", "-----BEGIN PGP PUBLIC KEY BLOCK-----")

    def sign(self, payload, faked_time=None):
        # type: (bytes, Optional[str]) -> str
        """Armored detached signature of ``payload`` (``faked_time`` like 20200102T000000)."""
        args = ["--pinentry-mode", "loopback", "--passphrase", "", "--local-user", self.fpr,
                "--armor", "--detach-sign"]
        if faked_time:
            args = ["--faked-system-time", faked_time + "!"] + args
        res = self.keyring.gpg(*args, input=payload)
        assert "-----BEGIN PGP SIGNATURE-----" in res.stdout, res.stderr
        return res.stdout


class Keyring(object):
    """A throwaway GNUPGHOME holding the test signers (one gpg-agent for all of them)."""

    def __init__(self):
        if not GPG:
            raise RuntimeError("gpg is not installed")
        # Short path: gpg-agent puts its socket here when /run/user/<uid> does not exist.
        self.home = tempfile.mkdtemp(prefix="a5g", dir="/tmp")
        os.chmod(self.home, 0o700)
        self.signers = {}  # type: Dict[str, Signer]

    def env(self):
        # type: () -> Dict[str, str]
        return {"GNUPGHOME": self.home, "PATH": os.pathsep.join(_EXTRA_DIRS), "LC_ALL": "C",
                "HOME": self.home}

    def gpg(self, *args, **kw):
        # type: (str, object) -> subprocess.CompletedProcess
        res = subprocess.run([GPG, "--batch", "--no-tty"] + list(args), env=self.env(),
                             input=kw.get("input") or b"", stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=120)
        res.stdout = res.stdout.decode("utf-8", "replace")
        res.stderr = res.stderr.decode("utf-8", "replace")
        if kw.get("check", True) and res.returncode != 0:
            raise RuntimeError("gpg %s failed (%d): %s" % (" ".join(args), res.returncode, res.stderr))
        return res

    def generate(self, name, expire="never", faked_time=None):
        # type: (str, str, Optional[str]) -> Signer
        uid = "A5 Test Key %s <a5-%s@example.invalid>" % (name, name.lower())
        args = ["--pinentry-mode", "loopback", "--passphrase", "",
                "--quick-gen-key", uid, "ed25519", "sign", expire]
        if faked_time:
            args = ["--faked-system-time", faked_time + "!"] + args
        self.gpg(*args)
        out = self.gpg("--with-colons", "--list-keys", "=" + uid).stdout
        fpr = None
        for line in out.splitlines():
            fields = line.split(":")
            if fields[0] == "fpr":
                fpr = fields[9]
                break
        assert fpr and len(fpr) == 40, out
        signer = Signer(self, name, fpr)
        self.signers[name] = signer
        return signer

    def close(self):
        # type: () -> None
        if GPGCONF:
            subprocess.run([GPGCONF, "--homedir", self.home, "--kill", "all"], env=self.env(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        shutil.rmtree(self.home, ignore_errors=True)


def make_signers():
    # type: () -> Keyring
    """Keys A (the release signer), B (a rotated-in signer), C (never pinned), X (expired:
    created 2020-01-01, expired 2020-01-03) and R (revoked; its revocation certificate is in
    ``.revocation``)."""
    kr = Keyring()
    try:
        kr.generate("A")
        kr.generate("B")
        kr.generate("C")
        kr.generate("X", expire="2020-01-03", faked_time="20200101T000000")
        kr.generate("R")
    except BaseException:
        kr.close()
        raise
    return kr


# ---------------------------------------------------------------------------------------------
# Release repositories
# ---------------------------------------------------------------------------------------------

def git_env(home):
    # type: (Path) -> Dict[str, str]
    """Isolated environment for the tests' own git commands (never the developer's config)."""
    path = os.pathsep.join([os.path.dirname(GIT)] + list(_EXTRA_DIRS)) if GIT else os.pathsep.join(_EXTRA_DIRS)
    return {
        "PATH": path,
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "A5 Test",
        "GIT_AUTHOR_EMAIL": "a5@example.invalid",
        "GIT_COMMITTER_NAME": "A5 Test",
        "GIT_COMMITTER_EMAIL": "a5@example.invalid",
        "GNUPGHOME": os.devnull,
        "LC_ALL": "C",
    }


_GIT_SAFE = ["-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false", "-c",
             "tag.forceSignAnnotated=false", "-c", "init.defaultBranch=main",
             "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always"]


def git(cwd, *args, **kw):
    # type: (Path, str, object) -> str
    env = kw.get("env") or git_env(Path(cwd))
    res = subprocess.run([GIT] + _GIT_SAFE + [str(a) for a in args], cwd=str(cwd), env=env,
                         input=kw.get("input") or b"", stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, timeout=120)
    if kw.get("check", True) and res.returncode != 0:
        raise RuntimeError("git %s failed (%d): %s" % (" ".join(map(str, args)), res.returncode,
                                                       res.stderr.decode("utf-8", "replace")))
    return res.stdout.decode("utf-8", "replace").strip()


class ReleaseRepo(object):
    """A work tree that makes release commits and tags, and a bare 'remote' served by file://."""

    def __init__(self, root):
        # type: (Path) -> None
        self.root = Path(root)
        self.work = self.root / "work"
        self.bare = self.root / "remote.git"
        self.home = self.root / "githome"
        for d in (self.work, self.bare, self.home):
            d.mkdir(parents=True, exist_ok=True)
        self.env = git_env(self.home)
        git(self.work, "init", "-q", env=self.env)
        git(self.bare, "init", "-q", "--bare", env=self.env)
        self.url = "file://" + str(self.bare)
        self._clock = 1796000000

    def commit(self, version, keys=None, fprs=None, files=None):
        # type: (Optional[str], Optional[str], Optional[Iterable[str]], Optional[Dict[str, str]]) -> str
        """Commit a release tree: VERSION (unless None), keys/release-signers.asc and
        config/release-signers.fpr when given, plus ``files``. Returns the commit id."""
        vfile = self.work / "VERSION"
        if version is None:
            if vfile.exists():
                vfile.unlink()
        else:
            vfile.write_text(version + "\n")
        if keys is not None:
            (self.work / "keys").mkdir(exist_ok=True)
            (self.work / "keys" / "release-signers.asc").write_text(keys)
        if fprs is not None:
            (self.work / "config").mkdir(exist_ok=True)
            (self.work / "config" / "release-signers.fpr").write_text(
                "# test pinned list\n" + "".join(f + "\n" for f in fprs))
        for rel, text in (files or {}).items():
            p = self.work / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        git(self.work, "add", "-A", env=self.env)
        git(self.work, "commit", "-q", "--allow-empty", "-m", "release %s" % version, env=self.env)
        return git(self.work, "rev-parse", "HEAD", env=self.env)

    def tag(self, name, commit, signer=None, header=None, faked_time=None, message=None,
            signature=None, obj_type="commit"):
        # type: (str, str, Optional[Signer], Optional[str], Optional[str], Optional[str], Optional[str], str) -> str
        """Create refs/tags/<name> as an annotated tag object (git mktag). ``header`` is the
        name inside the tag object (default ``name``); ``signer`` signs it (detached, armored,
        appended as git does); ``signature`` appends a ready-made signature block instead."""
        self._clock += 60
        payload = ("object %s\ntype %s\ntag %s\ntagger A5 Test <a5@example.invalid> %d +0000\n\n%s\n"
                   % (commit, obj_type, header or name, self._clock, message or "release " + name))
        data = payload
        if signer is not None:
            data += signer.sign(payload.encode(), faked_time=faked_time)
        elif signature is not None:
            data += signature
        oid = git(self.work, "mktag", input=data.encode(), env=self.env)
        git(self.work, "update-ref", "refs/tags/" + name, oid, env=self.env)
        return oid

    def lightweight(self, name, commit):
        # type: (str, str) -> None
        git(self.work, "update-ref", "refs/tags/" + name, commit, env=self.env)

    def delete_tag(self, name):
        # type: (str) -> None
        git(self.work, "update-ref", "-d", "refs/tags/" + name, env=self.env)

    def publish(self):
        # type: () -> None
        """Make the bare remote hold exactly the work tree's branch and tags."""
        git(self.work, "push", "-q", "--force", "--prune", str(self.bare),
            "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*", env=self.env)

    def clone(self, dest):
        # type: (Path) -> Path
        git(self.root, "clone", "-q", self.url, str(dest), env=self.env)
        return Path(dest)

    def rev(self, ref, cwd=None):
        # type: (str, Optional[Path]) -> str
        return git(cwd or self.work, "rev-parse", ref, env=self.env)


# ---------------------------------------------------------------------------------------------
# Installed homes
# ---------------------------------------------------------------------------------------------

INSTALLED_BASE = {
    "COMMIT": ZERO,
    "INSTALLED_AT": "2026-12-08T15:04:05Z",
    "INSTALLED_BY": "harness@" + SHORT,
    "ACCOUNT": ACCOUNT,
    "HOST_CLASS": "mc2",
    "STUB_API": "1",
    "SIGNER_FPR": "",
    "DEPLOY_RUN": "",
}


def set_installed(home, version, release_id=None):
    # type: (Path, str, Optional[str]) -> None
    """Rewrite INSTALLED.* of the current release with VERSION=version, then its MANIFEST."""
    rel = layout.current_release(home)
    values = dict(INSTALLED_BASE, VERSION=version, RELEASE_ID=release_id or rel.name)
    layout.write_installed(rel, values)
    manifest = layout.write_manifest(home, rel)
    layout.write_installed(rel, values, manifest_sha256=layout.sha256_file(manifest))


def strip_stubs(home):
    # type: (Path) -> None
    """Remove the login stubs (and their release copies) so that an interactive test shell reads
    no rc file: the tail is then run by the test alone, never also by the drivers (A1/A2)."""
    rel = layout.current_release(home)
    for src_name, dest in layout.STUB_MAP:
        for p in (home / dest, rel / "home" / (src_name[:-3] if src_name.endswith(".in") else src_name)):
            if p.is_file() or p.is_symlink():
                p.unlink()


def a5_home(tmp_path, repo_root=REPO, version="v1.0.0", stubs=False):
    # type: (Path, Path, str, bool) -> Path
    """make_installed_home, with INSTALLED VERSION=version and, unless ``stubs``, no login stubs;
    the MANIFEST is rewritten so that the home is clean."""
    home = layout.make_installed_home(tmp_path, repo_root)
    if not stubs:
        strip_stubs(home)
    set_installed(home, version)
    return home


def pin(home, signers, keys=None):
    # type: (Path, Iterable[Signer], Optional[str]) -> Path
    """Write state/trust-pinned/{signers.fpr,release-signers.asc} (INTERFACES 9.3)."""
    signers = list(signers)
    tp = home / ".mu2edaq" / "state" / "trust-pinned"
    tp.mkdir(parents=True, exist_ok=True)
    (tp / "signers.fpr").write_text("# pinned by the test\n" + "".join(s.fpr + "\n" for s in signers))
    (tp / "release-signers.asc").write_text(keys if keys is not None else "".join(s.pub for s in signers))
    return tp / "signers.fpr"


def write_latest(home, status, tag="-", obj="-", commit="-", epoch=None, host=SHORT):
    # type: (Path, str, str, str, str, Optional[int], str) -> Path
    st = home / ".mu2edaq" / "state"
    st.mkdir(parents=True, exist_ok=True)
    if epoch is None:
        epoch = int(time.time())
    path = st / "latest"
    path.write_text("%s %s %s %s %d %s\n" % (status, tag, obj, commit, epoch, host))
    return path


def read_latest(home):
    # type: (Path) -> Optional[List[str]]
    path = home / ".mu2edaq" / "state" / "latest"
    if not path.exists():
        return None
    text = path.read_text()
    assert text.endswith("\n") and text.count("\n") == 1, repr(text)
    fields = text.split()
    assert len(fields) == 6, repr(text)
    return fields
