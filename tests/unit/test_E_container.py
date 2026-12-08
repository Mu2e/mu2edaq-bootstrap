"""Container self-checks (stream E): run only inside tests/container/run.sh alma9|alma10.

They prove the image matches INTERFACES section 15: an unprivileged user with a real home, a
writable copy of the repository, no network, and the required shells and tools.
"""

import os
import pwd
import shutil
import subprocess
import sys

import pytest

from helpers import layout

pytestmark = pytest.mark.container

TOOLS = ("bash", "tcsh", "python3", "kinit", "klist", "kdestroy", "gpg", "git", "ssh", "findmnt",
         "runuser", "ps", "pgrep", "diff", "find", "which", "hostname", "tar", "sha256sum", "timeout",
         "setsid", "getent", "stat")


def os_release():
    data = {}
    with open("/etc/os-release") as fh:
        for line in fh:
            key, _, val = line.strip().partition("=")
            data[key] = val.strip('"')
    return data


def test_platform_matches_the_target():
    target = os.environ["MU2EDAQ_TEST_CONTAINER"]
    rel = os_release()
    assert rel["ID"] == "almalinux"
    assert target == "alma" + rel["VERSION_ID"].split(".")[0]
    if target == "alma9":
        assert sys.version_info[:2] == (3, 9), "EL9 system python is the 3.9 reference"
    else:
        assert sys.version_info >= (3, 12)


def test_unprivileged_user_with_a_real_home():
    uid = os.getuid()
    assert uid != 0
    entry = pwd.getpwuid(uid)
    assert entry.pw_name == "mu2etest"
    assert os.environ["HOME"] == entry.pw_dir == "/home/mu2etest"
    assert os.access(entry.pw_dir, os.W_OK)


def test_work_tree_is_a_writable_copy():
    assert os.getcwd() == "/work"
    probe = "/work/.write-probe"
    with open(probe, "w") as fh:
        fh.write("x")
    os.unlink(probe)
    with pytest.raises(OSError):
        open("/src/.write-probe", "w")
    head = subprocess.run(["git", "rev-parse", "HEAD"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert head.returncode == 0, "the copy is a snapshot git repository"
    assert not os.path.exists("/work/venv") and not os.path.exists("/work/.pytest_cache")


def test_no_network():
    """run.sh uses --network none: no route anywhere (the kernel may still list down tunnel
    devices such as tunl0 or sit0, so the routing table is what counts)."""
    import errno
    import socket
    for family, addr in ((socket.AF_INET, ("192.0.2.1", 9)), (socket.AF_INET6, ("2001:db8::1", 9))):
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            with pytest.raises(OSError) as err:
                sock.connect(addr)  # UDP connect sends nothing; it only needs a route
            assert err.value.errno in (errno.ENETUNREACH, errno.EADDRNOTAVAIL, errno.EHOSTUNREACH)
        finally:
            sock.close()


def test_required_tools():
    missing = [t for t in TOOLS if not shutil.which(t)]
    assert missing == []


def test_shells_and_required_shells():
    path, version = layout.find_bash()
    assert version[0] >= 5 and version[:2] >= (5, 1)
    assert layout.shell_path("tcsh")
    required = os.environ["MU2EDAQ_TEST_REQUIRE_SHELLS"].split()
    assert {"bash", "sh", "posix", "tcsh"} <= set(required)
    assert ("dash" in required) == bool(shutil.which("dash"))
    out = subprocess.run(["tcsh", "--version"], stdout=subprocess.PIPE).stdout.decode()
    assert out.startswith("tcsh 6.2"), out


def test_real_mit_krb5_messages_match_the_fakes(tmp_path):
    """The fake klist/kdestroy wording is taken from MIT krb5; check it against the real tools."""
    env = {"PATH": "/usr/bin:/bin", "KRB5CCNAME": "FILE:%s/nocache" % tmp_path, "HOME": str(tmp_path)}
    klist = subprocess.run(["klist"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert klist.returncode == 1
    assert klist.stderr.decode().startswith("klist: No credentials cache found")
    kdestroy = subprocess.run(["kdestroy"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert kdestroy.returncode == 0
    assert kdestroy.stderr.decode() == "kdestroy: No credentials cache found while destroying cache\n"
