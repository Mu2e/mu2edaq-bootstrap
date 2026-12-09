"""Contract 1.7 end to end on the fake fleet: the sandbox's measurement and G2 budget flag, the pacing window kept
across runs, jump hosts counted, and a connect timeout after an accepted connection judged ``throttled``.

Live 2026-12-09 (v0.9.0 sandbox runs S-01..S-08, back to back): one sample per smoke command and no baseline, so the
"added" login time of gate G2 was unknown; 254-266 bytes on the stderr of ``bash -l -i`` that nobody could see; and
the direct probe of g2gateway01 (S-07) died after 33 s with ssh exit 255 and an empty stderr, right after S-03 and
S-03r had used g2gateway01 as their jump host. Windows here are seconds, not a minute.
"""

import json
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TESTS / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = pytest.mark.shell

MGR, GW = "mu2e-mgr-01.fnal.gov", "g2gateway01.fnal.gov"
W05, W07, W16 = "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-worker-07.fnal.gov", "mu2e-mc1-worker-16.fnal.gov"
TOKEN = "Zq7" * 10  # 30 token characters: redacted in the heads


def state_of(fleet):
    path = fleet.operator_home / ".cache" / "mu2edaq-bootstrap" / "pacing-state.json"
    return json.loads(path.read_text()) if path.exists() else None


def sessions(fleet, run=None):
    return [r for r in fleet.journal(run or fleet.last_run()) if r["event"] == "session"]


# --------------------------------------------------------------------------------------------------------------
# sandbox: samples, baseline, added, budget flag, heads, show-run
# --------------------------------------------------------------------------------------------------------------
def slow_and_chatty(path, _version):
    """A release whose interactive bash login takes about a second longer and prints a token and a principal."""
    (path / "home" / "bash_profile").write_text(
        "# Managed by mu2edaq-bootstrap (stub API 1)\nsleep 1\n"
        'if [ -r "$HOME/.bashrc" ]; then . "$HOME/.bashrc"; fi\n')
    (path / "home" / "bashrc").write_text(
        "# Managed by mu2edaq-bootstrap (stub API 1)\n"
        "case $- in *i*) echo 'banner token=%s for someone@FNAL.GOV' >&2 ;; esac\n" % TOKEN)


def test_sandbox_measures_against_the_baseline_and_flags_the_budget(tmp_path):
    f = cfleet.CFleet(tmp_path, mutate=slow_and_chatty)
    try:
        result = f.deploy("sandbox", "--version", "v0.9.1", "--targets", "mu2etem@mu2e-mc1-worker-16",
                          "--sandbox-samples", "2")
        assert result.rc == 1, result  # a warning, not a failure
        target = cfleet.CFleet.result(f.last_run())["targets"][0]
        assert (target["status"], target["code"]) == ("passed", "W_LOGIN_BUDGET")
        assert target["detail"].startswith("over the G2 login budget (250ms): bash -l -i;")
        step = next(r for r in f.journal(f.last_run()) if r["event"] == "step" and r["step"] == "sandbox")
        box = step["sandbox"]
        assert box["samples"] == 2 and box["real_home_unchanged"] is True
        assert box["budget"] == {"limit_ms": 250, "ok": False, "over": ["bash -l -i"], "unknown": []}
        smoke = {s["cmd"]: s for s in box["smoke"]}
        bash = smoke["bash -l -i"]
        assert bash["samples"] == 2 and len(bash["samples_ms"]) == 2 and bash["baseline"]["samples"] == 2
        assert bash["p95_ms"] == max(bash["samples_ms"]) and bash["median_ms"] == min(bash["samples_ms"])
        assert bash["added_ms_p95"] == bash["p95_ms"] - bash["baseline_median_ms"] >= 700
        assert bash["over_budget"] is True
        assert "banner token=<redacted> for <principal>" in bash["stderr_head"]
        assert TOKEN not in json.dumps(box) and "someone@FNAL.GOV" not in json.dumps(box)
        assert "banner" not in bash["baseline"]["stderr_head"]  # the empty home: bash's own lines only
        for cmd in ("sh -l", "bash -c true"):
            assert smoke[cmd]["stdout_bytes"] == smoke[cmd]["stderr_bytes"] == 0 and smoke[cmd]["over_budget"] is None
        show = f.deploy("show-run", f.last_run().name)
        assert show.rc == 0, show
        assert "G2 login budget 250 ms: OVER" in show.out and " OVER " in show.out
        assert "bash -l -i stderr, installed (first 512 bytes, redacted):" in show.out
        assert "    | banner token=<redacted> for <principal>" in show.out
        assert "bash -l -i stderr, baseline" in show.out
        info = json.loads(f.deploy("show-run", f.last_run().name, "--json").out)
        assert info["sandbox"][0]["sandbox"]["budget"]["ok"] is False
    finally:
        f.close()


# --------------------------------------------------------------------------------------------------------------
# the window across runs, and the jump host
# --------------------------------------------------------------------------------------------------------------
PACED = {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "2", "MU2EDAQ_DOTFILES_CONNECT_RATE_WINDOW_S": "4",
         "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "0.5", "MU2EDAQ_DOTFILES_THROTTLE_RETRIES": "2"}


def test_back_to_back_runs_keep_the_host_window(tmp_path):
    """Three plan runs, one probe each, against a host that refuses a third connection within 3 s: the pacing state
    makes the third run wait for the first run's window; the host never refuses."""
    hosts = {MGR: {"logins": ["mu2edaq", "root"], "accounts": {"mu2etrk": {}},
                   "rate_limit": {"count": 2, "window": 3.0}}}
    f = cfleet.CFleet(tmp_path, hosts=hosts)
    try:
        for _ in range(3):
            result = f.deploy("plan", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01", env=PACED)
            assert result.rc == 0, result
        exits = [e for e in f.ssh_exits() if e["host"] == MGR]
        assert len(exits) == 3 and [e["result"] for e in exits] == ["ok"] * 3
        starts = sorted(state_of(f)["hosts"][MGR]["starts"])
        assert len(starts) == 3 and len({owner for _t, owner in starts}) == 3  # three runs, one window
        assert starts[2][0] - starts[0][0] >= 4.0 - 0.05
        assert all(r["throttled"] == 0 for run in f.run_dirs() for r in sessions(f, run))
    finally:
        f.close()


def test_sessions_through_a_jump_host_are_paced_on_it(tmp_path):
    """Three workers behind g2gateway01, which drops a third new connection within 3 s. No ControlMaster exists in
    the fake fleet, so every probe is a new connection to the jump host: the pacer spaces them, nothing is dropped.
    A direct session to the gateway runs with ``-o ControlPath=none``."""
    worker = {"via": [GW], "logins": ["mu2edaq", "root"], "accounts": {"mu2etem": {"uid": 48100}}}
    hosts = {GW: {"logins": ["mu2edaq", "mu2eshift"], "rate_limit": {"count": 2, "window": 3.0, "style": "drop"}},
             W05: dict(worker), W07: dict(worker), W16: dict(worker)}
    f = cfleet.CFleet(tmp_path, hosts=hosts, extra_inventory={GW: "MC1 Gateways"})
    try:
        result = f.deploy("plan", "--version", "v0.9.0", "--targets",
                          "mu2etem@mu2e-mc1-worker-05,mu2etem@mu2e-mc1-worker-07,mu2etem@mu2e-mc1-worker-16",
                          env=PACED)
        assert result.rc == 0, result
        assert [e for e in f.ssh_exits() if e["result"] != "ok"] == []
        gw_starts = sorted(t for t, _owner in state_of(f)["hosts"][GW]["starts"])
        assert len(gw_starts) == 3 and gw_starts[2] - gw_starts[0] >= 4.0 - 0.05
        assert "jump host" in result.err  # the hold names the jump host
        f.clear_logs()
        time.sleep(4.2)  # let the gateway's own window pass
        result = f.deploy("plan", "--version", "v0.9.0", "--targets", "mu2edaq@g2gateway01", env=PACED)
        assert result.rc == 0, result
        (call,) = [c for c in f.ssh_calls() if c["argv"][-1] == "exec /bin/sh -s"]
        assert "ControlPath=none" in call["argv"] and "-J" not in call["argv"]
    finally:
        f.close()


# --------------------------------------------------------------------------------------------------------------
# a connect timeout after an accepted connection: throttled (this run or, through the state, another one)
# --------------------------------------------------------------------------------------------------------------
#: The host's own window (8 s) covers the start-up of the second run; the backoff is longer, as 65 s is for mgr-01.
UNPACED = {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "0", "MU2EDAQ_DOTFILES_CONNECT_RATE_WINDOW_S": "60",
           "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "8.5", "MU2EDAQ_DOTFILES_THROTTLE_RETRIES": "2"}


@pytest.mark.parametrize("state", ["shared", "none"])
def test_a_drop_after_an_earlier_run_is_throttled_and_retried(tmp_path, state):
    """The S-07 shape with ssh's own text: run 1 connects; run 2, right after, meets a limit that drops (a connect
    timeout). With the shared pacing state the host's acceptance by run 1 is the evidence: throttled, retried after
    the backoff, collected. Without it (``--pacing-state none``) it is a plain timeout, blocked, and the discovery
    detail carries ssh's own message."""
    hosts = {MGR: {"logins": ["mu2edaq", "root"], "accounts": {"mu2etrk": {}},
                   "rate_limit": {"count": 1, "window": 8.0, "style": "drop"}}}
    f = cfleet.CFleet(tmp_path, hosts=hosts)
    try:
        first = f.deploy("plan", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01", env=UNPACED)
        assert first.rc == 0, first
        extra = ["--pacing-state", "none"] if state == "none" else []
        second = f.deploy("plan", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01", *extra, env=UNPACED)
        records = f.journal(f.last_run())
        (probe,) = [r for r in records if r["event"] == "session"]
        (disc,) = [r for r in records if r["event"] == "discovery"]
        if state == "shared":
            assert second.rc == 0, second
            assert probe["reach"] == "ok" and probe["throttled"] == 1
            (attempt,) = probe["throttles"]
            assert attempt["reach"] == "timeout" and attempt["host"] == MGR and attempt["backoff"] == 8.5
            assert "Connection timed out" in attempt["stderr"]
            assert "did not answer (connect timeout)" in second.err
        else:
            assert second.rc == 1, second
            assert probe["reach"] == "timeout" and probe["throttled"] == 0
            assert "ssh: connect to host %s port 22: Connection timed out" % MGR in disc["detail"]
            target = cfleet.CFleet.result(f.last_run())["targets"][0]
            assert target["status"] == "blocked" and target["code"] == "E_UNREACHABLE"
    finally:
        f.close()
