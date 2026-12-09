"""Stream A1: logout (INTERFACES section 3, DESIGN B.2, D18).

~/.bash_logout only runs init/bash_logout.sh, which only sources ~/.mu2edaq/local/logout.sh. Nothing
ever destroys a Kerberos cache at logout: a group ticket in a private cache must outlive the ssh
session for tmux and nohup children. Non-interactive login shells that exit run it silently.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell


@pytest.fixture
def home(tmp_path):
    return a1.install(tmp_path)


def _cache(tmp_path):
    """A fake delegated FILE cache under SHIM_KRB5_ROOT (never the real /tmp)."""
    root = tmp_path / "krb5root"
    cache = root / "tmp" / "krb5cc_51234_Ab12Cd"
    a1.write(cache, "fake-krb5-ccache 1\nprincipal someone@FNAL.GOV\nissued 1\nexpires 9999999999\n", 0o600)
    return root, cache


def test_interactive_logout_runs_local_logout_and_destroys_nothing(home, tmp_path, shim_env, shim_calls):
    a1.local(home, "logout.sh", "echo A1-LOGOUT-RAN\n")
    root, cache = _cache(tmp_path)
    env = dict(shim_env, SHIM_KRB5_ROOT=str(root), SHIM_ID_UID="51234",
               KRB5CCNAME="FILE:/tmp/krb5cc_51234_Ab12Cd")
    r = run_shell("bash", home, "exit 0", interactive=True, login=True, env=env)
    assert "A1-LOGOUT-RAN" in r.out and r.rc == 0, r
    assert shim_calls("kdestroy") == [] and cache.exists(), "logout never destroys a cache"


def test_noninteractive_login_exit_is_silent(home, tmp_path):
    marker = tmp_path / "ran"
    a1.local(home, "logout.sh", "echo noise; echo noise >&2; echo ran > %s\n" % a1.sq(marker))
    r = run_shell("bash", home, "exit 0", login=True)
    assert (r.rc, r.out, r.err) == (0, "", "")
    assert marker.read_text() == "ran\n", "it ran, silently"


def test_logout_without_local_file_or_runtime(home, tmp_path):
    r = run_shell("bash", home, "exit 0", interactive=True, login=True)
    assert r.rc == 0 and "mu2edaq" not in r.out + r.err
    a1.break_install(home, "dangling-current")
    a1.local(home, "logout.sh", "echo A1-LOGOUT-RAN\n")
    r = run_shell("bash", home, "exit 0", login=True)
    assert (r.rc, r.out, r.err) == (0, "", ""), "no runtime: nothing at logout"


def test_logout_file_errors_do_not_matter(home, tmp_path):
    a1.local(home, "logout.sh", "if then fi (\nexit 4\n")
    r = run_shell("bash", home, "exit 0", login=True)
    assert (r.rc, r.out, r.err) == (0, "", ""), r


def test_bash_logout_script_only_sources_local_logout():
    text = (a1.RUNTIME / "init" / "bash_logout.sh").read_text()
    code = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    assert any("local/logout.sh" in l for l in code)
    assert not any(w in l for l in code for w in ("kdestroy", "klist", "kinit", "rm "))
    # Contract 1.4: the one helper call destroys a bound person TGT of mu2e-identity --krb.
    helpers = [l for l in code if "mu2edaq-" in l and "-x " not in l]
    assert helpers == ['  "$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh identity --logout "$$" >/dev/null 2>&1 || :'], helpers
