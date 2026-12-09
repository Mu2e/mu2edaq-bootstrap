"""Stream R-FIX: --print-commands keeps the total session cap (review fleet-tools-7).

render_commands started one background `xargs -P` per jump group plus a direct group; the widths
were capped per group, but their sum was not: 4 gateways x 4 + 1 = 17 sessions at once with a
total of 12, and `--parallel 1 --per-jump 1` (serial, as asked) still ran 5 at once. commands.sh
now takes one of `total` round-wide slots per session.
"""

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from mu2edaq_bootstrap.executor import Limits
from mu2edaq_bootstrap.printer import render_commands

SESS = """import sys, time
log = sys.argv[1]
with open(log, "a") as f:
    f.write("start %.6f\\n" % time.time())
time.sleep(0.6)
with open(log, "a") as f:
    f.write("end %.6f\\n" % time.time())
"""


def _peak(log):
    events = []
    for line in Path(log).read_text().splitlines():
        kind, t = line.split()
        events.append((float(t), 1 if kind == "start" else -1))
    now = peak = 0
    for _t, d in sorted(events, key=lambda e: (e[0], e[1])):
        now += d
        peak = max(peak, now)
    return peak


@pytest.mark.parametrize("total,per_jump", [(4, 4), (1, 1)])
def test_commands_sh_never_exceeds_the_total(tmp_path, total, per_jump):
    run = tmp_path / "run"
    rdir = run / "rounds" / "001-probe"
    (rdir / "payload").mkdir(parents=True)
    (rdir / "out").mkdir()
    sess = tmp_path / "sess.py"
    sess.write_text(SESS)
    log = tmp_path / "sessions.log"
    stored = []
    jumps = ["g2gateway01.fnal.gov", "g2gateway02.fnal.gov", "mu2egateway01.fnal.gov", "mu2edaq-gateway.fnal.gov",
             None]
    index = 0
    for jump in jumps:
        for k in range(4):
            (rdir / "payload" / ("%04d" % index)).write_text("")
            stored.append({"index": index, "argv": [sys.executable, str(sess), str(log)], "local": False,
                           "host": {"fqdn": "h%d-%s.fnal.gov" % (k, (jump or "direct").split(".")[0])},
                           "timeout": 30, "key": "probe:%d" % index, "cap_jump": jump})
            index += 1
    text = render_commands(run, "001-probe", stored, Limits(total=total, per_jump=per_jump, per_host=2), "test")
    (run / "commands.sh").write_text(text)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "klist").write_text("#!/bin/sh\nexit 0\n")
    os.chmod(str(fake / "klist"), 0o755)
    env = dict(os.environ, PATH="%s:%s" % (fake, os.environ.get("PATH", "/usr/bin:/bin")))
    p = subprocess.run(["bash", str(run / "commands.sh")], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=300)
    assert p.returncode == 0, p.stderr
    assert len([l for l in log.read_text().splitlines() if l.startswith("end")]) == 20
    assert _peak(log) <= total, _peak(log)
