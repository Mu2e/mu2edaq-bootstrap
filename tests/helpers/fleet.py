"""Fake fleet helpers for deploy/report tests (owner: stream E).

The topology schema and the emulation rules are in tests/fakes/README.md. Typical use::

    env = fake_fleet({"hosts": {"mu2e-mgr-01.fnal.gov": {"accounts": {"mu2eshift": {}}}}})
    rc = subprocess.run([...deploy...], env={**os.environ, **env}).returncode
    home = sandbox_home(env["FAKE_FLEET"], "mu2e-mgr-01.fnal.gov", "mu2eshift")

Python 3.9; PyYAML (as for the rest of the test suite).
"""

import importlib.util
import os
import shutil
from pathlib import Path
from typing import Dict, Optional, Union

import yaml

from .shims import FAKES_DIR, FAKES_LIB

#: A realistic topology (MC-2 NFS domain, MC-1 behind g2gateway01, gateway, test stand, failures).
EXAMPLE_FLEET = FAKES_DIR / "fleet-example.yaml"

_MODULE = None


def fakefleet():
    """The tests/fakes/lib/fakefleet.py module (Fleet, Host, Account, parse_ssh, ...)."""
    global _MODULE
    if _MODULE is None:
        spec = importlib.util.spec_from_file_location("mu2edaq_fakefleet", str(FAKES_LIB / "fakefleet.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        _MODULE = module
    return _MODULE


def write_fleet(path, topology=None):
    # type: (Union[str, Path], Optional[dict]) -> Path
    """Write ``topology`` (a dict; None = a copy of EXAMPLE_FLEET) as YAML to ``path``,
    validate it by loading it, and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if topology is None:
        shutil.copyfile(str(EXAMPLE_FLEET), str(path))
    else:
        path.write_text(yaml.safe_dump(topology, sort_keys=False))
    fakefleet().Fleet(path, root=path.parent / "fleet-root")
    return path


def fleet_env(fleet_file, root=None):
    # type: (Union[str, Path], Optional[Union[str, Path]]) -> Dict[str, str]
    """FAKE_FLEET and FAKE_FLEET_ROOT for a topology file (root default: <file dir>/fleet-root)."""
    fleet_file = Path(fleet_file).resolve()
    return {"FAKE_FLEET": str(fleet_file),
            "FAKE_FLEET_ROOT": str(Path(root).resolve() if root else fleet_file.parent / "fleet-root")}


def load_fleet(fleet_file, root=None):
    """A fakefleet.Fleet for ``fleet_file`` (root as in fleet_env)."""
    env = fleet_env(fleet_file, root)
    return fakefleet().Fleet(env["FAKE_FLEET"], root=env["FAKE_FLEET_ROOT"])


def sandbox_home(fleet_file, host, account, root=None):
    # type: (Union[str, Path], str, str, Optional[Union[str, Path]]) -> Path
    """Sandbox directory of ``account``'s home on ``host`` (the host sandbox is created).
    NFS clients of a server return the server's directory: the same path for every member."""
    fleet = load_fleet(fleet_file, root)
    h = fleet.require_host(host)
    acct = h.account(account)
    if acct is None:
        raise KeyError("no account %s on %s" % (account, h.fqdn))
    fleet.ensure_host(h)
    return fleet.home_path(h, acct)


def on_host_env(fleet_file, host, account, root=None):
    # type: (Union[str, Path], str, str, Optional[Union[str, Path]]) -> Dict[str, str]
    """Environment that makes the shims answer as if running ON ``host`` as ``account``
    (what the fake ssh sets for remote commands): FAKE_FLEET_HOST/USER/UID/GID/GROUP/IP,
    SHIM_KRB5_ROOT, HOME. Use it for --local style tests that run on a fleet host."""
    fleet = load_fleet(fleet_file, root)
    h = fleet.require_host(host)
    acct = h.account(account)
    if acct is None:
        raise KeyError("no account %s on %s" % (account, h.fqdn))
    fleet.ensure_host(h)
    env = fakefleet().fleet_vars(fleet, h, acct)
    env.update({"HOME": str(fleet.home_path(h, acct)), "USER": acct.name, "LOGNAME": acct.name,
                "TMPDIR": str(fleet.tmp_dir(h))})
    return env
