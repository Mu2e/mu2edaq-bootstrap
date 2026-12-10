"""Stream A3: runtime/lib/krb.sh functions (INTERFACES 6 and 10), run directly in every POSIX
shell flavour (/bin/sh, dash, bash --posix), plus the hermeticity check of the whole A3 suite:
helpers run with a fake uid never create /tmp/krb5cc_<uid>* in the real /tmp and never touch
the real HOME.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell


def _shells():
    shells = [("sh", ["/bin/sh"]), ("bash-posix", [h.find_bash()[0], "--posix"])]
    if h.find_dash():
        shells.append(("dash", [h.find_dash()]))
    return shells


SHELLS = _shells()


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    return h.make_rt(tmp_path_factory.mktemp("a3rt"))


def _lib(shell, rt, body, env, timeout=60):
    script = ('. %s/lib/common.sh; . %s/lib/emit.sh; . %s/lib/krb.sh; DF_RT=%s; df_load_config\n%s'
              % (h.sq(rt), h.sq(rt), h.sq(rt), h.sq(rt), body))
    p = subprocess.run(shell + ["-c", script], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=timeout)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


@pytest.fixture
def env(tmp_path, shim_env):
    home = h.make_home(tmp_path)
    return h.base_env(tmp_path, home, shim_env["SHIM_LOG"])


CLASS_CASES = [
    ("", "shared"), ("KCM:", "shared"), ("FILE:/tmp/krb5cc_55438", "shared"), ("/tmp/krb5cc_55438", "shared"),
    ("KCM:55438", "shared"), ("KEYRING:persistent:55438", "shared"),
    ("FILE:/tmp/krb5cc_55438_AbC123", "delegated"), ("FILE:/tmp/krb5cc_55438_zzzzzz", "delegated"),
    ("FILE:/tmp/krb5cc_55438_AbC12", "other"), ("FILE:/tmp/krb5cc_55438_AbC1234", "delegated"),
    # sshd's real name on EL9/EL10 (OpenSSH's 10-X template, glibc fills the last 6; live mu2e-mc1-cr-04)
    ("FILE:/tmp/krb5cc_55438_XXXX43y1Bv", "delegated"), ("FILE:/tmp/krb5cc_55438_" + "a" * 16, "delegated"),
    ("FILE:/tmp/krb5cc_55438_" + "a" * 17, "other"), ("FILE:/tmp/krb5cc_55438_XXXX43y1B-", "other"),
    ("FILE:/tmp/krb5cc_55438_Ab_123", "other"), ("FILE:/tmp/krb5cc_55438_Ab-123", "other"),
    ("/tmp/krb5cc_55438_AbC123", "other"),
    ("FILE:/tmp/krb5cc_55438_mu2e_0123456789abcdef", "ours"), ("FILE:/tmp/krb5cc_55438_mu2e_", "ours"),
    ("FILE:/tmp/krb5cc_55438_mu2e_x", "ours"), ("FILE:/tmp/krb5cc_1000_mu2e_0123456789abcdef", "other"),
    ("FILE:/tmp/krb5cc_1000", "other"), ("FILE:/tmp/krb5cc_554380", "other"), ("KCM:554380", "other"),
    ("KCM:55438:", "other"), ("KCM:55438:abc", "other"), ("KEYRING:persistent:55438:x", "other"),
    ("KEYRING:session:55438", "other"), ("DIR:/run/user/55438/krb5cc", "other"), ("MEMORY:x", "other"),
    ("FILE:/var/tmp/krb5cc_55438", "other"),
]


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_cc_class_table(shell, rt, env):
    body = "".join('printf "%%s|%%s\\n" %s "$(df_cc_class %s 55438)"\n' % (h.sq(c), h.sq(c)) for c, _ in CLASS_CASES)
    body += ('SSH_CONNECTION="1 2 3 4"; printf "ssh|%s\\n" "$(df_cc_class KCM:55438:abc 55438)"\n'
             'printf "nouid|%s\\n" "$(df_cc_class FILE:/tmp/krb5cc_55438 "")"\n'
             'printf "baduid|%s\\n" "$(df_cc_class FILE:/tmp/krb5cc_55438 5x)"\n')
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == ""
    got = dict(l.split("|", 1) for l in out.splitlines())
    for cc, want in CLASS_CASES:
        assert got[cc] == want == h.cc_class(cc), cc
    assert got["ssh"] == "delegated" == h.cc_class("KCM:55438:abc", ssh_connection=True)
    assert got["nouid"] == got["baduid"] == "other"


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_cc_principal(shell, rt, env, tmp_path, shim_env):
    krb = tmp_path / "krb"
    h.write_cache(krb, h.DELEGATED, h.PERSON_P)
    h.write_cache(krb, h.SHARED, h.GROUP_P)
    heimdal = tmp_path / "heimdal.txt"
    heimdal.write_text("Credentials cache: API:ABC\n        Principal: %s\n\n  Issued  Expires  Principal\n" % h.PERSON_P)
    lines = [
        'p=$(df_cc_principal %s); printf "1|%%s|%%s\\n" "$p" "$?"' % h.DELEGATED,
        'printf "2|%s\\n" "$(df_cc_principal "")"',
        'p=$(df_cc_principal FILE:/tmp/krb5cc_55438_nosuch); printf "3|%s|%s\\n" "$p" "$?"',
        'printf "4|%%s\\n" "$(SHIM_KLIST_STDOUT_FILE=%s; export SHIM_KLIST_STDOUT_FILE; df_cc_principal KCM:)"'
        % h.sq(heimdal),
    ]
    body = "\n".join(lines) + "\n"
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == ""
    lines = out.splitlines()
    assert lines[0] == "1|%s|0" % h.PERSON_P
    assert lines[1] == "2|%s" % h.GROUP_P          # "" is the default cache, reached with KRB5CCNAME unset
    assert lines[2] == "3||1"
    assert lines[3] == "4|%s" % h.PERSON_P         # Heimdal's listing
    klists = h.calls(shim_env["SHIM_LOG"], "klist")
    assert [c["env"]["KRB5CCNAME"] for c in klists[:3]] == [h.DELEGATED, None, "FILE:/tmp/krb5cc_55438_nosuch"]
    assert all(c["argv"] == [] for c in klists)


@pytest.mark.slow
def test_cc_principal_is_bounded(rt, env):
    env = dict(env, SHIM_KLIST_SLEEP="5", MU2EDAQ_DOTFILES_KRB_TIMEOUT="1")
    import time
    t0 = time.monotonic()
    rc, out, err = _lib(["/bin/sh"], rt, 'df_cc_principal %s; echo "rc=$?"' % h.DELEGATED, env)
    # Contract 1.4: a cache that did not answer is status 124 (the session leaves it alone).
    assert out == "rc=124\n" and err == "", out
    assert time.monotonic() - t0 < (1 if h.has_timeout1() else 5) + 4


PERSON_CASES = [
    ("testpersona@FNAL.GOV", True), ("a@FNAL.GOV", True), ("first.last-2@FNAL.GOV", True), ("_x@FNAL.GOV", True),
    ("mu2eshift@FNAL.GOV", False), ("mu2edaq@FNAL.GOV", False), ("mu2ecr03@FNAL.GOV", False),
    ("mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV", False), ("host/x.fnal.gov@FNAL.GOV", False),
    ("testpersona@fnal.gov", False), ("testpersona@OTHER.ORG", False), ("testpersona", False), ("", False),
    ("@FNAL.GOV", False), ("-x@FNAL.GOV", False), (".x@FNAL.GOV", False), ("a b@FNAL.GOV", False),
    ("a@b@FNAL.GOV", False), ("x" * 65 + "@FNAL.GOV", False),
]


COLL = "KEYRING:persistent:" + h.UID


@pytest.mark.parametrize("year4", ["", "1"], ids=["yy", "yyyy"])
@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_cc_collection_ticket(shell, year4, rt, env, tmp_path):
    """df_cc_collection_ticket reads klist -f (MIT time stamps in both year formats): the forwarded
    flag, the start time against the window, the collection forms of the cache name."""
    env = dict(env, SHIM_KRB5_DEFAULT_CC=COLL, SHIM_KLIST_YEAR4=year4)
    krb_root = tmp_path / "krb"

    def run(cc, window=None, uid=h.UID):
        e = dict(env)
        if window:
            e["MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW"] = window
        body = "df_cc_collection_ticket %s %s; echo \"rc=$? p=$df_cc_coll_principal\"" % (h.sq(cc), h.sq(uid))
        rc, out, err = _lib(shell[1], rt, body, e)
        assert rc == 0, err
        return out.strip()

    ok = "rc=0 p=" + h.PERSON_P
    h.write_cache(krb_root, COLL, h.PERSON_P, flags="fFRIA", age=3)
    for cc in ("", COLL, COLL + ":" + h.UID, "KEYRING:persistent:%s:x" % h.UID):
        assert run(cc) == ok, cc
    # not a collection form: a FILE cache, another uid's keyring, a KCM subsidiary of another uid
    for cc in ("FILE:/tmp/krb5cc_" + h.UID, "KEYRING:persistent:1000", "KCM:1000", COLL.replace("persistent", "session")):
        assert run(cc).startswith("rc=1"), cc
    assert run("", uid="") .startswith("rc=1") and run("", uid="x1").startswith("rc=1")
    # flags: f is the forwarded flag; F (forwardable) is not
    for flags, want in (("FRIA", 1), ("fFRIA", 0), ("f", 0), ("FfI", 0), ("PRIA", 1), ("", 1)):
        h.write_cache(krb_root, COLL, h.PERSON_P, flags=flags, age=3)
        assert run("").startswith("rc=%d" % want), flags
    # age: no check by default (0); with a window > 0 at most that old and at most 60 s ahead
    for age, window, want in ((119, None, 0), (200, None, 0), (1300, None, 0), (-300, None, 0), (200, "0", 0),
                              (3, "junk", 0), (119, "120", 0), (200, "120", 1), (200, "300", 0), (-30, "120", 0),
                              (-300, "120", 1)):
        h.write_cache(krb_root, COLL, h.PERSON_P, flags="fFRIA", age=age)
        assert run("", window).startswith("rc=%d" % want), (age, window)
    # no cache, or the default cache is not a collection
    h.cache_path(krb_root, COLL).unlink()
    assert run("").startswith("rc=1")
    h.write_cache(krb_root, h.SHARED, h.PERSON_P, flags="fFRIA", age=3)
    env["SHIM_KRB5_DEFAULT_CC"] = h.SHARED
    assert run("").startswith("rc=1")


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_is_person(shell, rt, env):
    body = "".join('df_is_person %s && echo "yes" || echo "no"\n' % h.sq(p) for p, _ in PERSON_CASES)
    body += 'MU2EDAQ_DOTFILES_KRB_REALM=EXAMPLE.ORG; df_is_person x@EXAMPLE.ORG && echo realm-yes\n'
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == ""
    assert out.splitlines() == ["yes" if want else "no" for _, want in PERSON_CASES] + ["realm-yes"]


def test_is_person_fails_closed_without_accounts_table(tmp_path, env):
    rt = h.make_rt(tmp_path / "x")
    (rt / "generated" / "accounts.tsv").unlink()
    rc, out, _ = _lib(["/bin/sh"], rt, 'df_is_person testpersona@FNAL.GOV && echo yes || echo no', env)
    assert out == "no\n"


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_keytab_for(shell, tmp_path, env):
    home = Path(env["HOME"])
    kt = home / ".krb5"
    rt = h.make_rt(tmp_path / "x", accounts="mu2ecalo\tsubsystem\tmu2edaq\tmgr\nmu2eshift\tshifter\t-\tmgr\n")
    h.write_keytab(kt / "mu2edaq.keytab", ["host/x.fnal.gov@OTHER.ORG", "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV"])
    body = ("df_keytab_for mu2eshift; echo \"rc=$?\"\n"          # own keytab
            "df_keytab_for mu2ecalo; echo \"rc=$?\"\n"           # accounts.tsv keytab column -> mu2edaq
            "df_keytab_for mu2eother; echo \"rc=$?\"\n"          # no row, no own keytab -> fallback
            "MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB=none; df_keytab_for mu2eother; echo \"rc=$? $_df_kt_why\"\n"
            "MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB=%s; df_keytab_for mu2eother; echo \"rc=$?\"\n"
            "MU2EDAQ_DOTFILES_KRB_PRINCIPAL=forced@FNAL.GOV; df_keytab_for mu2eshift; echo \"rc=$?\"\n"
            "unset MU2EDAQ_DOTFILES_KRB_PRINCIPAL; MU2EDAQ_DOTFILES_KRB_REALM=NOWHERE.ORG; "
            "df_keytab_for mu2eshift; echo \"rc=$? $_df_kt_why\"\n"
            "df_keytab_for 'bad/name'; echo \"rc=$? $_df_kt_why\"\n" % h.sq(kt / "mu2edaq.keytab"))
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == ""
    assert out.splitlines() == [
        str(kt / "mu2eshift.keytab"), h.GROUP_P, "rc=0",
        str(kt / "mu2edaq.keytab"), "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV", "rc=0",
        str(kt / "mu2edaq.keytab"), "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV", "rc=0",
        "rc=1 no keytab %s/mu2eother.keytab (fallback disabled)" % kt,
        str(kt / "mu2edaq.keytab"), "mu2edaq/mu2edaq/mu2e.fnal.gov@FNAL.GOV", "rc=0",
        str(kt / "mu2eshift.keytab"), "forced@FNAL.GOV", "rc=0",
        "rc=1 no principal @NOWHERE.ORG in keytab %s/mu2eshift.keytab" % kt,
        "rc=1 invalid account name 'bad/name'",
    ]


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_new_private_cc(shell, rt, env):
    rc, out, err = _lib(shell[1], rt, 'i=0; while [ $i -lt 20 ]; do df_new_private_cc 55438; i=$((i+1)); done\n'
                                      'df_new_private_cc "" || echo bad1; df_new_private_cc 1x || echo bad2\n', env)
    assert rc == 0 and err == ""
    lines = out.splitlines()
    names = lines[:20]
    assert all(h.OURS_RE.match(n) for n in names), names
    assert len(set(names)) == 20
    assert lines[20:] == ["bad1", "bad2"]
    assert h.tmp_krb5cc_leftovers() == []


def test_new_private_cc_without_urandom_still_gives_16_hex(rt, env, tmp_path):
    """No od (PATH without it): the pid/time fallback still yields a well-formed name."""
    bindir = tmp_path / "noodbin"
    bindir.mkdir()
    for tool in ("date", "printf"):
        src = "/bin/" + tool if os.path.exists("/bin/" + tool) else "/usr/bin/" + tool
        if os.path.exists(src):
            os.symlink(src, str(bindir / tool))
    env = dict(env, PATH=str(bindir))
    script = ". %s/lib/krb.sh; df_new_private_cc 55438" % h.sq(rt)
    p = subprocess.run(["/bin/sh", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert h.OURS_RE.match(p.stdout.decode().strip()), (p.stdout, p.stderr)


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_identity_emit_and_tokens(shell, rt, env):
    body = ("df_emit_init sh; df_identity_emit testpersona krb5-login /dev/pts/3; echo \"rc=$?\"\n"
            "df_identity_emit 'bad name' x y; echo \"rc=$?\"\n"
            "for t in s.abc hvs.CAES_x-y+z/w= '' '-x' 'a b' \"a'b\" 'a\"b' 'a\\b'; do\n"
            "  df_valid_token \"$t\" && echo \"tok-yes\" || echo \"tok-no\"; done\n")
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == ""
    home = env["HOME"]
    # Contract 1.4: the tty marker is paired with the terminal session where /proc tells it.
    lines = out.splitlines()
    sess = [l for l in lines if l.startswith("export MU2EDAQ_TTY_SESSION=")]
    assert len(sess) == (1 if os.path.isfile("/proc/self/stat") else 0), lines
    assert [l for l in lines if l not in sess] == [
        "export MU2EDAQ_PERSON='testpersona';", "export MU2EDAQ_PERSON_SRC='krb5-login';",
        "export MU2EDAQ_PERSON_TTY='/dev/pts/3';", "export GIT_AUTHOR_NAME='Test Persona';",
        "export GIT_AUTHOR_EMAIL='testpersona@example.org';", "export GIT_COMMITTER_NAME='Test Persona';",
        "export GIT_COMMITTER_EMAIL='testpersona@example.org';",
        "export GIT_SSH_COMMAND='ssh -i %s/.ssh/id_testpersona_ed25519 -o IdentitiesOnly=yes';" % home,
        "rc=0", "rc=1", "tok-yes", "tok-yes", "tok-no", "tok-no", "tok-no", "tok-no", "tok-no", "tok-no"]


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_person_lookup_ignores_fields_csh_cannot_quote(shell, env, tmp_path):
    """A people.tsv field with ' ! \\ ` or $ (refused by the renderer; a hand edit) is ignored in
    every shell, so the identity is the same in sh and csh and lib/emit.sh can never drop one of
    the four GIT_* variables; df_person_bad names what was ignored."""
    rt = h.make_rt(tmp_path, people="a\tAnn A\ta@example.org\nb\tB'b\tb@example.org\n"
                                    "c\tC c\tc!@example.org\nd\t$d\t`d`@example.org\ne\tE\\e\t-\n")
    body = ('for u in a b c d e f; do df_person_lookup "$u"; '
            'printf "%s|%s|%s|%s\\n" "$u" "$df_person_name" "$df_person_email" "$df_person_bad"; done\n')
    rc, out, err = _lib(shell[1], rt, body, env)
    assert rc == 0 and err == "", err
    assert out.splitlines() == [
        "a|Ann A|a@example.org|", "b|b|b@example.org|name", "c|C c|c@fnal.gov|email",
        "d|d|d@fnal.gov|name and email", "e|e|e@fnal.gov|name", "f|f|f@fnal.gov|"]


def test_spnego_token_parsing(rt, env, tmp_path):
    """client_token is taken from the login answer without any fork, and checked."""
    cases = [
        ('{"auth":{"client_token":"s.OK123","accessor":"x"}}', "ok s.OK123"),
        ('{"auth": {"client_token" : "hvs.A-b_c+d/e=", "x": 1}}', "ok hvs.A-b_c+d/e="),
        ('{\n  "auth": {\n    "client_token": "s.multi"\n  }\n}', "ok s.multi"),
        ('{"auth":{"client_token":"bad token"}}', "fail"),
        ('{"auth":{"client_token":"x\'y"}}', "fail"),
        ('{"auth":{"client_token":""}}', "fail"),
        ('{"auth":null,"errors":["permission denied"]}', "fail"),
        ("not json", "fail"),
    ]
    for i, (body, want) in enumerate(cases):
        f = tmp_path / ("ans%d.json" % i)
        f.write_text(body + "\n")
        urlmap = tmp_path / ("map%d" % i)
        urlmap.write_text("https://v.test/v1/auth/kerberos/login\t%s\t0\n" % f)
        e = dict(env, SHIM_CURL_URL_MAP=str(urlmap))
        rc, out, err = _lib(["/bin/sh"], rt, 'if df_vault_spnego "" https://v.test/v1/auth/kerberos/login 3; '
                                            'then echo "ok $df_vault_token"; else echo fail; echo "$df_vault_why" >&2; fi', e)
        assert out.strip() == want, (body, out, err)
    e = dict(env)
    rc, out, err = _lib(["/bin/sh"], rt, 'df_vault_spnego "" ftp://x 3 || echo "$df_vault_why"', e)
    assert out == "the Vault URL 'ftp://x' is not http(s)\n"


def test_hermetic_nothing_in_the_real_tmp_or_home(tmp_path, shim_env):
    """A mix of helper runs with a fake uid of its own leaves nothing in the real /tmp and
    nothing in the real HOME (no ~/.vault-token, no ~/.mu2edaq change)."""
    uid = "59871"
    real_home = Path(os.path.expanduser("~"))
    watched = [real_home / n for n in (".vault-token", ".mu2edaq", ".krb5", ".ssh", ".gitconfig", ".k5login")]

    def snapshot():
        out = {}
        for p in watched:
            try:
                st = p.stat()
                out[str(p)] = (st.st_mtime_ns, st.st_size)
            except OSError:
                out[str(p)] = None
        return out

    before_home = snapshot()
    before_tmp = h.tmp_krb5cc_leftovers(uid)
    rt = h.make_rt(tmp_path / "rt")
    home = h.make_home(tmp_path)
    f = home / ".mu2edaq" / "secrets.env"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("A=1\n")
    os.chmod(str(f), 0o600)
    krb = tmp_path / "krb"
    delegated = "FILE:/tmp/krb5cc_%s_AbC123" % uid
    h.write_cache(krb, delegated, h.PERSON_P)
    answer = tmp_path / "a.json"
    answer.write_text('{"auth":{"client_token":"%s"}}\n' % h.TOKEN)
    (tmp_path / "urlmap").write_text("%s/v1/auth/kerberos/login\t%s\t0\n" % (h.VAULT_ADDR, answer))
    env = h.base_env(tmp_path, home, shim_env["SHIM_LOG"],
                     {"SHIM_ID_UID": uid, "KRB5CCNAME": delegated, "MU2EDAQ_DOTFILES_VAULT_LOGIN": "on",
                      "SHIM_CURL_URL_MAP": str(tmp_path / "urlmap")}, gkt=True)
    r = h.run_helper("bash", rt, h.SESSION, ["--sh", "--login"], env, tmp_path / "w1")
    assert r.rc == 0 and r.env["VAULT_TOKEN"] == h.TOKEN
    env.update({k: r.env[k] for k in h.KRB_VARS + h.PERSON_VARS + ("VAULT_TOKEN", "BAO_TOKEN", "MU2EDAQ_VAULT_TTY")})
    for args in (["--sh", "krb", "mu2edaq"], ["--sh", "krb", "--group"], ["--sh", "whoami"],
                 ["--sh", "identity", h.PERSON_B], ["--sh", "identity", "--clear"]):
        h.run_helper("dash", rt, h.IDENTITY, args, env, tmp_path / "w2")
    h.run_helper("tcsh", rt, h.SECRETS, ["--csh"], env, tmp_path / "w3")
    h.run_helper("bash", rt, h.DOTENV, ["--sh", str(home / ".mu2edaq" / "dotfiles.env")], env, tmp_path / "w4")
    assert h.tmp_krb5cc_leftovers(uid) == before_tmp == []
    assert snapshot() == before_home
    assert not (home / ".vault-token").exists()
    # every cache the helpers touched was under the private Kerberos root
    made = sorted(p.name for p in (krb / "tmp").iterdir())
    assert made and all(n.startswith("krb5cc_%s_mu2e_" % uid) for n in made), made


# The live layout of MIT klist -f on AlmaLinux 10.3 (mu2e-mc1-worker-17, 2026-12-10, LC_ALL=C, after ssh -K):
# a two-digit year, no "renew until", the flags alone on the next line. The start time there was 21 min old.
LIVE_EL10_KLIST = """Ticket cache: KEYRING:persistent:%(uid)s:%(uid)s
Default principal: %(p)s

Valid starting     Expires            Service principal
12/10/26 07:31:50  12/11/26 09:30:16  krbtgt/FNAL.GOV@FNAL.GOV
\tFlags: FfAT
"""


@pytest.mark.parametrize("shell", SHELLS, ids=[s[0] for s in SHELLS])
def test_cc_collection_ticket_live_el10_layout(shell, rt, env, tmp_path):
    """The exact klist -f output of a fresh ssh -K login on mu2e-mc1-worker-17: captured with the default (no age
    check); with a 120 s window the old start time is refused."""
    bin_dir = tmp_path / "livebin"
    bin_dir.mkdir()
    text = LIVE_EL10_KLIST % {"uid": h.UID, "p": h.PERSON_P}
    (bin_dir / "klist").write_text("#!/bin/sh\nprintf '%s' " + h.sq(text.replace("\\t", "\t")) + "\n")
    (bin_dir / "klist").chmod(0o755)
    e = dict(env, PATH="%s:%s" % (bin_dir, env["PATH"]))
    body = "df_cc_collection_ticket '' %s; echo \"rc=$? p=$df_cc_coll_principal\"" % h.sq(h.UID)
    rc, out, err = _lib(shell[1], rt, body, e)
    assert rc == 0 and out.strip() == "rc=0 p=" + h.PERSON_P, (out, err)
    rc, out, err = _lib(shell[1], rt, body, dict(e, MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW="120"))
    assert rc == 0 and out.strip().startswith("rc=1"), (out, err)
