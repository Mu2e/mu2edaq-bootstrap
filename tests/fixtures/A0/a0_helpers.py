"""Shared helpers for the stream A0 tests (tests/unit/test_A0_*.py, tests/shell/test_A0_*.py).

Self-contained on purpose: the common harness (tests/helpers, tests/fakes, conftest.py) is
written in parallel by stream E, so nothing here depends on it. Import with

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
    import a0_helpers as h
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
LIB = REPO / "runtime" / "lib"
GENERATED = REPO / "runtime" / "generated"
CONFIG = REPO / "config"
RENDER = REPO / "tools" / "render-config.py"
FIXTURE_CONFIG = HERE / "config"
GOLDEN_RT = HERE / "golden"            # a fake release dir: GOLDEN_RT/generated/*
GOLDEN = GOLDEN_RT / "generated"

BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
KNOB_PREFIX = "MU2EDAQ_DOTFILES_"


def clean_env(home, extra: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """A minimal, deterministic environment: nothing from the developer's shell leaks in."""
    env = {"PATH": BASE_PATH, "HOME": str(home), "LC_ALL": "C", "TERM": "dumb"}
    if extra:
        env.update(extra)
    return env


def _bash_major(path: str) -> Optional[int]:
    try:
        out = subprocess.run([path, "-c", 'echo "${BASH_VERSINFO[0]}"'], capture_output=True,
                             text=True, timeout=10).stdout.strip()
        return int(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _candidates(name: str, extra: Sequence[str]) -> List[str]:
    out = []
    found = shutil.which(name)
    if found:
        out.append(found)
    out.extend(p for p in extra if os.path.exists(p))
    return out


def find_bashes() -> List[Tuple[str, int]]:
    """Every distinct bash on this machine: [(path, major)], e.g. macOS 3.2 and Homebrew 5."""
    seen = {}
    for path in _candidates("bash", ["/bin/bash", "/usr/bin/bash", "/opt/homebrew/bin/bash",
                                     "/usr/local/bin/bash"]):
        real = os.path.realpath(path)
        if real in seen:
            continue
        major = _bash_major(path)
        if major:
            seen[real] = (path, major)
    return sorted(seen.values(), key=lambda pm: pm[1])


def find_dash() -> Optional[str]:
    c = _candidates("dash", ["/bin/dash", "/usr/bin/dash"])
    return c[0] if c else None


def find_tcsh() -> Optional[str]:
    c = _candidates("tcsh", ["/bin/tcsh", "/usr/bin/tcsh"])
    return c[0] if c else None


def bash5() -> Optional[str]:
    for path, major in find_bashes():
        if major >= 5:
            return path
    return None


def posix_shells() -> List[Tuple[str, List[str]]]:
    """(id, argv prefix) for every POSIX sh flavour the runtime must support here."""
    shells: List[Tuple[str, List[str]]] = []
    for path, major in find_bashes():
        shells.append(("bash%d" % major, [path]))
    for path, major in find_bashes():
        shells.append(("posix-bash%d" % major, [path, "--posix"]))
    dash = find_dash()
    if dash:
        shells.append(("dash", [dash]))
    if os.path.exists("/bin/sh"):
        shells.append(("sh", ["/bin/sh"]))
    return shells


def bash_shells() -> List[Tuple[str, List[str]]]:
    return [(i, a) for i, a in posix_shells() if i.startswith("bash")]


POSIX_SHELLS = posix_shells()
POSIX_IDS = [s[0] for s in POSIX_SHELLS]


def run(argv: Sequence[str], env: Mapping[str, str], timeout: float = 60,
        input: Optional[str] = None, cwd=None) -> subprocess.CompletedProcess:
    """Run argv; stdout/stderr are decoded exactly (UTF-8, surrogateescape). Not text=True:
    universal-newline decoding would turn a CR in shell output into LF."""
    res = subprocess.run(list(argv), env=dict(env), capture_output=True, timeout=timeout,
                         input=None if input is None else input.encode("utf-8", "surrogateescape"),
                         cwd=cwd)
    res.stdout = res.stdout.decode("utf-8", "surrogateescape")
    res.stderr = res.stderr.decode("utf-8", "surrogateescape")
    return res


def run_sh(shell: Sequence[str], script: str, env: Mapping[str, str], timeout: float = 60,
           input: Optional[str] = None, cwd=None) -> subprocess.CompletedProcess:
    return run(list(shell) + ["-c", script], env, timeout=timeout, input=input, cwd=cwd)


def run_tcsh(script: str, env: Mapping[str, str], timeout: float = 60,
             cwd=None) -> subprocess.CompletedProcess:
    tcsh = find_tcsh()
    assert tcsh, "tcsh not available"
    return run([tcsh, "-f", "-c", script], env, timeout=timeout, cwd=cwd)


def sq(s) -> str:
    """Single-quote a string for a POSIX shell script."""
    return "'" + str(s).replace("'", "'\\''") + "'"


def parse_kv(stdout: str) -> Dict[str, str]:
    """Parse "NAME=value" lines (values must not contain newlines)."""
    out = {}
    for line in stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def load_yaml(path: Path):
    import yaml
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


HOME_RE = re.compile(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])")


def expand_default(value, home: str) -> str:
    """What a defaults.yaml value becomes at login time for a given HOME."""
    s = str(value) if value is not None else ""
    if s.startswith("~/"):
        s = "$HOME" + s[1:]
    return HOME_RE.sub(lambda _m: home, s)


def defaults_expected(config_dir: Path, home: str, sections=("env", "interactive")) -> Dict[str, str]:
    doc = load_yaml(config_dir / "defaults.yaml")
    out = {}
    for section in sections:
        for knob, value in (doc.get(section) or {}).items():
            out[KNOB_PREFIX + knob] = expand_default(value, home)
    return out


ALL_KNOBS = [
    "SKIP", "TRACE", "BANNER", "PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "KRB",
    "KRB_GROUP_KINIT", "KRB_PURGE_SHARED", "KRB_KEYTAB_DIR", "KRB_FALLBACK_KEYTAB",
    "KRB_PRINCIPAL", "KRB_REALM", "KRB_TIMEOUT", "KRB_COLLECTION_PERSON", "KRB_COLLECTION_WINDOW", "IDENTITY_AUTO", "IDENTITY_BIND", "VAULT_ADDR",
    "VAULT_KV_MOUNT", "VAULT_AUTH_PATH", "VAULT_LOGIN", "VAULT_SECRETS", "VAULT_TIMEOUT",
    "UPDATE_MODE", "UPDATE_REMOTE", "UPDATE_INTERVAL_H", "UPDATE_RETRY_H", "PROMPT_TIMEOUT",
    "SNOOZE_H", "INTEGRITY", "SECRETS_FILE",
]
ENV_PHASE_KNOBS = ["PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "SKIP", "TRACE"]


def print_vars_sh(names: Sequence[str]) -> str:
    """sh snippet printing NAME=<value> or NAME<unset> for each variable."""
    parts = []
    for n in names:
        parts.append('if [ -n "${%s+x}" ]; then printf "%%s=%%s\\n" %s "$%s"; '
                     'else printf "%%s<unset>\\n" %s; fi' % (n, n, n, n))
    return "\n".join(parts)


def render(config_dir: Path, out_dir: Path, *extra: str, env: Optional[Mapping[str, str]] = None):
    e = dict(os.environ if env is None else env)
    return subprocess.run([sys.executable, str(RENDER), "--config-dir", str(config_dir),
                           "--out", str(out_dir), *extra], capture_output=True, text=True,
                          env=e, timeout=120)
