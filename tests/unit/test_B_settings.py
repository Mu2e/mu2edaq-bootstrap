"""H-01: settings precedence (CLI > env > .env > YAML > default) and the recorded sources."""

import argparse
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import settings as st  # noqa: E402
from mu2edaq_bootstrap.settings import FLEET_DEFAULTS, Option, SettingsError, load_settings  # noqa: E402

DEFAULTS = {
    "alpha": 1,
    "beta": "b-default",
    "gamma": 3.5,
    "delta": False,
    "epsilon": ("x", "y"),
    "parallel": Option(12, yaml="limits.total"),
    "table": Option({}, kind="dict"),
}


def write(path, text):
    path.write_text(text)
    return path


@pytest.fixture
def layers(tmp_path):
    yaml_hi = write(tmp_path / "hi.yaml", "alpha: 40\nbeta: b-yaml-hi\ngamma: 4.5\ndelta: true\nlimits: {total: 9}\n"
                    "table: {a: hi, b: hi}\n")
    yaml_lo = write(tmp_path / "lo.yaml", "alpha: 50\nbeta: b-yaml-lo\ngamma: 5.5\ndelta: false\nepsilon: [lo]\n"
                    "limits: {total: 8}\ntable: {b: lo, c: lo}\n")
    env_hi = write(tmp_path / "hi.env", "MU2EDAQ_DOTFILES_ALPHA=30\nexport MU2EDAQ_DOTFILES_BETA='b-dotenv-hi'\n")
    env_lo = write(tmp_path / "lo.env", "MU2EDAQ_DOTFILES_ALPHA=31\nMU2EDAQ_DOTFILES_BETA=b-dotenv-lo\n"
                   "MU2EDAQ_DOTFILES_GAMMA=6.5\n")
    return [env_hi, env_lo], [yaml_hi, yaml_lo]


def test_each_layer_wins_exactly_where_it_should(layers):
    dotenv_paths, yaml_paths = layers
    ns = argparse.Namespace(alpha=10, beta=None, gamma=None, delta=None, epsilon=None, parallel=None, table=None)
    env = {"MU2EDAQ_DOTFILES_ALPHA": "20", "MU2EDAQ_DOTFILES_BETA": "b-env", "UNRELATED": "1"}
    s = load_settings(ns, DEFAULTS, env=env, dotenv_paths=dotenv_paths, yaml_paths=yaml_paths)
    assert (s.alpha, s.beta, s.gamma, s.delta, s.epsilon, s.parallel) == (10, "b-env", 6.5, True, ("lo",), 9)
    assert s.sources == {
        "alpha": "cli",
        "beta": "env",
        "gamma": "dotenv",
        "delta": "yaml",
        "epsilon": "yaml",
        "parallel": "yaml",
        "table": "yaml",
    }
    assert s.origins["alpha"] == "command line"
    assert s.origins["beta"] == "MU2EDAQ_DOTFILES_BETA"
    assert s.origins["gamma"] == "%s:3 (MU2EDAQ_DOTFILES_GAMMA)" % dotenv_paths[1]
    assert s.origins["delta"] == "%s:delta" % yaml_paths[0]
    assert s.origins["parallel"] == "%s:limits.total" % yaml_paths[0]
    assert s.files == [("dotenv", dotenv_paths[0]), ("dotenv", dotenv_paths[1]),
                       ("yaml", yaml_paths[0]), ("yaml", yaml_paths[1])]


def test_peeling_layers_off_one_by_one(layers):
    dotenv_paths, yaml_paths = layers
    env = {"MU2EDAQ_DOTFILES_ALPHA": "20"}
    s = load_settings(argparse.Namespace(alpha=10), DEFAULTS, env, dotenv_paths, yaml_paths)
    assert (s.alpha, s.sources["alpha"]) == (10, "cli")
    s = load_settings(argparse.Namespace(alpha=None), DEFAULTS, env, dotenv_paths, yaml_paths)
    assert (s.alpha, s.sources["alpha"]) == (20, "env")
    s = load_settings(None, DEFAULTS, {}, dotenv_paths, yaml_paths)
    assert (s.alpha, s.sources["alpha"]) == (30, "dotenv")  # first dotenv file wins
    s = load_settings(None, DEFAULTS, {}, dotenv_paths[1:], yaml_paths)
    assert (s.alpha, s.sources["alpha"]) == (31, "dotenv")
    s = load_settings(None, DEFAULTS, {}, (), yaml_paths)
    assert (s.alpha, s.sources["alpha"]) == (40, "yaml")  # first YAML file wins
    s = load_settings(None, DEFAULTS, {}, (), yaml_paths[1:])
    assert (s.alpha, s.sources["alpha"]) == (50, "yaml")
    s = load_settings(None, DEFAULTS, {}, (), ())
    assert (s.alpha, s.sources["alpha"], s.origins["alpha"]) == (1, "default", "built-in default")


def test_mappings_merge_per_key_across_yaml_files(layers):
    _dotenv, yaml_paths = layers
    s = load_settings(None, DEFAULTS, {}, (), yaml_paths)
    assert s.table == {"a": "hi", "b": "hi", "c": "lo"}
    assert s.origins["table"] == "%s:table + %s:table" % (yaml_paths[0], yaml_paths[1])
    # env and CLI replace a mapping wholesale
    s = load_settings(None, DEFAULTS, {"MU2EDAQ_DOTFILES_TABLE": "z=1,y=2"}, (), yaml_paths)
    assert (s.table, s.sources["table"]) == ({"z": "1", "y": "2"}, "env")


def test_empty_environment_value_counts_as_unset(layers):
    dotenv_paths, _yaml = layers
    s = load_settings(None, DEFAULTS, {"MU2EDAQ_DOTFILES_ALPHA": ""}, dotenv_paths, ())
    assert (s.alpha, s.sources["alpha"]) == (30, "dotenv")


def test_cli_none_is_not_given_but_false_is(layers):
    _dotenv, yaml_paths = layers
    s = load_settings(argparse.Namespace(delta=None), DEFAULTS, {}, (), yaml_paths)
    assert (s.delta, s.sources["delta"]) == (True, "yaml")
    s = load_settings(argparse.Namespace(delta=False), DEFAULTS, {}, (), yaml_paths)
    assert (s.delta, s.sources["delta"]) == (False, "cli")


def test_yaml_null_means_not_set_in_that_file(tmp_path):
    hi = write(tmp_path / "hi.yaml", "alpha: null\n")
    lo = write(tmp_path / "lo.yaml", "alpha: 7\n")
    s = load_settings(None, DEFAULTS, {}, (), [hi, lo])
    assert (s.alpha, s.origins["alpha"]) == (7, "%s:alpha" % lo)


@pytest.mark.parametrize(
    "name,raw,expected",
    [
        ("alpha", "42", 42),
        ("gamma", "2", 2.0),
        ("delta", "yes", True),
        ("delta", "OFF", False),
        ("epsilon", "a, b,,c", ("a", "b", "c")),
        ("epsilon", "[p, q]", ("p", "q")),
        ("table", "{mgr: [login, root], mc2: [login]}", {"mgr": ("login", "root"), "mc2": ("login",)}),
        ("table", "g2gateway01.fnal.gov=mu2edaq", {"g2gateway01.fnal.gov": "mu2edaq"}),
    ],
)
def test_string_parsing(name, raw, expected):
    s = load_settings(None, DEFAULTS, {"MU2EDAQ_DOTFILES_" + name.upper(): raw})
    assert getattr(s, name) == expected


@pytest.mark.parametrize(
    "env,needle",
    [
        ({"MU2EDAQ_DOTFILES_ALPHA": "twelve"}, "MU2EDAQ_DOTFILES_ALPHA"),
        ({"MU2EDAQ_DOTFILES_DELTA": "maybe"}, "MU2EDAQ_DOTFILES_DELTA"),
        ({"MU2EDAQ_DOTFILES_TABLE": "novalue"}, "MU2EDAQ_DOTFILES_TABLE"),
        ({"MU2EDAQ_DOTFILES_GAMMA": "1.2.3"}, "MU2EDAQ_DOTFILES_GAMMA"),
    ],
)
def test_bad_values_name_their_origin(env, needle):
    with pytest.raises(SettingsError, match=needle):
        load_settings(None, DEFAULTS, env)


def test_bad_yaml_type_names_file_and_key(tmp_path):
    bad = write(tmp_path / "bad.yaml", "limits: {total: lots}\n")
    with pytest.raises(SettingsError, match=r"bad\.yaml:limits\.total"):
        load_settings(None, DEFAULTS, {}, (), [bad])


def test_yaml_boolean_word_rejected_for_string_option(tmp_path):
    bad = write(tmp_path / "bad.yaml", "beta: yes\n")
    with pytest.raises(SettingsError, match="quote YAML words"):
        load_settings(None, DEFAULTS, {}, (), [bad])


def test_choices_enforced():
    with pytest.raises(SettingsError, match="not one of"):
        load_settings(None, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_ACCESS": "sudo"})
    with pytest.raises(SettingsError):
        load_settings(argparse.Namespace(transport="scp"), FLEET_DEFAULTS, {})


def test_unknown_yaml_keys_are_warnings(tmp_path):
    typo = write(tmp_path / "typo.yaml", "limts: {total: 3}\nlimits: {total: 4, burst: 9}\nalpha: 2\n")
    s = load_settings(None, DEFAULTS, {}, (), [typo])
    assert s.parallel == 4 and s.alpha == 2
    joined = "\n".join(s.warnings)
    assert "'limts'" in joined and "'limits.burst'" in joined
    assert len(s.warnings) == 2


def test_dotenv_format(tmp_path):
    env_file = write(tmp_path / ".env", "\n".join([
        "# comment",
        "",
        "export MU2EDAQ_DOTFILES_BETA=\"double quoted\"",
        "MU2EDAQ_DOTFILES_ALPHA = 5",
        "OTHER_KEY=ignored-by-settings",
        "this line is malformed",
        "MU2EDAQ_DOTFILES_GAMMA='0.25'",
    ]) + "\n")
    s = load_settings(None, DEFAULTS, {}, [env_file], ())
    assert (s.alpha, s.beta, s.gamma) == (5, "double quoted", 0.25)
    assert any(":6:" in w for w in s.warnings)
    assert st.read_dotenv(env_file)["OTHER_KEY"] == "ignored-by-settings"


def test_missing_files_are_skipped_but_broken_ones_fail(tmp_path):
    s = load_settings(None, DEFAULTS, {}, [tmp_path / "nope.env"], [tmp_path / "nope.yaml"])
    assert s.files == [] and s.alpha == 1
    broken = write(tmp_path / "broken.yaml", "alpha: [unclosed\n")
    with pytest.raises(SettingsError, match="broken.yaml"):
        load_settings(None, DEFAULTS, {}, (), [broken])
    scalar = write(tmp_path / "scalar.yaml", "just a string\n")
    with pytest.raises(SettingsError, match="mapping"):
        load_settings(None, DEFAULTS, {}, (), [scalar])


@pytest.mark.parametrize("name", ["sources", "origins", "files", "warnings", "Bad", "1x", "with-dash"])
def test_reserved_or_invalid_option_names(name):
    with pytest.raises(SettingsError):
        load_settings(None, {name: 1}, {})


def test_fleet_defaults_against_the_repo_fleet_yaml():
    s = load_settings(None, FLEET_DEFAULTS, {}, (), [REPO / "config" / "fleet.yaml"])
    assert s.warnings == []  # every key of config/fleet.yaml is understood
    assert (s.parallel, s.per_jump, s.per_host, s.per_domain) == (12, 4, 2, 1)
    assert s.sources["per_jump"] == "yaml"
    assert s.connect_timeout == 15 and s.install_timeout == 900
    assert s.jump_users["g2gateway01.fnal.gov"] == "mu2edaq"
    assert s.access_order["mc1-worker"] == ("root", "login") and s.access_order["mgr"] == ("root", "login")
    assert s.access_order["mc2"] == ("login", "root") and s.access_order["gateway"] == ("login", "root")
    assert s.probe_accounts == ("mu2edaq", "mu2eshift")
    assert (s.access, s.sources["access"]) == ("auto", "default")
    assert s.jump_user is None and s.command_timeout is None
    assert (s.connect_rate_per_host, s.connect_rate_window_s, s.throttle_backoff_s, s.throttle_retries) == (
        3, 60.0, 65.0, 2)
    assert s.sources["throttle_retries"] == "yaml"


def test_tool_keys_are_known_to_every_tool(tmp_path):
    """C-6/D-5 and INTERFACES 17.1 OD-10: the fleet YAML files are shared. report.* is part of FLEET_DEFAULTS, so
    deploy reads it (and shows it) like every fleet key; deploy's own keys are known to the report as well, so
    neither tool warns about the other's keys; typos still warn in both."""
    shared = write(tmp_path / "shared.yaml", "\n".join([
        "report: {checks: [dotfiles, kerberos], fail_on: error}",
        "checkout: /srv/checkout",
        "runs_dir: /srv/runs",
        "lock_retries: 5",
        "lock_retry_delay: 2.5",
        "limits: {total: 8}",
    ]) + "\n")
    assert {"report_checks", "report_fail_on"} <= set(FLEET_DEFAULTS)
    deploy_table = dict(FLEET_DEFAULTS, **st.DEPLOY_OPTIONS)
    d = load_settings(None, deploy_table, {}, (), [shared])
    r = load_settings(None, FLEET_DEFAULTS, {}, (), [shared])
    assert d.warnings == [] and r.warnings == []
    assert (d.checkout, d.runs_dir, d.lock_retries, d.lock_retry_delay, d.parallel) == (
        "/srv/checkout", "/srv/runs", 5, 2.5, 8)
    assert (d.report_checks, d.report_fail_on) == (("dotfiles", "kerberos"), "error")
    assert not hasattr(r, "checkout")
    assert (r.report_checks, r.report_fail_on, r.parallel) == (("dotfiles", "kerberos"), "error", 8)
    env = {"MU2EDAQ_DOTFILES_REPORT_FAIL_ON": "never", "MU2EDAQ_DOTFILES_REPORT_CHECKS": "ssh"}
    r = load_settings(None, FLEET_DEFAULTS, env, (), [shared])
    assert (r.report_checks, r.report_fail_on, r.sources["report_fail_on"]) == (("ssh",), "never", "env")
    typo = write(tmp_path / "typo.yaml", "report: {chekcs: [all]}\nrun_dir: /x\n")
    for table in (deploy_table, FLEET_DEFAULTS):
        joined = "\n".join(load_settings(None, table, {}, (), [typo]).warnings)
        assert "'report.chekcs'" in joined and "'run_dir'" in joined


def test_tool_tables_never_collide():
    """Deploy's table adds names, environment variables and YAML keys of its own; within FLEET_DEFAULTS every
    environment name and YAML key is unique too ("never reuse a knob name")."""
    seen_env, seen_yaml = {}, {}
    for table_name, table in (("fleet", FLEET_DEFAULTS), ("deploy", st.DEPLOY_OPTIONS)):
        for name, opt in table.items():
            env = opt.env or name.upper()
            ypath = opt.yaml or name
            assert env not in seen_env, (name, seen_env.get(env))
            assert ypath not in seen_yaml, (name, seen_yaml.get(ypath))
            seen_env[env], seen_yaml[ypath] = table_name, table_name


def test_fleet_cli_and_env_names():
    ns = argparse.Namespace(per_jump=6, jump_user="mu2eshift", access="root")
    env = {"MU2EDAQ_DOTFILES_PARALLEL": "3", "MU2EDAQ_DOTFILES_CONNECT_TIMEOUT": "7"}
    s = load_settings(ns, FLEET_DEFAULTS, env, (), [REPO / "config" / "fleet.yaml"])
    assert (s.per_jump, s.jump_user, s.access, s.parallel, s.connect_timeout) == (6, "mu2eshift", "root", 3, 7)
    assert [s.sources[n] for n in ("per_jump", "parallel", "per_host")] == ["cli", "env", "yaml"]


def test_standard_paths(tmp_path):
    repo, home = tmp_path / "repo", tmp_path / "home"
    yaml_paths, dotenv_paths = st.standard_paths(repo, home)
    assert yaml_paths == [home / ".config/mu2edaq/bootstrap/fleet.yaml", repo / "config/fleet.yaml"]
    assert dotenv_paths == [repo / ".env", home / ".config/mu2edaq/bootstrap/.env"]
    cfg = write(tmp_path / "cfg.yaml", "{}\n")
    envf = write(tmp_path / "x.env", "\n")
    yaml_paths, dotenv_paths = st.standard_paths(repo, home, config=cfg, env_file=envf)
    assert yaml_paths[0] == cfg and dotenv_paths[0] == envf
    with pytest.raises(SettingsError, match="--config"):
        st.standard_paths(repo, home, config=tmp_path / "missing.yaml")


def test_describe_lists_value_source_and_origin(layers):
    dotenv_paths, yaml_paths = layers
    s = load_settings(argparse.Namespace(alpha=10), DEFAULTS, {"MU2EDAQ_DOTFILES_BETA": "b"}, dotenv_paths,
                      yaml_paths)
    text = st.describe(s)
    assert "alpha    = 10  [cli: command line]" in text
    assert "beta     = \"b\"  [env: MU2EDAQ_DOTFILES_BETA]" in text
    assert "epsilon  = [\"lo\"]  [yaml: %s:epsilon]" % yaml_paths[1] in text
    assert "# yaml file read: %s" % yaml_paths[0] in text
