"""Stream R-FIX: a caller's set -x / set -v never prints secret values or tokens (review
shell-runtime-4).

_mu2edaq_after keeps -x when the caller had it, so 20-session.sh and 70-secrets.sh ran
`_mu2edaq_code=$(helper --sh) && eval "$_mu2edaq_code"` traced: `bash -lx` wrote every
secrets.env value and the session's VAULT_TOKEN/BAO_TOKEN to stderr (a debug log attached to a
ticket). The fragments, and the identity functions, now switch -x and -v off around the helper
call and the eval and restore them afterwards.
"""

import os

import pytest

from helpers import layout

pytestmark = [pytest.mark.shell]

SECRET = "hunter2-not-real"
TOKEN = "hvs.FAKE-not-a-real-token-0123456789"

SESSION = """#!/bin/sh
printf "export VAULT_TOKEN='%s';\\nexport BAO_TOKEN='%s';\\n"
""" % (TOKEN, TOKEN)

IDENTITY = """#!/bin/sh
printf "export VAULT_TOKEN='%s';\\n"
""" % TOKEN

QUIET = {
    "MU2EDAQ_DOTFILES_UPDATE_MODE": "off",
    "MU2EDAQ_DOTFILES_INTEGRITY": "off",
    "MU2EDAQ_DOTFILES_BANNER": "never",
}


def _home(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    libexec = home / ".mu2edaq" / "releases" / "test" / "libexec"
    for name, body in (("mu2edaq-session", SESSION), ("mu2edaq-identity", IDENTITY)):
        (libexec / name).write_text(body)
        os.chmod(str(libexec / name), 0o755)
    (home / ".mu2edaq" / "secrets.env").write_text("MYSECRET=%s\n" % SECRET)
    os.chmod(str(home / ".mu2edaq" / "secrets.env"), 0o600)
    return home


@pytest.mark.parametrize("opt", ["-x", "-v", "-xv"])
@pytest.mark.parametrize("kind", ["bash", "dash"])
def test_traced_login_prints_no_secret_and_keeps_the_option(kind, opt, tmp_path, repo_root):
    home = _home(tmp_path, repo_root)
    env = dict(QUIET)
    if kind == "dash":
        env["ENV"] = str(home / ".mu2edaq" / "current" / "init" / "shrc.sh")
    probe = 'echo "R:S=${MYSECRET:+set} T=${VAULT_TOKEN:+set} O=$-"'
    exe = layout.require_shell(kind)
    # run_shell has no slot for extra shell options: exec the shell from sh -c with them.
    cmd = "exec %s %s %s -c '%s'" % (exe, "+m -i" if kind == "dash" else "-i", opt, probe)
    r = layout.run_shell("sh", home, cmd, env=env)
    assert "R:S=set T=set" in r.out, r
    assert SECRET not in r.err and TOKEN not in r.err, r.err
    flags = r.out.split("O=")[1].split()[0]
    for ch in opt[1:]:
        assert ch in flags, (opt, flags)


def test_traced_identity_function_prints_no_token(tmp_path, repo_root):
    home = _home(tmp_path, repo_root)
    cmd = 'set -x; mu2e-vault-login; set +x; echo "R:T=${VAULT_TOKEN:+set}"'
    r = layout.run_shell("bash", home, cmd, interactive=True, env=QUIET)
    assert "R:T=set" in r.out, r
    assert TOKEN not in r.err, r.err
