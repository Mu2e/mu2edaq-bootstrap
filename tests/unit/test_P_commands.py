"""Contract 1.6 in --print-commands mode: commands.sh paces new connections per host and retries throttled sessions.

The sessions are small Python programs standing in for ssh (as in test_R_print_caps.py): one logs its start time,
another refuses like a rate-limited host (exit 255, OpenSSH's channel message) until a counter runs out. Pacing in
commands.sh works in whole seconds (``date +%s``), shared by every round of the run (``<run>/rate/<host>``).
"""

import subprocess
import sys
from pathlib import Path

import pytest

from mu2edaq_bootstrap.executor import Limits, Pacing
from mu2edaq_bootstrap.printer import _read_out, render_commands

pytestmark = pytest.mark.shell

START = """import sys, time
with open(sys.argv[1], "a") as f:
    f.write("%.6f\\n" % time.time())
"""
REFUSE = """import sys
from pathlib import Path
counter = Path(sys.argv[1])
left = int(counter.read_text()) if counter.exists() else 0
if left > 0:
    counter.write_text(str(left - 1))
    sys.stderr.write("channel 0: open failed: connect failed: Connection refused\\nstdio forwarding failed\\n"
                     "Connection closed by UNKNOWN port 65535\\n")
    sys.exit(255)
print("payload output")
"""


def make_round(tmp_path, argvs, hosts):
    run = tmp_path / "run"
    rdir = run / "rounds" / "001-probe"
    (rdir / "payload").mkdir(parents=True)
    (rdir / "out").mkdir()
    stored = []
    for index, (argv, host) in enumerate(zip(argvs, hosts)):
        (rdir / "payload" / ("%04d" % index)).write_text("")
        stored.append({"index": index, "argv": argv, "local": False, "host": {"fqdn": host}, "timeout": 30,
                       "key": "probe:%d" % index, "cap_jump": None})
    return run, rdir, stored


def run_commands(run, text):
    """Run commands.sh with a klist that reports a valid ticket (its ticket check runs before any session)."""
    import os

    (run / "commands.sh").write_text(text)
    fake = run.parent / "fakebin"
    fake.mkdir(exist_ok=True)
    (fake / "klist").write_text("#!/bin/sh\nexit 0\n")
    os.chmod(str(fake / "klist"), 0o755)
    env = dict(os.environ, PATH="%s:%s" % (fake, os.environ.get("PATH", "/usr/bin:/bin")))
    return subprocess.run(["bash", str(run / "commands.sh")], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=120, env=env)


def test_commands_sh_paces_new_connections_per_host(tmp_path):
    script = tmp_path / "start.py"
    script.write_text(START)
    logs = {h: tmp_path / ("%s.log" % h) for h in ("mgr.fnal.gov", "trk.fnal.gov")}
    hosts = ["mgr.fnal.gov"] * 5 + ["trk.fnal.gov"] * 2
    run, _rdir, stored = make_round(tmp_path, [[sys.executable, str(script), str(logs[h])] for h in hosts], hosts)
    text = render_commands(run, "001-probe", stored, Limits(total=12, per_host=5), "test",
                           pacing=Pacing(rate=2, window=1.0, backoff=0.2, retries=2))
    assert "rate=2" in text and "window=1" in text
    proc = run_commands(run, text)
    assert proc.returncode == 0, proc.stderr
    assert len(logs["mgr.fnal.gov"].read_text().split()) == 5 and len(logs["trk.fnal.gov"].read_text().split()) == 2
    # The gate's own record (epoch seconds when each session was let through; the session's own clock adds the
    # interpreter's start-up time, which varies under load): whole-second windows, so the third start comes at
    # least window + 1 seconds after the first, and so on.
    mgr = sorted(int(x) for x in (run / "rate" / "mgr.fnal.gov").read_text().split())
    trk = sorted(int(x) for x in (run / "rate" / "trk.fnal.gov").read_text().split())
    assert len(mgr) == 5 and len(trk) == 2
    assert all(mgr[i + 2] - mgr[i] >= 2 for i in range(3)), mgr
    assert trk[-1] < mgr[2]  # another host is not held back by mgr's window


def test_commands_sh_without_pacing_starts_at_once(tmp_path):
    script = tmp_path / "start.py"
    script.write_text(START)
    log = tmp_path / "s.log"
    run, _rdir, stored = make_round(tmp_path, [[sys.executable, str(script), str(log)]] * 5, ["mgr.fnal.gov"] * 5)
    text = render_commands(run, "001-probe", stored, Limits(total=12, per_host=5), "test")
    assert "rate=0" in text
    assert run_commands(run, text).returncode == 0
    starts = sorted(float(x) for x in log.read_text().split())
    assert starts[-1] - starts[0] < 3.0


@pytest.mark.parametrize("accepted,refusals,expect_rc,expect_file", [
    (True, 1, 0, "1 0"),       # retried once after the backoff, then accepted
    (True, 5, 255, "3 1"),     # two retries, still refused: throttled for good
    (False, 1, 255, None),     # no accepted session on that host yet: a refusal is a refusal
])
def test_commands_sh_retries_throttled_sessions(tmp_path, accepted, refusals, expect_rc, expect_file):
    script = tmp_path / "refuse.py"
    script.write_text(REFUSE)
    counter = tmp_path / "counter"
    counter.write_text(str(refusals))
    run, rdir, stored = make_round(tmp_path, [[sys.executable, str(script), str(counter)]], ["mgr.fnal.gov"])
    text = render_commands(run, "001-probe", stored, Limits(), "test",
                           pacing=Pacing(rate=0, window=60.0, backoff=0.2, retries=2),
                           accepted=["mgr.fnal.gov"] if accepted else [])
    proc = run_commands(run, text)
    assert proc.returncode == 0, proc.stderr
    assert (rdir / "out" / "0000.rc").read_text().strip() == str(expect_rc)
    marker = rdir / "out" / "0000.throttled"
    if expect_file is None:
        assert not marker.exists()
        assert _read_out(rdir / "out", 0)[7] is None
    else:
        assert marker.read_text().strip() == expect_file
        count, final = (int(x) for x in expect_file.split())
        assert _read_out(rdir / "out", 0)[7] == (count - final, bool(final), [])
        assert "throttled by mgr.fnal.gov (rate limit); retry 1 of 2" in proc.stderr


def test_a_session_in_the_same_round_proves_the_host(tmp_path):
    """The first session to the host succeeds (the host accepted a connection), so the refused one after it is a
    throttle and is retried; per_host 1 orders them."""
    ok = tmp_path / "ok.py"
    ok.write_text(START)
    refuse = tmp_path / "refuse.py"
    refuse.write_text(REFUSE)
    counter = tmp_path / "counter"
    counter.write_text("1")
    run, rdir, stored = make_round(tmp_path, [[sys.executable, str(ok), str(tmp_path / "x.log")],
                                              [sys.executable, str(refuse), str(counter)]], ["mgr.fnal.gov"] * 2)
    text = render_commands(run, "001-probe", stored, Limits(total=1, per_host=1), "test",
                           pacing=Pacing(rate=0, backoff=0.2, retries=2))
    assert run_commands(run, text).returncode == 0
    assert (rdir / "out" / "0001.rc").read_text().strip() == "0"
    assert (rdir / "out" / "0001.throttled").read_text().strip() == "1 0"


@pytest.mark.parametrize("accepted", [[], ["mgr.fnal.gov"], ["mgr.fnal.gov", "trk.fnal.gov"]])
def test_paced_commands_sh_is_lint_clean(tmp_path, accepted):
    import os
    import shutil

    shellcheck = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                                if os.path.exists("/opt/homebrew/bin/shellcheck") else None)
    run, _rdir, stored = make_round(tmp_path, [["ssh", "-F", "/r/ssh_config", "u@mgr.fnal.gov", "exec /bin/sh -s"]],
                                    ["mgr.fnal.gov"])
    text = render_commands(run, "001-probe", stored, Limits(), "test", pacing=Pacing(backoff=2.5), accepted=accepted)
    for host in accepted:
        assert ": >rate/%s.ok" % host in text
    path = tmp_path / "commands.sh"
    path.write_text(text)
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    if shellcheck:
        proc = subprocess.run([shellcheck, "-s", "bash", str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout
