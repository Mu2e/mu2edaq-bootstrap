"""Stream R-FIX: a mutating session that ended before its frame is "outcome unknown", not "blocked"
(review fleet-tools-2).

_not_reached() treated every missing frame as "no account script ran", so a session killed by the
local timeout, or one that ssh lost after the payload had started (Timeout, server not responding;
Broken pipe), was "blocked E_UNREACHABLE": exit 1 instead of 2, and no install step that rollback
would undo, although install.sh may have activated the release on the host. Such an install is now
"failed E_OUTCOME_UNKNOWN" (journaled; rollback includes it), and the remote time limit leaves room
for connect, jump and transfer so that it fires before the local one.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "C"))
import cfleet  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

MGR = "mu2e-mgr-01.fnal.gov"


@pytest.fixture
def fleet(tmp_path):
    f = cfleet.CFleet(tmp_path)
    yield f
    f.close()


def test_an_install_session_lost_mid_way_is_failed_and_rolled_back(fleet):
    ctl = fleet.home(MGR, "mu2etrk") / ".stub-ctl"
    ctl.mkdir(parents=True, exist_ok=True)
    (ctl / "install-sleep").write_text("8\n")
    r = fleet.deploy("install", "--yes", "--version", "v0.9.0", "--targets", "mu2etrk@mu2e-mgr-01",
                     env={"MU2EDAQ_DOTFILES_INSTALL_TIMEOUT": "5"})
    assert r.rc == 2, r
    run = fleet.last_run()
    target = cfleet.CFleet.result(run)["targets"][0]
    assert target["status"] == "failed", target
    steps = [s for s in fleet.journal(run) if s.get("event") == "step" and s.get("step") == "install"]
    assert steps, "an install step is journaled for rollback"
    if target["code"] == "E_OUTCOME_UNKNOWN":
        assert steps[-1]["code"] == "E_OUTCOME_UNKNOWN"


def test_unknown_outcomes_are_not_unreachable():
    from mu2edaq_bootstrap import deploy
    from mu2edaq_bootstrap.printer import Session

    def outcome(reach, rc, timed_out):
        session = Session(spec=None, reach=reach, rc=rc, timed_out=timed_out, secs=1.0, stderr="", frames={})
        return deploy.Outcome(session, None, "login", [], reach, "E_UNREACHABLE")

    for reach, rc, timed_out, status in (("auth_denied", 255, False, "blocked"), ("dns", 255, False, "blocked"),
                                         ("timeout", 255, False, "blocked"), ("timeout", None, True, "failed"),
                                         ("error", 255, False, "failed")):
        o = outcome(reach, rc, timed_out)
        assert deploy._failure_status(o) == status, (reach, rc, timed_out)
        want = "E_OUTCOME_UNKNOWN" if status == "failed" else "E_UNREACHABLE"
        assert deploy._failure_code(o, True) == want
        assert deploy._failure_code(o, False) == "E_UNREACHABLE"
