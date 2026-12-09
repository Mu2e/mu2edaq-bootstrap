"""mu2edaq-dotfiles-deploy command line: subcommands, exit codes, settings precedence, --show-config, the loose
status reader, and H-20 for the stream C modules (Python 3.9 grammar, standard library plus PyYAML)."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mu2edaq_bootstrap import deploy
from mu2edaq_bootstrap.deploy import EXIT, StatusView, build_parser, main
from mu2edaq_bootstrap.journal import RunDir

REPO = Path(__file__).resolve().parents[2]
B_INVENTORY = REPO / "tests" / "fixtures" / "B" / "mu2e_daq.yaml"
C_MODULES = ["discovery", "domains", "journal", "printer", "deploy"]


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """No developer configuration: HOME, runs and the inventory under tmp_path."""
    for name in list(__import__("os").environ):
        if name.startswith("MU2EDAQ_DOTFILES_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MU2EDAQ_DOTFILES_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("MU2EDAQ_DOTFILES_INVENTORY", str(B_INVENTORY))
    (tmp_path / "home").mkdir()
    return tmp_path


def test_plan_is_the_default_subcommand():
    assert deploy._with_default_command([]) == ["plan"]
    assert deploy._with_default_command(["--hosts", "x"]) == ["plan", "--hosts", "x"]
    assert deploy._with_default_command(["install", "--yes"]) == ["install", "--yes"]
    assert deploy._with_default_command(["--version"]) == ["--version"]
    assert deploy._with_default_command(["--version", "v0.9.0"]) == ["plan", "--version", "v0.9.0"]
    ns = build_parser().parse_args(["plan", "--version", "v0.9.0", "--accounts", "mu2eshift"])
    assert ns.release == "v0.9.0" and ns.accounts == ["mu2eshift"]


def test_every_settings_option_defaults_to_none():
    """Otherwise settings precedence cannot tell "not given" from a default (B hand-off)."""
    parser = build_parser()
    for command in ("plan", "install", "update", "canary", "verify", "sandbox", "uninstall", "disable", "enable"):
        ns = parser.parse_args([command])
        for name in deploy.DEPLOY_DEFAULTS:
            assert getattr(ns, name, None) is None, (command, name)


def test_tool_version(capsys):
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.startswith("mu2edaq-dotfiles-deploy ")


@pytest.mark.parametrize("argv", [
    ["install", "--bogus"],
    ["install", "--per-jump", "0"],
    ["rollback"],
    ["plan", "--access", "sudo"],
])
def test_usage_errors_exit_64(argv, isolated):
    assert main(argv) == EXIT["usage"]


def test_semantic_usage_errors(isolated, capsys):
    assert main(["plan", "--hosts", "mu2e-trk-01"]) == EXIT["usage"]  # accounts must be explicit
    assert "no accounts selected" in capsys.readouterr().err
    assert main(["plan", "--hosts", "no-such-host", "--accounts", "mu2eshift"]) == EXIT["usage"]
    assert main(["install", "--per-jump", "9", "--accounts", "mu2eshift"]) == EXIT["usage"]  # Limits refuses > 8
    assert main(["install", "--local", "--hosts", "mu2e-trk-01"]) == EXIT["usage"]
    assert main(["canary", "--decision", "go"]) == EXIT["usage"]
    assert main(["ingest", str(isolated)]) == EXIT["usage"]
    assert main(["show-run", "nosuchrun"]) == EXIT["usage"]
    assert not (isolated / "runs").exists() or not list((isolated / "runs").iterdir())


def test_show_config_precedence(isolated, monkeypatch, capsys):
    env_file = isolated / "x.env"
    env_file.write_text("MU2EDAQ_DOTFILES_LOCK_RETRIES=5\nMU2EDAQ_DOTFILES_PARALLEL=7\n")
    monkeypatch.setenv("MU2EDAQ_DOTFILES_PARALLEL", "9")
    assert main(["install", "--show-config", "--env-file", str(env_file), "--per-host", "1",
                 "--checkout", "/srv/checkout"]) == 0
    lines = {line.split("=", 1)[0].strip(): line for line in capsys.readouterr().out.splitlines() if "=" in line}
    assert "[cli: command line]" in lines["per_host"] and lines["per_host"].split("=")[1].split()[0] == "1"
    assert "[env: MU2EDAQ_DOTFILES_PARALLEL]" in lines["parallel"]
    assert "[dotenv:" in lines["lock_retries"] and " 5 " in lines["lock_retries"] + " "
    assert '"/srv/checkout"' in lines["checkout"] and "[cli:" in lines["checkout"]
    assert "[yaml:" in lines["per_jump"] and "config/fleet.yaml" in lines["per_jump"]
    assert "[env: MU2EDAQ_DOTFILES_RUNS_DIR]" in lines["runs_dir"]


def test_deploy_options_never_collide_with_login_knobs():
    knobs = ("DISABLE", "SKIP", "TRACE", "BANNER", "PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "KRB",
             "IDENTITY", "VAULT", "UPDATE", "PROMPT_TIMEOUT", "SNOOZE_H", "INTEGRITY", "SECRETS_FILE", "NO_NETWORK")
    for name in deploy.DEPLOY_OPTIONS:
        assert not name.upper().startswith(knobs), name


D_FREE = {"state": "free", "owner": None, "age_s": None}
STATUS = {"schema": "mu2edaq-dotfiles/status/1", "installed": True, "version": "v0.9.0", "release_id": "v0.9.0-X",
          "commit": "c" * 40, "integrity": {"status": "clean", "modified": [], "missing": []},
          "lock": {"state": "free"}, "legacy": {"files": []}, "backups": [], "home_id": {"uuid": "u-1"},
          "home_stat": {"writable": True}, "safe_mode": {"active": False}, "exit_code": 0}


@pytest.mark.parametrize("change, field, expected", [
    ({}, "drift", False),
    ({"integrity": {"status": "drift", "modified": [".bashrc"]}}, "drift_paths", [".bashrc"]),
    ({"integrity": "modified"}, "drift", True),
    ({"integrity": "clean"}, "drift", False),
    ({"lock": "held mu2eshift@mgr:123 40"}, "lock", "held"),
    ({"lock": {"state": "stale"}}, "lock", "stale"),
    ({"backups": ["20261208T150405Z", {"ts": "20261207T010101Z"}]}, "backups", ["20261207T010101Z",
                                                                                   "20261208T150405Z"]),
    ({"backups": {"count": 1, "list": [{"name": "backups/20261208T150405Z"}]}}, "backups", ["20261208T150405Z"]),
    ({"legacy": {"files": [{"path": ".bashrc", "class": "hand-edited"}, ".profile"]}}, "legacy",
     [".bashrc", ".profile"]),
    ({"home_stat": {"writable": False}}, "writable", False),
    ({"installed": None, "version": None}, "installed", False),
    # the shapes of stream D's share/schema/status-v1.json (what the real status prints)
    ({"lock": {"install": {"state": "held", "owner": "x@h:1", "age_s": 5}, "check": D_FREE, "staging": []}}, "lock",
     "held"),
    ({"lock": {"install": {"state": "stale", "owner": "x@h:1", "age_s": 9000}, "check": D_FREE, "staging": []}},
     "lock", "stale"),
    ({"lock": {"install": D_FREE, "check": {"state": "held", "owner": "x@h:2", "age_s": 1}, "staging": []}}, "lock",
     "free"),
    ({"backups": {"count": 2, "bytes": 10, "latest": "20261208T150405Z"}}, "backups", ["20261208T150405Z"]),
    ({"backups": {"count": 2, "bytes": 10, "latest": "20261208T150405Z"}}, "backup_count", 2),
    ({"backups": {"count": 2, "bytes": 10, "latest": "20261208T150405Z"}}, "backups_listed", False),
    ({"backups": {"count": 0, "bytes": 0, "latest": None}}, "backups", []),
    ({"backups": {"count": 0, "bytes": 0, "latest": None}}, "backups_listed", True),
    ({"backups": {"count": 2, "latest": "20261208T150405Z", "legacy_latest": "20261201T000000Z"}}, "backups",
     ["20261201T000000Z", "20261208T150405Z"]),
    ({"backups": {"count": 2, "latest": "20261208T150405Z", "legacy_latest": "20261201T000000Z"}}, "backups_listed",
     True),
    ({"backups": ["20261208T150405Z"]}, "backup_count", 1),
    ({"backups": None}, "backup_count", None),
])
def test_status_view_reads_the_inner_shapes_loosely(change, field, expected):
    data = dict(STATUS)
    data.update(change)
    assert getattr(StatusView.parse(json.dumps(data)), field) == expected


def test_rollback_plan_restores_latest_when_the_install_backup_is_unknown(tmp_path):
    """An uninstall step of a rollback restores the backup set the run's install wrote; if the install displaced
    legacy files but its backup id is unknown, it restores "latest" (the tool's legacy files), never nothing."""
    run = RunDir.create(tmp_path, "install")
    host = {"fqdn": "h1.fnal.gov", "short": "h1", "groups": [], "host_class": "mc2", "jump": None,
            "jump_user": None, "port": None}
    run.write("meta.json", {"hosts": {"h1.fnal.gov": host}, "selection": {"local": None, "local_account": None}})
    journal = run.journal()
    cases = {"a": ([".bashrc"], None), "b": ([], None), "c": ([".profile"], "20261208T150405Z"), "d": ([], "x")}
    for account, (legacy, backup) in sorted(cases.items()):
        journal.write("step", step="install", outcome="installed", target="%s@h1.fnal.gov" % account,
                      host="h1.fnal.gov", account=account, access="login", domain="D-" + account,
                      before={"installed": False, "version": None, "legacy": legacy},
                      after={"installed": True, "version": "v0.9.0", "backup": backup})
    _hosts, targets, selection = deploy._rollback_selection(run)
    assert [t.key for t in targets] == ["d@h1.fnal.gov", "c@h1.fnal.gov", "b@h1.fnal.gov", "a@h1.fnal.gov"]
    plan = {entry["target"]: (entry["action"], entry["restore"]) for entry in selection["rollback"]}
    assert plan == {"a@h1.fnal.gov": ("uninstall", "latest"), "b@h1.fnal.gov": ("uninstall", None),
                    "c@h1.fnal.gov": ("uninstall", "20261208T150405Z"), "d@h1.fnal.gov": ("uninstall", "x")}


def test_status_view_rejects_other_documents():
    for text in (None, "", "[]", json.dumps({"schema": "other/1"}), "not json"):
        with pytest.raises(ValueError):
            StatusView.parse(text)


# ---------------------------------------------------------------------------------------- H-20 for stream C
@pytest.mark.parametrize("name", C_MODULES)
def test_python39_grammar_and_imports(name):
    source = (REPO / "src" / "mu2edaq_bootstrap" / ("%s.py" % name)).read_text()
    tree = ast.parse(source, filename=name, feature_version=(3, 9))
    allowed_third_party = {"yaml"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            tops = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                continue
            tops = [(node.module or "").split(".")[0]]
        else:
            continue
        for top in tops:
            if top in allowed_third_party or top == "__future__":
                continue
            spec = __import__("importlib.util").util.find_spec(top)
            origin = getattr(spec, "origin", "") or ""
            assert spec is not None and ("site-packages" not in origin and "dist-packages" not in origin), (name, top)


def test_modules_import_in_a_fresh_interpreter():
    code = "import sys; sys.path.insert(0, %r); import %s" % (
        str(REPO / "src"), ", ".join("mu2edaq_bootstrap.%s" % m for m in C_MODULES))
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_launcher_reaches_main(tmp_path):
    proc = subprocess.run([str(REPO / "bin" / "mu2edaq-dotfiles-deploy"), "--version"], capture_output=True,
                          text=True, env={"PATH": "%s:/usr/bin:/bin" % Path(sys.executable).parent,
                                          "HOME": str(tmp_path)})
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("mu2edaq-dotfiles-deploy ")
