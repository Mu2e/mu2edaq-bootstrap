"""--print-commands: commands.sh (xargs -P per jump host, quoting, lint) and the record/replay cycle of PrintRunner."""

import getpass
import json
import os
import shutil
import subprocess
import types
from pathlib import Path

import pytest

from mu2edaq_bootstrap.executor import Limits
from mu2edaq_bootstrap.inventory import Host
from mu2edaq_bootstrap.journal import RunDir
from mu2edaq_bootstrap.printer import Payloads, Pending, PrintRunner, ReplayError, SessionSpec, render_commands

pytestmark = pytest.mark.shell

REPO = Path(__file__).resolve().parents[2]
SHELLCHECK = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                            if os.path.exists("/opt/homebrew/bin/shellcheck") else None)


def stored(index, fqdn, jump, argv, local=False, timeout=60):
    return {"index": index, "key": "probe:1:login:mu2edaq@%s" % fqdn, "host": {"fqdn": fqdn}, "argv": argv,
            "timeout": timeout, "local": local, "cap_jump": jump}


def test_commands_group_sessions_per_jump_host(tmp_path):
    items = [stored(i, "mu2e-mc1-worker-%02d.fnal.gov" % i, "g2gateway01.fnal.gov",
                    ["ssh", "-F", "/r/ssh_config", "-J", "mu2edaq@g2gateway01.fnal.gov",
                     "mu2edaq@mu2e-mc1-worker-%02d.fnal.gov" % i, "exec /bin/sh -s"]) for i in range(5)]
    items += [stored(5, "mu2e-trk-01.fnal.gov", "mu2egateway01.fnal.gov", ["ssh", "x"]),
              stored(6, "mu2e-mgr-01.fnal.gov", None, ["ssh", "-F", "/r/ssh_config", "mu2edaq@mu2e-mgr-01.fnal.gov",
                                                       "exec /bin/sh -s"])]
    text = render_commands(tmp_path, "001-probe", items, Limits(total=5, per_jump=2, per_host=1), "0.9.0")
    lines = [line for line in text.splitlines() if "| xargs" in line]
    assert len(lines) == 3
    assert "printf '%s\\n' 0000 0001 0002 0003 0004 | xargs -P 2 -n 1 bash" in lines[0]
    assert "0005 | xargs -P 1 -n 1" in lines[1]
    assert "0006 | xargs -P 2 -n 1" in lines[2]  # the rest of the total cap: 5 - (2 + 1)
    assert "'exec /bin/sh -s'" in text  # every argv element is quoted for bash
    assert "klist -s" in text and "per_host=1" in text
    path = tmp_path / "commands.sh"
    path.write_text(text)
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    if SHELLCHECK:
        proc = subprocess.run([SHELLCHECK, "-s", "bash", str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout


def local_specs(names):
    me = getpass.getuser()
    host = Host("localhost.example", "localhost", (), "mc2", None, None)
    return [SessionSpec(key="probe:%s" % name, kind="probe", host=host, mode="login", login=me, accounts=(me,),
                        args=(me,), timeout=60, account_timeout=50, local=True) for name in names]


def make_runner(run, settings):
    payloads = Payloads(REPO / "share", None, settings, [], {})
    return PrintRunner(run, payloads, run.journal(replay=True), settings, Limits(total=3, per_jump=2, per_host=2),
                       version="test")


def test_record_run_and_replay(tmp_path):
    settings = types.SimpleNamespace(jump_user=None)
    run = RunDir.create(tmp_path / "runs", "verify")
    specs = local_specs(["a", "b"])
    with pytest.raises(Pending) as waiting:
        make_runner(run, settings).run_round("probe", specs)
    assert waiting.value.missing == 2 and waiting.value.commands == run.file("commands.sh")
    round_dir = waiting.value.round_dir
    assert sorted(p.name for p in (round_dir / "payload").iterdir()) == ["0000", "0001"]
    tasks = json.loads((round_dir / "tasks.json").read_text())["tasks"]
    assert [t["argv"] for t in tasks] == [["/bin/sh", "-s"], ["/bin/sh", "-s"]] and tasks[0]["nonce"]

    # the operator has not run it yet: ingest asks again
    with pytest.raises(Pending) as again:
        make_runner(run, settings).run_round("probe", specs)
    assert again.value.missing == 2

    env = dict(os.environ, MU2EDAQ_PAYLOAD_TMPDIR=str(tmp_path))
    proc = subprocess.run(["bash", str(run.file("commands.sh"))], env=env, capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert (round_dir / "out" / ".complete").exists()
    proc = subprocess.run(["bash", str(run.file("commands.sh"))], env=env, capture_output=True, text=True)
    assert "already run" in proc.stderr

    sessions = make_runner(run, settings).run_round("probe", specs)
    assert [s.reach for s in sessions] == ["ok", "ok"]
    me = getpass.getuser()
    for session in sessions:
        frame = session.frame(me)
        assert frame is not None and frame.rc == 0, session.stderr
        assert json.loads(frame.body)["schema"] == "mu2edaq-bootstrap/probe/1"
    records = run.records()
    assert [r["event"] for r in records] == ["session", "session"]
    assert records[0]["key"] == "probe:a" and records[0]["reach"] == "ok"

    with pytest.raises(ReplayError):
        make_runner(run, settings).run_round("probe", local_specs(["a", "c"]))

    (round_dir / "out" / "0001.rc").unlink()
    with pytest.raises(Pending) as partial:
        make_runner(run, settings).run_round("probe", specs)
    assert partial.value.missing == 1


def test_commands_check_the_ticket_before_any_ssh_session(tmp_path, shim_env):
    settings = types.SimpleNamespace(jump_user=None)
    run = RunDir.create(tmp_path / "runs", "verify")
    host = Host("mu2e-mgr-01.fnal.gov", "mu2e-mgr-01", (), "mgr", None, None)
    cfg = tmp_path / "ssh_config"
    cfg.write_text("Host *\n")
    payloads = Payloads(REPO / "share", cfg, settings, [], {})
    runner = PrintRunner(run, payloads, run.journal(replay=True), settings, Limits(), version="test")
    spec = SessionSpec(key="probe:1", kind="probe", host=host, mode="login", login="mu2edaq", accounts=("mu2edaq",))
    with pytest.raises(Pending):
        runner.run_round("probe", [spec])
    env = dict(os.environ, **shim_env)
    env["KRB5CCNAME"] = "FILE:%s" % (tmp_path / "no-cache")
    proc = subprocess.run(["bash", str(run.file("commands.sh"))], env=env, capture_output=True, text=True)
    assert proc.returncode == 3 and "kinit" in proc.stderr
    assert not list((run.path / "rounds").glob("*/out/*.rc"))
