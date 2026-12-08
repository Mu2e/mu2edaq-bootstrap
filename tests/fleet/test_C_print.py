"""H-14: --print-commands, running the printed commands.sh, and ingest give the same run as direct mode: the same
sessions and decisions in the journal, the same per-target results, and the same homes."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

SELECT = ["--hosts", "mu2e-mgr-01,mu2e-trk-01,mu2e-dcs-01,mu2e-mc1-worker-05,mu2e-mc1-worker-16",
          "--accounts", "mu2etrk,mu2edcs,mu2etem"]
STAMP = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:\.[0-9]+)?")
INODE = re.compile(r"(fs:[^:\"]+:)[0-9]+")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def mask(text):
    """Values that differ between two independent fleets: timestamps, sandbox inodes, random home-id UUIDs."""
    return UUID.sub("<UUID>", INODE.sub(r"\1<INODE>", STAMP.sub("<UTC>", text)))


def run_printed(fleet, *args):
    """Start a --print-commands run and drive it to the end: one '! bash' line per round."""
    result = fleet.deploy(*args, "--print-commands")
    rounds = 0
    while result.rc == 5:
        line = result.out.strip().splitlines()[-1]
        assert re.fullmatch(r"! bash /\S+/commands\.sh", line), result
        commands = line[len("! bash "):]
        text = Path(commands).read_text()
        assert "| xargs -P" in text
        proc = subprocess.run(["bash", commands], env=fleet.env, capture_output=True, text=True, timeout=600)
        assert proc.returncode == 0, proc.stderr
        rounds += 1
        result = fleet.deploy("ingest", str(fleet.last_run()))
        assert rounds < 20
    return result, rounds


def normal(fleet, run):
    """Journal records without the volatile fields (time, seconds, run id, sandbox paths, timestamps)."""
    out = []
    for record in fleet.journal(run):
        record = {k: v for k, v in record.items() if k not in ("t",)}
        if record["event"] == "session":
            record.pop("secs", None)
        if record["event"] == "run":
            record.pop("print", None)
        if record["event"] == "preflight":
            for check in record.get("checks", []):
                check.pop("minutes", None)
                check.pop("message", None)
        text = json.dumps(record, sort_keys=True).replace(run.name, "<RUN>").replace(str(fleet.tmp), "<TMP>")
        out.append(json.loads(mask(text)))
    return out


def homes(fleet, targets):
    state = {}
    for target in targets:
        if target["status"] in ("absent",):
            continue
        account, host = target["target"].split("@")
        home = fleet.home(host, account)
        info = fleet.installed(host, account) or {}
        state[target["target"]] = {
            "version": info.get("version"), "bashrc": (home / ".bashrc").read_text() if (home / ".bashrc").exists()
            else None, "releases": len(list((home / ".mu2edaq" / "releases").iterdir()))
            if (home / ".mu2edaq" / "releases").is_dir() else 0}
    return state


def test_print_run_and_ingest_equal_direct_mode(tmp_path):
    direct = cfleet.CFleet(tmp_path / "direct")
    printed = cfleet.CFleet(tmp_path / "printed")
    try:
        for fleet in (direct, printed):  # an older release and a legacy file make the runs non-trivial
            (fleet.home("mu2e-mgr-01.fnal.gov", "mu2etrk") / ".bashrc").write_text("# legacy\n")
            first = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16")
            assert first.rc == 0, first
        args = ["install", "--yes", "--version", "v0.9.1"] + SELECT
        a = direct.deploy(*args)
        assert a.rc == 0, a
        b, rounds = run_printed(printed, *args)
        assert b.rc == a.rc, b
        assert rounds >= 3  # probe, pre-state (+ root fallback), install, member verification

        run_a, run_b = direct.last_run(), printed.last_run()
        assert normal(direct, run_a) == normal(printed, run_b)
        res_a, res_b = cfleet.CFleet.result(run_a), cfleet.CFleet.result(run_b)
        assert json.loads(mask(json.dumps(res_a["targets"]))) == json.loads(mask(json.dumps(res_b["targets"])))
        assert homes(direct, res_a["targets"]) == homes(printed, res_b["targets"])
        assert sorted(p.name for p in (run_a / "rounds").iterdir()) == sorted(p.name for p in (run_b / "rounds").iterdir())

        # ingest of a finished run changes nothing and repeats the outcome
        again = printed.deploy("ingest", str(run_b))
        assert again.rc == b.rc
        assert normal(printed, run_b) == normal(direct, run_a)
    finally:
        direct.close()
        printed.close()


def test_print_mode_without_a_ticket_defers_the_check_to_commands_sh(tmp_path):
    fleet = cfleet.CFleet(tmp_path)
    try:
        fleet.ccache.unlink()
        result = fleet.deploy("verify", "--version", "v0.9.0", "--targets", "mu2etem@mu2e-mc1-worker-16",
                              "--print-commands")
        assert result.rc == 5, result
        assert "commands.sh checks the ticket" in result.err
        commands = result.out.strip().splitlines()[-1][len("! bash "):]
        proc = subprocess.run(["bash", commands], env=fleet.env, capture_output=True, text=True)
        assert proc.returncode == 3 and "kinit" in proc.stderr
        fleet.ticket(hours=8)
        proc = subprocess.run(["bash", commands], env=fleet.env, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        result = fleet.deploy("ingest", str(fleet.last_run()))
        assert result.rc == 5  # the verify round
        show = fleet.deploy("show-run", fleet.last_run().name)
        assert "Waiting for round" in show.out
    finally:
        fleet.close()
