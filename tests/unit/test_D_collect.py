"""Collection logic of report/collect.py with a fake session function (no ssh, no shell).

The session function answers like the fleet would: it returns the framed payload output (INTERFACES 14.3) for the
accounts of a session, or ssh's exit 255 with OpenSSH's messages, so every branch of the session plan (probe,
per-account login, root fallback, unreachable hosts, jump attribution, reserved payload codes) is exercised
deterministically.
"""

import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402

from mu2edaq_bootstrap.inventory import Host  # noqa: E402
from mu2edaq_bootstrap.payload import decode_payload  # noqa: E402
from mu2edaq_bootstrap.report.collect import (  # noqa: E402
    CollectOptions,
    Collector,
    host_info,
    parse_body,
    stage_tree,
)
from mu2edaq_bootstrap.report.model import Target  # noqa: E402
from mu2edaq_bootstrap.report.redact import Redactor  # noqa: E402

DENIED = "%s@%s: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).\n"
JUMP_DEAD = "Connection closed by UNKNOWN port 65535\n"


def settings(**kw):
    base = dict(access="auto", access_order={"mgr": ("login", "root"), "mc2": ("login",), "mc1-worker":
                                             ("login", "root"), "teststand": ()},
                jump_user=None, parallel=6, per_jump=4, per_host=2, per_domain=1, probe_accounts=("mu2edaq",
                                                                                                  "mu2eshift"),
                # no pacing here: test_P_pacing.py covers it (the built-in 3 per 60 s would make these slow)
                connect_rate_per_host=0, throttle_backoff_s=0.2)
    base.update(kw)
    return types.SimpleNamespace(**base)


def host(fqdn, cls, jump=None):
    return Host(fqdn=fqdn, short=fqdn.split(".")[0], groups=("G",), host_class=cls, jump=jump,
                jump_user="mu2edaq" if jump else None)


def body(account, host_fqdn, exists=None, status=True, facts=True, status_text=None, rc=0):
    lines = ["@@mu2edaq-report 1", "@@facts", "hostname=%s" % host_fqdn, "account=%s" % account, "sessions=0"]
    if facts:
        lines += ["os=AlmaLinux 9.9", "kernel=Linux 5.14", "tool.git=git version 2.52.1", "tool.dash=present"]
    if exists is not None:
        lines.append("@@exists")
        for name, state in exists.items():
            lines.append("%s\t%s\t/home/%s\t/bin/bash" % (name, state, name) if state == "1" else "%s\t%s" % (name,
                                                                                                              state))
    if status:
        doc = d.clean_status(host=host_fqdn, account=account)
        lines.append("@@status rc=%d" % rc)
        lines.append(status_text if status_text is not None else json.dumps(doc))
    lines.append("@@end")
    return "\n".join(lines)


def frame(nonce, account, text, rc=0, stderr=""):
    return "\n__MU2EDAQ_BEGIN__ %s %s\n%s\n__MU2EDAQ_STDERR__ %s %s\n%s\n__MU2EDAQ_END__ %s %s rc=%d\n" % (
        nonce, account, text, nonce, account, stderr, nonce, account, rc)


class Fleet(object):
    """Fake fleet answering sessions. ``logins[host]`` = accounts sshd admits (``root`` included or not);
    ``accounts[host]`` = existing accounts; ``down[host]`` = an ssh failure message."""

    def __init__(self, accounts, logins, down=None, jump_down=(), frame_rc=None, status_text=None):
        self.accounts = accounts
        self.logins = logins
        self.down = down or {}
        self.jump_down = set(jump_down)
        self.frame_rc = frame_rc or {}
        self.status_text = status_text or {}
        self.sessions = []
        self.lock = threading.Lock()

    def __call__(self, h, mode, login, accounts, args, nonce, payload):
        with self.lock:
            self.sessions.append((h.fqdn, mode, login, tuple(accounts), tuple(args)))
        if h.fqdn in self.down:
            return 255, "", self.down[h.fqdn]
        if h.jump and h.jump in self.jump_down:
            return 255, "", JUMP_DEAD
        if login not in self.logins.get(h.fqdn, ()):
            return 255, "", DENIED % (login, h.fqdn)
        out = "rc-file noise\n"
        exists_arg = args[args.index("--exists") + 1].split(",") if "--exists" in args else None
        for account in accounts:
            key = (h.fqdn, account)
            if mode == "root" and account not in self.accounts.get(h.fqdn, ()):
                out += frame(nonce, account, "", rc=100, stderr="mu2edaq-payload: no passwd entry for %s" % account)
                continue
            if key in self.frame_rc:
                out += frame(nonce, account, "", rc=self.frame_rc[key], stderr="setup: /tmp is full")
                continue
            exists = None
            if exists_arg is not None:
                exists = {a: ("1" if a in self.accounts.get(h.fqdn, ()) else "0") for a in exists_arg}
            text = body(account, h.fqdn, exists=exists, status="--skip-status" not in args,
                        status_text=self.status_text.get(key))
            out += frame(nonce, account, text)
        return 0, out, ""


def collect(targets_spec, fleet, sett=None, opts=None):
    hosts = {}
    targets = []
    for h, accounts in targets_spec:
        hosts[h.fqdn] = h
        for account in accounts:
            targets.append(Target(host=host_info(h), account=account))
    collector = Collector(targets, hosts, sett or settings(), opts or CollectOptions(checks=("dotfiles",), timeout=5,
                                                                                    connect_timeout=1),
                          b"tree", Redactor(["mu2edaq", "mu2eshift", "mu2etrk"]), run_id="t", session_fn=fleet)
    collector.run()
    return {t.key: t for t in targets}, collector


MGR = host("mu2e-mgr-01.fnal.gov", "mgr")
TRK = host("mu2e-trk-01.fnal.gov", "mc2")
W05 = host("mu2e-mc1-worker-05.fnal.gov", "mc1-worker", jump="g2gateway01.fnal.gov")
W16 = host("mu2e-mc1-worker-16.fnal.gov", "mc1-worker", jump="g2gateway01.fnal.gov")
TS = host("mu2edaq04.fnal.gov", "teststand")
ACCTS = ["mu2edaq", "mu2eshift", "mu2etrk"]


def test_probe_then_one_login_per_existing_account():
    fleet = Fleet(accounts={MGR.fqdn: ["mu2edaq", "mu2eshift"]}, logins={MGR.fqdn: ["mu2edaq", "mu2eshift"]})
    result, collector = collect([(MGR, ACCTS)], fleet)
    assert [(s[1], s[2]) for s in fleet.sessions] == [("login", "mu2edaq"), ("login", "mu2eshift")]
    probe_args = fleet.sessions[0][4]
    assert probe_args[probe_args.index("--exists") + 1] == "mu2eshift,mu2etrk"
    assert "--skip-status" not in probe_args  # the probe account is a target: its status is collected too
    assert result["mu2edaq@mu2e-mgr-01.fnal.gov"].collected
    assert result["mu2eshift@mu2e-mgr-01.fnal.gov"].collected
    absent = result["mu2etrk@mu2e-mgr-01.fnal.gov"]
    assert absent.absent and not absent.collected and absent.reach == "ok"
    assert [a.login for a in absent.attempts] == ["mu2edaq"]  # no failed login for an absent account
    # host facts of the probe session reach every target of the host
    assert result["mu2eshift@mu2e-mgr-01.fnal.gov"].facts["os"] == "AlmaLinux 9.9"
    assert "account" not in result["mu2eshift@mu2e-mgr-01.fnal.gov"].facts


def test_probe_account_that_is_not_a_target_skips_its_status():
    fleet = Fleet(accounts={MGR.fqdn: ["mu2edaq", "mu2etrk", "mu2eshift"]}, logins={MGR.fqdn: ["mu2edaq", "mu2etrk",
                                                                                             "mu2eshift"]})
    result, _ = collect([(MGR, ["mu2eshift", "mu2etrk"])], fleet, sett=settings(probe_accounts=("mu2edaq",)))
    first = fleet.sessions[0]
    assert first[2] == "mu2edaq" and "--skip-status" in first[4]
    assert sorted(s[2] for s in fleet.sessions[1:]) == ["mu2eshift", "mu2etrk"]
    assert all(t.collected for t in result.values())


def test_denied_logins_fall_back_to_one_root_session():
    fleet = Fleet(accounts={MGR.fqdn: ["mu2edaq", "mu2eshift", "mu2etrk"]}, logins={MGR.fqdn: ["root"]})
    result, _ = collect([(MGR, ACCTS)], fleet)
    modes = [(s[1], s[2]) for s in fleet.sessions]
    # both probe accounts denied (no second try for them), mu2etrk's own login denied, then root for all three
    assert modes == [("login", "mu2edaq"), ("login", "mu2eshift"), ("login", "mu2etrk"), ("root", "root")]
    assert fleet.sessions[3][3] == ("mu2edaq", "mu2eshift", "mu2etrk")
    for key, t in result.items():
        assert t.collected and t.mode == "root", key
        assert [a.reach for a in t.attempts][-1] == "ok"
        assert t.attempts[0].reach == "auth_denied"


def test_root_session_reports_absent_accounts():
    fleet = Fleet(accounts={W16.fqdn: ["mu2edaq"]}, logins={W16.fqdn: ["root"]})
    result, _ = collect([(W16, ACCTS)], fleet, sett=settings(access="root"))
    assert len(fleet.sessions) == 1 and fleet.sessions[0][1] == "root"
    assert result["mu2edaq@%s" % W16.fqdn].collected
    for account in ("mu2eshift", "mu2etrk"):
        t = result["%s@%s" % (account, W16.fqdn)]
        assert t.absent and t.payload_rc == 100


def test_login_only_class_ends_denied_without_root():
    fleet = Fleet(accounts={TRK.fqdn: ["mu2eshift"]}, logins={TRK.fqdn: []})
    result, _ = collect([(TRK, ["mu2eshift"])], fleet)
    t = result["mu2eshift@%s" % TRK.fqdn]
    assert t.reach == "auth_denied" and not t.collected
    assert [s[1] for s in fleet.sessions] == ["login"]  # mc2 has no root path


def test_unreachable_host_costs_one_session():
    fleet = Fleet(accounts={}, logins={}, down={MGR.fqdn: "ssh: connect to host %s port 22: Connection timed out\n"
                                                % MGR.fqdn})
    result, _ = collect([(MGR, ACCTS)], fleet)
    assert len(fleet.sessions) == 1
    assert {t.reach for t in result.values()} == {"timeout"}
    assert all(t.attempts and t.attempts[0].login == "mu2edaq" for t in result.values())


def test_no_access_path_is_skipped():
    fleet = Fleet(accounts={}, logins={})
    result, _ = collect([(TS, ["mu2edaq"])], fleet)
    t = result["mu2edaq@%s" % TS.fqdn]
    assert fleet.sessions == [] and t.reach == "skipped" and "access_order" in t.error


def test_jump_down_is_kept_or_reattributed():
    dead = Fleet(accounts={W05.fqdn: ["mu2edaq"]}, logins={W05.fqdn: ["mu2edaq"]}, jump_down={W05.jump})
    result, _ = collect([(W05, ["mu2edaq"])], dead)
    assert result["mu2edaq@%s" % W05.fqdn].reach == "jump_down"

    class Mixed(Fleet):
        def __call__(self, h, mode, login, accounts, args, nonce, payload):
            if h.fqdn == W05.fqdn:  # this target closes the forwarded connection before its banner
                with self.lock:
                    self.sessions.append((h.fqdn, mode, login, tuple(accounts), tuple(args)))
                return 255, "", JUMP_DEAD
            return Fleet.__call__(self, h, mode, login, accounts, args, nonce, payload)

    mixed = Mixed(accounts={W16.fqdn: ["mu2edaq"]}, logins={W16.fqdn: ["mu2edaq"]})
    result, _ = collect([(W05, ["mu2edaq"]), (W16, ["mu2edaq"])], mixed)
    # the hop through g2gateway01 is proven by worker-16, so worker-05 itself refused
    assert result["mu2edaq@%s" % W16.fqdn].collected
    assert result["mu2edaq@%s" % W05.fqdn].reach == "refused"


@pytest.mark.parametrize("rc,reach,fragment", [
    (101, "error", "not logged in as this account"),
    (103, "error", "runuser is not installed"),
    (104, "error", "without uid 0"),
    (105, "ok", "payload setup failed: setup: /tmp is full"),
    (124, "ok", "timed out on the host"),
])
def test_reserved_frame_codes(rc, reach, fragment):
    fleet = Fleet(accounts={MGR.fqdn: ["mu2eshift"]}, logins={MGR.fqdn: ["mu2eshift"]},
                  frame_rc={(MGR.fqdn, "mu2eshift"): rc})
    result, _ = collect([(MGR, ["mu2eshift"])], fleet)
    t = result["mu2eshift@%s" % MGR.fqdn]
    assert (t.reach, t.collected) == (reach, False)
    assert fragment in t.error


@pytest.mark.parametrize("text,fragment", [
    ("{not json", "invalid JSON"),
    ("[1, 2]", "not an object"),
    ('{"schema": "mu2edaq-dotfiles/status/2"}', "unsupported status schema"),
    ("", "printed nothing"),
])
def test_unusable_status_output(text, fragment):
    fleet = Fleet(accounts={MGR.fqdn: ["mu2eshift"]}, logins={MGR.fqdn: ["mu2eshift"]},
                  status_text={(MGR.fqdn, "mu2eshift"): text})
    result, _ = collect([(MGR, ["mu2eshift"])], fleet)
    t = result["mu2eshift@%s" % MGR.fqdn]
    assert t.reach == "ok" and not t.collected and fragment in t.error


def test_missing_status_keys_are_a_run_warning():
    doc = d.clean_status()
    del doc["vault"]
    fleet = Fleet(accounts={MGR.fqdn: ["mu2eshift"]}, logins={MGR.fqdn: ["mu2eshift"]},
                  status_text={(MGR.fqdn, "mu2eshift"): json.dumps(doc)})
    result, collector = collect([(MGR, ["mu2eshift"])], fleet)
    assert result["mu2eshift@%s" % MGR.fqdn].collected
    assert any("lacks key(s) vault" in w for w in collector.warnings)


def test_payload_carries_the_tree_and_the_account_script():
    seen = {}

    def fn(h, mode, login, accounts, args, nonce, payload):
        seen["program"] = decode_payload(payload)
        seen["args"] = args
        return 0, frame(nonce, login, body(login, h.fqdn)), ""

    opts = CollectOptions(checks=("dotfiles", "network"), timeout=7, connect_timeout=2, operator_principal="op@X.Y",
                          vault_addr="https://127.0.0.1:9", github_url="/srv/release.git", ssh_probe_dests=("h1",))
    targets = [Target(host=host_info(MGR), account="mu2eshift")]
    Collector(targets, {MGR.fqdn: MGR}, settings(), opts, b"TREE", Redactor(), session_fn=fn).run()
    program = seen["program"]
    assert "share/report/collect.sh" in program and "__MU2EDAQ_TREE_" in program
    assert "timeout -k 10" in program and "_mdq_tmo='7'" in program
    args = list(seen["args"])
    for option, value in (("--checks", "dotfiles,network"), ("--facts-account", "mu2eshift"),
                          ("--vault-addr", "https://127.0.0.1:9"), ("--github-url", "/srv/release.git"),
                          ("--operator-principal", "op@X.Y"), ("--ssh-probe", "h1"), ("--probe-timeout", "2")):
        assert args[args.index(option) + 1] == value
    assert targets[0].collected


def test_parse_body():
    text = "\n".join(["noise", "@@mu2edaq-report 1", "@@facts", "os=Alma = 9", "junk line", "@@exists",
                      "mu2etrk\t1\t/home/mu2etrk\t/bin/tcsh", "mu2ecr01\t0", "mu2ecr02\t?", "BAD\t1", "mu2ex\t2",
                      "@@status rc=1", '{"a": 1}', "@@end", "@@end", "trailing"])
    parsed = parse_body(text)
    assert parsed["marker"] and parsed["facts"] == {"os": "Alma = 9"}
    assert parsed["exists"] == {"mu2etrk": ("1", "/home/mu2etrk", "/bin/tcsh"), "mu2ecr01": ("0", "", ""),
                                "mu2ecr02": ("?", "", "")}
    assert parsed["status_rc"] == 1 and parsed["status_text"] == '{"a": 1}\n@@end'
    assert parse_body("") == {"marker": False, "facts": {}, "exists": None, "status_rc": None, "status_text": None}


def test_stage_tree_is_deterministic_and_selective(tmp_path):
    first, info = stage_tree(REPO)
    second, _ = stage_tree(REPO)
    assert first == second
    names = tarfile.open(fileobj=io.BytesIO(gzip.decompress(first))).getnames()
    assert "runtime/lib/core.sh" in names and "VERSION" in names and "config/accounts.yaml" in names
    assert not any(n.startswith(("share/report", "share/schema", "src/", "tests/", ".git")) for n in names)
    members = tarfile.open(fileobj=io.BytesIO(gzip.decompress(first))).getmembers()
    assert info["files"] == len([m for m in members if m.isfile()])
    assert {m.uid for m in members} == {0} and {m.mtime for m in members} == {0}
    script = [m for m in members if m.name == "runtime/lib/core.sh"][0]
    assert script.mode in (0o644, 0o755)
    stub, stub_info = stage_tree(d.STUB_TREE)
    stub_names = tarfile.open(fileobj=io.BytesIO(gzip.decompress(stub))).getnames()
    assert "runtime/bin/mu2edaq-dotfiles" in stub_names and stub_info["version"] == "0.9.0"
    exe = [m for m in tarfile.open(fileobj=io.BytesIO(gzip.decompress(stub))).getmembers()
           if m.name == "runtime/bin/mu2edaq-dotfiles"][0]
    assert exe.mode == 0o755
    with pytest.raises(ValueError):
        stage_tree(tmp_path)


def test_options_script_args():
    opts = CollectOptions(checks=("dotfiles",), connect_timeout=99)
    args = opts.script_args("mu2edaq", exists=["a", "b"], skip_status=True)
    assert args[args.index("--probe-timeout") + 1] == "30"  # capped
    assert args[args.index("--exists") + 1] == "a,b" and "--skip-status" in args
    assert "--operator-principal" not in args and "--vault-addr" not in args


# --------------------------------------------------------------------------------------------------------------
# share/report/collect.sh: why the Vault health probe failed (live baseline 2026-12-09: "unreachable" from
# mu2e-trk-01, mu2egateway01, mu2e-mc1-worker-05 and mu2e-mc1-cr-01, "ok" on mu2e-mgr-01 itself)
# --------------------------------------------------------------------------------------------------------------
VAULT = "https://mu2e-mgr-01.fnal.gov:8200"


def _collect_sh(tmp_path, shell, curl_env):
    env = {"PATH": "%s:/usr/bin:/bin" % d.FAKES_BIN, "LC_ALL": "C", "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "MU2EDAQ_PAYLOAD_ACCOUNT": "mu2eshift", "SHIM_LOG": str(tmp_path / "shim.log"),
           "SHIM_PYTHON": sys.executable}
    env.update(curl_env)
    proc = subprocess.run(list(shell) + [str(REPO / "share" / "report" / "collect.sh"), "--facts-account",
                                         "mu2eshift", "--checks", "network", "--vault-addr", VAULT, "--skip-status",
                                         "--probe-timeout", "2"],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                          timeout=120, cwd="/")
    assert proc.returncode == 0, proc
    facts = parse_body(proc.stdout.decode())["facts"]
    calls = [json.loads(line) for line in (tmp_path / "shim.log").read_text().splitlines()
             if line.strip() and json.loads(line).get("cmd") == "curl" and "--version" not in json.loads(line)["argv"]]
    assert len(calls) == 1 and calls[0]["argv"][-1] == VAULT + "/v1/sys/health", "one bounded probe"
    assert os.listdir(str(tmp_path)) == ["shim.log"], "the probe left files behind"
    return facts


def _shells():
    found = [("sh", ["/bin/sh"])]
    if shutil.which("dash"):
        found.append(("dash", [shutil.which("dash")]))
    return found


@pytest.mark.shell
@pytest.mark.parametrize("shell", _shells(), ids=[s[0] for s in _shells()])
@pytest.mark.parametrize("curl_env, health, reason, rc", [
    ({}, "unreachable", "refused", "7"),  # the fake's default: "Failed to connect", rc 7
    ({"SHIM_CURL_RC": "7"}, "unreachable", "refused", "7"),
    ({"SHIM_CURL_RC": "28"}, "unreachable", "timeout", "28"),
    ({"SHIM_CURL_RC": "6"}, "unreachable", "dns", "6"),
    ({"SHIM_CURL_RC": "60"}, "unreachable", "tls", "60"),
    ({"SHIM_CURL_RC": "35"}, "unreachable", "tls", "35"),
    ({"SHIM_CURL_RC": "77"}, "unreachable", "tls", "77"),
    ({"SHIM_CURL_RC": "56"}, "unreachable", "other:56", "56"),
    ({"SHIM_CURL_RC": "0", "SHIM_CURL_HTTP_CODE": "404"}, "error", "http:404", "0"),
    ({"SHIM_CURL_RC": "0"}, "ok", None, None),
    ({"SHIM_CURL_RC": "0", "SHIM_CURL_HTTP_CODE": "503"}, "sealed", None, None),
    ({"SHIM_CURL_RC": "0", "SHIM_CURL_HTTP_CODE": "473"}, "standby", None, None),
], ids=["default", "refused", "timeout", "dns", "tls-60", "tls-35", "tls-77", "other", "http-404", "ok", "sealed",
        "standby"])
def test_vault_probe_records_why_it_failed(tmp_path, shell, curl_env, health, reason, rc):
    facts = _collect_sh(tmp_path, shell[1], curl_env)
    assert facts["vault.addr"] == VAULT and facts["vault.health"] == health
    assert facts.get("vault.reason") == reason and facts.get("vault.curl_rc") == rc, facts
