"""H-20: stream B modules are Python 3.9 code that imports only the standard library and PyYAML."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PKG = REPO / "src" / "mu2edaq_bootstrap"
B_MODULES = ["__init__", "settings", "inventory", "accounts", "selectors", "versions", "sshcmd", "classify",
             "payload", "executor", "access", "pacing_state"]
ALLOWED_THIRD_PARTY = {"yaml", "_yaml"}

# Evaluated in a fresh interpreter: import every B module and classify every module that got loaded.
PROBE = r"""
import importlib, json, os, sys, sysconfig
sys.path.insert(0, sys.argv[1])
before = set(sys.modules)
for name in json.loads(sys.argv[2]):
    importlib.import_module(name)
new = sorted(set(sys.modules) - before)
stdlib_dirs = {os.path.realpath(sysconfig.get_paths()[k]) for k in ("stdlib", "platstdlib")}
names = getattr(sys, "stdlib_module_names", None)  # Python 3.10+
report = {}
for mod in new:
    top = mod.split(".")[0]
    if top in report:
        continue
    module = sys.modules.get(top)
    origin = getattr(module, "__file__", None) or "built-in"
    if names is not None:
        kind = "stdlib" if top in names else "other"
    elif origin == "built-in" or top in sys.builtin_module_names:
        kind = "stdlib"
    else:
        path = os.path.realpath(origin)
        inside = any(path.startswith(d + os.sep) for d in stdlib_dirs)
        kind = "stdlib" if inside and "site-packages" not in path and "dist-packages" not in path else "other"
    report[top] = [kind, origin]
print(json.dumps(report))
"""


def is_pyyaml_cython_artifact(top, origin):
    """PyYAML's libyaml binding (_yaml) is compiled with Cython, which registers file-less pseudo-modules."""
    return origin == "built-in" and (top == "cython_runtime" or top.startswith("_cython_"))


def stdlib_names():
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return set(names)
    # Python 3.9: a module counts as stdlib if it is built in or lives in the stdlib directories.
    import importlib.util
    import sysconfig

    dirs = [sysconfig.get_paths()[k] for k in ("stdlib", "platstdlib")]

    class Lookup(set):
        def __contains__(self, top):
            if top in sys.builtin_module_names:
                return True
            spec = importlib.util.find_spec(top)
            origin = getattr(spec, "origin", None) or ""
            return spec is not None and (origin in ("built-in", "frozen") or (
                any(origin.startswith(d) for d in dirs) and "site-packages" not in origin))

    return Lookup()


@pytest.mark.parametrize("name", B_MODULES)
def test_static_imports_and_python39_grammar(name):
    source = (PKG / ("%s.py" % name)).read_text()
    tree = ast.parse(source, filename=name, feature_version=(3, 9))  # rejects syntax newer than 3.9
    stdlib = stdlib_names()
    seen = set()
    for node in ast.walk(tree):  # walks function bodies too: lazy imports are checked as well
        if isinstance(node, ast.Import):
            seen.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            seen.add(node.module.split(".")[0])
    bad = {top for top in seen if top not in stdlib and top not in ALLOWED_THIRD_PARTY and top != "__future__"}
    assert not bad, "%s imports %s" % (name, sorted(bad))


def test_every_b_module_uses_postponed_annotations():
    # annotations such as Optional[...] are never evaluated at import time on 3.9
    for name in B_MODULES:
        if name == "__init__":
            continue
        assert "from __future__ import annotations" in (PKG / ("%s.py" % name)).read_text(), name


def test_runtime_imports_are_stdlib_or_yaml():
    modules = ["mu2edaq_bootstrap"] + ["mu2edaq_bootstrap." + n for n in B_MODULES if n != "__init__"]
    proc = subprocess.run([sys.executable, "-c", PROBE, str(REPO / "src"), json.dumps(modules)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert "mu2edaq_bootstrap" in report
    others = {top: origin for top, (kind, origin) in report.items()
              if kind != "stdlib" and top not in ALLOWED_THIRD_PARTY and top != "mu2edaq_bootstrap"
              and not is_pyyaml_cython_artifact(top, origin)}
    assert not others, others
    assert "yaml" in report  # PyYAML is the one allowed dependency, and it is used
