"""Stream A2: knob resolution in csh (INTERFACES section 5; A0 hand-off 1.2 and 1.5).

Order: the real environment > ~/.mu2edaq/dotfiles.env > generated/{env,config}.csh >
lib/knobs.csh (built-in). An empty value counts as unset at every level. The knobs are shell
variables, never exported. dotfiles.env reaches csh only through the mu2edaq-dotenv helper (a
fork), so it applies in interactive shells only; a non-interactive csh resolves environment >
generated > built-in (pinned here so the limitation stays visible).
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]

KNOBS = sorted(a2.knob_defaults("/h").keys())
KNOBS_CSH = a2.RUNTIME / "lib" / "knobs.csh"
KNOBS_INT_CSH = a2.RUNTIME / "lib" / "knobs-interactive.csh"
BOTH = "source %s\nsource %s" % (KNOBS_CSH, KNOBS_INT_CSH)


def print_vars(names):
    lines = []
    for n in names:
        lines += ["if ($?%s) then" % n, "  printf '%%s=%%s\\n' %s $%s:q" % (n, n),
                  "else", "  printf '%%s<unset>\\n' %s" % n, "endif"]
    return "\n".join(lines)


def parse(out):
    got = {}
    for line in out.splitlines():
        if line.endswith("<unset>"):
            got[line[:-len("<unset>")]] = None
        else:
            k, _, v = line.partition("=")
            got[k] = v
    return got


def test_builtin_defaults_match_defaults_yaml(tmp_path):
    body = "%s\n%s" % (BOTH, print_vars(KNOBS + ["_mu2edaq_kb_home"]))
    res = a2.tcsh_script(tmp_path, body, env={"HOME": "/h/u"})
    assert res.stderr == b""
    got = parse(res.stdout.decode())
    assert got.pop("_mu2edaq_kb_home") is None, "the helper variable is unset"
    assert got == a2.knob_defaults("/h/u")


def test_builtin_defaults_match_core_sh(tmp_path):
    """The csh table and runtime/lib/core.sh _df_cfg_builtin give the same values."""
    script = ". %s/runtime/lib/core.sh\n_df_cfg_builtin all\n" % a2.REPO
    script += "".join("printf '%%s=%%s\\n' %s \"$%s\"\n" % (k, k) for k in KNOBS)
    res = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True,
                         env={"HOME": "/h/u", "PATH": "/usr/bin:/bin"})
    assert res.stderr == ""
    body = "%s\n%s" % (BOTH, print_vars(KNOBS))
    csh = a2.tcsh_script(tmp_path, body, env={"HOME": "/h/u"})
    assert parse(csh.stdout.decode()) == parse(res.stdout)


def test_env_mode_sets_only_the_env_knobs(tmp_path):
    res = a2.tcsh_script(tmp_path, "source %s\n%s" % (KNOBS_CSH, print_vars(KNOBS)), env={"HOME": "/h/u"})
    got = parse(res.stdout.decode())
    env_knobs = {"MU2EDAQ_DOTFILES_" + k for k in a2.ENV_KNOBS}
    assert {k for k, v in got.items() if v is not None} == env_knobs
    assert got["MU2EDAQ_DOTFILES_TRACE"] == "0" and got["MU2EDAQ_DOTFILES_SKIP"] == ""


def test_builtin_defaults_fill_only_unset_or_empty(tmp_path):
    env = {"HOME": "/h/u", "MU2EDAQ_DOTFILES_KRB": "off", "MU2EDAQ_DOTFILES_BANNER": "",
           "MU2EDAQ_DOTFILES_UPDATE_MODE": "multi\nline"}
    body = ("set MU2EDAQ_DOTFILES_PATH_PREPEND=/preset/bin\nset MU2EDAQ_DOTFILES_SNOOZE_H=\"\"\n"
            "%s\n%s\nset | grep '^MU2EDAQ_DOTFILES_KRB\t' | wc -l"
            % (BOTH, print_vars(["MU2EDAQ_DOTFILES_KRB", "MU2EDAQ_DOTFILES_BANNER",
                                      "MU2EDAQ_DOTFILES_PATH_PREPEND", "MU2EDAQ_DOTFILES_SNOOZE_H",
                                      "MU2EDAQ_DOTFILES_UPDATE_MODE"])))
    res = a2.tcsh_script(tmp_path, body, env=env)
    assert res.stderr == b""
    lines = res.stdout.decode().splitlines()
    got = parse("\n".join(lines[:-1]).replace("multi\nline", "multi|line"))
    assert got["MU2EDAQ_DOTFILES_KRB"] == "off", "a non-empty environment value wins"
    assert got["MU2EDAQ_DOTFILES_BANNER"] == "login", "an empty environment value counts as unset"
    assert got["MU2EDAQ_DOTFILES_PATH_PREPEND"] == "/preset/bin"
    assert got["MU2EDAQ_DOTFILES_SNOOZE_H"] == "24"
    assert lines[-1].strip() == "0", "no shell variable shadows a non-empty environment knob"


@pytest.fixture
def home(tmp_path):
    return a2.a2_home(tmp_path)


def _knob_probe(names):
    """A one-line csh command that appends NAME=value lines to ~/.a2-probe.out (an interactive
    tcsh prints its prompts on stdout, so results travel through a file)."""
    return "; ".join("if ($?%s) printf '%%s=%%s\\n' %s $%s:q >> ~/.a2-probe.out" % (n, n, n)
                     for n in names)


def _probe_result(home):
    path = Path(home) / ".a2-probe.out"
    return dict(line.split("=", 1) for line in path.read_text().splitlines()) if path.exists() else {}


def test_resolution_order_interactive(home, tmp_path):
    """environment > dotfiles.env > generated > built-in, through the real stub and driver."""
    a2.write(home / ".mu2edaq" / "dotfiles.env",
             "MU2EDAQ_DOTFILES_PATH_APPEND=~/from-dotenv\n"
             "MU2EDAQ_DOTFILES_PATH_PREPEND=/dotenv/loses\n"
             "MU2EDAQ_DOTFILES_VAULT_ADDR=https://dotenv.example:8200  # comment\n"
             "MU2EDAQ_DOTFILES_DISABLE=1\n"
             "MU2EDAQ_DOTFILES_BANNER=bad;value\n")
    rt = a2.release(home)
    (rt / "generated" / "config.csh").unlink()  # BANNER then falls back to the built-in
    env = a2.stub_env(tmp_path, MU2EDAQ_DOTFILES_PATH_PREPEND="/from/env/bin")
    probe = _knob_probe(["MU2EDAQ_DOTFILES_PATH_APPEND", "MU2EDAQ_DOTFILES_PATH_PREPEND",
                         "MU2EDAQ_DOTFILES_VAULT_ADDR", "MU2EDAQ_DOTFILES_BANNER",
                         "MU2EDAQ_DOTFILES_KRB_REALM"])
    res = a2.run_interactive("tcsh", home, probe + "; echo PATH=$PATH >> ~/.a2-probe.out", env=env)
    got = _probe_result(home)
    assert "SAFE MODE" not in res, "DISABLE in dotfiles.env is ignored"
    assert got["MU2EDAQ_DOTFILES_PATH_APPEND"] == "%s/from-dotenv" % home
    assert got["MU2EDAQ_DOTFILES_PATH_PREPEND"] == "/from/env/bin"
    assert got["MU2EDAQ_DOTFILES_VAULT_ADDR"] == "https://dotenv.example:8200"
    assert got["MU2EDAQ_DOTFILES_BANNER"] == "login"
    assert got["MU2EDAQ_DOTFILES_KRB_REALM"] == "FNAL.GOV"
    path = got["PATH"].split(":")
    assert path[0] == "/from/env/bin" and "%s/from-dotenv" % home in path
    calls = a2.stub_calls(env, "dotenv")
    assert [(c["mode"], c["file"]) for c in calls] == [("csh", str(home / ".mu2edaq" / "dotfiles.env"))]


def test_dotfiles_env_is_ignored_by_non_interactive_csh(home, tmp_path):
    a2.write(home / ".mu2edaq" / "dotfiles.env", "MU2EDAQ_DOTFILES_PATH_APPEND=/from/dotenv\n")
    env = a2.stub_env(tmp_path)
    res = run_shell("tcsh", home, "echo $PATH", env=env)
    assert "/from/dotenv" not in res.out
    assert a2.stub_calls(env) == [], "a non-interactive csh runs no helper"


def test_no_dotenv_helper_call_without_dotfiles_env(home, tmp_path):
    env = a2.stub_env(tmp_path)
    a2.run_interactive("tcsh", home, "true", env=env)
    assert a2.stub_calls(env, "dotenv") == []
    assert len(a2.stub_calls(env, "session")) == 1, "the shell was interactive"


def test_generated_files_missing_use_builtin_defaults(home, tmp_path):
    rt = a2.release(home)
    for name in ("env.csh", "config.csh"):
        (rt / "generated" / name).unlink()
    env = a2.stub_env(tmp_path)
    _, environ, _ = a2.capture_interactive("tcsh", home, env=env)
    assert environ["PATH"].split(":")[0] == "%s/.local/bin" % home
    assert environ["MANPATH"] == "%s/.local/share/man:%s/man:%s/.mu2edaq/current/man:" % (home, home, home)
    assert environ["VAULT_ADDR"] == a2.knob_defaults(str(home))["MU2EDAQ_DOTFILES_VAULT_ADDR"]
    res = run_shell("tcsh", home, "echo $PATH", env=env)
    assert res.out.split(":")[0] == "%s/.local/bin" % home and res.err == ""


def test_knobs_are_never_exported(home, tmp_path):
    env = a2.stub_env(tmp_path)
    _, environ, _ = a2.capture_interactive("tcsh", home, env=env)
    assert not [k for k in environ if k.startswith("MU2EDAQ_DOTFILES_")]
