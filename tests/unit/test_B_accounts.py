"""config/accounts.yaml loading."""

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap.accounts import AccountsError, load_accounts  # noqa: E402

DESIGN_18 = [
    "mu2edaq", "mu2eshift", "mu2edcs", "mu2ecrv", "mu2edb", "mu2eextmon", "mu2epro", "mu2eraw", "mu2estm",
    "mu2etrig", "mu2etrk", "mu2ecalo", "mu2ecr01", "mu2ecr02", "mu2ecr03", "mu2ecr04", "mu2ecr05", "mu2ecr06",
]


def test_repo_accounts_file():
    accounts = load_accounts(REPO / "config" / "accounts.yaml")
    assert list(accounts)[:18] == DESIGN_18  # the 18 of the requirements, in order (D10)
    assert list(accounts)[18:] == ["mu2ebatch", "mu2ehwdev", "mu2etem"]
    shift = accounts["mu2eshift"]
    assert shift.kind == "shifter"
    assert shift.expected("mc1-console") and not shift.expected("teststand")
    assert accounts["mu2epro"].expected_on == ()
    assert all(a.keytab == "" for a in accounts.values())


def test_unknown_fields_are_tolerated(tmp_path):
    path = tmp_path / "a.yaml"
    path.write_text("accounts:\n  mu2efoo: {kind: batch, expected_on: [mc1-worker], keytab: x, shell: /bin/bash}\n")
    account = load_accounts(path)["mu2efoo"]
    assert (account.kind, account.expected_on, account.keytab) == ("batch", ("mc1-worker",), "x")


@pytest.mark.parametrize(
    "text",
    [
        "accounts: {}\n",
        "nothing: here\n",
        "accounts:\n  mu2efoo: {kind: wizard}\n",
        "accounts:\n  Mu2eFoo: {kind: batch}\n",
        "accounts:\n  mu2efoo: {kind: batch, expected_on: mgr}\n",
        "accounts:\n  mu2efoo: {kind: batch, keytab: [x]}\n",
        "accounts:\n  mu2efoo: batch\n",
        "accounts: [unclosed\n",
    ],
)
def test_malformed_files(tmp_path, text):
    path = tmp_path / "a.yaml"
    path.write_text(text)
    with pytest.raises(AccountsError):
        load_accounts(path)
