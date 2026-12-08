"""Target selection: pattern forms, option semantics and typo protection."""

import argparse
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.accounts import load_accounts  # noqa: E402
from mu2edaq_bootstrap.inventory import load_inventory  # noqa: E402
from mu2edaq_bootstrap.selectors import (  # noqa: E402
    SelectionError,
    add_arguments,
    expand,
    select,
    split_terms,
)

INV = load_inventory(FIX / "mu2e_daq.yaml", [REPO / "config" / "inventory-overrides.yaml"],
                     REPO / "config" / "host-classes.yaml")
ACCOUNTS = load_accounts(REPO / "config" / "accounts.yaml")


def args(**kw):
    return argparse.Namespace(**kw)


def pairs(targets):
    return [(t.host.short, t.account) for t in targets]


def shorts(targets):
    return sorted({t.host.short for t in targets})


@pytest.mark.parametrize(
    "term,expected",
    [
        ("mu2e-trk-01", ["mu2e-trk-01"]),
        ("w-{02..04}", ["w-02", "w-03", "w-04"]),
        ("w-{2..4}", ["w-2", "w-3", "w-4"]),
        ("w-{8..10}", ["w-8", "w-9", "w-10"]),
        ("w-{08..10}", ["w-08", "w-09", "w-10"]),
        ("w-{1..003}", ["w-001", "w-002", "w-003"]),
        ("w-{3..1}", ["w-3", "w-2", "w-1"]),
        ("{a,b}-{1..2}", ["a-1", "a-2", "b-1", "b-2"]),
        ("w-{01,17..18}", ["w-01", "w-17", "w-18"]),
        ("mu2e-trk-*", ["mu2e-trk-*"]),
    ],
)
def test_expand(term, expected):
    assert expand(term) == expected


@pytest.mark.parametrize("term", ["w-{1..3", "w-}1", "w-{}", "w-{a{b}c}", "x-{1..9999999}"])
def test_expand_errors(term):
    with pytest.raises(SelectionError):
        expand(term)


def test_split_terms_respects_braces():
    assert split_terms(None) == []
    assert split_terms("a, b,,c") == ["a", "b", "c"]
    assert split_terms(["x-{1,2}", "y"]) == ["x-{1,2}", "y"]
    assert split_terms("mu2ecr{01..03}@mu2e-mgr-01,mu2eshift@mu2e-dcs-0[12]") == [
        "mu2ecr{01..03}@mu2e-mgr-01",
        "mu2eshift@mu2e-dcs-0[12]",
    ]


def test_hosts_literal_short_fqdn_glob_and_range():
    got = select(INV, ACCOUNTS, args(hosts=["mu2e-trk-01,mu2e-calo-02.fnal.gov", "mu2e-mc1-worker-{02..04}",
                                            "mu2edaq[0-9]*"], accounts="mu2eshift"))
    assert shorts(got) == [
        "mu2e-calo-02", "mu2e-mc1-worker-02", "mu2e-mc1-worker-03", "mu2e-mc1-worker-04", "mu2e-trk-01",
        "mu2edaq01", "mu2edaq04", "mu2edaq07", "mu2edaq10", "mu2edaq11", "mu2edaq13", "mu2edaq22",
    ]
    assert {t.account for t in got} == {"mu2eshift"}


def test_matching_is_case_insensitive():
    got = select(INV, ACCOUNTS, args(hosts="MU2E-TRK-0[1-2]", accounts="MU2ESHIFT"))
    assert pairs(got) == [("mu2e-trk-01", "mu2eshift"), ("mu2e-trk-02", "mu2eshift")]


def test_groups_normalised_names():
    for spelling in ("Farm MC1", "farm-mc1", "FARM_MC1", "farm  mc1", "Farm*MC1"):
        got = select(INV, ACCOUNTS, args(groups=spelling, accounts="mu2edaq"))
        assert len(got) == 18, spelling
    got = select(INV, ACCOUNTS, args(groups="VNC", accounts="mu2ecr0{1..6}"))
    assert pairs(got) == [("mu2e-mgr-01", "mu2ecr0%d" % n) for n in range(1, 7)]


def test_host_class_and_and_semantics_across_options():
    got = select(INV, ACCOUNTS, args(host_class="mc1-*", accounts="mu2eshift"))
    assert len(got) == 18 + 4 + 2
    # --groups AND --hosts narrows: Tracker hosts that also match trk-1*
    got = select(INV, ACCOUNTS, args(groups="Tracker", hosts="mu2e-trk-1*", accounts="mu2etrk"))
    assert shorts(got) == ["mu2e-trk-10", "mu2e-trk-11", "mu2e-trk-12", "mu2e-trk-13", "mu2e-trk-14"]
    # AND across options may legitimately be empty
    assert select(INV, ACCOUNTS, args(groups="Tracker", host_class="mgr", accounts="mu2etrk")) == []


def test_accounts_must_be_chosen_explicitly():
    with pytest.raises(SelectionError, match="no accounts selected"):
        select(INV, ACCOUNTS, args(hosts="mu2e-trk-01"))
    got = select(INV, ACCOUNTS, args(hosts="mu2e-trk-01", all_accounts=True))
    assert [t.account for t in got] == list(ACCOUNTS)  # accounts.yaml order
    with pytest.raises(SelectionError, match="mutually exclusive"):
        select(INV, ACCOUNTS, args(hosts="mu2e-trk-01", all_accounts=True, accounts="mu2eshift"))


def test_no_host_option_means_every_host():
    got = select(INV, ACCOUNTS, args(accounts="mu2etem"))
    assert len(got) == len(INV.hosts) == 71


def test_targets_explicit_pairs_with_patterns():
    got = select(INV, ACCOUNTS, args(targets=["mu2etem@mu2e-mc1-worker-16", "mu2ecr{01..02}@mu2e-mgr-01.fnal.gov"]))
    assert pairs(got) == [("mu2e-mc1-worker-16", "mu2etem"), ("mu2e-mgr-01", "mu2ecr01"),
                          ("mu2e-mgr-01", "mu2ecr02")]
    assert got[0].key == "mu2etem@mu2e-mc1-worker-16.fnal.gov"
    with pytest.raises(SelectionError, match="cannot be combined"):
        select(INV, ACCOUNTS, args(targets="mu2etem@mu2e-mc1-worker-16", hosts="mu2e-trk-01"))
    for bad in ("mu2etem", "@host", "mu2etem@"):
        with pytest.raises(SelectionError, match="ACCOUNT@HOST"):
            select(INV, ACCOUNTS, args(targets=bad))


def test_excludes_apply_last():
    got = select(INV, ACCOUNTS, args(groups="Farm MC1", accounts="mu2e{daq,shift}",
                                     exclude_hosts="mu2e-mc1-worker-{01,17..18}", exclude_accounts="mu2edaq"))
    assert len(got) == 15 and {t.account for t in got} == {"mu2eshift"}
    assert "mu2e-mc1-worker-01" not in shorts(got)
    got = select(INV, ACCOUNTS, args(host_class="mgr", accounts="mu2ecr0*", exclude_targets="mu2ecr03@mu2e-mgr-01"))
    assert [t.account for t in got] == ["mu2ecr01", "mu2ecr02", "mu2ecr04", "mu2ecr05", "mu2ecr06"]
    got = select(INV, ACCOUNTS, args(accounts="mu2eshift", exclude_groups="Tracker,Calorimeter",
                                     exclude_host_class="mc1-worker,teststand"))
    assert len(got) == 71 - 14 - 8 - 18 - 7


def test_exclude_outside_the_selection_is_a_valid_no_op():
    got = select(INV, ACCOUNTS, args(groups="Tracker", accounts="mu2etrk", exclude_hosts="mu2e-calo-01"))
    assert len(got) == 14


@pytest.mark.parametrize(
    "kw,needle",
    [
        ({"hosts": "mu2e-trk-1", "accounts": "mu2eshift"}, "did you mean"),
        ({"hosts": "mu2e-trk-0[1-3],mu2e-trck-04", "accounts": "mu2eshift"}, "mu2e-trck-04"),
        ({"groups": "Trackers", "accounts": "mu2eshift"}, "matches no inventory group"),
        ({"host_class": "mc3", "accounts": "mu2eshift"}, "matches no host class"),
        ({"hosts": "mu2e-trk-01", "accounts": "mu2eshfit"}, "mu2eshift"),
        ({"accounts": "mu2eshift", "exclude_hosts": "mu2e-mgr-1"}, "--exclude-hosts"),
        ({"accounts": "mu2eshift", "exclude_accounts": "mu2edaqq"}, "--exclude-accounts"),
        ({"accounts": "mu2eshift", "exclude_groups": "VNCC"}, "--exclude-groups"),
        ({"targets": "mu2eshift@nohost"}, "--targets"),
    ],
)
def test_terms_that_match_nothing_are_errors(kw, needle):
    with pytest.raises(SelectionError) as err:
        select(INV, ACCOUNTS, args(**kw))
    assert needle in str(err.value)


def test_result_sorted_and_unique():
    got = select(INV, ACCOUNTS, args(hosts="mu2e-trk-02,mu2e-trk-01,mu2e-trk-0[12]", accounts="mu2etrk,mu2eshift,mu2e*shift"))
    assert pairs(got) == [("mu2e-trk-01", "mu2eshift"), ("mu2e-trk-01", "mu2etrk"),
                          ("mu2e-trk-02", "mu2eshift"), ("mu2e-trk-02", "mu2etrk")]


def test_add_arguments_round_trip():
    parser = argparse.ArgumentParser()
    add_arguments(parser)
    ns = parser.parse_args(["--hosts", "mu2e-trk-0{1..2}", "--hosts", "mu2e-calo-01", "--accounts", "mu2eshift",
                            "--exclude-hosts", "mu2e-trk-02", "--host-class", "mc2"])
    assert pairs(select(INV, ACCOUNTS, ns)) == [("mu2e-calo-01", "mu2eshift"), ("mu2e-trk-01", "mu2eshift")]
    ns = parser.parse_args(["--all-accounts", "--hosts", "mu2e-dl-01"])
    assert len(select(INV, ACCOUNTS, ns)) == len(ACCOUNTS)
