"""Stream A0: runtime/lib/emit.sh quoting, verified by round trips through real shells.

sh code is generated in every POSIX shell flavour and eval'ed in bash, dash and bash --posix;
csh code is eval'ed by tcsh exactly as the drivers consume it (eval "`helper --csh`"). The
value read back must equal the original byte for byte. Values csh cannot quote (' ! \\ ` $
newline) must be dropped with a note on stderr and no code on stdout.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

EMIT = h.LIB / "emit.sh"
VALUES = ["", "plain", "with space", "  lead and trail  ", "it's", "a'b'c", "''", "'",
          "back\\slash", "dollar $HOME", "`cmd`", "$(cmd)", "new\nline", "trailing\n", "\n",
          "tab\there", "glob *?[a]", "semi;colon|pipe&amp<>", "unicode é ü 漢字", "!bang", "-n",
          "--", "~tilde", "#hash", "%percent %s", "{a,b}", 'dq"quote', "\x01\x02ctl", "=equals",
          "a\\'b", "x\r",
          # every C0 control character except newline, and DEL: csh must keep them too
          "".join(chr(c) for c in list(range(1, 10)) + list(range(11, 32)) + [127])]
CSH_BAD = set("'!\\`$\n")
CSH_OK = [v for v in VALUES if not (set(v) & CSH_BAD)]
CSH_DROPPED = [v for v in VALUES if set(v) & CSH_BAD]
CONSUMERS = [s for s in h.POSIX_SHELLS if s[0] in ("bash3", "bash4", "bash5", "dash")] + \
    [s for s in h.POSIX_SHELLS if s[0].startswith("posix-")][:1]
needs_tcsh = pytest.mark.skipif(h.find_tcsh() is None, reason="tcsh not installed")


def _values_env(tmp_path, values):
    env = h.clean_env(tmp_path)
    for i, v in enumerate(values):
        env["V%d" % i] = v
    return env


def _emit(shell, mode, values, tmp_path, extra=""):
    """Run emit.sh in `shell`: export X<i> and set Y<i> for every value. Returns the result."""
    body = ". %s\ndf_emit_init %s\n%s\n" % (h.sq(EMIT), mode, extra)
    for i in range(len(values)):
        body += ('eval "v=\\$V%d"; df_emit_export X%d "$v" || echo "dropX%d" >&2; '
                 'df_emit_var Y%d "$v" || echo "dropY%d" >&2\n' % (i, i, i, i, i))
    return h.run_sh(shell[1], body, _values_env(tmp_path, values))


@pytest.mark.parametrize("consumer", CONSUMERS, ids=[c[0] for c in CONSUMERS])
@pytest.mark.parametrize("emitter", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_sh_round_trip(tmp_path, emitter, consumer):
    res = _emit(emitter, "sh", VALUES, tmp_path)
    assert res.returncode == 0 and res.stderr == ""
    code = tmp_path / "code.sh"
    code.write_text(res.stdout, encoding="utf-8", errors="surrogateescape")
    statements = res.stdout.count(";\n")
    assert statements == 2 * len(VALUES)
    out = tmp_path / "out"
    out.mkdir()
    body = 'eval "$(cat %s)"\n' % h.sq(code)
    for i in range(len(VALUES)):
        body += ('printf "%%s" "$X%d" > %s/X%d; printf "%%s" "$Y%d" > %s/Y%d\n'
                 % (i, h.sq(out), i, i, h.sq(out), i))
    body += 'sh -c \'printf "%s|%s" "${X0-unset}" "${Y0-unset}"\' > ' + h.sq(out / "child")
    res = h.run_sh(consumer[1], body, h.clean_env(tmp_path, {"V0": "x"}))
    assert res.returncode == 0 and res.stderr == ""
    for i, v in enumerate(VALUES):
        want = v.encode("utf-8")
        assert (out / ("X%d" % i)).read_bytes() == want, (i, v)
        assert (out / ("Y%d" % i)).read_bytes() == want, (i, v)
    assert (out / "child").read_text() == "|unset", "X exported, Y a plain shell variable"


@needs_tcsh
@pytest.mark.csh
@pytest.mark.parametrize("emitter", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_csh_round_trip_and_drops(tmp_path, emitter):
    res = _emit(emitter, "csh", VALUES, tmp_path)
    assert res.returncode == 0
    dropped = [i for i, v in enumerate(VALUES) if v in CSH_DROPPED]
    notes = res.stderr.splitlines()
    for i in dropped:
        assert "dropX%d" % i in notes and "dropY%d" % i in notes
        assert any(l.endswith("X%d not set: its value contains a character csh cannot quote "
                              "(' ! \\ ` $ or newline)" % i) for l in notes), i
        assert ("X%d " % i) not in res.stdout and ("Y%d=" % i) not in res.stdout
    assert all("$HOME" not in l for l in notes), "a note must never echo the value"
    kept = [i for i, v in enumerate(VALUES) if v in CSH_OK]
    assert res.stdout.count(";\n") == 2 * len(kept)
    code = tmp_path / "code.csh"
    code.write_text(res.stdout, encoding="utf-8", errors="surrogateescape")
    out = tmp_path / "out"
    out.mkdir()
    lines = ['eval "`cat %s`"' % code]
    for i in kept:
        lines.append("printenv X%d > %s/X%d" % (i, out, i))
        lines.append("printf '%%s' \"$Y%d\" > %s/Y%d" % (i, out, i))
    lines.append("if ($?Y%d) then\n  echo leak\nendif" % kept[1])
    script = tmp_path / "consume.csh"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    res = h.run([h.find_tcsh(), "-f", str(script)], h.clean_env(tmp_path))
    assert res.returncode == 0 and res.stderr == ""
    assert "leak" in res.stdout  # Y is a csh shell variable: defined
    for i in kept:
        want = VALUES[i].encode("utf-8")
        assert (out / ("X%d" % i)).read_bytes() == want + b"\n", (i, VALUES[i])
        assert (out / ("Y%d" % i)).read_bytes() == want, (i, VALUES[i])
    res = h.run([h.find_tcsh(), "-f", "-c", "printenv Y%d || echo not-exported" % kept[1]],
                h.clean_env(tmp_path))
    assert "not-exported" in res.stdout


@pytest.mark.parametrize("consumer", CONSUMERS, ids=[c[0] for c in CONSUMERS])
def test_sh_unset(tmp_path, consumer):
    res = h.run_sh(h.POSIX_SHELLS[0][1], ". %s; df_emit_init sh; df_emit_unset GONE" % h.sq(EMIT),
                   h.clean_env(tmp_path))
    assert (res.returncode, res.stdout, res.stderr) == (0, "unset GONE;\n", "")
    body = ('GONE=shell; export GONE; eval %s; printf "%%s|" "${GONE-unset}"; '
            'sh -c \'printf "%%s" "${GONE-unset}"\'' % h.sq(res.stdout))
    res = h.run_sh(consumer[1], body, h.clean_env(tmp_path))
    assert (res.returncode, res.stdout, res.stderr) == (0, "unset|unset", "")


@needs_tcsh
@pytest.mark.csh
def test_csh_unset_removes_environment_and_shell_variable(tmp_path):
    res = h.run_sh(h.POSIX_SHELLS[0][1], ". %s; df_emit_init csh; df_emit_unset GONE; "
                   "df_emit_unset NEVER_SET" % h.sq(EMIT), h.clean_env(tmp_path))
    assert res.stdout == "unsetenv GONE; unset GONE;\nunsetenv NEVER_SET; unset NEVER_SET;\n"
    code = tmp_path / "code.csh"
    code.write_text(res.stdout)
    script = tmp_path / "t.csh"
    script.write_text('set GONE=shell\neval "`cat %s`"\nif ($?GONE) echo still-set\n'
                      'printenv GONE || echo env-gone\n' % code)
    res = h.run([h.find_tcsh(), "-f", str(script)], h.clean_env(tmp_path, {"GONE": "env"}))
    assert (res.returncode, res.stdout, res.stderr) == (0, "env-gone\n", "")


def test_code_goes_to_the_selected_fd_and_notes_to_stderr(tmp_path):
    """The session helper pattern of DESIGN B.6: exec 3>&1 1>&2, code on fd 3 only."""
    body = ('. %s; exec 3>&1 1>&2; df_emit_init sh 3; df_emit_export A "x y"; echo stray-output; '
            'df_emit_init csh 3; df_emit_export B "q\'q"; df_emit_var C ok' % h.sq(EMIT))
    res = h.run_sh(h.POSIX_SHELLS[0][1], body, h.clean_env(tmp_path))
    assert res.returncode == 0
    assert res.stdout == "export A='x y';\nset C='ok';\n"
    assert res.stderr.splitlines()[0] == "stray-output"
    assert res.stderr.splitlines()[1].endswith("B not set: its value contains a character csh "
                                               "cannot quote (' ! \\ ` $ or newline)")


@pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_names_are_validated_and_init_arguments(tmp_path, shell):
    body = ". %s\n" % h.sq(EMIT)
    for bad in ["X;rm -rf ~", "1X", "", "A-B", "A B", "$(id)"]:
        body += 'df_emit_export %s v || echo "e=$?"; df_emit_var %s v || echo "v=$?"; ' \
                'df_emit_unset %s || echo "u=$?"\n' % (h.sq(bad), h.sq(bad), h.sq(bad))
    body += ('df_emit_init fish || echo "i1=$?"; df_emit_init sh x || echo "i2=$?"; '
             'df_emit_init || echo "i3=$?"; df_emit_export _ok_Name1 v\n')
    res = h.run_sh(shell[1], body, h.clean_env(tmp_path))
    assert res.returncode == 0
    lines = res.stdout.splitlines()
    assert lines[:-4] == ["e=1", "v=1", "u=1"] * 6
    assert lines[-4:] == ["i1=2", "i2=2", "i3=2", "export _ok_Name1='v';"]
    assert res.stderr.count("refusing to emit invalid variable name") == 18


def test_emit_is_builtins_only(tmp_path):
    code = "\n".join(l for l in EMIT.read_text().splitlines() if not l.lstrip().startswith("#"))
    assert "$(" not in code and "`" not in code.replace("'`'", "").replace("\\`", "")
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = dict(h.clean_env(tmp_path), PATH=str(empty_bin))
    res = h.run_sh(h.POSIX_SHELLS[0][1], ". %s; df_emit_export A \"it's\"; df_emit_init csh; "
                   "df_emit_var B b; df_emit_unset C" % h.sq(EMIT), env)
    assert (res.returncode, res.stderr) == (0, "")
    assert res.stdout == "export A='it'\\''s';\nset B='b';\nunsetenv C; unset C;\n"
