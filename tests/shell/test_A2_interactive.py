"""Stream A2: interactive csh on a pseudo-terminal (INTERFACES sections 3, 4, 7 and 10;
DESIGN B.2, B.5, B.7 and B.14 item 5).

An interactive tcsh (a terminal on stdin) runs the ENV phase, then the INTERACTIVE phase
(20-session once per process, aliases, prompt, secrets, host and account files, local files),
then the TAIL once: from init/csh.csh in a non-login shell (--login=0), from init/login.csh in a
login shell (--login=1). The helpers are the contract stubs of tests/fixtures/A2/libexec.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402
from helpers.layout import run_pty, run_shell  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh, pytest.mark.pty]

PROMPT_RE = r"\[mu2etest@%s: ~\]: " % re.escape(a2.short_host())


@pytest.fixture
def home(tmp_path):
    return a2.a2_home(tmp_path)


@pytest.fixture
def env(tmp_path):
    return a2.stub_env(tmp_path)


def _expected_delta(home, benv, tty, env):
    rt_cc = "FILE:%s/krb5cc_stub_mu2e_0123456789abcdef" % env["A2_STUB_DIR"]
    vault = a2.knob_defaults(str(home))["MU2EDAQ_DOTFILES_VAULT_ADDR"]
    return {
        "PATH": a2.expected_path(str(home), benv["PATH"]),
        "MANPATH": a2.expected_manpath(str(home), benv.get("MANPATH")),
        "PAGER": "less",
        "VAULT_ADDR": vault,
        "BAO_ADDR": vault,
        "SSH_SELECTOR_CONFIG": str(home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml"),
        "KRB5CCNAME": rt_cc,
        "MU2EDAQ_KRB_CC": rt_cc,
        "MU2EDAQ_KRB_TTY": tty,
    }


@pytest.mark.parametrize("login", [False, True], ids=["non-login", "login"])
def test_interactive_environment_matches_the_contract(login, home, env, tmp_path):
    a2.write(home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml", "hosts: {}\n")
    a2.write(home / "config" / "mu2e_daq.yaml", "hosts: {}\n")  # the first existing one wins
    _, benv, balias = a2.capture_interactive("tcsh", a2.empty_home(tmp_path), env=env, login=login)
    t, environ, aliases = a2.capture_interactive("tcsh", home, env=env, login=login)
    session = a2.stub_calls(env, "session")
    assert [(c["mode"], c["login"]) for c in session] == [("csh", "1" if login else "0")]
    tty = session[0]["tty"]
    assert tty.startswith("/dev/"), "the session helper sees the terminal on stdin"

    changed = a2.delta(environ, benv)
    jobs = changed.pop("CETPKG_J")
    assert re.match(r"^[1-9][0-9]*$", jobs)
    assert changed == _expected_delta(home, benv, tty, env)

    expected = {n for names in a2.EXPECTED_ALIASES.values() for n in names}
    assert expected <= set(aliases)
    assert set(aliases) - set(balias) <= expected, "no alias beyond the contract table"
    assert aliases["less"] == "less -S" and aliases["ll"] == "ls -l --color=auto"

    tail = a2.stub_calls(env, "tail")
    assert [(c["shell"], c["login"], c["stdin"], c["stdout"]) for c in tail] == \
        [("csh", "1" if login else "0", "tty", "tty")]
    assert a2.stub_calls(env, "dotenv") == [] and a2.stub_calls(env, "secrets") == []
    assert re.search(PROMPT_RE, t), "the 60-prompt prompt"


def test_prompt_colours(home, env):
    t = a2.run_interactive("tcsh", home, "true", env=env)
    assert "\x1b[34mmu2etest@%s\x1b[0m: \x1b[32m~\x1b[0m]: " % a2.short_host() in t.raw


def test_tail_runs_last_and_once(home, env, tmp_path):
    a2.write(home / ".mu2edaq" / "local" / "interactive.csh", "echo LOCAL-INTERACTIVE-RAN\n")
    t = a2.run_interactive("tcsh", home, "true", env=dict(env, A2_STUB_TAIL_ECHO="1"), login=True)
    assert t.count("TAIL-STUB") == 1
    assert t.index("LOCAL-INTERACTIVE-RAN") < t.index("TAIL-STUB shell=csh login=1")


def test_session_and_tail_once_per_process(home, env):
    """Re-sourcing ~/.cshrc runs neither again; a nested interactive shell (a new process) runs
    both again (once per process, as in bash)."""
    script = [(None, "source ~/.cshrc; source ~/.cshrc; echo A2-ONE-`expr 0 + 1`; tcsh; "
                     "echo A2-DONE-`expr 2 + 1`\n"),
              (r"A2-ONE-1", "echo A2-TWO-`expr 1 + 1`\n"),
              (r"A2-TWO-2", "exit\n"),
              (r"A2-DONE-3", "exit\n")]
    run_pty("tcsh", home, script, env=env)
    assert len(a2.stub_calls(env, "session")) == 2
    assert [c["login"] for c in a2.stub_calls(env, "tail")] == ["0", "0"]


def test_secrets_env_loads_secrets_once(home, env):
    a2.write(home / ".mu2edaq" / "secrets.env", "A=1\n", mode=0o600)
    _, environ, _ = a2.capture_interactive("tcsh", home, env=env)
    assert environ["MU2EDAQ_SECRETS_LOADED"] == "1" and environ["A2_STUB_SECRET"] == "from-stub"
    assert [c["mode"] for c in a2.stub_calls(env, "secrets")] == ["csh"]
    # A child inherits MU2EDAQ_SECRETS_LOADED and does not load them again.
    a2.run_interactive("tcsh", home, "tcsh -c true; tcsh -i < /dev/null >& /dev/null", env=env)
    assert len(a2.stub_calls(env, "secrets")) == 2  # the second top-level shell only


def test_vault_secrets_on_calls_the_secrets_helper(home, env):
    _, environ, _ = a2.capture_interactive("tcsh", home, env=dict(env, MU2EDAQ_DOTFILES_VAULT_SECRETS="on"))
    assert len(a2.stub_calls(env, "secrets")) == 1 and environ["MU2EDAQ_SECRETS_LOADED"] == "1"


def test_identity_aliases_call_the_helper_through_current(home, env):
    cmd = "mu2e-identity alice --krb; mu2e-krb --list; mu2e-vault-login; mu2e-whoami"
    t, environ, _ = a2.capture_interactive("tcsh", home, env=env, extra_cmd=cmd)
    calls = [(c["mode"], c["args"]) for c in a2.stub_calls(env, "identity")]
    assert calls == [("csh", "identity alice --krb"), ("csh", "krb --list"), ("csh", "vault-login"),
                     ("csh", "whoami")]
    assert environ["MU2EDAQ_PERSON"] == "alice" and environ["MU2EDAQ_PERSON_SRC"] == "mu2e-identity"
    assert "whoami-stub" in t
    aliases = (a2.release(home) / "csh.d" / "30-identity.csh").read_text()
    assert aliases.count("~/.mu2edaq/current/libexec/mu2edaq-identity --csh") == 4


def test_ejc(home, env):
    t, environ, aliases = a2.capture_interactive("tcsh", home, env=env, extra_cmd="ejc")
    assert (environ["EDITOR"], environ["VISUAL"], environ["ISEJC"], environ["GIT_PAGER"]) == \
        ("vim", "vim", "TRUE", "less -RS")
    assert "visual" not in environ
    assert "less" not in aliases, "ejc removes the less alias"
    assert aliases["vim"] == "vim -u ~mu2etrk/.ejc/vimrc"
    assert [c["args"] for c in a2.stub_calls(env, "identity")] == ["identity edcallaghan"]
    assert environ["MU2EDAQ_PERSON"] == "edcallaghan"


def test_setup_online_is_bash_only(home, env):
    script = [(None, "setup_online; ( setup-online ) >& ~/.a2-so.out; echo A2-DONE-`expr 1 + 1`\n"),
              (r"A2-DONE-2", "exit\n")]
    t = run_pty("tcsh", home, script, env=env)
    assert "setup_online: bash only" in t
    assert "bash only" in (home / ".a2-so.out").read_text()


def test_trace_lists_every_fragment(home, env):
    a2.write(home / ".mu2edaq" / "local" / "env.csh", "\n")
    a2.write(home / ".mu2edaq" / "local" / "interactive.csh", "\n")
    t = a2.run_interactive("tcsh", home, "true", env=dict(env, MU2EDAQ_DOTFILES_TRACE="1"))
    traced = re.findall(r"mu2edaq-dotfiles: trace (\S+)", t)
    names = [n for n, _ in a2.FRAGMENTS]
    assert traced == names[:3] + ["env"] + names[3:] + ["interactive"]


def test_skip(home, env, tmp_path):
    _, _, balias = a2.capture_interactive("tcsh", a2.empty_home(tmp_path), env=env)
    t, environ, aliases = a2.capture_interactive(
        "tcsh", home, env=dict(env, MU2EDAQ_DOTFILES_SKIP="50-aliases 60-prompt  12-manpath"))
    assert not set(a2.EXPECTED_ALIASES["50-aliases"]) & (set(aliases) - set(balias))
    assert set(a2.EXPECTED_ALIASES["30-identity"]) <= set(aliases)
    assert not re.search(PROMPT_RE, t)
    assert "MANPATH" not in environ
    assert environ["PAGER"] == "less"


def test_local_files(home, env):
    local = home / ".mu2edaq" / "local"
    a2.write(local / "env.csh", "setenv A2_LOCAL_ENV yes\n")
    a2.write(local / "interactive.csh", "setenv A2_LOCAL_INT yes\nalias a2-local-int echo\n")
    a2.write(local / "functions.d" / "mine.csh", "alias a2-mine 'source ~/a2-mine-body.csh'\n")
    _, environ, aliases = a2.capture_interactive("tcsh", home, env=env)
    assert environ["A2_LOCAL_ENV"] == environ["A2_LOCAL_INT"] == "yes"
    assert "a2-local-int" in aliases and "a2-mine" in aliases
    res = run_shell("tcsh", home, "printenv A2_LOCAL_ENV; printenv A2_LOCAL_INT", env=env)
    assert res.out == "yes\n", "a non-interactive shell runs local/env.csh only"


def test_account_and_host_files(home, env):
    rt = a2.release(home)
    a2.write(rt / "account.d" / "mu2etest.csh", "alias a2-account echo\n")
    a2.write(rt / "host.d" / ("%s.csh" % a2.short_host()), "alias a2-host echo\n")
    _, _, aliases = a2.capture_interactive("tcsh", home, env=env)
    assert "a2-account" in aliases and "a2-host" in aliases
    assert not set(a2.CRV_ALIASES) & set(aliases), "the CRV aliases exist on mu2e-dcs-01 only"


def test_tcsh_i_without_a_terminal_is_not_interactive(home, env):
    """tcsh -i over pipes (and tcsh reading commands from a pipe) sets prompt, but without a
    terminal on stdin the runtime takes the silent ENV-only path."""
    res = run_shell("tcsh", home, "alias; printenv CETPKG_J", interactive=True, env=env)
    assert a2.stub_calls(env) == []
    assert "mu2e-identity" not in res.out and "SAFE MODE" not in res.err


def test_error_in_local_interactive_file(home, env):
    """tcsh semantics: the error unwinds the rest of the startup, so the TAIL does not run; the
    shell is usable and _mu2edaq_frag names the file that failed."""
    bad = a2.write(home / ".mu2edaq" / "local" / "interactive.csh", "echo $no_such_var_a2\n")
    t = a2.run_interactive("tcsh", home, 'echo "FRAG=$_mu2edaq_frag RC=$?_mu2edaq_rc"', env=env, login=True)
    assert "no_such_var_a2: Undefined variable." in t
    assert "FRAG=%s RC=1" % bad in t, "the re-entry guard stays set after an aborted startup"
    assert a2.stub_calls(env, "tail") == []
    assert len(a2.stub_calls(env, "session")) == 1, "everything before the file ran"


def test_broken_session_output_leaves_the_environment_unchanged(home, env, tmp_path):
    """DESIGN B.11: when mu2edaq-session fails, the environment stays as it was; the rest of the
    startup still runs (lib/evalcode.csh refuses output that is not csh statements)."""
    bad = a2.write(tmp_path / "bad-session.out", "setenv KRB5CCNAME 'FILE:/tmp/krb5cc_trunc\n")
    t, environ, aliases = a2.capture_interactive("tcsh", home, env=dict(env, A2_STUB_SESSION_OUT=str(bad)))
    assert "mu2edaq-session printed something that is not csh code; ignored" in t
    assert "KRB5CCNAME" not in environ
    assert "ejc" in aliases and len(a2.stub_calls(env, "tail")) == 1


@pytest.mark.parametrize("login", [False, True], ids=["non-login", "login"])
def test_logout_sources_local_logout_and_never_kdestroy(login, home, env, tmp_path, shim_env, shim_calls):
    marker = tmp_path / "logout-ran"
    a2.write(home / ".mu2edaq" / "local" / "logout.csh", "echo ran >> %s\n" % marker)
    a2.run_interactive("tcsh", home, "true", env=dict(env, **shim_env), login=login)
    assert marker.exists() == login, ".logout is read by login shells only"
    assert shim_calls("kdestroy") == []
