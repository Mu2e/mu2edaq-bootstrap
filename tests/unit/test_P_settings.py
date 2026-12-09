"""Contract 1.6 settings: connect_rate_per_host, connect_rate_window_s, throttle_backoff_s, throttle_retries.

Precedence (B's rules, DESIGN C.1): command line > MU2EDAQ_DOTFILES_* environment > .env > YAML (limits.*) >
built-in default; the same option names on both tools; no collision with the login knobs.
"""

import argparse
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import deploy  # noqa: E402
from mu2edaq_bootstrap.executor import Pacing  # noqa: E402
from mu2edaq_bootstrap.report import cli as report_cli  # noqa: E402
from mu2edaq_bootstrap.settings import FLEET_DEFAULTS, SettingsError, load_settings  # noqa: E402

KEYS = {
    "connect_rate_per_host": ("CONNECT_RATE_PER_HOST", "limits.connect_rate_per_host", 3, "--connect-rate-per-host"),
    "connect_rate_window_s": ("CONNECT_RATE_WINDOW_S", "limits.connect_rate_window_s", 60.0, "--connect-rate-window-s"),
    "throttle_backoff_s": ("THROTTLE_BACKOFF_S", "limits.throttle_backoff_s", 65.0, "--throttle-backoff-s"),
    "throttle_retries": ("THROTTLE_RETRIES", "limits.throttle_retries", 2, "--throttle-retries"),
}
LOGIN_KNOBS = ("DISABLE", "SKIP", "TRACE", "BANNER", "PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "KRB",
               "IDENTITY", "VAULT", "UPDATE", "PROMPT_TIMEOUT", "SNOOZE_H", "INTEGRITY", "SECRETS_FILE", "NO_NETWORK")


def write(path, text):
    path.write_text(text)
    return path


def test_defaults_names_and_yaml_keys():
    s = load_settings(None, FLEET_DEFAULTS, {})
    for name, (env, ypath, default, _flag) in KEYS.items():
        opt = FLEET_DEFAULTS[name]
        assert (opt.env or name.upper()) == env and opt.yaml == ypath, name
        assert getattr(s, name) == default and s.sources[name] == "default", name
        assert not env.startswith(LOGIN_KNOBS), name
    assert Pacing.from_settings(s) == Pacing(3, 60.0, 65.0, 2)


@pytest.mark.parametrize("name", sorted(KEYS))
def test_precedence_cli_env_dotenv_yaml_default(tmp_path, name):
    env_name, ypath, _default, _flag = KEYS[name]
    group, key = ypath.split(".")
    values = {"yaml": "7", "dotenv": "8", "env": "9", "cli": "10"}
    yaml_file = write(tmp_path / "fleet.yaml", "%s:\n  %s: %s\n" % (group, key, values["yaml"]))
    dotenv = write(tmp_path / ".env", "MU2EDAQ_DOTFILES_%s=%s\n" % (env_name, values["dotenv"]))
    env = {"MU2EDAQ_DOTFILES_%s" % env_name: values["env"]}
    ns = argparse.Namespace(**{name: float(values["cli"]) if name.endswith("_s") else int(values["cli"])})

    layers = [
        (ns, env, [dotenv], [yaml_file], "cli", 10),
        (None, env, [dotenv], [yaml_file], "env", 9),
        (None, {}, [dotenv], [yaml_file], "dotenv", 8),
        (None, {}, [], [yaml_file], "yaml", 7),
    ]
    for cli_ns, environ, dotenvs, yamls, source, expected in layers:
        s = load_settings(cli_ns, FLEET_DEFAULTS, environ, dotenvs, yamls)
        assert (getattr(s, name), s.sources[name]) == (expected, source), (name, source)
        assert s.warnings == []
    assert "%s:%s" % (yaml_file, ypath) in load_settings(None, FLEET_DEFAULTS, {}, (), [yaml_file]).origins[name]


def test_fractional_windows_and_invalid_values(tmp_path):
    s = load_settings(None, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_CONNECT_RATE_WINDOW_S": "1.5",
                                             "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "0.25"})
    assert (s.connect_rate_window_s, s.throttle_backoff_s) == (1.5, 0.25)
    with pytest.raises(SettingsError, match="MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST"):
        load_settings(None, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "three"})
    with pytest.raises(ValueError):
        Pacing.from_settings(types.SimpleNamespace(connect_rate_per_host=-1))
    with pytest.raises(ValueError):
        Pacing.from_settings(types.SimpleNamespace(connect_rate_window_s=0))


@pytest.mark.parametrize("parser,prefix", [(deploy.build_parser, ["plan"]), (report_cli.build_parser, [])],
                         ids=["deploy", "report"])
def test_both_tools_accept_the_options(parser, prefix):
    argv = prefix + ["--connect-rate-per-host", "2", "--connect-rate-window-s", "90", "--throttle-backoff-s", "70.5",
                     "--throttle-retries", "4"]
    ns = parser().parse_args(argv)
    assert (ns.connect_rate_per_host, ns.connect_rate_window_s, ns.throttle_backoff_s, ns.throttle_retries) == (
        2, 90.0, 70.5, 4)
    s = load_settings(ns, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "5"})
    assert (s.connect_rate_per_host, s.sources["connect_rate_per_host"]) == (2, "cli")
    unset = parser().parse_args(prefix)
    assert all(getattr(unset, name) is None for name in KEYS)  # "not given" stays distinguishable


@pytest.mark.parametrize("argv", [["--connect-rate-per-host", "-1"], ["--connect-rate-window-s", "0"],
                                  ["--throttle-retries", "-2"], ["--throttle-backoff-s", "-5"]])
def test_deploy_refuses_negative_values(argv, capsys):
    with pytest.raises(SystemExit) as info:
        deploy.build_parser().parse_args(["plan"] + argv)
    assert info.value.code == 64


def test_show_config_lists_the_keys(capsys, monkeypatch, tmp_path):
    for name in list(__import__("os").environ):
        if name.startswith("MU2EDAQ_DOTFILES_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MU2EDAQ_DOTFILES_THROTTLE_RETRIES", "5")
    assert report_cli.main(["--show-config"]) == 0
    out = capsys.readouterr().out
    lines = {line.split("=")[0].strip(): line for line in out.splitlines() if "=" in line and not line.startswith("#")}
    assert "[yaml:" in lines["connect_rate_per_host"] and "limits.connect_rate_per_host" in lines["connect_rate_per_host"]
    assert lines["throttle_retries"].split("=")[1].split()[0] == "5" and "[env: MU2EDAQ_DOTFILES_THROTTLE_RETRIES]" in \
        lines["throttle_retries"]
