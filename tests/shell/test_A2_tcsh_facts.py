"""Stream A2: the tcsh behaviour the csh runtime relies on (DESIGN B.12, "verified idioms").

Each test pins one fact, measured on tcsh 6.21 (macOS), 6.22 (EL9) and 6.24 (EL10). If a tcsh
release changes one of them, the matching test fails here first, with a name that says which
assumption broke. Scripts run with ``tcsh -f`` (no rc file) in a clean environment.

Two facts correct DESIGN B.11/B.12 (reported in docs/rollout/handoff/A2.md):
- an error in a sourced file is not contained: it unwinds every enclosing ``source`` up to the
  top level, and during startup it skips the rest of ~/.cshrc *and* ~/.login;
- ``exit`` inside a sourced file only ends that file (tcsh's ``exit`` jumps to the end of the
  current input), so it cannot end a login shell from a fragment.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]


def script(tmp_path, body, env=None, stdin=b""):
    res = a2.tcsh_script(tmp_path, body, env=env, stdin=stdin)
    return res.returncode, res.stdout.decode(), res.stderr.decode()


def test_error_in_nested_source_unwinds_every_level(tmp_path):
    a2.write(tmp_path / "a.csh", "echo A-start\nsource b.csh\necho A-after-B\n")
    a2.write(tmp_path / "b.csh", "echo B-start\necho $no_such_var_a2\necho B-after\n")
    rc, out, err = script(tmp_path, "source a.csh\necho main-after-A")
    assert out == "A-start\nB-start\nmain-after-A\n", "the error aborted b.csh AND a.csh"
    assert "no_such_var_a2: Undefined variable." in err


def test_error_in_cshrc_skips_login_but_the_command_runs(tmp_path):
    home = a2.empty_home(tmp_path)
    a2.write(home / ".cshrc", "source ~/sub.csh\necho cshrc-after-sub >> /dev/stderr\n")
    a2.write(home / "sub.csh", "echo $no_such_var_a2\n")
    a2.write(home / ".login", "echo login-ran >> /dev/stderr\n")
    res = run_shell("tcsh", home, "echo cmd-ran", login=True)
    assert "cmd-ran" in res.out
    assert "cshrc-after-sub" not in res.err and "login-ran" not in res.err


def test_redirected_source_silences_errors_and_output(tmp_path):
    home = a2.empty_home(tmp_path)
    a2.write(home / ".cshrc", "source ~/sub.csh < /dev/null >& /dev/null\n")
    a2.write(home / "sub.csh", "echo noise\necho noise >> /dev/stderr\necho $no_such_var_a2\n")
    res = run_shell("tcsh", home, "cat", stdin=b"PAYLOAD\n")
    assert (res.rc, res.out, res.err) == (0, "PAYLOAD\n", "")


def test_exit_in_a_sourced_file_ends_only_that_file(tmp_path):
    a2.write(tmp_path / "z.csh", "echo in-z\nexit 3\necho after-exit\n")
    rc, out, _ = script(tmp_path, "source z.csh\necho still-alive")
    assert out == "in-z\nstill-alive\n"


def test_stdin_redirect_on_source_protects_dollar_lt(tmp_path):
    a2.write(tmp_path / "r.csh", "set got = $<\n")
    body = 'source r.csh < /dev/null >& /dev/null\necho "got=[$got]"\ncat'
    rc, out, _ = script(tmp_path, body, stdin=b"L1\nL2\n")
    assert out == "got=[]\nL1\nL2\n"
    rc, out, _ = script(tmp_path, "source r.csh\ncat", stdin=b"L1\nL2\n")
    assert out == "L2\n", "without the redirect $< eats a line of the caller's input"


def test_one_line_if_expands_its_whole_line_first(tmp_path):
    rc, out, err = script(tmp_path, 'if ($?no_such_var_a2) echo "$no_such_var_a2"\necho next')
    assert "Undefined variable" in err and "next" not in out
    rc, out, err = script(tmp_path, 'if ($?no_such_var_a2) then\n  echo "$no_such_var_a2"\nendif\necho next')
    assert (out, err) == ("next\n", "")


def test_quoted_value_with_newline_aborts_but_q_modifier_is_safe(tmp_path):
    env = {"NLV": "a\nb"}
    rc, out, err = script(tmp_path, 'if ("$NLV" == "0") echo zero\necho next', env=env)
    assert "Unmatched" in err and "next" not in out
    body = ("switch ($NLV:q)\n  case 0:\n    echo zero\n    breaksw\n  default:\n    echo other\nendsw\n"
            "setenv COPY $NLV:q\nif ($COPY:q == $NLV:q) echo same\necho len=$%NLV")
    rc, out, err = script(tmp_path, body, env=env)
    assert (out, err) == ("other\nsame\nlen=3\n", "")


def test_host_is_set_from_gethostname_at_startup(tmp_path):
    rc, out, _ = script(tmp_path, 'echo "$HOST:ar"', env={"HOST": "fake-a2.example.org"})
    assert out.strip() == a2.short_host()


def test_home_is_undefined_without_HOME(tmp_path):
    rc, out, _ = script(tmp_path, "echo $?home $?HOME", env={})
    assert out == "0 0\n"


def test_noclobber_breaks_gt_but_not_append_to_dev_stderr(tmp_path):
    rc, out, err = script(tmp_path, "set noclobber\necho one >> /dev/stderr\necho next\necho two > /dev/stderr\necho after")
    assert "one" in err and "next" in out
    assert "after" not in out, "'>' to /dev/stderr fails under noclobber"


def test_history_substitution_applies_to_sourced_files_in_interactive_shells(tmp_path):
    home = a2.empty_home(tmp_path)
    a2.write(home / "h.csh", 'if ("abc" !~ x*) echo ok-bang-tilde\nif (! $?nothing) echo ok-bang-space\n'
                             'echo "text!word"\necho after\n')
    res = run_shell("tcsh", home, "source ~/h.csh", interactive=True)
    assert "ok-bang-tilde" in res.out and "ok-bang-space" in res.out
    assert "Event not found" in res.out + res.err and "after" not in res.out


def test_split_idioms(tmp_path):
    body = ("set _ng=$?noglob\nset noglob\nset l=(${X:as/:/ /})\nif ($_ng == 0) unset noglob\n"
            'echo "$#l $?noglob"\nforeach w ($l:q)\n  echo "<$w>"\nend\n'
            "set s=\"50-aliases  60-prompt\"\nset k=($s:x)\necho $#k\n"
            "set _a2_x=1\nunset _a2_*\necho $?_a2_x")
    rc, out, err = script(tmp_path, body, env={"X": "/a:/b*::/c"})
    assert err == ""
    assert out == "3 0\n</a>\n</b*>\n</c>\n2\n0\n"


def test_partially_quoted_glob_and_nonomatch(tmp_path):
    d = tmp_path / "r t" / "csh.d"
    for name in ("12-b.csh", "10-a.csh", "20-c.csh"):
        a2.write(d / name, "")
    body = ('set r="$cwd/r t"\nset l=("$r"/csh.d/[01][0-9]-*.csh)\necho $#l $l[1]:t $l[2]:t\n'
            'set nonomatch\nset m=("$r"/csh.d/[2-8][0-9]-*.none)\necho $#m $m[1]:t')
    rc, out, err = script(tmp_path, body)
    assert (out, err) == ("2 10-a.csh 12-b.csh\n1 [2-8][0-9]-*.none\n", "")


def test_eval_of_backquoted_helper_with_spaces_in_paths(tmp_path):
    helper = a2.write(tmp_path / "sp ace" / "helper", "#!/bin/sh\nprintf \"setenv A 'one  two';\\n\"\n"
                                                      "printf \"set b='%s';\\n\" \"$1\"\n", mode=0o755)
    body = ('set h="%s"\neval "`\'$h\' \'$cwd/x y\'`"\necho "[$A] [$b]"' % helper)
    rc, out, err = script(tmp_path, body)
    assert err == ""
    assert out.startswith("[one  two] [") and out.endswith("/x y]\n"), out


def test_explicit_digit_sets_select_the_fragments(tmp_path):
    """tcsh 6.21 (macOS) matches the bracket range [2-8] against "1" (6.22 and 6.24 do not), so
    the drivers spell their sets out; those select exactly the ENV and INTERACTIVE names on
    every version."""
    for name in ("10-a.csh", "12-b.csh", "1x-c.csh", "20-d.csh", "85-e.csh", "90-f.csh"):
        a2.write(tmp_path / "d" / name, "")
    body = ("set e=(d/[01][0123456789]-*.csh)\nset i=(d/[2345678][0123456789]-*.csh)\n"
            "echo $e:gt\necho $i:gt")
    rc, out, err = script(tmp_path, body)
    assert (out, err) == ("10-a.csh 12-b.csh\n20-d.csh 85-e.csh\n", "")


def test_short_host_idiom(tmp_path):
    """"$HOST:ar" strips every domain on all versions; tcsh 6.21 applies :r only once in
    $HOST:ar:q, so the csh files never chain :q after :ar."""
    body = 'setenv HOST mu2e-dcs-01.fnal.gov\nset h="$HOST:ar"\necho $h\nsetenv HOST nodots\nset h="$HOST:ar"\necho $h'
    rc, out, err = script(tmp_path, body)
    assert (out, err) == ("mu2e-dcs-01\nnodots\n", "")
