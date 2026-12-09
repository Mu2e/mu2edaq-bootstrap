"""Concurrency caps of the deploy tool on the fake fleet (DESIGN C.1: --parallel, --per-jump, --per-host), in
direct mode (executor) and in print mode (commands.sh: xargs -P per jump host, slot directories per host).

Every account's login shell is tests/fixtures/C/bin/timed-shell, which records each session's start and end; the
fake ssh's exit records give the outcome of the same sessions."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

GW = "g2gateway01.fnal.gov"
WORKERS = ["mu2e-mc1-worker-%02d.fnal.gov" % n for n in range(1, 9)]
DIRECT = ["mu2e-trk-%02d.fnal.gov" % n for n in range(1, 7)]
MGR = "mu2e-mgr-01.fnal.gov"
MGR_ACCOUNTS = ["mu2etrk", "mu2edcs", "mu2ecrv", "mu2edb", "mu2eextmon"]


def topology():
    hosts = {GW: {"logins": ["mu2edaq", "mu2eshift"]}}
    for fqdn in WORKERS:
        hosts[fqdn] = {"via": [GW], "logins": ["mu2edaq"]}
    for fqdn in DIRECT:
        hosts[fqdn] = {}
    hosts[MGR] = {"accounts": {name: {} for name in MGR_ACCOUNTS}}
    return hosts


@pytest.fixture
def fleet(tmp_path):
    shell = str(cfleet.FIX / "bin" / "timed-shell")
    defaults = {"shell": shell, "accounts": {"mu2edaq": {"uid": 51937}, "mu2eshift": {"uid": 55438}}}
    f = cfleet.CFleet(tmp_path, hosts=topology(), defaults=defaults,
                      extra_inventory={**{h: "Farm MC1" for h in WORKERS}, **{h: "Tracker" for h in DIRECT}})
    f.timelog = tmp_path / "time.log"
    f.timelog.write_text("")
    f.env.update(SHIM_C_TIMELOG=str(f.timelog), SHIM_C_SESSION_SLEEP="0.6")
    # The caps are measured on login sessions (one per account); the repository's root-first order for mgr and
    # mc1-worker (2026-12-09) would put every account of a host into one root session.
    f.env["MU2EDAQ_DOTFILES_ACCESS_ORDER"] = ("{mgr: [login, root], mc1-worker: [login, root], mc2: [login], "
                                              "mc1-console: [login], mc1-gateway: [login], gateway: [login], "
                                              "teststand: [login]}")
    yield f
    f.close()


def intervals(fleet):
    starts, spans = {}, []
    for line in fleet.timelog.read_text().splitlines():
        kind, host, user, pid, stamp = line.split()
        key = (host, user, pid)
        if kind == "start":
            starts[key] = float(stamp)
        else:
            spans.append((host, starts.pop(key), float(stamp)))
    assert not starts, "sessions without an end: %s" % starts
    return spans


def peak(spans):
    """The largest number of spans open at one time."""
    events = sorted([(start, 1) for _h, start, _e in spans] + [(end, -1) for _h, _s, end in spans],
                    key=lambda e: (e[0], e[1]))
    current = best = 0
    for _t, step in events:
        current += step
        best = max(best, current)
    return best


def check(fleet, total, per_jump, per_host):
    spans = intervals(fleet)
    jumped = [s for s in spans if s[0] in WORKERS]
    direct = [s for s in spans if s[0] in DIRECT]
    on_mgr = [s for s in spans if s[0] == MGR]
    assert len(jumped) == len(WORKERS) and len(direct) == len(DIRECT)
    assert peak(spans) <= total
    assert peak(jumped) <= per_jump
    assert peak(on_mgr) <= per_host
    assert peak(jumped) == per_jump, "the per-jump cap is never reached: the test proves nothing"
    exits = [e for e in fleet.ssh_exits() if e.get("host") in WORKERS + DIRECT + [MGR]]
    assert len(exits) == len(spans) and all(e["rc"] == 0 for e in exits)
    assert all(e["jumps"] == ["mu2edaq@%s" % GW] for e in exits if e["host"] in WORKERS)
    return spans


ARGS = ["plan", "--version", "v0.9.0", "--hosts", "mu2e-mc1-worker-0[1-8],mu2e-trk-0[1-6],mu2e-mgr-01",
        "--accounts", "mu2edaq," + ",".join(MGR_ACCOUNTS), "--parallel", "5", "--per-jump", "3", "--per-host", "1"]


def test_caps_in_direct_mode(fleet):
    result = fleet.deploy(*ARGS)
    assert result.rc in (0, 1), result
    check(fleet, total=5, per_jump=3, per_host=1)
    fleet.timelog.write_text("")
    fleet.clear_logs()
    verify = fleet.deploy("verify", "--version", "v0.9.0", "--targets", ",".join("%s@mu2e-mgr-01" % a for a in
                                                                                 MGR_ACCOUNTS),
                          "--per-host", "2", "--parallel", "8")
    assert verify.rc in (0, 1), verify
    spans = [s for s in intervals(fleet) if s[0] == MGR]
    assert len(spans) == 1 + len(MGR_ACCOUNTS)  # the probe, then one verify session per account
    assert peak(spans) == 2, "per_host must cap the verify round at 2 sessions to one host"


def test_caps_in_print_mode(fleet):
    result = fleet.deploy(*ARGS, "--print-commands")
    assert result.rc == 5, result
    commands = result.out.strip().splitlines()[-1][len("! bash "):]
    text = Path(commands).read_text()
    assert "xargs -P 3" in text  # the jump host group
    proc = subprocess.run(["bash", commands], env=fleet.env, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    check(fleet, total=5, per_jump=3, per_host=1)
    done = fleet.deploy("ingest", str(fleet.last_run()))
    assert done.rc in (0, 1), done
