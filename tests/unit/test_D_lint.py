"""Stream D lint and portability: the account script and the stub status (POSIX sh, shellcheck, dash),
the report package (Python 3.9 grammar, standard library plus PyYAML), the HTML assets and the launcher."""

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402

COLLECT = REPO / "share" / "report" / "collect.sh"
STUB = d.STUB_TREE / "runtime" / "bin" / "mu2edaq-dotfiles"
SHELL_FILES = [COLLECT, STUB]
PKG = REPO / "src" / "mu2edaq_bootstrap" / "report"
MODULES = sorted(p.stem for p in PKG.glob("*.py"))
SHELLCHECK = shutil.which("shellcheck") or ("/opt/homebrew/bin/shellcheck"
                                            if os.access("/opt/homebrew/bin/shellcheck", os.X_OK) else None)


def shell(name):
    path = shutil.which(name)
    if path is None:
        if name in os.environ.get("MU2EDAQ_TEST_REQUIRE_SHELLS", "").split():
            pytest.fail("%s is required here but missing" % name)
        pytest.skip("%s not installed" % name)
    return path


@pytest.mark.parametrize("path", SHELL_FILES, ids=lambda p: p.name)
def test_shellcheck(path):
    if SHELLCHECK is None:
        if os.environ.get("MU2EDAQ_TEST_CONTAINER"):
            pytest.fail("shellcheck missing in the test container")
        pytest.skip("shellcheck not installed")
    proc = subprocess.run([SHELLCHECK, "-s", "sh", str(path)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert proc.returncode == 0, proc.stdout.decode()


@pytest.mark.shell
@pytest.mark.parametrize("path", SHELL_FILES, ids=lambda p: p.name)
@pytest.mark.parametrize("kind", ["sh", "dash", "posix"])
def test_posix_syntax(path, kind):
    argv = {"sh": ["/bin/sh", "-n"], "dash": [shell("dash"), "-n"], "posix": [shell("bash"), "--posix", "-n"]}[kind]
    proc = subprocess.run(argv + [str(path)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert proc.returncode == 0, proc.stdout.decode()


def account_env(home, user="mu2etest"):
    return {"HOME": str(home), "USER": user, "LOGNAME": user, "SHELL": "/bin/sh", "PATH": "/usr/bin:/bin",
            "LC_ALL": "C", "MU2EDAQ_PAYLOAD_ACCOUNT": user}


@pytest.mark.shell
@pytest.mark.parametrize("kind", ["dash", "posix"])
def test_account_script_output_and_read_only(tmp_path, kind):
    """collect.sh as the payload runs it (env -i, cwd /, stdin /dev/null): sections, facts, read-only."""
    argv = {"dash": [shell("dash")], "posix": [shell("bash"), "--posix"]}[kind]
    home = tmp_path / "home"
    (home / ".krb5").mkdir(parents=True)
    tree = tmp_path / "tree"
    shutil.copytree(str(d.STUB_TREE), str(tree))
    env = account_env(home)
    env["MU2EDAQ_PAYLOAD_TREE"] = str(tree)
    # tests/fixtures/X/bin/gh writes ~/.local/state/gh/device-id on any run, as gh >= 2.80 does (CI run
    # 48218456379): the version probes must not run in the account's home.
    env["PATH"] = "%s:%s" % (REPO / "tests" / "fixtures" / "X" / "bin", env["PATH"])
    before = d.snapshot(tmp_path)
    proc = subprocess.run(argv + [str(COLLECT), "--facts-account", "mu2etest", "--checks", "keytab-kinit",
                                  "--exists", "root,nosuch-acct-zz,BAD", "--bogus"],
                          env=env, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert d.diff_snapshots(before, d.snapshot(tmp_path)) == []
    out = proc.stdout.decode()
    lines = out.splitlines()
    assert lines[0] == "@@mu2edaq-report 1" and lines[1] == "@@facts" and lines[-1] == "@@end"
    facts = dict(line.split("=", 1) for line in lines[2:lines.index("@@exists")])
    assert facts["account"] == "mu2etest" and facts["sessions"].isdigit()
    assert facts["kinit"] == "no-keytab"  # opt-in check ran without a keytab: no kinit call
    assert "os" in facts and "tool.git" in facts and "krb5.default_ccache" in facts
    assert facts["tool.gh"].startswith("gh version 2.104.0")
    exists = lines[lines.index("@@exists") + 1:[i for i, l in enumerate(lines) if l.startswith("@@status")][0]]
    states = dict((row.split("\t")[0], row.split("\t")[1]) for row in exists)
    assert "BAD" not in states  # names outside the account charset are dropped
    if shutil.which("getent"):
        assert states == {"root": "1", "nosuch-acct-zz": "0"}
    else:
        assert states == {"root": "?", "nosuch-acct-zz": "?"}
    status_rc = [l for l in lines if l.startswith("@@status rc=")][0]
    assert status_rc == "@@status rc=0"
    body = out.split(status_rc + "\n", 1)[1].rsplit("@@end", 1)[0]
    assert d.validate(json.loads(body), "status-v1") == []
    assert "unknown argument --bogus" in proc.stderr.decode()


@pytest.mark.shell
def test_account_script_argument_errors_and_missing_tree(tmp_path):
    env = account_env(tmp_path)
    proc = subprocess.run(["/bin/sh", str(COLLECT), "--checks"], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, timeout=60)
    assert proc.returncode == 2 and b"--checks needs a value" in proc.stderr
    proc = subprocess.run(["/bin/sh", str(COLLECT)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, timeout=60)
    assert proc.returncode == 0
    assert proc.stdout.decode().splitlines()[-2:] == ["@@status rc=127", "@@end"]
    assert b"no runtime/bin/mu2edaq-dotfiles" in proc.stderr


@pytest.mark.parametrize("name", MODULES)
def test_python39_grammar_and_imports(name):
    source = (PKG / ("%s.py" % name)).read_text()
    tree = ast.parse(source, filename=name, feature_version=(3, 9))
    tops = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            tops.add(node.module.split(".")[0])
    stdlib = set(getattr(sys, "stdlib_module_names", ())) or None
    allowed = {"yaml", "__future__"}
    if stdlib is not None:
        assert not {t for t in tops if t not in stdlib and t not in allowed}, (name, tops)
    if name != "__init__":
        assert "from __future__ import annotations" in source


RUNTIME_PROBE = r"""
import json, os, sys, sysconfig
sys.path.insert(0, sys.argv[1])
names = getattr(sys, "stdlib_module_names", None)
dirs = {os.path.realpath(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")}  # before the snapshot
before = set(sys.modules)
import mu2edaq_bootstrap.report.cli
report = {}
for mod in sorted(set(sys.modules) - before):
    top = mod.split(".")[0]
    if top in report:
        continue
    origin = getattr(sys.modules.get(top), "__file__", None) or "built-in"
    if names is not None:
        kind = "stdlib" if top in names else "other"
    elif origin == "built-in" or top in sys.builtin_module_names:
        kind = "stdlib"
    else:
        path = os.path.realpath(origin)
        inside = any(path.startswith(d + os.sep) for d in dirs)
        kind = "stdlib" if inside and "site-packages" not in path and "dist-packages" not in path else "other"
    report[top] = [kind, origin]
print(json.dumps(report))
"""


def test_runtime_imports_are_stdlib_or_yaml():
    """Import the CLI in a fresh interpreter; every newly loaded top-level module is stdlib or PyYAML
    (classified by name on Python >= 3.10, by location on 3.9, as in tests/unit/test_B_imports.py)."""
    proc = subprocess.run([sys.executable, "-c", RUNTIME_PROBE, str(REPO / "src")], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=60)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert "yaml" in report and "mu2edaq_bootstrap" in report
    # PyYAML's libyaml binding is compiled with Cython, which registers file-less pseudo-modules
    others = {top: origin for top, (kind, origin) in report.items()
              if kind != "stdlib" and top not in ("yaml", "_yaml", "mu2edaq_bootstrap")
              and not (origin == "built-in" and (top == "cython_runtime" or top.startswith("_cython_")))}
    assert others == {}


def test_html_assets_are_self_contained():
    for name in ("report.css", "report.js"):
        text = (REPO / "share" / "report" / name).read_text()
        assert "://" not in text and "</" not in text, name
        assert "url(" not in text and "@import" not in text, name


def test_launcher_runs_the_real_module(tmp_path):
    env = {"PATH": "%s:/usr/bin:/bin" % Path(sys.executable).parent, "HOME": str(tmp_path), "LC_ALL": "C"}
    proc = subprocess.run([str(REPO / "bin" / "mu2edaq-dotfiles-report"), "--version"], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.decode().startswith("mu2edaq-dotfiles-report ")
    proc = subprocess.run([str(REPO / "bin" / "mu2edaq-dotfiles-report"), "--from-dir",
                           str(REPO / "tests" / "fixtures" / "D" / "offline" / "run2"), "--fail-on", "never"],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.decode().startswith("mu2edaq-dotfiles-report  run ")
