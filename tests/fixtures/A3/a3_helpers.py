"""Shared helpers for the stream A3 tests (tests/shell/test_A3_*.py, tests/unit/test_A3_*.py).

Builds a release directory from the repository's runtime/ (with replaceable generated/ tables),
a test HOME, a private Kerberos root and the environment the helpers run in, and runs a helper
the way the shells consume it:

    sh:   eval "$(helper --sh ...)"         in bash (--norc --noprofile) or dash
    csh:  eval "`helper --csh ...`"         in tcsh -f

The code the helper printed, its exit status and the consumer's environment afterwards are
returned. Everything stays below tmp_path: SHIM_KRB5_ROOT relocates /tmp/krb5cc*, HOME is a
temporary directory, the uid is fake (SHIM_ID_UID). Import with

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
    import a3_helpers as h

Python 3.9, standard library only (plus the stream E harness in tests/helpers).
"""

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from helpers.layout import BASE_PATH, find_bash  # noqa: E402
from helpers.shims import FAKES_BIN, read_shim_log  # noqa: E402

RUNTIME = REPO / "runtime"
FIXTURE_BIN = HERE / "bin"          # tty, ssh-add
GKT_BIN = HERE / "gkt-bin"          # get-kerberos-ticket stub
UID = "55438"
ACCOUNT = "mu2eshift"
TTY = "/dev/pts/7"
OTHER_TTY = "/dev/pts/1"
REALM = "FNAL.GOV"
PERSON = "testpersona"
PERSON_P = PERSON + "@" + REALM
PERSON_B = "testpersonb"
GROUP_P = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
DELEGATED = "FILE:/tmp/krb5cc_%s_AbC123" % UID
SHARED = "FILE:/tmp/krb5cc_%s" % UID
OURS = "FILE:/tmp/krb5cc_%s_mu2e_0123456789abcdef" % UID
OURS_RE = re.compile(r"^FILE:/tmp/krb5cc_%s_mu2e_[0-9a-f]{16}$" % UID)
VAULT_ADDR = "https://vault.test:8200"
TOKEN = "s.A3TESTTOKEN0123456789"
PEOPLE_TSV = "%s\tTest Persona\t%s@example.org\n%s\t-\t-\n" % (PERSON, PERSON, PERSON_B)

SESSION = "libexec/mu2edaq-session"
IDENTITY = "libexec/mu2edaq-identity"
SECRETS = "libexec/mu2edaq-secrets"
DOTENV = "libexec/mu2edaq-dotenv"

PERSON_VARS = ("MU2EDAQ_PERSON", "MU2EDAQ_PERSON_SRC", "MU2EDAQ_PERSON_TTY", "GIT_AUTHOR_NAME",
               "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "GIT_SSH_COMMAND")
VAULT_VARS = ("VAULT_TOKEN", "BAO_TOKEN", "MU2EDAQ_VAULT_TTY")
KRB_VARS = ("KRB5CCNAME", "MU2EDAQ_KRB_CC", "MU2EDAQ_KRB_TTY")
GIT_IDENT_VARS = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
GIT = shutil.which("git", path=BASE_PATH)    # the consumers find git on BASE_PATH too

# Consumer code, the same in sh and tcsh: commit in a new repository below HOME (the consumer's
# cwd) with whatever identity the eval left, and print the identity git recorded.
GIT_COMMIT_AFTER = ("git init -q gitrepo && cd gitrepo && git commit -q --allow-empty -m a3 && "
                    "git log -1 '--format=GITID:%an|%ae|%cn|%ce'")


def which(name: str, extra: Sequence[str] = ()) -> Optional[str]:
    found = shutil.which(name, path=os.environ.get("PATH", "") + os.pathsep + BASE_PATH)
    if found:
        return found
    for p in extra:
        if os.access(p, os.X_OK):
            return p
    return None


def find_dash() -> Optional[str]:
    return which("dash", ("/bin/dash", "/usr/bin/dash"))


def find_tcsh() -> Optional[str]:
    return which("tcsh", ("/bin/tcsh", "/usr/bin/tcsh"))


def has_timeout1() -> bool:
    """GNU timeout(1) on BASE_PATH: df_timeout then kills whole process groups (EL)."""
    return shutil.which("timeout", path=BASE_PATH) is not None


def sq(s) -> str:
    """Single-quote for sh (and for csh, as long as s has no ' or !)."""
    return "'" + str(s).replace("'", "'\\''") + "'"


# --------------------------------------------------------------------------------------------
# Release directory and HOME
# --------------------------------------------------------------------------------------------

def make_rt(tmp_path: Path, people: Optional[str] = PEOPLE_TSV, secrets: Optional[str] = None,
            accounts: Optional[str] = None) -> Path:
    """A release directory tmp_path/rel/rt: a copy of runtime/ (modes kept), with
    generated/people.tsv, secrets.tsv and accounts.tsv replaced when given (None keeps the
    repository's file; "" writes an empty one)."""
    rt = tmp_path / "rel" / "rt"
    if not rt.exists():
        shutil.copytree(str(RUNTIME), str(rt), symlinks=False)
    gen = rt / "generated"
    for name, text in (("people.tsv", people), ("secrets.tsv", secrets), ("accounts.tsv", accounts)):
        if text is not None:
            (gen / name).write_text(text)
    return rt


def make_home(tmp_path: Path, keytab: bool = True, key: bool = True) -> Path:
    """tmp_path/home/<ACCOUNT> with ~/.krb5/<ACCOUNT>.keytab (GROUP_P) and ~/.ssh/id_<person>_ed25519."""
    home = tmp_path / "home" / ACCOUNT
    (home / ".krb5").mkdir(parents=True, exist_ok=True)
    ssh = home / ".ssh"
    ssh.mkdir(mode=0o700, exist_ok=True)
    if keytab:
        write_keytab(home / ".krb5" / (ACCOUNT + ".keytab"), [GROUP_P])
    if key:
        (ssh / ("id_%s_ed25519" % PERSON)).write_text("fake key\n")
    return home


def write_keytab(path: Path, principals: Sequence[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# fake keytab (tests/fakes format)\n" +
                    "".join("2 %s\n" % p for p in principals))
    os.chmod(str(path), 0o600)
    return path


def cache_path(krb_root: Path, ccname: str) -> Path:
    """The file a cache name maps to under SHIM_KRB5_ROOT (only /tmp/krb5cc* moves; a KEYRING or
    KCM collection is one file, collection/<KEYRING|KCM>_<uid>, tests/fakes/lib/krb5.sh)."""
    if ccname.startswith("KEYRING:persistent:"):
        return Path(str(krb_root)) / "collection" / ("KEYRING_" + ccname.split(":")[2])
    if ccname.startswith("KCM:"):
        return Path(str(krb_root)) / "collection" / ("KCM_" + (ccname.split(":")[1] or UID))
    name = ccname[5:] if ccname.startswith("FILE:") else ccname
    if name.startswith("/tmp/krb5cc"):
        return Path(str(krb_root) + name)
    return Path(name)


def write_cache(krb_root: Path, ccname: str, principal: str, lifetime: int = 86400,
                flags: Optional[str] = None, age: int = 0) -> Path:
    """Write a fake cache. ``flags`` (the klist -f letters, e.g. "fFRIA" for a forwarded ticket) and
    ``age`` (seconds since the ticket's start time; negative = in the future) are for the
    collection caches of the 1.7 (krb collections) rows; the expiry stays ``lifetime`` from now."""
    path = cache_path(krb_root, ccname)
    path.parent.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    text = ("fake-krb5-ccache 1\nprincipal %s\nissued %d\nexpires %d\n"
            % (principal, now - age, now + lifetime))
    if flags is not None:
        text += "flags %s\n" % flags
    path.write_text(text)
    os.chmod(str(path), 0o600)
    return path


def read_cache_principal(krb_root: Path, ccname: str) -> Optional[str]:
    path = cache_path(krb_root, ccname)
    try:
        text = path.read_text()
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("principal "):
            return line.split(" ", 1)[1]
    return None


def base_env(tmp_path: Path, home: Path, shim_log: str, extra: Optional[Mapping[str, Optional[str]]] = None,
             tty: Optional[str] = TTY, gkt: bool = False, fixture_bin: bool = True) -> Dict[str, str]:
    """env -i environment for a helper run: fakes first on PATH, HOME, fake uid/user, private
    Kerberos root, fake tty (A3_TTY; None = the real tty), Vault address of the tests.
    ``extra`` entries override; a None value removes the variable."""
    krb_root = tmp_path / "krb"
    (krb_root / "tmp").mkdir(parents=True, exist_ok=True)
    path = [str(FAKES_BIN), BASE_PATH]
    if gkt:
        path.insert(0, str(GKT_BIN))
    if fixture_bin:
        path.insert(0, str(FIXTURE_BIN))
    env = {
        "PATH": ":".join(path),
        "HOME": str(home),
        "USER": ACCOUNT,
        "LOGNAME": ACCOUNT,
        "TERM": "dumb",
        "LC_ALL": "C",
        "SHIM_LOG": shim_log,
        "SHIM_PYTHON": sys.executable,
        "SHIM_KRB5_ROOT": str(krb_root),
        "SHIM_ID_UID": UID,
        "SHIM_ID_USER": ACCOUNT,
        "SHIM_HOSTNAME_FQDN": "mu2e-mgr-01.fnal.gov",
        "MU2EDAQ_DOTFILES_VAULT_ADDR": VAULT_ADDR,
    }
    if tty is not None:
        env["A3_TTY"] = tty
    if sys.platform == "darwin":
        env["BASH_SILENCE_DEPRECATION_WARNING"] = "1"
    for k, v in (extra or {}).items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = str(v)
    return env


# --------------------------------------------------------------------------------------------
# Running helpers
# --------------------------------------------------------------------------------------------

class Run(NamedTuple):
    rc: int                 # the helper's exit status
    code: str               # what the helper printed on stdout (the code)
    err: str                # stderr of the whole run (helper notes)
    env: Dict[str, str]     # the consumer's environment after the eval
    consumer_rc: int
    secs: float
    out: str                # the consumer's own stdout (extra commands)


CONSUMERS = ("bash", "dash", "tcsh")

# Interpreter that runs the helper for each consumer: the production shebang (/bin/sh, which
# is bash in posix mode on EL and macOS) for bash and tcsh, dash for dash.
HELPER_SHELL = {"bash": "/bin/sh", "dash": "dash", "tcsh": "/bin/sh"}

_WRAPPER = r'''#!/bin/sh
# a3-run CODEFILE RCFILE CMD...: run CMD with stdout on a pipe, keep a copy of the code and the
# exit status (the consumer evals what this prints).
code=$1 rcf=$2
shift 2
{ "$@"; echo "$?" >"$rcf"; } | tee "$code"
'''


def consumer_path(consumer: str) -> str:
    import pytest  # local: the module stays importable without pytest
    if consumer == "bash":
        return find_bash()[0]
    found = find_dash() if consumer == "dash" else find_tcsh()
    if not found:
        required = os.environ.get("MU2EDAQ_TEST_REQUIRE_SHELLS", "").split()
        if consumer in required:
            raise RuntimeError("%s is required here but not installed" % consumer)
        pytest.skip("%s is not installed" % consumer)
    return found


def helper_interp(consumer: str) -> str:
    interp = HELPER_SHELL[consumer]
    if interp == "dash":
        return consumer_path("dash")
    return interp


def run_helper(consumer: str, rt: Path, helper: str, args: Sequence[str], env: Mapping[str, str],
               work: Path, after: str = "", timeout: float = 60, interp: Optional[str] = None) -> Run:
    """Run ``<interp> rt/helper args`` inside ``consumer`` the way the shells consume it and
    return the code, status, stderr and the consumer's environment afterwards. ``after`` is
    extra consumer code run after the eval (its stdout is returned as .out)."""
    work.mkdir(parents=True, exist_ok=True)
    wrapper = work / "a3-run"
    if not wrapper.exists():
        wrapper.write_text(_WRAPPER)
    code_f, rc_f, env_f = work / "code.txt", work / "rc.txt", work / "env.txt"
    for f in (code_f, rc_f, env_f):
        if f.exists():
            f.unlink()
    shell = consumer_path(consumer)
    interp = interp or helper_interp(consumer)
    words = " ".join(sq(w) for w in ["/bin/sh", str(wrapper), str(code_f), str(rc_f), interp,
                                     str(rt / helper)] + list(args))
    if consumer == "tcsh":
        script = 'eval "`%s`"\n%s\nenv > %s\n' % (words, after, sq(env_f))
        argv = [shell, "-f", "-c", script]
    else:
        script = 'eval "$(%s)"\n%s\nenv > %s\n' % (words, after, sq(env_f))
        argv = [shell, "--norc", "--noprofile", "-c", script] if consumer == "bash" else [shell, "-c", script]
    start = time.monotonic()
    proc = subprocess.run(argv, env=dict(env), cwd=str(env.get("HOME", work)), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    secs = time.monotonic() - start
    rc_text = rc_f.read_text().strip() if rc_f.exists() else ""
    return Run(rc=int(rc_text) if rc_text.isdigit() else -1,
               code=code_f.read_text() if code_f.exists() else "",
               err=proc.stderr.decode("utf-8", "replace"),
               env=parse_env(env_f.read_text() if env_f.exists() else ""),
               consumer_rc=proc.returncode, secs=secs,
               out=proc.stdout.decode("utf-8", "replace"))


def run_direct(rt: Path, helper: str, args: Sequence[str], env: Mapping[str, str], interp: str = "/bin/sh",
               timeout: float = 60, stdin: bytes = b"") -> subprocess.CompletedProcess:
    """Run the helper directly (stdout = the code), decoded."""
    start = time.monotonic()
    proc = subprocess.run([interp, str(rt / helper)] + list(args), env=dict(env),
                          cwd=str(env.get("HOME", "/")), input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)
    proc.secs = time.monotonic() - start
    proc.stdout = proc.stdout.decode("utf-8", "replace")
    proc.stderr = proc.stderr.decode("utf-8", "replace")
    return proc


def parse_env(text: str) -> Dict[str, str]:
    """``env`` output to a dict (values in these tests have no newlines)."""
    env = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
                env[k] = v
    return env


def calls(shim_log: str, cmd=None) -> List[dict]:
    return read_shim_log(shim_log, cmd=cmd)


def notes(err: str, prog: str) -> List[str]:
    return [l for l in err.splitlines() if l.startswith(prog + ":")]


def code_lines_are_eval_only(code: str, mode: str) -> bool:
    """Every line of the code is one statement of the forms lib/emit.sh produces."""
    if mode == "sh":
        pat = re.compile(r"^(export [A-Za-z_][A-Za-z0-9_]*='.*';|unset [A-Za-z_][A-Za-z0-9_]*;"
                         r"|[A-Za-z_][A-Za-z0-9_]*='.*';)$")
    else:
        pat = re.compile(r"^(setenv [A-Za-z_][A-Za-z0-9_]* '[^'!\\`$]*';"
                         r"|unsetenv [A-Za-z_][A-Za-z0-9_]*; unset [A-Za-z_][A-Za-z0-9_]*;"
                         r"|set [A-Za-z_][A-Za-z0-9_]*='[^'!\\`$]*';)$")
    return all(pat.match(l) for l in code.splitlines() if l)


def git_env(tmp_path: Path, home: Path) -> Dict[str, str]:
    """Environment entries for running git hermetically after an eval: HOME/.gitconfig holds
    the setting of the managed .gitconfig (A6) that the identity has to satisfy,
    user.useConfigOnly=true, and no name or email; no system or XDG configuration, no
    prompt, no pager, no editor."""
    (home / ".gitconfig").write_text("[user]\n\tuseConfigOnly = true\n[init]\n\tdefaultBranch = main\n")
    xdg = tmp_path / "xdg"
    xdg.mkdir(exist_ok=True)
    return {"GIT_CONFIG_NOSYSTEM": "1", "XDG_CONFIG_HOME": str(xdg), "GIT_TERMINAL_PROMPT": "0",
            "GIT_PAGER": "cat", "GIT_EDITOR": "false"}


def git_recorded(out: str) -> Optional[Tuple[str, ...]]:
    """(author name, author email, committer name, committer email) printed by GIT_COMMIT_AFTER."""
    m = re.search(r"^GITID:([^|\n]*)\|([^|\n]*)\|([^|\n]*)\|([^|\n]*)$", out, re.M)
    return m.groups() if m else None


def cc_class(cc: Optional[str], uid: str = UID, ssh_connection: bool = False) -> str:
    """Python oracle of df_cc_class (INTERFACES 10)."""
    if cc in (None, "", "KCM:"):
        return "shared"
    if cc in ("FILE:/tmp/krb5cc_%s" % uid, "/tmp/krb5cc_%s" % uid, "KCM:%s" % uid,
              "KEYRING:persistent:%s" % uid):
        return "shared"
    if cc.startswith("FILE:/tmp/krb5cc_%s_mu2e_" % uid):
        return "ours"
    if re.match(r"^FILE:/tmp/krb5cc_%s_[A-Za-z0-9]{6,16}$" % uid, cc):  # 1.7 (krb): sshd's XXXX<6 random>
        return "delegated"
    if cc.startswith("KCM:%s:" % uid) and len(cc) > len("KCM:%s:" % uid) and ssh_connection:
        return "delegated"
    return "other"


def tmp_krb5cc_leftovers(uid: str = UID) -> List[str]:
    """Files /tmp/krb5cc_<uid>* in the REAL /tmp (there must never be any)."""
    try:
        return sorted(n for n in os.listdir("/tmp") if n.startswith("krb5cc_%s" % uid))
    except OSError:
        return []


def mode_of(path: Path) -> int:
    return stat.S_IMODE(os.stat(str(path)).st_mode)
