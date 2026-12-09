"""Stream A1: lint of the sh/bash runtime (DESIGN B.14 items 8 and 10, INTERFACES sections 0 and 4).

* Syntax under every shell that may read a file (dash, bash --posix, bash, /bin/sh; bash for .bash).
* shellcheck at the default (style) severity, as CI runs it; checkbashisms when installed.
* The forbidden constructs of INTERFACES section 4 in sh.d, functions.d, host.d and account.d, with
  a static checker that is itself tested on bad snippets (so a pass means something):
  set -e/-u, exit, logout, read (except from a file: "read -r v </file" never touches stdin),
  cd, declare without -g, exec outside a function body, network/Kerberos commands at top level;
  in 00-19 nothing may fork: no command substitution, backticks, pipeline, subshell, background
  job, and only builtins and lib/core.sh functions as commands.
* Zero forks, proven by running: every external command name on PATH is a recording shim, and
  separately RLIMIT_NPROC=1 makes any fork fail.
* functions.d only defines functions (static and dynamic, bash and dash).
* The sh.d names are exactly those of INTERFACES section 4; a .bash file always has its .sh twin.
* PROMPT_COMMAND is never assigned; nothing runs kdestroy; ~/.aliases is not read.
"""

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

RT = a1.RUNTIME
FRAG_DIRS = ("sh.d", "functions.d", "host.d", "account.d")
#: every file stream A1 owns, with its dialect
OWNED = sorted(
    [(a1.REPO / "home" / n, "sh") for n in a1.HOME_STUBS]
    + [(p, "sh") for p in sorted((RT / "init").glob("*")) if p.name in
       ("bash.sh.in", "sh.sh.in", "shrc.sh", "bash_logout.sh")]
    + [(p, "bash" if p.suffix == ".bash" else "sh") for d in FRAG_DIRS for p in sorted((RT / d).glob("*"))
       if p.is_file() and p.suffix in (".sh", ".bash")],
    key=lambda t: str(t[0]))
FIXTURE_SCRIPTS = sorted(p for p in (a1.HERE / "libexec").iterdir() if p.is_file())
FRAGMENT_FILES = [p for p, _d in OWNED if p.parent.name in FRAG_DIRS]


def _ids(items):
    return [str(p.relative_to(a1.REPO)) for p, *_ in items]


# --------------------------------------------------------------------------------------------
# Syntax and shellcheck
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path,dialect", OWNED, ids=_ids(OWNED))
def test_syntax_in_every_shell_that_reads_it(path, dialect):
    shells = [["bash", "-n"]] if dialect == "bash" else [["dash", "-n"], ["bash", "--posix", "-n"],
                                                         ["bash", "-n"], ["/bin/sh", "-n"]]
    for argv in shells:
        exe = layout.shell_path("dash") if argv[0] == "dash" else (
            layout.find_bash()[0] if argv[0] == "bash" else argv[0])
        if not exe:
            continue
        r = subprocess.run([exe] + argv[1:] + [str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert r.returncode == 0 and not r.stderr, (argv, r.stderr.decode())


def _shellcheck():
    found = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                           if os.access("/opt/homebrew/bin/shellcheck", os.X_OK) else None)
    if not found:
        if a1.layout.shell_path("dash") and os.environ.get("MU2EDAQ_TEST_CONTAINER"):
            pytest.fail("shellcheck is part of the container image but was not found")
        pytest.skip("shellcheck is not installed")
    return found


def test_shellcheck_owned_files():
    sc = _shellcheck()
    for dialect in ("sh", "bash"):
        files = [str(p.relative_to(a1.REPO)) for p, d in OWNED if d == dialect]
        if dialect == "sh":
            files += [str(p.relative_to(a1.REPO)) for p in FIXTURE_SCRIPTS]
        r = subprocess.run([sc, "-x", "-P", "SCRIPTDIR", "-S", "style", "-s", dialect] + files,
                           cwd=str(a1.REPO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        assert r.returncode == 0, r.stdout.decode()


def test_shellcheck_through_the_ci_helper():
    """CI runs tests/helpers/shellfiles.py --shellcheck over runtime/ and home/: our files pass."""
    sc = _shellcheck()
    paths = [str(p.relative_to(a1.REPO)) for p, _d in OWNED]
    r = subprocess.run([sys.executable, str(a1.TESTS / "helpers" / "shellfiles.py"), "--shellcheck",
                        "--shellcheck-bin", sc] + paths, cwd=str(a1.REPO),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert r.returncode == 0, r.stdout.decode()


def test_checkbashisms_when_available():
    cb = shutil.which("checkbashisms")
    if not cb:
        pytest.skip("checkbashisms is not installed")
    files = [str(p) for p, d in OWNED if d == "sh" and p.name not in ("bash.sh.in",)]
    r = subprocess.run([cb, "-f"] + files, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert r.returncode == 0, r.stdout.decode()


# --------------------------------------------------------------------------------------------
# The static checker of INTERFACES section 4
# --------------------------------------------------------------------------------------------

BUILTINS = {"[", "test", "printf", "echo", "read", "export", "unset", "set", "shift", "eval", ".",
            "command", "alias", "unalias", ":", "true", "false", "return", "break", "continue", "local",
            "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac", "in"}
CORE_FUNCS = {"df_path_prepend", "df_path_append", "df_path_dedup", "df_cfg_load", "df_frag_pick", "df_trace"}
NETWORK = {"curl", "wget", "git", "bao", "vault", "ssh", "kinit", "kdestroy", "klist", "gpg"}
FUNC_START = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_-]*)\s*\(\)\s*\{(.*)$")


def _strip(line):
    """Remove quoted text (single quotes entirely; double quotes keep $( and backticks, which run
    there too) and comments."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c == "\\" and i + 1 < n:
            out.append("__")
            i += 2
            continue
        if c == "'":
            j = line.find("'", i + 1)
            out.append("''")
            i = n if j < 0 else j + 1
            continue
        if c == '"':
            j, buf = i + 1, []
            while j < n and line[j] != '"':
                if line[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                buf.append(line[j])
                j += 1
            inner = "".join(buf)
            keep = (" $( " if "$(" in inner.replace("$((", "") else "") + (" ` " if "`" in inner else "")
            out.append('""' + keep)
            i = j + 1
            continue
        if c == "#" and (i == 0 or line[i - 1] in " \t;"):
            break
        out.append(c)
        i += 1
    return "".join(out)


def _balanced(code, opener, close_char, open_char, token):
    """Replace every opener...matching close (counting open_char/close_char) with token."""
    out, i = [], 0
    while True:
        j = code.find(opener, i)
        if j < 0:
            out.append(code[i:])
            return "".join(out)
        out.append(code[i:j])
        k, depth = j + len(opener), opener.count(open_char)
        while k < len(code) and depth:
            if code[k] == open_char:
                depth += 1
            elif code[k] == close_char:
                depth -= 1
            k += 1
        out.append(token)
        i = k


def _normalize(code, in_case):
    """Arithmetic and parameter expansions become plain words (no fork, no operator inside);
    case patterns ("a | b)") are dropped, so their "|" and ")" are not read as operators."""
    code = _balanced(code, "$((", ")", "(", " __ARITH__ ")
    code = _balanced(code, "${", "}", "{", "__PARAM__")
    if in_case or re.search(r"\bcase\b", code):
        code = re.sub(r"(^|;;|\bin\b)\s*[^;()]+\)", r"\1 ", code)
    return code


def _commands(code):
    """Command words of a normalized line: the first word of each simple command."""
    words = []
    for part in re.split(r"\|\||&&|;;|[;|&(){}]|\bthen\b|\bdo\b|\belse\b|\bif\b|\bwhile\b|\buntil\b|!", code):
        toks = part.split()
        while toks and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]):
            toks.pop(0)  # assignments before the command word
        if toks and toks[0] not in ("in", "esac", "fi", "done", "case", "for"):
            words.append((toks[0], toks[1:]))
        if toks and toks[0] == "for":
            pass
    return words


def lint_sh(text, env_phase=False):
    """Violations of INTERFACES section 4 in fragment text (a list of strings)."""
    problems, depth, in_case = [], 0, 0
    for no, raw in enumerate(text.splitlines(), 1):
        code = _strip(raw)
        if not code.strip():
            continue
        m = FUNC_START.match(code)
        one_line_func = bool(m and m.group(2).strip().endswith("}"))
        if m and not one_line_func:
            depth += 1
            continue
        in_func = depth > 0 or one_line_func
        body = m.group(2) if one_line_func else code
        if depth and re.match(r"^}\s*$", code):
            depth -= 1
            continue
        norm = _normalize(body, in_case)
        in_case += len(re.findall(r"\bcase\b", body)) - len(re.findall(r"\besac\b", body))
        here = "line %d: %s" % (no, raw.strip())
        if re.search(r"\bset\s+(-[a-zA-Z]*[eu][a-zA-Z]*\b|-o\s+(errexit|nounset)\b)", body):
            problems.append("set -e/-u " + here)
        if re.search(r"\bdeclare\b(?![^;]*\s-[a-zA-Z]*g)", body):
            problems.append("declare without -g " + here)
        for word, args in _commands(norm):
            if word in ("exit", "logout", "cd"):
                problems.append("%s %s" % (word, here))
            if word == "exec" and not in_func:
                problems.append("exec at top level " + here)
            if word == "read" and not re.search(r"<\s*[\"']?[/$]", body):
                problems.append("read from stdin " + here)
            if word in NETWORK and not in_func:
                problems.append("%s at top level %s" % (word, here))
            if env_phase and not in_func and word not in BUILTINS and word not in CORE_FUNCS and \
                    not word.startswith("__"):
                problems.append("external command %r in the ENV phase %s" % (word, here))
        if env_phase and not in_func:  # a function body runs only when it is called
            if "$(" in body.replace("$((", "") or "`" in body:
                problems.append("command substitution " + here)
            if re.search(r"(?<![|])\|(?![|])", norm):
                problems.append("pipeline " + here)
            if re.search(r"(?<![&<>])&(?![&>])", norm):
                problems.append("background job " + here)
            if re.search(r"(^|[;&|]|\bthen|\bdo|\belse)\s*\(", norm):
                problems.append("subshell " + here)
    return problems


BAD_SNIPPETS = [
    ("set -e\n", "set -e/-u"), ("set -eu\n", "set -e/-u"), ("set -o nounset\n", "set -e/-u"),
    ("[ -x /x ] || exit 1\n", "exit"), ("logout\n", "logout"), ("cd /tmp\n", "cd"),
    ("read -r x\n", "read from stdin"), ("while read -r l; do :; done\n", "read from stdin"),
    ("declare -A m\n", "declare without -g"), ("exec bash\n", "exec at top level"),
    ("kinit -k\n", "kinit at top level"), ("x=1; git status\n", "git at top level"),
]
BAD_ENV_SNIPPETS = [
    ("x=$(hostname)\n", "command substitution"), ("x=`id -u`\n", "command substitution"),
    ('x="$(uname -n)"\n', "command substitution"), ("echo a | tr a b\n", "pipeline"),
    ("sleep 1 &\n", "background job"), ("(cd /)\n", "subshell"), ("hostname\n", "external command"),
    ("uname -n >/dev/null\n", "external command"),
]
@pytest.mark.parametrize("snippet,what", BAD_SNIPPETS + BAD_ENV_SNIPPETS,
                         ids=[s for s, _ in BAD_SNIPPETS + BAD_ENV_SNIPPETS])
def test_the_checker_catches(snippet, what):
    found = lint_sh(snippet, env_phase=True)
    assert any(p.startswith(what) for p in found), (snippet, found)


def test_the_checker_allows():
    ok = ("PATH=/x; export PATH\nif [ -r /f ]; then read -r v </f || :; fi\n"
          "case $x in a) y=$((1 + 2)) ;; esac\ndf_path_prepend PATH /a\n"
          "f() {\n  exec env -i x\n  curl -s x\n}\nalias a='ssh-selector'\n"
          "g() { kinit -k \"$@\"; }\n")
    assert lint_sh(ok, env_phase=True) == []


@pytest.mark.parametrize("path", FRAGMENT_FILES, ids=_ids([(p,) for p in FRAGMENT_FILES]))
def test_fragment_has_no_forbidden_construct(path):
    env_phase = path.parent.name == "sh.d" and re.match(r"^[01][0-9]-", path.name) is not None
    assert lint_sh(path.read_text(), env_phase=env_phase) == []


def test_env_phase_driver_paths_do_not_fork():
    """The non-interactive path of the stubs and the driver has no fork either: the code that runs
    before the "case $- in *i*" test of bash.sh, and everything in the stubs and sh.sh, uses no
    command substitution, backticks, pipeline or subshell (the interactive part may fork)."""
    texts = [(a1.REPO / "home" / n).read_text() for n in a1.HOME_STUBS]
    texts += [(RT / "init" / n).read_text() for n in ("sh.sh.in", "shrc.sh", "bash_logout.sh")]
    drv = (RT / "init" / "bash.sh.in").read_text()
    texts.append(drv[:drv.index("df_cfg_load all")])
    for text in texts:
        in_case = 0
        for no, line in enumerate(text.splitlines(), 1):
            code = _strip(line)
            norm = _normalize(code, in_case)
            in_case += len(re.findall(r"\bcase\b", code)) - len(re.findall(r"\besac\b", code))
            if "$(" in code.replace("$((", ""):
                # the only forks before the interactive phase are guarded by an interactive test
                assert "trap -p INT" in line, (no, line)
            assert "`" not in code, (no, line)
            assert not re.search(r"(?<![|])\|(?![|])", norm), (no, line)


# --------------------------------------------------------------------------------------------
# Zero forks, by running
# --------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def shimdir(tmp_path_factory):
    return a1.shim_dir(tmp_path_factory.mktemp("allshims") / "bin")


ENTRIES_NONINTERACTIVE = [
    ("bash-bashrc", "bash", ". ~/.bashrc"),
    ("bash-bash_profile", "bash", ". ~/.bash_profile"),
    ("bash-driver", "bash", ". ~/.mu2edaq/current/init/bash.sh"),
    ("bash-profile", "bash", ". ~/.profile"),
    ("sh-profile", "sh", ". ~/.profile"),
    ("posix-profile", "posix", ". ~/.profile"),
    ("dash-profile", "dash", ". ~/.profile"),
    ("dash-sh.sh", "dash", "_mu2edaq_login=1; . ~/.mu2edaq/current/init/sh.sh"),
    ("posix-sh.sh", "posix", "_mu2edaq_login=1; . ~/.mu2edaq/current/init/sh.sh"),
    ("bash-logout", "bash", ". ~/.bash_logout"),
]
CHECK = ('; echo "A1:PATH=$PATH"; echo "A1:MANPATH=$MANPATH"; echo "A1:ENV=$ENV"; '
         'echo "A1:CETPKG_J=${CETPKG_J-<unset>}"')


@pytest.mark.parametrize("entry", ENTRIES_NONINTERACTIVE, ids=[e[0] for e in ENTRIES_NONINTERACTIVE])
def test_no_external_command_runs(entry, shimdir, tmp_path):
    """PATH holds only recording shims for every command name: nothing may be recorded."""
    home = a1.install(tmp_path)
    a1.local(home, "env.sh", ":\n")
    log = tmp_path / "fork.log"
    env = dict(a1.QUIET_ETC_BASHRC, PATH=str(shimdir), A1_FORK_LOG=str(log))
    cmd = entry[2] + CHECK if entry[0] != "bash-logout" else entry[2]
    r = run_shell(entry[1], home, cmd, env=env)
    assert a1.fork_log_lines(log) == [], "external commands ran: %r" % a1.fork_log_lines(log)
    assert r.rc == 0 and r.err == "", r
    if entry[0] != "bash-logout":
        got = a1.kv_lines(r.out)
        assert got["PATH"] == "%s/.local/bin:%s:%s/bin:%s/.mu2edaq/current/bin" % (home, shimdir, home, home)
        assert got["ENV"] == "%s/.mu2edaq/current/init/shrc.sh" % home


@pytest.mark.skipif(a1.is_root(), reason="RLIMIT_NPROC does not bind root")
@pytest.mark.parametrize("entry", ENTRIES_NONINTERACTIVE, ids=[e[0] for e in ENTRIES_NONINTERACTIVE])
def test_nothing_forks_with_rlimit_nproc_1(entry, tmp_path):
    """RLIMIT_NPROC=1: any fork fails with a message on stderr (bash: "fork: ...", dash: "Cannot
    fork"). The ENV phase must run to the end, silently, with the expected results."""
    kinds = {"bash": layout.find_bash()[0], "posix": layout.find_bash()[0], "dash": layout.shell_path("dash"),
             "sh": "/bin/sh"}
    exe = kinds[entry[1]]
    if not exe:
        pytest.skip("%s is not installed" % entry[1])
    home = a1.install(tmp_path)
    a1.local(home, "env.sh", "A1_LOCAL_ENV=ran\n")
    argv = [exe] + (["--posix"] if entry[1] == "posix" else []) + ["-c", entry[2] + CHECK]
    env = layout.shell_env(home, a1.QUIET_ETC_BASHRC)
    r = a1.run_nproc1(argv, home, env)
    assert r.returncode == 0 and r.stderr == b"", r.stderr.decode(errors="replace")
    if entry[0] != "bash-logout":
        got = a1.kv_lines(r.stdout.decode())
        assert got["PATH"].startswith("%s/.local/bin:" % home)
        assert got["MANPATH"] == "%s/.local/share/man:%s/man:%s/.mu2edaq/current/man:" % (home, home, home)
        want = a1.proc_online_cpus()
        assert got["CETPKG_J"] == ("<unset>" if want is None else str(want))


def test_rlimit_harness_detects_a_fork(tmp_path):
    """The proof above is only as good as the harness: a fork must show."""
    if a1.is_root():
        pytest.skip("RLIMIT_NPROC does not bind root")
    home = a1.install(tmp_path)
    a1.local(home, "env.sh", "A1_X=$(echo forked)\n")
    r = a1.run_nproc1([layout.find_bash()[0], "-c", ". ~/.mu2edaq/current/init/bash.sh; echo A1:X=$A1_X"],
                      home, layout.shell_env(home, a1.QUIET_ETC_BASHRC))
    assert b"fork" in r.stderr.lower(), r


# --------------------------------------------------------------------------------------------
# functions.d only defines functions (B.14 item 10, D17)
# --------------------------------------------------------------------------------------------

FUNCTION_FILES = sorted((RT / "functions.d").glob("*.sh"))


@pytest.mark.parametrize("path", FUNCTION_FILES, ids=[p.name for p in FUNCTION_FILES])
def test_functions_d_static(path):
    """Every top-level line is a comment, blank, or part of a function definition."""
    depth = 0
    for no, raw in enumerate(path.read_text().splitlines(), 1):
        code = _strip(raw).strip()
        if not code:
            continue
        m = FUNC_START.match(code)
        if m:
            if not m.group(2).strip().endswith("}"):
                depth += 1
            continue
        if code == "}" and depth:
            depth -= 1
            continue
        assert depth > 0, "line %d is outside a function: %r" % (no, raw)
    assert depth == 0


DYNAMIC = {"_", "PIPESTATUS", "LINENO", "SECONDS", "RANDOM", "SRANDOM", "EPOCHSECONDS",
           "EPOCHREALTIME", "BASHPID", "BASH_ARGC", "BASH_ARGV", "BASH_LINENO", "BASH_SOURCE",
           "BASH_COMMAND", "FUNCNAME", "BASH_SUBSHELL"}


def _variables(text):
    names = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
        if m and m.group(1) not in DYNAMIC:
            names[m.group(1)] = m.group(2)
    return names


@pytest.mark.parametrize("kind", ["bash", "dash"])
@pytest.mark.parametrize("path", FUNCTION_FILES, ids=[p.name for p in FUNCTION_FILES])
def test_functions_d_dynamic(path, kind, tmp_path):
    """Sourcing the file prints nothing, returns 0 and changes no variable and no alias; the only
    change is new functions."""
    snap = "set > %s; alias > %s"
    cmd = ("%s; . %s >%s 2>&1; echo \"rc=$?\" > %s; %s" % (
        snap % (tmp_path / "v0", tmp_path / "a0"), a1.sq(path), tmp_path / "out", tmp_path / "rc",
        snap % (tmp_path / "v1", tmp_path / "a1")))
    if kind == "bash":
        cmd = "declare -F > %s; %s; declare -F > %s" % (tmp_path / "f0", cmd, tmp_path / "f1")
    r = run_shell(kind, tmp_path, cmd)
    assert r.rc == 0, r
    assert (tmp_path / "out").read_text() == "" and (tmp_path / "rc").read_text() == "rc=0\n"
    v0, v1 = _variables((tmp_path / "v0").read_text()), _variables((tmp_path / "v1").read_text())
    assert v0 == v1, "variables changed: %r" % (set(v0.items()) ^ set(v1.items()))
    assert (tmp_path / "a0").read_text() == (tmp_path / "a1").read_text(), "aliases changed"
    if kind == "bash":
        new = set((tmp_path / "f1").read_text().splitlines()) - set((tmp_path / "f0").read_text().splitlines())
        assert new and all(l.startswith("declare -f ") for l in new), new


# --------------------------------------------------------------------------------------------
# Names and greps
# --------------------------------------------------------------------------------------------

def test_sh_d_names_are_the_interfaces_list():
    names = sorted(p.name for p in (RT / "sh.d").iterdir() if p.is_file())
    sh = sorted(n[:-3] for n in names if n.endswith(".sh"))
    assert sh == sorted(a1.FRAGMENTS)
    for n in names:
        assert n.endswith((".sh", ".bash")), n
        if n.endswith(".bash"):
            assert n[:-5] + ".sh" in names, "%s has no .sh twin" % n
    assert sorted(n for n in names if n.endswith(".bash")) == ["30-identity.bash", "60-prompt.bash"]


def test_managed_path_charset():
    for path, _d in OWNED:
        assert re.match(r"^[A-Za-z0-9._/@+-]+$", str(path.relative_to(a1.REPO))), path


def test_never_prompt_command_kdestroy_or_dot_aliases():
    for path, _d in OWNED:
        text = "\n".join(_strip(l) for l in path.read_text().splitlines())
        assert not re.search(r"\bPROMPT_COMMAND\s*=", text), path
        assert not re.search(r"\bkdestroy\b", text), path
        assert ".aliases" not in text, path


def test_init_templates_use_only_the_id_token():
    # Contract 1.4: the drivers carry the release id only and build $HOME/.mu2edaq/releases/<id>
    # (an absolute @RT@ broke NFS clients that mount the home at another path).
    for name in ("bash.sh.in", "sh.sh.in"):
        text = (RT / "init" / name).read_text()
        assert "@ID@" in text
        assert set(re.findall(r"@[A-Z]+@", text)) == {"@ID@"}, name
    for name in ("shrc.sh", "bash_logout.sh"):
        assert "@" + "RT@" not in (RT / "init" / name).read_text()


def test_test_files_are_python39():
    files = sorted(Path(__file__).parent.glob("test_A1_*.py")) + [a1.HERE / "a1_helpers.py"]
    for f in files:
        ast.parse(f.read_text(), filename=str(f), feature_version=(3, 9))
