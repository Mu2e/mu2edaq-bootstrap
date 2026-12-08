"""bin/ launchers: venv python when present, else python3 with PYTHONPATH=<repo>/src; symlinks; shellcheck."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LAUNCHERS = {
    "mu2edaq-dotfiles-deploy": "mu2edaq_bootstrap.deploy",
    "mu2edaq-dotfiles-report": "mu2edaq_bootstrap.report.cli",
}
PROBE_MODULE = """import json, os, sys
print(json.dumps({"module": __spec__.name, "file": __file__, "argv": sys.argv[1:], "cwd": os.getcwd(),
                  "pythonpath": os.environ.get("PYTHONPATH"), "via_venv": os.environ.get("VIA_VENV")}))
sys.exit(7)
"""


def fake_repo(tmp_path, launcher):
    """A minimal checkout: the real launcher plus stub modules that report how they were started."""
    repo = tmp_path / "repo with space"
    (repo / "bin").mkdir(parents=True)
    shutil.copy2(str(REPO / "bin" / launcher), str(repo / "bin" / launcher))
    pkg = repo / "src" / "mu2edaq_bootstrap"
    (pkg / "report").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "report" / "__init__.py").write_text("")
    (pkg / "deploy.py").write_text(PROBE_MODULE)
    (pkg / "report" / "cli.py").write_text(PROBE_MODULE)
    return repo


def run(argv, env=None, cwd=None):
    base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/")}
    base.update(env or {})
    return subprocess.run(argv, capture_output=True, text=True, env=base, cwd=cwd, timeout=60)


@pytest.mark.parametrize("launcher,module", sorted(LAUNCHERS.items()))
def test_python3_with_pythonpath_and_arguments_verbatim(tmp_path, launcher, module):
    repo = fake_repo(tmp_path, launcher)
    args = ["--hosts", "mu2e-trk-0{1..2}", "two words", "", "$HOME", "*"]
    proc = run([str(repo / "bin" / launcher)] + args, env={"PYTHONPATH": "/already/there"}, cwd=str(tmp_path))
    assert proc.returncode == 7, proc.stderr
    report = json.loads(proc.stdout)
    assert report["module"] == module
    assert report["file"].startswith(str(repo / "src"))
    assert report["argv"] == args
    assert report["cwd"] == os.path.realpath(str(tmp_path))  # the launcher does not change directory
    assert report["pythonpath"] == "%s/src:/already/there" % repo
    assert report["via_venv"] is None


@pytest.mark.parametrize("launcher", sorted(LAUNCHERS))
def test_prefers_the_repo_venv(tmp_path, launcher):
    repo = fake_repo(tmp_path, launcher)
    venv_python = repo / "venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text('#!/bin/sh\nVIA_VENV=yes exec "%s" "$@"\n' % sys.executable)
    venv_python.chmod(0o755)
    proc = run([str(repo / "bin" / launcher), "--version"])
    assert proc.returncode == 7, proc.stderr
    report = json.loads(proc.stdout)
    assert report["via_venv"] == "yes"
    assert report["pythonpath"] == "%s/src" % repo


@pytest.mark.parametrize("launcher", sorted(LAUNCHERS))
def test_resolves_symlinks_to_find_the_repo(tmp_path, launcher):
    repo = fake_repo(tmp_path, launcher)
    bindir = tmp_path / "home" / "bin"
    bindir.mkdir(parents=True)
    hop = tmp_path / "home" / "hop"
    hop.symlink_to(Path("..") / "repo with space" / "bin" / launcher)  # relative link
    (bindir / launcher).symlink_to(hop)  # absolute link to a relative link
    proc = run([str(bindir / launcher), "x"])
    assert proc.returncode == 7, proc.stderr
    assert json.loads(proc.stdout)["file"].startswith(os.path.realpath(str(repo / "src")))


@pytest.mark.parametrize("launcher", sorted(LAUNCHERS))
def test_refuses_an_unusable_python(tmp_path, launcher):
    repo = fake_repo(tmp_path, launcher)
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    old = fakebin / "python3"
    old.write_text("#!/bin/sh\nexit 1\n")  # stands in for Python < 3.9 or one without PyYAML
    old.chmod(0o755)
    proc = run([str(repo / "bin" / launcher)], env={"PATH": "%s:/usr/bin:/bin" % fakebin})
    assert proc.returncode == 3
    assert "is not Python >= 3.9 with PyYAML" in proc.stderr
    empty = tmp_path / "empty"
    empty.mkdir()
    proc = run(["/bin/bash", str(repo / "bin" / launcher)], env={"PATH": str(empty)})
    assert proc.returncode == 3 and "python3 not found" in proc.stderr


def test_launchers_are_executable_and_bash():
    for launcher in LAUNCHERS:
        path = REPO / "bin" / launcher
        assert os.access(str(path), os.X_OK)
        assert path.read_text().startswith("#!/usr/bin/env bash\n")


SHELLCHECK = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                            if os.path.exists("/opt/homebrew/bin/shellcheck") else None)


@pytest.mark.skipif(SHELLCHECK is None, reason="shellcheck not installed")
def test_launchers_are_shellcheck_clean():
    proc = subprocess.run([SHELLCHECK, "-x"] + [str(REPO / "bin" / name) for name in sorted(LAUNCHERS)],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout
