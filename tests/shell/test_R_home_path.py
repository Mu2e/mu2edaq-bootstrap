"""Stream R-FIX: the drivers find their release through this host's HOME (review shell-runtime-1,
installer-trust-3; contract 1.4).

Until 1.3 the installer rendered @RT@, the installing host's PHYSICAL release path, into
init/bash.sh, sh.sh, csh.csh and login.csh. On an NFS client that mounts the export at another
path that directory does not exist: bash took SAFE MODE (no-runtime) at every login and tcsh got
nothing at all, silently, while status and verify reported a clean install. The drivers now
carry only the release id and build $HOME/.mu2edaq/releases/<id> at run time; the csh driver
also falls back to the safe-mode PATH with one SAFE MODE line when lib/frag.csh is missing.
"""

import json
import os
import re
import subprocess

import pytest

from helpers import layout

pytestmark = [pytest.mark.shell]

QUIET = {
    "MU2EDAQ_DOTFILES_KRB": "off",
    "MU2EDAQ_DOTFILES_UPDATE_MODE": "off",
    "MU2EDAQ_DOTFILES_INTEGRITY": "off",
    "MU2EDAQ_DOTFILES_BANNER": "never",
    "MU2EDAQ_DOTFILES_NO_NETWORK": "1",
}
SAFE = "SAFE MODE (no-runtime)"


def _moved_home(tmp_path, repo_root):
    """Install under <T>/srv, then reach the same home through <T>/client: an NFS client that
    mounts the export at another path (the server path is gone on the client)."""
    srv = tmp_path / "srv"
    home = layout.make_installed_home(srv, repo_root)
    client = tmp_path / "client"
    os.rename(str(srv), str(client))
    moved = client / "home" / home.name
    assert (moved / ".mu2edaq" / "current" / "init" / "bash.sh").is_file()
    return moved


def test_bash_interactive_on_a_client_path_runs_the_runtime(tmp_path, repo_root):
    home = _moved_home(tmp_path, repo_root)
    r = layout.run_shell("bash", home, 'type mu2e-identity >/dev/null 2>&1 && echo R:HAVE; echo "R:M=$MANPATH"',
                         interactive=True, env=QUIET)
    assert SAFE not in r.err, r
    assert "R:HAVE" in r.out, r
    assert "R:M=%s/.local/share/man" % home in r.out, r


@pytest.mark.parametrize("kind", ["sh", "dash", "posix"])
def test_sh_profile_on_a_client_path_runs_the_runtime(kind, tmp_path, repo_root):
    home = _moved_home(tmp_path, repo_root)
    r = layout.run_shell(kind, home, '. "$HOME/.profile"; echo "R:M=$MANPATH"', env=QUIET)
    assert (r.rc, r.err) == (0, ""), r
    assert "R:M=%s/.local/share/man" % home in r.out, r


@pytest.mark.csh
def test_tcsh_on_a_client_path_runs_the_env_phase(tmp_path, repo_root):
    home = _moved_home(tmp_path, repo_root)
    r = layout.run_shell("tcsh", home, 'echo "R:M=$MANPATH"', env=QUIET)
    assert (r.rc, r.err) == (0, ""), r
    assert "R:M=%s/.local/share/man" % home in r.out, r


@pytest.mark.csh
def test_tcsh_without_lib_frag_takes_the_safe_mode_path(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    rel = home / ".mu2edaq" / "releases" / "test"
    (rel / "lib" / "frag.csh").unlink()
    r = layout.run_shell("tcsh", home, 'echo "R:P=$PATH"', env=QUIET)
    assert (r.rc, r.err) == (0, ""), r
    path = re.search(r"R:P=(.*)", r.out).group(1).split(":")
    assert path[0] == str(home / ".local" / "bin"), path
    assert str(home / "bin") in path and str(home / ".mu2edaq" / "current" / "bin") in path, path


@pytest.mark.csh
@pytest.mark.pty
def test_tcsh_interactive_without_lib_frag_prints_one_safe_mode_line(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    (home / ".mu2edaq" / "releases" / "test" / "lib" / "frag.csh").unlink()
    t = layout.run_pty("tcsh", home, [(None, "echo R:READY-`expr 0 + 1`\n"), ("R:READY-1", "exit\n")],
                       env=QUIET)
    assert t.count(SAFE) == 1, t


def test_status_flags_an_absolute_release_path_this_host_cannot_see(tmp_path, repo_root):
    """A release of contract <= 1.3 names the installing host's path: status must not call it
    clean on a host where that path is missing."""
    home = layout.make_installed_home(tmp_path, repo_root)
    drv = home / ".mu2edaq" / "releases" / "test" / "init" / "bash.sh"
    text = drv.read_text()
    old = re.sub(r"(?m)^_mu2edaq_rt=.*$", "_mu2edaq_rt='%s/gone/.mu2edaq/releases/test'" % tmp_path, text)
    assert old != text
    drv.write_text(old)
    env = layout.shell_env(home, dict(QUIET, PATH=layout.BASE_PATH))
    p = subprocess.run(["/bin/sh", str(home / ".mu2edaq" / "current" / "bin" / "mu2edaq-dotfiles"),
                        "status", "--json", "--no-network"], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    doc = json.loads(p.stdout.decode())
    assert doc["safe_mode"]["active"] is True and doc["safe_mode"]["reason"] == "no-runtime", doc["safe_mode"]
    assert any(i["code"] == "E_INSTALL_FAILED" and "cannot see" in i["detail"] for i in doc["issues"]), doc["issues"]
