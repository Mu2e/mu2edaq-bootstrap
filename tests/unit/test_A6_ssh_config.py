"""Stream A6: static checks of the managed ssh configuration (INTERFACES 13).

- home/ssh_config.in has the contract structure: stub header, IgnoreUnknown first, then the
  ~/.ssh/config.local include, then the release include, and nothing else;
- 10-mgr01-live.conf reproduces the live mu2e-mgr-01 ~/.ssh/config option for option
  (tests/fixtures/A6/live-mgr01-ssh-config is the surveyed file);
- every fragment is safe to concatenate and holds no personal user names, key paths, commands or
  includes;
- config/ssh-expectations.yaml agrees with a model of ssh's matching rules, exercises every Host
  block of every ssh class, and pins the route decisions of the contract.
ssh itself is run in tests/shell/test_A6_ssh.py.
"""

import re
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A6"))
import a6_helpers as a6  # noqa: E402

FRAGMENTS = sorted(a6.FRAGMENT_DIR.glob("*.conf"))
ROWS = a6.expectation_rows()
# Keywords that would run commands, read files outside the release, or name keys or people.
FORBIDDEN = ("include", "match", "proxycommand", "localcommand", "permitlocalcommand",
             "identityfile", "certificatefile", "identityagent", "controlpath", "knownhostscommand")
G2 = "mu2eshift@g2gateway01.fnal.gov"
IERC = "mu2edaq-gateway.fnal.gov"
# The route decisions of INTERFACES 13, per ssh class: dest -> expected proxyjump.
ROUTES = {
    "mc2": {"mu2e-mgr-01": "none", "mu2e-trk-01.fnal.gov": "none", "mu2e-mc1-worker-05": G2,
            "mu2e-mc1-cr-01": "none", "mu2edaq04": IERC, "g2gateway01.fnal.gov": "none",
            "mu2edaq-gateway.fnal.gov": "none", "mu2e-mc1-worker-05-data": "none"},
    "mc1": {"mu2e-mc1-worker-05": "none", "mu2e-mc1-cr-01": "none", "g2gateway01.fnal.gov": "none",
            "mu2edaq04": IERC, "mu2edaq-gateway.fnal.gov": "none"},
    "gateway": {"mu2e-mgr-01": "none", "mu2e-mc1-worker-05": G2, "mu2e-mc1-cr-01": "none",
                "mu2edaq04": "none", "g2gateway01.fnal.gov": "none"},
    "teststand": {"mu2edaq04": "none", "mu2edaq-gateway.fnal.gov": "none", "mu2e-mc1-worker-05": G2,
                  "g2gateway01.fnal.gov": "none"},
}


def _directives(text):
    """Non-comment lines, whitespace collapsed, keyword lower-cased (values kept as they are)."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        out.append(parts[0].lower() + (" " + " ".join(parts[1].split()) if len(parts) > 1 else ""))
    return out


# ---------------------------------------------------------------------------------------------
# home/ssh_config.in
# ---------------------------------------------------------------------------------------------
def test_stub_structure_is_the_contract():
    text = a6.SSH_CONFIG_IN.read_text(encoding="ascii")
    lines = text.splitlines()
    assert lines[0] == a6.STUB_HEADER
    assert text.endswith("\n") and "\r" not in text
    directives = [l for l in lines if l.strip() and not l.lstrip().startswith("#")]
    assert directives == [a6.IGNORE_UNKNOWN, "Include ~/.ssh/config.local",
                          "Include ~/.mu2edaq/current/ssh/config"]
    # Every directive is at the top level (no Host or Match before them).
    assert all(l == l.lstrip() for l in directives)


def test_release_config_repeats_the_same_ignore_unknown():
    frag = a6.FRAGMENT_DIR / "00-ignore-unknown.conf"
    assert _directives(frag.read_text()) == [_directives(a6.IGNORE_UNKNOWN)[0]]
    for cls, names in a6.ssh_classes_table().items():
        assert names[0] == "00-ignore-unknown", cls


def test_ignore_unknown_keeps_the_live_keywords():
    live = [l for l in a6.LIVE_SSH_CONFIG.read_text().splitlines() if l.startswith("IgnoreUnknown ")]
    assert len(live) == 1
    managed = set(a6.IGNORE_UNKNOWN.split()[1].split(","))
    assert set(live[0].split()[1].split(",")) <= managed
    assert managed == {"GSSAPIKeyExchange", "WarnWeakCrypto", "UseKeychain", "GSSAPIRenewalForcesRekey"}


# ---------------------------------------------------------------------------------------------
# The live mgr-01 options, verbatim
# ---------------------------------------------------------------------------------------------
def test_live_mgr01_options_are_reproduced_verbatim():
    live = [d for d in _directives(a6.LIVE_SSH_CONFIG.read_text())
            if not d.startswith("ignoreunknown ")]
    ours = _directives((a6.FRAGMENT_DIR / "10-mgr01-live.conf").read_text())
    assert ours == live
    # cfo (2 lines) + *-data* (4) + mu2e-* (2) + 12 calo aliases (2 each) + the broad block (2)
    assert len(ours) == 34


def test_live_comments_are_kept():
    ours = (a6.FRAGMENT_DIR / "10-mgr01-live.conf").read_text().splitlines()
    live_comments = [l for l in a6.LIVE_SSH_CONFIG.read_text().splitlines()
                     if l.startswith("#") and "IgnoreUnknown" not in l and "skip it." not in l]
    assert live_comments and all(c in ours for c in live_comments)


def test_live_block_precedes_every_route():
    """ssh keeps the first value: no fragment after 10-mgr01-live may set an option that the live
    block sets for an overlapping host, and every route fragment comes after it."""
    live_keys = {k for b in a6.parse_blocks((a6.FRAGMENT_DIR / "10-mgr01-live.conf").read_text())
                 for k in b.options}
    for frag in FRAGMENTS:
        if frag.name[:2] > "10":
            keys = {k for b in a6.parse_blocks(frag.read_text()) for k in b.options}
            assert not keys & live_keys, (frag.name, keys & live_keys)


# ---------------------------------------------------------------------------------------------
# Fragment hygiene
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("frag", FRAGMENTS, ids=lambda p: p.name)
def test_fragment_is_safe_to_concatenate(frag):
    data = frag.read_bytes()
    assert data.endswith(b"\n"), "the next fragment's first line would join this one's last"
    assert all(b in (9, 10) or 32 <= b < 127 for b in data), "plain ASCII only"
    blocks = a6.parse_blocks(data.decode("ascii"), frag.name)
    if frag.name != "00-ignore-unknown.conf":
        # A top-level option would land in the previous fragment's last Host block.
        assert blocks[0].options == {}, (frag.name, blocks[0].options)
    assert data.decode().splitlines()[0].startswith("# ---- mu2edaq-bootstrap ssh/config.d/" + frag.name)


@pytest.mark.parametrize("frag", FRAGMENTS + [a6.SSH_CONFIG_IN], ids=lambda p: p.name)
def test_no_commands_includes_keys_or_personal_users(frag):
    text = frag.read_text()
    accounts = set(yaml.safe_load((a6.REPO / "config" / "accounts.yaml").read_text())["accounts"])
    for d in _directives(text):
        key, _, value = d.partition(" ")
        if frag == a6.SSH_CONFIG_IN and key == "include":
            continue
        assert key not in FORBIDDEN, (frag.name, d)
        if key == "user":
            assert value in accounts, (frag.name, d)
        if key == "proxyjump":
            for hop in value.split(","):
                user = hop.split("@")[0] if "@" in hop else None
                assert user is None or user in accounts, (frag.name, d)
    assert not re.search(r"\bid_[a-z0-9_]+|\.ssh/id", text), frag.name


def test_route_map_fragments_set_nothing():
    for frag in a6.FRAGMENT_DIR.glob("20-routes-*.conf"):
        assert _directives(frag.read_text()) == [], frag.name
    for cls in a6.SSH_CLASSES:
        assert "20-routes-%s" % cls in a6.ssh_classes_table()[cls]


# ---------------------------------------------------------------------------------------------
# config/ssh-expectations.yaml against the model
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("cls", a6.SSH_CLASSES)
def test_every_host_block_is_exercised(cls):
    """Each option of each Host block of the class is witnessed by an expectation row whose dest
    takes that option from that block (first value wins), with the same value."""
    blocks = a6.parse_blocks(a6.class_config_bytes(cls).decode("ascii"), cls)
    rows = [r for r in ROWS if r.cls == cls]
    for i, block in enumerate(blocks):
        if not block.patterns:
            continue
        for key, value in block.options.items():
            witnesses = [r.dest for r in rows
                         if a6.effective(blocks, r.dest).get(key) == (value, i)
                         and r.expect.get(key) == value.lower()]
            assert witnesses, "%s: %s (%s %s) is not exercised by config/ssh-expectations.yaml" % (
                cls, block.source, key, value)


@pytest.mark.parametrize("cls", a6.SSH_CLASSES)
def test_expectations_agree_with_the_model(cls):
    """Every expected value is what the fragments decide, including keywords that the local ssh
    cannot print (gssapikeyexchange on macOS, warnweakcrypto before OpenSSH 10.1)."""
    blocks = a6.parse_blocks(a6.class_config_bytes(cls).decode("ascii"), cls)
    for row in [r for r in ROWS if r.cls == cls]:
        eff = a6.effective(blocks, row.dest)
        for key, want in row.expect.items():
            if key == "proxyjump" and want == "none":
                assert "proxyjump" not in eff, (row, eff.get("proxyjump"))
                continue
            assert key in eff, "%s %s: %s is not set by any fragment" % (cls, row.dest, key)
            assert eff[key][0].lower() == want, (row, eff[key])


@pytest.mark.parametrize("cls", a6.SSH_CLASSES)
def test_route_decisions(cls):
    rows = {r.dest: r for r in ROWS if r.cls == cls}
    blocks = a6.parse_blocks(a6.class_config_bytes(cls).decode("ascii"), cls)
    for dest, want in ROUTES[cls].items():
        assert dest in rows, "%s: no expectation row for %s" % (cls, dest)
        assert rows[dest].expect.get("proxyjump") == want, (cls, dest)
        got = a6.effective(blocks, dest).get("proxyjump", ("none", None))[0]
        assert got == want, (cls, dest, got)


def test_jump_hosts_never_jump():
    """Neither jump host matches a ProxyJump block in any class (no loops), and on the classes that
    contain a gateway, that gateway's own routes are direct."""
    for cls in a6.SSH_CLASSES:
        blocks = a6.parse_blocks(a6.class_config_bytes(cls).decode("ascii"), cls)
        for jump in ("g2gateway01.fnal.gov", "g2gateway01", IERC, "mu2edaq-gateway"):
            assert "proxyjump" not in a6.effective(blocks, jump), (cls, jump)
    mc1 = a6.parse_blocks(a6.class_config_bytes("mc1").decode("ascii"))
    assert "proxyjump" not in a6.effective(mc1, "mu2e-mc1-worker-01")
    gateway = a6.parse_blocks(a6.class_config_bytes("gateway").decode("ascii"))
    assert "proxyjump" not in a6.effective(gateway, "mu2edaq09.fnal.gov")


def test_teststand_patterns_follow_the_host_class_rule():
    """50-ierc spells out mu2edaq[0-9]* (config/host-classes.yaml) with ssh globs."""
    rule = [c for c in yaml.safe_load((a6.REPO / "config" / "host-classes.yaml").read_text())["classes"]
            if c["class"] == "teststand"][0]["patterns"]
    assert rule == ["mu2edaq[0-9]*"]
    block = [b for b in a6.parse_blocks((a6.FRAGMENT_DIR / "50-ierc-teststands-via-gateway.conf").read_text())
             if b.patterns][0]
    for name in ["mu2edaq%02d" % n for n in (1, 4, 7, 9, 10, 11, 13, 14, 22)] + ["mu2edaq7.fnal.gov"]:
        assert a6.host_matches(name, block.patterns), name
    for name in ("mu2edaq-gateway", "mu2edaq-gateway.fnal.gov", "mu2edaq", "mu2edaq04-data"):
        assert not a6.host_matches(name, block.patterns), name
