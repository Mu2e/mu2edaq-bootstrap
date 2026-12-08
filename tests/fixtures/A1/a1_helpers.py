"""Shared helpers for the stream A1 tests (tests/shell/test_A1_*.py): the sh/bash login runtime.

Import with::

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
    import a1_helpers as a1

Builds on the stream E harness (tests/helpers/layout.py: make_installed_home, run_shell, run_pty;
tests/fakes: recording shims). What this module adds:

* ``install(tmp_path)``: an installed home whose release libexec/ holds the contract stubs of
  mu2edaq-session, mu2edaq-tail, mu2edaq-secrets and mu2edaq-identity from
  tests/fixtures/A1/libexec (streams A3 and A5 own the real ones; a real helper copied from
  runtime/libexec is replaced or removed, so the tests do not depend on another stream's code).
* fragment and local-file writers, broken-install fixtures, the stub log reader.
* ``run_nproc1``: runs a shell with RLIMIT_NPROC=1, so that any fork fails loudly. Together with
  ``shim_dir`` (a PATH directory in which every command name records its call) it proves the
  "builtins only" rule of the ENV phase.

Python 3.9, standard library only.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from helpers import layout  # noqa: E402  (stream E harness)

STUB_DIR = HERE / "libexec"
STUB_NAMES = ("mu2edaq-session", "mu2edaq-tail", "mu2edaq-secrets", "mu2edaq-identity")
RUNTIME = REPO / "runtime"
HOME_STUBS = ("bashrc", "bash_profile", "bash_logout", "profile")
SAFE_LINE = "mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor"
#: INTERFACES section 4: the fixed fragment names of sh.d.
FRAGMENTS = ("10-path", "12-manpath", "14-env", "20-session", "30-identity", "40-tools",
             "50-aliases", "55-functions", "60-prompt", "70-secrets", "80-host", "85-account")
ENV_FRAGMENTS = ("10-path", "12-manpath", "14-env")
#: The legacy aliases (50-aliases) and 40-tools' sshx/nodes.
LEGACY_ALIASES = ("ll", "l", "rgrep", "ccgrep", "hgrep", "srcgrep", "less", "setup_online",
                  "setup-online", "daq-status", "start-daq", "stop-daq", "restart_ots")
TOOL_ALIASES = ("sshx", "nodes")
IDENTITY_NAMES = ("mu2e-identity", "mu2e-krb", "mu2e-vault-login", "mu2e-whoami")
LEGACY_PS1 = r"[\[\e[34m\]\u@\h\[\e[0m\]: \[\e[32m\]\W\[\e[0m\]]: "
#: An environment in which the EL /etc/bashrc does nothing (its double-sourcing guard); the macOS
#: one returns early in non-interactive shells anyway.
QUIET_ETC_BASHRC = {"BASHRCSOURCED": "Y"}


# --------------------------------------------------------------------------------------------
# Installed homes
# --------------------------------------------------------------------------------------------

def release(home):
    # type: (Path) -> Path
    """The release directory ``current`` points to."""
    return layout.current_release(home)


def write(path, text, mode=0o644):
    # type: (Path, str, int) -> Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.chmod(str(path), mode)
    return path


def install(tmp_path, stubs=STUB_NAMES, account="mu2etest", release_id="test"):
    # type: (Path, Sequence[str], str, str) -> Path
    """make_installed_home plus the A1 stub helpers in the release's libexec/ (see module doc).
    Helpers not listed in ``stubs`` are absent, real ones included."""
    home = layout.make_installed_home(tmp_path, REPO, account=account, release_id=release_id)
    libexec = release(home) / "libexec"
    libexec.mkdir(exist_ok=True)
    for name in STUB_NAMES:
        target = libexec / name
        if target.exists() or target.is_symlink():
            target.unlink()
        if name in stubs:
            shutil.copyfile(str(STUB_DIR / name), str(target))
            os.chmod(str(target), 0o755)
    return home


def fragment(home, name, text, mode=0o644):
    # type: (Path, str, str, int) -> Path
    """Add (or replace) sh.d/<name> in the current release."""
    return write(release(home) / "sh.d" / name, text, mode)


def local(home, name, text, mode=0o644):
    # type: (Path, str, str, int) -> Path
    """Write ~/.mu2edaq/local/<name> (env.sh, interactive.sh, logout.sh, functions.d/x.sh ...)."""
    return write(Path(home) / ".mu2edaq" / "local" / name, text, mode)


def dotfiles_env(home, text, mode=0o640):
    # type: (Path, str, int) -> Path
    return write(Path(home) / ".mu2edaq" / "dotfiles.env", text, mode)


def stub_env(tmp_path, extra=None):
    # type: (Path, Optional[Dict[str, str]]) -> Dict[str, str]
    """A1_STUB_LOG in tmp_path (empty file) plus ``extra``."""
    log = Path(tmp_path) / "a1-stubs.log"
    log.write_text("")
    env = {"A1_STUB_LOG": str(log)}
    env.update(extra or {})
    return env


def stub_calls(env_or_path):
    # type: (Union[Dict[str, str], Path, str]) -> List[str]
    """The lines the stub helpers logged (one per call)."""
    path = env_or_path["A1_STUB_LOG"] if isinstance(env_or_path, dict) else env_or_path
    try:
        return [l for l in Path(path).read_text().splitlines() if l]
    except OSError:
        return []


# Broken installs (DESIGN B.11) ---------------------------------------------------------------

def break_install(home, how):
    # type: (Path, str) -> None
    """Damage an installed home in one of the ways B.11 lists.

    ``dangling-current``: current points to a release that does not exist.
    ``no-current``: the current symlink is gone.
    ``no-init``: the release has no init/ directory (a release copied half-way).
    ``no-core``: lib/core.sh is missing.
    ``syntax-error``: sh.d/15-broken.sh does not parse (and a later fragment must still run).
    ``exit``: sh.d/15-exit.sh calls exit 7.
    ``set-e``: sh.d/15-sete.sh turns on set -e (and set -u).
    ``noisy-local``: ~/.mu2edaq/local/env.sh prints, reads stdin, sets -x and changes directory.
    ``unreadable-dotfiles-env``: ~/.mu2edaq/dotfiles.env exists with mode 000.
    ``no-generated``: the release has no generated/ directory.
    """
    home = Path(home)
    rel = release(home)
    cur = home / ".mu2edaq" / "current"
    if how == "dangling-current":
        cur.unlink()
        os.symlink("releases/vanished-release", str(cur))
    elif how == "no-current":
        cur.unlink()
    elif how == "no-init":
        shutil.rmtree(str(rel / "init"))
    elif how == "no-core":
        (rel / "lib" / "core.sh").unlink()
    elif how == "no-generated":
        shutil.rmtree(str(rel / "generated"))
    elif how == "syntax-error":
        fragment(home, "15-broken.sh", "echo broken-out\nif then fi (\necho never\n")
    elif how == "exit":
        fragment(home, "15-exit.sh", "echo exit-frag-out\nexit 7\n")
    elif how == "set-e":
        fragment(home, "15-sete.sh", "set -e\nset -u\n")
    elif how == "noisy-local":
        local(home, "env.sh", "echo local-env-out\necho local-env-err >&2\nread -r _a1_line\n"
                              "set -x\ncd /\n")
    elif how == "unreadable-dotfiles-env":
        dotfiles_env(home, "MU2EDAQ_DOTFILES_SKIP=10-path\n", mode=0o000)
    else:
        raise ValueError("unknown breakage %r" % how)


BREAKAGES = ("dangling-current", "no-current", "no-init", "no-core", "no-generated", "syntax-error",
             "exit", "set-e", "noisy-local", "unreadable-dotfiles-env")


# --------------------------------------------------------------------------------------------
# Running shells
# --------------------------------------------------------------------------------------------

def shell_names_available(*kinds):
    # type: (str) -> bool
    return all(layout.shell_path(k) for k in kinds)


def sq(text):
    # type: (str) -> str
    """Single-quote for sh."""
    return "'" + str(text).replace("'", "'\\''") + "'"


def kv_lines(text, prefix="A1:"):
    # type: (str, str) -> Dict[str, str]
    """Parse lines ``A1:NAME=value`` printed by a test command."""
    out = {}
    for line in text.splitlines():
        if line.startswith(prefix) and "=" in line:
            k, v = line[len(prefix):].split("=", 1)
            out[k] = v
    return out


def print_vars(names, prefix="A1:"):
    # type: (Iterable[str], str) -> str
    """sh code printing ``A1:NAME=value`` (``<unset>`` when unset) for each name."""
    return "; ".join('if [ -n "${%s+x}" ]; then printf "%%s\\n" "%s%s=$%s"; else printf "%%s\\n" "%s%s=<unset>"; fi'
                     % (n, prefix, n, n, prefix, n) for n in names)


def run_nproc1(argv, home, env, stdin=b"", timeout=40.0):
    # type: (Sequence[str], Path, Dict[str, str], bytes, float) -> subprocess.CompletedProcess
    """Run ``argv`` with ``env -i``-style ``env`` and RLIMIT_NPROC=1: any fork (an external
    command, a subshell, a command substitution, a pipeline) fails, and the shell says so on
    stderr ("fork: ...", "Cannot fork"). Exec without fork still works. Not enforced for root."""
    import resource

    def limit():
        _soft, hard = resource.getrlimit(resource.RLIMIT_NPROC)
        resource.setrlimit(resource.RLIMIT_NPROC, (1, hard))

    return subprocess.run(list(argv), input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, cwd=str(home), timeout=timeout, preexec_fn=limit,
                          start_new_session=True)


RECORDER = """#!/bin/sh
# Every command name in this directory runs this script: it records the call and fails.
printf '%s\\n' "${0##*/} $*" >>"${A1_FORK_LOG:-/dev/null}"
exit 127
"""


def shim_dir(path, extra_names=()):
    # type: (Path, Iterable[str]) -> Path
    """A directory in which every executable name of /usr/bin, /bin, /usr/sbin, /sbin (and
    ``extra_names``) is a symlink to a recorder that appends "<name> <args>" to $A1_FORK_LOG.
    With PATH set to this directory alone, any external command the code runs is recorded."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    recorder = path / ".a1-recorder"
    recorder.write_text(RECORDER)
    os.chmod(str(recorder), 0o755)
    names = set(extra_names)
    for d in ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/usr/local/bin"):
        try:
            for entry in os.listdir(d):
                names.add(entry)
        except OSError:
            continue
    names.update(("hostname", "id", "tty", "uname", "cat", "grep", "sed", "awk", "tr", "head",
                  "getconf", "nproc", "kinit", "klist", "kdestroy", "curl", "git", "ssh", "bao",
                  "vault", "gpg", "python3", "date", "readlink", "realpath", "dirname", "basename",
                  "ls", "mkdir", "rm", "touch", "printenv", "env", "sleep", "stat", "timeout"))
    for name in names:
        if not name or name.startswith(".") or "/" in name:
            continue
        link = path / name
        if not link.exists():
            try:
                os.symlink(".a1-recorder", str(link))
            except OSError:
                pass
    return path


def fork_log_lines(path):
    # type: (Path) -> List[str]
    try:
        return [l for l in Path(path).read_text().splitlines() if l]
    except OSError:
        return []


def bash_version():
    # type: () -> Tuple[int, ...]
    return layout.find_bash()[1]


def is_root():
    # type: () -> bool
    return hasattr(os, "geteuid") and os.geteuid() == 0


def proc_online_cpus():
    # type: () -> Optional[int]
    """The CPU count /sys/devices/system/cpu/online describes, computed in Python (or None)."""
    try:
        text = Path("/sys/devices/system/cpu/online").read_text().strip()
    except OSError:
        return None
    n = 0
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            n += int(b) - int(a) + 1
        else:
            int(part)
            n += 1
    return n


def kernel_short_hostname():
    # type: () -> Optional[str]
    try:
        return Path("/proc/sys/kernel/hostname").read_text().strip().split(".")[0] or None
    except OSError:
        return None
