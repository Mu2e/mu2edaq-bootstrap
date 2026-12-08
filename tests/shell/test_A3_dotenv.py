"""Stream A3: runtime/libexec/mu2edaq-dotenv.

Grammar 1 (dotfiles.env, A0 hand-off 1.5): the oracle is lib/core.sh's own parser
(_df_cfg_dotenv), which sh and bash login shells apply in-shell. For every edge case the knob
values must be identical three ways: core.sh, the --sh code eval'ed by bash and dash, and the
--csh code eval'ed by tcsh (as init/csh.csh will consume it). Rule 7 (a knob that is already
non-empty wins) is checked for exported values and, in sh and tcsh, for shell variables of an
earlier load. Grammar 2 (generic dotenv, INTERFACES 9.7) is checked with --prefix.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

UNSET = "__UNSET__"
CORE = h.RUNTIME / "lib" / "core.sh"
DOTENV = h.RUNTIME / "libexec" / "mu2edaq-dotenv"
K = "MU2EDAQ_DOTFILES_"

CASES = [
    ("basic", K + "KRB=off\n" + K + "BANNER=never\n"),
    ("comments-and-blanks", "# a comment\n\n   \n" + K + "KRB=off # trailing comment\n"),
    ("ignored-forms", "export " + K + "KRB=off\n  " + K + "BANNER=never\n\t" + K + "TRACE=1\n"
                      "mu2edaq_dotfiles_skip=x\n" + K + "skip=x\n" + K + "DISABLE=1\n" + K + "=x\n"
                      + K + "KRB =off\n" + K + "KRB-X=1\n"),
    ("trimming", K + "SKIP=   50-aliases 60-prompt   \n"),
    ("crlf", K + "KRB=off\r\n" + K + "BANNER=never\r\n"),
    ("invalid-characters", K + 'VAULT_ADDR="https://x"\n' + K + "KRB=$HOME\n" + K + "BANNER=a\tb\n"
                           + K + "SKIP=été\n" + K + "TRACE=1;rm\n" + K + "PROMPT_TIMEOUT='15'\n"
                           + K + "INTEGRITY=off\\\n" + K + "UPDATE_MODE=`x`\n" + K + "SNOOZE_H=!1\n"),
    ("tilde", K + "KRB_KEYTAB_DIR=~/keytabs\n" + K + "PATH_PREPEND=~x/bin\n" + K + "PATH_APPEND=/a:~/b\n"
              + K + "MANPATH_PREPEND=~/\n" + K + "SECRETS_FILE=~\n"),
    ("repeated-last-valid-wins", K + "KRB=on\n" + K + "KRB=off\n" + K + "BANNER=never\n" + K + 'BANNER="x"\n'),
    ("empty-values", K + "KRB=\n" + K + "BANNER=never\n" + K + "BANNER=\n" + K + "TRACE=   \n"),
    ("no-final-newline", K + "BANNER=never\n" + K + "KRB=off"),
    ("allowed-punctuation", K + "SKIP=a=b,c:d@e%f+g.h/i_j-k~l\n" + K + "KRB==on\n"),
    ("hash-without-space", K + "KRB=off#x\n" + K + "SKIP=50-aliases #60-prompt\n" + K + "BANNER=#\n"),
    ("unknown-and-odd-knobs", K + "NOT_A_KNOB=1\n" + K + "DISABLED=1\n" + K + "UPDATE_INTERVAL_H=12\n"
                              + K + "_X=y\n"),
    ("long-value", K + "SKIP=" + " ".join("frag-%03d" % i for i in range(300)) + "\n"),
    ("only-noise", "\n\n# nothing\nexport X=1\n"),
]

PRESETS = [
    ("none", {}),
    ("env-nonempty-wins", {K + "KRB": "on", K + "BANNER": "always"}),
    ("env-empty-is-unset", {K + "KRB": "", K + "BANNER": ""}),
]


def _knobs(content):
    names = set(re.findall(r"MU2EDAQ_DOTFILES_[A-Za-z0-9_-]*", content)) | {K + "KRB", K + "BANNER"}
    return sorted(n for n in names if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", n))


def _home(tmp_path, content, name="home"):
    home = tmp_path / name
    (home / ".mu2edaq").mkdir(parents=True, exist_ok=True)
    (home / ".mu2edaq" / "dotfiles.env").write_bytes(content.encode("utf-8"))
    return home


def _env(home, extra):
    env = {"PATH": h.BASE_PATH, "HOME": str(home), "LC_ALL": "C"}
    env.update(extra)
    return env


def _parse(out):
    vals = {}
    for line in out.splitlines():
        k, _, v = line.partition("=")
        vals[k] = None if v in (UNSET, "") else v   # empty counts as unset (rule 6)
    return vals


def _sh_dump(knobs):
    return "".join('eval "_v=\\${%s-%s}"; printf "%%s=%%s\\n" %s "$_v"\n' % (k, UNSET, k) for k in knobs)


def _core(shell, home, knobs, env, pre=""):
    """The reference: lib/core.sh's in-shell parser."""
    script = "%s. %s\n_df_cfg_dotenv\n%s" % (pre, h.sq(CORE), _sh_dump(knobs))
    p = subprocess.run([shell, "-c", script], env=_env(home, env), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0 and p.stderr == b"", p.stderr
    return _parse(p.stdout.decode("utf-8", "surrogateescape"))


def _sh(shell, home, knobs, env, pre="", args=()):
    script = '%seval "$(%s %s --sh %s %s)"\n%s' % (
        pre, h.sq("/bin/sh"), h.sq(DOTENV), h.sq(home / ".mu2edaq" / "dotfiles.env"),
        " ".join(h.sq(a) for a in args), _sh_dump(knobs))
    p = subprocess.run([shell, "-c", script], env=_env(home, env), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0, p.stderr
    return _parse(p.stdout.decode("utf-8", "surrogateescape")), p.stderr.decode()


def _tcsh(home, knobs, env, pre=""):
    tcsh = h.consumer_path("tcsh")
    lines = [pre, 'eval "`/bin/sh %s --csh %s`"' % (DOTENV, home / ".mu2edaq" / "dotfiles.env")]
    for k in knobs:
        lines.append("if ($?%s) then\n  printf '%%s=%%s\\n' %s \"$%s\"\nelse\n  echo %s=%s\nendif"
                     % (k, k, k, k, UNSET))
    script = home.parent / ("dump-%s.csh" % home.name)
    script.write_text("\n".join(lines) + "\n")
    p = subprocess.run([tcsh, "-f", str(script)], env=_env(home, env), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0, p.stderr
    return _parse(p.stdout.decode("utf-8", "surrogateescape")), p.stderr.decode()


def _expected_tilde(home):
    return {K + "KRB_KEYTAB_DIR": "%s/keytabs" % home, K + "PATH_PREPEND": "~x/bin",
            K + "PATH_APPEND": "/a:~/b", K + "MANPATH_PREPEND": "%s/" % home, K + "SECRETS_FILE": "~"}


@pytest.mark.parametrize("preset", PRESETS, ids=[p[0] for p in PRESETS])
@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
def test_dotfiles_env_grammar_matches_core_sh(case, preset, tmp_path):
    name, content = case
    home = _home(tmp_path, content)
    knobs = _knobs(content)
    env = preset[1]
    want = _core("/bin/sh", home, knobs, env)
    dash = h.find_dash()
    if dash:
        assert _core(dash, home, knobs, env) == want
    for shell in [h.find_bash()[0]] + ([dash] if dash else []):
        got, err = _sh(shell, home, knobs, env)
        assert got == want, (shell, got, want)
        assert err == ""
    if h.find_tcsh():
        got, err = _tcsh(home, knobs, env)
        assert got == want, ("tcsh", got, want)
        assert err == ""
    if name == "tilde" and not env:
        for k, v in _expected_tilde(home).items():
            assert want[k] == v, k
    if name == "basic" and preset[0] == "env-nonempty-wins":
        assert want[K + "KRB"] == "on" and want[K + "BANNER"] == "always"
    if name == "basic" and preset[0] == "env-empty-is-unset":
        assert want[K + "KRB"] == "off" and want[K + "BANNER"] == "never"


def test_an_earlier_load_in_the_same_shell_wins(tmp_path):
    """Rule 7 for shell variables: sh decides at eval time; csh through the deferred eval."""
    home = _home(tmp_path, K + "KRB=off\n" + K + "BANNER=never\n" + K + "TRACE=1\n")
    knobs = [K + "KRB", K + "BANNER", K + "TRACE"]
    pre = K + "KRB=earlier; " + K + "BANNER=; "
    for shell in [h.find_bash()[0], "/bin/sh"] + ([h.find_dash()] if h.find_dash() else []):
        got, _ = _sh(shell, home, knobs, {}, pre=pre)
        assert got == {K + "KRB": "earlier", K + "BANNER": "never", K + "TRACE": "1"}, shell
        assert got == _core(shell, home, knobs, {}, pre=pre)
    if h.find_tcsh():
        got, _ = _tcsh(home, knobs, {}, pre='set %sKRB=earlier\nset %sBANNER=""' % (K, K))
        assert got == {K + "KRB": "earlier", K + "BANNER": "never", K + "TRACE": "1"}


def test_knobs_are_shell_variables_never_exported(tmp_path):
    home = _home(tmp_path, K + "KRB=off\n")
    p = subprocess.run(["/bin/sh", "-c", 'eval "$(/bin/sh %s --sh %s)"; printf "[%%s]" "$%sKRB"; '
                        'sh -c \'printf "[%%s]" "${%sKRB-unset}"\''
                        % (DOTENV, home / ".mu2edaq" / "dotfiles.env", K, K)],
                       env=_env(home, {}), stdout=subprocess.PIPE, timeout=30)
    assert p.stdout == b"[off][unset]"
    if h.find_tcsh():
        script = tmp_path / "x.csh"
        script.write_text('eval "`/bin/sh %s --csh %s`"\necho "[$%sKRB]"\nprintenv %sKRB || echo not-exported\n'
                          % (DOTENV, home / ".mu2edaq" / "dotfiles.env", K, K))
        p = subprocess.run([h.find_tcsh(), "-f", str(script)], env=_env(home, {}), stdout=subprocess.PIPE,
                           timeout=30)
        assert p.stdout == b"[off]\nnot-exported\n"


def test_csh_drops_a_home_it_cannot_carry(tmp_path):
    """~/ expands to $HOME; a HOME with a character csh cannot carry drops that knob (sh keeps it)."""
    home = _home(tmp_path, K + "KRB_KEYTAB_DIR=~/kt\n" + K + "KRB=off\n", name="h!me")
    knobs = [K + "KRB_KEYTAB_DIR", K + "KRB"]
    got, err = _sh("/bin/sh", home, knobs, {})
    assert got[K + "KRB_KEYTAB_DIR"] == "%s/kt" % home
    p = subprocess.run(["/bin/sh", str(DOTENV), "--csh", str(home / ".mu2edaq" / "dotfiles.env")],
                       env=_env(home, {}), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    code, err = p.stdout.decode(), p.stderr.decode()
    assert "KRB_KEYTAB_DIR" not in code and "set %sKRB='off';" % K in code
    assert err == ("mu2edaq-dotenv: %sKRB_KEYTAB_DIR not set: its value has a character csh cannot "
                   "carry here\n" % K)


# --------------------------------------------------------------------------------------------
# Grammar 2: generic dotenv (--prefix)
# --------------------------------------------------------------------------------------------

GENERIC = (
    "APP_A=1\n"                          # 1
    "export APP_B='two words'\n"         # 2
    'APP_C="dq # not a comment"\n'       # 3
    "   APP_D=  spaced value  \n"        # 4
    "OTHER=x\n"                          # 5 (other prefix)
    "APP_E=it's\n"                       # 6 (csh drops)
    "APP_F=$HOME/x\n"                    # 7 (literal; csh drops)
    "#APP_G=1\n"                         # 8 comment
    "APP_H\n"                            # 9 invalid
    "1APP=1\n"                           # 10 invalid
    "APP_I=crlf\r\n"                     # 11
    "APP_J=first\n"                      # 12
    "APP_J=second\n"                     # 13 last wins
    "APP_K=\n"                           # 14 empty
    'APP_L="unterminated\n'              # 15 kept as is
    "export   APP_M=tabs\tinside\n"      # 16
    "APP-N=1\n"                          # 17 invalid
    "APP_O='a'b'\n"                      # 18 outer quotes only
    "APP_P=\"'\"\n"                      # 19 a lone ' inside "..."
    "\n"
    "export\n"                           # 21 invalid
)
GENERIC_WANT = {"APP_A": "1", "APP_B": "two words", "APP_C": "dq # not a comment", "APP_D": "spaced value",
                "APP_E": "it's", "APP_F": "$HOME/x", "APP_I": "crlf", "APP_J": "second", "APP_K": "",
                "APP_L": '"unterminated', "APP_M": "tabs\tinside", "APP_O": "a'b", "APP_P": "'"}
CSH_DROPPED = {"APP_E", "APP_F", "APP_O", "APP_P"}


def _generic(tmp_path, mode, prefix, env_extra=None, content=GENERIC):
    f = tmp_path / "app.env"
    f.write_bytes(content.encode())
    env = _env(tmp_path, env_extra or {})
    return subprocess.run(["/bin/sh", str(DOTENV), "--" + mode, str(f), "--prefix", prefix], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_generic_dotenv(consumer, tmp_path, shim_env):
    mode = "csh" if consumer == "tcsh" else "sh"
    p = _generic(tmp_path, mode, "APP_", {"APP_A": "from-env"})
    code, err = p.stdout.decode(), p.stderr.decode()
    assert p.returncode == 0
    assert h.code_lines_are_eval_only(code, mode), code
    assert "APP_A" not in code, "a non-empty environment value wins"
    assert "OTHER" not in code
    want_notes = ["mu2edaq-dotenv: app.env:%d ignored (not [export ]KEY=VALUE)" % n for n in (9, 10, 17, 21)]
    got_notes = [l for l in err.splitlines() if "ignored" in l]
    assert got_notes == want_notes
    for secret in ("two words", "spaced value", "crlf", "second"):
        assert secret not in err
    # evaluate it
    work = tmp_path / "w"
    work.mkdir()
    (work / "code.txt").write_text(code)
    shell = h.consumer_path(consumer)
    if consumer == "tcsh":
        argv = [shell, "-f", "-c", 'eval "`cat %s`"; env > %s' % (work / "code.txt", work / "env.txt")]
    else:
        argv = [shell, "-c", 'eval "$(cat %s)"; env > %s' % (h.sq(work / "code.txt"), h.sq(work / "env.txt"))]
    r = subprocess.run(argv, env=_env(tmp_path, {"APP_A": "from-env"}), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30)
    assert r.returncode == 0, r.stderr
    got = h.parse_env((work / "env.txt").read_text())
    for k, v in GENERIC_WANT.items():
        if k == "APP_A":
            assert got[k] == "from-env"
        elif mode == "csh" and k in CSH_DROPPED:
            assert k not in got, k
        else:
            assert got.get(k) == v, (k, got.get(k), v)
    assert "OTHER" not in got
    if mode == "csh":
        for k in sorted(CSH_DROPPED):
            assert "mu2edaq-dotenv: %s not set: its value contains a character csh cannot quote" % k in err


def test_generic_empty_prefix_takes_every_key(tmp_path):
    p = _generic(tmp_path, "sh", "", content="A=1\nB_2=two\n_C=3\n")
    assert p.stdout.decode() == "export A='1';\nexport B_2='two';\nexport _C='3';\n"


def test_dotfiles_prefix_selects_the_knob_grammar(tmp_path):
    home = _home(tmp_path, K + "KRB=off\nexport " + K + "BANNER=never\n")
    f = home / ".mu2edaq" / "dotfiles.env"
    a = subprocess.run(["/bin/sh", str(DOTENV), "--sh", str(f)], env=_env(home, {}), stdout=subprocess.PIPE)
    b = subprocess.run(["/bin/sh", str(DOTENV), "--sh", str(f), "--prefix", K], env=_env(home, {}),
                       stdout=subprocess.PIPE)
    assert a.stdout == b.stdout == ('[ -n "${%sKRB:-}" ] || %sKRB=\'off\';\n' % (K, K)).encode()


@pytest.mark.parametrize("args,rc", [([], 2), (["--sh"], 2), (["--sh", "a", "b"], 2), (["--sh", "--csh", "f"], 2),
                                     (["--sh", "f", "--prefix"], 2), (["--sh", "f", "--prefix", "1x"], 2),
                                     (["--sh", "f", "--prefix", "a-b"], 2), (["--sh", "f", "--bogus"], 2),
                                     (["--help"], 0), (["--version"], 0)])
def test_command_line(args, rc, tmp_path):
    p = subprocess.run(["/bin/sh", str(DOTENV)] + args, env=_env(tmp_path, {}), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30, cwd=str(tmp_path))
    assert p.returncode == rc
    if rc:
        assert p.stdout == b""


def test_missing_or_unreadable_file(tmp_path):
    p = subprocess.run(["/bin/sh", str(DOTENV), "--csh", str(tmp_path / "absent.env")], env=_env(tmp_path, {}),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert (p.returncode, p.stdout, p.stderr) == (0, b"", b"")
    p = subprocess.run(["/bin/sh", str(DOTENV), "--sh", str(tmp_path)], env=_env(tmp_path, {}),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0 and p.stdout == b""
    assert p.stderr.decode() == "mu2edaq-dotenv: %s is not a readable file\n" % tmp_path


def test_sourcing_with_the_guard_only_defines_functions(tmp_path):
    p = subprocess.run(["/bin/sh", "-c", '_DF_DOTENV_LIB=1; . %s; command -v _dv_each_generic; '
                        'command -v _dv_each_knob' % h.sq(DOTENV)], env=_env(tmp_path, {}),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert p.returncode == 0 and p.stderr == b""
    assert p.stdout.decode().split() == ["_dv_each_generic", "_dv_each_knob"]
