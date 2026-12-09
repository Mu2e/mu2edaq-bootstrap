"""Stream A0: runtime/lib/common.sh, the shared functions of the helper processes.

Locks (INTERFACES 9.5: concurrent acquisition, stale by dead pid, stale by age, NFS lost
reply, ownerless directories, waiting), df_timeout (both the timeout(1) path and the shell
fallback), df_json_str escaping, df_vercmp/df_is_strict_vtag, df_sha256, df_atomic_write,
df_log, df_rt, df_load_config and the small host/time helpers.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

COMMON = h.LIB / "common.sh"
SH = h.POSIX_SHELLS
shells = pytest.mark.parametrize("shell", SH, ids=h.POSIX_IDS)
# Lock tests are about the algorithm, not the dialect: dash and bash cover it.
LOCK_SHELLS = [s for s in SH if s[0] in ("dash", "bash3", "bash4", "bash5")] or SH[:1]
lock_shells = pytest.mark.parametrize("shell", LOCK_SHELLS, ids=[s[0] for s in LOCK_SHELLS])


def _env(tmp_path, extra=None):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = h.clean_env(home, extra)
    return home, env


def _common(shell, body, env, **kw):
    return h.run_sh(shell[1], ". %s\n%s" % (h.sq(COMMON), body), env, **kw)


@pytest.fixture(scope="module")
def short_host(tmp_path_factory):
    _home, env = _env(tmp_path_factory.mktemp("host"))
    res = _common(SH[0], "df_short_host", env)
    assert res.returncode == 0 and res.stdout.strip()
    return res.stdout.strip()


def _owner(state, name, host, pid, started, person="-"):
    d = state / ("%s.lock" % name)
    d.mkdir(parents=True, exist_ok=True)
    (d / ("owner.%s.%s" % (host, pid))).write_text(
        "host=%s\npid=%s\nstarted=%d\nperson=%s\nversion=v0.9.0\ncmd=test\n"
        % (host, pid, started, person))
    return d


def _dead_pid():
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    return p.pid


# ---------------------------------------------------------------------------------------------
# Locks
# ---------------------------------------------------------------------------------------------
@lock_shells
def test_lock_acquire_state_release(tmp_path, shell, short_host):
    home, env = _env(tmp_path, {"DF_LOCK_PERSON": "alice", "DF_LOCK_VERSION": "v1.2.3",
                                "DF_LOCK_CMD": "mu2edaq-dotfiles install", "USER": "mu2etest"})
    body = r"""
df_lock_state install
df_lock_acquire install 0; echo "acq=$?"
echo "pid=$$"
df_lock_state install
cat "$HOME/.mu2edaq/state/install.lock/owner.$(df_short_host).$$"
df_lock_acquire install 0; echo "reacquire=$?"
df_lock_release install; echo "rel=$?"
df_lock_state install
df_lock_release install; echo "rel2=$?"
ls -a "$HOME/.mu2edaq/state"
"""
    res = _common(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    lines = res.stdout.splitlines()
    pid = [l for l in lines if l.startswith("pid=")][0][4:]
    assert lines[0] == "free" and lines[1] == "acq=0"
    held = lines[3].split()
    assert held[:2] == ["held", "alice@%s:%s" % (short_host, pid)] and held[2] in ("0", "1")
    owner = dict(l.split("=", 1) for l in lines[4:10])
    assert owner["host"] == short_host and owner["pid"] == pid and owner["person"] == "alice"
    assert owner["version"] == "v1.2.3" and owner["cmd"] == "mu2edaq-dotfiles install"
    assert abs(int(owner["started"]) - time.time()) < 30
    assert lines[10:] == ["reacquire=0", "rel=0", "free", "rel2=1", ".", ".."]
    assert (home / ".mu2edaq" / "state").stat().st_mode & 0o777 == 0o750


@lock_shells
def test_lock_busy_when_held_by_live_owner_elsewhere(tmp_path, shell):
    home, env = _env(tmp_path)
    state = home / ".mu2edaq" / "state"
    d = _owner(state, "install", "otherhost", 12345, int(time.time()) - 30, person="bob")
    t0 = time.time()
    res = _common(shell, "df_lock_acquire install 0; echo \"acq=$?\"; df_lock_state install", env)
    assert time.time() - t0 < 5
    assert res.returncode == 0 and res.stderr == ""
    acq, state_line = res.stdout.splitlines()
    assert acq == "acq=3"
    kind, owner, age = state_line.split()
    assert (kind, owner) == ("held", "bob@otherhost:12345") and 29 <= int(age) <= 40
    assert sorted(p.name for p in d.iterdir()) == ["owner.otherhost.12345"]


@lock_shells
def test_lock_stale_by_dead_pid_on_this_host(tmp_path, shell, short_host):
    home, env = _env(tmp_path, {"USER": "mu2etest"})
    state = home / ".mu2edaq" / "state"
    dead = _dead_pid()
    d = _owner(state, "install", short_host, dead, int(time.time()))
    res = _common(shell, "df_lock_state install; df_lock_acquire install 0; echo \"acq=$?\"; "
                         "echo \"pid=$$\"", env)
    assert res.returncode == 0 and res.stderr == ""
    lines = res.stdout.splitlines()
    assert lines[0].split()[:2] == ["stale", "mu2etest@%s:%s" % (short_host, dead)]
    assert lines[1] == "acq=0"
    pid = lines[2][4:]
    assert [p.name for p in d.iterdir()] == ["owner.%s.%s" % (short_host, pid)]
    assert sorted(p.name for p in state.iterdir()) == ["install.lock"], "stale copy not removed"


@lock_shells
def test_live_pid_on_this_host_is_held_until_the_age_limit(tmp_path, shell, short_host):
    home, env = _env(tmp_path)
    state = home / ".mu2edaq" / "state"
    _owner(state, "install", short_host, os.getpid(), int(time.time()) - 60)
    res = _common(shell, "df_lock_acquire install 0; echo \"acq=$?\"", env)
    assert res.stdout == "acq=3\n"
    shutil.rmtree(str(state / "install.lock"))
    _owner(state, "install", short_host, os.getpid(), int(time.time()) - 1801)
    res = _common(shell, "df_lock_acquire install 0; echo \"acq=$?\"", env)
    assert res.stdout == "acq=0\n" and res.stderr == ""


@lock_shells
@pytest.mark.parametrize("name,age,expected", [
    ("install", 1900, "acq=0"), ("install", 1700, "acq=3"),
    ("check", 700, "acq=0"), ("check", 500, "acq=3"),
    ("other", 1900, "acq=0"), ("other", 900, "acq=3"),
])
def test_lock_stale_by_age(tmp_path, shell, name, age, expected):
    home, env = _env(tmp_path)
    _owner(home / ".mu2edaq" / "state", name, "otherhost", 4242, int(time.time()) - age)
    res = _common(shell, "df_lock_state %s; df_lock_acquire %s 0; echo \"acq=$?\"" % (name, name), env)
    assert res.returncode == 0 and res.stderr == ""
    state_line, acq = res.stdout.splitlines()
    assert state_line.split()[0] == ("stale" if expected == "acq=0" else "held")
    assert acq == expected


@lock_shells
def test_lock_lost_reply_means_we_hold_it(tmp_path, shell):
    """mkdir succeeded on the NFS server but the reply was lost: the directory already holds
    our own owner file, so the retry must report success."""
    home, env = _env(tmp_path)
    body = r"""
L="$HOME/.mu2edaq/state/install.lock"; mkdir -p "$L"
printf 'host=%s\npid=%s\nstarted=%s\n' "$(df_short_host)" $$ "$(df_now)" > "$L/owner.$(df_short_host).$$"
df_lock_acquire install 0; echo "acq=$?"
df_lock_release install; echo "rel=$?"; df_lock_state install
"""
    res = _common(shell, body, env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "acq=0\nrel=0\nfree\n", "")


@lock_shells
def test_lock_own_file_next_to_another_owner_is_withdrawn(tmp_path, shell):
    home, env = _env(tmp_path)
    _owner(home / ".mu2edaq" / "state", "install", "otherhost", 777, int(time.time()))
    body = r"""
L="$HOME/.mu2edaq/state/install.lock"
printf 'host=x\n' > "$L/owner.$(df_short_host).$$"
df_lock_acquire install 0; echo "acq=$?"; ls "$L"
"""
    res = _common(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == ["acq=3", "owner.otherhost.777"]


@lock_shells
def test_lock_without_owner_file_is_aged_by_mtime(tmp_path, shell):
    """df_lock_state ages an ownerless lock directory by its mtime (what the TAIL and status
    show): held while younger than DF_LOCK_GRACE, stale after; df_lock_acquire claims an old
    one at once (contract 1.4, review installer-trust-7: a lost mkdir reply left one that blocked
    every host for 30 minutes; the grace is 1.6 (lock))."""
    home, env = _env(tmp_path)
    d = home / ".mu2edaq" / "state" / "install.lock"
    d.mkdir(parents=True)
    res = _common(shell, "df_lock_state install", env)
    assert res.stdout.split()[:2] == ["held", "unknown"]
    old = time.time() - 4000
    os.utime(str(d), (old, old))
    res = _common(shell, "df_lock_state install; df_lock_acquire install 0; echo \"acq=$?\"", env)
    lines = res.stdout.splitlines()
    assert lines[0].split()[:2] == ["stale", "unknown"] and lines[1] == "acq=0"
    assert res.stderr == ""


@lock_shells
def test_lock_lost_mkdir_reply_is_claimed(tmp_path, shell):
    """The NFS server made the directory but the reply was lost; the retransmission got EEXIST
    (a mkdir that creates the directory and then fails stands in for it). The directory is
    ours once it has been ownerless for DF_LOCK_GRACE seconds, also with WAIT 0 (1.6 (lock))."""
    home, env = _env(tmp_path, {"DF_LOCK_GRACE": "1"})
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "mkdir").write_text('#!/bin/sh\nfor a do last=$a; done\ncase $last in\n'
                                '  *.lock) /bin/mkdir "$last" && echo "mkdir: $last: File exists" >&2; exit 1 ;;\n'
                                'esac\nexec /bin/mkdir "$@"\n')
    os.chmod(str(fake / "mkdir"), 0o755)
    env = dict(env, PATH="%s:%s" % (fake, env["PATH"]))
    body = r"""
df_lock_acquire install 0; echo "acq=$?"; ls -A "$HOME/.mu2edaq/state/install.lock" | sed 's/[.][0-9]*$//'
df_lock_release install; echo "rel=$?"; df_lock_state install
"""
    res = _common(shell, body, env)
    host = _common(shell, "df_short_host", env).stdout.strip()
    assert (res.returncode, res.stderr) == (0, ""), res
    assert res.stdout.splitlines() == ["acq=0", "owner.%s" % host, "rel=0", "free"], res.stdout


@lock_shells
def test_lock_waits_for_release(tmp_path, shell):
    home, env = _env(tmp_path)
    holder = subprocess.Popen(
        list(shell[1]) + ["-c", ". %s; df_lock_acquire install 0 || exit 9; echo held; sleep 2; "
                                "df_lock_release install" % h.sq(COMMON)],
        env=env, stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline() == "held\n"
    res = _common(shell, "df_lock_acquire install 0; echo \"nowait=$?\"", env)
    assert res.stdout == "nowait=3\n"
    t0 = time.time()
    res = _common(shell, "df_lock_acquire install 10; echo \"wait=$?\"", env, timeout=30)
    waited = time.time() - t0
    holder.wait(timeout=30)
    assert res.stdout == "wait=0\n" and res.stderr == ""
    assert 0.5 < waited < 8, waited


CRITICAL = r"""
. %(common)s
i=0
while [ $i -lt %(rounds)d ]; do
  df_lock_acquire install 60 || { echo "FAIL $?"; exit 1; }
  if mkdir "$CRIT" 2>/dev/null; then :; else echo VIOLATION; fi
  sleep 0.05
  rmdir "$CRIT" 2>/dev/null
  df_lock_release install || echo RELFAIL
  i=$((i + 1))
done
echo DONE
"""


def _run_contenders(shell, env, n, rounds, timeout=120):
    """Run n contenders; each is reaped as soon as it exits (one thread each), so a contender
    that has finished is dead to kill -0 and not a zombie that still looks alive."""
    script = CRITICAL % {"common": h.sq(COMMON), "rounds": rounds}
    procs = [subprocess.Popen(list(shell[1]) + ["-c", script], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) for _ in range(n)]
    outs = [None] * n

    def reap(i):
        try:
            outs[i] = procs[i].communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            procs[i].kill()
            out, err = procs[i].communicate()
            outs[i] = (out, err + "\n(timed out after %d s)" % timeout)

    threads = [threading.Thread(target=reap, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [(p.returncode, o, e) for p, (o, e) in zip(procs, outs)]


@pytest.mark.slow
@lock_shells
def test_lock_concurrent_acquisition_is_mutually_exclusive(tmp_path, shell):
    home, env = _env(tmp_path)
    env["CRIT"] = str(tmp_path / "critical-section")
    results = _run_contenders(shell, env, n=6, rounds=3)
    assert results == [(0, "DONE\n", "")] * 6, results
    assert sorted(p.name for p in (home / ".mu2edaq" / "state").iterdir()) == []


@pytest.mark.slow
@lock_shells
def test_lock_concurrent_break_of_one_stale_lock(tmp_path, shell, short_host):
    """Many processes find the same stale lock at once: each may break it, exactly one may
    hold it at any time, nobody may remove a lock that another process has just taken, and
    nothing is left behind. (Under 1.5 all contenders could also claim the fresh directory of
    the mkdir winner and all withdraw, round after round: CI run 48350991281, see
    test_R_lock_race.py.)"""
    home, env = _env(tmp_path)
    env["CRIT"] = str(tmp_path / "critical-section")
    state = home / ".mu2edaq" / "state"
    for attempt in range(2):
        _owner(state, "install", short_host, _dead_pid(), int(time.time()))
        results = _run_contenders(shell, env, n=6, rounds=1)
        assert results == [(0, "DONE\n", "")] * 6, (attempt, results)
        assert sorted(p.name for p in state.iterdir()) == [], attempt


@lock_shells
def test_lock_usage_and_state_dir_overrides(tmp_path, shell):
    home, env = _env(tmp_path)
    alt = tmp_path / "alt-home"
    sd = tmp_path / "explicit-state"
    body = (
        'df_lock_acquire "bad name" 0; echo "s1=$?"; df_lock_acquire install x; echo "s2=$?"; '
        'df_lock_state "a/b"; echo "s3=$?"; '
        'DF_HOME=%s; df_lock_acquire install 0; echo "alt=$?"; df_lock_release install; unset DF_HOME; '
        'DF_STATE_DIR=%s; df_lock_acquire check 0; echo "sd=$?"; df_lock_state check | cut -d" " -f1'
        % (h.sq(alt), h.sq(sd)))
    res = _common(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == ["s1=2", "s2=2", "s3=2", "alt=0", "sd=0", "held"]
    assert (alt / ".mu2edaq" / "state").is_dir() and (sd / "check.lock").is_dir()
    assert not (home / ".mu2edaq").exists()


@lock_shells
@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_lock_unwritable_state_dir_is_a_precondition_failure(tmp_path, shell):
    home, env = _env(tmp_path)
    state = home / ".mu2edaq" / "state"
    state.mkdir(parents=True)
    state.chmod(0o500)
    try:
        t0 = time.time()
        res = _common(shell, "df_lock_acquire install 5; echo \"acq=$?\"", env, timeout=60)
        assert res.stdout == "acq=4\n" and res.stderr == ""
        assert time.time() - t0 < 10
    finally:
        state.chmod(0o750)


# ---------------------------------------------------------------------------------------------
# df_timeout
# ---------------------------------------------------------------------------------------------
TIMEOUT_MODES = [("fallback", {"DF_TIMEOUT_FALLBACK": "1"})]
if shutil.which("timeout", path=h.BASE_PATH):
    TIMEOUT_MODES.append(("timeout1", {}))
timeout_modes = pytest.mark.parametrize("mode", TIMEOUT_MODES, ids=[m[0] for m in TIMEOUT_MODES])


@shells
@timeout_modes
def test_timeout_returns_the_command_status(tmp_path, shell, mode):
    _home, env = _env(tmp_path, mode[1])
    body = ('df_timeout 5 true; echo "a=$?"; df_timeout 5 false; echo "b=$?"; '
            'df_timeout 5 sh -c "exit 7"; echo "c=$?"; df_timeout 5 /nonexistent/cmd 2>/dev/null; '
            'echo "d=$?"; df_timeout 0 sh -c "exit 3"; echo "e=$?"; df_timeout x true; echo "f=$?"; '
            'df_timeout 5; echo "g=$?"')
    res = _common(shell, body, env)
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == ["a=0", "b=1", "c=7", "d=127", "e=3", "f=125", "g=125"]


# Commands after df_timeout: bash in posix mode prints a deferred "Killed" job report at the
# next command if the reaping shell's stderr is the caller's. Nothing may appear.
AFTER = '; true; sleep 0; echo after; : >/dev/null; echo done'


@shells
@timeout_modes
def test_timeout_kills_and_returns_124(tmp_path, shell, mode):
    _home, env = _env(tmp_path, mode[1])
    t0 = time.time()
    res = _common(shell, 'df_timeout 1 sleep 20; echo "rc=$?"' + AFTER, env, timeout=60)
    elapsed = time.time() - t0
    assert (res.stdout, res.stderr) == ("rc=124\nafter\ndone\n", "")
    assert elapsed < 4, elapsed
    t0 = time.time()
    res = _common(shell, "df_timeout 1 sh -c 'trap \"\" TERM; exec sleep 20'; echo \"rc=$?\""
                  + AFTER, env, timeout=60)
    elapsed = time.time() - t0
    assert (res.stdout, res.stderr) == ("rc=124\nafter\ndone\n", "")
    assert 2.5 < elapsed < 7, elapsed  # TERM ignored: KILL 2 s later


@shells
@timeout_modes
def test_timeout_keeps_stderr_and_works_under_set_e(tmp_path, shell, mode):
    _home, env = _env(tmp_path, mode[1])
    body = ("set -e; df_timeout 5 sh -c 'echo to-stderr >&2; echo to-stdout; exit 3' || echo \"rc=$?\"; "
            "df_timeout 1 sleep 9 || echo \"rc=$?\"; exec 8>/dev/null; df_timeout 5 true; "
            "echo fd8 >&8 && echo fd8-intact" + AFTER)
    res = _common(shell, body, env, timeout=60)
    assert res.returncode == 0
    assert res.stdout == "to-stdout\nrc=3\nrc=124\nfd8-intact\nafter\ndone\n"
    assert res.stderr == "to-stderr\n"


@shells
@timeout_modes
def test_timeout_passes_stdin_and_does_not_hold_output(tmp_path, shell, mode):
    _home, env = _env(tmp_path, mode[1])
    t0 = time.time()
    res = _common(shell, 'df_timeout 30 cat; out=$(df_timeout 30 echo hi); echo "[$out]"', env,
                  input="PAYLOAD\n", timeout=60)
    assert (res.returncode, res.stdout, res.stderr) == (0, "PAYLOAD\n[hi]\n", "")
    assert time.time() - t0 < 10, "the watchdog must not keep the pipe or the caller waiting"


@shells
def test_timeout_fallback_leaves_no_orphaned_timer(tmp_path, shell):
    """Instant commands make the caller TERM the watchdog right after it starts: the timer
    sleep must still be killed (regression: it was orphaned and held the stderr pipe).

    What is asserted: no "sleep 37" survives, the pipes reach EOF as soon as the shell exits
    (nothing it started holds them), and the calls are fast. The time bound is load-tolerant:
    a TERM that reaches the watchdog after bash checked its pending traps but before "wait"
    blocks is only acted on when the timer ends, so under load one call in a few hundred waits
    for its full 37 s timer (reproduced: 1 of 480 calls, 12 loops of 40 on a loaded macOS
    host). That call is still bounded by the timeout it asked for (the df_timeout contract);
    only the fallback (no timeout(1), i.e. macOS) has the window. At most two such calls are
    tolerated; the old fixed "40 calls in < 30 s" failed at 37.4 s under load (A2 R11, A3 R4).
    """
    _home, env = _env(tmp_path, {"DF_TIMEOUT_FALLBACK": "1"})
    body = ('i=0; while [ $i -lt 40 ]; do t0=$(date +%s); df_timeout 37 true || echo "rc=$?"; '
            'echo "secs=$(($(date +%s) - t0))" >&2; i=$((i + 1)); done; echo ok')
    proc = subprocess.Popen(list(shell[1]) + ["-c", ". %s\n%s" % (h.sq(COMMON), body)], env=dict(env),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        proc.wait(timeout=200)
        exited = time.monotonic()
        # EOF on both pipes right after the shell itself exited: an orphaned timer would hold
        # them until its sleep ends (that would hang "ssh host cmd" in production).
        out, err = proc.communicate(timeout=10)
        assert time.monotonic() - exited < 5, "a process the shell started still holds its pipes"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    secs = [int(line[5:]) for line in err.decode().splitlines() if line.startswith("secs=")]
    rest = [line for line in err.decode().splitlines() if not line.startswith("secs=")]
    assert (proc.returncode, out.decode(), rest, len(secs)) == (0, "ok\n", [], 40)
    slow = [s for s in secs if s >= 5]
    assert len(slow) <= 2 and all(s <= 37 + 2 + 5 for s in slow), secs
    time.sleep(0.5)
    ps = subprocess.run(["ps", "-A", "-o", "args="], capture_output=True, text=True).stdout
    assert [l for l in ps.splitlines() if l.strip() == "sleep 37"] == []


# ---------------------------------------------------------------------------------------------
# df_json_str
# ---------------------------------------------------------------------------------------------
JSON_CASES = (["", "plain", "with space", 'dq"', "back\\slash", "\\\"", "tab\there", "nl\nnl",
               "trail\n", "\r\n", "slash/ok", "dollar $HOME `x` $(y)", "it's", "unicode é ü 漢字 🎉",
               "del\x7f", "%s %d %%", "-n", "*?[a]"] +
              ["ctl%02x:%s" % (c, chr(c)) for c in range(1, 32)])
def _utf8_locale():
    try:
        out = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    names = out.split()
    for want in ("en_US.UTF-8", "en_US.utf8", "C.UTF-8", "C.utf8"):
        if want in names:
            return want
    return None


LOCALES = ["C"] + ([_utf8_locale()] if _utf8_locale() else [])


@shells
@pytest.mark.parametrize("locale", LOCALES)
def test_json_str_round_trips(tmp_path, shell, locale):
    _home, env = _env(tmp_path, {"LC_ALL": locale})
    script = ". %s\nfor i in $(seq 0 %d); do eval \"v=\\$V$i\"; df_json_str \"$v\"; done" % (
        h.sq(COMMON), len(JSON_CASES) - 1)
    for i, s in enumerate(JSON_CASES):
        env["V%d" % i] = s
    res = h.run_sh(shell[1], script, env)
    assert res.returncode == 0 and res.stderr == ""
    lines = res.stdout.split("\n")
    assert lines[-1] == ""
    assert len(lines) - 1 == len(JSON_CASES)
    for want, line in zip(JSON_CASES, lines):
        assert line.startswith('"') and line.endswith('"'), line
        assert json.loads(line) == want, (want, line)
        assert not any(ord(c) < 32 for c in line), "raw control character in %r" % line


# ---------------------------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------------------------
VERCMP = [
    ("v1.2.3", "v1.2.3", "0"), ("v1.2.3", "v1.2.4", "-1"), ("v1.2.4", "v1.2.3", "1"),
    ("v1.10.0", "v1.9.0", "1"), ("v1.02.0", "v1.2.0", "0"), ("v01.0.0", "v1.0.0", "0"),
    ("v0.9.0", "v1.0.0", "-1"), ("v1.0.08", "v1.0.9", "-1"), ("v1.0.09", "v1.0.010", "-1"),
    ("v10.0.0", "v9.99.99", "1"), ("v0.0.0", "v0.0.00", "0"),
    ("v1.0.12345678901234567890", "v1.0.12345678901234567891", "-1"),
    ("v2.0.0", "v10.0.0", "-1"),
]
BAD_TAGS = ["", "v", "1.2.3", "v1.2", "v1.2.3.4", "v1..3", "v.1.2", "v1.2.", "v1.2.3-rc1",
            "V1.2.3", "v1.2.3 ", " v1.2.3", "v1.2.x", "v-1.2.3", "vv1.2.3", "v1.2.3\n"]


@shells
def test_vercmp_and_strict_tags(tmp_path, shell):
    _home, env = _env(tmp_path)
    lines = ["df_vercmp %s %s" % (h.sq(a), h.sq(b)) for a, b, _ in VERCMP]
    lines += ['df_is_strict_vtag %s && echo yes || echo no' % h.sq(t) for t in ["v0.9.0", "v10.20.30"]]
    lines += ['df_is_strict_vtag %s && echo yes || echo no' % h.sq(t) for t in BAD_TAGS]
    lines += ['df_vercmp %s v1.0.0; echo "s=$?"' % h.sq(t) for t in ["1.0.0", "v1.0"]]
    lines += ['df_vercmp v1.0.0 %s; echo "s=$?"' % h.sq(t) for t in ["v1.0.0-1"]]
    res = _common(shell, "\n".join(lines), env)
    assert res.returncode == 0 and res.stderr == ""
    want = [e for _, _, e in VERCMP] + ["yes", "yes"] + ["no"] * len(BAD_TAGS) + ["s=2"] * 3
    assert res.stdout.splitlines() == want


# ---------------------------------------------------------------------------------------------
# Files and hashes
# ---------------------------------------------------------------------------------------------
@shells
def test_sha256(tmp_path, shell):
    _home, env = _env(tmp_path)
    f = tmp_path / "we\\ird name\nx.bin"
    data = bytes(range(256)) * 7
    f.write_bytes(data)
    res = _common(shell, 'df_sha256 "$F"; df_sha256 /nonexistent; echo "s=$?"', dict(env, F=str(f)))
    assert res.stderr == ""
    assert res.stdout.splitlines() == [hashlib.sha256(data).hexdigest(), "s=1"]


def test_sha256_falls_back_to_shasum(tmp_path):
    shasum = shutil.which("shasum")
    if not shasum:
        pytest.skip("shasum not installed")
    _home, env = _env(tmp_path)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "shasum").symlink_to(shasum)
    env["PATH"] = str(bindir) + ":" + os.path.dirname(os.path.realpath(shasum))
    if shutil.which("sha256sum", path=env["PATH"]):
        env["PATH"] = str(bindir)  # shasum is a perl script: it needs perl on PATH
        perl = shutil.which("perl")
        if not perl:
            pytest.skip("perl not found")
        (bindir / "perl").symlink_to(perl)
    f = tmp_path / "data"
    f.write_bytes(b"abc")
    res = _common(SH[0], 'command -v sha256sum >/dev/null && echo HAVE; df_sha256 "$F"', dict(env, F=str(f)))
    assert res.stderr == ""
    assert res.stdout == hashlib.sha256(b"abc").hexdigest() + "\n"


@shells
def test_atomic_write(tmp_path, shell):
    _home, env = _env(tmp_path)
    d = tmp_path / "out"
    d.mkdir()
    (d / "existing").write_text("old\n")
    (d / "existing").chmod(0o644)
    (d / "adir").mkdir()
    body = r"""
printf 'secret\n' | df_atomic_write "$D/new" 600; echo "a=$?"
printf 'line1\nline2' | df_atomic_write "$D/existing" 640; echo "b=$?"
echo x | df_atomic_write "$D/adir" 644; echo "c=$?"
echo x | df_atomic_write "$D/missing/f" 644; echo "d=$?"
echo x | df_atomic_write "$D/f2" 9z; echo "e=$?"
echo x | df_atomic_write "" 644; echo "f=$?"
"""
    res = _common(shell, body, dict(env, D=str(d)))
    assert res.returncode == 0 and res.stderr == ""
    assert res.stdout.splitlines() == ["a=0", "b=0", "c=1", "d=1", "e=2", "f=2"]
    assert (d / "new").read_text() == "secret\n" and (d / "new").stat().st_mode & 0o777 == 0o600
    assert (d / "existing").read_text() == "line1\nline2"
    assert (d / "existing").stat().st_mode & 0o777 == 0o640
    assert sorted(p.name for p in d.iterdir()) == ["adir", "existing", "new"], "temp file left"
    assert list((d / "adir").iterdir()) == []


# ---------------------------------------------------------------------------------------------
# Logging, release directory, configuration, host and time
# ---------------------------------------------------------------------------------------------
@shells
def test_log(tmp_path, shell):
    _home, env = _env(tmp_path)
    res = _common(shell, "df_log info quiet; df_log warn also quiet; df_log error loud one; df_log", env)
    assert res.returncode == 0 and res.stdout == ""
    lines = res.stderr.splitlines()
    assert len(lines) == 1 and lines[0].endswith(": error: loud one"), res.stderr
    res = _common(shell, "df_log info now visible", dict(env, DF_VERBOSE="1"))
    assert res.stdout == "" and res.stderr.endswith(": info: now visible\n")


def _fake_release(tmp_path, name="rel-1"):
    rt = tmp_path / name
    (rt / "libexec").mkdir(parents=True)
    (rt / "lib").mkdir()
    for lib in ("common.sh", "core.sh"):
        shutil.copy(str(h.LIB / lib), str(rt / "lib" / lib))
    shutil.copytree(str(h.GOLDEN), str(rt / "generated"))
    helper = rt / "libexec" / "mu2edaq-probe"
    helper.write_text('#!/bin/sh\nRT=${0%%/libexec/*}\n. "$RT/lib/common.sh"\n"$@"\n')
    helper.chmod(0o755)
    return rt, helper


@shells
def test_rt_resolves_the_physical_release_directory(tmp_path, shell):
    _home, env = _env(tmp_path)
    rt, helper = _fake_release(tmp_path)
    (tmp_path / "current").symlink_to("rel-1")
    via_link = tmp_path / "current" / "libexec" / "mu2edaq-probe"
    real = str(rt.resolve())
    for argv in ([str(helper), "df_rt"], [str(via_link), "df_rt"]):
        res = h.run(list(shell[1]) + argv, env)
        assert (res.returncode, res.stdout, res.stderr) == (0, real + "\n", "")
    res = h.run(list(shell[1]) + [str(helper), "df_rt"], dict(env, DF_RT="/pinned"))
    assert res.stdout == "/pinned\n"
    res = h.run(list(shell[1]) + ["-c", "mu2edaq-probe df_rt"],
                dict(env, PATH=str(tmp_path / "current" / "libexec") + ":" + env["PATH"]))
    assert (res.returncode, res.stdout, res.stderr) == (0, real + "\n", "")


@shells
def test_load_config_matches_the_login_resolution(tmp_path, shell):
    home, env = _env(tmp_path, {"MU2EDAQ_DOTFILES_KRB_TIMEOUT": "42"})
    (home / ".mu2edaq").mkdir()
    (home / ".mu2edaq" / "dotfiles.env").write_text("MU2EDAQ_DOTFILES_BANNER=never\n")
    rt, helper = _fake_release(tmp_path)
    names = [h.KNOB_PREFIX + k for k in h.ALL_KNOBS]
    probe = tmp_path / "probe.sh"
    probe.write_text("df_load_config || exit 9\nprintf '_mu2edaq_rt=%%s\\n' \"$_mu2edaq_rt\"\n%s\n"
                     % h.print_vars_sh(names))
    helper.write_text('#!/bin/sh\nRT=${0%%/libexec/*}\n. "$RT/lib/common.sh"\n. "$1"\n')
    res = h.run(list(shell[1]) + [str(helper), str(probe)], env)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    assert got.pop("_mu2edaq_rt") == str(rt.resolve())
    expected = h.defaults_expected(h.FIXTURE_CONFIG, str(home))
    expected["MU2EDAQ_DOTFILES_KRB_TIMEOUT"] = "42"
    expected["MU2EDAQ_DOTFILES_BANNER"] = "never"
    assert got == expected


@shells
def test_time_and_host_helpers(tmp_path, shell):
    _home, env = _env(tmp_path)
    res = _common(shell, "df_now; df_utc; df_short_host; df_fqdn", env)
    assert res.returncode == 0 and res.stderr == ""
    now, utc, short, fqdn = res.stdout.splitlines()
    assert abs(int(now) - time.time()) < 30
    assert time.strftime("%Y%m%dT", time.gmtime()) == utc[:9] and len(utc) == 16 and utc[-1] == "Z"
    assert short and "." not in short and fqdn.split(".")[0] == short
