"""Stream R-FIX: a Ctrl-C in tcsh while mu2edaq-session runs (review shell-runtime-2).

The sh/bash driver traps SIGINT around the interactive phase, so the code of a helper that has
already done its Kerberos work (it ignores INT and runs to completion) is still evaluated. tcsh
had no equivalent: a SIGINT while 20-session.csh waited on its backquote abandoned the command,
lib/evalcode.csh found no output, and the shell kept the destroyed sshd cache in KRB5CCNAME, no
person and no git identity, while the new private cache was orphaned. 20-session.csh and
70-secrets.csh now ignore interrupts (onintr -) from before the backquote until the code is
evaluated.
"""

import os

import pytest

from helpers import layout

pytestmark = [pytest.mark.shell, pytest.mark.csh, pytest.mark.pty]

SESSION = """#!/bin/sh
# Stand-in for mu2edaq-session: ignores INT like the real one, works for 3 s, then prints code.
trap '' HUP INT QUIT TSTP
echo R-SESSION-STARTED >&2
sleep 3
echo R-SESSION-DONE >>"$R_LOG"
printf "setenv KRB5CCNAME 'FILE:/tmp/krb5cc_new';\\n"
printf "setenv MU2EDAQ_PERSON 'someperson';\\n"
"""

SECRETS = """#!/bin/sh
trap '' HUP INT QUIT TSTP
echo R-SECRETS-STARTED >&2
sleep 3
printf "setenv R_SECRET_LOADED '1';\\n"
printf "setenv MU2EDAQ_SECRETS_LOADED '1';\\n"
"""

QUIET = {
    "MU2EDAQ_DOTFILES_UPDATE_MODE": "off",
    "MU2EDAQ_DOTFILES_INTEGRITY": "off",
    "MU2EDAQ_DOTFILES_BANNER": "never",
}


def _home(tmp_path, repo_root, name, body):
    home = layout.make_installed_home(tmp_path, repo_root)
    helper = home / ".mu2edaq" / "releases" / "test" / "libexec" / name
    helper.write_text(body)
    os.chmod(str(helper), 0o755)
    return home


@pytest.mark.parametrize("login", [False, True], ids=["nonlogin", "login"])
def test_ctrl_c_during_the_session_helper_keeps_its_code(login, tmp_path, repo_root):
    home = _home(tmp_path, repo_root, "mu2edaq-session", SESSION)
    log = tmp_path / "r.log"
    env = dict(QUIET, R_LOG=str(log), KRB5CCNAME="FILE:/tmp/krb5cc_old_sshd")
    probe = "printenv KRB5CCNAME | sed s/^/R:K=/; printenv MU2EDAQ_PERSON | sed s/^/R:P=/; echo R:END-`expr 1 + 1`\n"
    t = layout.run_pty("tcsh", home, [("R-SESSION-STARTED", "\x03"), (None, probe), ("R:END-2", "exit\n")],
                       env=env, timeout=30, login=login)
    text = str(t)
    assert log.read_text().strip() == "R-SESSION-DONE", "the helper ran to its end"
    assert "R:K=FILE:/tmp/krb5cc_new" in text, text[-1200:]
    assert "R:P=someperson" in text, text[-1200:]


def test_ctrl_c_during_the_secrets_helper_keeps_its_code(tmp_path, repo_root):
    home = _home(tmp_path, repo_root, "mu2edaq-secrets", SECRETS)
    (home / ".mu2edaq" / "secrets.env").write_text("X=1\n")
    os.chmod(str(home / ".mu2edaq" / "secrets.env"), 0o600)
    env = dict(QUIET, MU2EDAQ_DOTFILES_KRB="off")
    probe = "printenv R_SECRET_LOADED | sed s/^/R:S=/; echo R:END-`expr 1 + 1`\n"
    t = layout.run_pty("tcsh", home, [("R-SECRETS-STARTED", "\x03"), (None, probe), ("R:END-2", "exit\n")],
                       env=env, timeout=30)
    assert "R:S=1" in str(t), str(t)[-1200:]


def test_interrupts_work_again_at_the_prompt(tmp_path, repo_root):
    """After the startup the shell takes Ctrl-C as usual: a sleep at the prompt is cut short."""
    home = _home(tmp_path, repo_root, "mu2edaq-session", SESSION)
    env = dict(QUIET, R_LOG=str(tmp_path / "r.log"))
    t = layout.run_pty("tcsh", home, [("R-SESSION-STARTED", "echo R:READY-`expr 0 + 1`\n"),
                                      ("R:READY-1", "sh -c 'echo R-SLEEP-$((1+2)); exec sleep 20'\n"),
                                      ("R-SLEEP-3", "\x03"), (r"\^C", "echo R:AFTER-`expr 2 + 3`\n"),
                                      ("R:AFTER-5", "exit\n")],
                       env=env, timeout=30)
    assert t.secs < 15, "the sleep at the prompt was interrupted"


def test_resourcing_cshrc_at_the_prompt_still_works(tmp_path, repo_root):
    """onintr inside a file sourced at the prompt is accepted (no "Can't from terminal"), the
    secrets load again and Ctrl-C works afterwards."""
    home = layout.make_installed_home(tmp_path, repo_root)
    (home / ".mu2edaq" / "secrets.env").write_text("RX=1\n")
    os.chmod(str(home / ".mu2edaq" / "secrets.env"), 0o600)
    env = dict(QUIET, MU2EDAQ_DOTFILES_KRB="off")
    cmd = ("unsetenv MU2EDAQ_SECRETS_LOADED RX; source ~/.cshrc; printenv RX | sed s/^/R:X=/; "
           "echo R:E-`expr 1 + 1`\n")
    t = layout.run_pty("tcsh", home, [(None, "echo R:READY-`expr 0 + 1`\n"), ("R:READY-1", cmd),
                                      ("R:E-2", "sh -c 'echo R-SL-$((1+2)); exec sleep 20'\n"),
                                      ("R-SL-3", "\x03"), (r"\^C", "exit\n")], env=env, timeout=40)
    assert "R:X=1" in str(t) and "onintr" not in str(t), str(t)[-1200:]
    assert t.secs < 15
