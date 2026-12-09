"""Stream X, deliverable 1: the REAL installer, runtime and helpers of this tree, end to end.

Every account here is a real dev install made by ``runtime/bin/mu2edaq-dotfiles install --source <repo> --home
<tmp> --allow-unsigned-dev --yes --no-packages`` (A4 hand-off 2.1), with the recording shims for kinit, klist,
kdestroy, curl, gpg and bao (tests/fixtures/X/x_helpers.py explains how the shims stay first on PATH also in macOS
login shells). Nothing is a contract stub: the stubs, drivers and fragments of A1/A2, the session, identity and
secrets helpers of A3, the trust/tail/integrity helpers of A5 and the ssh/git files of A6 all run as installed.

Covered (DESIGN B.14 and the integration list of the X task): zero output and no stdin consumption in every
non-interactive mode; PATH, MANPATH, aliases, functions and the prompt in interactive login and non-login
shells; mu2edaq-session behind the bash and tcsh drivers (delegated person ticket: capture, kdestroy, group
kinit into a private cache; D22 shared-cache purge; D23 tty binding); mu2e-identity/--clear/mu2e-whoami; a git
commit under the managed .gitconfig (user.useConfigOnly, the "git c" alias); secrets.env in bash and tcsh;
adoption of a legacy home (a secret export and the controlroom block); the tail banner and integrity (full list,
then one line); bash/tcsh parity; ssh -G of every config/ssh-expectations.yaml row through the installed
~/.ssh/config; status --json and INSTALLED.json against D's schemas; kill switches and safe mode; doctor and
verify.
"""

import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "X"))
import x_helpers as x  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

sys.path.insert(0, str(x.TESTS / "fixtures" / "A6"))
import a6_helpers as a6  # noqa: E402

pytestmark = [pytest.mark.shell]

JS = x.load_validator()
STATUS_SCHEMA = JS.load(x.SCHEMA_DIR / "status-v1.json")
INSTALLED_SCHEMA = JS.load(x.SCHEMA_DIR / "installed-v1.json")
LEGACY_PS1 = r"[\[\e[34m\]\u@\h\[\e[0m\]: \[\e[32m\]\W\[\e[0m\]]: "
ALIASES = ("ll", "l", "rgrep", "ccgrep", "hgrep", "srcgrep", "less", "setup_online", "setup-online", "daq-status",
           "start-daq", "stop-daq", "restart_ots", "sshx", "nodes")
IDENTITY_COMMANDS = ("mu2e-identity", "mu2e-krb", "mu2e-vault-login", "mu2e-whoami")
PAYLOAD = b"PAYLOAD-0123456789\nsecond line\n"
SAFE_LINE = "mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor"
#: Made-up secret value (never a real key): it must never appear in any output.
SECRET_VALUE = "sk-xtest-4f2a9c7e1b8d6053aa19c0ffee"


def _tcsh_available():
    return shutil.which("tcsh", path=layout.BASE_PATH) is not None


needs_tcsh = pytest.mark.skipif(not _tcsh_available() and "tcsh" not in os.environ.get(
    "MU2EDAQ_TEST_REQUIRE_SHELLS", ""), reason="tcsh is not installed")


def _new_rig(tmp_path, name="x", **kw):
    rig = x.Rig(tmp_path, name=name, **kw)
    rig.wrap_shims()
    return rig


def _install(rig, *extra):
    r = rig.install(*extra)
    assert r.rc == 0, r
    rig.doc = r.json()
    return rig


@pytest.fixture(scope="module")
def inst(tmp_path_factory):
    """One real dev install shared by the tests that leave the managed files alone."""
    rig = _install(_new_rig(tmp_path_factory.mktemp("inst")))
    rig.keytab()
    return rig


@pytest.fixture
def fresh(tmp_path):
    """A real dev install of its own (the test may change the home)."""
    rig = _install(_new_rig(tmp_path))
    rig.keytab()
    return rig


def _dash_reads_profile(home):
    """EL9/EL10: /etc/profile.d/lang.sh stops dash -l before ~/.profile (A1 hand-off, E hand-off)."""
    return "SURVIVED" in run_shell("dash", home, ". /etc/profile; echo SURVIVED").out


def _banner_re(version):
    """The tail's banner line. The account is $USER: EL's /etc/profile sets USER from /usr/bin/id (the real
    test user) in login shells, while the fake account comes from the id shim."""
    users = "|".join(re.escape(u) for u in sorted({x.ACCOUNT, pwd.getpwuid(os.getuid()).pw_name}))
    return r"mu2edaq-dotfiles %s \| (?:%s)@%s \|" % (re.escape(version), users, re.escape(x.HOST_SHORT))


def _bash_major():
    """Major version of the bash the harness runs for the kinds bash and posix."""
    _path, version = layout.find_bash()
    return version[0] if version else 0


def _sh_is_dash():
    """/bin/sh is dash on Debian/Ubuntu (bash on EL and macOS)."""
    try:
        return os.path.basename(os.path.realpath("/bin/sh")) == "dash"
    except OSError:
        return False


# ============================================================================================================
# The install itself
# ============================================================================================================
def test_dev_install_report_layout_and_schemas(inst):
    doc = inst.doc
    assert doc["schema"] == "mu2edaq-dotfiles/install/1" and doc["ok"] is True and doc["changed"] is True
    assert re.fullmatch(r"dev-[0-9a-f]{7}", doc["version"]) and doc["verified"] is False and doc["signer_fpr"] is None
    assert doc["account"] == x.ACCOUNT and doc["host"] == x.HOST_SHORT
    assert (doc["host_class"], doc["ssh_class"]) == ("mgr", "mc2")
    assert doc["ssh_fragments"][:2] == ["00-ignore-unknown", "10-mgr01-live"]
    assert doc["smoke"]["ran"] is True and doc["smoke"]["ok"] is True and doc["smoke"]["checks"] > 100
    assert doc["warnings"] == [] and doc["error"] is None and doc["backup"] is None
    home = inst.home
    # INTERFACES 2: the layout and the modes.
    for name in (".bashrc", ".bash_profile", ".bash_logout", ".profile", ".cshrc", ".login", ".logout",
                 ".gitconfig", ".ssh/config"):
        assert (home / name).read_text().splitlines()[0] == layout.STUB_HEADER, name
    assert stat.S_IMODE((home / ".ssh").stat().st_mode) == 0o700
    assert stat.S_IMODE((home / ".ssh" / "config").stat().st_mode) == 0o600
    assert stat.S_IMODE((inst.current / "ssh" / "config").stat().st_mode) == 0o644
    assert (home / ".gitconfig.local").read_text() == "" and (home / ".ssh" / "config.local").read_text() == ""
    assert os.readlink(str(inst.current)) == "releases/" + doc["release_id"]
    # The harness oracle (INTERFACES 9.1) agrees with the installer's MANIFEST.
    assert layout.check_manifest(home) == []
    installed = inst.installed_json()
    assert JS.validate(installed, INSTALLED_SCHEMA) == []
    assert installed["version"] == doc["version"] and installed["account"] == x.ACCOUNT
    assert installed["installed_by"] == "unknown@" + x.HOST_SHORT
    history = (home / ".mu2edaq" / "state" / "history.log").read_text().split()
    assert history[1:4] == ["install", "-", doc["release_id"]]
    r = inst.df("verify")
    assert (r.rc, r.out) == (0, "")


def test_status_validates_and_is_read_only_with_a_first_run_gh(inst):
    """status --json of the real install against D's schema; HOME is the home itself and a gh that writes
    ~/.local/state/gh/device-id on any run is first on PATH: status must write nothing (CI run 48218456379)."""
    path = "%s:%s:%s" % (x.TESTS / "fixtures" / "X" / "bin", x.FAKES_BIN, layout.BASE_PATH)
    before = x.snapshot(inst.home)
    r = inst.df("status", "--json", "--no-network", env={"PATH": path})
    assert r.rc in (0, 1), r
    doc = r.json()
    assert JS.validate(doc, STATUS_SCHEMA) == []
    assert x.diff(before, x.snapshot(inst.home)) == []
    assert doc["installed"] is True and doc["version"] == inst.doc["version"]
    assert doc["integrity"]["status"] == "clean" and doc["safe_mode"]["active"] is False
    assert doc["account"] == x.ACCOUNT and doc["host_class"] == "mgr"
    gh = [t for t in doc["packages"]["tools"] if t["name"] == "gh"]
    assert gh and gh[0]["found"] is True and gh[0]["version"] == "2.104.0"
    assert doc["git"]["use_config_only"] is True and doc["git"]["user_block"] is False
    # One issue per code (A4 hand-off 2.4).
    codes = [i["code"] for i in doc["issues"]]
    assert len(codes) == len(set(codes))


# ============================================================================================================
# Non-interactive shells: zero output, stdin untouched, no side effects (B.14 items 1-3)
# ============================================================================================================
NONINTERACTIVE = [
    # id, kind, login, command, extra environment
    ("bash-sshd", "bash", False, "cat", {"SSH_CLIENT": "10.226.0.1 50000 22"}),
    ("bash-source-bashrc", "bash", False, ". ~/.bashrc; cat", {}),
    ("bash-login", "bash", True, "cat", {}),
    ("bash-login-sshd", "bash", True, "cat", {"SSH_CLIENT": "10.226.0.1 50000 22"}),
    ("sh-env-inherited", "sh", False, "cat", {"ENV": "@HOME@/.mu2edaq/current/init/shrc.sh"}),
    ("sh-login", "sh", True, "cat", {}),
    ("sh-source-profile", "sh", False, ". ~/.profile; cat", {}),
    ("posix-login", "posix", True, "cat", {}),
    ("dash-login", "dash", True, "cat", {}),
    ("dash-source-profile", "dash", False, ". ~/.profile; cat", {}),
    ("tcsh", "tcsh", False, "cat", {}),
    ("tcsh-login", "tcsh", True, "cat", {}),
    ("scp-like", "bash", False, "cat >/dev/null; echo transferred", {"SSH_CLIENT": "10.226.0.1 50000 22"}),
]


@pytest.mark.parametrize("mode", NONINTERACTIVE, ids=[m[0] for m in NONINTERACTIVE])
def test_noninteractive_shells_print_nothing_and_keep_stdin(inst, tmp_path, mode):
    _id, kind, login, cmd, extra = mode
    if kind == "tcsh" and not _tcsh_available():
        pytest.skip("tcsh is not installed")
    extra = {k: v.replace("@HOME@", str(inst.home)) for k, v in extra.items()}
    base = x.Rig(tmp_path, name="base")
    for name in (".bashrc", ".profile"):  # a home without login files (sourced ones exist, empty)
        (base.home / name).write_text("")
    want = run_shell(kind, base.home, cmd, login=login, env=base.env(**extra), stdin=PAYLOAD)
    inst.clear()
    got = run_shell(kind, inst.home, cmd, login=login, env=inst.env(**extra), stdin=PAYLOAD)
    assert (got.rc, got.out, got.err) == (want.rc, want.out, want.err), (got, want)
    if want.rc == 0:
        assert got.out in (PAYLOAD.decode(), "transferred\n")
    # No recording shim runs because of us: the managed home makes exactly the calls a home without login
    # files makes (none, or the system rc files' own, e.g. Ubuntu's /etc/profile runs "id -u").
    calls = [(c["cmd"], c["argv"]) for c in inst.calls()]
    assert calls == [(c["cmd"], c["argv"]) for c in base.calls()], "a non-interactive shell ran a recording shim"


# ============================================================================================================
# Interactive shells: PATH, MANPATH, aliases, functions, prompt, the real helpers
# ============================================================================================================
INTERACTIVE = [
    # id, kind, login (the -env modes inherit ENV, as a sh started from a login sh does)
    ("bash-login", "bash", True),
    ("bash", "bash", False),
    ("sh-login", "sh", True),
    ("dash-login", "dash", True),
    ("dash-env", "dash", False),
    ("posix-env", "posix", False),
    ("tcsh-login", "tcsh", True),
    ("tcsh", "tcsh", False),
]


@pytest.mark.pty
@pytest.mark.parametrize("mode", INTERACTIVE, ids=[m[0] for m in INTERACTIVE])
def test_interactive_environment(inst, mode):
    _id, kind, login = mode
    if kind == "tcsh" and not _tcsh_available():
        pytest.skip("tcsh is not installed")
    if kind == "dash" and not _dash_reads_profile(inst.home):
        pytest.skip("this platform's /etc/profile stops dash -l before ~/.profile (EL9/EL10)")
    if kind == "posix" and _bash_major() < 4:
        pytest.skip("bash 3.2 --posix -i reads ~/.bashrc, not $ENV (A1 test_A1_platform covers it)")
    flavour = "csh" if kind == "tcsh" else (
        "sh" if kind in ("dash", "posix") or (kind == "sh" and _sh_is_dash()) else "bash")
    extra = {"ENV": str(inst.home / ".mu2edaq" / "current" / "init" / "shrc.sh")} if _id.endswith("-env") else {}
    tr, env, names = x.capture(kind, inst, env=inst.env(**extra), login=login, tag="env-" + _id)
    home = str(inst.home)
    assert "SAFE MODE" not in tr and "rror" not in tr.replace("mu2e-whoami", ""), tr
    path = env["PATH"].split(":")
    assert path[0] == home + "/.local/bin", path
    assert path[-2:] == [home + "/bin", home + "/.mu2edaq/current/bin"], path
    assert len(path) == len(set(path)), "PATH has duplicates"
    assert env["MANPATH"].startswith(home + "/.local/share/man:" + home + "/man:" + home + "/.mu2edaq/current/man"), \
        env["MANPATH"]
    assert env["PAGER"] == "less"
    assert env["VAULT_ADDR"] == env["BAO_ADDR"] == "https://vault.invalid:8200"
    if flavour != "csh":
        assert env["ENV"] == home + "/.mu2edaq/current/init/shrc.sh"
    for name in ALIASES + IDENTITY_COMMANDS:
        assert name in names, (name, sorted(names))
    if flavour == "bash":
        assert all(names[n] == "()" for n in IDENTITY_COMMANDS), "bash: real functions (A1 1.3)"
        assert "reset" in names and "envreset" in names
    # The real session helper ran once: a private cache of ours, bound to this terminal.
    assert x.OURS_RE.match(env["KRB5CCNAME"]), env["KRB5CCNAME"]
    assert env["MU2EDAQ_KRB_CC"] == env["KRB5CCNAME"] and env["MU2EDAQ_KRB_TTY"].startswith("/dev/")
    # The banner only in login shells (BANNER=login), from the real tail.
    assert bool(re.search(_banner_re(inst.doc["version"]), tr)) == login, tr


@pytest.mark.pty
@pytest.mark.parametrize("kind", ["bash", pytest.param("tcsh", marks=needs_tcsh)])
def test_the_release_man_pages_resolve_in_a_login_shell(inst, kind):
    """Contract 1.5 (BS-003): a release carries the man pages, under its MANIFEST, and 12-manpath puts
    ~/.mu2edaq/current/man on MANPATH (after ~/.local/share/man and ~/man), so "man mu2edaq-dotfiles"
    finds the installed page in a bash and a tcsh login shell. man -w is the check where man(1) exists
    (macOS man; mandoc's man in the EL test images); MANPATH and the file are checked everywhere."""
    home = inst.home
    rel = home / ".mu2edaq" / "releases" / inst.doc["release_id"]
    pages = sorted(p.relative_to(x.REPO) for p in (x.REPO / "man").rglob("*.[1-9]"))
    assert pages, "the repository has man pages"
    manifest = (inst.current / "MANIFEST").read_text()
    for page in pages:
        assert (rel / page).is_file(), page
        assert "  .mu2edaq/releases/%s/%s\n" % (inst.doc["release_id"], page) in manifest, page
        assert stat.S_IMODE((rel / page).stat().st_mode) == 0o644
    out = inst.tmp / ("manw-%s.out" % kind)
    if out.exists():
        out.unlink()
    # stdout only: mandoc's man(1) (the EL test images) also warns on stderr that the directory has no
    # mandoc.db ("run makewhatis"), then finds the page by name; man-db and macOS man print just the path.
    inst.clear()
    tr, env, _names = x.capture(kind, inst, login=True, extra=["man -w mu2edaq-dotfiles > %s" % out],
                                tag="man-" + kind)
    assert "SAFE MODE" not in tr, tr
    mandirs = env["MANPATH"].split(":")
    want = [str(home) + "/.local/share/man", str(home) + "/man", str(home) + "/.mu2edaq/current/man"]
    assert mandirs[:3] == want and env["MANPATH"].endswith(":"), env["MANPATH"]
    found = [d for d in mandirs if d and os.path.isfile(os.path.join(d, "man1", "mu2edaq-dotfiles.1"))]
    assert found == [want[2]], (found, env["MANPATH"])
    if shutil.which("man", path=env["PATH"]):
        lines = [line for line in out.read_text().splitlines() if line.strip()]
        assert lines and os.path.realpath(lines[0]) == os.path.realpath(str(rel / "man" / "man1" /
                                                                                 "mu2edaq-dotfiles.1")), lines


@pytest.mark.pty
def test_bash_prompt_is_the_legacy_prompt(inst):
    tr, env, _names = x.capture("bash", inst, login=True, extra=["printf 'PS1=%s\\n' \"$PS1\" > %s" % (
        "%s", inst.tmp / "ps1.out")], tag="ps1")
    assert (inst.tmp / "ps1.out").read_text().rstrip("\n") == "PS1=" + LEGACY_PS1
    assert "PROMPT_COMMAND" not in env or env.get("PROMPT_COMMAND") == ""


# ============================================================================================================
# The real mu2edaq-session behind the bash and tcsh drivers (INTERFACES 10, D22, D23)
# ============================================================================================================
def _session_env(rig, kind, login, **extra):
    env = rig.env(**extra)
    return env


SHELLS = [("bash", "bash"), pytest.param(("tcsh", "tcsh"), marks=needs_tcsh)]


@pytest.mark.pty
@pytest.mark.parametrize("shell", SHELLS, ids=["bash", "tcsh"])
@pytest.mark.parametrize("login", [True, False], ids=["login", "non-login"])
def test_delegated_person_ticket_capture_kdestroy_and_group_kinit(inst, shell, login):
    kind = shell[0]
    delegated = "FILE:/tmp/krb5cc_%s_Xy7Qz2" % x.UID
    inst.cache(delegated, x.PERSON_P)
    inst.clear()
    tr, env, _names = x.capture(kind, inst, env=inst.env(KRB5CCNAME=delegated), login=login,
                                tag="deleg-%s-%d" % (kind, login))
    assert not inst.cache_file(delegated).exists(), "the delegated cache was not destroyed"
    assert x.OURS_RE.match(env["KRB5CCNAME"]), env["KRB5CCNAME"]
    assert env["MU2EDAQ_PERSON"] == x.PERSON and env["MU2EDAQ_PERSON_SRC"] == "krb5-login"
    assert env["MU2EDAQ_PERSON_TTY"] == env["MU2EDAQ_KRB_TTY"]
    assert (env["GIT_AUTHOR_NAME"], env["GIT_AUTHOR_EMAIL"]) == (x.PERSON, x.PERSON + "@fnal.gov")
    assert (env["GIT_COMMITTER_NAME"], env["GIT_COMMITTER_EMAIL"]) == (x.PERSON, x.PERSON + "@fnal.gov")
    # KRB_GROUP_KINIT=login: the group kinit runs in login shells AND wherever a delegated person ticket was
    # just destroyed (INTERFACES 5): here both.
    cache = inst.cache_file(env["KRB5CCNAME"]).read_text()
    assert "principal %s" % x.GROUP_P in cache
    calls = inst.calls()
    kinits = [c for c in calls if c["cmd"] == "kinit"]
    assert len(kinits) == 1 and kinits[0]["argv"][:2] == ["-k", "-t"] and kinits[0]["argv"][-1] == x.GROUP_P
    destroys = [c for c in calls if c["cmd"] == "kdestroy"]
    assert [c["env"]["KRB5CCNAME"] for c in destroys] == [delegated]
    assert all("-A" not in c["argv"] for c in destroys)
    assert not any(c["cmd"] == "ssh-add" for c in calls)
    assert not (inst.home / ".vault-token").exists()
    # The banner reports the captured person in login shells.
    if login:
        assert "person %s (krb5-login)" % x.PERSON in tr


@pytest.mark.pty
@pytest.mark.parametrize("shell", SHELLS, ids=["bash", "tcsh"])
def test_shared_cache_with_a_person_is_purged(inst, shell):
    """D22 (KRB_PURGE_SHARED=always): the shared uid cache is destroyed, a new private cache gets the group
    ticket in a login shell; the person in the shared cache is NOT captured (not a delegated login)."""
    kind = shell[0]
    shared = "FILE:/tmp/krb5cc_%s" % x.UID
    inst.cache(shared, x.OTHER + "@" + x.REALM)
    inst.clear()
    _tr, env, _names = x.capture(kind, inst, env=inst.env(KRB5CCNAME=shared), login=True, tag="shared-" + kind)
    assert not inst.cache_file(shared).exists(), "the shared cache was not purged"
    assert x.OURS_RE.match(env["KRB5CCNAME"])
    assert "MU2EDAQ_PERSON" not in env and "GIT_AUTHOR_NAME" not in env
    assert "principal %s" % x.GROUP_P in inst.cache_file(env["KRB5CCNAME"]).read_text()


@pytest.mark.pty
@pytest.mark.parametrize("shell", SHELLS, ids=["bash", "tcsh"])
def test_identity_from_another_tty_is_unbound(inst, shell):
    """D23 (IDENTITY_BIND=tty): person variables marked for another terminal are dropped at start; variables
    the user set without the markers are kept; an inherited cache of ours from another tty that holds a
    person is replaced by a new private cache (never destroyed)."""
    kind = shell[0]
    other_tty = "/dev/pts/77"
    ours = "FILE:/tmp/krb5cc_%s_mu2e_0123456789abcdef" % x.UID
    inst.cache(ours, x.OTHER + "@" + x.REALM)
    inst.clear()
    env = inst.env(KRB5CCNAME=ours, MU2EDAQ_KRB_CC=ours, MU2EDAQ_KRB_TTY=other_tty, MU2EDAQ_PERSON=x.OTHER,
                   MU2EDAQ_PERSON_SRC="krb5-login", MU2EDAQ_PERSON_TTY=other_tty, GIT_AUTHOR_NAME=x.OTHER,
                   GIT_AUTHOR_EMAIL=x.OTHER + "@fnal.gov", GIT_COMMITTER_NAME=x.OTHER,
                   GIT_COMMITTER_EMAIL=x.OTHER + "@fnal.gov", X_USER_OWN="kept")
    _tr, got, _names = x.capture(kind, inst, env=env, login=True, tag="bind-" + kind)
    for name in x.PERSON_VARS:
        assert name not in got, name
    assert got["X_USER_OWN"] == "kept"
    assert inst.cache_file(ours).exists(), "an inherited cache of ours is never destroyed"
    assert x.OURS_RE.match(got["KRB5CCNAME"]) and got["KRB5CCNAME"] != ours
    assert not [c for c in inst.calls() if c["cmd"] == "kdestroy"]


# ============================================================================================================
# mu2e-identity, mu2e-whoami, git under the managed .gitconfig
# ============================================================================================================
@pytest.mark.pty
@pytest.mark.parametrize("shell", SHELLS, ids=["bash", "tcsh"])
def test_identity_set_whoami_and_clear(inst, shell):
    kind = shell[0]
    out = inst.tmp / ("ident-%s" % kind)
    if kind == "tcsh":
        dump = "printenv | grep -E '^(MU2EDAQ_PERSON|GIT_)' | sort > %s.%%d"
    else:
        dump = "env | grep -E '^(MU2EDAQ_PERSON|GIT_)' | sort > %s.%%d"
    dump = dump % out
    tr = x.pty_session(kind, inst, ["mu2e-identity " + x.OTHER, dump % 1, "mu2e-whoami", "mu2e-identity --clear",
                                    dump % 2])
    one = x.parse_env((out.parent / (out.name + ".1")).read_text())
    assert one["MU2EDAQ_PERSON"] == x.OTHER and one["MU2EDAQ_PERSON_SRC"] == "mu2e-identity"
    assert one["GIT_AUTHOR_NAME"] == one["GIT_COMMITTER_NAME"] == x.OTHER
    assert one["GIT_AUTHOR_EMAIL"] == one["GIT_COMMITTER_EMAIL"] == x.OTHER + "@fnal.gov"
    assert "mu2e-whoami" in tr and "%s (mu2e-identity; bound to this tty)" % x.OTHER in tr
    two = x.parse_env((out.parent / (out.name + ".2")).read_text())
    assert two == {}, two


@pytest.mark.pty
def test_git_commit_needs_an_identity_and_git_c_uses_mu2e_identity(inst, tmp_path):
    """The managed .gitconfig: user.useConfigOnly refuses a commit without an identity; "git c" refuses too;
    after mu2e-identity both commit with exactly that person (A6 1.3)."""
    repo = tmp_path / "repo"
    git = x.git_path()
    subprocess.run([git, "init", "-q", str(repo)], check=True, env={"PATH": layout.BASE_PATH, "HOME": str(tmp_path)})
    out = tmp_path / "git.out"
    commands = [
        "cd %s" % repo,
        "git -c commit.gpgsign=false commit -q --allow-empty -m none > %s.1 2>&1; echo rc=$? >> %s.1" % (out, out),
        "git -c commit.gpgsign=false c -q --allow-empty -m none > %s.2 2>&1; echo rc=$? >> %s.2" % (out, out),
        "mu2e-identity " + x.PERSON,
        "git -c commit.gpgsign=false c -q --allow-empty -m via-c > %s.3 2>&1; echo rc=$? >> %s.3" % (out, out),
        "git -c commit.gpgsign=false commit -q --allow-empty -m plain > %s.4 2>&1; echo rc=$? >> %s.4" % (out, out),
        "git log --format='%%an|%%ae|%%cn|%%ce|%%s' > %s.log" % out,
    ]
    x.pty_session("bash", inst, commands, env=inst.env(GIT_CONFIG_NOSYSTEM="1"))
    first = (tmp_path / "git.out.1").read_text()
    assert "rc=0" not in first and ("useConfigOnly" in first or "auto-detection is disabled" in first or
                                    "no email was given" in first), first
    second = (tmp_path / "git.out.2").read_text()
    assert "git c: ABORTED - git author not set up" in second and "rc=1" in second
    assert "rc=0" in (tmp_path / "git.out.3").read_text() and "rc=0" in (tmp_path / "git.out.4").read_text()
    who = "%s|%s@fnal.gov|%s|%s@fnal.gov" % (x.PERSON, x.PERSON, x.PERSON, x.PERSON)
    assert (tmp_path / "git.out.log").read_text().splitlines() == [who + "|plain", who + "|via-c"]


# ============================================================================================================
# secrets.env, adoption of a legacy home
# ============================================================================================================
@pytest.mark.pty
@pytest.mark.parametrize("shell", SHELLS, ids=["bash", "tcsh"])
def test_secrets_env_is_loaded_in_interactive_shells_only(fresh, shell):
    kind = shell[0]
    secrets = fresh.home / ".mu2edaq" / "secrets.env"
    secrets.write_text("# test\nexport X_TEST_TOKEN='%s'\nX_OTHER_KEY=plain\n" % SECRET_VALUE)
    os.chmod(str(secrets), 0o600)
    tr, env, _names = x.capture(kind, fresh, tag="secrets-" + kind)
    assert env["X_TEST_TOKEN"] == SECRET_VALUE and env["X_OTHER_KEY"] == "plain"
    assert env["MU2EDAQ_SECRETS_LOADED"] == "1"
    assert SECRET_VALUE not in tr, "a secret value reached the terminal"
    r = run_shell(kind, fresh.home, "echo ${?X_TEST_TOKEN}" if kind == "tcsh" else 'echo "[${X_TEST_TOKEN:-}]"',
                  env=fresh.env(SSH_CLIENT="10.226.0.1 50000 22"))
    assert r.out in ("0\n", "[]\n"), "secrets must not load in non-interactive shells"


LEGACY_PROFILE = """# .profile of the live account (hand-edited)
. "$HOME/.local/bin/env"
export LITELLM_API_KEY="%s"
export PATH=$PATH:$HOME/scripts
""" % SECRET_VALUE
LEGACY_BASH_PROFILE = """# .bash_profile
if [ -f ~/.bashrc ]; then . ~/.bashrc; fi
# >>> mu2edaq-controlroom >>>
export MU2EDAQ_CONTROLROOM=1
# <<< mu2edaq-controlroom <<<
"""
LEGACY_BASHRC = "# hand-made .bashrc\nalias ll='ls -l'\n"
LEGACY_GITCONFIG = """[user]
\tname = Somebody Else
\temail = somebody@example.org
[safe]
\tdirectory = /srv/daq/checkout
"""


@pytest.mark.pty
def test_adoption_of_a_legacy_home(tmp_path):
    rig = _new_rig(tmp_path)
    home = rig.home
    (home / ".profile").write_text(LEGACY_PROFILE)
    (home / ".bash_profile").write_text(LEGACY_BASH_PROFILE)
    (home / ".bashrc").write_text(LEGACY_BASHRC)
    (home / ".gitconfig").write_text(LEGACY_GITCONFIG)
    r = rig.install()
    assert r.rc in (0, 1), r
    assert SECRET_VALUE not in r.out and SECRET_VALUE not in r.err, "the secret value was printed"
    doc = r.json()
    assert doc["adopted"]["secrets"] == ["LITELLM_API_KEY"] and doc["adopted"]["controlroom_block"] is True
    assert doc["adopted"]["safe_directory"] == ["/srv/daq/checkout"]
    secrets = home / ".mu2edaq" / "secrets.env"
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert re.search(r"^(export )?LITELLM_API_KEY=['\"]?%s['\"]?$" % re.escape(SECRET_VALUE), secrets.read_text(),
                     re.MULTILINE)
    local_env = (home / ".mu2edaq" / "local" / "env.sh").read_text()
    assert "# >>> mu2edaq-controlroom >>>" in local_env and "MU2EDAQ_CONTROLROOM=1" in local_env
    backed = {b["path"]: b for b in doc["backed_up"]}
    assert {".profile", ".bash_profile", ".bashrc", ".gitconfig"} <= set(backed)
    bk = home / ".mu2edaq" / "backups" / doc["backup"]
    assert (bk / ".profile").read_text() == LEGACY_PROFILE, "the original is kept in the backup"
    assert (home / ".gitconfig").read_bytes() == (rig.current / "home" / "gitconfig").read_bytes()
    assert "/srv/daq/checkout" in (home / ".gitconfig.local").read_text()
    # The adopted secret and the controlroom block reach the next interactive login, silently.
    rig.keytab()
    tr, env, _names = x.capture("bash", rig, login=True, tag="adopted")
    assert env["LITELLM_API_KEY"] == SECRET_VALUE and env["MU2EDAQ_CONTROLROOM"] == "1"
    assert SECRET_VALUE not in tr
    # status reports names and counts only.
    st = rig.df("status", "--json", "--no-network")
    assert SECRET_VALUE not in st.out and SECRET_VALUE not in st.err
    assert JS.validate(st.json(), STATUS_SCHEMA) == []


# ============================================================================================================
# The tail: banner and integrity
# ============================================================================================================
@pytest.mark.pty
def test_tail_banner_and_integrity_full_list_then_one_line(fresh):
    with open(str(fresh.home / ".profile"), "a") as fh:
        fh.write("# a hand edit\n")
    login = x.pty_session("bash", fresh, [], login=True)
    banner = _banner_re(fresh.doc["version"]) + re.escape(" person none | krb5 %s | vault off" % x.GROUP_P)
    assert re.search(banner, login), login
    assert "1 managed file(s) differ from release %s:" % fresh.doc["version"] in login
    assert "  modified .profile" in login
    assert "Restore: mu2edaq-dotfiles repair (local copies are backed up)" in login
    non_login = x.pty_session("bash", fresh, [], login=False)
    assert "mu2edaq-dotfiles: 1 managed file(s) differ from release %s (mu2edaq-dotfiles verify)" % (
        fresh.doc["version"]) in non_login
    assert "modified .profile" not in non_login and not re.search(banner, non_login)
    r = fresh.df("verify")
    assert (r.rc, r.out) == (1, "modified .profile\n")
    rj = fresh.df("verify", "--json")
    assert rj.rc == 1 and rj.json()["modified"] == [".profile"]
    st = fresh.df("status", "--json", "--no-network").json()
    assert st["integrity"]["status"] == "drift" and st["integrity"]["modified"] == [".profile"]
    assert "W_DRIFT" in [i["code"] for i in st["issues"]]
    assert JS.validate(st, STATUS_SCHEMA) == []


# ============================================================================================================
# bash/tcsh parity of the installed environment (B.14 item 6), with the real helpers
# ============================================================================================================
BASH_ONLY_ENV = {"ENV"}
BASH_ONLY_NAMES = {"reset", "envreset"}
#: Values that legitimately differ per shell start (a new private cache each time, the terminal).
PER_START = {"KRB5CCNAME", "MU2EDAQ_KRB_CC", "MU2EDAQ_KRB_TTY", "SHLVL", "_", "PWD", "OLDPWD", "TERM",
             "LINES", "COLUMNS"}


@pytest.mark.pty
@needs_tcsh
@pytest.mark.parametrize("login", [True, False], ids=["login", "non-login"])
def test_bash_tcsh_parity_of_the_installed_environment(inst, tmp_path, login):
    base = x.Rig(tmp_path, name="base")
    base.wrap_shims()
    (base.home / ".bashrc").write_text("[ -f /etc/bashrc ] && . /etc/bashrc\n")

    def managed(kind):
        _tr, benv, bnames = x.capture(kind, base, login=login, tag="pb-%s-%d" % (kind, login))
        _tr, env, names = x.capture(kind, inst, login=login, tag="pi-%s-%d" % (kind, login))
        delta = {k: v for k, v in env.items() if benv.get(k) != v and k not in PER_START and k != "HOME"}
        for key in ("KRB5CCNAME", "MU2EDAQ_KRB_CC"):
            delta[key] = "ours" if x.OURS_RE.match(env.get(key, "")) else env.get(key)
        delta["MU2EDAQ_KRB_TTY"] = "tty" if env.get("MU2EDAQ_KRB_TTY", "").startswith("/dev/") else None
        # Contract 1.4: the terminal session of the markers (Linux /proc; absent elsewhere).
        sess = env.get("MU2EDAQ_TTY_SESSION")
        delta["MU2EDAQ_TTY_SESSION"] = "session" if sess and re.match(r"^\d+(\.\d+)?$", sess) else sess
        if not os.path.exists("/sys/devices/system/cpu/online"):
            delta.pop("CETPKG_J", None)  # INTERFACES 4: sh/bash read /sys only; csh uses getconf
        known = set(ALIASES) | set(IDENTITY_COMMANDS) | {"ejc"} | BASH_ONLY_NAMES
        name_set = {n for n in (set(names) & known) | (set(names) - set(bnames)) if not n.startswith(("_", "df_"))}
        return delta, name_set, env

    bash_env, bash_names, bash_raw = managed("bash")
    csh_env, csh_names, csh_raw = managed("tcsh")
    want = {k: v for k, v in bash_env.items() if k not in BASH_ONLY_ENV}
    assert want == csh_env
    assert bash_names - BASH_ONLY_NAMES == csh_names
    if os.path.exists("/sys/devices/system/cpu/online"):
        assert bash_raw["CETPKG_J"] == csh_raw["CETPKG_J"]


# ============================================================================================================
# ssh -G of every expectation row through the installed ~/.ssh/config (INTERFACES 13)
# ============================================================================================================
SSH_CLASS_HOST_CLASS = {"mc2": "mgr", "mc1": "mc1-worker", "gateway": "gateway", "teststand": "teststand"}


@pytest.mark.parametrize("ssh_class", sorted(SSH_CLASS_HOST_CLASS))
def test_ssh_G_of_every_expectation_row_through_the_installed_config(tmp_path, ssh_class):
    ssh = a6.find_ssh()
    if ssh is None:
        pytest.skip("no OpenSSH client")
    rig = _install(_new_rig(tmp_path), "--host-class", SSH_CLASS_HOST_CLASS[ssh_class])
    assert rig.doc["ssh_class"] == ssh_class
    config = rig.home / ".ssh" / "config"
    rows = a6.expectation_rows()
    assert rows
    by_dest = {}
    for row in rows:
        by_dest.setdefault((row.cls, row.dest), {}).update(row.expect)
    bad = []
    for (cls, dest), expect in sorted(by_dest.items()):
        res = a6.ssh_g(ssh, config, dest, rig.home)
        if res.rc != 0 or res.stderr:
            bad.append("%s %s: exit %s, stderr %r" % (cls, dest, res.rc, res.stderr[:200]))
            continue
        if cls == ssh_class:
            mismatches, _skipped = a6.check(res.options, expect)
            bad += ["%s %s: %s" % (cls, dest, m) for m in mismatches]
    assert bad == []


# ============================================================================================================
# Kill switches and safe mode on the real install (INTERFACES 3)
# ============================================================================================================
@pytest.mark.pty
def test_kill_switches_and_safe_mode(fresh):
    home = fresh.home
    # 1. ~/.mu2edaq/disable through the tool, history recorded.
    r = fresh.df("disable")
    assert r.rc == 0 and (home / ".mu2edaq" / "disable").exists()
    tr = x.pty_session("bash", fresh, [], login=True)
    assert SAFE_LINE % "file" in tr and tr.count("SAFE MODE") == 1
    assert "mu2edaq-dotfiles %s |" % fresh.doc["version"] not in tr, "safe mode runs no tail"
    fresh.clear()
    quiet = run_shell("bash", home, "cat", env=fresh.env(SSH_CLIENT="10.226.0.1 50000 22"), stdin=PAYLOAD)
    assert (quiet.rc, quiet.out, quiet.err) == (0, PAYLOAD.decode(), "")
    assert fresh.calls() == []
    if _tcsh_available():
        tr = x.pty_session("tcsh", fresh, [], login=True)
        assert SAFE_LINE % "file" in tr
        r = run_shell("tcsh", home, "cat", stdin=PAYLOAD, env=fresh.env())
        assert (r.rc, r.out, r.err) == (0, PAYLOAD.decode(), "")
    r = fresh.df("enable")
    assert r.rc == 0 and not (home / ".mu2edaq" / "disable").exists()
    actions = [line.split()[1] for line in (home / ".mu2edaq" / "state" / "history.log").read_text().splitlines()]
    assert actions[-2:] == ["disable", "enable"]
    # 2. The environment switch, and the out-of-band form that every login shell parses (C-3).
    tr = x.pty_session("bash", fresh, [], login=True, env=fresh.env(MU2EDAQ_DOTFILES_DISABLE="1"))
    assert SAFE_LINE % "env" in tr
    oob = run_shell("bash", home, "exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l -i",
                    env=fresh.env(SSH_CLIENT="10.226.0.1 50000 22"), stdin=b"echo READY\nexit\n", interactive=True)
    assert SAFE_LINE % "env" in oob.err and "READY" in oob.out
    if _tcsh_available():
        # The same command where the login shell is tcsh: "NAME=VALUE cmd" would be "Command not found" there.
        oob = run_shell("tcsh", home, "exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l -i", env=fresh.env(),
                        stdin=b"echo READY\nexit\n", interactive=False)
        assert SAFE_LINE % "env" in oob.err and "READY" in oob.out, oob
    # 3. A dangling current: no-runtime, silent when non-interactive.
    target = os.readlink(str(fresh.current))
    os.unlink(str(fresh.current))
    os.symlink("releases/no-such-release", str(fresh.current))
    try:
        tr = x.pty_session("bash", fresh, [], login=True)
        assert SAFE_LINE % "no-runtime" in tr
        quiet = run_shell("bash", home, "cat", env=fresh.env(SSH_CLIENT="10.226.0.1 50000 22"), stdin=PAYLOAD)
        assert (quiet.rc, quiet.out, quiet.err) == (0, PAYLOAD.decode(), "")
        st = fresh.df("status", "--json", "--no-network", script=x.INSTALLER)
        doc = st.json()
        assert doc["safe_mode"]["reason"] == "no-runtime" and doc["safe_mode"]["current"] == "dangling"
        assert "E_INSTALL_FAILED" in [i["code"] for i in doc["issues"]]
        assert JS.validate(doc, STATUS_SCHEMA) == []
    finally:
        os.unlink(str(fresh.current))
        os.symlink(target, str(fresh.current))


# ============================================================================================================
# doctor and verify
# ============================================================================================================
def test_doctor_and_verify(fresh):
    r = fresh.df("doctor", "--json")
    assert r.rc in (0, 1), r
    doc = r.json()
    assert doc["schema"] == "mu2edaq-dotfiles/doctor/1" and doc["installed"] is True
    assert doc["version"] == fresh.doc["version"]
    codes = [i["code"] for i in doc["issues"]]
    assert "E_HOME_NOT_OWNED" not in codes and "W_DRIFT" not in codes, codes
    text = fresh.df("doctor")
    assert text.rc == r.rc and fresh.doc["version"] in text.out
    # The recovery command it prints is the env(1) form, which tcsh login shells parse too (C-3).
    oob = "exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l"
    assert oob in text.out and oob in fresh.df("--help").out
    assert (fresh.df("verify").rc, fresh.df("verify", "--json").json()["clean"]) == (0, True)
    (fresh.current / "sh.d" / "99-unexpected.sh").write_text("# not in the MANIFEST\n")
    r = fresh.df("verify")
    assert r.rc == 1 and "unexpected .mu2edaq/releases/%s/sh.d/99-unexpected.sh" % fresh.doc["release_id"] in r.out
