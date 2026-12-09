"""Lock races of runtime/lib/common.sh (contract 1.6 (lock), INTERFACES 9.5).

CI run 48350991281 (419df89, alma10, dash) failed test_lock_concurrent_break_of_one_stale_lock:
a contender got status 3 after waiting 60 s. The 1.5 protocol had three defects that let
contenders that are all alive fail to take a free lock, or leave one that nobody breaks:

1. Pile-on (the CI failure): every waiter claimed a lock directory without an owner file at
   once, including the fresh directory of the process that had just won the mkdir and was still
   writing its owner file. When two claimants' renames land before either lists the directory,
   both see two owner files and both withdraw; contenders that retry in step (the same code, the
   same 1 s sleep) repeat that round after round until their WAIT runs out.
2. A waiter broke at most one stale lock per call: when a holder died after that, the waiter
   waited for the full WAIT although the lock was stale.
3. A breaker moved an owner file by name only: an owner file with the stale one's name but fresh
   content (its owner re-acquired, or pid reuse) was deleted, so two processes held the lock.
   Our own name was adopted as it stood, old content included (pid reuse), so the lock looked
   stale to everybody else.

Every test here runs against the 1.5 library unchanged (PATH shims, no test hook) and fails
there; LOCK_LIB selects another library (for example the 1.5 one) to prove it.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402
import lock_stress  # noqa: E402

pytestmark = pytest.mark.shell

COMMON = Path(os.environ.get("LOCK_LIB") or str(h.LIB / "common.sh"))
SH = h.POSIX_SHELLS
LOCK_SHELLS = [s for s in SH if s[0] in ("dash", "bash3", "bash4", "bash5")] or SH[:1]
lock_shells = pytest.mark.parametrize("shell", LOCK_SHELLS, ids=[s[0] for s in LOCK_SHELLS])


def _env(tmp_path, extra=None):
    home = tmp_path / "home"
    (home / ".mu2edaq" / "state").mkdir(parents=True, exist_ok=True)
    return home, h.clean_env(home, extra)


def _state(home):
    return home / ".mu2edaq" / "state"


def _spawn(shell, body, env):
    return subprocess.Popen(list(shell[1]) + ["-c", ". %s\n%s" % (h.sq(COMMON), body)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _run(shell, body, env, timeout=60):
    return h.run_sh(shell[1], ". %s\n%s" % (h.sq(COMMON), body), env, timeout=timeout)


def _short_host(shell, env):
    return _run(shell, "df_short_host", env).stdout.strip()


def _shim(tmp_path, name, body):
    d = tmp_path / "shims"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text("#!/bin/sh\n" + body)
    f.chmod(0o755)
    return d


def _real(cmd):
    for p in ("/usr/bin/" + cmd, "/bin/" + cmd):
        if os.access(p, os.X_OK):
            return p
    raise RuntimeError("no " + cmd)


def _dead_pid():
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    return p.pid


# ---------------------------------------------------------------------------------------------
# 1. Pile-on: contenders in step all withdraw from the same fresh directory
# ---------------------------------------------------------------------------------------------
# The shims force the schedule that contenders retrying in step produce by themselves: every
# claim rename (an owner file moved into install.lock) waits up to 1 s for a second one and
# returns only when both have landed, and removing an owner file (a withdrawal or a release)
# takes 0.3 s, so both claimants list the directory before either has withdrawn (the listing
# is a shell builtin, the rm a fork). Under 1.5 both contenders claim each fresh directory (one
# made it, the other found it ownerless), both see two owner files and both withdraw, round
# after round, until WAIT runs out. Under 1.6 only the directory's creator writes into it.
# A lone claimant waits out both barriers (50 sleeps each), so a slow host stretches one hold to
# several seconds: the barrier counts without forking, WAIT is generous, and DF_LOCK_GRACE is
# raised so a stalled claim never ages the creator's directory past the grace (1.5 ignores
# DF_LOCK_GRACE, so the test still fails there). CI run 48404301225 (GitHub macOS runner, WAIT 12,
# a forking count) timed one contender out while the other finished.
BARRIER_MV = r"""
real=%(real)s
case "$#:$1:$2:$3" in
  3:-f:*/.owner.*.tmp:*/install.lock/owner.*) ;;
  *) exec "$real" "$@" ;;
esac
bar=%(bar)s
count() { set -- "$bar"/$1.*; if [ -e "$1" ]; then n=$#; else n=0; fi; }
: >"$bar/in.$PPID"
i=0; count in; while [ "$n" -lt 2 ] && [ $i -lt 50 ]; do sleep 0.02; i=$((i + 1)); count in; done
"$real" "$@"; s=$?
: >"$bar/done.$PPID"
i=0; count done; while [ "$n" -lt 2 ] && [ $i -lt 50 ]; do sleep 0.02; i=$((i + 1)); count done; done
sleep 0.1
%(rm)s -f "$bar/in.$PPID" "$bar/done.$PPID"
exit $s
"""

SLOW_RM = r"""
case "$*" in *install.lock/owner.*) sleep 0.3 ;; esac
exec %(rm)s "$@"
"""

CONTEND = r"""
df_lock_acquire install %(wait)d || { echo "FAIL $?"; exit 1; }
if mkdir "$CRIT" 2>/dev/null; then :; else echo VIOLATION; fi
sleep 0.2
rmdir "$CRIT"
df_lock_release install || echo RELFAIL
echo DONE
"""


@lock_shells
def test_contenders_in_step_do_not_all_withdraw(tmp_path, shell):
    home, env = _env(tmp_path)
    bar = tmp_path / "barrier"
    bar.mkdir()
    shims = _shim(tmp_path, "mv", BARRIER_MV % {"real": h.sq(_real("mv")), "bar": h.sq(bar),
                                                "rm": h.sq(_real("rm"))})
    _shim(tmp_path, "rm", SLOW_RM % {"rm": h.sq(_real("rm"))})
    env.update(PATH="%s:%s" % (shims, env["PATH"]), CRIT=str(tmp_path / "critical"), DF_LOCK_GRACE="60")
    body = CONTEND % {"wait": 45}
    procs = [_spawn(shell, body, env) for _ in range(2)]
    outs = [p.communicate(timeout=150) for p in procs]
    results = [(p.returncode, o, e) for p, (o, e) in zip(procs, outs)]
    assert results == [(0, "DONE\n", "")] * 2, results
    assert sorted(os.listdir(str(_state(home)))) == []


# ---------------------------------------------------------------------------------------------
# 2. A waiter breaks every stale lock it meets, not only the first
# ---------------------------------------------------------------------------------------------
# The waiter W breaks a stale lock; the shim stops W right after the rmdir of that break until
# the test has let H take the lock and killed H (H's lock is then stale: dead pid, this host).
PAUSE_RMDIR = r"""
real=%(real)s
"$real" "$@"; s=$?
case "$s:$*" in
  0:*/install.lock)
    if [ ! -e %(once)s ]; then
      : >%(once)s
      : >%(paused)s
      i=0; while [ ! -e %(go)s ] && [ $i -lt 300 ]; do sleep 0.05; i=$((i + 1)); done
    fi ;;
esac
exit $s
"""


@lock_shells
def test_waiter_breaks_a_lock_whose_holder_died_after_its_first_break(tmp_path, shell):
    home, env = _env(tmp_path)
    host = _short_host(shell, env)
    dead = _dead_pid()
    lock = _state(home) / "install.lock"
    lock.mkdir()
    (lock / ("owner.%s.%d" % (host, dead))).write_text(
        "host=%s\npid=%d\nstarted=%d\nperson=-\nversion=-\ncmd=t\n" % (host, dead, int(time.time())))
    ctl = {k: tmp_path / k for k in ("once", "paused", "go")}
    shims = _shim(tmp_path, "rmdir", PAUSE_RMDIR % dict(
        real=h.sq(_real("rmdir")), **{k: h.sq(v) for k, v in ctl.items()}))
    w_env = dict(env, PATH="%s:%s" % (shims, env["PATH"]))
    waiter = _spawn(shell, 'df_lock_acquire install 8; echo "acq=$?"', w_env)
    t0 = time.time()
    while not ctl["paused"].exists():
        assert time.time() - t0 < 30 and waiter.poll() is None, "the waiter never broke the lock"
        time.sleep(0.05)
    holder = _spawn(shell, 'df_lock_acquire install 0 || exit 9; echo held; exec sleep 60', env)
    assert holder.stdout.readline() == "held\n"
    holder.send_signal(signal.SIGKILL)
    holder.communicate(timeout=30)
    ctl["go"].write_text("")
    out, err = waiter.communicate(timeout=60)
    assert (out, err) == ("acq=0\n", ""), "the waiter did not break the dead holder's lock"


# ---------------------------------------------------------------------------------------------
# 3. A breaker never deletes a live owner file that carries the stale file's name
# ---------------------------------------------------------------------------------------------
# owner.otherhost.4242 is stale by age (4000 s > 1800 s). Just before the breaker moves it, its
# owner re-acquires: the shim rewrites it with a fresh started= (the same name), then moves it.
REFRESH_MV = r"""
real=%(real)s
case "$#:$1" in
  2:*/install.lock/owner.otherhost.4242)
    printf 'host=otherhost\npid=4242\nstarted=%%s\nperson=bob\nversion=-\ncmd=t\n' "$(date +%%s)" >"$1" ;;
esac
exec "$real" "$@"
"""


@lock_shells
def test_breaker_puts_back_a_fresh_owner_file_with_the_stale_name(tmp_path, shell):
    home, env = _env(tmp_path)
    lock = _state(home) / "install.lock"
    lock.mkdir()
    owner = lock / "owner.otherhost.4242"
    owner.write_text("host=otherhost\npid=4242\nstarted=%d\nperson=bob\nversion=-\ncmd=t\n"
                     % (int(time.time()) - 4000))
    shims = _shim(tmp_path, "mv", REFRESH_MV % {"real": h.sq(_real("mv"))})
    env["PATH"] = "%s:%s" % (shims, env["PATH"])
    res = _run(shell, 'df_lock_acquire install 0; echo "acq=$?"; df_lock_state install', env)
    assert res.stderr == ""
    lines = res.stdout.splitlines()
    assert lines[0] == "acq=3", "the breaker took a lock whose owner had just re-acquired it"
    assert lines[1].split()[:2] == ["held", "bob@otherhost:4242"]
    assert owner.is_file() and "started=%d" % (int(time.time()) - 4000) not in owner.read_text()
    assert sorted(os.listdir(str(_state(home)))) == ["install.lock"]


# ---------------------------------------------------------------------------------------------
# 4. Our own name with a dead predecessor's content is rewritten, not adopted
# ---------------------------------------------------------------------------------------------
@lock_shells
def test_own_name_with_old_content_is_rewritten(tmp_path, shell):
    home, env = _env(tmp_path)
    body = r"""
L="$HOME/.mu2edaq/state/install.lock"; mkdir "$L"
old=$(($(df_now) - 4000))
printf 'host=%s\npid=%s\nstarted=%s\nperson=-\n' "$(df_short_host)" $$ "$old" >"$L/owner.$(df_short_host).$$"
df_lock_acquire install 0; echo "acq=$?"
df_lock_state install | cut -d' ' -f1
"""
    res = _run(shell, body, env)
    assert (res.stdout, res.stderr) == ("acq=0\nheld\n", ""), \
        "a predecessor's owner file with our pid was adopted with its old started="


# ---------------------------------------------------------------------------------------------
# 5. An abandoned ownerless directory: stale after the grace, claimed after the grace
# ---------------------------------------------------------------------------------------------
@lock_shells
def test_abandoned_ownerless_directory_is_stale_after_the_grace(tmp_path, shell):
    home, env = _env(tmp_path, {"DF_LOCK_GRACE": "5"})
    lock = _state(home) / "install.lock"
    lock.mkdir()
    old = time.time() - 30
    os.utime(str(lock), (old, old))
    res = _run(shell, "df_lock_state install", env)
    state, owner, age = res.stdout.split()
    assert (state, owner) == ("stale", "unknown") and 29 <= int(age) <= 40, res.stdout
    res = _run(shell, 'df_lock_acquire install 0; echo "acq=$?"', env)
    assert res.stdout == "acq=0\n"


@lock_shells
def test_fresh_ownerless_directory_belongs_to_its_creator_for_the_grace(tmp_path, shell):
    """A fresh ownerless directory is held (its creator is writing its owner file); a waiter
    watches it for DF_LOCK_GRACE seconds, also with WAIT 0, then claims it (the lost mkdir reply
    of installer-trust-7 is still recovered)."""
    home, env = _env(tmp_path, {"DF_LOCK_GRACE": "2"})
    (_state(home) / "install.lock").mkdir()
    assert _run(shell, "df_lock_state install", env).stdout.split()[:2] == ["held", "unknown"]
    t0 = time.time()
    res = _run(shell, 'df_lock_acquire install 0; echo "acq=$?"', env)
    took = time.time() - t0
    assert res.stdout == "acq=0\n" and res.stderr == ""
    # The clock has whole seconds: a grace of 2 s is at least 1 s of watching (1.5 claimed at once).
    assert 0.9 < took < 8, took


# ---------------------------------------------------------------------------------------------
# 6. Bounded stress (tests/fixtures/A0/lock_stress.py): many contenders, noise, crashes
# ---------------------------------------------------------------------------------------------
@pytest.mark.slow
@lock_shells
@pytest.mark.parametrize("mode", ["stale-noise", "free-iter", "kill"])
def test_lock_stress_bounded(tmp_path, shell, mode, capsys):
    argv = ["--lib", str(COMMON), "--shell", shell[1][0], "--rounds", "8", "--contenders", "6",
            "--wait", "60"]
    if len(shell[1]) > 1:
        pytest.skip("lock_stress runs a shell binary without arguments")
    if mode == "stale-noise":
        argv += ["--noise", "20", "--shim-noise", "5"]
    elif mode == "free-iter":
        argv += ["--scenario", "free", "--iterations", "3", "--noise", "10"]
    else:
        argv += ["--kill", "1.0", "--grace", "2"]
    rc = lock_stress.main(argv)
    out = capsys.readouterr().out
    assert rc == 0, out
