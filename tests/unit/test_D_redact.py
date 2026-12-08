"""H-17 (unit part): report/redact.py, the layer every report output passes through.

Values that look like secrets or person principals are assembled at run time, so none is committed.
"""

import secrets
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402

from mu2edaq_bootstrap.report.redact import Redactor  # noqa: E402

GROUP = "mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"
REALM = "@" + "FNAL.GOV"


@pytest.fixture
def r():
    return Redactor(accounts=["mu2eshift", "mu2edaq", "mu2etrk"], group_principals=[GROUP],
                    extra=["op.erator" + REALM])


def person():
    return "zz" + secrets.token_hex(3)


def test_principals(r):
    p = person()
    text = "%s, %s%s, %s/root%s and %s/mu2e-mgr-01.fnal.gov%s" % (GROUP, p, REALM, p, REALM, "mu2edaq", REALM)
    assert r.text(text) == "%s, <principal>, <principal> and mu2edaq/mu2e-mgr-01.fnal.gov%s" % (GROUP, REALM)
    assert r.text("op.erator" + REALM + " ran it") == "<principal> ran it"
    assert r.text("x%s/foo%s" % ("mu2eshift", REALM)) == "<principal>"  # not a managed account
    assert r.is_group_principal(GROUP) and not r.is_group_principal(p + REALM)


def test_emails_but_not_target_keys_or_installed_by(r):
    p = person()
    assert r.text("%s@fnal.gov" % p) == "<email>"
    assert r.text("mu2eshift@mu2e-mgr-01.fnal.gov") == "mu2eshift@mu2e-mgr-01.fnal.gov"
    assert r.text("installed by %s@mu2e-mgr-01" % p) == "installed by %s@mu2e-mgr-01" % p  # <person>@<shorthost>


def test_secret_assignments_and_tokens(r):
    value = secrets.token_hex(12)
    cases = {
        "export LITELLM_API_KEY=%s" % value: "export LITELLM_API_KEY=<redacted>",
        "GITHUB_TOKEN='%s' x" % value: "GITHUB_TOKEN=<redacted> x",
        'db_password="%s two"' % value: "db_password=<redacted>",
        '{"client_token": "%s"}' % value: '{"client_token": "<redacted>"}',
        "hvs." + value + value: "<redacted>",
        "token ghp_" + value + value: "token <redacted>",
        "github_pat_" + value + value: "<redacted>",
        "key sk-" + value: "key <redacted>",
        "xoxb-" + value: "<redacted>",
        "AKIA" + "ABCDEFGHIJKLMNOP": "<redacted>",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----": "<redacted>",
    }
    for raw, clean in cases.items():
        assert r.text(raw) == clean, raw


def test_things_that_must_survive(r):
    keep = ["KRB_KEYTAB_DIR=/home/mu2eshift/.krb5", "unknown principals in mu2eshift.keytab: 2",
            "sha256 " + "a" * 64, "commit " + "1" * 40, "B94450DBD9531A10F22952440C158B13A02A4BF4",
            "https://github.com/Mu2e/mu2edaq-bootstrap.git", "/home/mu2etrk/.ssh/config mode 0644",
            "s.short", "mu2e-mc1-worker-05.fnal.gov", "nfs:mu2e-mgr-01.fnal.gov:1342177401"]
    for text in keep:
        assert r.text(text) == text, text


def test_status_whitelists(r):
    p = person() + REALM
    doc = d.clean_status()
    doc["kerberos"]["k5login"]["principals"] = [p]
    doc["kerberos"]["k5login"]["operator_listed"] = True
    doc["kerberos"]["keytab"]["files"][0]["principals"] = [GROUP, p, "mu2eshift" + REALM]
    doc["kerberos"]["keytab"]["files"][0]["unknown"] = 1
    doc["kerberos"]["keytab"]["files"][0]["entries"] = [p]
    doc["kerberos"]["ccache"]["principal"] = p
    doc["kerberos"]["tgt"] = p
    doc["git"]["user_email"] = "x@example.org"
    doc["git"]["gh"]["token"] = "gho_" + secrets.token_hex(20)
    doc["vault"]["token"] = "hvs." + secrets.token_hex(20)
    doc["secrets_scan"]["files"] = [{"path": ".profile", "count": 1, "names": ["A_KEY"]}]
    doc["secrets_scan"]["secrets_env"]["values"] = {"A_KEY": "v"}
    doc["issues"] = [{"code": "W_DRIFT", "severity": "warn", "detail": "by " + p, "hint": "h", "extra": p}]
    clean = r.status(doc)
    assert clean["kerberos"]["k5login"] == {"present": True, "mode": "0644", "owner_ok": True, "principals_count": 12,
                                            "malformed": 0, "duplicates": 0, "operator_listed": True}
    files = clean["kerberos"]["keytab"]["files"]
    assert files == [{"name": "mu2eshift.keytab", "mode": "0600", "owner_ok": True, "principals": [GROUP],
                      "unknown": 3}]
    assert sorted(clean["kerberos"]) == ["ccache", "k5login", "keytab"]
    assert "principal" not in clean["kerberos"]["ccache"]
    assert "user_email" not in clean["git"] and "token" not in clean["git"]["gh"] and "token" not in clean["vault"]
    assert clean["secrets_scan"]["files"] == [{"path": ".profile", "count": 1}]
    assert "values" not in clean["secrets_scan"]["secrets_env"]
    assert clean["issues"] == [{"code": "W_DRIFT", "severity": "warn", "detail": "by <principal>", "hint": "h"}]
    assert p not in str(clean)
    assert doc["kerberos"]["k5login"]["principals"] == [p]  # the input is not modified
    assert r.status(None) is None and r.status([1]) is None


def test_deep_scrubs_keys_and_nested_values(r):
    p = person() + REALM
    out = r.deep({"a": [p, {"b": (p,)}], p: 1, "n": 3, "t": True})
    assert out == {"a": ["<principal>", {"b": ["<principal>"]}], "<principal>": 1, "n": 3, "t": True}
