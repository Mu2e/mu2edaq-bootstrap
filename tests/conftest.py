"""Shared pytest fixtures and marker policy for mu2edaq-bootstrap (owner: stream E).

Binding contract: docs/INTERFACES.md section 15. Usage notes: tests/helpers/README.md.

Fixtures
    repo_root        repository root (session)
    tmp_home         empty HOME directory tmp_path/home/mu2etest
    installed_home   make_installed_home(tmp_path, repo_root): HOME with the current runtime/ and home/
    shim_env         dict: PATH with tests/fakes/bin first, SHIM_LOG (empty file), SHIM_PYTHON
    shim_calls       callable(cmd=None, events=("call",)) -> list of SHIM_LOG records
    fake_fleet       callable(topology=None) -> shim_env plus FAKE_FLEET / FAKE_FLEET_ROOT
    bash_kind        ShellKind("bash") with .path/.version; skips the test if it is marked
                     needs_bash5 and the harness bash is older than 4
    in_container     True inside tests/container/run.sh (session)
    container_only   skips the test outside the container

Marker policy (pytest.ini registers the markers; --strict-markers is on)
    live         skipped unless MU2EDAQ_LIVE=1; everything under tests/live/ counts as live
    container    skipped unless running in the test container ($MU2EDAQ_TEST_CONTAINER)
    needs_bash5  skipped when the bash used by the harness is older than 4 (macOS /bin/bash 3.2)
"""

import os
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent

# tests/ for "helpers", src/ for the operator tools (pytest 6.2 on EL9 has no "pythonpath" ini key).
for _p in (str(REPO_ROOT / "src"), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from helpers import layout  # noqa: E402
from helpers.fleet import fleet_env, write_fleet  # noqa: E402
from helpers.shims import read_shim_log, shim_environment  # noqa: E402

MARKERS = (
    "shell: drives a real POSIX shell or bash through tests/helpers/layout.run_shell",
    "csh: drives tcsh",
    "pty: needs a pseudo-terminal (tests/helpers/layout.run_pty)",
    "slow: takes more than a few seconds; skipped by the macOS smoke job",
    "container: runs only inside tests/container/run.sh alma9|alma10",
    "live: touches real DAQ hosts; skipped unless MU2EDAQ_LIVE=1",
    "needs_bash5: needs bash 4 or later; skipped when the harness bash is older",
)


def pytest_configure(config):
    # Registered here as well, so the policy holds when pytest runs with another ini file.
    for line in MARKERS:
        config.addinivalue_line("markers", line)


def in_container_env():
    # type: () -> bool
    return bool(os.environ.get("MU2EDAQ_TEST_CONTAINER"))


def live_enabled():
    # type: () -> bool
    return os.environ.get("MU2EDAQ_LIVE") == "1"


def _under_live_dir(item):
    try:
        Path(str(item.fspath)).resolve().relative_to(TESTS_DIR / "live")
        return True
    except ValueError:
        return False


def pytest_collection_modifyitems(config, items):
    live = live_enabled()
    container = in_container_env()
    bash_ok = None
    skip_reason = ""
    for item in items:
        if not live and (item.get_closest_marker("live") is not None or _under_live_dir(item)):
            item.add_marker(pytest.mark.skip(reason="live test: set MU2EDAQ_LIVE=1 to run against real hosts"))
        if not container and item.get_closest_marker("container") is not None:
            item.add_marker(pytest.mark.skip(reason="container-only: run tests/container/run.sh alma9|alma10"))
        if item.get_closest_marker("needs_bash5") is not None:
            if bash_ok is None:
                path, version = layout.find_bash()
                bash_ok = bool(version) and version[0] >= 4
                skip_reason = "needs bash >= 4; harness bash is %s %s (set MU2EDAQ_TEST_BASH)" % (
                    path, ".".join(map(str, version)) or "unknown")
            if not bash_ok:
                item.add_marker(pytest.mark.skip(reason=skip_reason))


# --------------------------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------------------------

@pytest.fixture(scope="session")
def repo_root():
    """The repository root (the directory holding pytest.ini)."""
    return REPO_ROOT


@pytest.fixture
def tmp_home(tmp_path):
    """An empty HOME, tmp_path/home/mu2etest (the same path installed_home uses)."""
    home = tmp_path / "home" / "mu2etest"
    home.mkdir(parents=True, exist_ok=True)
    return home


@pytest.fixture
def installed_home(tmp_path, repo_root):
    """HOME built by layout.make_installed_home from the repo's runtime/ and home/ (see there)."""
    return layout.make_installed_home(tmp_path, repo_root)


@pytest.fixture
def shim_env(tmp_path):
    """Environment entries for run_shell/subprocess: PATH = tests/fakes/bin + layout.BASE_PATH,
    SHIM_LOG (an empty file under tmp_path), SHIM_PYTHON (this interpreter)."""
    log = tmp_path / "shim.log"
    log.write_text("")
    return shim_environment(log)


@pytest.fixture
def shim_calls(shim_env):
    """Reader for the shim_env log: shim_calls(cmd=None, events=("call",)) -> list of dicts."""
    def calls(cmd=None, events=("call",)):
        return read_shim_log(shim_env["SHIM_LOG"], cmd=cmd, events=events)
    return calls


@pytest.fixture
def fake_fleet(tmp_path, shim_env):
    """Factory: fake_fleet(topology=None) writes tmp_path/fleet.yaml (None: the example fleet,
    tests/fakes/fleet-example.yaml) and returns shim_env plus FAKE_FLEET and FAKE_FLEET_ROOT."""
    def make(topology=None):
        path = write_fleet(tmp_path / "fleet.yaml", topology)
        env = dict(shim_env)
        env.update(fleet_env(path, tmp_path / "fleet-root"))
        return env
    return make


@pytest.fixture
def bash_kind(request):
    """layout.ShellKind("bash") carrying the interpreter path and version used by run_shell."""
    path, version = layout.find_bash()
    if request.node.get_closest_marker("needs_bash5") is not None and not (version and version[0] >= 4):
        pytest.skip("needs bash >= 4; harness bash is %s %s" % (path, ".".join(map(str, version))))
    return layout.ShellKind("bash", path, version)


@pytest.fixture(scope="session")
def in_container():
    """True when running inside tests/container/run.sh."""
    return in_container_env()


@pytest.fixture
def container_only(in_container):
    """Skip the requesting test unless it runs in the test container."""
    if not in_container:
        pytest.skip("container-only: run tests/container/run.sh alma9|alma10")
