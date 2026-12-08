"""Stream A5: the state and trust helpers of runtime/lib/trust.sh, called directly under every
POSIX shell (bash 3.2 to 5.2, bash --posix, dash, /bin/sh).

df_pinned_fprs, df_installed_value, df_latest_read (INTERFACES 9.3), df_check_due (DESIGN B.9
step 5: epochs from the content, retry after errors, future epochs), df_snoozed (a newer
candidate ignores the snooze), df_trust_reason_is_env, df_git (isolation, bound) and the rule
that sourcing the library prints nothing and leaves only functions and its two constants.
"""

import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402

pytestmark = pytest.mark.shell
shells = pytest.mark.parametrize("shell", a5.POSIX_SHELLS, ids=a5.POSIX_IDS)

COMMON = a5.LIB / "common.sh"
TRUST = a5.LIB / "trust.sh"
NOW = 1796000000


def lib(shell, body, tmp_path, **extra):
    env = a5.helper_env(tmp_path, tmp_path / "shim.log", **extra)
    script = ". %s\n. %s\n%s\n" % (a5.sq(COMMON), a5.sq(TRUST), body)
    return a5.run(list(shell[1]) + ["-c", script], env, timeout=60)


@shells
def test_sourcing_is_silent_and_defines_functions_only(shell, tmp_path):
    env = a5.helper_env(tmp_path, tmp_path / "shim.log")
    probe = "set | sed -n 's/^\\([A-Za-z_][A-Za-z0-9_]*\\)=.*/\\1/p' | LC_ALL=C sort"
    before = a5.run(list(shell[1]) + ["-c", ". %s\n%s" % (a5.sq(COMMON), probe)], env)
    after = a5.run(list(shell[1]) + ["-c", ". %s\n. %s\n%s" % (a5.sq(COMMON), a5.sq(TRUST), probe)], env)
    assert before.returncode == 0 and after.returncode == 0
    assert after.stderr == ""
    new = sorted(set(after.stdout.split()) - set(before.stdout.split()))
    assert new == ["_df_tr_common_conf", "_df_tr_gpg_conf", "_df_tr_nl"], new
    res = lib(shell, "", tmp_path)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


@shells
def test_pinned_fprs(shell, tmp_path):
    a, b = "B94450DBD9531A10F22952440C158B13A02A4BF4", "0123456789abcdef0123456789abcdef01234567"
    v5 = "AB" * 32
    f = tmp_path / "pinned.fpr"
    grouped = " ".join(a[i:i + 4] for i in range(0, 40, 4))
    f.write_bytes(("# comment\n%s   # release key\r\n\n\t%s\nnot hex at all\nABCD\n%s\n%s0\n"
                   % (grouped, b, v5, a)).encode())
    res = lib(shell, "df_pinned_fprs %s; echo rc=$?" % a5.sq(f), tmp_path)
    assert res.stdout.splitlines() == [a, b.upper(), v5, "rc=0"], res.stdout
    empty = tmp_path / "empty.fpr"
    empty.write_text("# nothing\n\n")
    res = lib(shell, "df_pinned_fprs %s; echo rc=$?; df_pinned_fprs /nonexistent; echo rc=$?" % a5.sq(empty), tmp_path)
    assert res.stdout.splitlines() == ["rc=1", "rc=1"]


@shells
def test_installed_value(shell, tmp_path):
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "INSTALLED.sh").write_text("MU2EDAQ_DF_VERSION='v1.4.2'\nMU2EDAQ_DF_SIGNER_FPR=''\n"
                                      "MU2EDAQ_DF_RELEASE_ID='v1.4.2-20261208T150405Z'")
    body = ("df_installed_value %s VERSION; echo rc=$?; df_installed_value %s SIGNER_FPR; echo rc=$?; "
            "df_installed_value %s RELEASE_ID; df_installed_value %s NOPE; echo rc=$?; "
            "df_installed_value %s 'BAD KEY'; echo rc=$?; df_installed_value /nonexistent VERSION; echo rc=$?"
            % ((a5.sq(rel),) * 5))
    assert lib(shell, body, tmp_path).stdout.splitlines() == [
        "v1.4.2", "rc=0", "", "rc=0", "v1.4.2-20261208T150405Z", "rc=1", "rc=1", "rc=1"]


LATEST_OK = "ok-verified v1.4.3 %s %s 1796000000 mu2e-mgr-01\n" % ("a" * 40, "b" * 40)


@shells
@pytest.mark.parametrize("text,ok", [
    (LATEST_OK, True),
    ("none - - - 1796000000 mu2e-mgr-01\n", True),
    ("rejected:unsigned v1.4.3 %s %s 1796000000 h" % ("a" * 40, "b" * 40), True),   # no newline
    ("error:ls-remote - - - 0001796000000 h\n", False),                             # 13 digits
    ("error:ls-remote - - - 1796000000 h\n", True),
    ("ok-verified v1.4 - - 1796000000 h\n", False),
    ("ok-verified v1.4.3 xyz - 1796000000 h\n", False),
    ("maybe v1.4.3 - - 1796000000 h\n", False),
    ("rejected: v1.4.3 - - 1796000000 h\n", False),
    ("none - - - 17960000x0 h\n", False),
    ("none - - - 1796000000\n", False),
    ("none - - - 1796000000 h extra\n", False),
    ("", False),
])
def test_latest_read(shell, tmp_path, text, ok):
    f = tmp_path / "latest"
    f.write_text(text)
    body = ('if df_latest_read %s; then echo "ok|$_df_latest_status|$_df_latest_tag|$_df_latest_epoch|'
            '$_df_latest_host"; else echo "bad|$_df_latest_status|$_df_latest_tag"; fi' % a5.sq(f))
    out = lib(shell, body, tmp_path).stdout.strip()
    if ok:
        fields = text.split()
        assert out == "ok|%s|%s|%s|%s" % (fields[0], fields[1], int(fields[4]), fields[5])
    else:
        assert out == "bad||"


@shells
@pytest.mark.parametrize("status,age,interval,retry,due", [
    (None, 0, "24", "4", True),
    ("none", 3600, "24", "4", False),
    ("none", 24 * 3600, "24", "4", True),
    ("ok-verified", 23 * 3600, "24", "4", False),
    ("rejected:unsigned", 25 * 3600, "24", "4", True),
    ("error:fetch", 3 * 3600, "24", "4", False),
    ("error:fetch", 4 * 3600, "24", "4", True),
    ("error:fetch", 2 * 3600, "24", "1", True),
    ("none", -200, "24", "4", False),            # slightly in the future (clock skew): not due
    ("none", -400, "24", "4", True),             # more than 300 s in the future: due
    ("none", 2 * 3600, "1", "4", True),
    ("none", 2 * 3600, "x", "4", False),         # invalid knob: the default 24 h applies
    ("none", 0, "0", "4", True),                 # interval 0: always due
])
def test_check_due(shell, tmp_path, status, age, interval, retry, due):
    f = tmp_path / "latest"
    if status is not None:
        tag = "-" if status in ("none",) or status.startswith("error") else "v1.4.3"
        f.write_text("%s %s - - %d h\n" % (status, tag, NOW - age))
    res = lib(shell, "df_check_due %s %s %s %d; echo rc=$?" % (a5.sq(f), interval, retry, NOW), tmp_path)
    assert res.stdout.strip() == ("rc=0" if due else "rc=1")


@shells
def test_check_due_uses_the_clock_without_now(shell, tmp_path):
    f = tmp_path / "latest"
    f.write_text("none - - - %d h\n" % int(time.time()))
    res = lib(shell, "df_check_due %s 24 4; echo rc=$?" % a5.sq(f), tmp_path)
    assert res.stdout.strip() == "rc=1"


@shells
@pytest.mark.parametrize("snooze,tag,snoozed", [
    ("v1.4.3 1796003600 alice@h\n", "v1.4.3", True),
    ("v1.4.3 1796003600 alice@h\n", "v1.4.2", True),       # older candidate: still covered
    ("v1.4.3 1796003600 alice@h\n", "v1.4.4", False),      # newer candidate ignores the snooze
    ("v1.4.3 1796003600 alice@h\n", "v1.10.0", False),
    ("v1.4.3 1795999999 alice@h\n", "v1.4.3", False),      # expired
    ("v1.4.3 1796000000 alice@h\n", "v1.4.3", False),      # until == now: expired
    ("v1.4 1796003600 alice@h\n", "v1.4.3", False),        # malformed
    ("v1.4.3 99999999999999999 alice@h\n", "v1.4.3", False),
    ("v1.4.3 1796003600", "v1.4.3", True),                 # no newline, no who
    ("", "v1.4.3", False),
])
def test_snoozed(shell, tmp_path, snooze, tag, snoozed):
    f = tmp_path / "update-snooze"
    f.write_text(snooze)
    res = lib(shell, "df_snoozed %s %s %d; echo rc=$?" % (a5.sq(f), tag, NOW), tmp_path)
    assert res.stdout.strip() == ("rc=0" if snoozed else "rc=1")


@shells
def test_trust_reason_is_env(shell, tmp_path):
    env_reasons = "timeout no-clone no-git no-gpg no-pinned no-tag no-commit gnupg-init no-lib usage"
    trust_reasons = ("not-strict-tag lightweight bad-tag-object name-mismatch not-a-commit no-version "
                     "version-mismatch unsigned revoked-key expired-key expired-sig bad-sig no-pubkey "
                     "err-sig verify-failed no-validsig unpinned")
    body = 'for r in %s %s; do if df_trust_reason_is_env "$r"; then echo "env $r"; else echo "trust $r"; fi; done' % (
        env_reasons, trust_reasons)
    out = lib(shell, body, tmp_path).stdout.splitlines()
    assert out == ["env " + r for r in env_reasons.split()] + ["trust " + r for r in trust_reasons.split()]


@shells
@pytest.mark.skipif(not a5.GIT, reason="git is needed")
def test_df_git_is_isolated_and_bounded(shell, tmp_path):
    home = tmp_path
    (home / ".gitconfig").write_text("[alias]\n\tnope = !echo LEAKED\n[user]\n\tname = Leaked Name\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    a5.git(repo, "init", "-q", env=a5.git_env(tmp_path / "gh"))
    body = ("df_git 10 -C %s config --get user.name; echo rc=$?; "
            "df_git 10 -C %s config --show-origin --get core.hooksPath; echo rc=$?; "
            "df_git x version; echo rc=$?" % ((a5.sq(repo),) * 2))
    res = lib(shell, body, tmp_path, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.name",
              GIT_CONFIG_VALUE_0="Injected", GIT_DIR=str(tmp_path / "nowhere"))
    assert res.stdout.splitlines() == [
        "rc=1",                                   # no user.name: ~/.gitconfig and GIT_CONFIG_* ignored
        "command line:\t/dev/null", "rc=0",       # the hardening options apply
        "rc=125"]                                 # usage: SECS must be an integer
    t0 = time.monotonic()
    slow = {"PATH": "%s:%s" % (a5.SLOWGIT_DIR, a5.runtime_path()), "A5_REAL_GIT": a5.GIT,
            "A5_SLOW_GIT": "ls-remote", "A5_SLOW_GIT_SECS": "30"}
    res = lib(shell, "df_git 1 ls-remote file:///x; echo rc=$?", tmp_path, **slow)
    assert res.stdout.strip() == "rc=124" and time.monotonic() - t0 < 10


@shells
@pytest.mark.skipif(not a5.GPG, reason="gpg is needed")
def test_gnupg_init(shell, tmp_path):
    home = tmp_path / "h"
    home.mkdir()
    body = 'df_gnupg_init; echo "rc=$? GNUPGHOME=$GNUPGHOME"; df_gnupg_init; echo rc=$?'
    res = lib(shell, body, tmp_path, HOME=str(home))
    gh = home / ".mu2edaq" / "gnupg"
    assert res.stdout.splitlines() == ["rc=0 GNUPGHOME=%s" % gh, "rc=0"], res.stderr
    assert sorted(p.name for p in gh.iterdir() if not p.name.startswith("pubring")) == \
        ["common.conf", "gpg.conf", "trustdb.gpg"]
    # DF_HOME wins over HOME; a relative or empty home is refused
    other = tmp_path / "other"
    other.mkdir()
    res = lib(shell, 'df_gnupg_init; echo "rc=$? $GNUPGHOME"', tmp_path, HOME=str(home), DF_HOME=str(other))
    assert res.stdout.strip() == "rc=0 %s/.mu2edaq/gnupg" % other
    res = lib(shell, 'df_gnupg_init; echo "rc=$?"', tmp_path, HOME="relative", DF_HOME=None)
    assert res.stdout.strip() == "rc=1"
