"""Stream A0: runtime/lib/core.sh, the in-shell helpers every login shell sources.

Covers: silent, side-effect-free sourcing under set -eu in bash 3.2+, bash --posix, dash and
sh; builtins only (PATH points at an empty directory); df_cfg_load precedence
(environment > dotfiles.env > generated > built-in, empty = unset) and the dotfiles.env
grammar; built-in defaults equal config/defaults.yaml; PATH/MANPATH helpers (idempotence,
order, the MANPATH trailing colon); df_frag_pick; df_trace.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

CORE = h.LIB / "core.sh"
KNOB_VARS = [h.KNOB_PREFIX + k for k in h.ALL_KNOBS]
ENV_VARS = [h.KNOB_PREFIX + k for k in h.ENV_PHASE_KNOBS]
JOB_CONTROL_NOISE = re.compile(r"no job control in this shell|job control turned off|"
                               r"cannot set terminal process group|Inappropriate ioctl")
shells = pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)


def _setup(tmp_path, dotenv=None, env_extra=None):
    home = tmp_path / "home"
    (home / ".mu2edaq").mkdir(parents=True, exist_ok=True)
    if dotenv is not None:
        (home / ".mu2edaq" / "dotfiles.env").write_bytes(dotenv.encode("utf-8"))
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir(exist_ok=True)
    env = h.clean_env(home, env_extra)
    env["PATH"] = str(empty_bin)  # builtins only: an external command would fail loudly
    return home, env


def _core(shell, body, env, rt=None, strict=True, input=None):
    pre = "set -eu; " if strict else ""
    rt_line = "_mu2edaq_rt=%s; " % h.sq(rt) if rt else ""
    return h.run_sh(shell[1], "%s. %s; %s\n%s" % (pre, h.sq(CORE), rt_line, body), env, input=input)


def _df_vars(stdout):
    return sorted({l.split("=", 1)[0] for l in stdout.splitlines() if re.match(r"_df_\w*=", l)})


# ---------------------------------------------------------------------------------------------
# Sourcing
# ---------------------------------------------------------------------------------------------
@shells
def test_sourcing_is_silent_and_defines_only_functions(tmp_path, shell):
    _home, env = _setup(tmp_path)
    res = _core(shell, "set", env)
    assert res.returncode == 0 and res.stderr == ""
    assert _df_vars(res.stdout) == []
    assert not any(l.startswith(h.KNOB_PREFIX) for l in res.stdout.splitlines())
    res = _core(shell, ". %s; echo twice-ok" % h.sq(CORE), env)  # re-sourcing is harmless
    assert (res.returncode, res.stdout, res.stderr) == (0, "twice-ok\n", "")


@shells
def test_every_function_is_quiet_and_leaves_no_temporaries(tmp_path, shell):
    home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_KRB=off\n")
    frag = tmp_path / "10-x.sh"
    frag.write_text(": fragment\n")
    body = ("df_cfg_load env; df_cfg_load all; V=/usr/bin; df_path_prepend V /a:/b; "
            "df_path_append V /c; df_path_dedup V; df_frag_pick %s; df_trace label; set"
            % h.sq(frag))
    res = _core(shell, body, env, rt=h.GOLDEN_RT)
    assert res.returncode == 0 and res.stderr == ""
    assert _df_vars(res.stdout) == ["_df_frag", "_df_trace_prev"]


def test_core_has_no_command_substitution_or_backticks():
    code = "\n".join(l for l in CORE.read_text().splitlines() if not l.lstrip().startswith("#"))
    assert "$(" not in code.replace("$((", "") and "`" not in code


# ---------------------------------------------------------------------------------------------
# df_cfg_load
# ---------------------------------------------------------------------------------------------
KT = "MU2EDAQ_DOTFILES_KRB_TIMEOUT"  # built-in 5, fixture generated 11
PRECEDENCE = [
    # id, environment, dotfiles.env line, release dir with generated/, expected
    ("env-wins", {KT: "42"}, "%s=21\n" % KT, True, "42"),
    ("env-empty-then-file", {KT: ""}, "%s=21\n" % KT, True, "21"),
    ("file", {}, "%s=21\n" % KT, True, "21"),
    ("file-empty-then-generated", {}, "%s=\n" % KT, True, "11"),
    ("generated", {}, "", True, "11"),
    ("no-dotfiles-env", {}, None, True, "11"),
    ("builtin", {}, "", False, "5"),
    ("all-empty-builtin", {KT: ""}, "%s=\n" % KT, False, "5"),
    ("file-beats-builtin", {}, "%s=21\n" % KT, False, "21"),
]


@shells
@pytest.mark.parametrize("env_extra,line,with_rt,expected", [p[1:] for p in PRECEDENCE],
                         ids=[p[0] for p in PRECEDENCE])
def test_cfg_load_precedence(tmp_path, shell, env_extra, line, with_rt, expected):
    _home, env = _setup(tmp_path, line, env_extra)
    res = _core(shell, 'df_cfg_load all; printf "%%s\\n" "$%s"' % KT, env,
                rt=h.GOLDEN_RT if with_rt else None)
    assert (res.returncode, res.stdout, res.stderr) == (0, expected + "\n", "")


@shells
def test_cfg_load_shell_variable_already_set_wins(tmp_path, shell):
    _home, env = _setup(tmp_path, "%s=21\nMU2EDAQ_DOTFILES_BANNER=never\n" % KT)
    body = ('%s=33; MU2EDAQ_DOTFILES_BANNER=; df_cfg_load all; printf "%%s %%s\\n" "$%s" '
            '"$MU2EDAQ_DOTFILES_BANNER"' % (KT, KT))
    res = _core(shell, body, env, rt=h.GOLDEN_RT)
    assert (res.returncode, res.stdout, res.stderr) == (0, "33 never\n", "")


@shells
def test_cfg_load_env_phase_scope(tmp_path, shell):
    home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_PATH_APPEND=/from/file\n")
    body = "df_cfg_load env\n%s\necho ---\ndf_cfg_load all\n%s" % (
        h.print_vars_sh(KNOB_VARS), h.print_vars_sh(KNOB_VARS))
    res = _core(shell, body, env, rt=h.GOLDEN_RT)
    assert res.returncode == 0 and res.stderr == ""
    after_env, after_all = res.stdout.split("---\n")
    got_env = h.parse_kv(after_env)
    assert sorted(got_env) == sorted(ENV_VARS), "env mode resolves the ENV-phase knobs only"
    assert got_env["MU2EDAQ_DOTFILES_PATH_APPEND"] == "/from/file"
    assert got_env["MU2EDAQ_DOTFILES_PATH_PREPEND"] == "%s/.local/fixture-bin" % home
    assert got_env["MU2EDAQ_DOTFILES_SKIP"] == "13-none"   # fixture puts SKIP in env:
    assert got_env["MU2EDAQ_DOTFILES_TRACE"] == "0"        # built-in in env mode
    got_all = h.parse_kv(after_all)
    assert sorted(got_all) == sorted(KNOB_VARS)
    expected = h.defaults_expected(h.FIXTURE_CONFIG, str(home))
    expected["MU2EDAQ_DOTFILES_PATH_APPEND"] = "/from/file"
    assert got_all == expected
    assert "<unset>" not in after_all
    assert "MU2EDAQ_DOTFILES_DISABLE" not in res.stdout


@shells
def test_builtin_defaults_equal_config_defaults_yaml(tmp_path, shell):
    """No generated files: the built-in layer alone must reproduce config/defaults.yaml."""
    home, env = _setup(tmp_path)
    res = _core(shell, "df_cfg_load all\n" + h.print_vars_sh(KNOB_VARS), env)
    assert res.returncode == 0 and res.stderr == ""
    assert h.parse_kv(res.stdout) == h.defaults_expected(h.CONFIG, str(home))


@shells
def test_repo_generated_layer_equals_builtin_layer(tmp_path, shell):
    home, env = _setup(tmp_path)
    rt = tmp_path / "rt"
    rt.mkdir()
    (rt / "generated").symlink_to(h.GENERATED)
    res = _core(shell, "df_cfg_load all\n" + h.print_vars_sh(KNOB_VARS), env, rt=rt)
    assert res.returncode == 0 and res.stderr == ""
    assert h.parse_kv(res.stdout) == h.defaults_expected(h.CONFIG, str(home))


DOTENV_GRAMMAR = (
    "# a comment\n"
    "\n"
    "MU2EDAQ_DOTFILES_KRB=on   # inline comment and blanks are dropped\n"
    "MU2EDAQ_DOTFILES_PATH_APPEND=~/mybin:/opt/x\n"
    "MU2EDAQ_DOTFILES_DISABLE=1\n"
    "MU2EDAQ_DOTFILES_BANNER=bad$value\n"
    "  MU2EDAQ_DOTFILES_TRACE=1\n"
    "MU2EDAQ_DOTFILES_SKIP=50-aliases 60-prompt\n"
    "MU2EDAQ_DOTFILES_SKIP=50-aliases\n"
    "MU2EDAQ_DOTFILES_==x\n"
    "export MU2EDAQ_DOTFILES_UPDATE_MODE=off\n"
    "MU2EDAQ_DOTFILES_VAULT_ADDR=\"https://quoted.example.org\"\n"
    "mu2edaq_dotfiles_krb_realm=LOWER.CASE\n"
    "MU2EDAQ_DOTFILES_KRB_REALM=IT'S\n"
    "MU2EDAQ_DOTFILES_IDENTITY_BIND=tty\r\n"
    "MU2EDAQ_DOTFILES_SECRETS_FILE=~/s.env\n"
    "MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR=/a/~/b\n"
    "MU2EDAQ_DOTFILES_UPDATE_REMOTE=   https://e.example.org/r.git   \n"
    "MU2EDAQ_DOTFILES_VAULT_KV_MOUNT=a;b\n"
    "MU2EDAQ_DOTFILES_VAULT_AUTH_PATH=$(id)\n"
    "MU2EDAQ_DOTFILES_KRB_PRINCIPAL=`id`\n"
    "MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB=tab\there\n"
    "MU2EDAQ_DOTFILES_CUSTOM_KNOB=x\n"
    "MU2EDAQ_DOTFILES_PROMPT_TIMEOUT=30\n"
    "MU2EDAQ_DOTFILES_SNOOZE_H=48"  # last line without a newline
)


@shells
def test_dotfiles_env_grammar(tmp_path, shell):
    home, env = _setup(tmp_path, DOTENV_GRAMMAR)
    names = KNOB_VARS + ["MU2EDAQ_DOTFILES_DISABLE", "MU2EDAQ_DOTFILES_CUSTOM_KNOB",
                         "MU2EDAQ_DOTFILES_"]
    res = _core(shell, "df_cfg_load all\n" + h.print_vars_sh(names[:-1]), env, rt=h.GOLDEN_RT)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    fixture = h.defaults_expected(h.FIXTURE_CONFIG, str(home))
    expected = dict(fixture)
    expected.update({
        "MU2EDAQ_DOTFILES_KRB": "on",
        "MU2EDAQ_DOTFILES_PATH_APPEND": "%s/mybin:/opt/x" % home,
        "MU2EDAQ_DOTFILES_SKIP": "50-aliases",
        "MU2EDAQ_DOTFILES_IDENTITY_BIND": "tty",
        "MU2EDAQ_DOTFILES_SECRETS_FILE": "%s/s.env" % home,
        "MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR": "/a/~/b",
        "MU2EDAQ_DOTFILES_UPDATE_REMOTE": "https://e.example.org/r.git",
        "MU2EDAQ_DOTFILES_CUSTOM_KNOB": "x",
        "MU2EDAQ_DOTFILES_PROMPT_TIMEOUT": "30",
        "MU2EDAQ_DOTFILES_SNOOZE_H": "48",
    })
    assert "MU2EDAQ_DOTFILES_DISABLE<unset>" in res.stdout  # environment-only knob
    assert got == expected
    # Ignored lines kept their lower layers: BANNER, TRACE, UPDATE_MODE, VAULT_ADDR, KRB_REALM,
    # VAULT_KV_MOUNT, VAULT_AUTH_PATH, KRB_PRINCIPAL and KRB_FALLBACK_KEYTAB are the fixture's.
    for knob in ("BANNER", "TRACE", "UPDATE_MODE", "VAULT_ADDR", "KRB_REALM", "VAULT_KV_MOUNT",
                 "VAULT_AUTH_PATH", "KRB_PRINCIPAL", "KRB_FALLBACK_KEYTAB"):
        assert got[h.KNOB_PREFIX + knob] == fixture[h.KNOB_PREFIX + knob], knob


@shells
@pytest.mark.parametrize("lines,expected", [
    ("%s=21\n%s=22\n" % (KT, KT), "22"),
    ("%s=21\n%s=bad;\n" % (KT, KT), "21"),
    ("%s=21\n%s=\n" % (KT, KT), "11"),
    ("%s=\n%s=23\n" % (KT, KT), "23"),
], ids=["last-wins", "invalid-later-line-ignored", "empty-later-line-unsets", "empty-then-value"])
def test_dotfiles_env_repeated_knob(tmp_path, shell, lines, expected):
    _home, env = _setup(tmp_path, lines)
    res = _core(shell, 'df_cfg_load all; printf "%%s\\n" "$%s"' % KT, env, rt=h.GOLDEN_RT)
    assert (res.returncode, res.stdout, res.stderr) == (0, expected + "\n", "")


@shells
def test_dotfiles_env_that_is_a_directory_or_unreadable(tmp_path, shell):
    home, env = _setup(tmp_path)
    (home / ".mu2edaq" / "dotfiles.env").mkdir()
    res = _core(shell, 'df_cfg_load all; printf "%%s\\n" "$%s"' % KT, env, rt=h.GOLDEN_RT)
    assert (res.returncode, res.stdout, res.stderr) == (0, "11\n", "")
    if os.geteuid() == 0:
        return  # root reads anything
    (home / ".mu2edaq" / "dotfiles.env").rmdir()
    f = home / ".mu2edaq" / "dotfiles.env"
    f.write_text("%s=21\n" % KT)
    f.chmod(0)
    try:
        res = _core(shell, 'df_cfg_load all; printf "%%s\\n" "$%s"' % KT, env, rt=h.GOLDEN_RT)
        assert (res.returncode, res.stdout, res.stderr) == (0, "11\n", "")
    finally:
        f.chmod(0o600)


@shells
def test_cfg_load_without_home_and_bad_mode(tmp_path, shell):
    _home, env = _setup(tmp_path)
    del env["HOME"]
    res = _core(shell, 'df_cfg_load all; printf "%s\\n" "$MU2EDAQ_DOTFILES_PATH_PREPEND"; '
                       'df_cfg_load bogus || echo "status=$?"', env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "/.local/bin\nstatus=2\n", "")


@shells
def test_cfg_load_does_not_consume_stdin(tmp_path, shell):
    _home, env = _setup(tmp_path, "%s=21\n" % KT)
    res = _core(shell, 'df_cfg_load env; df_cfg_load all; IFS= read -r l; printf "%s\\n" "$l"',
                env, rt=h.GOLDEN_RT, input="PAYLOAD\nmore\n")
    assert (res.returncode, res.stdout, res.stderr) == (0, "PAYLOAD\n", "")


# ---------------------------------------------------------------------------------------------
# PATH and MANPATH
# ---------------------------------------------------------------------------------------------
TEN_PATH = ('df_path_prepend PATHV "$MU2EDAQ_DOTFILES_PATH_PREPEND"; '
            'df_path_append PATHV "$MU2EDAQ_DOTFILES_PATH_APPEND" "$HOME/.mu2edaq/current/bin"; '
            'df_path_dedup PATHV; printf "%s\\n" "$PATHV"')
# sh.d/12-manpath (contract 1.5: ~/.mu2edaq/current/man after the knob's directories).
TWELVE_MANPATH = ('if [ -z "${MANP:-}" ]; then MANP=; '
                  'df_path_prepend MANP "$MU2EDAQ_DOTFILES_MANPATH_PREPEND" "$HOME/.mu2edaq/current/man"; '
                  'MANP=$MANP:; '
                  'else df_path_prepend MANP "$MU2EDAQ_DOTFILES_MANPATH_PREPEND" "$HOME/.mu2edaq/current/man"; fi; '
                  'printf "%s\\n" "$MANP"')


@shells
def test_path_fragment_logic_is_idempotent(tmp_path, shell):
    home, env = _setup(tmp_path)
    body = "df_cfg_load env; PATHV=/usr/bin:/bin:/usr/bin\n" + "\n".join([TEN_PATH] * 3)
    res = _core(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    want = "%s/.local/bin:/usr/bin:/bin:%s/bin:%s/.mu2edaq/current/bin" % (home, home, home)
    assert res.stdout.splitlines() == [want] * 3


@shells
@pytest.mark.parametrize("start,expected", [
    (None, "{h}/.local/share/man:{h}/man:{c}:"),
    ("", "{h}/.local/share/man:{h}/man:{c}:"),
    ("/usr/share/man:", "{h}/.local/share/man:{h}/man:{c}:/usr/share/man:"),
    (":/opt/man", "{h}/.local/share/man:{h}/man:{c}::/opt/man"),
    ("{h}/man:/usr/share/man", "{h}/.local/share/man:{c}:{h}/man:/usr/share/man"),
    (":", "{h}/.local/share/man:{h}/man:{c}::"),
    ("{c}:/usr/share/man", "{h}/.local/share/man:{h}/man:{c}:/usr/share/man"),
], ids=["unset", "empty", "trailing-colon", "leading-colon", "one-present", "colon-only", "current-present"])
def test_manpath_fragment_logic(tmp_path, shell, start, expected):
    home, env = _setup(tmp_path)
    cur = "%s/.mu2edaq/current/man" % home
    init = "" if start is None else "MANP=%s; " % h.sq(start.format(h=home, c=cur))
    res = _core(shell, "df_cfg_load env; %s\n%s" % (init, "\n".join([TWELVE_MANPATH] * 3)), env)
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == [expected.format(h=home, c=cur)] * 3


@shells
def test_the_manpath_fragment_is_the_tested_logic(tmp_path, shell):
    """sh.d/12-manpath.sh itself gives what TWELVE_MANPATH gives (the fragment, not a copy)."""
    home, env = _setup(tmp_path)
    frag = h.REPO / "runtime" / "sh.d" / "12-manpath.sh"
    body = ("df_cfg_load env; MANPATH=/usr/share/man:; . %s; . %s; printf '%%s\\n' \"$MANPATH\"; "
            "MANPATH=; . %s; printf '%%s\\n' \"$MANPATH\"" % (h.sq(str(frag)), h.sq(str(frag)), h.sq(str(frag))))
    res = _core(shell, body, env)
    assert (res.returncode, res.stderr) == (0, ""), res
    pre = "%s/.local/share/man:%s/man:%s/.mu2edaq/current/man" % (home, home, home)
    assert res.stdout.splitlines() == [pre + ":/usr/share/man:", pre + ":"]


@shells
@pytest.mark.parametrize("init,ops,expected", [
    ("/usr/bin", "df_path_prepend V /a /b", "/a:/b:/usr/bin"),
    ("/usr/bin", "df_path_prepend V /a:/b", "/a:/b:/usr/bin"),
    ("/usr/bin", "df_path_append V /a /b:/c", "/usr/bin:/a:/b:/c"),
    ("/b:/usr/bin", "df_path_prepend V /a /b", "/a:/b:/usr/bin"),
    ("/usr/bin:/a", "df_path_prepend V /a", "/usr/bin:/a"),
    ("/usr/bin", "df_path_prepend V rel '' ./x :: /a//b", "/a//b:/usr/bin"),
    ("/usr/bin", "df_path_append V '/opt/a b' '/opt/x*y' '/opt/[ab]'",
     "/usr/bin:/opt/a b:/opt/x*y:/opt/[ab]"),
    ("/opt/xay:/opt/a", "df_path_append V '/opt/x?y' '/opt/[ab]'", "/opt/xay:/opt/a:/opt/x?y:/opt/[ab]"),
    ("", "df_path_append V /a; df_path_prepend V /z", "/z:/a"),
    ("/a:", "df_path_append V /b", "/a::/b"),
    ("/a:/b:/a:", "df_path_dedup V", "/a:/b:"),
    ("::/a::/a", "df_path_dedup V", ":/a"),
    ("/x:/y:/x:/z:/y", "df_path_dedup V", "/x:/y:/z"),
    ("/usr/bin", "df_path_prepend V", "/usr/bin"),
], ids=["order", "colon-arg", "append", "present-not-moved", "present-later", "relative-ignored",
        "special-chars", "literal-match", "from-empty", "append-after-trailing-colon",
        "dedup-keeps-trailing", "dedup-empties", "dedup", "no-dirs"])
def test_path_helpers(tmp_path, shell, init, ops, expected):
    _home, env = _setup(tmp_path)
    res = _core(shell, 'V=%s; %s; printf "%%s\\n" "$V"' % (h.sq(init), ops), env)
    assert (res.returncode, res.stdout, res.stderr) == (0, expected + "\n", "")


@shells
def test_path_helpers_on_unset_variable_and_bad_name(tmp_path, shell):
    _home, env = _setup(tmp_path)
    body = ('df_path_prepend NEWV /a; df_path_append NEWV2 /b; printf "%s %s\\n" "$NEWV" "$NEWV2"; '
            'export -p | while IFS= read -r l; do case $l in *NEWV*) echo exported;; esac; done; '
            'df_path_prepend "bad-name" /a || echo "s1=$?"; df_path_dedup "1x" || echo "s2=$?"; '
            'df_path_append "" /a || echo "s3=$?"')
    res = _core(shell, body, env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "/a /b\ns1=1\ns2=1\ns3=1\n", "")


# ---------------------------------------------------------------------------------------------
# df_frag_pick
# ---------------------------------------------------------------------------------------------
def _frag_dir(tmp_path):
    d = tmp_path / "sh.d"
    d.mkdir()
    for name in ("10-path.sh", "10-path.bash", "12-manpath.sh", "14-env.sh", "50-aliases.sh",
                 "55-functions.sh", "55-functions.bash", "60-prompt.sh"):
        (d / name).write_text('picked="$picked %s"\n' % name)
    (d / "70-dir.sh").mkdir()
    (d / "55-functions.bash").chmod(0)  # unreadable twin: fall back to .sh
    return d


@shells
def test_frag_pick_loop(tmp_path, shell):
    _home, env = _setup(tmp_path, None, {"MU2EDAQ_DOTFILES_SKIP": "50-aliases 14-env"})
    d = _frag_dir(tmp_path)
    try:
        body = ('picked=; for f in %s/[0-9][0-9]-*.sh %s/none-*.sh; do df_frag_pick "$f" || continue; '
                '. "$_df_frag"; done; printf "%%s\\n" "$picked"' % (h.sq(d), h.sq(d)))
        res = _core(shell, body, env)
    finally:
        (d / "55-functions.bash").chmod(0o644)
    assert res.returncode == 0 and res.stderr == ""
    picked = res.stdout.split()
    is_bash = shell[0].startswith("bash")
    first = "10-path.bash" if is_bash else "10-path.sh"
    unreadable_ok = os.geteuid() != 0
    funcs = "55-functions.sh" if (unreadable_ok or not is_bash) else "55-functions.bash"
    assert picked == [first, "12-manpath.sh", funcs, "60-prompt.sh"]


@shells
def test_frag_pick_status_and_result_variable(tmp_path, shell):
    _home, env = _setup(tmp_path, None, {"MU2EDAQ_DOTFILES_SKIP": "60-prompt"})
    d = _frag_dir(tmp_path)
    (d / "55-functions.bash").chmod(0o644)
    cases = ["%s/12-manpath.sh" % d, "%s/60-prompt.sh" % d, "%s/70-dir.sh" % d,
             "%s/99-missing.sh" % d, "%s/[01][0-9]-*.zz" % d, ""]
    body = "".join('if df_frag_pick %s; then echo "ok $_df_frag"; else echo "no [$_df_frag]"; fi\n'
                   % h.sq(c) for c in cases)
    res = _core(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == ["ok %s/12-manpath.sh" % d] + ["no []"] * 5


@pytest.mark.parametrize("shell", h.bash_shells(), ids=[s[0] for s in h.bash_shells()])
def test_frag_pick_local_bash_twin_and_skip_of_twin(tmp_path, shell):
    _home, env = _setup(tmp_path, None, {"MU2EDAQ_DOTFILES_SKIP": "10-path"})
    d = _frag_dir(tmp_path)
    (d / "55-functions.bash").chmod(0o644)
    local = tmp_path / "local"
    local.mkdir()
    (local / "env.bash").write_text("")  # only a .bash file: chosen under bash for env.sh
    body = ('df_frag_pick %s/10-path.sh || echo skipped; df_frag_pick %s/env.sh && echo "$_df_frag"'
            % (h.sq(d), h.sq(local)))
    res = _core(shell, body, env)
    assert (res.returncode, res.stderr) == (0, "")
    assert res.stdout.splitlines() == ["skipped", "%s/env.bash" % local]


# ---------------------------------------------------------------------------------------------
# df_trace
# ---------------------------------------------------------------------------------------------
def _interactive(shell):
    argv = list(shell[1])
    if "bash" in shell[0]:
        argv += ["--norc", "--noprofile"]
    return argv + ["-i"]


def _strip_job_noise(stderr):
    return "".join(l for l in stderr.splitlines(True) if not JOB_CONTROL_NOISE.search(l))


@shells
def test_trace_is_silent_unless_enabled_and_interactive(tmp_path, shell):
    _home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_TRACE=1\n", {"ENV": ""})
    res = _core(shell, "df_cfg_load env; df_trace frag-a", env)  # non-interactive, TRACE=1
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    _home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_TRACE=0\n", {"ENV": ""})
    res = h.run_sh(_interactive(shell), ". %s; df_cfg_load env; df_trace frag-a" % h.sq(CORE),
                   env, input="")
    assert res.returncode == 0 and _strip_job_noise(res.stderr) == ""


@shells
def test_trace_prints_labels_when_enabled(tmp_path, shell):
    _home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_TRACE=1\n", {"ENV": ""})
    res = h.run_sh(_interactive(shell), ". %s; df_cfg_load env; df_trace 10-path; df_trace 12-manpath"
                   % h.sq(CORE), env, input="")
    assert res.returncode == 0 and res.stdout == ""
    lines = _strip_job_noise(res.stderr).splitlines()
    assert len(lines) == 3
    assert [l.split()[-1] for l in lines] == ["env", "10-path", "12-manpath"]
    assert all(l.startswith("mu2edaq-dotfiles: trace ") for l in lines)


@pytest.mark.needs_bash5
@pytest.mark.skipif(h.bash5() is None, reason="needs bash >= 5 ($EPOCHREALTIME)")
def test_trace_timing_with_epochrealtime(tmp_path):
    _home, env = _setup(tmp_path, "MU2EDAQ_DOTFILES_TRACE=1\n", {"ENV": ""})
    shell = ("bash5", [h.bash5()])
    res = h.run_sh(_interactive(shell), ". %s; df_cfg_load env; df_trace 10-path; df_trace 12-manpath"
                   % h.sq(CORE), env, input="")
    lines = _strip_job_noise(res.stderr).splitlines()
    assert res.returncode == 0 and len(lines) == 3
    for line in lines:
        assert re.match(r"mu2edaq-dotfiles: trace +\d+\.\d{3} ms  \S", line), line
