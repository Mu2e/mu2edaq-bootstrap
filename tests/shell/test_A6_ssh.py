"""Stream A6: the managed ssh configuration evaluated by the real ssh client (ssh -G).

ssh -G prints the configuration ssh would use and exits: it resolves no name and opens no
connection, so these tests are hermetic. Each row of config/ssh-expectations.yaml is evaluated

- standalone, against the release's ssh/config of its ssh class (the concatenated fragments, as
  the install smoke test sees them), and
- through ~/.ssh/config (home/ssh_config.in) in a fake HOME whose ~/.mu2edaq/current points to that
  release, as every ssh of the account sees it;

and ssh must exit 0 with EMPTY stderr (otsdaq and DAQInterface treat any ssh stderr as an error).
macOS runs OpenSSH 10.5 (WarnWeakCrypto known, no GSSAPI key exchange); the AlmaLinux 9/10
containers run the EL OpenSSH 9.9 (GSSAPI patch, no WarnWeakCrypto). Keywords a build does not
know are skipped, as the comparison rules in config/ssh-expectations.yaml say.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A6"))
import a6_helpers as a6  # noqa: E402

from helpers import layout  # noqa: E402

SSH = a6.find_ssh()
pytestmark = pytest.mark.skipif(SSH is None, reason="ssh client not installed")
ROWS = a6.expectation_rows()
FOREIGN = ("github.com", "example.org", "131.225.1.1", "localhost", "mu2e-unknown-99")


@pytest.fixture(scope="module")
def homes(tmp_path_factory):
    """One fake HOME per ssh class, shared by the module (read-only for the row tests)."""
    root = tmp_path_factory.mktemp("a6-ssh")
    return {cls: a6.make_ssh_home(root / cls, cls) for cls in a6.SSH_CLASSES}


def _assert_clean(res, what):
    assert res.rc == 0, "%s: ssh -G exited %d: %s" % (what, res.rc, res.stderr)
    assert res.stderr == "", "%s: ssh -G wrote to stderr: %r" % (what, res.stderr)


def _release_config(home):
    return home / ".mu2edaq" / "current" / "ssh" / "config"


@pytest.mark.parametrize("row", ROWS, ids=["%s-%s" % (r.cls, r.dest) for r in ROWS])
def test_expectation_row(homes, row):
    home = homes[row.cls]
    for mode, config in (("standalone", _release_config(home)), ("home", home / ".ssh" / "config")):
        res = a6.ssh_g(SSH, config, row.dest, home)
        _assert_clean(res, "%s %s (%s)" % (row.cls, row.dest, mode))
        bad, skipped = a6.check(res.options, row.expect)
        assert not bad, "%s %s (%s): %s" % (row.cls, row.dest, mode, "; ".join(bad))
        assert len(skipped) < len(row.expect), "%s %s: nothing could be checked" % (row.cls, row.dest)


@pytest.mark.parametrize("cls", a6.SSH_CLASSES)
def test_other_hosts_parse_silently(homes, cls):
    home = homes[cls]
    for dest in FOREIGN:
        for config in (_release_config(home), home / ".ssh" / "config"):
            res = a6.ssh_g(SSH, config, dest, home)
            _assert_clean(res, "%s %s" % (cls, dest))
            assert "proxyjump" not in res.options, (cls, dest)


def test_ssh_version_specific_keywords_are_skipped_not_failed(homes):
    """The keywords that differ between builds are either printed with the expected value or
    not printed at all; at least one row checks each of them on some build."""
    res = a6.ssh_g(SSH, _release_config(homes["mc2"]), "mu2e-cfo-01-data.fnal.gov", homes["mc2"])
    _assert_clean(res, "cfo-data")
    for key in ("warnweakcrypto", "gssapikeyexchange"):
        assert res.options.get(key, "no") == "no", (key, res.options.get(key))
    assert a6.BOOL_WORDS.get(res.options["pubkeyauthentication"], res.options["pubkeyauthentication"]) == "yes"
    assert res.options["gssapiauthentication"] in ("no", "false")


def test_ignore_unknown_precedes_the_local_include(tmp_path):
    """IgnoreUnknown is the first option, so ~/.ssh/config.local and the fragments may use the
    keywords of any build. Control: without that line the same files are fatal on every build
    (macOS lacks GSSAPIKeyExchange, EL lacks UseKeychain and WarnWeakCrypto)."""
    local = ("Host *.example.org\n\tUseKeychain yes\n\tGSSAPIRenewalForcesRekey yes\n"
             "\tGSSAPIKeyExchange no\n\tWarnWeakCrypto no\n")
    home = a6.make_ssh_home(tmp_path, "mc2", local=local)
    res = a6.ssh_g(SSH, home / ".ssh" / "config", "box.example.org", home)
    _assert_clean(res, "local unknown keywords")
    stub = home / ".ssh" / "config"
    stub.write_text("".join(l for l in stub.read_text().splitlines(True)
                            if not l.startswith("IgnoreUnknown ")))
    res = a6.ssh_g(SSH, stub, "box.example.org", home)
    assert res.rc != 0 and "Bad configuration option" in res.stderr, res


def test_standalone_release_config_needs_its_00_fragment(tmp_path):
    """Without 00-ignore-unknown the release's ssh/config does not parse on its own (the install
    smoke test evaluates it with -F), on either build."""
    cfg = tmp_path / "config"
    cfg.write_bytes(b"".join(p.read_bytes() for p in a6.class_fragments("mc2")
                             if p.name != "00-ignore-unknown.conf"))
    res = a6.ssh_g(SSH, cfg, "mu2e-trk-01", tmp_path)
    assert res.rc != 0 and "Bad configuration option" in res.stderr, res


def test_local_config_overrides_the_managed_options(tmp_path):
    local = ("Host mu2e-mc1-worker-07\n\tProxyJump mu2edaq@g2gateway01.fnal.gov\n\tUser mu2etem\n"
             "Host mu2e-trk-02\n\tGSSAPIDelegateCredentials yes\n"
             "Host calo-03\n\tHostName mu2e-calo-99\n")
    home = a6.make_ssh_home(tmp_path, "mc2", local=local)
    cfg = home / ".ssh" / "config"
    res = a6.ssh_g(SSH, cfg, "mu2e-mc1-worker-07", home)
    _assert_clean(res, "local worker")
    assert res.options["proxyjump"] == "mu2edaq@g2gateway01.fnal.gov" and res.options["user"] == "mu2etem"
    res = a6.ssh_g(SSH, cfg, "mu2e-trk-02", home)
    assert a6.BOOL_WORDS.get(res.options["gssapidelegatecredentials"], res.options["gssapidelegatecredentials"]) == "yes"
    assert a6.ssh_g(SSH, cfg, "calo-03", home).options["hostname"] == "mu2e-calo-99"
    # Hosts the local file does not name keep the managed values.
    res = a6.ssh_g(SSH, cfg, "mu2e-mc1-worker-08", home)
    assert res.options["proxyjump"] == "mu2eshift@g2gateway01.fnal.gov"
    assert a6.ssh_g(SSH, cfg, "calo-04", home).options["hostname"] == "mu2e-calo-04"


def test_missing_local_file_and_dangling_release_are_harmless(tmp_path):
    """A missing ~/.ssh/config.local or a dangling ~/.mu2edaq/current must never break ssh: the
    includes match nothing and ssh falls back to its defaults, silently."""
    home = a6.make_ssh_home(tmp_path, "mc2")
    (home / ".ssh" / "config.local").unlink()
    res = a6.ssh_g(SSH, home / ".ssh" / "config", "mu2e-mc1-worker-05", home)
    _assert_clean(res, "no config.local")
    assert res.options["proxyjump"] == "mu2eshift@g2gateway01.fnal.gov"
    link = home / ".mu2edaq" / "current"
    link.unlink()
    os.symlink("releases/gone", str(link))
    for dest in ("mu2e-mc1-worker-05", "calo-01", "mu2e-trk-01"):
        res = a6.ssh_g(SSH, home / ".ssh" / "config", dest, home)
        _assert_clean(res, "dangling current")
        assert "proxyjump" not in res.options
    assert a6.ssh_g(SSH, home / ".ssh" / "config", "calo-01", home).options["hostname"] == "calo-01"


def _group_writable_config_accepted(tmp_path):
    """True when this OpenSSH accepts a group-writable INCLUDED config: Debian/Ubuntu carry a patch
    (user-group-modes) that allows it when the file's group is the user's private group with no
    other member. EL (the targets) and macOS refuse it. The probe goes through an Include, as the
    release config does: ssh never checks the permissions of the file named by -F itself."""
    probe = tmp_path / "gw-probe"
    probe.mkdir()
    included = probe / "included.conf"
    included.write_text("Host *\n  User probe\n")
    os.chmod(str(included), 0o664)
    main = probe / "main.conf"
    main.write_text("Include %s\n" % included)
    os.chmod(str(main), 0o644)
    res = subprocess.run([SSH, "-G", "-F", str(main), "probe.invalid", "true"], capture_output=True,
                         stdin=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    return res.returncode == 0


def test_group_writable_release_config_is_fatal(tmp_path):
    """ssh refuses an included file that is group- or world-writable ("Bad owner or permissions"),
    which would break every ssh of the account: the installer must write the release's
    ssh/config with mode 0644 whatever the umask (EL user-private groups use umask 002)."""
    if _group_writable_config_accepted(tmp_path):
        pytest.skip("this OpenSSH accepts a group-writable config whose group is the user's private group "
                    "(Debian/Ubuntu user-group-modes patch); EL and macOS refuse it, which is what this "
                    "test pins")
    home = a6.make_ssh_home(tmp_path, "mc2")
    target = (home / ".mu2edaq" / "current" / "ssh" / "config").resolve()
    os.chmod(str(target), 0o664)
    res = a6.ssh_g(SSH, home / ".ssh" / "config", "mu2e-trk-01", home)
    assert res.rc != 0 and "Bad owner or permissions" in res.stderr, res
    os.chmod(str(target), 0o644)
    _assert_clean(a6.ssh_g(SSH, home / ".ssh" / "config", "mu2e-trk-01", home), "0644 again")


def test_posix_sh_concatenation_matches(tmp_path):
    """What an installer in POSIX sh builds from ssh-classes.tsv equals the fragments in order."""
    script = r'''
tab=$(printf '\t')
while IFS=$tab read -r cls frags; do
  [ "$cls" = "$2" ] || continue
  rest=$frags,
  while [ -n "$rest" ]; do
    f=${rest%%,*}; rest=${rest#*,}
    cat "$3/$f.conf" || exit 1
  done
done < "$1"
'''
    for cls in a6.SSH_CLASSES:
        res = subprocess.run(["/bin/sh", "-c", script, "sh", str(a6.SSH_CLASSES_TSV), cls,
                              str(a6.FRAGMENT_DIR)], capture_output=True, env={"PATH": "/usr/bin:/bin"})
        assert res.returncode == 0 and res.stderr == b"", res.stderr
        assert res.stdout == a6.class_config_bytes(cls), cls


# ---------------------------------------------------------------------------------------------
# The test harness (stream E) installs home/ssh_config.in
# ---------------------------------------------------------------------------------------------
def test_installed_home_carries_the_managed_ssh_config(installed_home):
    ssh_dir = installed_home / ".ssh"
    assert (ssh_dir / "config").read_bytes() == a6.SSH_CONFIG_IN.read_bytes()  # no tokens to render
    assert oct(ssh_dir.stat().st_mode & 0o777) == oct(0o700)
    assert oct((ssh_dir / "config").stat().st_mode & 0o777) == oct(0o600)
    assert (ssh_dir / "config.local").read_bytes() == b""
    rel = installed_home / ".mu2edaq" / "current"
    assert (rel / "home" / "ssh_config").read_bytes() == a6.SSH_CONFIG_IN.read_bytes()
    res = a6.ssh_g(SSH, ssh_dir / "config", "mu2e-trk-01", installed_home)
    _assert_clean(res, "installed_home")


def test_harness_selects_the_fragments_of_the_1_1_table(repo_root):
    names = [p.name for p in layout.select_ssh_fragments(repo_root, "mc2")]
    assert names == [p.name for p in a6.class_fragments("mc2")]
