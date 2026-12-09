"""H-07: the remote payload under /bin/sh, dash and bash --posix, reached through bash/tcsh login shells with noisy rc
files, in login mode and in root mode (fake runuser); framing, stray output, cleanup and all-or-nothing execution.

Container-only tests (marker ``container``) use the real runuser as root (tests/container/run.sh, or
``docker run -u 0 ... almalinux9-dev python3 -m pytest -m container tests/unit/test_B_payload.py``).
"""

import getpass
import io
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import payload  # noqa: E402
from mu2edaq_bootstrap.payload import (  # noqa: E402
    RC_ABSENT,
    RC_NO_RUNUSER,
    RC_NOT_ROOT,
    RC_SETUP,
    RC_WRONG_LOGIN,
    AccountResult,
    build_payload,
    decode_payload,
    parse_output,
)

pytestmark = pytest.mark.shell

ME = getpass.getuser()
NONCE = "a1b2c3d4e5f60718"
SHELLS = {"sh": ["/bin/sh"], "dash": ["/bin/dash"], "posix": ["/bin/bash", "--posix"]}
AVAILABLE = {name: argv for name, argv in SHELLS.items() if os.path.exists(argv[0])}
WRAPPERS = ["none", "noise", "bash-rc"] + (["tcsh-rc"] if os.path.exists("/bin/tcsh") else [])
ARGS = ["plain", "with space", "it's", "$(touch PWNED)", "`touch PWNED`", "*", "two\nlines", ""]
ENV_REQUIRED = {"HOME", "USER", "LOGNAME", "SHELL", "PATH", "LC_ALL", "MU2EDAQ_PAYLOAD_ACCOUNT", "MU2EDAQ_PAYLOAD_DIR",
                "MU2EDAQ_PAYLOAD_KIND", "MU2EDAQ_PAYLOAD_MODE", "MU2EDAQ_PAYLOAD_TREE"}
ENV_SHELL_MAINTAINED = {"PWD", "OLDPWD", "SHLVL", "_"}
NOISE_WORDS = ("rc-noise", "csh-noise", "pre-noise", "partial line")

SCRIPT = r"""printf 'account=%s mode=%s kind=%s\n' "$MU2EDAQ_PAYLOAD_ACCOUNT" "$MU2EDAQ_PAYLOAD_MODE" "$MU2EDAQ_PAYLOAD_KIND"
printf 'home=%s user=%s logname=%s shell=%s\n' "$HOME" "$USER" "$LOGNAME" "$SHELL"
printf 'path=%s lc_all=%s pwd=%s\n' "$PATH" "$LC_ALL" "$(pwd)"
printf 'argc=%s\n' "$#"
for a in "$@"; do printf '[%s]\n' "$a"; done
if [ -n "$MU2EDAQ_PAYLOAD_TREE" ]; then
    cat "$MU2EDAQ_PAYLOAD_TREE/hello.txt"
    "$MU2EDAQ_PAYLOAD_TREE/bin/tool.sh"
    printf 'f644=%s f755=%s d755=%s\n' "$(find "$MU2EDAQ_PAYLOAD_TREE" -type f -perm 0644 | wc -l | tr -d ' ')" \
        "$(find "$MU2EDAQ_PAYLOAD_TREE" -type f -perm 0755 | wc -l | tr -d ' ')" \
        "$(find "$MU2EDAQ_PAYLOAD_TREE" -type d -perm 0755 | wc -l | tr -d ' ')"
fi
printf 'env=%s\n' "$(env | sed 's/=.*//' | LC_ALL=C sort | tr '\n' ' ')"
if read -r line; then printf 'STOLE STDIN: %s\n' "$line"; fi
printf 'stderr of %s\n' "$MU2EDAQ_PAYLOAD_ACCOUNT" >&2
case $MU2EDAQ_PAYLOAD_ACCOUNT in mu2eother) exit 7 ;; esac
exit 0
"""

BASH_RC = """echo "rc-noise: welcome"
printf 'partial line without a newline'
echo "__MU2EDAQ_BEGIN__ 0000000000000000 mu2eforeign"
echo "__MU2EDAQ_END__ 0000000000000000 mu2eforeign rc=0"
echo "rc-noise on stderr" >&2
"""
CSHRC = """echo "csh-noise: welcome"
echo -n "partial line from csh"
echo "__MU2EDAQ_BEGIN__ ffffffffffffffff mu2eforeign"
echo "csh-noise on stderr" > /dev/stderr
"""

FAKE_RUNUSER = r"""#!/bin/sh
# one record per call: fields separated by US (\037), records terminated by RS (\036); arguments may hold newlines
{ printf 'runuser'; for a in "$@"; do printf '\037%s' "$a"; done; printf '\036'; } >> "${FAKE_RUNUSER_LOG:?}"
[ "$1" = -u ] || { echo "fake runuser: expected -u USER" >&2; exit 1; }
shift 2
[ "$1" = -- ] && shift
exec "$@"
"""
FAKE_ID = r"""#!/bin/sh
case "$1" in
-u) if [ -n "${FAKE_UID:-}" ]; then echo "$FAKE_UID"; exit 0; fi ;;
-un) if [ -n "${FAKE_USER:-}" ]; then echo "$FAKE_USER"; exit 0; fi ;;
esac
for d in /usr/bin /bin; do [ -x "$d/id" ] && exec "$d/id" "$@"; done
exit 1
"""
FAKE_GETENT = r"""#!/bin/sh
[ "$1" = passwd ] || exit 1
while IFS= read -r line; do
    case $line in "$2":*) printf '%s\n' "$line"; exit 0 ;; esac
done < "${FAKE_PASSWD:?}"
exit 2
"""


def write_exe(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


def tree_tar():
    """hello.txt (0600), bin/tool.sh (0700), sub/dir/f.txt (0640), dirs 0700: the payload normalises the modes."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name in ("bin", "sub", "sub/dir"):
            info = tarfile.TarInfo(name)
            info.type, info.mode = tarfile.DIRTYPE, 0o700
            tf.addfile(info)
        for name, data, mode in (("hello.txt", b"hello tree\n", 0o600),
                                 ("bin/tool.sh", b"#!/bin/sh\necho tool ran\n", 0o700),
                                 ("sub/dir/f.txt", b"x\n", 0o640)):
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.uid, info.gid = len(data), mode, 0, 0
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Rig:
    """A temporary world: fake tools, fake passwd, noisy rc files, a private payload tmpdir."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.fakebin = tmp_path / "fakebin"
        self.fakebin.mkdir()
        write_exe(self.fakebin / "runuser", FAKE_RUNUSER)
        write_exe(self.fakebin / "id", FAKE_ID)
        write_exe(self.fakebin / "getent", FAKE_GETENT)
        self.ptmp = tmp_path / "ptmp"
        self.ptmp.mkdir()
        self.home = tmp_path / "home"
        self.home.mkdir()
        (self.home / ".cshrc").write_text(CSHRC)
        self.bash_rc = tmp_path / "bashrc"
        self.bash_rc.write_text(BASH_RC)
        self.runuser_log = tmp_path / "runuser.log"
        self.passwd = tmp_path / "passwd"
        self.passwd.write_text(
            "%s:x:1000:1000:me:%s:/bin/bash\n" % (ME, tmp_path / "myhome")
            + "mu2etest:x:5001:5001:test:/home/mu2etest:/bin/bash\n"
            + "mu2eother:x:5002:5002:other:/home/mu2eother:/bin/tcsh\n"
        )

    def env(self, **extra):
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.home),
            "LANG": "C",
            "MU2EDAQ_PAYLOAD_TMPDIR": str(self.ptmp),
            "MU2EDAQ_PAYLOAD_PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin" % self.fakebin,
            "FAKE_PASSWD": str(self.passwd),
            "FAKE_RUNUSER_LOG": str(self.runuser_log),
        }
        env.update(extra)
        return env

    def run(self, data, shell="sh", wrapper="none", env=None, timeout=60):
        interp = AVAILABLE[shell] + ["-s"]
        inner = " ".join(interp)
        env = dict(env or self.env())
        if wrapper == "none":
            argv = interp
        elif wrapper == "noise":
            argv = ["/bin/sh", "-c", "printf 'pre-noise without newline'; echo pre-noise >&2; exec " + inner]
        elif wrapper == "bash-rc":  # bash sources BASH_ENV for 'bash -c', as EL bash sources .bashrc under sshd
            argv = ["/bin/bash", "-c", "exec " + inner]
            env["BASH_ENV"] = str(self.bash_rc)
        elif wrapper == "tcsh-rc":  # tcsh always reads ~/.cshrc
            argv = ["/bin/tcsh", "-c", "exec " + inner]
        else:
            raise ValueError(wrapper)
        return subprocess.run(argv, input=data, capture_output=True, env=env, timeout=timeout, cwd=str(self.tmp))

    def runuser_calls(self):
        if not self.runuser_log.exists():
            return []
        return [record.split("\x1f")[1:] for record in self.runuser_log.read_text().split("\x1e") if record]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def split_env(body):
    lines = body.split("\n")
    env_lines = [line for line in lines if line.startswith("env=")]
    rest = "\n".join(line for line in lines if not line.startswith("env="))
    names = set(env_lines[0][4:].split()) if env_lines else set()
    return rest, names


def expected_body(account, mode, home, shell, args, tree):
    lines = ["account=%s mode=%s kind=probe" % (account, mode),
             "home=%s user=%s logname=%s shell=%s" % (home, account, account, shell),
             "path=/usr/bin:/bin lc_all=C pwd=/",
             "argc=%d" % len(args)] + ["[%s]" % arg for arg in args]
    if tree:
        lines += ["hello tree", "tool ran", "f644=2 f755=1 d755=4"]
    return "\n".join(lines) + "\n"


def check_result(result, account, mode, home, shell, args, tree, rc=0):
    assert isinstance(result, AccountResult)
    assert result.complete and result.rc == rc, (result.rc, result.stderr)
    rest, names = split_env(result.body)
    assert rest == expected_body(account, mode, home, shell, args, tree)
    assert names - ENV_SHELL_MAINTAINED == ENV_REQUIRED, names
    assert result.stderr == "stderr of %s\n" % account
    assert "STOLE STDIN" not in result.body


def assert_clean(rig, proc):
    out = proc.stdout.decode("utf-8", "replace")
    assert not list(rig.ptmp.iterdir()), "payload work directory left behind"
    assert not (rig.tmp / "PWNED").exists(), "an argument was evaluated by the shell"
    for result in parse_output(out, NONCE).values():
        for word in NOISE_WORDS:
            assert word not in result.body and word not in result.stderr
    assert "mu2eforeign" not in parse_output(out, NONCE)


# ------------------------------------------------------------------------------------------------- shell matrix
@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_login_mode_matrix(rig, shell, wrapper):
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=tree_tar(), args=ARGS,
                         script=SCRIPT)
    proc = rig.run(data, shell=shell, wrapper=wrapper)
    assert proc.returncode == 0, proc.stderr
    results = parse_output(proc.stdout.decode(), NONCE)
    assert set(results) == {ME}
    check_result(results[ME], ME, "login", rig.tmp / "myhome", "/bin/bash", ARGS, tree=True)
    assert rig.runuser_calls() == []
    assert_clean(rig, proc)


@pytest.mark.parametrize("wrapper", WRAPPERS)
@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_root_mode_matrix(rig, shell, wrapper):
    accounts = ["mu2etest", "mu2enosuch", "mu2eother"]
    data = build_payload("probe", nonce=NONCE, accounts=accounts, mode="root", tree_tar=None, args=ARGS,
                         script=SCRIPT)
    proc = rig.run(data, shell=shell, wrapper=wrapper, env=rig.env(FAKE_UID="0", FAKE_USER="root"))
    assert proc.returncode == 0, proc.stderr
    results = parse_output(proc.stdout.decode(), NONCE)
    assert list(results) == accounts  # frames in the order given
    check_result(results["mu2etest"], "mu2etest", "root", "/home/mu2etest", "/bin/bash", ARGS, tree=False)
    check_result(results["mu2eother"], "mu2eother", "root", "/home/mu2eother", "/bin/tcsh", ARGS, tree=False, rc=7)
    absent = results["mu2enosuch"]
    assert (absent.rc, absent.body, absent.reason) == (RC_ABSENT, "", "account absent (no passwd entry)")
    assert "no passwd entry for mu2enosuch" in absent.stderr
    calls = rig.runuser_calls()
    assert len(calls) == 2
    for call, acct, home, login_shell in zip(calls, ("mu2etest", "mu2eother"), ("/home/mu2etest", "/home/mu2eother"),
                                             ("/bin/bash", "/bin/tcsh")):
        workdir = call[call.index("/bin/sh") + 1].rsplit("/", 1)[0]
        assert call == ["-u", acct, "--", "env", "-i", "HOME=" + home, "USER=" + acct, "LOGNAME=" + acct,
                        "SHELL=" + login_shell, "PATH=/usr/bin:/bin", "LC_ALL=C", "MU2EDAQ_PAYLOAD_DIR=" + workdir,
                        "MU2EDAQ_PAYLOAD_TREE=", "MU2EDAQ_PAYLOAD_KIND=probe", "MU2EDAQ_PAYLOAD_MODE=root",
                        "MU2EDAQ_PAYLOAD_ACCOUNT=" + acct, "/bin/sh", workdir + "/run.sh"] + ARGS
        assert workdir.startswith(str(rig.ptmp) + "/mu2edaq-" + NONCE + ".")
    assert_clean(rig, proc)


def test_root_mode_tree_is_world_readable(rig):
    data = build_payload("probe", nonce=NONCE, accounts=["mu2etest"], mode="root", tree_tar=tree_tar(), args=[],
                         script=SCRIPT)
    proc = rig.run(data, env=rig.env(FAKE_UID="0"))
    result = parse_output(proc.stdout.decode(), NONCE)["mu2etest"]
    check_result(result, "mu2etest", "root", "/home/mu2etest", "/bin/bash", [], tree=True)
    assert_clean(rig, proc)


# ------------------------------------------------------------------------------------------------- refusals
def test_root_mode_requires_uid_0(rig):
    data = build_payload("probe", nonce=NONCE, accounts=["mu2etest", "mu2eother"], mode="root", tree_tar=None,
                         args=[], script=SCRIPT)
    proc = rig.run(data, env=rig.env(FAKE_UID="1000"))
    results = parse_output(proc.stdout.decode(), NONCE)
    assert [r.rc for r in results.values()] == [RC_NOT_ROOT, RC_NOT_ROOT]
    assert rig.runuser_calls() == []
    assert_clean(rig, proc)


def test_root_mode_without_runuser(rig, tmp_path):
    toolbox = tmp_path / "toolbox"
    toolbox.mkdir()
    for tool in ("mktemp", "chmod", "rm", "cat", "cut", "sed", "tar", "env", "mkdir"):
        found = shutil.which(tool, path="/usr/bin:/bin")
        assert found, tool
        (toolbox / tool).symlink_to(found)
    for fake in ("id", "getent"):
        (toolbox / fake).symlink_to(rig.fakebin / fake)
    data = build_payload("probe", nonce=NONCE, accounts=["mu2etest"], mode="root", tree_tar=None, args=[],
                         script=SCRIPT)
    proc = rig.run(data, env=rig.env(FAKE_UID="0", MU2EDAQ_PAYLOAD_PATH=str(toolbox)))
    result = parse_output(proc.stdout.decode(), NONCE)["mu2etest"]
    assert (result.rc, result.reason) == (RC_NO_RUNUSER, "runuser is not installed")
    assert_clean(rig, proc)


def test_login_mode_refuses_another_account(rig):
    data = build_payload("probe", nonce=NONCE, accounts=["mu2enotme"], mode="login", tree_tar=None, args=[],
                         script=SCRIPT)
    proc = rig.run(data)
    result = parse_output(proc.stdout.decode(), NONCE)["mu2enotme"]
    assert result.rc == RC_WRONG_LOGIN
    assert "logged in as %s, not mu2enotme" % ME in result.stderr
    assert result.body == ""
    assert_clean(rig, proc)


def test_setup_failure_still_frames_every_account(rig):
    data = build_payload("probe", nonce=NONCE, accounts=["mu2etest", "mu2eother"], mode="root", tree_tar=None,
                         args=[], script=SCRIPT)
    proc = rig.run(data, env=rig.env(FAKE_UID="0", MU2EDAQ_PAYLOAD_TMPDIR="/nonexistent/mu2edaq-test"))
    assert proc.returncode == payload.PAYLOAD_RC_SETUP
    results = parse_output(proc.stdout.decode(), NONCE)
    assert [r.rc for r in results.values()] == [RC_SETUP, RC_SETUP]
    assert all("cannot create a payload directory" in r.stderr for r in results.values())


def test_corrupt_tree_is_a_setup_failure(rig):
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=b"this is not a tar archive",
                         args=[], script=SCRIPT)
    proc = rig.run(data)
    result = parse_output(proc.stdout.decode(), NONCE)[ME]
    assert result.rc == RC_SETUP and "cannot unpack the embedded tree" in result.stderr
    assert proc.returncode == payload.PAYLOAD_RC_SETUP
    assert_clean(rig, proc)


# ------------------------------------------------------------------------------------------------- cleanup and limits
def _in_group(pgid, args):
    """True when a process of process group ``pgid`` runs exactly ``args`` (it has exec'd)."""
    out = subprocess.run(["ps", "-A", "-o", "pgid=,args="], stdout=subprocess.PIPE, universal_newlines=True,
                         timeout=30).stdout
    for line in out.splitlines():
        group, _, cmd = line.strip().partition(" ")
        if group == str(pgid) and cmd.strip() == args:
            return True
    return False


@pytest.mark.parametrize("sig,code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129), (signal.SIGINT, 130)])
@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_signal_removes_the_work_directory(rig, shell, sig, code):
    """The signal goes to the group only once the account script is inside its "sleep 30" (readiness, not a
    fixed delay): a signal that arrives while a child is between fork and exec is held as a pending trap
    flag that exec discards, so that child would run its full 30 s before the payload's trap exits (under
    load a fixed 0.3 s delay hit that window: A2 hand-off R12)."""
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=tree_tar(), args=[],
                         script="echo started\nsleep 30\n")
    proc = subprocess.Popen(AVAILABLE[shell] + ["-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=rig.env(), start_new_session=True)
    proc.stdin.write(data)
    proc.stdin.close()
    deadline = time.monotonic() + 60
    ready = False
    while time.monotonic() < deadline and proc.poll() is None:
        started = any((d / ("out." + ME)).is_file() and b"started" in (d / ("out." + ME)).read_bytes()
                      for d in rig.ptmp.iterdir() if d.is_dir())
        if started and _in_group(proc.pid, "sleep 30"):
            ready = True
            break
        time.sleep(0.05)
    assert ready, "the account script never reached its sleep"
    os.killpg(proc.pid, sig)  # what a closing session or the operator's Ctrl-C delivers to the group
    proc.wait(timeout=20)
    proc.stdout.close()
    proc.stderr.close()
    assert proc.returncode == code
    assert not list(rig.ptmp.iterdir())


@pytest.mark.parametrize("shell", sorted(AVAILABLE))
def test_a_signal_the_account_script_does_not_act_on_is_delayed_not_lost(rig, shell):
    """INTERFACES 17.1 OD-13: a SIGINT that the account script's process does not act on (here: its child ignores
    it and the script waits for that child; in the race of A2 R12, a child that got it between fork and exec)
    is not lost. The payload acts on it once its foreground child returns: exit 130 and the work directory
    removed. The delay is bounded by the account script's run time (and account_timeout)."""
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=tree_tar(), args=[],
                         script="echo started\n(trap '' INT TERM HUP; exec sleep 4)\necho after\n")
    proc = subprocess.Popen(AVAILABLE[shell] + ["-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=rig.env(), start_new_session=True)
    proc.stdin.write(data)
    proc.stdin.close()
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and proc.poll() is None and not _in_group(proc.pid, "sleep 4"):
        time.sleep(0.05)
    assert proc.poll() is None, "the payload ended before its account script slept"
    sent = time.monotonic()
    os.killpg(proc.pid, signal.SIGINT)
    proc.wait(timeout=30)
    waited = time.monotonic() - sent
    out = proc.stdout.read().decode()
    proc.stdout.close()
    proc.stderr.close()
    assert proc.returncode == 130 and waited > 1.0, (proc.returncode, waited)
    assert "__MU2EDAQ_END__" not in out, "the payload exits through its trap, it does not carry on"
    assert not list(rig.ptmp.iterdir())


@pytest.mark.skipif(shutil.which("timeout", path="/usr/bin:/bin") is None, reason="coreutils timeout not installed")
def test_account_timeout(rig):
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=None, args=[],
                         script="sleep 30\n", account_timeout=1)
    started = time.monotonic()
    proc = rig.run(data)
    assert time.monotonic() - started < 15
    assert parse_output(proc.stdout.decode(), NONCE)[ME].rc == 124
    assert_clean(rig, proc)


@pytest.mark.parametrize("shell", [s for s in ("dash", "posix") if s in AVAILABLE])
def test_all_or_nothing_when_an_rc_file_eats_the_head(rig, shell):
    """Whatever prefix a stdin-consuming rc file swallows, the rest runs completely or not at all."""
    marker = rig.tmp / "marker"
    script = 'printf "%%s:%%s" "${MU2EDAQ_PAYLOAD_ACCOUNT:-}" "${MU2EDAQ_PAYLOAD_KIND:-}" >> %s\n' % marker
    data = build_payload("probe", nonce=NONCE, accounts=[ME], mode="login", tree_tar=None, args=[], script=script)
    lines = data.split(b"\n")
    cuts, offset = set(), 0
    for line in lines:
        cuts.add(offset)
        offset += len(line) + 1
    cuts |= set(range(0, len(lines[0]) + len(lines[1]) + 2))  # every byte of the wrapper's first two lines
    cuts |= set(range(len(data) - 60, len(data)))  # and of its tail
    outcomes = {"complete": 0, "inert": 0}
    for cut in sorted(cuts):
        if marker.exists():
            marker.unlink()
        proc = rig.run(data[cut:], shell=shell, timeout=30)
        results = parse_output(proc.stdout.decode("utf-8", "replace"), NONCE)
        ran = marker.read_text() if marker.exists() else None
        if ran is None and not results:
            outcomes["inert"] += 1
        else:
            assert ran == ME + ":probe" and results[ME].ok, "partial execution after cutting %d bytes" % cut
            outcomes["complete"] += 1
        assert not list(rig.ptmp.iterdir()), cut
    assert outcomes["complete"] >= 1 and outcomes["inert"] > 50


# ------------------------------------------------------------------------------------------------- the generated code
def test_wrapper_shape_and_decode_round_trip():
    data = build_payload("status", nonce=NONCE, accounts=["mu2etest"], mode="root", tree_tar=tree_tar(),
                         args=["--json"], script=SCRIPT)
    text = data.decode("ascii")
    lines = text.split("\n")
    assert lines[0] == "# mu2edaq-bootstrap payload (generated)"
    assert lines[1] == "_mdq_code=$(PATH=/usr/bin:/bin:${PATH:-} base64 -d <<'__MU2EDAQ_CODE_%s__'" % NONCE
    assert lines[-3:] == [") || exit 4", 'eval "$_mdq_code"', ""]
    program = decode_payload(data)
    assert program.startswith("# mu2edaq-bootstrap remote payload")
    assert SCRIPT in program
    assert "runuser -u" in program and "env -i HOME=" in program
    with pytest.raises(ValueError):
        decode_payload(b"echo hi\n")


@pytest.mark.skipif(shutil.which("shellcheck") is None and not os.path.exists("/opt/homebrew/bin/shellcheck"),
                    reason="shellcheck not installed")
@pytest.mark.parametrize("mode,tree", [("login", False), ("root", True)])
def test_generated_code_is_shellcheck_clean(tmp_path, mode, tree):
    checker = shutil.which("shellcheck") or "/opt/homebrew/bin/shellcheck"
    data = build_payload("probe", nonce=NONCE, accounts=["mu2etest"], mode=mode,
                         tree_tar=tree_tar() if tree else None, args=["a b"], script="echo hi\n", account_timeout=60)
    (tmp_path / "wrapper.sh").write_bytes(data)
    (tmp_path / "program.sh").write_text(decode_payload(data))
    proc = subprocess.run([checker, "-s", "sh", str(tmp_path / "wrapper.sh"), str(tmp_path / "program.sh")],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


# ------------------------------------------------------------------------------------------------- build validation
@pytest.mark.parametrize(
    "kw,needle",
    [
        ({"nonce": "short"}, "nonce"),
        ({"nonce": "bad nonce with spaces"}, "nonce"),
        ({"mode": "sudo"}, "mode"),
        ({"accounts": []}, "no accounts"),
        ({"accounts": ["mu2etest; rm -rf /"]}, "invalid account"),
        ({"accounts": ["$(id)"]}, "invalid account"),
        ({"accounts": ["a", "a"], "mode": "root"}, "duplicate"),
        ({"accounts": ["a", "b"], "mode": "login"}, "exactly one"),
        ({"tree_tar": b""}, "empty"),
        ({"account_timeout": 0}, "account_timeout"),
        ({"account_timeout": True}, "account_timeout"),
        ({"args": ["nul\0byte"]}, "NUL"),
    ],
)
def test_build_validation(kw, needle):
    base = {"nonce": NONCE, "accounts": ["mu2etest"], "mode": "login", "tree_tar": None, "args": [], "script": "true\n"}
    base.update(kw)
    with pytest.raises(ValueError, match=needle):
        build_payload("probe", **base)


@pytest.mark.parametrize("kind", ["Probe", "../etc", "probe;x", ""])
def test_build_rejects_bad_kinds(kind):
    with pytest.raises(ValueError, match="kind"):
        build_payload(kind, nonce=NONCE, accounts=["mu2etest"], mode="login", tree_tar=None, args=[], script="true\n")


def test_script_containing_the_delimiter_is_refused():
    with pytest.raises(ValueError, match="delimiter"):
        build_payload("probe", nonce=NONCE, accounts=["a"], mode="login", tree_tar=None, args=[],
                      script="echo\n__MU2EDAQ_SCRIPT_%s__\n" % NONCE)


def test_remote_script_lookup(tmp_path):
    (tmp_path / "remote").mkdir()
    (tmp_path / "remote" / "probe.sh").write_text("echo from-share\n")
    data = build_payload("probe", nonce=NONCE, accounts=["a"], mode="login", tree_tar=None, args=[],
                         share_dir=tmp_path)
    assert "echo from-share\n" in decode_payload(data)
    with pytest.raises(FileNotFoundError, match="status"):
        build_payload("status", nonce=NONCE, accounts=["a"], mode="login", tree_tar=None, args=[], share_dir=tmp_path)


def test_new_nonce():
    nonces = {payload.new_nonce() for _ in range(100)}
    assert len(nonces) == 100 and all(len(n) == 16 and n.isalnum() for n in nonces)


# ------------------------------------------------------------------------------------------------- parse_output
def frame(acct, out, err, rc, nonce=NONCE):
    return "\n__MU2EDAQ_BEGIN__ %s %s\n%s\n__MU2EDAQ_STDERR__ %s %s\n%s\n__MU2EDAQ_END__ %s %s rc=%d\n" % (
        nonce, acct, out, nonce, acct, err, nonce, acct, rc)


def test_parse_exact_bodies_and_noise():
    text = ("motd noise\n" + frame("a", '{"x": 1}\n', "log line\n", 0) + "between frames\r\n"
            + frame("b", "no trailing newline", "", 3) + frame("c", "", "", 0) + frame("d", "\n", "\n\n", 0)
            + "trailing noise")
    got = parse_output(text, NONCE)
    assert list(got) == ["a", "b", "c", "d"]
    assert (got["a"].body, got["a"].stderr, got["a"].rc) == ('{"x": 1}\n', "log line\n", 0)
    assert (got["b"].body, got["b"].rc, got["b"].ok) == ("no trailing newline", 3, False)
    assert (got["c"].body, got["c"].stderr, got["c"].ok) == ("", "", True)
    assert (got["d"].body, got["d"].stderr) == ("\n", "\n\n")


def test_parse_ignores_foreign_nonces_and_keeps_them_as_text_inside_frames():
    inner = "__MU2EDAQ_END__ 0000000000000000 a rc=0\n__MU2EDAQ_BEGIN__ 0000000000000000 z\n"
    text = frame("x", "", "", 0, nonce="0000000000000000") + frame("a", inner, "", 0)
    got = parse_output(text, NONCE)
    assert list(got) == ["a"] and got["a"].body == inner


def test_parse_marker_lines_tolerate_crlf():
    text = frame("a", "body", "err", 5).replace("\n__MU2EDAQ", "\r\n__MU2EDAQ").replace("rc=5\n", "rc=5\r\n")
    got = parse_output(text, NONCE)["a"]
    assert got.rc == 5 and got.complete


def test_parse_incomplete_frames():
    cut = frame("a", "line 1\nline 2\n", "", 0)
    truncated = cut[: cut.index("__MU2EDAQ_STDERR__")]
    got = parse_output(truncated, NONCE)["a"]
    assert (got.complete, got.rc, got.reason) == (False, None, "incomplete output")
    assert got.body.startswith("line 1\nline 2")
    # a new BEGIN before END abandons the first frame
    text = "\n__MU2EDAQ_BEGIN__ %s a\npartial\n" % NONCE + frame("b", "ok", "", 0)
    got = parse_output(text, NONCE)
    assert not got["a"].complete and got["b"].ok
    # an END for another account abandons the frame too
    text = "\n__MU2EDAQ_BEGIN__ %s a\nx\n__MU2EDAQ_END__ %s b rc=0\n" % (NONCE, NONCE)
    assert not parse_output(text, NONCE)["a"].complete


def test_parse_frames_without_stderr_section_and_duplicates():
    legacy = "__MU2EDAQ_BEGIN__ %s a\nbody\n__MU2EDAQ_END__ %s a rc=0\n" % (NONCE, NONCE)
    got = parse_output(legacy, NONCE)["a"]
    assert (got.body, got.stderr, got.rc) == ("body", "", 0)
    text = "\n__MU2EDAQ_BEGIN__ %s a\ncut" % NONCE + frame("a", "first", "", 0) + frame("a", "second", "", 1)
    assert parse_output(text, NONCE)["a"].body == "first"


# ------------------------------------------------------------------------------------------------- real runuser
@pytest.mark.container
@pytest.mark.skipif(not (hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("runuser")
                         and shutil.which("getent")), reason="needs root, runuser and getent (container)")
def test_real_runuser_switches_user_with_a_clean_environment(tmp_path):
    script = 'printf "%s|%s|%s|%s\\n" "$(id -un)" "$HOME" "$PATH" "$(cat "$MU2EDAQ_PAYLOAD_TREE/hello.txt")"\n' \
             'env | sed "s/=.*//" | LC_ALL=C sort | tr "\\n" " "\n'
    data = build_payload("probe", nonce=NONCE, accounts=["nobody", "daemon", "mu2enosuch"], mode="root",
                         tree_tar=tree_tar(), args=[], script=script)
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "SECRET_FROM_ROOT": "leak", "HOME": "/root"}
    proc = subprocess.run(["/bin/sh", "-s"], input=data, capture_output=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    got = parse_output(proc.stdout.decode(), NONCE)
    for acct in ("nobody", "daemon"):
        home = subprocess.run(["getent", "passwd", acct], capture_output=True, text=True).stdout.split(":")[5]
        first, names = got[acct].body.split("\n")[:2]
        assert first == "%s|%s|/usr/bin:/bin|hello tree" % (acct, home), got[acct].stderr
        assert "SECRET_FROM_ROOT" not in names
        assert set(names.split()) - ENV_SHELL_MAINTAINED == ENV_REQUIRED
    assert got["mu2enosuch"].rc == RC_ABSENT
    assert not [p for p in Path("/tmp").glob("mu2edaq-%s.*" % NONCE)]
