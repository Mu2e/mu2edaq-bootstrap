"""Self-tests of the conftest marker policy and fixtures (stream E).

A copy of pytest.ini, tests/conftest.py, tests/helpers and tests/fakes is made in a temporary
directory together with small probe tests, and pytest runs there in a subprocess with a
controlled environment, exactly as another stream's tests would run.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

PROBES = {
    "tests/unit/test_probe_policy.py": '''
import pytest

@pytest.mark.live
def test_live_marked():
    pass

@pytest.mark.container
def test_container_marked():
    pass

@pytest.mark.needs_bash5
def test_needs_bash5(bash_kind):
    assert bash_kind.version[0] >= 4

def test_container_only_fixture(container_only):
    pass

def test_plain():
    pass
''',
    "tests/live/test_probe_live_dir.py": '''
def test_unmarked_but_under_tests_live():
    pass
''',
    "tests/unit/test_probe_fixtures.py": '''
import os
from pathlib import Path

def test_fixtures(repo_root, tmp_home, installed_home, shim_env, shim_calls, bash_kind, in_container):
    assert (repo_root / "pytest.ini").is_file()
    assert installed_home == tmp_home.resolve()
    assert (installed_home / ".mu2edaq" / "current" / "MANIFEST").is_file()
    assert shim_env["PATH"].split(":")[0].endswith("tests/fakes/bin")
    assert Path(shim_env["SHIM_LOG"]).read_text() == ""
    assert shim_calls() == []
    assert bash_kind == "bash"
    assert isinstance(in_container, bool)

def test_fake_fleet_fixture(fake_fleet):
    env = fake_fleet()
    assert Path(env["FAKE_FLEET"]).is_file() and env["FAKE_FLEET_ROOT"].endswith("fleet-root")

def test_src_is_importable():
    import probe_pkg
    assert probe_pkg.VALUE == 42
''',
    "src/probe_pkg/__init__.py": "VALUE = 42\n",
}


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("conftest-sandbox")
    shutil.copy2(str(REPO / "pytest.ini"), str(root / "pytest.ini"))
    (root / "tests").mkdir()
    shutil.copy2(str(REPO / "tests" / "conftest.py"), str(root / "tests" / "conftest.py"))
    for sub in ("helpers", "fakes"):
        shutil.copytree(str(REPO / "tests" / sub), str(root / "tests" / sub),
                        ignore=shutil.ignore_patterns("__pycache__"))
    for rel, text in PROBES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def nested_pytest(root, env_overrides, *args):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MU2EDAQ_", "PYTEST_")) and k not in ("PYTHONPATH",)}
    env.update(env_overrides)
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rA", "-v"] + list(args),
                          cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    return proc.returncode, proc.stdout.decode()


def outcomes(output):
    """test name -> PASSED/SKIPPED/FAILED/ERROR, from the -v progress lines
    ("path::test_name SKIPPED (reason)  [ 12%]"; pytest 6.2 omits the reason)."""
    result = {}
    for line in output.splitlines():
        m = re.match(r"^(\S+::\S+) (PASSED|SKIPPED|FAILED|ERROR|XFAIL|XPASS)\b", line)
        if m:
            result[m.group(1).split("::")[-1]] = m.group(2)
    return result


def find(results, fragment):
    hits = [v for k, v in results.items() if fragment in k]
    assert hits, "no outcome for %s in %s" % (fragment, results)
    return hits[0]


def test_default_policy(sandbox):
    rc, out = nested_pytest(sandbox, {})
    assert rc == 0, out
    assert "live test: set MU2EDAQ_LIVE=1" in out
    assert "container-only: run tests/container/run.sh" in out
    res = outcomes(out)
    assert find(res, "test_live_marked") == "SKIPPED"
    assert find(res, "test_unmarked_but_under_tests_live") == "SKIPPED"
    assert find(res, "test_container_marked") == "SKIPPED"
    assert find(res, "test_container_only_fixture") == "SKIPPED"
    assert "test_plain" in out and "test_fixtures" in out
    assert find(res, "test_fixtures") == "PASSED"
    assert find(res, "test_fake_fleet_fixture") == "PASSED"
    assert find(res, "test_src_is_importable") == "PASSED"
    from helpers.layout import find_bash
    expected = "PASSED" if find_bash()[1] >= (4,) else "SKIPPED"
    assert find(res, "test_needs_bash5") == expected


def test_live_and_container_enabled(sandbox):
    rc, out = nested_pytest(sandbox, {"MU2EDAQ_LIVE": "1", "MU2EDAQ_TEST_CONTAINER": "probe"})
    assert rc == 0, out
    res = outcomes(out)
    assert find(res, "test_live_marked") == "PASSED"
    assert find(res, "test_unmarked_but_under_tests_live") == "PASSED"
    assert find(res, "test_container_marked") == "PASSED"
    assert find(res, "test_container_only_fixture") == "PASSED"
    rc, out = nested_pytest(sandbox, {"MU2EDAQ_LIVE": "yes"}, "tests/live")
    assert "SKIPPED" in out, "only the exact value 1 enables live tests"


def test_needs_bash5_follows_the_harness_bash(sandbox, tmp_path):
    fake = tmp_path / "bash"
    fake.write_text('#!/bin/sh\nprintf "3 2 57"\n')
    fake.chmod(0o755)
    rc, out = nested_pytest(sandbox, {"MU2EDAQ_TEST_BASH": str(fake)}, "-k", "needs_bash5")
    assert "needs bash >= 4; harness bash is %s 3.2.57" % fake in out
    assert find(outcomes(out), "test_needs_bash5") == "SKIPPED"
    fake.write_text('#!/bin/sh\nprintf "5 2 21"\n')
    rc, out = nested_pytest(sandbox, {"MU2EDAQ_TEST_BASH": str(fake)}, "-k", "needs_bash5")
    assert find(outcomes(out), "test_needs_bash5") == "PASSED", out


def test_strict_markers(sandbox):
    probe = sandbox / "tests" / "unit" / "test_probe_typo.py"
    probe.write_text("import pytest\n\n@pytest.mark.needs_bash4\ndef test_typo():\n    pass\n")
    try:
        rc, out = nested_pytest(sandbox, {}, str(probe.relative_to(sandbox)))
    finally:
        probe.unlink()
    assert rc != 0
    assert "'needs_bash4' not found in `markers` configuration option" in out


def test_registered_markers():
    import configparser
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(str(REPO / "pytest.ini"))
    section = ini["pytest"]
    names = [line.split(":")[0].strip() for line in section["markers"].strip().splitlines()]
    assert names == ["shell", "csh", "pty", "slow", "container", "live", "needs_bash5"]
    assert section["testpaths"] == "tests"
    assert "--strict-markers" in section["addopts"].split() and section["strict_markers"] == "true"
