"""Self-tests of the recording shims in tests/fakes/bin (stream E; INTERFACES section 15).

Every shim is driven through a real POSIX sh with the shim_env PATH, exactly as runtime and
operator-tool tests will use them. No real Kerberos, network, gpg or Vault is ever touched.
"""

import json
import os
import stat
import subprocess
import sys

import pytest

from helpers.layout import BASE_PATH
from helpers.shims import EXTRA_SHIM_NAMES, FAKES_BIN, SHIM_NAMES, read_shim_log

pytestmark = pytest.mark.shell

KEYTAB_PRINCIPAL = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"


def sh(script, env, cwd=None, stdin=b"", timeout=20):
    """Run ``script`` with /bin/sh under exactly ``env`` (env -i semantics)."""
    proc = subprocess.run(["/bin/sh", "-c", script], env=env, cwd=cwd, input=stdin,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    return proc.returncode, proc.stdout.decode(), proc.stderr.decode()


@pytest.fixture
def env(tmp_path, shim_env):
    """shim_env plus a HOME, a fake uid and a private Kerberos root (nothing in the real /tmp)."""
    e = dict(shim_env)
    e.update({"HOME": str(tmp_path), "USER": "mu2eshift", "SHIM_KRB5_ROOT": str(tmp_path / "krb"),
              "SHIM_ID_UID": "55438", "SHIM_ID_USER": "mu2eshift"})
    return e


@pytest.fixture
def keytab(tmp_path):
    path = tmp_path / "mu2eshift.keytab"
    path.write_text("# fake keytab\n2 %s\n" % KEYTAB_PRINCIPAL)
    return path


# --- inventory -------------------------------------------------------------------------------

def test_every_required_shim_exists_and_is_posix_sh():
    for name in SHIM_NAMES + EXTRA_SHIM_NAMES:
        path = FAKES_BIN / name
        assert path.is_file(), name
        assert os.stat(str(path)).st_mode & stat.S_IXUSR, "%s is not executable" % name
        assert path.read_text().startswith("#!/bin/sh\n"), "%s must be POSIX sh" % name
    assert set(SHIM_NAMES) == {"kinit", "klist", "kdestroy", "curl", "gpg", "bao", "ssh", "getent",
                               "findmnt", "runuser", "hostname", "id"}


@pytest.mark.parametrize("shell", ["/bin/sh", "dash", "bash"])
def test_shims_parse_under_every_posix_shell(shell):
    exe = shell if shell.startswith("/") else (shutil_which(shell))
    if not exe:
        pytest.skip("%s not installed" % shell)
    for path in sorted(FAKES_BIN.iterdir()) + sorted((FAKES_BIN.parent / "lib").glob("*.sh")):
        args = [exe, "-n", str(path)] if shell != "bash" else [exe, "--posix", "-n", str(path)]
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.returncode == 0, (path, proc.stderr.decode())


def shutil_which(name):
    import shutil
    return shutil.which(name, path=os.environ.get("PATH", "") + ":/bin:/usr/bin")


# --- recording -------------------------------------------------------------------------------

def test_record_is_one_json_line_with_argv_and_env(env, shim_calls):
    env = dict(env, KRB5CCNAME="FILE:/tmp/krb5cc_55438_AbC123")
    sh('klist -s "" -- "two words"', env)
    calls = shim_calls()
    assert [c["cmd"] for c in calls] == ["klist"]
    call = calls[0]
    assert call["event"] == "call"
    assert call["argv"] == ["-s", "", "--", "two words"]
    assert call["env"]["KRB5CCNAME"] == "FILE:/tmp/krb5cc_55438_AbC123"
    assert call["env"]["HOME"] == env["HOME"]
    assert call["env"]["USER"] == "mu2eshift"
    assert call["env"]["FAKE_FLEET_HOST"] is None
    assert isinstance(call["pid"], int) and isinstance(call["t"], int)


def test_record_escapes_arbitrary_arguments(env, shim_calls):
    weird = 'a "quoted" \\ back\tslash\nnewline \x01 ctl \x7f é'
    proc = subprocess.run([str(FAKES_BIN / "id"), "-u", weird], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    assert proc.returncode == 1  # the operand is not the current user
    assert shim_calls("id")[-1]["argv"] == ["-u", weird]


def test_record_env_extra_names_and_unset_values(env, shim_calls):
    env = dict(env, SHIM_RECORD_ENV="VAULT_ADDR MU2EDAQ_X", VAULT_ADDR="https://v:8200")
    env.pop("KRB5CCNAME", None)
    sh("hostname -s >/dev/null 2>&1 || :", env)
    rec = shim_calls("hostname")[0]
    assert rec["env"]["VAULT_ADDR"] == "https://v:8200"
    assert rec["env"]["MU2EDAQ_X"] is None
    assert rec["env"]["KRB5CCNAME"] is None


def test_no_log_without_shim_log(env, tmp_path):
    env = dict(env)
    log = env.pop("SHIM_LOG")
    rc, out, err = sh("kdestroy; klist -s; :", env)
    assert os.path.getsize(log) == 0
    assert "Traceback" not in err


def test_shim_log_survives_concurrent_writers(env, shim_calls):
    script = "i=0; while [ $i -lt 20 ]; do klist -s & i=$((i+1)); done; wait"
    sh(script, env)
    assert len(shim_calls("klist")) == 20


# --- generic controls --------------------------------------------------------------------------

@pytest.mark.parametrize("name", SHIM_NAMES + EXTRA_SHIM_NAMES)
def test_canned_rc_stdout_stderr(name, env, tmp_path, shim_calls):
    upper = name.upper()
    out_file = tmp_path / "out.txt"
    err_file = tmp_path / "err.txt"
    out_file.write_text("canned out for %s\n" % name)
    err_file.write_text("canned err\n")
    env = dict(env)
    env.update({"SHIM_%s_RC" % upper: "42", "SHIM_%s_STDOUT_FILE" % upper: str(out_file),
                "SHIM_%s_STDERR_FILE" % upper: str(err_file)})
    rc, out, err = sh('%s --anything "two words"' % name, env)
    assert (rc, out, err) == (42, "canned out for %s\n" % name, "canned err\n")
    assert shim_calls(name)[0]["argv"] == ["--anything", "two words"]


@pytest.mark.parametrize("name", ["klist", "ssh", "curl", "id"])
def test_canned_rc_alone_prints_nothing(name, env):
    env = dict(env, **{"SHIM_%s_RC" % name.upper(): "3"})
    assert sh(name, env) == (3, "", "")


def test_sleep_delays_and_is_recorded_first(env, shim_calls):
    import time
    env = dict(env, SHIM_KINIT_SLEEP="1", SHIM_KINIT_RC="1")
    start = time.monotonic()
    rc, _, _ = sh("kinit -k -t /x p", env)
    assert rc == 1
    assert time.monotonic() - start >= 0.9
    assert shim_calls("kinit")


def test_sleeping_shim_is_killed_by_timeout(env, shim_calls):
    env = dict(env, SHIM_KINIT_SLEEP="30")
    with pytest.raises(subprocess.TimeoutExpired):
        subprocess.run(["/bin/sh", "-c", "exec kinit -k -t /x p"], env=env, timeout=1,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert shim_calls("kinit"), "the call is recorded before the sleep"


def test_passthrough_runs_the_real_command(env, shim_calls):
    env = dict(env, SHIM_ID_PASSTHROUGH="1")
    rc, out, _ = sh("id -u", env)
    assert (rc, out.strip()) == (0, str(os.getuid()))
    assert shim_calls("id")[0]["argv"] == ["-u"]


def test_passthrough_without_real_command_is_127(env):
    env = dict(env, SHIM_BAO_PASSTHROUGH="1", PATH="%s:%s" % (FAKES_BIN, BASE_PATH))
    rc, out, err = sh("bao version", env)
    if rc != 127:  # a real bao exists on this machine
        pytest.skip("a real bao is installed here")
    assert "not found" in err


# --- Kerberos ----------------------------------------------------------------------------------

def test_klist_without_cache(env):
    rc, out, err = sh("klist", env)
    assert rc == 1 and out == ""
    assert err.startswith("klist: No credentials cache found")
    assert "/tmp/krb5cc_55438" in err
    assert sh("klist -s", env) == (1, "", "")


def test_default_cache_uses_the_real_uid_without_extra_records(env, shim_calls):
    env = dict(env)
    env.pop("SHIM_ID_UID")
    rc, _, err = sh("klist", env)
    assert rc == 1 and "/tmp/krb5cc_%d)" % os.getuid() in err
    assert [c["cmd"] for c in shim_calls()] == ["klist"], "shims never record each other"


def test_kinit_keytab_creates_cache_klist_shows_it_kdestroy_removes_it(env, keytab, tmp_path):
    cache = tmp_path / "krb" / "tmp" / "krb5cc_55438"
    rc, out, err = sh('kinit -k -t "%s" %s' % (keytab, KEYTAB_PRINCIPAL), env)
    assert (rc, out, err) == (0, "", "")
    assert cache.is_file()
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    rc, out, err = sh("klist", env)
    assert rc == 0, err
    assert "Ticket cache: FILE:/tmp/krb5cc_55438" in out
    assert "Default principal: %s" % KEYTAB_PRINCIPAL in out
    assert "krbtgt/FNAL.GOV@FNAL.GOV" in out
    assert sh("klist -s", env)[0] == 0
    assert sh("klist -l", env)[1].splitlines()[-1].split() == [KEYTAB_PRINCIPAL, "FILE:/tmp/krb5cc_55438"]
    assert sh("kdestroy", env) == (0, "", "")
    assert not cache.exists()
    assert sh("klist -s", env)[0] == 1


def test_kinit_honours_krb5ccname_and_dash_c(env, keytab, tmp_path):
    env = dict(env, KRB5CCNAME="FILE:/tmp/krb5cc_55438_mu2e_0123456789abcdef")
    assert sh('kinit -k -t "%s" %s' % (keytab, KEYTAB_PRINCIPAL), env)[0] == 0
    assert (tmp_path / "krb/tmp/krb5cc_55438_mu2e_0123456789abcdef").is_file()
    plain = tmp_path / "plain_cache"
    assert sh('kinit -c "%s" -k -t "%s"' % (plain, keytab), dict(env, SHIM_KRB5_ROOT=""))[0] == 0
    assert "principal %s" % KEYTAB_PRINCIPAL in plain.read_text()
    rc, out, _ = sh('klist "%s"' % plain, dict(env, SHIM_KRB5_ROOT=""))
    assert rc == 0 and "Ticket cache: FILE:%s" % plain in out
    assert sh('kdestroy -c "%s"' % plain, dict(env, SHIM_KRB5_ROOT=""))[0] == 0
    assert not plain.exists()


def test_kinit_keytab_errors(env, keytab):
    rc, _, err = sh("kinit -k -t /nonexistent/kt %s" % KEYTAB_PRINCIPAL, env)
    assert rc == 1 and "Key table file '/nonexistent/kt' not found" in err
    rc, _, err = sh('kinit -k -t "%s" someone@FNAL.GOV' % keytab, env)
    assert rc == 1 and "Keytab contains no suitable keys for someone@FNAL.GOV" in err
    rc, _, err = sh("kinit -Z", env)
    assert rc == 1 and "invalid option" in err


def test_kinit_without_principal_takes_first_keytab_entry(env, keytab):
    assert sh('kinit -k -t "FILE:%s"' % keytab, env)[0] == 0
    assert KEYTAB_PRINCIPAL in sh("klist", env)[1]


def test_kinit_password_mode_and_expiry(env):
    rc, _, _ = sh("kinit someone", dict(env, SHIM_KINIT_PASSWORD="pw"), stdin=b"wrong\n")
    assert rc == 1
    rc, _, _ = sh("kinit someone", dict(env, SHIM_KINIT_PASSWORD="pw"), stdin=b"pw\n")
    assert rc == 0
    assert "Default principal: someone@FNAL.GOV" in sh("klist", env)[1]
    assert sh("kinit someone", dict(env, SHIM_KINIT_LIFETIME="-10"))[0] == 0
    assert sh("klist -s", env)[0] == 1, "an expired cache fails klist -s"
    assert sh("klist", env)[0] == 0


def test_non_file_caches_are_accepted_and_empty(env, keytab):
    env = dict(env, KRB5CCNAME="KCM:55438")
    assert sh('kinit -k -t "%s"' % keytab, env)[0] == 0
    rc, _, err = sh("klist", env)
    assert rc == 1 and "No credentials cache found (ticket cache KCM:55438)" in err
    assert sh("kdestroy", env) == (0, "", "")


def test_kdestroy_without_cache_matches_mit(env):
    rc, out, err = sh("kdestroy", env)
    assert rc == 0 and out == ""
    assert err == "kdestroy: No credentials cache found while destroying cache\n"


def test_klist_keytab_listing(env, keytab):
    rc, out, err = sh('klist -k "%s"' % keytab, env)
    assert rc == 0, err
    lines = out.splitlines()
    assert lines[0] == "Keytab name: FILE:%s" % keytab
    assert lines[1] == "KVNO Principal"
    assert lines[3].split() == ["2", KEYTAB_PRINCIPAL]
    # the runtime picks "the first line of klist -k that ends in @KRB_REALM"
    assert [l for l in lines if l.endswith("@FNAL.GOV")][0].split()[-1] == KEYTAB_PRINCIPAL
    rc, out, _ = sh('klist -k -t -e "%s"' % keytab, env)
    assert rc == 0 and "aes256-cts-hmac-sha1-96" in out and "Timestamp" in out
    rc, _, err = sh("klist -k /nonexistent.keytab", env)
    assert rc == 1 and "Key table file '/nonexistent.keytab' not found" in err


# --- identity ----------------------------------------------------------------------------------

def test_id_overrides(env):
    assert sh("id -u", env)[1] == "55438\n"
    assert sh("id -un", env)[1] == "mu2eshift\n"
    assert sh("id -g", env)[1] == "55438\n"
    assert sh("id", env)[1] == "uid=55438(mu2eshift) gid=55438(mu2eshift) groups=55438(mu2eshift)\n"
    assert sh("id -u mu2eshift", env)[1] == "55438\n"
    rc, _, err = sh("id -u nobody-here", env)
    assert rc == 1 and "no such user" in err
    rc, _, err = sh("id -u -g", env)
    assert rc == 1


def test_id_and_hostname_pass_through_without_overrides(env):
    env = dict(env)
    env.pop("SHIM_ID_UID")
    env.pop("SHIM_ID_USER")
    assert sh("id -u", env)[1].strip() == str(os.getuid())
    real = subprocess.run(["hostname"], stdout=subprocess.PIPE).stdout.decode()
    assert sh("hostname", env)[1] == real


def test_hostname_override(env):
    env = dict(env, SHIM_HOSTNAME_FQDN="mu2e-trk-01.fnal.gov")
    assert sh("hostname", env)[1] == "mu2e-trk-01.fnal.gov\n"
    assert sh("hostname -s", env)[1] == "mu2e-trk-01\n"
    assert sh("hostname -f", env)[1] == "mu2e-trk-01.fnal.gov\n"
    assert sh("hostname -d", env)[1] == "fnal.gov\n"
    assert sh("hostname new-name", env)[0] == 1


def test_getent_findmnt_stat_runuser_outside_a_fleet(env):
    rc, out, _ = sh("getent passwd root", env)
    assert rc == 0 and out.startswith("root:")
    assert sh("getent passwd no-such-user-xyz", env)[0] == 2
    rc, _, err = sh("runuser -u mu2eshift -- true", env)
    assert rc == 1 and "may not be used by non-root users" in err
    rc, out, _ = sh("stat %s" % ("-c %s /" if sys.platform != "darwin" else "-f %z /"), env)
    assert rc == 0 and out.strip().isdigit()
    rc, _, _ = sh("findmnt -T / >/dev/null 2>&1", env)
    assert rc in (0, 127)  # 127 where there is no findmnt (macOS)


# --- network-ish tools --------------------------------------------------------------------------

def test_curl_defaults_to_connection_failure(env):
    rc, out, err = sh("curl -sS --max-time 3 https://mu2e-mgr-01.fnal.gov:8200/v1/sys/health", env)
    assert rc == 7 and out == ""
    assert "Failed to connect to mu2e-mgr-01.fnal.gov port 8200" in err
    assert sh("curl -s http://example.invalid/", env) == (7, "", "")
    assert "port 80" in sh("curl http://example.invalid/x", env)[2]


def test_curl_canned_body_goes_to_output_file(env, tmp_path):
    body = tmp_path / "body.json"
    body.write_text('{"auth":{"client_token":"hvs.FAKE"}}')
    target = tmp_path / "dl" / "out.json"
    target.parent.mkdir()
    env = dict(env, SHIM_CURL_STDOUT_FILE=str(body))
    rc, out, _ = sh('curl -fsSLo "%s" https://x/y' % target, env)
    assert rc == 0 and out == ""
    assert target.read_text() == body.read_text()
    rc, out, _ = sh("curl -s --output - https://x/y", env)
    assert out == body.read_text()


def test_curl_url_map_and_stdin_capture(env, tmp_path, shim_calls):
    ok = tmp_path / "ok.json"
    ok.write_text("OK\n")
    urlmap = tmp_path / "urls.tsv"
    urlmap.write_text("# glob\tbody\trc\nhttps://vault*/v1/auth/*\t%s\t0\nhttps://vault*/v1/missing\t-\t22\n" % ok)
    capture = tmp_path / "stdin.txt"
    env = dict(env, SHIM_CURL_URL_MAP=str(urlmap), SHIM_CURL_STDIN_FILE=str(capture))
    rc, out, _ = sh("printf 'header = \"X-Vault-Token: s.secret\"\\n' | curl -sS -K - https://vault:8200/v1/auth/kerberos/login", env)
    assert (rc, out) == (0, "OK\n")
    assert "s.secret" in capture.read_text()
    assert all("s.secret" not in a for c in shim_calls("curl") for a in c["argv"])
    rc, out, err = sh("curl -sS https://vault:8200/v1/missing", env)
    assert rc == 22 and "(22)" in err


def test_gpg_fails_closed(env):
    rc, out, _ = sh("gpg --version", env)
    assert rc == 0 and out.startswith("gpg (GnuPG) 2.")
    rc, out, err = sh("gpg --batch --status-fd 1 --verify sig data", env)
    assert rc == 2 and "VALIDSIG" not in out and "fake shim" in err


def test_bao_default_and_kv_dir(env, tmp_path):
    rc, out, _ = sh("bao version", env)
    assert rc == 0 and out.startswith("OpenBao v2")
    rc, _, err = sh("bao kv get -mount=mu2edaq -field=api_key secrets/mu2eshift/litellm", env)
    assert rc == 2 and "connection refused" in err
    kv = tmp_path / "kv"
    (kv / "mu2edaq" / "secrets" / "mu2eshift" / "litellm").mkdir(parents=True)
    (kv / "mu2edaq" / "secrets" / "mu2eshift" / "litellm" / "api_key").write_text("sk-test")
    env = dict(env, SHIM_BAO_KV_DIR=str(kv))
    rc, _, err = sh("bao kv get -mount=mu2edaq -field=api_key secrets/mu2eshift/litellm", env)
    assert rc == 2 and "permission denied" in err
    env["BAO_TOKEN"] = "s.token"
    assert sh("bao kv get -mount=mu2edaq -field=api_key secrets/mu2eshift/litellm", env)[:2] == (0, "sk-test")
    assert sh("bao kv get -field=api_key mu2edaq/secrets/mu2eshift/litellm", env)[:2] == (0, "sk-test")
    rc, out, _ = sh("bao kv get -mount mu2edaq -format=json secrets/mu2eshift/litellm", env)
    assert json.loads(out) == {"data": {"data": {"api_key": "sk-test"}}}
    rc, _, err = sh("bao kv get -mount=mu2edaq -field=api_key secrets/mu2eshift/none", env)
    assert rc == 2 and "No value found" in err


def test_ssh_without_fleet_cannot_resolve(env, shim_calls):
    rc, out, err = sh("ssh -o BatchMode=yes mu2eshift@mu2e-mgr-01.fnal.gov true", env)
    assert rc == 255 and out == ""
    assert err == "ssh: Could not resolve hostname mu2e-mgr-01.fnal.gov: Name or service not known\n"
    assert shim_calls("ssh")[0]["argv"] == ["-o", "BatchMode=yes", "mu2eshift@mu2e-mgr-01.fnal.gov", "true"]
    exits = shim_calls("ssh", events=("exit",))
    assert exits and exits[0]["rc"] == 255 and exits[0]["result"] == "dns"


def test_ssh_dash_G_uses_the_real_ssh(env, tmp_path):
    if not shutil_which("ssh"):
        pytest.skip("no real ssh client")
    cfg = tmp_path / "cfg"
    cfg.write_text("Host calo-01\n  Hostname mu2e-calo-01.fnal.gov\n  User mu2edaq\n")
    rc, out, err = sh('ssh -G -F "%s" calo-01' % cfg, env)
    assert rc == 0, err
    assert "hostname mu2e-calo-01.fnal.gov" in out.splitlines()
    assert "user mu2edaq" in out.splitlines()
