"""Stream A6: the managed ~/.gitconfig (home/gitconfig.in; INTERFACES 2, DESIGN D5).

git runs with a fake HOME holding the rendered ~/.gitconfig and an empty ~/.gitconfig.local, an
empty XDG_CONFIG_HOME and no system configuration (unless a test sets GIT_CONFIG_SYSTEM), so the
developer's own git configuration never leaks in. Checked:
- the file parses with git config -f and holds exactly the managed settings, with no identity;
- user.useConfigOnly makes a commit without an identity fail (EMAIL is not consulted);
- the "c" alias refuses without a personal identity or with a shared principal, says to run
  mu2e-identity, and commits with GIT_AUTHOR_* / GIT_COMMITTER_*;
- ~/.gitconfig.local wins, and its safe.directory entries keep the global scope;
- the credential sections reset earlier helpers and hand github.com and gist.github.com to
  ~/.mu2edaq/current/libexec/gh-credential.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A6"))
import a6_helpers as a6  # noqa: E402

GIT = shutil.which("git", path="/usr/bin:/bin:/usr/local/bin")
pytestmark = pytest.mark.skipif(GIT is None, reason="git not installed")

IDENTITY = {"GIT_AUTHOR_NAME": "Test Person", "GIT_AUTHOR_EMAIL": "tperson@example.org",
            "GIT_COMMITTER_NAME": "Test Person", "GIT_COMMITTER_EMAIL": "tperson@example.org"}
REFUSED = 'git c: ABORTED - git author not set up; run "mu2e-identity <you>"\n'
HELPER = "!~/.mu2edaq/current/libexec/gh-credential"
FAKE_GH = """#!/bin/sh
# Fake gh for the tests: records its arguments and the request, answers with a fixed credential.
printf '%s\\n' "$*" >> "$FAKE_GH_LOG"
while IFS= read -r line; do
  printf '%s\\n' "$line" >> "$FAKE_GH_LOG.stdin"
  [ -n "$line" ] || break
done
printf 'username=fake-user\\npassword=fake-token\\n'
"""


def _home(tmp_path, local=""):
    home = tmp_path / "home"
    home.mkdir()
    rel = home / ".mu2edaq" / "releases" / "test"
    (rel / "libexec").mkdir(parents=True)
    shutil.copy2(str(a6.GH_CREDENTIAL), str(rel / "libexec" / "gh-credential"))
    os.symlink("releases/test", str(home / ".mu2edaq" / "current"))
    (home / ".gitconfig").write_bytes(a6.render_in(a6.GITCONFIG_IN, rel, home))
    (home / ".gitconfig.local").write_text(local)
    (tmp_path / "xdg").mkdir()
    return home


def _env(tmp_path, home, extra=None, system=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "LC_ALL": "C", "TERM": "dumb",
           "XDG_CONFIG_HOME": str(tmp_path / "xdg"), "GIT_TERMINAL_PROMPT": "0",
           "GIT_PAGER": "cat", "GIT_EDITOR": "false"}
    if system is None:
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    else:
        env["GIT_CONFIG_SYSTEM"] = str(system)
    env.update(extra or {})
    return env


def _git(args, env, cwd=None, input=None):
    return subprocess.run([GIT] + list(args), env=env, cwd=cwd and str(cwd), capture_output=True,
                          text=True, input=input, timeout=60)


def _repo(tmp_path, env):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert _git(["init", "-q", "-b", "main"], env, repo).returncode == 0
    (repo / "sub").mkdir()
    (repo / "sub" / "file.txt").write_text("x\n")
    (repo / "top.txt").write_text("y\n")
    assert _git(["add", "-A"], env, repo).returncode == 0
    return repo


def _has_commit(repo, env):
    return _git(["rev-parse", "--verify", "-q", "HEAD"], env, repo).returncode == 0


# ---------------------------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------------------------
def test_gitconfig_parses_with_exactly_the_managed_settings(tmp_path):
    env = _env(tmp_path, tmp_path)
    res = _git(["config", "-f", str(a6.GITCONFIG_IN), "--list", "-z"], env)
    assert res.returncode == 0 and res.stderr == "", res.stderr
    # -z: each entry is "key<LF>value<NUL>" (the c alias value spans several lines).
    entries = [e.split("\n", 1) for e in res.stdout.split("\0") if e]
    alias_c = dict(entries).pop("alias.c")
    entries = [e for e in entries if e[0] != "alias.c"]
    assert entries == [
        ["user.useconfigonly", "true"], ["push.default", "simple"], ["core.pager", "less -S"],
        ["alias.co", "checkout"], ["alias.b", "branch"], ["alias.s", "status"], ["alias.f", "fetch"],
        ["credential.https://github.com.helper", ""], ["credential.https://github.com.helper", HELPER],
        ["credential.https://gist.github.com.helper", ""],
        ["credential.https://gist.github.com.helper", HELPER],
        ["include.path", "~/.gitconfig.local"],
    ]
    assert alias_c.startswith("!f() {") and "mu2e-identity <you>" in alias_c
    for key in ("user.name", "user.email", "safe.directory"):
        res = _git(["config", "-f", str(a6.GITCONFIG_IN), "--get-all", key], env)
        assert res.returncode == 1 and res.stdout == "", key


def test_gitconfig_header_and_layout():
    text = a6.GITCONFIG_IN.read_text(encoding="ascii")
    assert text.splitlines()[0] == a6.STUB_HEADER
    assert text.endswith("\n") and "\r" not in text
    sections = [l for l in text.splitlines() if l.startswith("[")]
    assert sections[-1] == "[include]", "the local include must come last so that it wins"
    assert "@HOME@" not in text and "@RT@" not in text  # paths follow $HOME at run time


def test_installed_home_carries_the_managed_gitconfig(installed_home, tmp_path):
    """The harness (stream E) renders home/gitconfig.in to ~/.gitconfig and creates the empty
    ~/.gitconfig.local; git reads both."""
    assert (installed_home / ".gitconfig").read_bytes() == a6.GITCONFIG_IN.read_bytes()
    assert (installed_home / ".gitconfig.local").read_bytes() == b""
    (tmp_path / "xdg").mkdir()
    res = _git(["config", "--global", "--get", "push.default"], _env(tmp_path, installed_home))
    assert res.returncode == 0 and res.stdout == "simple\n", res.stderr


# ---------------------------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------------------------
def test_commit_without_identity_fails(tmp_path):
    home = _home(tmp_path)
    env = _env(tmp_path, home, {"EMAIL": "someone@example.org"})
    repo = _repo(tmp_path, env)
    res = _git(["commit", "-q", "-m", "no identity"], env, repo)
    assert res.returncode != 0
    assert "auto-detection is disabled" in res.stderr, res.stderr
    assert not _has_commit(repo, env)
    # The same commit works once the shell carries an identity (what mu2e-identity exports).
    env.update(IDENTITY)
    res = _git(["commit", "-q", "-m", "with identity"], env, repo)
    assert res.returncode == 0, res.stderr
    assert _has_commit(repo, env)


def test_c_alias_refuses_without_identity(tmp_path):
    home = _home(tmp_path)
    env = _env(tmp_path, home)
    repo = _repo(tmp_path, env)
    for missing in (None, "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        run_env = dict(env)
        if missing:
            run_env.update(IDENTITY)
            del run_env[missing]
        res = _git(["c", "-q", "-m", "refused"], run_env, repo)
        assert res.returncode == 1, (missing, res.returncode, res.stderr)
        assert res.stderr == REFUSED and res.stdout == "", (missing, res.stderr)
    assert not _has_commit(repo, env)


def test_c_alias_refuses_a_shared_principal(tmp_path):
    home = _home(tmp_path)
    env = _env(tmp_path, home, dict(IDENTITY, GIT_AUTHOR_EMAIL="mu2eshift/mu2e-mgr-01.fnal.gov@FNAL.GOV"))
    repo = _repo(tmp_path, env)
    res = _git(["c", "-q", "-m", "refused"], env, repo)
    assert res.returncode == 1
    assert res.stderr == ("git c: ABORTED - author is a shared principal "
                          '(mu2eshift/mu2e-mgr-01.fnal.gov@FNAL.GOV); run "mu2e-identity <you>"\n')
    assert not _has_commit(repo, env)


def test_c_alias_commits_with_the_shell_identity(tmp_path):
    home = _home(tmp_path)
    env = _env(tmp_path, home, IDENTITY)
    repo = _repo(tmp_path, env)
    res = _git(["c", "-q", "-m", "personal commit"], env, repo)
    assert res.returncode == 0, res.stderr
    log = _git(["log", "-1", "--format=%an|%ae|%cn|%ce|%s"], env, repo).stdout
    assert log == "Test Person|tperson@example.org|Test Person|tperson@example.org|personal commit\n"


def test_c_alias_keeps_relative_paths_in_a_subdirectory(tmp_path):
    """git runs aliases at the top of the work tree; the alias returns to GIT_PREFIX first."""
    home = _home(tmp_path)
    env = _env(tmp_path, home, IDENTITY)
    repo = _repo(tmp_path, env)
    assert _git(["c", "-q", "-m", "first", "top.txt"], env, repo).returncode == 0
    res = _git(["c", "-q", "-m", "only the sub file", "file.txt"], env, repo / "sub")
    assert res.returncode == 0, res.stderr
    files = _git(["show", "--name-only", "--format=", "HEAD"], env, repo).stdout.split()
    assert files == ["sub/file.txt"]


# ---------------------------------------------------------------------------------------------
# ~/.gitconfig.local
# ---------------------------------------------------------------------------------------------
def test_local_file_wins_and_safe_directory_keeps_global_scope(tmp_path):
    local = "[core]\n\tpager = cat\n[safe]\n\tdirectory = /data/shared/daq-operations\n"
    home = _home(tmp_path, local)
    env = _env(tmp_path, home)
    res = _git(["config", "--get", "core.pager"], env)
    assert res.stdout == "cat\n", res.stderr
    res = _git(["config", "--show-origin", "--get", "core.pager"], env)
    assert res.stdout.startswith("file:") and ".gitconfig.local" in res.stdout
    res = _git(["config", "--show-scope", "--get-all", "safe.directory"], env)
    assert res.returncode == 0 and res.stdout == "global\t/data/shared/daq-operations\n", res.stdout
    # The documented way to add an entry writes the local file, never the managed one.
    before = (home / ".gitconfig").read_bytes()
    res = _git(["config", "--file", str(home / ".gitconfig.local"), "--add", "safe.directory", "/srv/x"], env)
    assert res.returncode == 0
    assert (home / ".gitconfig").read_bytes() == before
    assert _git(["config", "--get-all", "safe.directory"], env).stdout.splitlines()[-1] == "/srv/x"


def test_pager_is_less_chopping_long_lines(tmp_path):
    home = _home(tmp_path)
    env = _env(tmp_path, home)
    del env["GIT_PAGER"]
    res = _git(["var", "GIT_PAGER"], env)
    assert res.returncode == 0 and res.stdout == "less -S\n", (res.stdout, res.stderr)


# ---------------------------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------------------------
def _fake_gh(tmp_path):
    sysbin = tmp_path / "sysbin"
    sysbin.mkdir()
    gh = sysbin / "gh"
    gh.write_text(FAKE_GH)
    os.chmod(str(gh), 0o755)
    return sysbin, tmp_path / "gh.log"


def _system_config(tmp_path):
    """A system gitconfig whose generic helper leaves a marker and answers for any host."""
    marker = tmp_path / "system-helper-ran"
    system = tmp_path / "gitconfig-system"
    system.write_text('[credential]\n\thelper = "!f() { echo ran >> %s; '
                      'printf \'username=sys-user\\\\npassword=sys-pass\\\\n\'; }; f"\n' % marker)
    return system, marker


@pytest.mark.parametrize("host", ["github.com", "gist.github.com"])
def test_github_credentials_come_from_gh_and_reset_earlier_helpers(tmp_path, host):
    home = _home(tmp_path)
    sysbin, log = _fake_gh(tmp_path)
    system, marker = _system_config(tmp_path)
    env = _env(tmp_path, home, {"PATH": "%s:/usr/bin:/bin" % sysbin, "FAKE_GH_LOG": str(log)},
               system=system)
    res = _git(["credential", "fill"], env, input="protocol=https\nhost=%s\n\n" % host)
    assert res.returncode == 0, res.stderr
    assert "username=fake-user\npassword=fake-token\n" in res.stdout
    assert log.read_text() == "auth git-credential get\n"
    assert "host=%s" % host in (tmp_path / "gh.log.stdin").read_text()
    assert not marker.exists(), "the empty helper must drop the system helper for %s" % host


def test_other_hosts_keep_the_earlier_helpers(tmp_path):
    home = _home(tmp_path)
    sysbin, log = _fake_gh(tmp_path)
    system, marker = _system_config(tmp_path)
    env = _env(tmp_path, home, {"PATH": "%s:/usr/bin:/bin" % sysbin, "FAKE_GH_LOG": str(log)},
               system=system)
    res = _git(["credential", "fill"], env, input="protocol=https\nhost=gitlab.example.org\n\n")
    assert res.returncode == 0, res.stderr
    assert "username=sys-user" in res.stdout and marker.exists()
    assert not log.exists(), "gh must not be asked for other hosts"


def test_without_gh_git_falls_through_silently(tmp_path):
    """No gh anywhere: the helper answers nothing, and git goes on to its prompt (disabled here),
    without any error from the helper itself."""
    home = _home(tmp_path)
    env = _env(tmp_path, home, {"PATH": str(tmp_path / "xdg") + ":/usr/bin:/bin"})
    if any(os.access(os.path.join(d, "gh"), os.X_OK) for d in ("/usr/bin", "/bin")):
        pytest.skip("a system gh is installed in /usr/bin or /bin")
    res = _git(["credential", "fill"], env, input="protocol=https\nhost=github.com\n\n")
    assert res.returncode != 0
    assert "terminal prompts disabled" in res.stderr, res.stderr
    assert "gh-credential" not in res.stderr and "not found" not in res.stderr, res.stderr
