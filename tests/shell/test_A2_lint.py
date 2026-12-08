"""Stream A2: static checks of the csh files (DESIGN B.14 item 8; INTERFACES sections 0, 3 and 4).

- ``tcsh -f -n`` on every csh file (it catches lexical errors only), plus a block-structure
  check (if/endif, foreach/while/end, switch/endsw) that tcsh -n does not do.
- No history hazard: an unescaped "!" before a word aborts a file sourced by an interactive tcsh.
- The stubs: the exact header line, builtins only.
- The fragment lint rules of INTERFACES 4 for csh.d, functions.d, host.d and account.d, and
  "nothing forks" for the ENV fragments, with the one exception the contract makes (14-env:
  CETPKG_J from getconf, interactive shells only).
- functions.d only defines (D17); the fixed fragment names exist in csh.d (and in sh.d once
  stream A1's runtime is merged).
- shellcheck on the stub helpers of tests/fixtures/A2/libexec (POSIX sh).
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402

CSH_FILES = a2.csh_files()
IDS = [str(p.relative_to(a2.REPO)) for p in CSH_FILES]
FRAGMENT_DIRS = [a2.RUNTIME / d for d in ("csh.d", "functions.d", "host.d", "account.d")]
FRAGMENT_FILES = [p for p in CSH_FILES if p.parent in FRAGMENT_DIRS]
ENV_FRAGMENTS = sorted((a2.RUNTIME / "csh.d").glob("[01][0-9]-*.csh"))

#: The ENV-phase fork the contract allows (INTERFACES 4, 14-env): getconf in interactive shells.
ALLOWED_ENV_FORK = re.compile(r"^set _mu2edaq_env_j=`/(usr/)?bin/getconf _NPROCESSORS_ONLN`$")


def test_every_owned_csh_file_is_checked():
    names = {p.relative_to(a2.REPO).as_posix() for p in CSH_FILES}
    for need in ("home/cshrc", "home/login", "home/logout", "runtime/init/csh.csh.in",
                 "runtime/init/login.csh.in", "runtime/init/logout.csh", "runtime/lib/frag.csh",
                 "runtime/lib/knobs.csh", "runtime/lib/knobs-interactive.csh", "runtime/lib/evalcode.csh", "runtime/lib/ejc.csh",
                 "runtime/functions.d/ejc.csh",
                 "runtime/host.d/mu2e-dcs-01.csh"):
        assert need in names


@pytest.mark.csh
@pytest.mark.parametrize("path", CSH_FILES, ids=IDS)
def test_tcsh_parse(path):
    res = subprocess.run([a2.tcsh_path(), "-f", "-n", str(path)], capture_output=True, text=True)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


@pytest.mark.parametrize("path", CSH_FILES, ids=IDS)
def test_block_structure(path):
    assert a2.block_errors(path.read_text()) == []


def test_block_checker_finds_errors():
    assert a2.block_errors("if (1) then\necho x\n") == ["1: unclosed if"]
    assert a2.block_errors("foreach x (a)\nendif\n")
    assert a2.block_errors("switch (a)\ncase a:\nbreaksw\n") == ["1: unclosed switch"]
    assert a2.block_errors("if (1) then\nelse if (2) then\nelse\nendif\n") == []
    assert a2.block_errors("break\n") == ["1: break outside a loop"]


@pytest.mark.parametrize("path", CSH_FILES, ids=IDS)
def test_no_history_hazard(path):
    assert a2.history_hazards(path.read_text()) == []


@pytest.mark.parametrize("path", CSH_FILES, ids=IDS)
def test_no_bracket_ranges(path):
    """tcsh 6.21 matches [2-8] against "1" (test_A2_tcsh_facts): glob and case patterns spell
    their character sets out."""
    for n, line in a2.code_lines(path.read_text()):
        assert not re.search(r"\[\^?[^\]\s]*\w-\w[^\]]*\]", line), "%s:%d %s" % (path.name, n, line)


@pytest.mark.parametrize("path", CSH_FILES, ids=IDS)
def test_no_q_after_ar(path):
    """tcsh 6.21 applies :r only once in $VAR:ar:q (test_A2_tcsh_facts.test_short_host_idiom)."""
    for n, line in a2.code_lines(path.read_text()):
        assert ":ar:q" not in line, "%s:%d %s" % (path.name, n, line)


def test_history_checker_finds_hazards():
    assert a2.history_hazards('echo "a!b"\n') == ['1: echo "a!b"']
    assert a2.history_hazards('if (! $?x) echo\nif ($a != 1) echo\nalias x "y \\!*"\n') == []


@pytest.mark.parametrize("path", a2.HOME_STUBS, ids=lambda p: p.name)
def test_stub_header_and_builtins_only(path):
    text = path.read_text()
    assert text.splitlines()[0] == a2.STUB_HEADER
    assert "`" not in text, "a stub must not fork"
    words = {w for _, w, _ in a2.command_words(text)}
    assert words <= a2.CSH_BUILTINS | {"elseif"}, words - a2.CSH_BUILTINS


@pytest.mark.parametrize("path", ENV_FRAGMENTS, ids=lambda p: p.name)
def test_env_fragments_do_not_fork(path):
    """Under 00-19 nothing may fork (INTERFACES 4): builtins only, no backquotes; the single
    contractual exception is the getconf call of 14-env, inside its interactive branch."""
    text = path.read_text()
    for n, word, cmd in a2.command_words(text):
        assert word in a2.CSH_BUILTINS | {"elseif"}, "%s:%d runs %r" % (path.name, n, word)
    for n, line in a2.code_lines(text):
        if "`" in line:
            assert path.name == "14-env.csh" and ALLOWED_ENV_FORK.match(line), "%s:%d forks" % (path.name, n)
    if path.name == "14-env.csh":
        lines = [line for _, line in a2.code_lines(text)]
        start = lines.index("if ($?prompt) then")
        fork = next(i for i, line in enumerate(lines) if "`" in line)
        assert fork > start, "the getconf fork must sit in the interactive branch"


@pytest.mark.parametrize("path", FRAGMENT_FILES, ids=lambda p: p.relative_to(a2.RUNTIME).as_posix())
def test_fragment_lint_rules(path):
    """INTERFACES 4: no exit, exec, logout, read ($< in csh) or cd; network and Kerberos commands
    only inside alias bodies (csh's functions) or helper calls."""
    text = path.read_text()
    for n, word, cmd in a2.command_words(text):
        assert word not in a2.FORBIDDEN_COMMANDS, "%s:%d %s" % (path.name, n, cmd)
        assert word not in a2.NETWORK_COMMANDS, "%s:%d %s" % (path.name, n, cmd)
    for n, line in a2.code_lines(text):
        assert "$<" not in line, "%s:%d reads stdin" % (path.name, n)
        assert not re.search(r"\bset\s+-[eu]\b", line)


@pytest.mark.parametrize("path", sorted((a2.RUNTIME / "functions.d").glob("*.csh")), ids=lambda p: p.name)
def test_functions_d_only_defines(path):
    """D17 / B.14 item 10: a functions.d file only defines (aliases, in csh)."""
    for n, line in a2.code_lines(path.read_text()):
        assert line.startswith("alias "), "%s:%d is not a definition: %s" % (path.name, n, line)


def test_function_bodies_exist():
    for path in sorted((a2.RUNTIME / "functions.d").glob("*.csh")):
        for _, line in a2.code_lines(path.read_text()):
            m = re.search(r"source ~/\.mu2edaq/current/(lib/[\w.-]+\.csh)", line)
            assert m, line
            assert (a2.RUNTIME / m.group(1)).is_file()


def test_fixed_fragment_names_exist_in_csh_d():
    names = {p.name[:-len(".csh")] for p in (a2.RUNTIME / "csh.d").glob("*.csh")}
    assert names == {name for name, _ in a2.FRAGMENTS}


def test_fixed_fragment_names_are_the_contract_table():
    """The table in a2_helpers.FRAGMENTS is INTERFACES section 4, phase included, and every
    expected alias name is one the contract (or, for ejc, DESIGN B.5 and D17) names."""
    text = (a2.REPO / "docs" / "INTERFACES.md").read_text()
    table = dict(re.findall(r"^\| `(\d\d-[a-z]+)` \| (ENV|INT) \|", text, re.MULTILINE))
    assert table == dict(a2.FRAGMENTS)
    design = (a2.REPO / "docs" / "DESIGN.md").read_text()
    for names in a2.EXPECTED_ALIASES.values():
        for name in names:
            assert "`%s`" % name in text or name in text.split("`50-aliases`")[1][:400] \
                or "`%s`" % name in design, name


def test_fixed_fragment_names_exist_in_sh_d():
    """Integration check (INTERFACES 4): each fixed name exists in sh.d too. Skipped while stream
    A1's runtime/sh.d is not in this tree."""
    sh_d = a2.RUNTIME / "sh.d"
    if not sh_d.is_dir():
        pytest.skip("runtime/sh.d is absent (stream A1 is not merged into this tree)")
    have = {p.name.rsplit(".", 1)[0] for p in sh_d.iterdir() if p.suffix in (".sh", ".bash")}
    missing = sorted(name for name, _ in a2.FRAGMENTS if name not in have)
    assert missing == []


def test_stub_helpers_shellcheck():
    tool = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                          if Path("/opt/homebrew/bin/shellcheck").exists() else None)
    if not tool:
        pytest.skip("shellcheck not installed")
    files = [str(a2.STUB_LIBEXEC / n) for n in a2.STUB_NAMES]
    res = subprocess.run([tool, "-x", "-s", "sh"] + files, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_stub_helpers_are_executable_posix_sh():
    for name in a2.STUB_NAMES:
        path = a2.STUB_LIBEXEC / name
        assert path.read_text().startswith("#!/bin/sh\n")
        assert path.stat().st_mode & 0o111
