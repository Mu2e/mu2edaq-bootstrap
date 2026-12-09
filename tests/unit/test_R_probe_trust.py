"""Stream R-FIX: a probe account's session does not decide that another account is absent (review
fleet-tools-5).

In login mode both tools probe as mu2edaq/mu2eshift first; that session runs the probe account's
own rc files (~/.mu2edaq/local/env.sh, a legacy .bashrc) before the payload, which can read the
payload and print a forged frame. The report marked every other account absent on its @@exists
line and never logged in as it; deploy took the target out of scope. For an account that
config/accounts.yaml expects on the host's class, that word is now only a hint: the report logs in
as the account itself, deploy blocks the target unless its own view or the root path confirms.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
import test_D_collect as dc  # noqa: E402

from mu2edaq_bootstrap import deploy  # noqa: E402
from mu2edaq_bootstrap.discovery import HostDiscovery  # noqa: E402


def test_the_report_logs_in_as_an_expected_account_the_probe_called_absent():
    h = dc.MGR
    # The probe account (mu2edaq) reports mu2etrk absent; sshd still admits mu2etrk.
    fleet = dc.Fleet({h.fqdn: ["mu2edaq"]}, {h.fqdn: ("mu2edaq", "mu2etrk")})
    targets = [dc.Target(host=dc.host_info(h), account=a, expected=True) for a in ("mu2edaq", "mu2etrk")]
    collector = dc.Collector(targets, {h.fqdn: h}, dc.settings(), dc.CollectOptions(checks=("dotfiles",), timeout=5,
                                                                                    connect_timeout=1),
                             b"tree", dc.Redactor(["mu2edaq", "mu2etrk"]), run_id="t", session_fn=fleet)
    collector.run()
    trk = [t for t in targets if t.account == "mu2etrk"][0]
    assert not trk.absent and trk.status is not None, (trk.absent, trk.attempts)
    assert ("mu2e-mgr-01.fnal.gov", "login", "mu2etrk") in [s[:3] for s in fleet.sessions]


def test_the_report_still_takes_the_probes_word_for_an_unexpected_account():
    h = dc.MGR
    fleet = dc.Fleet({h.fqdn: ["mu2edaq"]}, {h.fqdn: ("mu2edaq", "mu2etrk")})
    targets = [dc.Target(host=dc.host_info(h), account=a, expected=False) for a in ("mu2edaq", "mu2etrk")]
    collector = dc.Collector(targets, {h.fqdn: h}, dc.settings(), dc.CollectOptions(checks=("dotfiles",), timeout=5,
                                                                                    connect_timeout=1),
                             b"tree", dc.Redactor(["mu2edaq", "mu2etrk"]), run_id="t", session_fn=fleet)
    collector.run()
    assert [t for t in targets if t.account == "mu2etrk"][0].absent


def test_deploy_trusts_absence_only_from_the_account_or_root():
    disc = HostDiscovery(host=dc.TRK, reach="ok", mode="login", login="mu2edaq")
    assert deploy._absence_trusted({"exists": False}, disc, expected_here=False)
    assert not deploy._absence_trusted({"exists": False}, disc, expected_here=True)
    assert deploy._absence_trusted({"exists": False, "view": "self"}, disc, expected_here=True)
    root = HostDiscovery(host=dc.TRK, reach="ok", mode="root", login="root")
    assert deploy._absence_trusted({"exists": False}, root, expected_here=True)
