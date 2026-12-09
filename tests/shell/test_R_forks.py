"""Stream R-FIX: forks on the interactive login path (review performance-failure-modes-3 and -5;
DESIGN B.13).

Counted from /proc/sys/kernel/ns_last_pid (Linux; the test containers have their own pid
namespace, so nothing else allocates pids meanwhile).

3. df_timeout ran `_df_to_t0=$(df_now)` (two subshells and a date) on every bounded call only to
   classify a rare exit 137: about 6 forks per call instead of 3. It now reads /proc/uptime.
5. The tail forked hostname twice, date once and four banner subshells.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS))
from helpers import layout  # noqa: E402

pytestmark = [pytest.mark.shell]

LAST_PID = "/proc/sys/kernel/ns_last_pid"
needs_pidns = pytest.mark.skipif(not (os.path.exists(LAST_PID) and os.environ.get("MU2EDAQ_TEST_CONTAINER")),
                                 reason="counts pids through ns_last_pid (the Linux test containers)")
REPO = TESTS.parent
COMMON = REPO / "runtime" / "lib" / "common.sh"


@needs_pidns
@pytest.mark.parametrize("shell", ["/bin/sh", "dash"])
def test_df_timeout_forks_no_clock(shell):
    n = 20
    body = ('. %s; read a <%s; i=0; while [ $i -lt %d ]; do df_timeout 5 /bin/true; i=$((i+1)); done; '
            'read b <%s; echo $((b - a))' % (COMMON, LAST_PID, n, LAST_PID))
    p = subprocess.run([shell, "-c", body], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env={"PATH": "/usr/bin:/bin", "HOME": "/tmp"}, timeout=120)
    assert p.returncode == 0, p.stderr
    per_call = int(p.stdout.decode()) / n
    # subshell, timeout(1), sh -c + exec: 3 pids; with $(df_now) it was 6.
    assert per_call <= 4, per_call
    # The 137 classification still works: a command that kills itself is not a timeout.
    p = subprocess.run([shell, "-c", '. %s; df_timeout 5 /bin/sh -c \'kill -KILL $$\'; echo "rc=$?"' % COMMON],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    assert p.stdout.decode().strip() == "rc=137", p
