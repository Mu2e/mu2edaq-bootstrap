#!/usr/bin/env python3
"""Stress harness for the df_lock protocol of runtime/lib/common.sh (INTERFACES 9.5).

Each round starts N contender shells on one fresh state directory (by default after planting a
stale lock: an owner file of a dead pid on this host). Each contender runs, ITERATIONS times:
``df_lock_acquire install WAIT``, a critical section that must be exclusive (``ln -s $$ CRIT``
must succeed, unless the holder it names is dead: killed inside by ``--kill``; it is held HOLD
seconds), ``df_lock_release install``; then prints DONE. A round fails if
any contender does not finish with exactly ``DONE`` (``FAIL <status>``, ``VIOLATION``,
``RELFAIL``), if a contender outlives the round's deadline, or if anything but the empty state
directory is left behind. A failing round prints the lock directory and the contenders' output.

Scheduling noise widens the race windows:

* ``--noise MS``: every step of the protocol sleeps 0..MS ms first, through the test hook
  ``_df_lock_hook`` of common.sh 1.6 (a library without the hook gets no hook noise);
* ``--shim-noise MS``: mkdir, mv, rm and rmdir run through PATH shims that sleep 0..MS ms
  before and after the real command (works with any library, e.g. the 1.5 one from git).

``--kill P`` kills (SIGKILL) one random contender with probability P per round at a random
time: the others must still finish, which needs the dead holder's lock to be broken as stale.
Contenders are reaped as they exit (``--reap prompt``, the default), so a dead process is dead to
``kill -0``; ``--reap ordered`` waits for them in start order as the 1.5 pytest test did, which
leaves the early finishers as zombies that ``kill -0`` still finds.

usage::

    python3 tests/fixtures/A0/lock_stress.py [--shell PATH]... [--rounds N] [--contenders N]
        [--iterations N] [--wait S] [--hold S] [--scenario stale|free] [--noise MS]
        [--shim-noise MS] [--kill P] [--reap prompt|ordered] [--parallel N] [--lib FILE]
        [--seed N] [--keep] [--json]

Examples::

    python3 tests/fixtures/A0/lock_stress.py --rounds 300            # dash and bash found here
    python3 tests/fixtures/A0/lock_stress.py --shell /usr/bin/dash --noise 20 --parallel 4
    git show 419df89:runtime/lib/common.sh > /tmp/common-1.5.sh       # contract 1.5
    python3 tests/fixtures/A0/lock_stress.py --lib /tmp/common-1.5.sh --shim-noise 20 --rounds 500

Exit status: 0 no failing round, 1 at least one, 2 usage. Python 3.9, standard library only.
"""

import argparse
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
COMMON = REPO / "runtime" / "lib" / "common.sh"
BASE_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"

# The contender. Hook noise: a linear congruential generator in shell arithmetic (dash has no
# $RANDOM), seeded per process, so the delays cost no fork unless they are non-zero.
CONTENDER = r"""
. %(common)s
_ln=$(( ($$ * 2654435761 + %(seed)d) %% 2147483648 ))
_df_lock_hook() {
  [ %(noise)d -gt 0 ] || return 0
  _ln=$(( (_ln * 1103515245 + 12345) %% 2147483648 ))
  _ld=$(( (_ln / 65536) %% (%(noise)d + 1) ))
  [ "$_ld" -eq 0 ] || sleep "$(printf '0.%%03d' "$_ld")"
}
i=0
while [ $i -lt %(iterations)d ]; do
  df_lock_acquire install %(wait)d || { echo "FAIL $?"; exit 1; }
  # The critical section is a symlink naming its holder, made exclusively (ln -s fails if it
  # exists). Finding one is a violation if its holder is alive; a dead holder was killed
  # inside (--kill) and its lock was rightly broken as stale.
  if ! ln -s "$$" "$CRIT" 2>/dev/null; then
    _h=$(readlink "$CRIT" 2>/dev/null)
    if [ -n "$_h" ] && ! kill -0 "$_h" 2>/dev/null; then
      echo "$_h" >>"$CRIT.takeover"
      rm -f "$CRIT"
      ln -s "$$" "$CRIT" 2>/dev/null || echo "VIOLATION $_h"
    else
      echo "VIOLATION ${_h:-?}"
    fi
  fi
  sleep %(hold)s
  rm -f "$CRIT"
  df_lock_release install || echo RELFAIL
  i=$((i + 1))
done
echo DONE
"""

SHIM = r"""#!/bin/sh
# lock_stress.py shim: sleep 0..MAX ms before and after the real command.
d=$(( ($$ * 7919 + $PPID * 104729) %% (%(max)d + 1) ))
[ "$d" -eq 0 ] || sleep "$(printf '0.%%03d' "$d")"
for p in /usr/bin/%(cmd)s /bin/%(cmd)s; do [ -x "$p" ] && break; done
"$p" "$@"
s=$?
d=$(( ($$ * 104729 + $PPID * 7919) %% (%(max)d + 1) ))
[ "$d" -eq 0 ] || sleep "$(printf '0.%%03d' "$d")"
exit $s
"""


def sq(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def find_shells():
    found = []
    for name, cands in (("dash", ["/usr/bin/dash", "/bin/dash"]),
                        ("bash", ["/usr/bin/bash", "/bin/bash", "/opt/homebrew/bin/bash",
                                  "/usr/local/bin/bash"])):
        for c in cands:
            if os.access(c, os.X_OK):
                found.append(c)
                break
    return found


def dead_pid():
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"])
    p.wait()
    return p.pid


def short_host(lib):
    res = subprocess.run(["/bin/sh", "-c", ". %s; df_short_host" % sq(lib)], capture_output=True,
                         text=True, timeout=30)
    return res.stdout.strip()


def make_shims(root, max_ms):
    d = Path(root) / "shims"
    d.mkdir()
    for cmd in ("mkdir", "mv", "rm", "rmdir"):
        f = d / cmd
        f.write_text(SHIM % {"max": max_ms, "cmd": cmd})
        f.chmod(0o755)
    return d


def describe_lock(state):
    lines = []
    for p in sorted(Path(state).iterdir()):
        lines.append("    %s%s" % (p.name, "/" if p.is_dir() else ""))
        if p.is_dir():
            for q in sorted(p.iterdir()):
                try:
                    body = q.read_text().strip().replace("\n", " ")
                except OSError as e:
                    body = str(e)
                lines.append("      %s: %s" % (q.name, body))
    return lines


def run_round(args, shell, rnd, host, shim_dir):
    rng = random.Random(args.seed * 100003 + rnd)
    tmp = Path(tempfile.mkdtemp(prefix="lock_stress."))
    home = tmp / "home"
    state = home / ".mu2edaq" / "state"
    state.mkdir(parents=True)
    env = {"PATH": BASE_PATH, "HOME": str(home), "LC_ALL": "C", "CRIT": str(tmp / "critical")}
    if args.grace is not None:
        env["DF_LOCK_GRACE"] = str(args.grace)
    if shim_dir:
        env["PATH"] = "%s:%s" % (shim_dir, BASE_PATH)
    if args.scenario == "stale":
        d = state / "install.lock"
        d.mkdir()
        pid = dead_pid()
        (d / ("owner.%s.%d" % (host, pid))).write_text(
            "host=%s\npid=%d\nstarted=%d\nperson=-\nversion=-\ncmd=lock_stress\n"
            % (host, pid, int(time.time())))
    script = CONTENDER % {"common": sq(args.lib), "iterations": args.iterations, "wait": args.wait,
                          "hold": args.hold, "noise": args.noise, "seed": rng.randrange(1 << 30)}
    t0 = time.time()
    deadline = args.wait * (args.iterations + 1) + 60
    procs = [subprocess.Popen([shell, "-c", script], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
             for _ in range(args.contenders)]
    victim = None
    if args.kill and rng.random() < args.kill:
        victim = rng.randrange(len(procs))

        def killer(p=procs[victim], delay=rng.uniform(0.0, 1.5)):
            time.sleep(delay)
            if p.poll() is None:
                p.send_signal(signal.SIGKILL)

        threading.Thread(target=killer, daemon=True).start()
    results = [None] * len(procs)

    def collect(i):
        try:
            out, err = procs[i].communicate(timeout=deadline)
            results[i] = (procs[i].returncode, out, err)
        except subprocess.TimeoutExpired:
            procs[i].kill()
            out, err = procs[i].communicate()
            results[i] = ("timeout", out, err)

    if args.reap == "ordered":
        for i in range(len(procs)):
            collect(i)
    else:
        threads = [threading.Thread(target=collect, args=(i,)) for i in range(len(procs))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    duration = time.time() - t0
    problems = []
    for i, (rc, out, err) in enumerate(results):
        if i == victim and rc == -signal.SIGKILL:
            continue
        if (rc, out, err) != (0, "DONE\n", ""):
            problems.append("contender %d (pid %d): rc=%s out=%r err=%r"
                            % (i, procs[i].pid, rc, out, err))
    leftovers = sorted(p.name for p in state.iterdir())
    killed_ok = victim is not None and results[victim][0] == -signal.SIGKILL
    takeovers = []
    tk = tmp / "critical.takeover"
    if tk.exists():
        takeovers = tk.read_text().split()
    if takeovers and not (killed_ok and set(takeovers) == {str(procs[victim].pid)}):
        problems.append("critical section taken over from %s (killed: %s)"
                        % (takeovers, procs[victim].pid if killed_ok else None))
    if killed_ok:
        # The killed contender may leave what it had in hand: its temporary owner file, its
        # private stale directory, or the lock itself (its own owner file, or none if it died
        # between mkdir and the owner file) when nobody needed the lock after its death. Its
        # file next to anybody else's, or anybody else's file, is a failure.
        mine = "%s.%d" % (host, procs[victim].pid)
        allowed = {".owner.%s.tmp" % mine, "install.lock.stale.%s" % mine, "install.lock"}
        lock = state / "install.lock"
        if lock.is_dir() and not set(p.name for p in lock.iterdir()) <= {"owner." + mine}:
            problems.append("lock left with other owners: %s"
                            % sorted(p.name for p in lock.iterdir()))
        leftovers = [n for n in leftovers if n not in allowed]
    if leftovers:
        problems.append("left behind in the state directory: %s" % leftovers)
    record = {"shell": shell, "round": rnd, "seconds": round(duration, 2), "ok": not problems,
              "killed": victim if killed_ok else None, "takeover": bool(takeovers)}
    if problems:
        record["problems"] = problems
        record["state"] = describe_lock(state)
        record["kept"] = str(tmp)
    if not problems and not args.keep:
        shutil.rmtree(str(tmp), ignore_errors=True)
    return record


def percentile(values, q):
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, int(q * len(v)))]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", default=str(COMMON), help="common.sh to test (default: this tree's)")
    ap.add_argument("--shell", action="append", help="shell to run the contenders (repeatable; "
                    "default: dash and bash, where found)")
    ap.add_argument("--rounds", type=int, default=100, help="rounds per shell (default 100)")
    ap.add_argument("--contenders", type=int, default=6, help="contenders per round (default 6)")
    ap.add_argument("--iterations", type=int, default=1,
                    help="acquisitions per contender (default 1)")
    ap.add_argument("--wait", type=int, default=60, help="df_lock_acquire WAIT (default 60)")
    ap.add_argument("--hold", default="0.05", help="seconds in the critical section (default 0.05)")
    ap.add_argument("--scenario", choices=("stale", "free"), default="stale",
                    help="plant a stale lock (dead pid) before each round (default) or not")
    ap.add_argument("--noise", type=int, default=0, help="hook delays of 0..MS ms (default 0)")
    ap.add_argument("--shim-noise", type=int, default=0,
                    help="mkdir/mv/rm/rmdir shim delays of 0..MS ms (default 0)")
    ap.add_argument("--kill", type=float, default=0.0,
                    help="probability per round of killing one contender (default 0)")
    ap.add_argument("--reap", choices=("prompt", "ordered"), default="prompt",
                    help="reap contenders as they exit (default) or in start order")
    ap.add_argument("--grace", type=int, default=None, help="DF_LOCK_GRACE for the contenders")
    ap.add_argument("--parallel", type=int, default=1, help="rounds run at once (default 1)")
    ap.add_argument("--seed", type=int, default=1, help="seed of the noise and kills (default 1)")
    ap.add_argument("--keep", action="store_true", help="keep every round's directory")
    ap.add_argument("--json", action="store_true", help="print one JSON summary at the end")
    args = ap.parse_args(argv)
    if args.rounds < 1 or args.contenders < 1 or args.iterations < 1 or args.parallel < 1:
        ap.error("counts must be positive")
    args.lib = str(Path(args.lib).resolve())
    if not os.path.isfile(args.lib):
        ap.error("no such library: %s" % args.lib)
    shells = args.shell or find_shells()
    if not shells:
        ap.error("no shell found; give --shell")
    host = short_host(args.lib)
    if not host:
        print("lock_stress: df_short_host failed", file=sys.stderr)
        return 2
    shim_root = tempfile.mkdtemp(prefix="lock_stress_shims.") if args.shim_noise else None
    shim_dir = str(make_shims(shim_root, args.shim_noise)) if shim_root else None
    summary = {"lib": args.lib, "rounds": args.rounds, "contenders": args.contenders,
               "iterations": args.iterations, "scenario": args.scenario, "noise_ms": args.noise,
               "shim_noise_ms": args.shim_noise, "kill": args.kill, "reap": args.reap,
               "shells": {}}
    failed = 0
    try:
        for shell in shells:
            t0 = time.time()
            with ThreadPoolExecutor(args.parallel) as ex:
                records = list(ex.map(lambda r: run_round(args, shell, r, host, shim_dir),
                                      range(args.rounds)))
            bad = [r for r in records if not r["ok"]]
            failed += len(bad)
            secs = [r["seconds"] for r in records]
            for r in bad:
                print("FAILED round %d (%s, %.1f s, kept %s)" % (r["round"], shell, r["seconds"],
                                                                r["kept"]))
                for line in r["problems"] + r["state"]:
                    print("  " + line)
            entry = {"rounds": len(records), "failed": len(bad),
                     "killed": sum(1 for r in records if r["killed"] is not None),
                     "killed_inside": sum(1 for r in records if r["takeover"]),
                     "seconds_p50": percentile(secs, 0.5), "seconds_p90": percentile(secs, 0.9),
                     "seconds_max": max(secs), "wall": round(time.time() - t0, 1)}
            summary["shells"][shell] = entry
            if not args.json:
                print("%s: %d rounds, %d failed (%.2f%%), %d with a killed contender (%d killed "
                      "inside the critical section); round seconds p50 %.2f p90 %.2f max %.2f; "
                      "%.0f s"
                      % (shell, entry["rounds"], entry["failed"],
                         100.0 * entry["failed"] / entry["rounds"], entry["killed"],
                         entry["killed_inside"],
                         entry["seconds_p50"], entry["seconds_p90"], entry["seconds_max"],
                         entry["wall"]))
            sys.stdout.flush()
    finally:
        if shim_root:
            shutil.rmtree(shim_root, ignore_errors=True)
    if args.json:
        print(json.dumps(summary, indent=1, sort_keys=True))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
