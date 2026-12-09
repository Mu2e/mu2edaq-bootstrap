"""Helpers for the stream A4 tests (tests/shell/test_A4_*.py): fixture release repositories,
the mu2edaq-dotfiles runner and tree snapshots. Python 3.9, standard library only.

The code under test is copied from this worktree (runtime/bin/mu2edaq-dotfiles and
runtime/lib/*.sh) into a fixture source tree. The pieces other streams own (home/ stubs,
init drivers, one fragment per shell, the tag verifier, ssh fragments, A6's generated tables)
come from tests/fixtures/A4/tree/, a minimal stand-in that follows docs/INTERFACES.md. Each
release is an annotated tag vX.Y.Z of a local git repository reached through file:// URLs;
nothing touches the network or the real home.

    import a4_helpers as h
    repo = h.Repo(tmp_path / "repo"); repo.release("0.9.0")
    home = h.new_home(tmp_path); h.clone_into(repo.path, home, "v0.9.0")
    res = h.run_df(home, ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR],
                   tmp_path=tmp_path)
"""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
TREE = HERE / "tree"
LEGACY = HERE / "legacy"
FAKES_BIN = REPO_ROOT / "tests" / "fakes" / "bin"
BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

#: Signer the accepting verifier stub reports (and the fixture's config/release-signers.fpr).
TEST_FPR = "0123456789ABCDEF0123456789ABCDEF01234567"
#: A second fingerprint (key rotation).
OTHER_FPR = "89ABCDEF0123456789ABCDEF0123456789ABCDEF"
STUB_HEADER = "# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/"
STUB_MAP = (("bashrc", ".bashrc"), ("bash_profile", ".bash_profile"), ("bash_logout", ".bash_logout"),
            ("profile", ".profile"), ("cshrc", ".cshrc"), ("login", ".login"), ("logout", ".logout"),
            ("gitconfig", ".gitconfig"), ("ssh_config", ".ssh/config"))
#: Install checkpoints of lib/install.sh (DF_TEST_KILL_AT), in order.
CHECKPOINTS = ("lock", "verify", "stage", "render", "manifest", "smoke", "rename", "backup", "adopt",
               "stubs", "stubs-mid", "swap", "swap-mid", "trust", "history", "homeid", "gc", "end")
#: Top-level keys of status --json (INTERFACES 9.4).
STATUS_KEYS = ("schema collected_at host short account uid home home_stat home_id installed version commit "
               "release_id installed_at installed_by host_class stub_api safe_mode integrity legacy clone "
               "update lock backups trust packages shells kerberos ssh git vault secrets_scan issues "
               "exit_code").split()
A4_LIBS = ("common.sh", "core.sh", "emit.sh", "install.sh", "status.sh", "packages.sh")


def sha256_bytes(data):
    # type: (bytes) -> str
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    # type: (Union[str, Path]) -> str
    return sha256_bytes(Path(path).read_bytes())


# ---------------------------------------------------------------------------------------------
# git
# ---------------------------------------------------------------------------------------------
def git_env(extra=None):
    # type: (Optional[Mapping[str, str]]) -> Dict[str, str]
    """An environment where git ignores every user/system configuration (no signing, no hooks)."""
    env = {
        "PATH": BASE_PATH,
        "HOME": str(HERE),  # never written: GIT_CONFIG_GLOBAL points to /dev/null
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "A4 test", "GIT_AUTHOR_EMAIL": "a4@example.invalid",
        "GIT_COMMITTER_NAME": "A4 test", "GIT_COMMITTER_EMAIL": "a4@example.invalid",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }
    if extra:
        env.update(extra)
    return env


def git(cwd, *args):
    # type: (Union[str, Path], str) -> str
    res = subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false",
                          "-c", "tag.gpgsign=false"] + list(args), cwd=str(cwd), env=git_env(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if res.returncode != 0:
        raise RuntimeError("git %s failed in %s: %s" % (" ".join(args), cwd, res.stderr.decode(errors="replace")))
    return res.stdout.decode()


# ---------------------------------------------------------------------------------------------
# Fixture trees and repositories
# ---------------------------------------------------------------------------------------------
def build_tree(dst, version="0.9.0", edits=None, verifier="accept", tools_tsv="", packages_tsv=""):
    # type: (Path, str, Optional[Mapping[str, Optional[Union[str, bytes]]]], str, str, str) -> Path
    """Write a release source tree into ``dst`` (repository layout: runtime/, home/, ssh/, keys/,
    config/, VERSION). ``edits`` maps a relative path to new content (str/bytes) or None
    (delete). ``tools_tsv``/``packages_tsv`` replace generated/{tools,packages}.tsv (default:
    empty tables, so the packages step needs no network)."""
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "runtime" / "lib").mkdir(parents=True, exist_ok=True)
    (dst / "runtime" / "bin").mkdir(parents=True, exist_ok=True)
    for name in A4_LIBS:
        shutil.copyfile(str(REPO_ROOT / "runtime" / "lib" / name), str(dst / "runtime" / "lib" / name))
    shutil.copyfile(str(REPO_ROOT / "runtime" / "bin" / "mu2edaq-dotfiles"),
                    str(dst / "runtime" / "bin" / "mu2edaq-dotfiles"))
    os.chmod(str(dst / "runtime" / "bin" / "mu2edaq-dotfiles"), 0o755)
    # status, verify and repair run the one integrity scanner (contract 1.4, OD-3).
    (dst / "runtime" / "libexec").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(REPO_ROOT / "runtime" / "libexec" / "mu2edaq-integrity"),
                    str(dst / "runtime" / "libexec" / "mu2edaq-integrity"))
    os.chmod(str(dst / "runtime" / "libexec" / "mu2edaq-integrity"), 0o755)
    gen = dst / "runtime" / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    for src in sorted((REPO_ROOT / "runtime" / "generated").iterdir()):
        if src.is_file():
            shutil.copyfile(str(src), str(gen / src.name))
    shutil.copytree(str(TREE), str(dst), dirs_exist_ok=True)
    for rel in ("runtime/libexec/mu2edaq-verify-tag",):
        os.chmod(str(dst / rel), 0o755)
    if verifier == "reject":
        shutil.copyfile(str(HERE / "verify-tag-reject"), str(dst / "runtime/libexec/mu2edaq-verify-tag"))
        os.chmod(str(dst / "runtime/libexec/mu2edaq-verify-tag"), 0o755)
    (gen / "tools.tsv").write_text(tools_tsv)
    (gen / "packages.tsv").write_text(packages_tsv)
    (dst / "VERSION").write_text(version + "\n")
    for rel, content in (edits or {}).items():
        path = dst / rel
        if content is None:
            if path.exists():
                path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
        if rel.startswith("runtime/libexec/") or rel.startswith("runtime/bin/"):
            os.chmod(str(path), 0o755)
    return dst


class Repo(object):
    """A local release repository; ``release()`` commits a tree and tags it vX.Y.Z (annotated)."""

    def __init__(self, path):
        # type: (Path) -> None
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        if not (self.path / ".git").exists():
            git(self.path, "init", "-q")

    @property
    def url(self):
        # type: () -> str
        return "file://" + str(self.path)

    def release(self, version, edits=None, verifier="accept", tag=True, **kw):
        # type: (str, Optional[Mapping[str, Optional[Union[str, bytes]]]], str, bool, object) -> str
        for child in list(self.path.iterdir()):
            if child.name == ".git":
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(str(child))
            else:
                child.unlink()
        build_tree(self.path, version=version, edits=edits, verifier=verifier, **kw)
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "-m", "release %s" % version)
        if tag:
            git(self.path, "tag", "-a", "v" + version, "-m", "v" + version)
        return git(self.path, "rev-parse", "HEAD").strip()

    def commit_of(self, tag):
        # type: (str) -> str
        return git(self.path, "rev-parse", tag + "^{commit}").strip()


def new_home(tmp_path, name="mu2etest"):
    # type: (Path, str) -> Path
    home = Path(tmp_path).resolve() / "home" / name
    home.mkdir(parents=True, exist_ok=True)
    return home


def clone_into(repo_path, home, tag=None):
    # type: (Path, Path, Optional[str]) -> Path
    """Clone the fixture repository into ~/.mu2edaq/bootstrap (detached at ``tag``)."""
    dest = Path(home) / ".mu2edaq" / "bootstrap"
    dest.parent.mkdir(parents=True, exist_ok=True)
    git(dest.parent, "clone", "-q", "file://" + str(repo_path), str(dest))
    if tag:
        git(dest, "checkout", "-q", "--detach", tag)
    return dest


def script_in(home):
    # type: (Path) -> Path
    return Path(home) / ".mu2edaq" / "bootstrap" / "runtime" / "bin" / "mu2edaq-dotfiles"


def shells():
    # type: () -> List[Tuple[str, List[str]]]
    """POSIX shells to run the installer with: /bin/sh, dash and bash --posix where present."""
    found = [("sh", ["/bin/sh"])]
    for cand in ("/bin/dash", "/usr/bin/dash"):
        if os.access(cand, os.X_OK):
            found.append(("dash", [cand]))
            break
    for cand in ("/bin/bash", "/usr/bin/bash"):
        if os.access(cand, os.X_OK):
            found.append(("bash-posix", [cand, "--posix"]))
            break
    return found


def base_env(tmp_path, real_home=None, extra=None):
    # type: (Path, Optional[Path], Optional[Mapping[str, Optional[str]]]) -> Dict[str, str]
    """The environment of a run: fakes first on PATH, HOME = ``real_home`` (a separate test
    directory standing for the real home), TMPDIR in tmp_path, deterministic account and host."""
    tmp_path = Path(tmp_path)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    log = tmp_path / "shim.log"
    if not log.exists():
        log.write_text("")
    if real_home is None:
        real_home = tmp_path / "realhome"
    Path(real_home).mkdir(parents=True, exist_ok=True)
    # Private Kerberos caches (status, doctor) are looked for here, never in the real /tmp.
    ccache = tmp_path / "ccache"
    ccache.mkdir(exist_ok=True)
    env = {
        "PATH": "%s:%s" % (FAKES_BIN, BASE_PATH),
        "HOME": str(real_home),
        "LC_ALL": "C",
        "TMPDIR": str(tmpdir),
        "SHIM_LOG": str(log),
        "SHIM_PYTHON": sys.executable,
        "SHIM_ID_USER": "mu2etest",
        "SHIM_ID_UID": str(os.getuid()),
        "SHIM_HOSTNAME_FQDN": "mu2e-trk-01.fnal.gov",
        "SHIM_KRB5_ROOT": str(tmp_path / "krb5root"),
        "DF_CCACHE_DIR": str(ccache),
        "MU2EDAQ_DOTFILES_UPDATE_REMOTE": "file://" + str(tmp_path / "no-such-remote"),
    }
    for key, val in (extra or {}).items():
        if val is None:
            env.pop(key, None)
        else:
            env[key] = str(val)
    return env


class Run(object):
    """Outcome of run_df: rc, out, err, and json (parsed stdout, or None)."""

    def __init__(self, rc, out, err, argv):
        self.rc = rc
        self.out = out
        self.err = err
        self.argv = argv
        self.json = None
        try:
            self.json = json.loads(out) if out.strip().startswith("{") else None
        except ValueError:
            self.json = None

    def __repr__(self):
        return "Run(rc=%r, argv=%r)\n--- stdout ---\n%s\n--- stderr ---\n%s" % (
            self.rc, self.argv, self.out[-4000:], self.err[-4000:])


def run_df(home, args, tmp_path, script=None, shell=None, env=None, real_home=None, use_home_opt=True,
           timeout=240, stdin=b""):
    # type: (Optional[Path], Sequence[str], Path, Optional[Path], Optional[Sequence[str]], Optional[Mapping[str, Optional[str]]], Optional[Path], bool, float, bytes) -> Run
    """Run mu2edaq-dotfiles. ``script`` defaults to the clone in ``home``. With
    ``use_home_opt`` the command gets ``--home HOME`` while the environment's HOME is
    ``real_home``; otherwise HOME=home itself."""
    script = Path(script) if script else script_in(home)
    argv = list(shell or ["/bin/sh"]) + [str(script)] + list(args)
    if home is not None and use_home_opt:
        argv += ["--home", str(home)]
    run_env = base_env(tmp_path, real_home=real_home if use_home_opt else home, extra=env)
    res = subprocess.run(argv, env=run_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         timeout=timeout, input=stdin, cwd=str(tmp_path))
    return Run(res.returncode, res.stdout.decode("utf-8", "replace"), res.stderr.decode("utf-8", "replace"), argv)


def install(home, tmp_path, version="v0.9.0", extra_args=(), **kw):
    # type: (Path, Path, str, Sequence[str], object) -> Run
    return run_df(home, ["install", "--version", version, "--trust-fingerprint", TEST_FPR, "--json",
                         "--no-packages"] + list(extra_args), tmp_path, **kw)


# ---------------------------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------------------------
def mu(home):
    # type: (Path) -> Path
    return Path(home) / ".mu2edaq"


def current_id(home):
    # type: (Path) -> Optional[str]
    link = mu(home) / "current"
    if not link.is_symlink():
        return None
    return os.readlink(str(link)).rsplit("/", 1)[-1]


def release_dirs(home):
    # type: (Path) -> List[str]
    rel = mu(home) / "releases"
    return sorted(p.name for p in rel.iterdir()) if rel.is_dir() else []


def backups(home):
    # type: (Path) -> List[str]
    bk = mu(home) / "backups"
    return sorted(p.name for p in bk.iterdir()) if bk.is_dir() else []


def mode(path):
    # type: (Union[str, Path]) -> int
    return stat.S_IMODE(os.lstat(str(path)).st_mode)


def installed_vars(release_dir):
    # type: (Path) -> Dict[str, str]
    out = {}
    for line in (Path(release_dir) / "INSTALLED.sh").read_text().splitlines():
        key, _, val = line.partition("=")
        out[key[len("MU2EDAQ_DF_"):]] = val.strip("'")
    return out


def snapshot(root, exclude=()):
    # type: (Path, Iterable[str]) -> Dict[str, Tuple[str, int, str]]
    """{relpath: (kind, mode, sha256-or-link-target)} for everything under ``root`` (no
    following of symlinks). Directories are listed too, so creations and removals show up."""
    root = Path(root)
    exclude = tuple(exclude)
    snap = {}
    for dirpath, dirnames, filenames in os.walk(str(root)):
        rel_dir = os.path.relpath(dirpath, str(root))
        for name in sorted(dirnames + filenames):
            full = os.path.join(dirpath, name)
            rel = os.path.normpath(os.path.join(rel_dir, name))
            if any(rel == e or rel.startswith(e + "/") for e in exclude):
                continue
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode):
                snap[rel] = ("link", 0, os.readlink(full))
            elif stat.S_ISDIR(st.st_mode):
                snap[rel] = ("dir", stat.S_IMODE(st.st_mode), "")
            else:
                snap[rel] = ("file", stat.S_IMODE(st.st_mode), sha256_file(full))
    return snap


def stub_bytes(release_dir, dest):
    # type: (Path, str) -> bytes
    for name, d in STUB_MAP:
        if d == dest:
            return (Path(release_dir) / "home" / name).read_bytes()
    raise KeyError(dest)
