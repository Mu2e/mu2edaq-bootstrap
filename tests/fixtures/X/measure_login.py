#!/usr/bin/env python3
"""Measure the login cost of a REAL dev install with the REAL helpers (stream X, DESIGN B.13).

    python3 tests/fixtures/X/measure_login.py [--runs N] [--json]

Installs this tree into a temporary account (tests/fixtures/X/x_helpers.py: shims for kinit/klist/kdestroy/curl/bao,
a group keytab, the update check off) and times, as the median of N runs each:

- interactive: bash login, bash non-login and tcsh login (and tcsh non-login) on a pseudo-terminal, from the start
  of the shell to the output of a marker command typed at its first prompt;
- non-interactive: "bash -c true" as sshd starts it (SSH_CLIENT set, so ~/.bashrc is read), "bash -l -c true",
  "sh -l -c true" and "tcsh -c true".

The managed account carries a one-line ~/.mu2edaq/secrets.env (mode 0600), as an adopted production account
(mu2eshift) does, so 70-secrets runs in every fresh interactive shell (--no-secrets leaves it out).
Each figure is reported against the same invocation in a home without login files except a .bashrc that sources
/etc/bashrc (as the legacy one did), so the "added" column is what the managed environment costs (DESIGN B.13:
interactive login under 150 ms, non-interactive about 0). The session
helper's Kerberos calls go to the shims (no KDC); production adds the KDC round trip of the group kinit
(B.13: 25-60 ms). Python 3.9, standard library plus PyYAML. Writes nothing outside a temporary directory.
"""

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import x_helpers as x  # noqa: E402
from helpers import layout  # noqa: E402


def _pty_once(kind, rig, login, env):
    """Seconds from the shell's start to the marker's output (the login is complete and the prompt answered)."""
    t0 = time.monotonic()
    tr = layout.run_pty(kind, rig.home, [(None, x.marker(kind, 1) + "\n"), (r"XMARK-1\b", "exit\n")], env=env,
                        timeout=60, login=login)
    del tr
    return time.monotonic() - t0


def _shell_once(kind, rig, cmd, login, env):
    r = layout.run_shell(kind, rig.home, cmd, login=login, env=env, timeout=60)
    assert r.rc == 0 and r.out == "" and r.err == "", r
    return r.secs


def _median(fn, runs):
    fn()  # warm the caches
    return statistics.median(fn() for _ in range(runs))


#: The adopted secret of the measurement account: made up, never a real value.
SECRET_LINE = "LITELLM_API_KEY=sk-made-up-measurement-value\n"


def make_rigs(tmp, secrets=True):
    """The installed account (keytab, and secrets.env unless ``secrets`` is false) and the baseline."""
    rig = x.Rig(tmp, name="managed")
    rig.wrap_shims()
    res = rig.install()
    if res.rc != 0:
        raise SystemExit("install failed:\n" + res.err)
    rig.keytab()
    if secrets:
        path = rig.home / ".mu2edaq" / "secrets.env"
        path.write_text(SECRET_LINE)
        os.chmod(str(path), 0o600)
    base = x.Rig(tmp, name="baseline")
    base.wrap_shims()
    # The baseline sources the system bashrc as the legacy .bashrc did (and the managed stub does), so the
    # "added" column is the managed environment alone, not EL's /etc/bashrc (17-30 ms, A1 hand-off 3).
    (base.home / ".bashrc").write_text("if [ -f /etc/bashrc ]; then . /etc/bashrc; fi\n")
    return rig, base


def measure(runs, secrets=True):
    tmp = Path(tempfile.mkdtemp(prefix="mu2edaq-measure."))
    rig, base = make_rigs(tmp, secrets)
    tcsh = shutil.which("tcsh", path=layout.BASE_PATH) is not None
    rows = []
    interactive = [("bash login", "bash", True), ("bash non-login", "bash", False)]
    if tcsh:
        interactive += [("tcsh login", "tcsh", True), ("tcsh non-login", "tcsh", False)]
    for label, kind, login in interactive:
        managed = _median(lambda: _pty_once(kind, rig, login, rig.env()), runs)
        plain = _median(lambda: _pty_once(kind, base, login, base.env()), runs)
        rows.append({"what": label, "mode": "interactive", "managed_ms": round(managed * 1000, 1),
                     "baseline_ms": round(plain * 1000, 1), "added_ms": round((managed - plain) * 1000, 1)})
    sshd = {"SSH_CLIENT": "10.226.0.1 50000 22"}
    noninteractive = [("bash -c true (sshd)", "bash", "true", False, sshd),
                      ("bash -l -c true", "bash", "true", True, {}),
                      ("sh -l -c true", "sh", "true", True, {})]
    if tcsh:
        noninteractive.append(("tcsh -c true", "tcsh", "true", False, {}))
    for label, kind, cmd, login, extra in noninteractive:
        managed = _median(lambda: _shell_once(kind, rig, cmd, login, rig.env(**extra)), runs)
        plain = _median(lambda: _shell_once(kind, base, cmd, login, base.env(**extra)), runs)
        rows.append({"what": label, "mode": "non-interactive", "managed_ms": round(managed * 1000, 1),
                     "baseline_ms": round(plain * 1000, 1), "added_ms": round((managed - plain) * 1000, 1)})
    host = {"platform": platform.platform(), "python": platform.python_version(), "runs": runs,
            "bash": subprocess.run(["bash", "-c", "echo $BASH_VERSION"], stdout=subprocess.PIPE,
                                   universal_newlines=True).stdout.strip(),
            "cpus": os.cpu_count(), "secrets_env": secrets}
    return host, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=15, help="runs per figure (median; default 15)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--no-secrets", dest="secrets", action="store_false",
                        help="no ~/.mu2edaq/secrets.env in the measured account (70-secrets then does nothing)")
    ns = parser.parse_args(argv)
    host, rows = measure(ns.runs, ns.secrets)
    if ns.json:
        print(json.dumps({"host": host, "rows": rows}, indent=2))
        return 0
    print("# %s, Python %s, bash %s, %s CPUs, median of %d, secrets.env %s" % (
        host["platform"], host["python"], host["bash"], host["cpus"], host["runs"],
        "present" if host["secrets_env"] else "absent"))
    print("%-22s %-16s %10s %10s %10s" % ("invocation", "mode", "managed", "baseline", "added"))
    for row in rows:
        print("%-22s %-16s %8.1f ms %8.1f ms %8.1f ms" % (row["what"], row["mode"], row["managed_ms"],
                                                          row["baseline_ms"], row["added_ms"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
