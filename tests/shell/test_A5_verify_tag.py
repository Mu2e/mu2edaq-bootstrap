"""Stream A5: runtime/libexec/mu2edaq-verify-tag and lib/trust.sh df_verify_tag.

INTERFACES 11 rules 1-5 and DESIGN B.14 item 11 (verifier fixtures): unsigned, lightweight,
unpinned key, unknown key, expired key, revoked key, expired signature, bad signature, tag-name
mismatch, VERSION mismatch, a good tag, and key rotation through a pinned key. Plus: the private
GNUPGHOME (0700, exact gpg.conf, no keyboxd, no daemons), isolation from the user's and the
clone's git configuration, bounded gpg calls, and the command line.

Every key and tag is created at test time (tests/fixtures/A5/a5_helpers.py); the real release
key is never used.
"""

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402
from helpers.shims import read_shim_log  # noqa: E402

pytestmark = [
    pytest.mark.shell,
    pytest.mark.skipif(bool(a5.missing_tools("gpg", "git")), reason="gpg and git are needed"),
]

VERIFY = a5.LIBEXEC / "mu2edaq-verify-tag"
GPG_CONF = ("# Managed by mu2edaq-bootstrap (runtime/lib/trust.sh). Rewritten before each use.\n"
            "batch\nno-tty\nno-autostart\nno-auto-key-retrieve\ntrust-model always\n")


@pytest.fixture(scope="module")
def keys():
    kr = a5.make_signers()
    # S: valid since 2020 and never expiring, used to make an expired signature.
    kr.generate("S", faked_time="20200101T000000")
    yield kr.signers
    kr.close()


@pytest.fixture
def rel(tmp_path):
    return a5.ReleaseRepo(tmp_path / "rel")


def pinfile(tmp_path, *signers, name="pinned.fpr"):
    path = tmp_path / name
    path.write_text("# pinned\n" + "".join(s.fpr + "\n" for s in signers))
    return path


def keyfile(tmp_path, text, name="keys.asc"):
    path = tmp_path / name
    path.write_text(text)
    return path


def verify(tmp_path, clone, tag, pinned, keyfiles=(), shell=None, home=None, args=(), **extra):
    home = home or tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    log = tmp_path / "shim.log"
    if not log.exists():
        log.write_text("")
    env = a5.helper_env(home, log, tmpdir=tmp_path / "tmpdir", **extra)
    argv = list(shell or []) + [VERIFY, clone, tag, "--pinned", pinned]
    for k in keyfiles:
        argv += ["--keys", k]
    return a5.run(argv + list(args), env)


# Contract 1.4 (OD-4): an environment reason is exit 4, a trust reason exit 6.
ENV_REASONS = ("timeout", "no-clone", "no-git", "no-gpg", "no-pinned", "no-tag", "no-commit", "gnupg-init")


def _ok(stdout):
    """The fingerprint of an "ok <fpr> <tag object> <commit>" answer (contract 1.4), else the
    raw output (so a comparison shows it)."""
    m = re.match(r"^ok ([0-9A-F]{40}|[0-9A-F]{64}) [0-9a-f]{40} [0-9a-f]{40}\n$", stdout)
    return m.group(1) if m else stdout


def assert_reject(res, reason):
    assert res.returncode == (4 if reason in ENV_REASONS else 6), (res.returncode, res.stdout, res.stderr)
    assert res.stdout == "reject %s\n" % reason, (res.stdout, res.stderr)
    assert "rejected (%s)" % reason in res.stderr


def option_lines(path):
    """The option lines of a GnuPG configuration file (comments and blank lines dropped)."""
    return [l.strip() for l in path.read_text().splitlines() if l.strip() and not l.strip().startswith("#")]


def no_leftovers(tmp_path):
    tmpdir = tmp_path / "tmpdir"
    return [] if not tmpdir.exists() else sorted(p.name for p in tmpdir.iterdir())


# ---------------------------------------------------------------------------------------------
# The good tag
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("shell", a5.POSIX_SHELLS, ids=a5.POSIX_IDS)
def test_good_tag_is_accepted(tmp_path, rel, keys, shell):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub, fprs=[a.fpr])
    rel.tag("v1.1.0", c, signer=a)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), shell=shell[1])
    assert (res.returncode, _ok(res.stdout), res.stderr) == (0, a.fpr, "")
    # The answer names the objects it verified: the install archives exactly that commit.
    obj = subprocess.run(["git", "-C", str(rel.work), "rev-parse", "refs/tags/v1.1.0", "v1.1.0^{commit}"],
                         stdout=subprocess.PIPE, check=True).stdout.decode().split()
    assert res.stdout.split()[2:] == obj
    assert no_leftovers(tmp_path) == []


def test_gnupg_home_is_private_and_daemon_free(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    home = tmp_path / "home"
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), home=home)
    assert res.returncode == 0, res.stderr
    gh = home / ".mu2edaq" / "gnupg"
    assert stat.S_IMODE(gh.stat().st_mode) == 0o700
    assert (gh / "gpg.conf").read_text() == GPG_CONF
    assert stat.S_IMODE((gh / "gpg.conf").stat().st_mode) == 0o600
    assert option_lines(gh / "common.conf") == []
    assert (gh / "trustdb.gpg").is_file()
    # no-autostart: no agent, dirmngr or keyboxd socket, no keyboxd database
    assert sorted(p.name for p in gh.iterdir() if p.name.startswith("S.")) == []
    assert not (gh / "public-keys.d").exists()
    # every gpg call used the private home; git ran isolated
    gpg_calls = read_shim_log(tmp_path / "shim.log", cmd="gpg")
    assert gpg_calls, "gpg was not called through the shim"
    for rec in gpg_calls:
        assert rec["env"]["GNUPGHOME"] == str(gh), rec
    verify_calls = [r for r in gpg_calls if "--verify" in r["argv"]]
    assert len(verify_calls) == 1
    assert verify_calls[0]["env"]["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert verify_calls[0]["env"]["GIT_CONFIG_NOSYSTEM"] == "1"


def test_gnupg_home_is_repaired(tmp_path, rel, keys):
    """A pre-existing home with a wide mode, a hostile gpg.conf and use-keyboxd is rewritten."""
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    home = tmp_path / "home"
    gh = home / ".mu2edaq" / "gnupg"
    gh.mkdir(parents=True)
    os.chmod(str(gh), 0o755)
    (gh / "gpg.conf").write_text("auto-key-retrieve\nkeyserver hkps://keys.example.invalid\n")
    (gh / "common.conf").write_text("use-keyboxd\n")
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), home=home)
    assert (res.returncode, _ok(res.stdout)) == (0, a.fpr), res.stderr
    assert stat.S_IMODE(gh.stat().st_mode) == 0o700
    assert (gh / "gpg.conf").read_text() == GPG_CONF
    assert option_lines(gh / "common.conf") == []


def test_home_option_and_df_home(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    other = tmp_path / "other"
    other.mkdir()
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), args=["--home", str(other)])
    assert res.returncode == 0, res.stderr
    assert (other / ".mu2edaq" / "gnupg" / "gpg.conf").is_file()
    assert not (tmp_path / "home" / ".mu2edaq" / "gnupg").exists()
    third = tmp_path / "third"
    third.mkdir()
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), DF_HOME=str(third))
    assert res.returncode == 0, res.stderr
    assert (third / ".mu2edaq" / "gnupg" / "trustdb.gpg").is_file()


def test_keys_from_key_files_only(tmp_path, rel, keys):
    """A candidate without keys/release-signers.asc verifies with a --keys file; a missing
    --keys file is skipped."""
    a = keys["A"]
    c = rel.commit("1.1.0")
    rel.tag("v1.1.0", c, signer=a)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a),
                 keyfiles=[tmp_path / "absent.asc", keyfile(tmp_path, a.pub)])
    assert (res.returncode, _ok(res.stdout)) == (0, a.fpr), res.stderr


def test_pinned_list_format(tmp_path, rel, keys):
    """Fingerprints may be lower case or grouped with blanks; comments and junk lines are
    ignored; a CRLF file works."""
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    grouped = " ".join(a.fpr[i:i + 4] for i in range(0, 40, 4)).lower()
    pinned = tmp_path / "pinned.fpr"
    pinned.write_bytes(("# comment\r\nnot-a-fingerprint\r\n%s  # the release key\r\n\r\n" % grouped).encode())
    res = verify(tmp_path, rel.work, "v1.1.0", pinned)
    assert (res.returncode, _ok(res.stdout)) == (0, a.fpr), res.stderr


# ---------------------------------------------------------------------------------------------
# Rejections (rules 1-5)
# ---------------------------------------------------------------------------------------------
def test_unsigned_annotated_tag(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "unsigned")


def test_ssh_signature_is_not_accepted(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signature="-----BEGIN SSH SIGNATURE-----\nU1NIU0lH\n-----END SSH SIGNATURE-----\n")
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "unsigned")


def test_lightweight_tag(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.lightweight("v1.1.0", c)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "lightweight")


@pytest.mark.parametrize("tag", ["v1.1", "v1.1.0-rc1", "V1.1.0", "1.1.0", "v1.1.0.1", "t01.01.00", ""])
def test_not_a_strict_tag_name(tmp_path, rel, keys, tag):
    a = keys["A"]
    rel.commit("1.1.0", keys=a.pub)
    assert_reject(verify(tmp_path, rel.work, tag, pinfile(tmp_path, a)), "not-strict-tag")


def test_unpinned_key(tmp_path, rel, keys):
    """Signed by C, whose public key is available, but only A is pinned."""
    a, c_key = keys["A"], keys["C"]
    c = rel.commit("1.1.0", keys=a.pub + c_key.pub)
    rel.tag("v1.1.0", c, signer=c_key)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a))
    assert_reject(res, "unpinned")
    assert c_key.fpr in res.stderr


def test_unknown_key(tmp_path, rel, keys):
    """Signed by C, whose public key is nowhere: NO_PUBKEY."""
    a, c_key = keys["A"], keys["C"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=c_key)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a, c_key)), "no-pubkey")


def test_expired_key(tmp_path, rel, keys):
    """X was valid from 2020-01-01 to 2020-01-03 and signed on 2020-01-02: EXPKEYSIG, even
    though X is pinned and the signature itself is good."""
    x = keys["X"]
    c = rel.commit("1.1.0", keys=x.pub)
    rel.tag("v1.1.0", c, signer=x, faked_time="20200102T000000")
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, x)), "expired-key")


def test_revoked_key_via_key_file(tmp_path, rel, keys):
    """R is pinned and signed the tag, but its revocation certificate is imported: REVKEYSIG."""
    r = keys["R"]
    c = rel.commit("1.1.0", keys=r.pub)
    rel.tag("v1.1.0", c, signer=r)
    pinned = pinfile(tmp_path, r)
    assert (_ok(verify(tmp_path, rel.work, "v1.1.0", pinned).stdout) == r.fpr)
    res = verify(tmp_path, rel.work, "v1.1.0", pinned, keyfiles=[keyfile(tmp_path, r.revocation, "rev.asc")])
    assert_reject(res, "revoked-key")


def test_revoked_key_via_candidate_keys(tmp_path, rel, keys):
    """The candidate itself ships the revocation (key material from the candidate is imported)."""
    r = keys["R"]
    c = rel.commit("1.1.0", keys=r.pub + r.revocation)
    rel.tag("v1.1.0", c, signer=r)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, r)), "revoked-key")


def test_expired_signature(tmp_path, rel, keys):
    """S (valid since 2020, no expiry) signed on 2020-01-02 with a one-day signature lifetime."""
    s = keys["S"]
    c = rel.commit("1.1.0", keys=s.pub)

    class ExpiringSigner(object):
        def sign(self, payload, faked_time=None):
            res = s.keyring.gpg("--faked-system-time", "20200102T000000!", "--pinentry-mode", "loopback",
                                "--passphrase", "", "--local-user", s.fpr, "--default-sig-expire", "1d",
                                "--armor", "--detach-sign", input=payload)
            return res.stdout

    rel.tag("v1.1.0", c, signer=ExpiringSigner())
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, s)), "expired-sig")


def test_bad_signature(tmp_path, rel, keys):
    """The tag message was changed after signing: BADSIG."""
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)

    class Tamper(object):
        def sign(self, payload, faked_time=None):
            return a.sign(payload.replace(b"release v1.1.0", b"release v1.1.1"))

    rel.tag("v1.1.0", c, signer=Tamper())
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "bad-sig")


def test_tag_name_mismatch(tmp_path, rel, keys):
    """refs/tags/v1.1.0 points to a correctly signed tag object named v1.0.9."""
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a, header="v1.0.9")
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "name-mismatch")


@pytest.mark.parametrize("content", ["1.1.1\n", "v1.1.0\n", "1.1.0 \n", "1.1.0\r\n", "1.1.0\nextra\n", "", "0" * 70])
def test_version_mismatch(tmp_path, rel, keys, content):
    a = keys["A"]
    c = rel.commit(None, keys=a.pub, files={"VERSION": content})
    rel.tag("v1.1.0", c, signer=a)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "version-mismatch")


def test_version_without_trailing_newline_is_accepted(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit(None, keys=a.pub, files={"VERSION": "1.1.0"})
    rel.tag("v1.1.0", c, signer=a)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a))
    assert (res.returncode, _ok(res.stdout)) == (0, a.fpr), res.stderr


def test_no_version_file(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit(None, keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "no-version")


def test_tag_of_a_tree(tmp_path, rel, keys):
    a = keys["A"]
    rel.commit("1.1.0", keys=a.pub)
    tree = rel.rev("HEAD^{tree}")
    rel.tag("v1.1.0", tree, signer=a, obj_type="tree")
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a)), "not-a-commit")


def test_missing_tag_clone_and_pins(tmp_path, rel, keys):
    a = keys["A"]
    rel.commit("1.1.0", keys=a.pub)
    pinned = pinfile(tmp_path, a)
    assert_reject(verify(tmp_path, rel.work, "v1.1.0", pinned), "no-tag")
    assert_reject(verify(tmp_path, tmp_path / "no-such-clone", "v1.1.0", pinned), "no-clone")
    empty = tmp_path / "empty.fpr"
    empty.write_text("# nothing pinned\n")
    for bad in (empty, tmp_path / "absent.fpr"):
        assert_reject(verify(tmp_path, rel.work, "v1.1.0", bad), "no-pinned")


# ---------------------------------------------------------------------------------------------
# Key rotation through a pinned key; the candidate's own pinned list never counts
# ---------------------------------------------------------------------------------------------
def test_key_rotation_through_a_pinned_key(tmp_path, rel, keys):
    a, b = keys["A"], keys["B"]
    # v1.1.0: signed by the pinned A; it introduces B (key material and pinned list).
    c1 = rel.commit("1.1.0", keys=a.pub + b.pub, fprs=[a.fpr, b.fpr])
    rel.tag("v1.1.0", c1, signer=a)
    # v1.2.0: signed by B only.
    c2 = rel.commit("1.2.0", keys=a.pub + b.pub, fprs=[a.fpr, b.fpr])
    rel.tag("v1.2.0", c2, signer=b)
    pinned_a = pinfile(tmp_path, a)
    assert _ok(verify(tmp_path, rel.work, "v1.1.0", pinned_a).stdout) == a.fpr
    # Before the rotation is adopted, B is not trusted, whatever v1.2.0 itself claims.
    assert_reject(verify(tmp_path, rel.work, "v1.2.0", pinned_a), "unpinned")
    # The installer pins v1.1.0's config/release-signers.fpr after activating it (A4); with that
    # list, B's release verifies, and its key comes from the candidate alone.
    rotated = tmp_path / "rotated.fpr"
    shutil.copy(str(rel.work / "config" / "release-signers.fpr"), str(rotated))
    res = verify(tmp_path, rel.work, "v1.2.0", rotated)
    assert (res.returncode, _ok(res.stdout)) == (0, b.fpr), res.stderr


def test_candidate_pinned_list_is_never_used(tmp_path, rel, keys):
    a, c_key = keys["A"], keys["C"]
    c = rel.commit("1.3.0", keys=c_key.pub, fprs=[c_key.fpr])
    rel.tag("v1.3.0", c, signer=c_key)
    assert_reject(verify(tmp_path, rel.work, "v1.3.0", pinfile(tmp_path, a)), "unpinned")


# ---------------------------------------------------------------------------------------------
# Isolation and bounds
# ---------------------------------------------------------------------------------------------
FAKE_GPG = """#!/bin/sh
# claims a good signature by the pinned key whatever it is given
printf '[GNUPG:] NEWSIG\\n[GNUPG:] GOODSIG 0000000000000000 x\\n'
printf '[GNUPG:] VALIDSIG %s 2026-01-01 1796000000 0 4 0 22 10 00 %s\\n' '{fpr}' '{fpr}'
exit 0
"""


def test_user_and_clone_git_config_cannot_bypass_verification(tmp_path, rel, keys):
    """gpg.program from ~/.gitconfig, from the clone's .git/config and from GIT_CONFIG_* is
    ignored, as are GIT_DIR and a hostile GNUPGHOME: a tag signed by the unpinned C stays
    rejected even though a fake gpg claims a VALIDSIG by the pinned A."""
    a, c_key = keys["A"], keys["C"]
    c = rel.commit("1.1.0", keys=a.pub + c_key.pub)
    rel.tag("v1.1.0", c, signer=c_key)
    fake = tmp_path / "fakegpg"
    fake.write_text(FAKE_GPG.format(fpr=a.fpr))
    fake.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[gpg]\n\tprogram = %s\n[gpg \"openpgp\"]\n\tprogram = %s\n" % (fake, fake))
    with open(str(rel.work / ".git" / "config"), "a") as fh:
        fh.write("[gpg]\n\tprogram = %s\n" % fake)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), home=home,
                 GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="gpg.program", GIT_CONFIG_VALUE_0=str(fake),
                 GIT_DIR=str(tmp_path / "nowhere"), GNUPGHOME=str(tmp_path / "hostile-gnupg"))
    assert_reject(res, "unpinned")


def test_gpg_calls_are_bounded(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    pinned = pinfile(tmp_path, a)
    home = tmp_path / "home"
    assert verify(tmp_path, rel.work, "v1.1.0", pinned, home=home).returncode == 0
    t0 = time.monotonic()
    res = verify(tmp_path, rel.work, "v1.1.0", pinned, home=home, SHIM_GPG_SLEEP="30",
                 DF_TRUST_TIMEOUT="2")
    secs = time.monotonic() - t0
    assert_reject(res, "timeout")
    assert secs < 20, secs


@pytest.mark.skipif(any(os.access(os.path.join(d, "gpg"), os.X_OK) for d in a5.layout.BASE_PATH.split(":")),
                    reason="gpg is installed in the base PATH, it cannot be hidden")
def test_gpg_missing(tmp_path, rel, keys):
    a = keys["A"]
    c = rel.commit("1.1.0", keys=a.pub)
    rel.tag("v1.1.0", c, signer=a)
    res = verify(tmp_path, rel.work, "v1.1.0", pinfile(tmp_path, a), PATH=a5.layout.BASE_PATH)
    assert_reject(res, "no-gpg")


# ---------------------------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------------------------
def test_command_line(tmp_path, rel, keys):
    env = a5.helper_env(tmp_path, tmp_path / "shim.log")
    for args in ([], ["clone"], ["clone", "v1.0.0"], ["clone", "v1.0.0", "--pinned"],
                 ["clone", "v1.0.0", "x", "--pinned", "p"], ["--bogus", "clone", "v1.0.0", "--pinned", "p"]):
        res = a5.run([VERIFY] + args, env)
        assert res.returncode == 2 and res.stdout == "" and "usage:" in res.stderr, (args, res)
    res = a5.run([VERIFY, "--help"], env)
    assert res.returncode == 0 and res.stdout.startswith("usage: mu2edaq-verify-tag")
    res = a5.run([VERIFY, "--version"], env)
    assert res.returncode == 0 and res.stdout.startswith("mu2edaq-verify-tag ")
    # options in any order, = forms
    a = keys["A"]
    c = rel.commit("1.1.0")
    rel.tag("v1.1.0", c, signer=a)
    res = a5.run([VERIFY, "--keys=%s" % keyfile(tmp_path, a.pub), "--pinned=%s" % pinfile(tmp_path, a),
                  "--", str(rel.work), "v1.1.0"], a5.helper_env(tmp_path / "h", tmp_path / "shim.log"))
    assert (res.returncode, _ok(res.stdout)) == (0, a.fpr), res.stderr
