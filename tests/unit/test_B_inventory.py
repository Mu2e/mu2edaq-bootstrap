"""H-02 / H-03: inventory merge (75 entries -> 69 hosts), overrides, host classes, jump users, search order."""

import hashlib
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import inventory  # noqa: E402
from mu2edaq_bootstrap.inventory import InventoryError, find_inventory, load_inventory  # noqa: E402

INVENTORY = FIX / "mu2e_daq.yaml"
OVERRIDES = REPO / "config" / "inventory-overrides.yaml"
CLASSES = REPO / "config" / "host-classes.yaml"
FLEET = yaml.safe_load((REPO / "config" / "fleet.yaml").read_text())


def golden():
    rows = {}
    for line in (FIX / "host_table_golden.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        fqdn, cls, jump, user, groups = line.split("\t")
        rows[fqdn] = (cls, None if jump == "-" else jump, None if user == "-" else user, tuple(groups.split("|")))
    return rows


def write(path, text):
    path.write_text(text)
    return path


def test_fixture_is_the_real_inventory_shape():
    doc = yaml.safe_load(INVENTORY.read_text())
    names = [entry["hostname"] for entry in doc["hosts"]]
    assert len(names) == 75
    assert len(set(names)) == 69
    assert names.count("mu2e-mgr-01.fnal.gov") == 7
    assert not any("g2gateway" in name for name in names)
    assert any("default" in (group.get("users") or []) for group in doc["groups"].values())
    assert doc["groups"]["Farm MC1"]["proxy_jump"] == "g2gateway01.fnal.gov"
    assert "proxy_user" not in doc["groups"]["Farm MC1"]


def test_75_entries_merge_into_69_hosts():
    inv = load_inventory(INVENTORY, [], CLASSES)
    assert len(inv.hosts) == 69
    assert inv.warnings == []
    mgr = inv.hosts["mu2e-mgr-01.fnal.gov"]
    assert mgr.groups == ("VNC", "DAQ Control")  # union, first-seen order
    assert mgr.short == "mu2e-mgr-01"
    assert all(len(host.groups) == len(set(host.groups)) for host in inv.hosts.values())


def test_overrides_add_the_mc1_gateways():
    inv = load_inventory(INVENTORY, [OVERRIDES], CLASSES)
    assert len(inv.hosts) == 71
    for name in ("g2gateway01.fnal.gov", "g2gateway02.fnal.gov"):
        host = inv.hosts[name]
        assert host.host_class == "mc1-gateway"
        assert host.groups == ("MC1 Gateways",)
        assert host.jump is None
    assert inv.overrides == (OVERRIDES,)


def test_golden_host_table_every_host():
    inv = load_inventory(INVENTORY, [OVERRIDES], CLASSES, jump_users=FLEET["jump_users"])
    table = golden()
    assert len(table) == 71
    assert set(inv.hosts) == set(table)
    for fqdn, (cls, jump, user, groups) in table.items():
        host = inv.hosts[fqdn]
        assert (host.host_class, host.jump, host.jump_user, host.groups) == (cls, jump, user, groups), fqdn
    assert inv.jumps == ("g2gateway01.fnal.gov", "mu2edaq-gateway.fnal.gov", "mu2egateway01.fnal.gov")


def test_dl01_null_proxy_jump_is_direct():
    inv = load_inventory(INVENTORY, [], CLASSES)
    assert inv.hosts["mu2e-dl-01.fnal.gov"].jump is None
    assert inv.hosts["mu2e-dl-02.fnal.gov"].jump == "mu2egateway01.fnal.gov"


def test_jump_user_comes_from_fleet_yaml_not_inventory_users():
    # Farm MC1's users list starts with "default" and has no proxy_user; neither may leak into jump_user.
    inv = load_inventory(INVENTORY, [], CLASSES)
    assert all(host.jump_user is None for host in inv.hosts.values())
    inv = load_inventory(INVENTORY, [], CLASSES, jump_users={"g2gateway01.fnal.gov": "mu2eshift"})
    worker = inv.hosts["mu2e-mc1-worker-05.fnal.gov"]
    assert (worker.jump, worker.jump_user) == ("g2gateway01.fnal.gov", "mu2eshift")
    assert inv.hosts["mu2e-trk-01.fnal.gov"].jump_user is None  # mu2egateway01 not listed
    # a dot-less key matches the jump host's short name
    inv = load_inventory(INVENTORY, [], CLASSES, jump_users={"mu2egateway01": "mu2edaq"})
    assert inv.hosts["mu2e-trk-01.fnal.gov"].jump_user == "mu2edaq"


def test_invalid_jump_user_rejected():
    with pytest.raises(InventoryError):
        load_inventory(INVENTORY, [], CLASSES, jump_users={"g2gateway01.fnal.gov": "-oProxyCommand=x"})


def test_sha256_is_of_the_inventory_bytes():
    inv = load_inventory(INVENTORY, [OVERRIDES], CLASSES)
    assert inv.sha256 == hashlib.sha256(INVENTORY.read_bytes()).hexdigest()
    assert inv.source == INVENTORY


def test_lookup_by_short_and_fqdn():
    inv = load_inventory(INVENTORY, [OVERRIDES], CLASSES)
    assert inv.get("mu2e-trk-07").fqdn == "mu2e-trk-07.fnal.gov"
    assert inv.get("MU2E-TRK-07.FNAL.GOV.").fqdn == "mu2e-trk-07.fnal.gov"
    assert inv.get("no-such-host") is None


def test_conflicting_duplicate_entries_keep_first_and_warn(tmp_path):
    inv_file = write(tmp_path / "inv.yaml", """
groups:
  A: {proxy_jump: gw-a.example.org}
  B: {proxy_jump: gw-b.example.org}
hosts:
  - {hostname: node-01.example.org, group: A}
  - {hostname: node-01.example.org, group: B}
  - {hostname: Node-01.Example.Org, group: A}
""")
    inv = load_inventory(inv_file, [], CLASSES)
    host = inv.hosts["node-01.example.org"]
    assert host.groups == ("A", "B")
    assert host.jump == "gw-a.example.org"
    assert len(inv.warnings) == 1 and "disagrees" in inv.warnings[0]


def test_override_semantics(tmp_path):
    inv_file = write(tmp_path / "inv.yaml", """
groups:
  A: {proxy_jump: gw-a.example.org}
hosts:
  - {hostname: node-01.example.org, group: A}
  - {hostname: node-02.example.org, group: A}
  - {hostname: node-03.example.org, group: A, port: 2222}
""")
    first = write(tmp_path / "o1.yaml", """
add_hosts:
  - {hostname: node-01.example.org, group: Extra, proxy_jump: null}
  - {hostname: node-02.example.org, group: Extra}
  - {hostname: new-01.example.org, group: A}
host_hints:
  node-02: {primary: true}
bogus_key: 1
""")
    second = write(tmp_path / "o2.yaml", """
exclude_hosts: ["node-03*", "nothing-matches-*"]
""")
    inv = load_inventory(inv_file, [first, second], CLASSES)
    assert set(inv.hosts) == {"node-01.example.org", "node-02.example.org", "new-01.example.org"}
    assert inv.hosts["node-01.example.org"].jump is None  # explicit override wins
    assert inv.hosts["node-01.example.org"].groups == ("A", "Extra")
    assert inv.hosts["node-02.example.org"].jump == "gw-a.example.org"  # no explicit key: unchanged
    assert inv.hosts["new-01.example.org"].jump == "gw-a.example.org"  # group default applies
    assert inv.hints == {"node-02.example.org": {"primary": True}}
    assert any("bogus_key" in w for w in inv.warnings)
    assert any("nothing-matches-*" in w for w in inv.warnings)


def test_port_is_carried(tmp_path):
    inv_file = write(tmp_path / "inv.yaml", "hosts:\n  - {hostname: a.example.org, port: 2222}\n")
    assert load_inventory(inv_file, [], CLASSES).hosts["a.example.org"].port == 2222


def test_self_jump_is_direct(tmp_path):
    inv_file = write(tmp_path / "inv.yaml", "hosts:\n  - {hostname: gw.example.org, proxy_jump: gw.example.org}\n")
    inv = load_inventory(inv_file, [], CLASSES)
    assert inv.hosts["gw.example.org"].jump is None
    assert inv.warnings


@pytest.mark.parametrize("bad", ["-oProxyCommand=touch /tmp/x", "two words.example.org", "user@host", "h:22", ""])
def test_invalid_hostnames_rejected(tmp_path, bad):
    inv_file = write(tmp_path / "inv.yaml", yaml.safe_dump({"hosts": [{"hostname": bad}]}))
    with pytest.raises(InventoryError):
        load_inventory(inv_file, [], CLASSES)


def test_none_path_gives_overrides_only():
    inv = load_inventory(None, [OVERRIDES], CLASSES)
    assert set(inv.hosts) == {"g2gateway01.fnal.gov", "g2gateway02.fnal.gov"}
    assert inv.sha256 == hashlib.sha256(b"").hexdigest()


def test_host_class_rules_first_match_wins(tmp_path):
    rules_file = write(tmp_path / "classes.yaml", """
classes:
  - {class: special, patterns: [mu2e-trk-01]}
  - {class: tracker, patterns: ["mu2e-trk-*"]}
  - {class: digits, patterns: ["mu2edaq[0-9]*"]}
default_class: other
""")
    rules = inventory.load_host_classes(rules_file)
    assert rules.classify("mu2e-trk-01") == "special"
    assert rules.classify("MU2E-TRK-02") == "tracker"
    assert rules.classify("mu2edaq07") == "digits"
    assert rules.classify("mu2edaq-gateway") == "other"
    assert rules.classes == ("special", "tracker", "digits", "other")


def test_repo_host_class_rules_on_tricky_names():
    rules = inventory.load_host_classes(CLASSES)
    expected = {
        "mu2edaq-gateway": "gateway",  # not teststand: mu2edaq[0-9]* needs a digit
        "mu2edaq01": "teststand",
        "mu2egateway03": "gateway",
        "g2gateway02": "mc1-gateway",
        "mu2e-mc1-cr-04": "mc1-console",
        "mu2e-mc1-worker-18": "mc1-worker",
        "mu2e-worker-01": "mc2",
        "mu2e-mgr-01": "mgr",
        "something-new": "mc2",  # default_class
    }
    assert {name: rules.classify(name) for name in expected} == expected


def test_repo_ssh_class_follows_the_home_domain():
    """Captain decision 2026-12-09 (INTERFACES 17.1): mu2egateway* is host class gateway with ssh class mc2 (it
    mounts mu2e-mgr-01's /home); mu2edaq-gateway* keeps ssh class gateway. ssh_class_of resolves like the
    installer's df_host_class: with a class, the matching rule of that class, else the class's own ssh class."""
    rules = inventory.load_host_classes(CLASSES)
    expected = {
        "mu2egateway01": "mc2", "mu2egateway03": "mc2", "mu2edaq-gateway": "gateway", "mu2edaq-gateway02": "gateway",
        "mu2e-mgr-01": "mc2", "mu2e-trk-01": "mc2", "mu2e-mc1-worker-05": "mc1", "mu2e-mc1-cr-01": "mc1",
        "g2gateway01": "mc1", "mu2edaq04": "teststand", "something-new": "mc2",
    }
    assert {name: rules.ssh_class_of(name) for name in expected} == expected
    assert rules.ssh_class_of("mu2egateway02", "gateway") == "mc2"
    assert rules.ssh_class_of("laptop", "gateway") == "gateway"  # no rule of gateway matches: ssh_class.gateway
    assert rules.ssh_class_of("mu2egateway01", "mgr") == "mc2"
    assert rules.ssh_class_of("x", "no-such-class") is None


def test_rule_ssh_class_in_a_small_file(tmp_path):
    rules_file = write(tmp_path / "classes.yaml", """
classes:
  - {class: gw, patterns: [plain-gw*]}
  - {class: gw, patterns: [shared-gw*], ssh_class: home}
default_class: home
ssh_class: {gw: gw, home: home}
""")
    rules = inventory.load_host_classes(rules_file)
    assert rules.classify("shared-gw1") == rules.classify("plain-gw1") == "gw"
    assert (rules.ssh_class_of("shared-gw1"), rules.ssh_class_of("plain-gw1")) == ("home", "gw")
    bad = write(tmp_path / "bad.yaml", "classes: [{class: a, patterns: [x], ssh_class: 3}]\ndefault_class: a\n")
    with pytest.raises(inventory.InventoryError):
        inventory.load_host_classes(bad)


@pytest.mark.parametrize("doc", ["classes: []\n", "classes: [{class: a}]\ndefault_class: x\n", "default_class: 3\n"])
def test_bad_host_class_files(tmp_path, doc):
    with pytest.raises(InventoryError):
        inventory.load_host_classes(write(tmp_path / "c.yaml", doc))


class TestFindInventory:
    def layout(self, tmp_path):
        repo = tmp_path / "main" / "mu2edaq-bootstrap"
        repo.mkdir(parents=True)
        sibling = tmp_path / "main" / "mu2edaq-cluster-tools" / "config" / "mu2e_daq.yaml"
        home = tmp_path / "home"
        user_copy = home / ".local" / "share" / "mu2edaq-cluster-tools" / "config" / "mu2e_daq.yaml"
        for path in (sibling, user_copy):
            path.parent.mkdir(parents=True)
            path.write_text("hosts: []\n")
        cli = tmp_path / "cli.yaml"
        cli.write_text("hosts: []\n")
        env_file = tmp_path / "env.yaml"
        env_file.write_text("hosts: []\n")
        return repo, sibling, home, user_copy, cli, env_file

    def test_order(self, tmp_path):
        repo, sibling, home, user_copy, cli, env_file = self.layout(tmp_path)
        env = {"HOME": str(home), "MU2EDAQ_DOTFILES_INVENTORY": str(env_file)}
        assert find_inventory(str(cli), env, repo) == cli
        assert find_inventory(None, env, repo) == env_file
        env.pop("MU2EDAQ_DOTFILES_INVENTORY")
        assert find_inventory(None, env, repo) == sibling
        sibling.unlink()
        assert find_inventory(None, env, repo) == user_copy
        user_copy.unlink()
        with pytest.raises(FileNotFoundError) as err:
            find_inventory(None, env, repo)
        assert str(sibling) in str(err.value) and str(user_copy) in str(err.value)

    def test_explicit_missing_is_an_error_not_a_fallthrough(self, tmp_path):
        repo, _sibling, home, _user, _cli, _env = self.layout(tmp_path)
        with pytest.raises(FileNotFoundError, match="--inventory"):
            find_inventory(str(tmp_path / "missing.yaml"), {"HOME": str(home)}, repo)
        with pytest.raises(FileNotFoundError, match="MU2EDAQ_DOTFILES_INVENTORY"):
            find_inventory(None, {"HOME": str(home), "MU2EDAQ_DOTFILES_INVENTORY": str(tmp_path / "nope")}, repo)

    def test_empty_env_value_is_unset(self, tmp_path):
        repo, sibling, home, _user, _cli, _env = self.layout(tmp_path)
        assert find_inventory("", {"HOME": str(home), "MU2EDAQ_DOTFILES_INVENTORY": ""}, repo) == sibling
