"""Self-tests of the fake fleet (stream E): ssh, runuser, getent, findmnt, stat, id, hostname.

These double as worked examples for streams C (deploy) and D (report): the topology in
tests/fakes/fleet-example.yaml, the ssh argv the operator tools will build (INTERFACES 14.3),
and the POSIX payload on stdin.
"""

import os
import shutil
import subprocess
import sys
import time

import pytest

from helpers.fleet import EXAMPLE_FLEET, fakefleet, on_host_env, sandbox_home, write_fleet
from helpers.shims import FAKES_BIN

pytestmark = pytest.mark.shell

MGR = "mu2e-mgr-01.fnal.gov"
TRK = "mu2e-trk-01.fnal.gov"
DCS = "mu2e-dcs-01.fnal.gov"
GW = "g2gateway01.fnal.gov"
W05 = "mu2e-mc1-worker-05.fnal.gov"
W16 = "mu2e-mc1-worker-16.fnal.gov"
CR01 = "mu2e-mc1-cr-01.fnal.gov"
REMOTE = "exec /bin/sh -s"


def run(argv, env, stdin=b"", timeout=30):
    proc = subprocess.run(argv, env=env, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout)
    return proc.returncode, proc.stdout.decode(), proc.stderr.decode()


def ssh(env, *args, stdin=b"", timeout=30):
    return run([str(FAKES_BIN / "ssh")] + list(args), env, stdin=stdin, timeout=timeout)


@pytest.fixture
def fleet(fake_fleet):
    """Environment for the example fleet (shim_env + FAKE_FLEET + FAKE_FLEET_ROOT)."""
    return fake_fleet()


# --- topology ----------------------------------------------------------------------------------

def test_example_fleet_loads():
    fleet = fakefleet().Fleet(EXAMPLE_FLEET, root="/nonexistent-root")
    assert fleet.host("mu2e-mgr-01") is fleet.host(MGR) is fleet.host("MU2E-MGR-01.FNAL.GOV.")
    assert fleet.host(W05).via == [GW]
    assert fleet.host(MGR).account("mu2eshift").uid == 55438
    assert fleet.host(MGR).account("55438").name == "mu2eshift"
    assert fleet.host(MGR).account("root").uid == 0
    assert fleet.host("mu2edaq04.fnal.gov").reach == "timeout"


@pytest.mark.parametrize("topology, message", [
    ({"hosts": {"h.fnal.gov": {"colour": "red"}}}, "unknown key(s) colour"),
    ({"hosts": {"h.fnal.gov": {"reach": "maybe"}}}, "reach must be one of"),
    ({"hosts": {"h.fnal.gov": {"fs": {"inode": 5}}}}, "fs.inode is per home"),
    ({"hosts": {"h.fnal.gov": {"accounts": {"a": {"home": "relative"}}}}}, "home must be absolute"),
    ({"hosts": {"h.fnal.gov": {"accounts": {"a": {"home": "/data/a", "fs": {"target": "/home"}}}}}},
     "is not below its mount target"),
    ({"bogus": 1}, "unknown key(s) bogus"),
    ({"hosts": {"h.fnal.gov": {"rate_limit": {"count": 0}}}}, "rate_limit needs count >= 1"),
    ({"hosts": {"h.fnal.gov": {"rate_limit": {"style": "rst"}}}}, "rate_limit needs"),
    ({"hosts": {"h.fnal.gov": {"rate_limit": {"burst": 3}}}}, "unknown key(s) burst"),
])
def test_topology_validation(tmp_path, topology, message):
    with pytest.raises(fakefleet().FleetError) as err:
        write_fleet(tmp_path / "f.yaml", topology)
    assert message in str(err.value)


# --- successful sessions -------------------------------------------------------------------------

def test_remote_command_runs_in_sandbox_home(fleet, tmp_path):
    rc, out, err = ssh(fleet, "-o", "BatchMode=yes", "mu2eshift@" + MGR,
                       'echo "$HOME|$(pwd -P)|$(id -un)|$(id -u)|$(hostname)|$(hostname -s)|$USER|$SHELL"')
    assert rc == 0, err
    home = sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift")
    assert str(home).startswith(str(tmp_path / "fleet-root"))
    assert out.strip().split("|") == [str(home), os.path.realpath(str(home)), "mu2eshift", "55438",
                                      MGR, "mu2e-mgr-01", "mu2eshift", "/bin/bash"]


def test_exec_sh_s_payload_on_stdin(fleet):
    # the fake ssh hands stdin to "exec /bin/sh -s", like sshd
    payload = (b'echo "__MU2EDAQ_BEGIN__ n1 mu2eshift"\n'
               b'getent passwd mu2eshift | cut -d: -f1,3,6\n'
               b'read -r line; echo "rest-of-stdin:$line"\n'
               b'more input for the payload\n'
               b'echo "__MU2EDAQ_END__ n1 mu2eshift rc=0"\n')
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, REMOTE, stdin=payload)
    assert rc == 0, err
    lines = out.splitlines()
    begin = lines.index("__MU2EDAQ_BEGIN__ n1 mu2eshift")
    home = sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift")
    assert lines[begin + 1] == "mu2eshift:55438:%s" % home
    # bash (/bin/sh on EL and macOS) reads a non-seekable "-s" script byte by byte, so "read" gets
    # the next line; dash (/bin/sh on Debian/Ubuntu CI runners) reads stdin in blocks and has
    # already consumed it. Payloads must never rely on unread stdin (B's here-document transport
    # does not); this only documents the difference.
    if os.path.basename(os.path.realpath("/bin/sh")) == "dash":
        assert lines[begin + 2] == "rest-of-stdin:"
    else:
        assert lines[begin + 2] == "rest-of-stdin:more input for the payload"
    assert lines[-1] == "__MU2EDAQ_END__ n1 mu2eshift rc=0"


def test_remote_environment_is_sshd_like(fleet):
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, "env")
    assert rc == 0, err
    env = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    assert env["PATH"].split(":")[0] == str(FAKES_BIN)
    assert env["SSH_CONNECTION"].split()[2] == fakefleet().Fleet(fleet["FAKE_FLEET"]).host(MGR).ip
    assert env["TMPDIR"].endswith("/hosts/%s/fs/tmp" % MGR)
    assert env["FAKE_FLEET_HOST"] == MGR and env["FAKE_FLEET_USER"] == "mu2eshift"
    assert env["SHIM_LOG"] == fleet["SHIM_LOG"]
    assert "KRB5CCNAME" not in env, "no delegation: sshd sets no cache"


def test_env_dash_i_keeps_the_fleet_in_login_mode(fleet):
    """The env hook (C-5, D-7): a login-mode payload's "env -i ... PATH=/usr/bin:/bin" keeps the fakes first
    and the fleet context, as the fake runuser does in root mode, so getent/id/stat still answer for the fleet;
    without the hook the account script met the real tools (macOS has no getent at all)."""
    cmd = ("env -i HOME=\"$HOME\" USER=mu2eshift PATH=/usr/bin:/bin /bin/sh -c "
           "'echo \"$PATH|$FAKE_FLEET_HOST|$(id -un)|$(getent passwd mu2edaq | cut -d: -f1,3)\"'")
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, cmd)
    assert rc == 0, err
    path, host, user, ent = out.strip().split("|")
    assert path.split(":")[:3] == [str(FAKES_BIN), "/usr/bin", "/bin"]
    assert (host, user, ent) == (MGR, "mu2eshift", "mu2edaq:51937")
    # Twice through the rewrite (runuser, then the hook) is the same as once.
    lib = fakefleet()
    once = lib.rewrite_env_command(["env", "-i", "PATH=/usr/bin:/bin", "sh"], {"FAKE_FLEET_HOST": MGR})
    assert lib.rewrite_env_command(once, {"FAKE_FLEET_HOST": MGR}) == once


def test_env_hook_is_plain_env_off_the_fleet(tmp_path):
    """Outside a fleet host (no FAKE_FLEET_HOST) the hook is the system env: nothing is added."""
    env = {"PATH": "%s:/usr/bin:/bin" % FAKES_BIN, "HOME": str(tmp_path), "FAKE_FLEET": "/nonexistent",
           "SHIM_LOG": str(tmp_path / "log")}
    rc, out, err = run([str(FAKES_BIN / "env"), "-i", "A=1", "/usr/bin/env"], env)
    assert (rc, out, err) == (0, "A=1\n", "")
    rc, out, _err = run(["/bin/sh", "-c", "env -u FAKE_FLEET | grep -c ^FAKE_FLEET="], env)
    assert out.strip() == "0"
    assert not (tmp_path / "log").exists(), "the hook records nothing"


def test_nfs_clients_share_the_server_home(fleet):
    rc, _, err = ssh(fleet, "mu2etrk@" + MGR, "echo written-on-mgr > marker")
    assert rc == 0, err
    for host in (TRK,):
        rc, out, err = ssh(fleet, "mu2etrk@" + host, "cat marker")
        assert (rc, out) == (0, "written-on-mgr\n"), err
    mgr_home = sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2etrk")
    assert sandbox_home(fleet["FAKE_FLEET"], TRK, "mu2etrk") == mgr_home
    assert sandbox_home(fleet["FAKE_FLEET"], DCS, "mu2eshift") == sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift")
    probe = 'findmnt -no SOURCE,FSTYPE,TARGET -T "$HOME"; stat -c "%i %U %u %a %F" "$HOME"; stat -f -c %T "$HOME"'
    _, on_mgr, _ = ssh(fleet, "mu2eshift@" + MGR, probe)
    _, on_dcs, _ = ssh(fleet, "mu2eshift@" + DCS, probe)
    mgr_lines, dcs_lines = on_mgr.splitlines(), on_dcs.splitlines()
    target = str(sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift").parent)
    assert mgr_lines[0] == "/dev/mapper/almalinux-home xfs %s" % target
    assert dcs_lines[0] == "mu2e-mgr-01.fnal.gov:/home nfs4 %s" % target
    assert mgr_lines[1] == dcs_lines[1], "same inode, owner and mode through NFS"
    inode, user, uid, mode, kind = mgr_lines[1].split(" ", 4)
    assert (user, uid, mode, kind) == ("mu2eshift", "55438", "700", "directory")
    assert (mgr_lines[2], dcs_lines[2]) == ("xfs", "nfs")


def test_local_homes_are_separate(fleet):
    # mc1 workers have local homes: the same account on two hosts never shares a directory
    jump = ["-J", "mu2edaq@" + GW]
    ssh(fleet, *jump, "root@" + W05, "true")
    a = sandbox_home(fleet["FAKE_FLEET"], W05, "mu2etem")
    b = sandbox_home(fleet["FAKE_FLEET"], W16, "mu2etem")
    assert a != b and a.is_dir() and b.is_dir()


# --- failures (messages match what the legacy classifier keys on) ---------------------------------

@pytest.mark.parametrize("dest, expected", [
    ("mu2eshift@nosuch.fnal.gov", "ssh: Could not resolve hostname nosuch.fnal.gov: Name or service not known\n"),
    ("mu2eshift@mu2e-calo-08.fnal.gov", "ssh: connect to host mu2e-calo-08.fnal.gov port 22: Connection refused\n"),
    ("mu2eshift@mu2edaq04.fnal.gov", "ssh: connect to host mu2edaq04.fnal.gov port 22: Connection timed out\n"),
    ("root@" + TRK, "root@%s: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\n" % TRK),
    ("mu2edaq@" + CR01, "ssh: connect to host %s port 22: Connection timed out\n" % CR01),
    ("mu2eshift@" + W05, "ssh: connect to host %s port 22: Connection timed out\n" % W05),
])
def test_direct_failures(fleet, shim_calls, dest, expected):
    rc, out, err = ssh(fleet, dest, "true")
    assert (rc, out, err) == (255, "", expected)
    exit_rec = shim_calls("ssh", events=("exit",))[-1]
    assert exit_rec["rc"] == 255 and exit_rec["result"] in ("dns", "refused", "timeout", "auth_denied")


def test_jump_paths(fleet, shim_calls):
    rc, out, err = ssh(fleet, "-J", "mu2eshift@" + GW, "mu2eshift@" + W05, "hostname")
    assert (rc, out) == (0, W05 + "\n"), err
    assert shim_calls("ssh", events=("exit",))[-1]["jumps"] == ["mu2eshift@" + GW]
    # worker-16 only accepts connections forwarded by a mu2edaq session on the gateway
    rc, out, err = ssh(fleet, "-J", "mu2eshift@" + GW, "mu2edaq@" + W16, "true")
    assert rc == 255
    assert err == ("channel 0: open failed: connect failed: Connection timed out\nstdio forwarding failed\n"
                   "Connection closed by UNKNOWN port 65535\n")
    assert ssh(fleet, "-J", "mu2edaq@" + GW, "mu2edaq@" + W16, "true")[0] == 0
    # the gateway refuses the jump account itself
    rc, out, err = ssh(fleet, "-J", "mu2etrk@" + GW, "mu2eshift@" + W05, "true")
    assert rc == 255
    assert err == ("mu2etrk@%s: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\n"
                   "Connection closed by UNKNOWN port 65535\n" % GW)
    # target refuses the login after a good jump: only the target's message
    rc, out, err = ssh(fleet, "-J", "mu2eshift@" + GW, "mu2edaq@" + CR01, "true")
    assert (rc, err) == (255, "mu2edaq@%s: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\n" % CR01)
    # a dead jump host
    rc, out, err = ssh(fleet, "-J", "mu2edaq@mu2edaq04.fnal.gov", "mu2eshift@" + MGR, "true")
    assert err == ("ssh: connect to host mu2edaq04.fnal.gov port 22: Connection timed out\n"
                   "Connection closed by UNKNOWN port 65535\n")


def test_ssh_config_file_supplies_user_and_proxyjump(fleet, tmp_path):
    if not shutil.which("ssh", path="/usr/bin:/bin:/usr/local/bin"):
        pytest.skip("needs a real ssh client for ssh -G")
    cfg = tmp_path / "ssh_config"
    cfg.write_text("Host %s\n  User mu2edaq\n\nHost mu2e-mc1-worker-*\n  ProxyJump %s\n  User mu2eshift\n"
                   "  GSSAPIAuthentication yes\n  GSSAPIDelegateCredentials no\n" % (GW, GW))
    rc, out, err = ssh(fleet, "-F", str(cfg), W16, "id -un")
    assert rc == 255 and "Permission denied" in err  # worker-16 has no mu2eshift login
    rc, out, err = ssh(fleet, "-F", str(cfg), "-l", "mu2edaq", W16, "id -un")
    assert (rc, out) == (0, "mu2edaq\n"), err
    bad = tmp_path / "bad_config"
    bad.write_text("Host *\n  NoSuchOption yes\n")
    rc, out, err = ssh(fleet, "-F", str(bad), "mu2eshift@" + MGR, "true")
    assert rc == 255 and "bad configuration option" in err.lower()


def test_nologin_shell_and_missing_home(fake_fleet):
    env = fake_fleet({"hosts": {"h1.fnal.gov": {"accounts": {
        "svc": {"shell": "/sbin/nologin"}, "gone": {"home_exists": False}}}}})
    rc, out, err = ssh(env, "svc@h1.fnal.gov", "true")
    assert (rc, out) == (1, "This account is currently not available.\n")
    rc, out, err = ssh(env, "gone@h1.fnal.gov", 'echo "$HOME"; pwd')
    assert rc == 0
    assert err.startswith("Could not chdir to home directory ")
    assert out.splitlines()[0].endswith("/home/gone")
    assert not os.path.exists(out.splitlines()[0])


def test_ssh_dash_n_and_dash_N(fleet):
    rc, out, err = ssh(fleet, "-n", "mu2eshift@" + MGR, "cat; echo done", stdin=b"must-not-arrive\n")
    assert (rc, out) == (0, "done\n"), err
    assert ssh(fleet, "-N", "-o", "ControlMaster=yes", "mu2eshift@" + MGR)[0] == 0
    assert ssh(fleet, "-O", "exit", "mu2eshift@" + MGR)[0] == 0


def test_exit_status_and_stderr_are_relayed(fleet):
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, "echo out; echo err >&2; exit 7")
    assert (rc, out, err) == (7, "out\n", "err\n")
    rc, _, _ = ssh(fleet, "mu2eshift@" + MGR, "kill -9 $$")
    assert rc == 255, "a remote command killed by a signal makes ssh exit 255"


def test_bash_login_shell_reads_bashrc_like_sshd(fleet):
    """Noisy rc files (H-07): bash run by sshd sources ~/.bashrc when it was built with
    SSH_SOURCE_BASHRC (EL, Debian and macOS builds are); the payload must cope."""
    home = sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift")
    (home / ".bashrc").write_text("echo NOISE-FROM-BASHRC\n")
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, REMOTE, stdin=b"echo PAYLOAD\n")
    assert rc == 0, err
    assert out.splitlines()[-1] == "PAYLOAD"
    probe = subprocess.run(["/bin/bash", "-c", "true"], env={"HOME": str(home), "PATH": "/usr/bin:/bin",
                           "SSH_CLIENT": "10.0.0.1 1 22"}, stdout=subprocess.PIPE).stdout.decode()
    assert ("NOISE-FROM-BASHRC" in out) == ("NOISE-FROM-BASHRC" in probe)


def test_tcsh_login_shell_account(fake_fleet):
    if not shutil.which("tcsh", path="/bin:/usr/bin:/usr/local/bin"):
        pytest.skip("tcsh not installed")
    env = fake_fleet({"hosts": {"h1.fnal.gov": {"accounts": {"cshuser": {"shell": "/bin/tcsh"}}}}})
    home = sandbox_home(env["FAKE_FLEET"], "h1.fnal.gov", "cshuser")
    (home / ".cshrc").write_text("echo CSHRC-NOISE\n")
    rc, out, err = ssh(env, "cshuser@h1.fnal.gov", REMOTE, stdin=b"echo PAYLOAD-UNDER-SH\n")
    assert rc == 0, err
    assert out.splitlines() == ["CSHRC-NOISE", "PAYLOAD-UNDER-SH"]


def test_killing_the_fake_ssh_releases_the_caller(fleet):
    proc = subprocess.Popen([str(FAKES_BIN / "ssh"), "mu2eshift@" + MGR, "sleep 30"], env=fleet,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(1.0)
    start = time.monotonic()
    proc.kill()
    proc.communicate(timeout=10)
    assert time.monotonic() - start < 5, "the remote command must not hold the caller's pipes"


def test_hanging_host_and_connect_delay(fake_fleet):
    env = fake_fleet({"hosts": {"stuck.fnal.gov": {"hang": True, "accounts": {"u": {}}},
                                "slow.fnal.gov": {"connect_delay": 1, "accounts": {"u": {}}}}})
    with pytest.raises(subprocess.TimeoutExpired):
        ssh(env, "u@stuck.fnal.gov", "true", timeout=2)
    start = time.monotonic()
    assert ssh(env, "u@slow.fnal.gov", "true")[0] == 0
    assert time.monotonic() - start >= 0.9


def test_rate_limit_refuses_new_connections_per_source(fake_fleet, shim_calls):
    """Contract 1.6: ``rate_limit`` refuses a connection when ``count`` connections from the same source arrived
    within ``window`` seconds (refused ones count); direct and through a jump (channel and ControlMaster styles),
    with the messages the operator tools classify; the window is per source; it clears after ``window``."""
    from mu2edaq_bootstrap.classify import classify

    env = fake_fleet({"hosts": {
        "gw.fnal.gov": {"accounts": {"u": {}}},
        "lim.fnal.gov": {"rate_limit": {"count": 2, "window": 1.5}, "accounts": {"u": {}}},
        "mux.fnal.gov": {"via": ["gw.fnal.gov"], "rate_limit": {"count": 1, "window": 30, "style": "mux"},
                         "accounts": {"u": {}}}}})
    outcomes = [ssh(env, "u@lim.fnal.gov", "true") for _ in range(3)]
    assert [rc for rc, _o, _e in outcomes] == [0, 0, 255]
    assert outcomes[2][2].strip() == "ssh: connect to host lim.fnal.gov port 22: Connection refused"
    assert classify(255, outcomes[2][2], False) == "refused"
    # through a jump: another source, its own window, the jump-to-target leg refused
    rc, _out, err = ssh(env, "-J", "u@gw.fnal.gov", "u@lim.fnal.gov", "true")
    assert rc == 0
    ssh(env, "-J", "u@gw.fnal.gov", "u@lim.fnal.gov", "true")
    rc, _out, err = ssh(env, "-J", "u@gw.fnal.gov", "u@lim.fnal.gov", "true")
    assert rc == 255 and "channel 0: open failed: connect failed: Connection refused" in err
    assert classify(rc, err, False) == "refused"
    # ControlMaster style: only the dead forward reaches the client
    assert ssh(env, "-J", "u@gw.fnal.gov", "u@mux.fnal.gov", "true")[0] == 0
    rc, _out, err = ssh(env, "-J", "u@gw.fnal.gov", "u@mux.fnal.gov", "true")
    assert rc == 255 and err.splitlines() == ["Stdio forwarding request failed: Session open refused by peer",
                                             "Connection closed by UNKNOWN port 65535"]
    assert classify(rc, err, False) == "jump_down"
    exits = shim_calls("ssh", events=("exit",))
    assert [e["result"] for e in exits if e["host"] == "lim.fnal.gov"] == ["ok", "ok", "throttled", "ok", "ok",
                                                                            "throttled"]
    time.sleep(1.6)  # the window has passed for the direct source
    assert ssh(env, "u@lim.fnal.gov", "true")[0] == 0


# --- root path: runuser -----------------------------------------------------------------------

def test_root_path_runuser_env_i_keeps_the_fleet(fleet, shim_calls):
    """The INTERFACES 14.3 root-mode invocation, end to end on a root-owned home."""
    home = sandbox_home(fleet["FAKE_FLEET"], W05, "mu2etem")
    script = ('home=$(getent passwd mu2etem | cut -d: -f6)\n'
              'runuser -u mu2etem -- env -i HOME="$home" USER=mu2etem LOGNAME=mu2etem SHELL=/bin/bash '
              'PATH=/usr/bin:/bin /bin/sh -c \'echo "$(id -un) $(id -u) $HOME"; stat -c "%U %a" "$HOME"; '
              'getent passwd mu2etem | cut -d: -f1\'\n')
    rc, out, err = ssh(fleet, "-J", "mu2edaq@" + GW, "root@" + W05, REMOTE, stdin=script.encode())
    assert rc == 0, err
    assert out.splitlines() == ["mu2etem 48100 %s" % home, "root 700", "mu2etem"]
    ru = shim_calls("runuser")[0]
    assert ru["argv"][:4] == ["-u", "mu2etem", "--", "env"]
    assert ru["env"]["FAKE_FLEET_USER"] == "root"


def test_runuser_refuses_non_root_and_unknown_users(fleet):
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, "runuser -u mu2etrk -- id -un")
    assert rc == 1 and "may not be used by non-root users" in err
    rc, out, err = ssh(fleet, "root@" + MGR, "runuser -u nobody-here -- true")
    assert rc == 1 and "does not exist" in err
    rc, out, err = ssh(fleet, "root@" + MGR, "runuser -l mu2etrk -c 'pwd -P; id -un'")
    assert rc == 0, err
    assert out.splitlines() == [os.path.realpath(str(sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2etrk"))),
                                "mu2etrk"]


def test_rewrite_env_command():
    ff = fakefleet()
    ctx = {"FAKE_FLEET_HOST": "h", "SHIM_LOG": "/l"}
    cmd = ["env", "-i", "HOME=/h", "PATH=/usr/bin:/bin", "/bin/sh", "script"]
    assert ff.rewrite_env_command(cmd, ctx) == [
        "env", "-i", "HOME=/h", "PATH=%s:/usr/bin:/bin" % FAKES_BIN, "FAKE_FLEET_HOST=h", "SHIM_LOG=/l",
        "/bin/sh", "script"]
    assert ff.rewrite_env_command(["env", "-i", "/bin/true"], {})[2] == "PATH=%s:/usr/bin:/bin" % FAKES_BIN
    assert ff.rewrite_env_command(["/bin/sh", "-c", "x"], ctx) == ["/bin/sh", "-c", "x"]


# --- local helpers --------------------------------------------------------------------------------

def test_getent_findmnt_id_on_host_env(fleet):
    env = dict(fleet)
    env.update(on_host_env(fleet["FAKE_FLEET"], W05, "root"))
    rc, out, err = run(["/bin/sh", "-c", "getent passwd | cut -d: -f1 | sort | tr '\\n' ' '; echo; "
                        "getent passwd 48200 | cut -d: -f1; getent passwd nobody-x; echo rc=$?; "
                        "getent group mu2eshift; getent hosts g2gateway01; getent hosts nosuch; echo rc=$?; "
                        "id; id -un mu2etem; hostname -s; findmnt -n -o TARGET -T /"], env)
    assert rc == 0, err
    lines = out.splitlines()
    assert lines[0].split() == ["mu2ebatch", "mu2edaq", "mu2eshift", "mu2etem", "root"]
    assert lines[1] == "mu2ebatch"
    assert lines[2] == "rc=2"
    assert lines[3] == "mu2eshift:x:55438:"
    assert lines[4].split()[1:] == [GW, "g2gateway01"]
    assert lines[5] == "rc=2"
    assert lines[6] == "uid=0(root) gid=0(root) groups=0(root)"
    assert lines[7] == "mu2etem"
    assert lines[8] == "mu2e-mc1-worker-05"
    assert lines[9] == "/"
    batch = sandbox_home(fleet["FAKE_FLEET"], W05, "mu2ebatch")
    assert not batch.exists(), "home_exists: false"


def test_stat_printf_and_terse(fleet):
    env = dict(fleet)
    env.update(on_host_env(fleet["FAKE_FLEET"], MGR, "mu2eshift"))
    home = env["HOME"]
    rc, out, err = run(["/bin/sh", "-c", 'stat --printf="%%U\\t%%G\\t%%a\\n" "%s"; stat -t "%s"' % (home, home)], env)
    assert rc == 0, err
    first, terse = out.splitlines()
    assert first == "mu2eshift\tmu2eshift\t700"
    assert terse.split()[0] == home and terse.split()[4] == "55438"
    rc, _, err = run(["/bin/sh", "-c", "stat -c %i /no/such/path"], env)
    assert rc == 1 and "cannot statx" in err


def test_inode_and_owner_overrides(fake_fleet):
    env = fake_fleet({"hosts": {"h1.fnal.gov": {"accounts": {
        "a": {"fs": {"inode": 1342177408}}, "b": {"owner": "root"}}}}})
    env.update(on_host_env(env["FAKE_FLEET"], "h1.fnal.gov", "root"))
    ha = sandbox_home(env["FAKE_FLEET"], "h1.fnal.gov", "a")
    hb = sandbox_home(env["FAKE_FLEET"], "h1.fnal.gov", "b")
    (hb / "file").write_text("x")
    rc, out, err = run(["/bin/sh", "-c", 'stat -c "%%i %%U" "%s" "%s" "%s/file"' % (ha, hb, hb)], env)
    assert rc == 0, err
    lines = out.splitlines()
    assert lines[0] == "1342177408 a"
    assert lines[1].split()[1] == "root"
    assert lines[2].split()[1] == "b", "files inside the home belong to the account"


def test_sandbox_home_cli(fleet):
    out = subprocess.run([sys.executable, str(FAKES_BIN.parent / "lib" / "fakefleet.py"), "sandbox-home",
                          fleet["FAKE_FLEET"], "mu2e-trk-01", "mu2eshift"], env=fleet,
                         stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    assert out == str(sandbox_home(fleet["FAKE_FLEET"], MGR, "mu2eshift"))


def test_kerberos_caches_are_per_host(fleet):
    script = ('printf "1 mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV\\n" > kt; '
              'kinit -k -t "$HOME/kt" mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV && klist -s && echo "$SHIM_KRB5_ROOT"')
    rc, out, err = ssh(fleet, "mu2eshift@" + MGR, script)
    assert rc == 0, err
    root = out.strip()
    assert root.endswith("/hosts/%s/fs" % MGR)
    assert os.path.isfile(os.path.join(root, "tmp", "krb5cc_55438"))
    # same NFS home, different host: its /tmp has no cache
    assert ssh(fleet, "mu2eshift@" + DCS, "klist -s")[0] == 1
