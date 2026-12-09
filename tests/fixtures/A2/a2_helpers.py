"""Shared helpers of the stream A2 (csh/tcsh runtime) tests: tests/shell/test_A2_*.py.

Python 3.9, standard library plus PyYAML. Builds on the stream E harness (tests/helpers/layout.py:
make_installed_home, run_shell, run_pty) and the shims of tests/fakes. The tests import this
module with ``sys.path.insert(0, <this directory>)``.

Stub helpers: ``tests/fixtures/A2/libexec/`` holds test stubs of the helpers other streams own
(mu2edaq-session, -identity, -secrets and -dotenv: A3; mu2edaq-tail: A5). They follow
docs/INTERFACES.md sections 7 and 10, print their code through the release's real lib/emit.sh, and
record each call as one line in ``$A2_STUB_LOG``. ``a2_home`` installs them over the release's
``libexec/``, so the tests do not depend on those streams' work in progress.
"""

import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TESTS = REPO / "tests"
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from helpers import layout  # noqa: E402
from helpers.layout import make_installed_home, run_pty, run_shell  # noqa: E402

RUNTIME = REPO / "runtime"
STUB_LIBEXEC = HERE / "libexec"
STUB_NAMES = ("mu2edaq-session", "mu2edaq-identity", "mu2edaq-secrets", "mu2edaq-dotenv", "mu2edaq-tail")
STUB_HEADER = layout.STUB_HEADER

#: Every csh file stream A2 owns (INTERFACES section 1).
HOME_STUBS = [REPO / "home" / n for n in ("cshrc", "login", "logout")]
INIT_FILES = [RUNTIME / "init" / n for n in ("csh.csh.in", "login.csh.in", "logout.csh")]


def csh_files():
    # type: () -> List[Path]
    """All csh files of stream A2: home stubs, init drivers, csh.d, functions.d, lib, host.d,
    account.d (the *.csh ones)."""
    files = list(HOME_STUBS) + list(INIT_FILES)
    files += sorted((RUNTIME / "csh.d").glob("*.csh"))
    for sub in ("functions.d", "lib", "host.d", "account.d"):
        files += sorted((RUNTIME / sub).glob("*.csh"))
    return [f for f in files if f.is_file()]


#: The fixed fragment table of INTERFACES section 4: NN-name -> phase.
FRAGMENTS = (
    ("10-path", "ENV"), ("12-manpath", "ENV"), ("14-env", "ENV"),
    ("20-session", "INT"), ("30-identity", "INT"), ("40-tools", "INT"), ("50-aliases", "INT"),
    ("55-functions", "INT"), ("60-prompt", "INT"), ("70-secrets", "INT"), ("80-host", "INT"),
    ("85-account", "INT"),
)

#: Alias names an interactive csh defines on a host that has no host.d file (INTERFACES 4):
#: 30-identity, 40-tools, 50-aliases, 55-functions (functions.d/ejc.csh).
EXPECTED_ALIASES = {
    "30-identity": ("mu2e-identity", "mu2e-krb", "mu2e-vault-login", "mu2e-whoami"),
    "40-tools": ("sshx", "nodes"),
    "50-aliases": ("ll", "l", "rgrep", "ccgrep", "hgrep", "srcgrep", "less", "setup_online",
                   "setup-online", "daq-status", "start-daq", "stop-daq", "restart_ots"),
    "55-functions": ("ejc",),
}

#: host.d/mu2e-dcs-01: the CRV aliases (DESIGN A.2, B.5).
CRV_ALIASES = {
    "crv-poe": "python3 ~/CRVFirmware/scripts/poe_ctl.py",
    "crv-cmd": "python3 ~/CRVFirmware/scripts/rocCmd.py",
    "crv-roc1": "telnet 192.168.157.91 5003",
    "crv-roc2": "telnet 192.168.157.92 5003",
}

#: The ENV-phase knobs (core.sh "df_cfg_load env").
ENV_KNOBS = ("PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "SKIP", "TRACE")

SAFE_LINE = "mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor"


# ------------------------------------------------------------------------------------------------
# Installed homes
# ------------------------------------------------------------------------------------------------

def install_stubs(home, names=STUB_NAMES):
    # type: (Path, Iterable[str]) -> Path
    """Copy the stub helpers into the current release's libexec/ (mode 0755). Returns the
    release directory."""
    rt = layout.current_release(home)
    (rt / "libexec").mkdir(exist_ok=True)
    for name in names:
        dest = rt / "libexec" / name
        if dest.exists():
            dest.unlink()
        shutil.copyfile(str(STUB_LIBEXEC / name), str(dest))
        os.chmod(str(dest), 0o755)
    return rt


def a2_home(tmp_path, account="mu2etest", stubs=True):
    # type: (Path, str, bool) -> Path
    """make_installed_home plus the stub helpers."""
    home = make_installed_home(tmp_path, REPO, account=account)
    if stubs:
        install_stubs(home)
    return home


def empty_home(tmp_path, account="mu2etest"):
    # type: (Path, str) -> Path
    """A HOME without any rc file, for baselines (what the system rc files alone produce)."""
    home = Path(tmp_path).resolve() / "empty" / account
    home.mkdir(parents=True, exist_ok=True)
    return home


def stub_env(tmp_path, **extra):
    # type: (Path, str) -> Dict[str, str]
    """Environment entries for the stubs: A2_STUB_LOG (created empty) and A2_STUB_DIR."""
    log = Path(tmp_path) / "a2-stub.log"
    if not log.exists():
        log.write_text("")
    env = {"A2_STUB_LOG": str(log), "A2_STUB_DIR": str(tmp_path)}
    env.update({k: str(v) for k, v in extra.items()})
    return env


def stub_calls(env, name=None):
    # type: (Dict[str, str], Optional[str]) -> List[Dict[str, str]]
    """Records of the stub log: [{"name": "session", "mode": "csh", "login": "0", ...}]."""
    path = Path(env["A2_STUB_LOG"])
    records = []
    if not path.exists():
        return records
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        head, _, rest = line.partition(" ")
        rec = {"name": head}
        for m in re.finditer(r"(\w+)=(\S*(?: (?!\w+=)\S+)*)", rest):
            rec[m.group(1)] = m.group(2)
        if name is None or head == name:
            records.append(rec)
    return records


def short_host():
    # type: () -> str
    """The short host name as tcsh computes it ($HOST:ar: gethostname up to the first dot)."""
    return socket.gethostname().split(".")[0]


def write(path, text, mode=0o644):
    # type: (Path, str, int) -> Path
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.chmod(str(path), mode)
    return path


def release(home):
    # type: (Path) -> Path
    return layout.current_release(home)


# ------------------------------------------------------------------------------------------------
# Running tcsh
# ------------------------------------------------------------------------------------------------

def tcsh_path():
    # type: () -> str
    return layout.require_shell("tcsh")


def tcsh_script(tmp_path, body, env=None, cwd=None, stdin=b"", timeout=20):
    # type: (Path, str, Optional[Dict[str, str]], Optional[Path], bytes, float) -> subprocess.CompletedProcess
    """Run ``body`` as a tcsh -f script (no rc file is read) with exactly ``env``."""
    script = Path(tmp_path) / ("a2-script-%d.csh" % len(list(Path(tmp_path).glob("a2-script-*.csh"))))
    script.write_text(body + "\n")
    base = {"PATH": layout.BASE_PATH}
    if env:
        base.update(env)
    return subprocess.run([tcsh_path(), "-f", str(script)], input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=base, cwd=str(cwd or tmp_path), timeout=timeout)


def run_script_file(home, script, env=None, stdin=b"", timeout=10):
    # type: (Path, Path, Optional[Dict[str, Optional[str]]], bytes, float) -> layout.Result
    """``tcsh SCRIPT`` (a csh script reads ~/.cshrc first), like run_shell but with a script."""
    exe = tcsh_path()
    child_env = layout.shell_env(home, env)
    proc = subprocess.run([exe, str(script)], input=stdin, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=child_env, cwd=str(home), timeout=timeout,
                          start_new_session=True)
    return layout.Result(proc.returncode, proc.stdout.decode("utf-8", "backslashreplace"),
                         proc.stderr.decode("utf-8", "backslashreplace"), 0.0)


def run_interactive(kind, home, cmd, env=None, login=False, timeout=30):
    # type: (str, Path, str, Optional[Dict[str, Optional[str]]], bool, float) -> layout.Transcript
    """Start an interactive ``kind`` shell on a pseudo-terminal (run_pty), run the one-line
    command ``cmd`` at its first prompt, wait until it has finished, then exit. The csh runtime
    is interactive only with a terminal on stdin, so interactive tests need a pty: a ``tcsh -i``
    over pipes takes the silent path (tests/shell/test_A2_interactive.py pins that)."""
    marker = "echo A2-DONE-`expr 1 + 1`" if kind == "tcsh" else "echo A2-DONE-$((1+1))"
    script = [(None, "%s; %s\n" % (cmd, marker)), (r"A2-DONE-2", "exit\n")]
    return run_pty(kind, home, script, env=env, timeout=timeout, login=login)


def capture_interactive(kind, home, env=None, login=False, extra_cmd="", timeout=30):
    # type: (str, Path, Optional[Dict[str, Optional[str]]], bool, str, float) -> Tuple[layout.Transcript, Dict[str, str], Dict[str, str]]
    """Run an interactive shell of ``kind`` (tcsh or bash) on a pty and return (transcript,
    exported environment, aliases-and-functions) as seen at its first prompt, after
    ``extra_cmd``. The data travel through files in HOME."""
    envf = Path(home) / ".a2-env.out"
    alf = Path(home) / ".a2-alias.out"
    for f in (envf, alf):
        if f.exists():
            f.unlink()
    if kind == "tcsh":
        cmd = "printenv > ~/.a2-env.out; alias > ~/.a2-alias.out"
    else:
        cmd = "env > ~/.a2-env.out; { alias; declare -F; } > ~/.a2-alias.out"
    if extra_cmd:
        cmd = extra_cmd + "; " + cmd
    res = run_interactive(kind, home, cmd, env=env, login=login, timeout=timeout)
    environ = parse_env(envf.read_text()) if envf.exists() else {}
    names = parse_aliases(alf.read_text(), kind) if alf.exists() else {}
    return res, environ, names


def parse_env(text):
    # type: (str) -> Dict[str, str]
    """printenv / env output -> dict. Continuation lines of multi-line values are appended."""
    out = {}  # type: Dict[str, str]
    last = None
    for line in text.splitlines():
        # bash exports functions as BASH_FUNC_<name>%%=() { ... } over several lines (EL's
        # /etc/profile.d/which2.sh exports "which"). They are not part of our environment:
        # swallow the entry and its continuation lines instead of gluing them onto the
        # previous variable.
        if re.match(r"^BASH_FUNC_[^=]*%%=", line):
            last = "\0discard"
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m:
            last = m.group(1)
            out[last] = m.group(2)
        elif last == "\0discard":
            continue
        elif last is not None:
            out[last] += "\n" + line
    return out


def parse_aliases(text, kind="tcsh"):
    # type: (str, str) -> Dict[str, str]
    """tcsh ``alias`` output (name TAB value) -> {name: value}; bash ``alias`` lines
    (alias name='value') and ``declare -F`` lines (declare -f name) -> {name: value or "()"}."""
    out = {}  # type: Dict[str, str]
    for line in text.splitlines():
        if kind == "tcsh":
            name, _, value = line.partition("\t")
            if name:
                out[name] = value
            continue
        m = re.match(r"^alias ([^=]+)='?(.*?)'?$", line)
        if m:
            out[m.group(1)] = m.group(2)
            continue
        m = re.match(r"^declare -f[a-z]* (\S+)$", line)
        if m:
            out[m.group(1)] = "()"
    return out


#: Variables that differ between a home and a baseline home for reasons of their own.
HOME_DEPENDENT = ("HOME", "PWD", "OLDPWD", "_")


def delta(final, baseline, ignore=HOME_DEPENDENT):
    # type: (Dict[str, str], Dict[str, str], Iterable[str]) -> Dict[str, str]
    """Entries of ``final`` that ``baseline`` lacks or has with another value (the keys in
    ``ignore`` excepted)."""
    return {k: v for k, v in final.items() if baseline.get(k) != v and k not in ignore}


# ------------------------------------------------------------------------------------------------
# Expected values from the contract (INTERFACES 4, config/defaults.yaml)
# ------------------------------------------------------------------------------------------------

def defaults_yaml():
    # type: () -> Dict[str, Dict[str, str]]
    with open(str(REPO / "config" / "defaults.yaml")) as fh:
        return yaml.safe_load(fh)


def knob_defaults(home):
    # type: (str) -> Dict[str, str]
    """MU2EDAQ_DOTFILES_<KNOB> -> default value with $HOME expanded, from config/defaults.yaml."""
    doc = defaults_yaml()
    out = {}
    for section in ("env", "interactive"):
        for knob, value in (doc.get(section) or {}).items():
            value = "" if value is None else str(value)
            out["MU2EDAQ_DOTFILES_" + knob] = value.replace("${HOME}", home).replace("$HOME", home)
    return out


def expected_path(home, base_path, prepend=None, append=None):
    # type: (str, str, Optional[str], Optional[str]) -> str
    """PATH after 10-path (INTERFACES 4), computed in Python from the defaults."""
    knobs = knob_defaults(home)
    prepend = knobs["MU2EDAQ_DOTFILES_PATH_PREPEND"] if prepend is None else prepend
    append = knobs["MU2EDAQ_DOTFILES_PATH_APPEND"] if append is None else append
    cur = base_path.split(":") if base_path else []
    new = []  # type: List[str]
    for d in prepend.split(":"):
        if d.startswith("/") and d not in cur and d not in new:
            new.append(d)
    cur = new + cur
    new = []
    for d in append.split(":") + [home + "/.mu2edaq/current/bin"]:
        if d.startswith("/") and d not in cur and d not in new:
            new.append(d)
    cur = cur + new
    out = []  # type: List[str]
    for d in cur:
        if d not in out:
            out.append(d)
    return ":".join(out)


def expected_manpath(home, manpath=None):
    # type: (str, Optional[str]) -> str
    """MANPATH after 12-manpath (INTERFACES 4): the absolute directories of MANPATH_PREPEND, then
    ~/.mu2edaq/current/man (contract 1.5), those MANPATH lacks prepended in that order; an unset
    or empty MANPATH becomes them plus a trailing ":"."""
    pre = knob_defaults(home)["MU2EDAQ_DOTFILES_MANPATH_PREPEND"].split(":")
    pre.append(home + "/.mu2edaq/current/man")
    have = manpath.split(":") if manpath else []
    new = []  # type: List[str]
    for d in pre:
        if d.startswith("/") and d not in have and d not in new:
            new.append(d)
    if not manpath:
        return ":".join(new) + ":"
    return ":".join(new + [manpath]) if new else manpath


# ------------------------------------------------------------------------------------------------
# Static analysis of csh files
# ------------------------------------------------------------------------------------------------

#: tcsh builtins and keywords the ENV path and the stubs may use (no fork).
CSH_BUILTINS = {
    "@", "alias", "bindkey", "break", "breaksw", "case", "continue", "default", "echo", "else",
    "end", "endif", "endsw", "eval", "foreach", "if", "set", "setenv", "source", "switch",
    "unalias", "unset", "unsetenv", "while",
}

#: Commands that may appear only inside alias bodies or helper calls (INTERFACES 4 lint).
NETWORK_COMMANDS = {"curl", "wget", "git", "bao", "vault", "ssh", "kinit", "kdestroy", "klist", "gpg"}

#: Forbidden in fragments (INTERFACES 4), plus the csh spellings of read and cd.
FORBIDDEN_COMMANDS = {"exit", "exec", "logout", "cd", "chdir", "pushd", "popd", "login"}


def code_lines(text):
    # type: (str) -> List[Tuple[int, str]]
    """(line number, stripped text) of the non-blank, non-comment lines."""
    out = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append((n, line))
    return out


def _skip_paren(line, start):
    # type: (str, int) -> int
    """Index just after the parenthesised group that starts at line[start] == "(", honouring
    quotes and backquotes."""
    depth = 0
    quote = None
    i = start
    while i < len(line):
        c = line[i]
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced parenthesis: %r" % line)


def command_words(text):
    # type: (str) -> List[Tuple[int, str, str]]
    """(line number, command word, the command text) for every simple command in a csh file
    written in the style of these files (one statement per line, no ";" between commands
    outside quotes). Control keywords yield their own name; a one-line "if (...) cmd" yields the
    keyword "if" and then cmd."""
    out = []
    for n, line in code_lines(text):
        rest = line
        while rest:
            word = re.split(r"\s+", rest, maxsplit=1)[0]
            if word == "else" and re.match(r"else\s+if\b", rest):
                rest = rest[len("else"):].strip()
                out.append((n, "elseif", rest))
                p = rest.index("(")
                after = rest[_skip_paren(rest, p):].strip()
                rest = "" if after in ("then", "") else after
                continue
            if word in ("if", "while", "switch"):
                out.append((n, word, rest))
                p = rest.index("(")
                after = rest[_skip_paren(rest, p):].strip()
                rest = "" if after in ("then", "") else after
                continue
            if word == "foreach":
                out.append((n, word, rest))
                rest = ""
                continue
            if word.endswith(":") and word[:-1] in ("default",) or word == "case":
                out.append((n, "case", rest))
                rest = ""
                continue
            if word.startswith('"'):
                m = re.match(r'^"([^"]*)"', rest)
                word = os.path.basename(m.group(1)) if m else word
            out.append((n, word, rest))
            rest = ""
    return out


def block_errors(text):
    # type: (str) -> List[str]
    """Structural check that tcsh -n does not do: if/then .. endif, foreach/while .. end,
    switch .. endsw, with else and case/default/breaksw only where they belong."""
    stack = []  # type: List[Tuple[str, int]]
    errors = []
    for n, word, cmd in command_words(text):
        if word == "if" and cmd.rstrip().endswith("then"):
            stack.append(("if", n))
        elif word in ("else", "elseif"):
            # "else if (...) then" continues the block of the first if: no push.
            if not stack or stack[-1][0] != "if":
                errors.append("%d: %s outside if" % (n, word))
        elif word in ("foreach", "while"):
            stack.append(("loop", n))
        elif word == "switch":
            stack.append(("switch", n))
        elif word == "endif":
            if not stack or stack.pop()[0] != "if":
                errors.append("%d: endif without if" % n)
        elif word == "end":
            if not stack or stack.pop()[0] != "loop":
                errors.append("%d: end without foreach/while" % n)
        elif word == "endsw":
            if not stack or stack.pop()[0] != "switch":
                errors.append("%d: endsw without switch" % n)
        elif word in ("case", "breaksw"):
            if not any(kind == "switch" for kind, _ in stack):
                errors.append("%d: %s outside switch" % (n, word))
        elif word in ("break", "continue"):
            if not any(kind == "loop" for kind, _ in stack):
                errors.append("%d: %s outside a loop" % (n, word))
    errors += ["%d: unclosed %s" % (line, kind) for kind, line in stack]
    return errors


def history_hazards(text):
    # type: (str) -> List[str]
    """Unescaped "!" that an interactive tcsh would take for a history reference (also in
    sourced files): "!" followed by anything but blank, "=", "~" or "(" ("!~" is safe on tcsh
    6.21-6.24; tests/shell/test_A2_tcsh_facts.py pins that)."""
    found = []
    for n, line in code_lines(text):
        for m in re.finditer(r"(?<!\\)!(?![\s=~(]|$)", line):
            found.append("%d: %s" % (n, line))
            break
    return found
