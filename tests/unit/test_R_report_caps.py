"""Stream R-FIX: the report's sessions to a gateway count against its per_jump cap (review
fleet-tools-8).

Collector._task gave a direct session to a jump host (g2gateway01 is itself a target) jump=None,
so up to per_jump hops through it plus per_host logins to it ran at once: 8 + 2 = 10 new
connections at the gateway, its sshd MaxStartups start (10:30:100), where shifters' own logins
begin to be dropped. Deploy's Payloads.cap_jump already counted them; the report now does too.
"""

import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "unit"))
import test_D_collect as dc  # noqa: E402

GW = "g2gateway01.fnal.gov"


def test_hops_and_direct_logins_at_a_gateway_share_its_cap():
    gw = dc.host(GW, "mc1-gateway")
    workers = [dc.host("mu2e-mc1-worker-%02d.fnal.gov" % i, "mc1-worker", jump=GW) for i in range(1, 19)]
    accounts = ["mu2edaq", "mu2eshift", "mu2ecalo", "mu2edcs", "mu2etrk"]
    logins = {gw.fqdn: ("mu2edaq", "mu2eshift", "mu2ecalo")}
    for w in workers:
        logins[w.fqdn] = tuple(accounts)
    fleet = dc.Fleet({h.fqdn: accounts for h in [gw] + workers}, logins)
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}

    def counting(h, *args):
        touches = h.fqdn == GW or h.jump == GW
        if touches:
            with lock:
                state["now"] += 1
                state["peak"] = max(state["peak"], state["now"])
        try:
            time.sleep(0.2)
            return fleet(h, *args)
        finally:
            if touches:
                with lock:
                    state["now"] -= 1

    sett = dc.settings(parallel=12, per_jump=8, per_host=2,
                       access_order={"mc1-gateway": ("login",), "mc1-worker": ("login", "root")})
    targets = [(h, accounts) for h in [gw] + workers]
    hosts = {}
    tlist = []
    for h, accts in targets:
        hosts[h.fqdn] = h
        for a in accts:
            tlist.append(dc.Target(host=dc.host_info(h), account=a))
    collector = dc.Collector(tlist, hosts, sett, dc.CollectOptions(checks=("dotfiles",), timeout=5, connect_timeout=1),
                             b"tree", dc.Redactor(accounts), run_id="t", session_fn=counting)
    collector.run()
    assert state["peak"] <= 8, state
