"""Discovery: the Kerberos preflight, the probe attempt chain (H-11 at the unit level) and probe parsing."""

import json
import os
import time
import types

import pytest

from mu2edaq_bootstrap.discovery import attempt_chain, check_ticket, discover, parse_probe, ticket_expiry
from mu2edaq_bootstrap.inventory import Host
from mu2edaq_bootstrap.journal import Journal
from mu2edaq_bootstrap.payload import RC_ABSENT, RC_NOT_ROOT, AccountResult
from mu2edaq_bootstrap.printer import Session

STAMP = time.mktime((2026, 12, 9, 15, 4, 5, 0, 0, -1))


@pytest.mark.parametrize("listing", [
    "Ticket cache: FILE:/tmp/krb5cc_1\nDefault principal: operator@FNAL.GOV\n\nValid starting       Expires              "
    "Service principal\n12/08/2026 15:04:05  12/09/2026 15:04:05  krbtgt/FNAL.GOV@FNAL.GOV\n",
    "Valid starting     Expires            Service principal\n12/08/26 15:04:05  12/09/26 15:04:05  "
    "krbtgt/FNAL.GOV@FNAL.GOV\n\trenew until 12/15/26 15:04:05\n",
    "2026-12-08 15:04:05  2026-12-09 15:04:05  krbtgt/FNAL.GOV@FNAL.GOV\n",
    "Credentials cache: API:ABC\n        Principal: operator@FNAL.GOV\n\n  Issued                Expires          "
    "     Principal\nDec  8 15:04:05 2026  Dec  9 15:04:05 2026  krbtgt/FNAL.GOV@FNAL.GOV\n",
])
def test_ticket_expiry_formats(listing):
    assert ticket_expiry(listing) == STAMP


def test_ticket_expiry_needs_a_krbtgt_line():
    assert ticket_expiry("12/08/2026 15:04:05  12/09/2026 15:04:05  host/x@FNAL.GOV\n") is None
    assert ticket_expiry("") is None


def write_cache(path, expires_in):
    now = int(time.time())
    path.write_text("fake-krb5-ccache 1\nprincipal operator@FNAL.GOV\nissued %d\nexpires %d\n" % (now, now + expires_in))


def test_check_ticket_with_the_fake_klist(tmp_path, shim_env):
    cache = tmp_path / "cc"
    env = dict(os.environ, **shim_env)
    env["KRB5CCNAME"] = "FILE:%s" % cache
    status = check_ticket(60, env)
    assert not status.ok and "kinit" in status.message
    write_cache(cache, 8 * 3600)
    status = check_ticket(60, env)
    assert status.ok and 470 < status.minutes <= 480
    write_cache(cache, 30 * 60)
    status = check_ticket(60, env)
    assert not status.ok and "expires in" in status.message


def test_attempt_chain():
    probes = ("mu2edaq", "mu2eshift")
    assert attempt_chain(("login", "root"), probes, ("mu2etrk", "mu2edaq")) == [
        ("login", ("mu2edaq",)), ("login", ("mu2eshift",)), ("root", ("root",)), ("each", ("mu2etrk",))]
    assert attempt_chain(("login",), probes, ("mu2edaq",)) == [("login", ("mu2edaq",)), ("login", ("mu2eshift",))]
    assert attempt_chain(("root",), probes, ("mu2etrk",)) == [("root", ("root",))]
    assert attempt_chain((), probes, ("mu2etrk",)) == []


def test_parse_probe_rejects_other_objects():
    with pytest.raises(ValueError):
        parse_probe('{"schema": "other/1"}')
    with pytest.raises(ValueError):
        parse_probe("[]")
    assert parse_probe(json.dumps({"schema": "mu2edaq-bootstrap/probe/1", "host": {}, "accounts": {}}))


# --- discover() with a scripted runner ---------------------------------------------------------------------
def probe_body(self_name, accounts):
    return json.dumps({"schema": "mu2edaq-bootstrap/probe/1", "self": self_name, "host": {"short": "h"},
                       "accounts": accounts})


class Scripted:
    """run_round stand-in: answers each spec from a function, records the specs."""

    def __init__(self, answer):
        self.answer = answer
        self.rounds = []

    def __call__(self, name, specs):
        self.rounds.append([s.key for s in specs])
        return [self.answer(spec) for spec in specs]


def session(spec, reach, frames=None, rc=0):
    return Session(spec, reach, 255 if reach != "ok" else rc, False, 0.1, "", frames or {})


def host(fqdn, cls):
    return Host(fqdn, fqdn.split(".")[0], (), cls, None, None)


SETTINGS = types.SimpleNamespace(access="auto", probe_accounts=("mu2edaq", "mu2eshift"), probe_timeout=60,
                                 command_timeout=None,
                                 access_order={"mgr": ["login", "root"], "mc2": ["login"], "mc1-worker": ["login", "root"]})


def test_fallback_only_after_auth_denied(tmp_path):
    hosts = [host("a.fnal.gov", "mgr"), host("b.fnal.gov", "mgr"), host("c.fnal.gov", "mc2")]

    def answer(spec):
        name = spec.host.fqdn
        if name == "a.fnal.gov":  # every login denied, root works
            if spec.mode == "root":
                return session(spec, "ok", {"mu2etrk": AccountResult("mu2etrk", 0, probe_body("mu2etrk", {
                    "mu2etrk": {"exists": True, "view": "self"}}))})
            return session(spec, "auth_denied")
        if name == "b.fnal.gov":  # down: never retried, never root
            return session(spec, "timeout")
        return session(spec, "auth_denied")  # c: login-only class, everything denied

    runner = Scripted(answer)
    journal = Journal(tmp_path / "j.jsonl")
    found = discover(hosts, {h.fqdn: ["mu2etrk"] for h in hosts}, SETTINGS, runner, journal)
    assert found["a.fnal.gov"].ok and found["a.fnal.gov"].mode == "root"
    assert [a["mode"] for a in found["a.fnal.gov"].attempts] == ["login", "login", "root"]
    assert found["b.fnal.gov"].reach == "timeout"
    assert [a["login"] for a in found["b.fnal.gov"].attempts] == ["mu2edaq"]
    assert found["c.fnal.gov"].reach == "auth_denied"
    assert [(a["mode"], a["login"]) for a in found["c.fnal.gov"].attempts] == [
        ("login", "mu2edaq"), ("login", "mu2eshift"), ("login", "mu2etrk")]
    keys = [key for round_keys in runner.rounds for key in round_keys]
    assert not any(":root:" in key and ("b.fnal.gov" in key or "c.fnal.gov" in key) for key in keys)
    assert sum(1 for r in journal.records if r["event"] == "discovery") == 3


def test_root_absent_accounts_and_unusable_root(tmp_path):
    hosts = [host("w.fnal.gov", "mc1-worker"), host("x.fnal.gov", "mc1-worker")]

    def answer(spec):
        if spec.mode == "login" and spec.login in ("mu2edaq", "mu2eshift"):
            return session(spec, "auth_denied")
        if spec.host.fqdn == "w.fnal.gov" and spec.mode == "root":
            return session(spec, "ok", {
                "mu2etem": AccountResult("mu2etem", 0, probe_body("mu2etem", {"mu2etem": {"exists": True,
                                                                                         "view": "self"}})),
                "mu2ebatch": AccountResult("mu2ebatch", RC_ABSENT, "")})
        if spec.host.fqdn == "x.fnal.gov" and spec.mode == "root":  # sshd lets root in, but not uid 0
            return session(spec, "ok", {a: AccountResult(a, RC_NOT_ROOT, "") for a in spec.accounts})
        return session(spec, "ok", {spec.login: AccountResult(spec.login, 0, probe_body(spec.login, {
            spec.login: {"exists": True, "view": "self"}}))})

    found = discover(hosts, {h.fqdn: ["mu2etem", "mu2ebatch"] for h in hosts}, SETTINGS, Scripted(answer),
                     Journal(tmp_path / "j.jsonl"))
    w = found["w.fnal.gov"]
    assert w.ok and w.accounts["mu2ebatch"] == {"exists": False, "view": "self"}
    x = found["x.fnal.gov"]
    assert x.ok and x.mode == "login"  # root unusable: the per-account logins were tried
    assert x.attempts[2]["reach"] == "root_unusable"
    assert set(x.accounts) == {"mu2etem", "mu2ebatch"}
