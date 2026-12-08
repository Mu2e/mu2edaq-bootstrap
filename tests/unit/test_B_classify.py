"""H-06: ssh failure classifier, driven by a corpus of realistic OpenSSH client messages."""

import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import access  # noqa: E402
from mu2edaq_bootstrap.classify import HOP_PROVEN, REACH, JumpLedger, classify, may_fall_back_to_root  # noqa: E402

CORPUS = yaml.safe_load((FIX / "classify_corpus.yaml").read_text())["cases"]


def test_contract_reach_values():
    assert REACH == ("ok", "auth_denied", "jump_down", "timeout", "dns", "refused", "unreachable", "error")


def test_corpus_is_well_formed_and_covers_every_reach_value():
    ids = [case["id"] for case in CORPUS]
    assert len(ids) == len(set(ids))
    assert {case["expect"] for case in CORPUS} == set(REACH)
    # the categories named in the task are all present
    for needle in ("Permission denied (gssapi-keyex,gssapi-with-mic)", "kex_exchange_identification",
                   "Connection closed by UNKNOWN port 65535", "channel 0: open failed", "Could not resolve hostname",
                   "Connection refused", "timed out", "Network is unreachable"):
        assert any(needle in case["stderr"] for case in CORPUS), needle


@pytest.mark.parametrize("case", CORPUS, ids=[case["id"] for case in CORPUS])
def test_corpus(case):
    assert classify(case["rc"], case["stderr"], bool(case.get("timed_out", False))) == case["expect"]


@pytest.mark.parametrize("case", CORPUS, ids=[case["id"] for case in CORPUS])
def test_line_endings_do_not_matter(case):
    unix = case["stderr"].replace("\r\n", "\n")
    assert classify(case["rc"], unix, bool(case.get("timed_out", False))) == case["expect"]


@pytest.mark.parametrize("rc", [0, 1, 2, 3, 7, 100, 105, 124, 254])
def test_any_status_but_255_means_the_session_ran(rc):
    worst = "\n".join(case["stderr"] for case in CORPUS)
    assert classify(rc, worst, False) == "ok"


def test_timed_out_always_wins():
    for case in CORPUS:
        assert classify(case["rc"], case["stderr"], True) == "timeout"


def test_jump_failures_never_allow_root_fallback():
    for case in CORPUS:
        verdict = classify(case["rc"], case["stderr"], bool(case.get("timed_out", False)))
        assert may_fall_back_to_root(verdict) == (verdict == "auth_denied")
        assert access.may_fall_back(verdict) == (verdict == "auth_denied")
        if "UNKNOWN port 65535" in case["stderr"] and "Permission denied" in case["stderr"]:
            assert verdict == "jump_down", case["id"]  # the jump's denial is not the target's


def test_jump_ledger_reattributes_only_through_proven_hops():
    ledger = JumpLedger()
    gw, ju = "g2gateway01.fnal.gov", "mu2edaq"
    assert ledger.attribute(gw, ju, "jump_down") == "jump_down"  # nothing known: stays jump_down
    ledger.observe(gw, ju, "timeout")  # timeouts prove nothing
    assert not ledger.is_good(gw, ju)
    ledger.observe(gw, ju, "auth_denied")  # the target answered through the hop
    assert ledger.is_good("G2GATEWAY01.fnal.gov", ju)
    assert ledger.attribute(gw, ju, "jump_down") == "refused"
    assert ledger.attribute(gw, "mu2eshift", "jump_down") == "jump_down"  # another jump account: unproven
    assert ledger.attribute(gw, ju, "timeout") == "timeout"
    assert ledger.attribute(None, None, "jump_down") == "jump_down"
    ledger.observe(None, None, "ok")  # direct attempts are ignored by observe
    ledger.observe_direct("mu2egateway01.fnal.gov", "mu2edaq", "auth_denied")
    assert not ledger.is_good("mu2egateway01.fnal.gov", "mu2edaq")
    ledger.observe_direct("mu2egateway01.fnal.gov", "mu2edaq", "ok")  # gateway tier proves the hop
    assert ledger.attribute("mu2egateway01.fnal.gov", "mu2edaq", "jump_down") == "refused"
    assert ledger.proven() == [("g2gateway01.fnal.gov", "mu2edaq"), ("mu2egateway01.fnal.gov", "mu2edaq")]
    assert HOP_PROVEN == {"ok", "auth_denied", "refused", "dns", "unreachable"}
