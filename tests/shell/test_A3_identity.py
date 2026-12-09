"""Stream A3: runtime/libexec/mu2edaq-identity (mu2e-identity, mu2e-krb, mu2e-vault-login,
mu2e-whoami), DESIGN B.7 and INTERFACES 10.

The non-interactive subcommands run the way the shells consume them (eval in bash, dash and
tcsh). The password paths (identity --krb, vault-login) run on a real pseudo-terminal
(tests/helpers/layout.run_pty): kinit must read the terminal, which it can only do outside
df_timeout (GNU timeout would stop it with SIGTTIN), and Ctrl-C must leave nothing behind.
mu2edaq-kerberos is the get-kerberos-ticket stub of tests/fixtures/A3/gkt-bin (1.3.0 CLI).
"""

import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

from helpers.layout import run_pty  # noqa: E402

pytestmark = pytest.mark.shell

SERVICE = "mu2edaq"
SERVICE_P = "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
PASSWORD = "not-a-real-password"


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    return h.make_rt(tmp_path_factory.mktemp("a3rt"))


@pytest.fixture
def home(tmp_path):
    return h.make_home(tmp_path)


def _env(tmp_path, home, shim_env, **extra):
    return h.base_env(tmp_path, home, shim_env["SHIM_LOG"], extra, gkt=True)


def _mode(consumer):
    return "--csh" if consumer == "tcsh" else "--sh"


def _run(consumer, rt, args, env, tmp_path, name="w"):
    return h.run_helper(consumer, rt, h.IDENTITY, [_mode(consumer)] + list(args), env, tmp_path / name)


def _notes(r):
    return h.notes(r.err, "mu2edaq-identity")


# --------------------------------------------------------------------------------------------
# identity <user> / --clear / no argument
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_identity_sets_the_person_for_this_tty(consumer, rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env)
    r = _run(consumer, rt, ["identity", h.PERSON], env, tmp_path)
    assert r.rc == 0 and h.code_lines_are_eval_only(r.code, _mode(consumer)[2:]), (r.code, r.err)
    assert r.env["MU2EDAQ_PERSON"] == h.PERSON
    assert r.env["MU2EDAQ_PERSON_SRC"] == "mu2e-identity"
    assert r.env["MU2EDAQ_PERSON_TTY"] == h.TTY
    assert r.env["GIT_AUTHOR_NAME"] == r.env["GIT_COMMITTER_NAME"] == "Test Persona"
    assert r.env["GIT_AUTHOR_EMAIL"] == r.env["GIT_COMMITTER_EMAIL"] == "testpersona@example.org"
    assert r.env["GIT_SSH_COMMAND"] == "ssh -i %s/.ssh/id_testpersona_ed25519 -o IdentitiesOnly=yes" % home
    assert "KRB5CCNAME" not in r.code
    assert _notes(r) == ["mu2edaq-identity: identity testpersona <testpersona@example.org> for this shell "
                         "(tty %s); ssh key %s/.ssh/id_testpersona_ed25519" % (h.TTY, home)]
    assert h.calls(shim_env["SHIM_LOG"], ("kinit", "kdestroy", "ssh-add")) == []


def test_identity_defaults_and_key_choice(rt, home, tmp_path, shim_env):
    """people.tsv "-" fields mean the defaults; ed25519 wins over rsa over the plain name."""
    env = _env(tmp_path, home, shim_env)
    r = _run("dash", rt, ["identity", h.PERSON_B], env, tmp_path, "w0")
    assert r.env["GIT_AUTHOR_NAME"] == h.PERSON_B
    assert r.env["GIT_AUTHOR_EMAIL"] == h.PERSON_B + "@fnal.gov"
    assert "GIT_SSH_COMMAND" not in r.env
    ssh = home / ".ssh"
    for name in ("id_%s" % h.PERSON_B, "id_%s_rsa" % h.PERSON_B, "id_%s_ed25519" % h.PERSON_B):
        (ssh / name).write_text("k\n")
        r = _run("dash", rt, ["identity", h.PERSON_B], env, tmp_path, "w-" + name)
        assert r.env["GIT_SSH_COMMAND"] == "ssh -i %s/%s -o IdentitiesOnly=yes" % (ssh, name)


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_switching_person_drops_the_previous_key(consumer, rt, home, tmp_path, shim_env):
    first = _run(consumer, rt, ["identity", h.PERSON], _env(tmp_path, home, shim_env), tmp_path, "w0")
    env = _env(tmp_path, home, shim_env)
    env.update({k: first.env[k] for k in h.PERSON_VARS})
    r = _run(consumer, rt, ["identity", h.PERSON_B], env, tmp_path, "w1")
    assert r.env["MU2EDAQ_PERSON"] == h.PERSON_B
    assert "GIT_SSH_COMMAND" not in r.env  # testpersona's key must not stay with testpersonb


def test_a_users_own_ssh_command_is_kept(rt, home, tmp_path, shim_env):
    """Without the MU2EDAQ_PERSON_TTY marker GIT_SSH_COMMAND is the user's own: untouched."""
    env = _env(tmp_path, home, shim_env, GIT_SSH_COMMAND="ssh -o ProxyJump=gw")
    r = _run("bash", rt, ["identity", h.PERSON_B], env, tmp_path)
    assert r.env["GIT_SSH_COMMAND"] == "ssh -o ProxyJump=gw"


@pytest.mark.parametrize("user,why", [
    ("mu2eshift", "mu2eshift is a group account, not a person"),
    ("mu2edaq", "mu2edaq is a group account, not a person"),
    ("-rf", "unknown option -rf"),
    ("bad/name", "'bad/name' is not a valid user name"),
    ("a b", "'a b' is not a valid user name"),
    ("x" * 65, "'%s' is not a valid user name" % ("x" * 65)),
])
def test_identity_refuses_group_accounts_and_bad_names(user, why, rt, home, tmp_path, shim_env):
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "identity", user], _env(tmp_path, home, shim_env))
    assert p.stdout == "" and p.returncode in (1, 2)
    assert p.stderr == "mu2edaq-identity: identity: %s\n" % why


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_clear_unsets_every_person_variable(consumer, rt, home, tmp_path, shim_env):
    first = _run(consumer, rt, ["identity", h.PERSON], _env(tmp_path, home, shim_env), tmp_path, "w0")
    env = _env(tmp_path, home, shim_env)
    env.update({k: first.env[k] for k in h.PERSON_VARS})
    r = _run(consumer, rt, ["identity", "--clear"], env, tmp_path, "w1")
    assert r.rc == 0
    for var in h.PERSON_VARS:
        assert var not in r.env, var
    assert _notes(r) == ["mu2edaq-identity: identity testpersona cleared"]


# --------------------------------------------------------------------------------------------
# A6 binding: GIT_AUTHOR_NAME/EMAIL and GIT_COMMITTER_NAME/EMAIL always go out together
# --------------------------------------------------------------------------------------------

@pytest.mark.skipif(h.GIT is None, reason="git not installed")
@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_git_commits_under_use_config_only(consumer, rt, home, tmp_path, shim_env):
    """The managed .gitconfig sets user.useConfigOnly=true and has no name or email (A6), so git
    must take all four identity variables from the environment mu2e-identity leaves, in every
    shell. Control: without any one of the four the same commit fails."""
    env = _env(tmp_path, home, shim_env, **h.git_env(tmp_path, home))
    r = h.run_helper(consumer, rt, h.IDENTITY, [_mode(consumer), "identity", h.PERSON], env, tmp_path / "w",
                     after=h.GIT_COMMIT_AFTER)
    assert r.rc == 0 and r.consumer_rc == 0, (r.err, r.out)
    want = ("Test Persona", "testpersona@example.org") * 2
    assert tuple(r.env.get(k) for k in h.GIT_IDENT_VARS) == want
    assert h.git_recorded(r.out) == want, r.out + r.err
    for var in h.GIT_IDENT_VARS:
        e = {k: v for k, v in r.env.items() if k != var}
        p = subprocess.run([h.GIT, "commit", "-q", "--allow-empty", "-m", "control"], env=e,
                           cwd=str(home / "gitrepo"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=60)
        assert p.returncode != 0 and "auto-detection is disabled" in p.stderr, (var, p.stderr)


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_unquotable_people_tsv_fields_give_the_defaults_in_every_shell(consumer, tmp_path, shim_env):
    """A hand-edited people.tsv (the renderer refuses these characters) whose name and email csh
    cannot quote: rather than lib/emit.sh dropping GIT_AUTHOR_NAME and GIT_COMMITTER_NAME in
    csh only, every shell gets the defaults <user> and <user>@fnal.gov for all four, with one
    note."""
    rt = h.make_rt(tmp_path, people="%s\tO'Brien Test\to$brien@example.org\n" % h.PERSON)
    home = h.make_home(tmp_path)
    r = _run(consumer, rt, ["identity", h.PERSON], _env(tmp_path, home, shim_env), tmp_path)
    assert r.rc == 0 and h.code_lines_are_eval_only(r.code, _mode(consumer)[2:]), (r.code, r.err)
    assert tuple(r.env.get(k) for k in h.GIT_IDENT_VARS) == (h.PERSON, h.PERSON + "@fnal.gov") * 2
    assert _notes(r) == [
        "mu2edaq-identity: people.tsv entry of testpersona: name and email ignored (a character csh "
        "cannot quote); default used",
        "mu2edaq-identity: identity testpersona <testpersona@fnal.gov> for this shell (tty %s); "
        "ssh key %s/.ssh/id_testpersona_ed25519" % (h.TTY, home)]


def test_identity_without_argument_is_whoami(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env)
    for args in (["identity"], ["identity", ""], ["whoami"]):
        p = h.run_direct(rt, h.IDENTITY, ["--sh"] + args, env)
        assert p.returncode == 0 and p.stdout == "", args
        assert p.stderr.startswith("mu2e-whoami\n  account   mu2eshift@mu2e-mgr-01 (sh, tty %s)\n" % h.TTY), p.stderr


@pytest.mark.parametrize("args", [["identity", "--krb"], ["identity", "a", "b"], ["identity", "--clear", "x"],
                                  ["krb"], ["krb", "a", "b"], ["krb", "--bogus"], ["vault-login", "x"],
                                  ["bogus"], []])
def test_usage_errors(args, rt, home, tmp_path, shim_env):
    p = h.run_direct(rt, h.IDENTITY, ["--sh"] + args, _env(tmp_path, home, shim_env))
    assert p.returncode == 2 and p.stdout == "", (args, p.stderr)
    p = h.run_direct(rt, h.IDENTITY, args or ["identity"], _env(tmp_path, home, shim_env))
    assert p.returncode == 2 and p.stdout == ""


# --------------------------------------------------------------------------------------------
# whoami
# --------------------------------------------------------------------------------------------

def test_whoami_report(rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    h.write_cache(krb_root, h.OURS, h.GROUP_P)
    (home / ".vault-token").write_text("s.shared-token-in-the-home\n")
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".config" / "gh" / "hosts.yml").write_text("github.com: {}\n")
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS, VAULT_TOKEN=h.TOKEN, BAO_TOKEN=h.TOKEN,
               MU2EDAQ_VAULT_TTY=h.TTY, GH_TOKEN="ghp_secretvalue")
    first = _run("bash", rt, ["identity", h.PERSON], env, tmp_path, "w0")
    env.update({k: first.env[k] for k in h.PERSON_VARS})
    p = h.run_direct(rt, h.IDENTITY, ["whoami"], env)  # no mode: the report is the output
    assert p.returncode == 0 and p.stderr == ""
    report = p.stdout
    assert report.startswith("mu2e-whoami\n")
    assert "  account   mu2eshift@mu2e-mgr-01 (report, tty %s)\n" % h.TTY in report
    assert "  person    testpersona (mu2e-identity; bound to this tty)\n" in report
    assert "  author    Test Persona <testpersona@example.org>\n" in report
    assert "  ssh key   %s/.ssh/id_testpersona_ed25519 (present)\n" % home in report
    assert re.search(r"  krb5      %s \(ours\): %s, expires \S+ \S+\n" % (re.escape(h.OURS), re.escape(h.GROUP_P)),
                     report), report
    assert "  vault     %s: token present (tty %s); ~/.vault-token EXISTS" % (h.VAULT_ADDR, h.TTY) in report
    assert "  gh        GH_TOKEN set; ~/.config/gh/hosts.yml present (shared gh login)\n" in report
    assert "  dotfiles  " in report
    for secret in (h.TOKEN, "s.shared-token-in-the-home", "ghp_secretvalue"):
        assert secret not in report
    # with a mode the same report goes to stderr and stdout stays code-only (empty)
    p = h.run_direct(rt, h.IDENTITY, ["--csh", "whoami"], env)
    assert p.stdout == "" and "  person    testpersona" in p.stderr and h.TOKEN not in p.stderr


def test_whoami_flags_a_stale_identity(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, MU2EDAQ_PERSON="someone", MU2EDAQ_PERSON_SRC="krb5-login",
               MU2EDAQ_PERSON_TTY=h.OTHER_TTY)
    p = h.run_direct(rt, h.IDENTITY, ["whoami"], env)
    assert "  person    someone (krb5-login; bound to %s, not this tty)\n" % h.OTHER_TTY in p.stdout
    env = _env(tmp_path, home, shim_env)
    p = h.run_direct(rt, h.IDENTITY, ["whoami"], env)
    assert "  person    none (git refuses to commit" in p.stdout
    assert "  krb5      (default cache) (shared): no ticket\n" in p.stdout


# --------------------------------------------------------------------------------------------
# krb <id> through mu2edaq-kerberos
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_krb_service_identity(consumer, rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    h.write_cache(krb_root, h.OURS, h.GROUP_P)
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS, MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.TTY,
               VAULT_TOKEN=h.TOKEN, SHIM_RECORD_ENV="VAULT_TOKEN BAO_TOKEN")
    r = _run(consumer, rt, ["krb", SERVICE], env, tmp_path)
    assert r.rc == 0, r.err
    new = r.env["KRB5CCNAME"]
    assert h.OURS_RE.match(new) and new != h.OURS
    assert r.env["MU2EDAQ_KRB_PREV"] == h.OURS
    assert r.env["MU2EDAQ_KRB_CC"] == h.OURS  # the session's group cache is unchanged
    assert h.read_cache_principal(krb_root, new) == SERVICE_P
    gkt = h.calls(shim_env["SHIM_LOG"], "get-kerberos-ticket")
    assert [c["argv"] for c in gkt] == [
        ["--version"],
        [SERVICE, "--addr", h.VAULT_ADDR, "--kv-mount", "mu2edaq", "--base-path", "kerberos",
         "--no-auto-login", "--cache", new]]
    assert gkt[1]["env"]["VAULT_TOKEN"] == h.TOKEN  # the token travels in the environment
    for c in h.calls(shim_env["SHIM_LOG"]):
        assert h.TOKEN not in " ".join(c["argv"])
    assert "mu2edaq-identity: Kerberos identity %s in %s (mu2e-krb --back returns)" % (SERVICE_P, new) in r.err


@pytest.mark.parametrize("extra,gkt,message,versions_only", [
    ({}, True, "krb: no Vault token in this shell; run mu2e-vault-login first", None),
    ({"VAULT_TOKEN": h.TOKEN}, False,
     "krb: get-kerberos-ticket is not installed; mu2e-krb needs mu2edaq-kerberos >= 1.3.0", None),
    ({"VAULT_TOKEN": h.TOKEN, "A3_GKT_VERSION": "1.2.0"}, True,
     "krb: get-kerberos-ticket 1.2.0 is too old; mu2e-krb needs mu2edaq-kerberos >= 1.3.0", True),
    ({"BAO_TOKEN": h.TOKEN, "A3_GKT_VERSION": "unknown-build"}, True,
     "krb: cannot tell the version of get-kerberos-ticket; mu2e-krb needs mu2edaq-kerberos >= 1.3.0", True),
    ({"VAULT_TOKEN": h.TOKEN, "A3_GKT_RC": "3"}, True,
     "krb: get-kerberos-ticket mu2edaq failed (exit 3); nothing changed", False),
    ({"VAULT_TOKEN": h.TOKEN, "A3_GKT_KNOWN": "mu2eshift"}, True,
     "krb: get-kerberos-ticket mu2edaq failed (exit 1); nothing changed", False),
])
def test_krb_degrades_with_a_clear_message(extra, gkt, message, versions_only, rt, home, tmp_path, shim_env):
    env = h.base_env(tmp_path, home, shim_env["SHIM_LOG"], dict(extra, KRB5CCNAME=h.OURS), gkt=gkt)
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", SERVICE], env)
    assert p.returncode == 1 and p.stdout == ""
    assert "mu2edaq-identity: %s\n" % message in p.stderr
    calls = h.calls(shim_env["SHIM_LOG"], "get-kerberos-ticket")
    if versions_only is None:
        assert calls == []
    elif versions_only:
        assert [c["argv"] for c in calls] == [["--version"]]
    assert list((tmp_path / "krb" / "tmp").glob("krb5cc_*")) == []


def test_krb_version_with_shell_backend_suffix(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, VAULT_TOKEN=h.TOKEN, A3_GKT_VERSION="1.3.2 (shell backend)")
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", SERVICE], env)
    assert p.returncode == 0 and "export KRB5CCNAME='FILE:/tmp/krb5cc_" in p.stdout


def test_krb_rejects_bad_identity_names(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, VAULT_TOKEN=h.TOKEN)
    for name in ("../x", ".hidden", "a b", "x;y"):
        p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", name], env)
        assert p.returncode in (1, 2) and p.stdout == "", name
    assert h.calls(shim_env["SHIM_LOG"], "get-kerberos-ticket") == []


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_krb_group_back_and_list(consumer, rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    service = "FILE:/tmp/krb5cc_%s_mu2e_fedcba9876543210" % h.UID
    h.write_cache(krb_root, service, SERVICE_P)
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=service, MU2EDAQ_KRB_PREV=h.OURS,
               MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.TTY)
    r = _run(consumer, rt, ["krb", "--group"], env, tmp_path, "w0")
    assert r.rc == 0, r.err
    assert r.env["KRB5CCNAME"] == h.OURS and r.env["MU2EDAQ_KRB_PREV"] == service
    assert h.read_cache_principal(krb_root, h.OURS) == h.GROUP_P
    kinits = h.calls(shim_env["SHIM_LOG"], "kinit")
    assert [(c["argv"], c["env"]["KRB5CCNAME"]) for c in kinits] == [
        (["-k", "-t", str(home / ".krb5" / "mu2eshift.keytab"), h.GROUP_P], h.OURS)]
    env.update({k: r.env[k] for k in ("KRB5CCNAME", "MU2EDAQ_KRB_PREV")})
    r = _run(consumer, rt, ["krb", "--back"], env, tmp_path, "w1")
    assert r.env["KRB5CCNAME"] == service and r.env["MU2EDAQ_KRB_PREV"] == h.OURS
    env.update({k: r.env[k] for k in ("KRB5CCNAME", "MU2EDAQ_KRB_PREV")})
    r = _run(consumer, rt, ["krb", "--list"], env, tmp_path, "w2")
    assert r.rc == 0 and r.code == ""
    lines = _notes(r)
    assert lines[0].startswith("mu2edaq-identity: current   %s (ours): %s, expires " % (service, SERVICE_P))
    assert lines[1].startswith("mu2edaq-identity: group     %s (ours): %s, expires " % (h.OURS, h.GROUP_P))
    assert lines[1].endswith("(tty %s)" % h.TTY)
    assert lines[2].startswith("mu2edaq-identity: previous  %s (ours): %s" % (h.OURS, h.GROUP_P))


def test_krb_group_on_another_tty_makes_a_new_cache(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS, MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.OTHER_TTY)
    r = _run("bash", rt, ["krb", "--group"], env, tmp_path)
    new = r.env["KRB5CCNAME"]
    assert h.OURS_RE.match(new) and new != h.OURS
    assert r.env["MU2EDAQ_KRB_CC"] == new and r.env["MU2EDAQ_KRB_TTY"] == h.TTY
    assert h.read_cache_principal(tmp_path / "krb", new) == h.GROUP_P


def test_krb_group_without_keytab(rt, tmp_path, shim_env):
    home = h.make_home(tmp_path, keytab=False)
    env = _env(tmp_path, home, shim_env, KRB5CCNAME="FILE:/tmp/krb5cc_%s_mu2e_1111111111111111" % h.UID,
               MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.TTY)
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", "--group"], env)
    assert p.returncode == 1 and p.stdout == ""
    assert re.search(r"krb --group: no keytab .*; nothing changed$", p.stderr.strip())
    h.write_cache(tmp_path / "krb", h.OURS, h.GROUP_P)  # an earlier ticket is still usable
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", "--group"], env)
    assert p.returncode == 0 and "export KRB5CCNAME='%s';" % h.OURS in p.stdout
    assert "keeping the ticket already in %s" % h.OURS in p.stderr


@pytest.mark.slow
def test_krb_group_kinit_is_bounded(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.TTY,
               MU2EDAQ_DOTFILES_KRB_TIMEOUT="1", SHIM_KINIT_SLEEP="4")
    start = time.monotonic()
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", "--group"], env)
    assert time.monotonic() - start < (1 if h.has_timeout1() else 4) + 4
    assert p.returncode == 1
    assert "krb --group: kinit of %s got no answer within 1 s; nothing changed" % h.GROUP_P in p.stderr


def test_krb_back_without_previous(rt, home, tmp_path, shim_env):
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "krb", "--back"], _env(tmp_path, home, shim_env))
    assert p.returncode == 1 and p.stdout == ""
    assert "nothing to go back to" in p.stderr


# --------------------------------------------------------------------------------------------
# --clear of an identity --krb cache (made directly here; the pty tests make it with kinit)
# --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_clear_destroys_the_identity_cache_of_this_tty(consumer, rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    person_cc = "FILE:/tmp/krb5cc_%s_mu2e_aaaaaaaaaaaaaaaa" % h.UID
    h.write_cache(krb_root, person_cc, h.PERSON_P)
    h.write_cache(krb_root, h.OURS, h.GROUP_P)
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=person_cc, MU2EDAQ_IDENTITY_CC=person_cc,
               MU2EDAQ_KRB_PREV=h.OURS, MU2EDAQ_KRB_CC=h.OURS, MU2EDAQ_KRB_TTY=h.TTY,
               MU2EDAQ_PERSON=h.PERSON, MU2EDAQ_PERSON_SRC="mu2e-identity-krb", MU2EDAQ_PERSON_TTY=h.TTY)
    r = _run(consumer, rt, ["identity", "--clear"], env, tmp_path)
    assert r.rc == 0
    assert r.env["KRB5CCNAME"] == h.OURS
    for var in ("MU2EDAQ_IDENTITY_CC", "MU2EDAQ_KRB_PREV") + h.PERSON_VARS:
        assert var not in r.env, var
    assert not h.cache_path(krb_root, person_cc).exists()
    assert h.cache_path(krb_root, h.OURS).exists()
    assert [c["env"]["KRB5CCNAME"] for c in h.calls(shim_env["SHIM_LOG"], "kdestroy")] == [person_cc]


def test_clear_never_destroys_a_cache_bound_to_another_tty(rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    person_cc = "FILE:/tmp/krb5cc_%s_mu2e_aaaaaaaaaaaaaaaa" % h.UID
    h.write_cache(krb_root, person_cc, h.PERSON_P)
    env = _env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS, MU2EDAQ_IDENTITY_CC=person_cc,
               MU2EDAQ_PERSON=h.PERSON, MU2EDAQ_PERSON_TTY=h.OTHER_TTY)
    r = _run("bash", rt, ["identity", "--clear"], env, tmp_path)
    assert "MU2EDAQ_IDENTITY_CC" not in r.env and r.env["KRB5CCNAME"] == h.OURS
    assert h.cache_path(krb_root, person_cc).exists()
    assert h.calls(shim_env["SHIM_LOG"], "kdestroy") == []


def test_identity_needs_a_terminal_for_krb_and_vault_login(rt, home, tmp_path, shim_env):
    env = _env(tmp_path, home, shim_env, A3_TTY="notty", MU2EDAQ_PERSON=h.PERSON, MU2EDAQ_PERSON_TTY="notty")
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "identity", h.PERSON, "--krb"], env)
    assert p.returncode == 1 and p.stdout == ""
    assert p.stderr == "mu2edaq-identity: identity --krb needs a terminal for the password\n"
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "vault-login"], env)
    assert p.returncode == 1 and p.stderr == "mu2edaq-identity: vault-login needs a terminal for the password\n"
    assert h.calls(shim_env["SHIM_LOG"], "kinit") == []


@pytest.mark.parametrize("extra", [{}, {"MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_TTY": h.OTHER_TTY}])
def test_vault_login_needs_a_person_of_this_tty(extra, rt, home, tmp_path, shim_env):
    p = h.run_direct(rt, h.IDENTITY, ["--sh", "vault-login"], _env(tmp_path, home, shim_env, **extra))
    assert p.returncode == 1 and p.stdout == ""
    assert p.stderr == "mu2edaq-identity: vault-login: no person in this shell; run mu2e-identity <user> first\n"


# --------------------------------------------------------------------------------------------
# On a real terminal: identity --krb and vault-login (password from /dev/tty, not under timeout)
# --------------------------------------------------------------------------------------------

def _pty_env(tmp_path, home, shim_env, **extra):
    env = h.base_env(tmp_path, home, shim_env["SHIM_LOG"], extra, tty=None, gkt=True)
    env["SHIM_KINIT_PASSWORD"] = PASSWORD
    env["SHIM_CURL_URL_MAP"] = str(tmp_path / "urlmap")
    answer = tmp_path / "login.json"
    answer.write_text('{"auth":{"client_token":"%s","accessor":"a1"}}\n' % h.TOKEN)
    (tmp_path / "urlmap").write_text("%s/v1/auth/kerberos/login\t%s\t0\n" % (h.VAULT_ADDR, answer))
    for k in ("TERM",):
        env.pop(k, None)
    return env


READY = (None, "echo READY-$((40+2))\n")
SH_RESULT = ('echo "RES:$?:${MU2EDAQ_PERSON-}:${KRB5CCNAME-}:${MU2EDAQ_IDENTITY_CC-}:'
             '${MU2EDAQ_KRB_PREV-unset}:${MU2EDAQ_PERSON_TTY-}:$(tty):${VAULT_TOKEN:+tok}:'
             '${MU2EDAQ_VAULT_TTY-}:END"\n')
# The marker is computed so that the echoed command line itself never matches "GIT-4:".
GIT_RESULT = ('echo "GIT-$((2+2)):${GIT_AUTHOR_NAME-}|${GIT_AUTHOR_EMAIL-}|${GIT_COMMITTER_NAME-}|'
              '${GIT_COMMITTER_EMAIL-}|${MU2EDAQ_PERSON_SRC-}:END"\n')


@pytest.mark.pty
def test_identity_krb_password_on_the_terminal(rt, home, tmp_path, shim_env):
    krb_root = tmp_path / "krb"
    h.write_cache(krb_root, h.OURS, h.GROUP_P)
    env = _pty_env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS, MU2EDAQ_KRB_CC=h.OURS)
    helper = rt / h.IDENTITY
    script = [
        READY,
        (r"READY-42", 'eval "$(%s --sh identity %s --krb)"; %s; %s'
         % (helper, h.PERSON, SH_RESULT.rstrip("\n"), GIT_RESULT)),
        (r"identity --krb: kinit testpersona@FNAL\.GOV into a new private cache", PASSWORD + "\n"),
        (r"GIT-4:.*:END", "exit\n"),
    ]
    t = run_pty("bash", home, script, env=env, timeout=40)
    m = re.search(r"RES:0:([^:]*):(FILE:[^:]*):(FILE:[^:]*):(FILE:[^:]*):([^:]*):([^:]*):", t)
    assert m, t
    person, cc, icc, prev, ptty, real_tty = m.groups()
    assert person == h.PERSON and cc == icc and h.OURS_RE.match(cc) and prev == h.OURS
    assert ptty == real_tty and real_tty.startswith("/dev/")
    # A6 binding: all four git identity variables, as for "identity <user>"
    g = re.search(r"GIT-4:([^|\r\n]*)\|([^|\r\n]*)\|([^|\r\n]*)\|([^|\r\n]*)\|([^:\r\n]*):END", t)
    assert g and g.groups() == ("Test Persona", "testpersona@example.org") * 2 + ("mu2e-identity-krb",), t
    assert h.read_cache_principal(krb_root, cc) == h.PERSON_P
    kinit = h.calls(shim_env["SHIM_LOG"], "kinit")
    assert [(c["argv"], c["env"]["KRB5CCNAME"]) for c in kinit] == [([h.PERSON_P], cc)]
    # --clear in the same terminal: the cache goes, the session cache comes back
    env2 = dict(env, KRB5CCNAME=cc, MU2EDAQ_IDENTITY_CC=cc, MU2EDAQ_KRB_PREV=h.OURS, MU2EDAQ_PERSON=h.PERSON)
    script = [
        READY,
        (r"READY-42", 'export MU2EDAQ_PERSON_TTY=$(tty); eval "$(%s --sh identity --clear)"; %s' % (helper, SH_RESULT)),
        (r"RES:0:.*:END", "exit\n"),
    ]
    t = run_pty("bash", home, script, env=env2, timeout=40)
    assert re.search(r"RES:0::%s::unset:" % re.escape(h.OURS), t), t
    assert not h.cache_path(krb_root, cc).exists()


@pytest.mark.pty
def test_identity_krb_wrong_password_changes_nothing(rt, home, tmp_path, shim_env):
    env = _pty_env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS)
    script = [
        READY,
        (r"READY-42", 'eval "$(%s --sh identity %s --krb)"; %s' % (rt / h.IDENTITY, h.PERSON, SH_RESULT)),
        (r"kinit testpersona@FNAL\.GOV into a new private cache", "wrong-password\n"),
        (r"RES:\d+:.*:END", "exit\n"),
    ]
    t = run_pty("bash", home, script, env=env, timeout=40)
    assert "kinit testpersona@FNAL.GOV failed: identity unchanged" in t
    # "$?" is eval's (the helper's status 1 does not survive eval "$(...)"): the state counts
    assert re.search(r"RES:\d+::%s::unset::" % re.escape(h.OURS), t), t
    assert list((tmp_path / "krb" / "tmp").glob("krb5cc_*_mu2e_*")) == []


@pytest.mark.pty
def test_identity_krb_ctrl_c_at_the_password_prompt(rt, home, tmp_path, shim_env):
    """Ctrl-C at the password prompt: no identity, no cache.

    Two orders are possible and both must end the same way. If kinit gets the SIGINT and dies
    of it, the helper dies with it. If the Ctrl-C lands while bash forks kinit's subshell, bash
    holds SIGINT blocked across the fork: the parent keeps it pending, the new process never sees
    it, and the parent carries on when kinit exits normally (wait-and-cooperative-exit); real MIT
    kinit gives the same order, its prompter catches SIGINT and exits with an error. Then kinit
    reads the next line, fails, and the helper reports "identity unchanged" (seen once in alma9).
    The ":" line after the Ctrl-C is that wrong password in the second case and a no-op command
    in the first."""
    env = _pty_env(tmp_path, home, shim_env, KRB5CCNAME=h.OURS)
    script = [
        READY,
        (r"READY-42", 'eval "$(%s --sh identity %s --krb)"\n' % (rt / h.IDENTITY, h.PERSON)),
        (r"kinit testpersona@FNAL\.GOV into a new private cache", "\x03"),
        (None, ":\n"),
        (None, "echo AFTER-$((1+1)):${MU2EDAQ_PERSON-none}:${KRB5CCNAME-}\n"),
        (r"AFTER-2:none:%s" % re.escape(h.OURS), "exit\n"),
    ]
    run_pty("bash", home, script, env=env, timeout=40)
    assert list((tmp_path / "krb" / "tmp").glob("krb5cc_*_mu2e_*")) == []


@pytest.mark.pty
@pytest.mark.parametrize("kind", ["bash", "tcsh"])
def test_vault_login_on_the_terminal(kind, rt, home, tmp_path, shim_env):
    """mu2e-identity, then mu2e-vault-login: the person's password kinit into a temporary
    cache, SPNEGO login with it, the temporary cache destroyed, the token in the env only."""
    env = _pty_env(tmp_path, home, shim_env)
    helper = rt / h.IDENTITY
    if kind == "bash":
        login = ('eval "$(%s --sh identity %s)"; eval "$(%s --sh vault-login)"; %s'
                 % (helper, h.PERSON, helper, SH_RESULT))
        ready = READY
    else:
        login = ('eval "`%s --csh identity %s`"; eval "`%s --csh vault-login`"; '
                 'echo "RES:${status}:${MU2EDAQ_PERSON}:${VAULT_TOKEN}=:${MU2EDAQ_VAULT_TTY}:`tty`:END"\n'
                 % (helper, h.PERSON, helper))
        ready = (None, "echo READY-`expr 40 + 2`\n")
    script = [
        ready,
        (r"READY-42", login),
        (r"vault-login: kinit testpersona@FNAL\.GOV into a temporary cache", PASSWORD + "\n"),
        (r"RES:0:.*:END", "exit\n"),
    ]
    t = run_pty(kind, home, script, env=env, timeout=40)
    if kind == "bash":
        m = re.search(r"RES:0:testpersona:[^:]*::unset:(/dev/[^:]+):(/dev/[^:]+):tok:(/dev/[^:]+):END", t)
        assert m and m.group(1) == m.group(2) == m.group(3), t
    else:
        m = re.search(r"RES:0:testpersona:%s=:(/dev/[^:]+):(/dev/[^:]+):END" % re.escape(h.TOKEN), t)
        assert m and m.group(1) == m.group(2), t
    log = shim_env["SHIM_LOG"]
    kinit, curl, kdestroy = (h.calls(log, c) for c in ("kinit", "curl", "kdestroy"))
    assert len(kinit) == len(curl) == len(kdestroy) == 1
    tmp_cc = kinit[0]["env"]["KRB5CCNAME"]
    assert h.OURS_RE.match(tmp_cc) and kinit[0]["argv"] == [h.PERSON_P]
    assert curl[0]["env"]["KRB5CCNAME"] == tmp_cc and kdestroy[0]["env"]["KRB5CCNAME"] == tmp_cc
    seq = [c["cmd"] for c in h.calls(log) if c["cmd"] in ("kinit", "curl", "kdestroy")]
    assert seq == ["kinit", "curl", "kdestroy"]
    assert not h.cache_path(tmp_path / "krb", tmp_cc).exists()
    assert not (home / ".vault-token").exists()
    for c in h.calls(log):
        assert h.TOKEN not in " ".join(c["argv"])


class _ShimCalled:
    """An ``expect`` for run_pty that matches once the shim log has a call of ``cmd``.

    run_pty takes a compiled regex as ``expect`` and only uses its ``search(text, pos)`` (whose
    result's ``end()`` becomes the new position) and ``pattern``; this object waits for an
    external event instead of terminal output. It matches at the end of the text seen so far.
    """

    def __init__(self, log, cmd):
        self.log, self.cmd = log, cmd
        self.pattern = "<%s called>" % cmd

    def search(self, text, pos=0):
        if not h.calls(self.log, self.cmd):
            return None
        end = len(text)

        class _M:
            def end(self):
                return end
        return _M()


@pytest.mark.pty
def test_vault_login_ctrl_c_during_the_login_still_destroys_the_ticket(rt, home, tmp_path, shim_env):
    """Ctrl-C while the SPNEGO login runs: no token, and the person's temporary cache is still
    destroyed (the helper ignores INT between the kinit and the kdestroy)."""
    env = _pty_env(tmp_path, home, shim_env, SHIM_CURL_SLEEP="3")
    helper = rt / h.IDENTITY
    log = shim_env["SHIM_LOG"]
    script = [
        READY,
        (r"READY-42", 'eval "$(%s --sh identity %s)"; eval "$(%s --sh vault-login)"\n'
         % (helper, h.PERSON, helper)),
        (r"vault-login: kinit testpersona@FNAL\.GOV into a temporary cache", PASSWORD + "\n"),
        (_ShimCalled(log, "curl"), "\x03", 15),
        (None, "sleep 5; echo AFTER-$((1+1)):${VAULT_TOKEN-none}\n"),
        (r"AFTER-2:none", "exit\n", 20),
    ]
    run_pty("bash", home, script, env=env, timeout=45)
    kinit = h.calls(log, "kinit")
    assert len(kinit) == 1 and len(h.calls(log, "curl")) == 1
    tmp_cc = kinit[0]["env"]["KRB5CCNAME"]
    assert h.read_cache_principal(tmp_path / "krb", tmp_cc) is None, "the temporary cache must be destroyed"
    assert [c["env"]["KRB5CCNAME"] for c in h.calls(log, "kdestroy")] == [tmp_cc]
    assert not (home / ".vault-token").exists()
