"""Access order per host class (fleet.yaml), --access overrides, jump account, root fallback policy."""

import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import access  # noqa: E402
from mu2edaq_bootstrap.inventory import Host, load_inventory  # noqa: E402
from mu2edaq_bootstrap.settings import FLEET_DEFAULTS, load_settings  # noqa: E402

SETTINGS = load_settings(None, FLEET_DEFAULTS, {}, (), [REPO / "config" / "fleet.yaml"])
INV = load_inventory(FIX / "mu2e_daq.yaml", [REPO / "config" / "inventory-overrides.yaml"],
                     REPO / "config" / "host-classes.yaml", jump_users=SETTINGS.jump_users)


def host_of_class(cls):
    return next(h for h in INV.hosts.values() if h.host_class == cls)


@pytest.mark.parametrize(
    "cls,expected",
    [
        # root first on the multi-account classes (user decision 2026-12-09, INTERFACES 17.1): one session
        # per host; login is the fallback after auth_denied
        ("mgr", ("root", "login")),
        ("mc1-worker", ("root", "login")),
        ("mc2", ("login", "root")),  # root after a denied login (user decision 2026-12-10)
        ("mc1-console", ("login",)),
        ("mc1-gateway", ("login",)),
        ("gateway", ("login", "root")),
        ("teststand", ("login",)),
    ],
)
def test_auto_order_from_repo_fleet_yaml(cls, expected):
    assert access.access_order(host_of_class(cls), SETTINGS) == expected


def test_cli_access_overrides_the_table():
    worker = host_of_class("mc1-worker")
    assert access.access_order(worker, types.SimpleNamespace(access="login", access_order=SETTINGS.access_order)) == (
        "login",)
    assert access.access_order(host_of_class("mc2"), types.SimpleNamespace(access="root")) == ("root",)
    with pytest.raises(ValueError):
        access.access_order(worker, types.SimpleNamespace(access="sudo"))


def test_unlisted_empty_and_invalid_classes():
    odd = Host("x.example.org", "x", (), "newclass", None, None)
    assert access.access_order(odd, types.SimpleNamespace()) == ("login",)  # default when unlisted
    assert access.access_order(odd, types.SimpleNamespace(access_order={"newclass": []})) == ()  # no access path
    assert access.access_order(odd, types.SimpleNamespace(access_order={"newclass": ["root", "root", "login"]})) == (
        "root", "login")
    assert access.access_order(odd, types.SimpleNamespace(access_order={"newclass": "root"})) == ("root",)
    with pytest.raises(ValueError):
        access.access_order(odd, types.SimpleNamespace(access_order={"newclass": ["su"]}))


def test_fallback_only_after_auth_denied():
    assert [r for r in ("ok", "auth_denied", "jump_down", "timeout", "dns", "refused", "unreachable", "error")
            if access.may_fall_back(r)] == ["auth_denied"]


def test_login_user():
    assert access.login_user("login", "mu2etem") == "mu2etem"
    assert access.login_user("root", "mu2etem") == "root"
    with pytest.raises(ValueError):
        access.login_user("su", "mu2etem")


def test_jump_login():
    worker = INV.hosts["mu2e-mc1-worker-16.fnal.gov"]
    assert access.jump_login(worker, SETTINGS) == "mu2edaq"  # fleet.yaml jump_users
    assert access.jump_login(worker, types.SimpleNamespace(jump_user="mu2eshift")) == "mu2eshift"  # --jump-user
    assert access.jump_login(INV.hosts["g2gateway01.fnal.gov"], types.SimpleNamespace(jump_user="x")) is None
