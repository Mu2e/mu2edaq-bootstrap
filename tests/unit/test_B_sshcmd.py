"""H-05: the per-run ssh_config (GSSAPI only, no delegation, ControlMaster on jumps) and the ssh argv."""

import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import classify, sshcmd  # noqa: E402
from mu2edaq_bootstrap.inventory import Host, load_inventory  # noqa: E402
from mu2edaq_bootstrap.sshcmd import SshConfigError, ssh_argv, write_ssh_config  # noqa: E402

INV = load_inventory(FIX / "mu2e_daq.yaml", [REPO / "config" / "inventory-overrides.yaml"],
                     REPO / "config" / "host-classes.yaml",
                     jump_users={"g2gateway01.fnal.gov": "mu2edaq", "mu2egateway01.fnal.gov": "mu2edaq",
                                 "mu2edaq-gateway.fnal.gov": "mu2edaq"})
SSH = shutil.which("ssh")
needs_ssh = pytest.mark.skipif(SSH is None, reason="OpenSSH client not installed")

EXPECTED_HOST_STAR = [
    "BatchMode yes",
    "PreferredAuthentications gssapi-with-mic",
    "GSSAPIAuthentication yes",
    "GSSAPIDelegateCredentials no",
    "PubkeyAuthentication no",
    "PasswordAuthentication no",
    "KbdInteractiveAuthentication no",
    "StrictHostKeyChecking accept-new",
    "UserKnownHostsFile ~/.ssh/known_hosts",
    "ServerAliveInterval 15",
    "ConnectTimeout 15",
    "ControlMaster no",
    "RequestTTY no",
    "LogLevel INFO",
]


@pytest.fixture
def control_dir():
    # Unix socket paths are short: keep the control directory under /tmp, not under pytest's long tmp_path.
    base = tempfile.mkdtemp(prefix="b5", dir="/tmp")
    yield Path(base) / "cm"
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def cfg(tmp_path, control_dir):
    return write_ssh_config(tmp_path / "run", INV, types.SimpleNamespace(connect_timeout=15, control_dir=str(control_dir)))


def blocks(text):
    """{host-line: [option lines]} of a rendered config."""
    out, current = {}, None
    for line in text.splitlines():
        if line.startswith("Host "):
            current = line
            out[current] = []
        elif line.startswith("    ") and current:
            out[current].append(line.strip())
    return out


def test_config_layout_and_options(cfg, control_dir):
    text = cfg.read_text()
    parsed = blocks(text)
    assert list(parsed) == ["Host g2gateway01.fnal.gov mu2edaq-gateway.fnal.gov mu2egateway01.fnal.gov", "Host *"]
    assert parsed["Host *"] == EXPECTED_HOST_STAR
    jump_block = parsed["Host g2gateway01.fnal.gov mu2edaq-gateway.fnal.gov mu2egateway01.fnal.gov"]
    assert jump_block == ["ControlMaster auto", "ControlPath %s/%%C" % control_dir, "ControlPersist 120"]
    # the jump block precedes Host * so that its ControlMaster wins (ssh_config: first value obtained)
    assert text.index("ControlMaster auto") < text.index("ControlMaster no")
    for forbidden in ("ForwardAgent yes", "GSSAPIDelegateCredentials yes", "PasswordAuthentication yes", "ProxyCommand"):
        assert forbidden not in text


def test_files_and_directories_are_private(cfg, control_dir):
    assert stat.S_IMODE(cfg.stat().st_mode) == 0o600
    assert stat.S_IMODE(control_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(cfg.parent.stat().st_mode) == 0o700
    assert not [p for p in cfg.parent.iterdir() if p.name != "ssh_config"]  # no temporary file left behind


def test_connect_timeout_from_settings(tmp_path, control_dir):
    path = write_ssh_config(tmp_path, INV, types.SimpleNamespace(connect_timeout=7, control_dir=str(control_dir)))
    assert "    ConnectTimeout 7\n" in path.read_text()
    for bad in (0, -1, 601, "soon", True):
        with pytest.raises(SshConfigError):
            write_ssh_config(tmp_path, INV, types.SimpleNamespace(connect_timeout=bad, control_dir=str(control_dir)))


def test_defaults_when_settings_lack_attributes(tmp_path, monkeypatch, control_dir):
    home = control_dir.parent / "h"
    monkeypatch.setenv("HOME", str(home))
    path = write_ssh_config(tmp_path, INV, types.SimpleNamespace())
    assert "ConnectTimeout 15" in path.read_text()
    assert "ControlPath %s/.cache/mu2edaq-bootstrap/cm/%%C" % home in path.read_text()
    assert (home / ".cache" / "mu2edaq-bootstrap" / "cm").is_dir()


def test_no_jump_block_without_jumps(control_dir):
    text = sshcmd.render_ssh_config([], control_dir, 15)
    assert list(blocks(text)) == ["Host *"]


def test_control_dir_too_long_for_a_socket(tmp_path):
    long_dir = "/tmp/" + "x" * 60
    with pytest.raises(SshConfigError, match="too long"):
        write_ssh_config(tmp_path, INV, types.SimpleNamespace(control_dir=long_dir))
    assert not os.path.exists(long_dir)


def test_control_dir_symlink_refused(tmp_path, control_dir):
    control_dir.parent.mkdir(parents=True, exist_ok=True)
    target = control_dir.parent / "real"
    target.mkdir()
    control_dir.symlink_to(target)
    with pytest.raises(SshConfigError, match="plain directory"):
        write_ssh_config(tmp_path, INV, types.SimpleNamespace(control_dir=str(control_dir)))


def test_control_dir_mode_tightened(tmp_path, control_dir):
    control_dir.mkdir(parents=True)
    control_dir.chmod(0o777)
    write_ssh_config(tmp_path, INV, types.SimpleNamespace(control_dir=str(control_dir)))
    assert stat.S_IMODE(control_dir.stat().st_mode) == 0o700


def test_unsafe_run_dir_refused(tmp_path, control_dir):
    with pytest.raises(SshConfigError, match="ProxyJump"):
        write_ssh_config(tmp_path / "my runs", INV, types.SimpleNamespace(control_dir=str(control_dir)))


def test_argv_direct_and_jumped(cfg):
    direct = INV.hosts["mu2e-dl-01.fnal.gov"]
    # Contract 1.7: a direct session never attaches to (or becomes) a ControlMaster.
    assert ssh_argv(cfg, direct, "mu2edaq", "mu2edaq") == [
        "ssh", "-F", str(cfg), "-o", "ControlPath=none", "mu2edaq@mu2e-dl-01.fnal.gov", "exec /bin/sh -s"]
    worker = INV.hosts["mu2e-mc1-worker-16.fnal.gov"]
    assert ssh_argv(cfg, worker, "root", worker.jump_user) == [
        "ssh", "-F", str(cfg), "-J", "mu2edaq@g2gateway01.fnal.gov", "root@mu2e-mc1-worker-16.fnal.gov",
        "exec /bin/sh -s"]
    assert ssh_argv(cfg, worker, "mu2etem", None)[3:5] == ["-J", "g2gateway01.fnal.gov"]
    assert ssh_argv(cfg, worker, "mu2etem", "mu2eshift", remote_cmd="true")[-1] == "true"


def test_argv_port(cfg):
    host = Host("node.example.org", "node", (), "mc2", None, None, port=2222)
    assert ssh_argv(cfg, host, "mu2eshift", None)[3:7] == ["-o", "ControlPath=none", "-p", "2222"]
    host22 = Host("node.example.org", "node", (), "mc2", None, None, port=22)
    assert "-p" not in ssh_argv(cfg, host22, "mu2eshift", None)


@pytest.mark.parametrize(
    "login,jump_user,fqdn,jump",
    [
        ("-oProxyCommand=touch /tmp/x", None, "a.example.org", None),
        ("Mu2eShift", None, "a.example.org", None),
        ("mu2eshift", "-oX=y", "a.example.org", "gw.example.org"),
        ("mu2eshift", None, "-oProxyCommand=x", None),
        ("mu2eshift", None, "a.example.org", "-gw"),
        ("mu2eshift", None, "a..example.org", None),
    ],
)
def test_argv_rejects_option_injection(cfg, login, jump_user, fqdn, jump):
    with pytest.raises(SshConfigError):
        ssh_argv(cfg, Host(fqdn, fqdn.split(".")[0], (), "mc2", jump, jump_user), login, jump_user)


def ssh_G(cfg_path, argv_tail):
    proc = subprocess.run([SSH, "-G", "-F", str(cfg_path)] + argv_tail, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    values = {}
    for line in proc.stdout.splitlines():
        key, _, value = line.partition(" ")
        values.setdefault(key, value)
    return values


NO = ("no", "false")


@needs_ssh
def test_openssh_evaluates_target_options(cfg):
    worker = INV.hosts["mu2e-mc1-worker-05.fnal.gov"]
    argv = ssh_argv(cfg, worker, "mu2etem", worker.jump_user)
    assert argv[:3] == ["ssh", "-F", str(cfg)]
    got = ssh_G(cfg, argv[3:-1])  # same options and destination, minus the remote command
    assert got["user"] == "mu2etem"
    assert got["hostname"] == "mu2e-mc1-worker-05.fnal.gov"
    assert got["proxyjump"] == "mu2edaq@g2gateway01.fnal.gov"
    assert got["batchmode"] == "yes"
    assert got["preferredauthentications"] == "gssapi-with-mic"
    assert got["gssapiauthentication"] == "yes"
    assert got["gssapidelegatecredentials"] == "no"
    assert got["pubkeyauthentication"] in NO
    assert got["passwordauthentication"] in NO
    assert got["kbdinteractiveauthentication"] in NO
    assert got["stricthostkeychecking"] == "accept-new"
    assert got["userknownhostsfile"].endswith("/.ssh/known_hosts")
    assert got["serveraliveinterval"] == "15"
    assert got["connecttimeout"] == "15"
    assert got["controlmaster"] in NO
    assert got["requesttty"] in NO
    assert got["loglevel"] == "INFO"


@needs_ssh
def test_openssh_evaluates_jump_options(cfg, control_dir):
    got = ssh_G(cfg, ["-l", "mu2edaq", "g2gateway01.fnal.gov"])
    assert got["controlmaster"] == "auto"
    assert got["controlpersist"] == "120"
    assert os.path.dirname(got["controlpath"]) == str(control_dir)
    assert len(os.path.basename(got["controlpath"])) == 40  # %C: SHA-1 hex of (local host, host, port, user)
    assert got["gssapidelegatecredentials"] == "no" and got["batchmode"] == "yes"


@needs_ssh
def test_openssh_passes_F_to_the_jump_hop_and_classifier_sees_jump_down(tmp_path, control_dir):
    """Hermetic: loopback only. A closed port plays a dead jump host."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    cfg_path = write_ssh_config(tmp_path, INV, types.SimpleNamespace(connect_timeout=5,
                                                                      control_dir=str(control_dir)))
    host = Host("127.0.0.1", "127", (), "mc2", "127.0.0.1", "mu2edaq")
    argv = ssh_argv(cfg_path, host, "mu2etem", "mu2edaq", remote_cmd="true")
    argv[argv.index("-J") + 1] += ":%d" % port
    verbose = subprocess.run([argv[0], "-v"] + argv[1:], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=60)
    implicit = [line for line in verbose.stderr.splitlines() if "implicit ProxyCommand" in line]
    assert implicit and "-F %s" % cfg_path in implicit[0], verbose.stderr
    plain = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert plain.returncode == 255
    assert "Connection closed by UNKNOWN port 65535" in plain.stderr
    assert classify.classify(plain.returncode, plain.stderr, False) == "jump_down"
    assert classify.classify(verbose.returncode, verbose.stderr, False) == "jump_down"  # debug lines ignored
    direct = Host("127.0.0.1", "127", (), "mc2", None, None, port=port)
    refused = subprocess.run(ssh_argv(cfg_path, direct, "mu2etem", None, remote_cmd="true"),
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert classify.classify(refused.returncode, refused.stderr, False) == "refused", refused.stderr
