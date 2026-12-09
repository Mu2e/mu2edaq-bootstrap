"""Contract 1.7, operator side of the sandbox measurement (gate G2): nearest-rank median and p95 of the samples, the
empty-home baseline, ``added_ms_p95 = p95(installed) - median(baseline)``, the login budget over the interactive
commands (a warning, never a failure), redacted output heads, "tcsh -l: not installed", the step detail and
show-run; the two new settings.

The live evidence (2026-12-09, v0.9.0, one sample each): bash -l -i 267-623 ms with 254-266 bytes on stderr and no
baseline, so the "added" time of G2 was unknown. These tests use synthetic sandbox/2 documents; the account script
itself is tested in test_S_sandbox_script.py and on the fake fleet in tests/fleet/test_S_sandbox_pacing_fleet.py.
"""

import io
import sys
import types
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import deploy  # noqa: E402
from mu2edaq_bootstrap.report.redact import Redactor  # noqa: E402
from mu2edaq_bootstrap.settings import FLEET_DEFAULTS, load_settings  # noqa: E402

LOGIN_KNOBS = ("DISABLE", "SKIP", "TRACE", "BANNER", "PATH_PREPEND", "PATH_APPEND", "MANPATH_PREPEND", "KRB",
               "IDENTITY", "VAULT", "UPDATE", "PROMPT_TIMEOUT", "SNOOZE_H", "INTEGRITY", "SECRETS_FILE", "NO_NETWORK")
NO_TTY = "bash: cannot set terminal process group (-1): Inappropriate ioctl for device\nbash: no job control in this shell\n"


def entry(cmd, samples, base, interactive=None, rc=0, out=0, err=0, stdout_head="", stderr_head="", base_err=""):
    data = {"cmd": cmd, "interactive": cmd in ("bash -l -i", "tcsh -l") if interactive is None else interactive,
            "available": True, "rc": rc, "samples_ms": list(samples), "stdout_bytes": out, "stderr_bytes": err,
            "stdout_head": stdout_head, "stderr_head": stderr_head}
    data["baseline"] = None if base is None else {
        "rc": 0, "samples_ms": list(base), "stdout_bytes": 0, "stderr_bytes": len(base_err), "stdout_head": "",
        "stderr_head": base_err}
    return data


def plain():
    return Redactor(long_tokens=deploy.SANDBOX_TOKEN_CHARS)


def by_cmd(entries):
    return {e["cmd"]: e for e in entries}


# --------------------------------------------------------------------------------------------------------------
# statistics
# --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("values, percent, expected", [
    ([5], 50, 5), ([5], 95, 5),
    ([3, 1, 2], 50, 2), ([3, 1, 2], 95, 3),
    ([4, 1, 3, 2], 50, 2),          # nearest rank: ceil(0.5 x 4) = 2nd smallest (the lower median)
    ([10, 20, 30, 40, 50], 95, 50),  # ceil(4.75) = 5th
    (list(range(1, 21)), 95, 19),    # ceil(19.0) = 19th, no float rounding up to the 20th
    (list(range(1, 101)), 95, 95),
    ([], 50, None),
])
def test_nearest_rank(values, percent, expected):
    assert deploy._rank(values, percent) == expected


def test_added_is_p95_installed_minus_median_baseline():
    smoke = [entry("bash -l -i", [300, 280, 290, 400, 310], [250, 260, 255, 251, 900], err=254, base_err=NO_TTY),
             entry("sh -l", [100, 103, 101, 99, 102], [90, 91, 92, 93, 94]),
             {"cmd": "tcsh -l", "interactive": True, "available": False},
             entry("bash -c true", [3, 3, 4, 3, 3], [2, 2, 2, 2, 2])]
    entries, verdict = deploy._sandbox_measure(smoke, 250, plain())
    e = by_cmd(entries)
    bash = e["bash -l -i"]
    assert (bash["samples"], bash["median_ms"], bash["p95_ms"]) == (5, 300, 400)
    assert (bash["baseline_median_ms"], bash["baseline_p95_ms"]) == (255, 900)
    assert bash["added_ms_p95"] == 400 - 255 and bash["over_budget"] is False
    assert e["sh -l"]["added_ms_p95"] == 103 - 92 and e["sh -l"]["over_budget"] is None  # not in the budget
    assert e["bash -c true"]["added_ms_p95"] == 2
    assert e["tcsh -l"] == {"cmd": "tcsh -l", "interactive": True, "available": False}
    assert verdict == {"limit_ms": 250, "ok": True, "over": [], "unknown": []}
    assert bash["baseline"]["stderr_head"] == NO_TTY and bash["baseline"]["samples"] == 5


def test_budget_is_judged_on_the_interactive_commands_only():
    smoke = [entry("bash -l -i", [600, 610, 620], [250, 255, 260]),          # +370: over
             entry("tcsh -l", [400, 400, 400], [300, 300, 300]),              # +100: ok
             entry("sh -l", [5000, 5000, 5000], [10, 10, 10])]               # slow, but not interactive
    entries, verdict = deploy._sandbox_measure(smoke, 250, plain())
    e = by_cmd(entries)
    assert e["bash -l -i"]["over_budget"] is True and e["tcsh -l"]["over_budget"] is False
    assert verdict["ok"] is False and verdict["over"] == ["bash -l -i"]
    # exactly at the budget is over: G2 needs "under 250 ms"
    _entries, at = deploy._sandbox_measure([entry("bash -l -i", [500], [250])], 250, plain())
    assert at["ok"] is False
    _entries, below = deploy._sandbox_measure([entry("bash -l -i", [499], [250])], 250, plain())
    assert below["ok"] is True


def test_without_a_baseline_the_budget_is_not_judged():
    entries, verdict = deploy._sandbox_measure([entry("bash -l -i", [300], None)], 250, plain())
    assert entries[0]["added_ms_p95"] is None and entries[0]["over_budget"] is None
    assert verdict == {"limit_ms": 250, "ok": None, "over": [], "unknown": ["bash -l -i"]}
    assert "not judged" in deploy._sandbox_text(entries, verdict)


def test_sandbox_1_documents_are_read_too():
    """A run recorded before 1.7: one ``ms`` per command and no baseline (show-run of an old run)."""
    old = [{"cmd": "bash -l -i", "rc": 0, "ms": 275, "stdout_bytes": 283, "stderr_bytes": 254},
           {"cmd": "bash -c true", "rc": 0, "ms": 3, "stdout_bytes": 0, "stderr_bytes": 0}]
    entries, verdict = deploy._sandbox_measure(old, 250, plain())
    e = by_cmd(entries)
    assert e["bash -l -i"]["samples_ms"] == [275] and e["bash -l -i"]["p95_ms"] == 275
    assert e["bash -l -i"]["interactive"] is True and e["bash -c true"]["interactive"] is False
    assert verdict["ok"] is None


# --------------------------------------------------------------------------------------------------------------
# heads: 512 bytes, redacted
# --------------------------------------------------------------------------------------------------------------
def test_heads_are_capped_and_redacted():
    token = "Zq7" * 10  # 30 token characters
    head = "export TOKEN_X=%s\nfoo %s bar\nprincipal someone@FNAL.GOV on mu2e-mc1-worker-05.fnal.gov:/home/x\n" % (
        token, token)
    long_text = head + "x" * 2000
    smoke = [entry("bash -l -i", [1], [1], stderr_head=long_text, stdout_head="ok", base_err=head)]
    entries, _verdict = deploy._sandbox_measure(smoke, 250, deploy._head_redactor())
    got = entries[0]
    assert token not in got["stderr_head"] and token not in got["baseline"]["stderr_head"]
    assert "someone@FNAL.GOV" not in got["stderr_head"] and "<principal>" in got["stderr_head"]
    assert "mu2e-mc1-worker-05.fnal.gov:/home/x" in got["stderr_head"]  # host names and paths keep their parts
    assert len(got["stderr_head"].encode()) <= deploy.SANDBOX_HEAD_BYTES
    assert got["stdout_head"] == "ok"


def test_redactor_long_tokens_are_opt_in():
    text = "a" * 23 + " " + "b" * 24 + " c0ffee" + "0" * 40
    assert Redactor().text(text) == text  # the report keeps digests
    out = Redactor(long_tokens=24).text(text)
    assert out == "a" * 23 + " <redacted> <redacted>"


# --------------------------------------------------------------------------------------------------------------
# detail, failures, show-run
# --------------------------------------------------------------------------------------------------------------
def test_detail_puts_the_verdict_first_and_names_tcsh():
    smoke = [entry("bash -l -i", [600, 610, 620], [250, 255, 260]),
             {"cmd": "tcsh -l", "interactive": True, "available": False},
             entry("bash -c true", [3], [2])]
    entries, verdict = deploy._sandbox_measure(smoke, 250, plain())
    text = deploy._sandbox_text(entries, verdict)
    assert text.startswith("over the G2 login budget (250ms): bash -l -i;")
    assert "bash -l -i p95 620ms (+365ms)" in text and "tcsh -l: not installed" in text
    assert "bash -c true p95 3ms (+1ms)" in text


def test_failures_name_the_noisy_non_interactive_shell():
    smoke = [entry("bash -l -i", [300], [250], err=254),     # interactive: bytes are allowed
             entry("sh -l", [100], [90], out=12),
             entry("bash -c true", [3], [2], rc=1)]
    entries, _verdict = deploy._sandbox_measure(smoke, 250, plain())
    assert deploy._sandbox_failures(entries) == "sh -l printed 12+0 bytes (non-interactive); bash -c true exit 1"


def test_show_run_prints_the_measurement_and_the_interactive_stderr(tmp_path):
    smoke = [entry("bash -l -i", [300, 310], [250, 260], err=200, stderr_head=NO_TTY + "\x1b[1mmu2e banner\r\n",
                   base_err=NO_TTY),
             {"cmd": "tcsh -l", "interactive": True, "available": False},
             entry("sh -l", [100, 101], [90, 91])]
    entries, verdict = deploy._sandbox_measure(smoke, 250, plain())
    record = {"target": "mu2eshift@mu2e-mgr-01.fnal.gov", "outcome": "passed", "code": None,
              "sandbox": {"smoke": entries, "budget": verdict, "samples": 2}}
    buf = io.StringIO()
    with redirect_stdout(buf):
        deploy._print_sandbox(deploy.Output(False), [record])
    text = buf.getvalue()
    assert "G2 login budget 250 ms: ok; 2 sample(s) per command" in text
    assert "\n  tcsh -l: not installed\n" in text
    assert "bash -l -i stderr, installed (first 512 bytes, redacted):" in text
    assert "bash -l -i stderr, baseline (first 512 bytes, redacted):" in text
    assert "    | bash: no job control in this shell" in text
    assert "\\x1b[1mmu2e banner\\x0d" in text and "\x1b" not in text  # escape sequences cannot drive the terminal
    assert "sh -l stderr" not in text  # only the interactive commands' heads


def test_show_run_reads_a_run_recorded_before_1_7():
    record = {"target": "t", "outcome": "passed", "code": None,
              "sandbox": {"smoke": [{"cmd": "bash -l -i", "rc": 0, "ms": 275, "stdout_bytes": 283,
                                     "stderr_bytes": 254}], "real_home_unchanged": True}}
    buf = io.StringIO()
    with redirect_stdout(buf):
        deploy._print_sandbox(deploy.Output(False), [record])
    assert "not judged" in buf.getvalue() and "275" in buf.getvalue()


# --------------------------------------------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------------------------------------------
SETTINGS = {
    "sandbox_samples": ("SANDBOX_SAMPLES", "sandbox.samples", 5, "--sandbox-samples"),
    "sandbox_login_budget_ms": ("SANDBOX_LOGIN_BUDGET_MS", "sandbox.login_budget_ms", 250, "--sandbox-login-budget-ms"),
    "pacing_state": ("PACING_STATE", "limits.pacing_state", "~/.cache/mu2edaq-bootstrap/pacing-state.json",
                     "--pacing-state"),
}


@pytest.mark.parametrize("name", sorted(SETTINGS))
def test_settings_names_defaults_and_precedence(tmp_path, name):
    env_name, ypath, default, flag = SETTINGS[name]
    opt = FLEET_DEFAULTS[name]
    assert (opt.env or name.upper()) == env_name and opt.yaml == ypath
    assert not env_name.startswith(LOGIN_KNOBS)
    s = load_settings(None, FLEET_DEFAULTS, {})
    assert getattr(s, name) == default and s.sources[name] == "default"
    group, key = ypath.split(".")
    value = (lambda v: v) if name == "pacing_state" else int
    yaml_file = tmp_path / "fleet.yaml"
    yaml_file.write_text("%s:\n  %s: '7'\n" % (group, key) if name == "pacing_state" else "%s:\n  %s: 7\n" % (group,
                                                                                                         key))
    s = load_settings(None, FLEET_DEFAULTS, {}, (), [yaml_file])
    assert getattr(s, name) == value("7") and s.sources[name] == "yaml"
    s = load_settings(None, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_%s" % env_name: "9"}, (), [yaml_file])
    assert getattr(s, name) == value("9") and s.sources[name] == "env"
    sub = "sandbox" if name.startswith("sandbox") else "plan"
    ns = deploy.build_parser().parse_args([sub, flag, "11"])
    assert getattr(ns, name) == value("11")
    s = load_settings(ns, FLEET_DEFAULTS, {"MU2EDAQ_DOTFILES_%s" % env_name: "9"}, (), [yaml_file])
    assert getattr(s, name) == value("11") and s.sources[name] == "cli"


def test_report_has_the_pacing_state_option_and_shared_yaml_keys_are_known(tmp_path):
    from mu2edaq_bootstrap.report import cli as report_cli
    ns = report_cli.build_parser().parse_args(["--pacing-state", "none"])
    assert ns.pacing_state == "none"
    shared = tmp_path / "fleet.yaml"
    shared.write_text("sandbox: {samples: 3, login_budget_ms: 200}\nlimits: {pacing_state: none}\n")
    assert load_settings(None, FLEET_DEFAULTS, {}, (), [shared]).warnings == []


@pytest.mark.parametrize("argv", [["--sandbox-samples", "0"], ["--sandbox-samples", "21"],
                                  ["--sandbox-login-budget-ms", "0"]])
def test_sandbox_options_are_range_checked(argv, capsys):
    with pytest.raises(SystemExit):
        deploy.build_parser().parse_args(["sandbox"] + argv)


@pytest.mark.parametrize("values", [{"sandbox_samples": 0}, {"sandbox_samples": 21},
                                    {"sandbox_login_budget_ms": 0}])
def test_sandbox_settings_from_env_or_yaml_are_checked(values):
    settings = types.SimpleNamespace(**dict({"sandbox_samples": 5, "sandbox_login_budget_ms": 250}, **values))
    with pytest.raises(ValueError):
        deploy._check_sandbox_settings(settings)
    deploy._check_sandbox_settings(types.SimpleNamespace(sandbox_samples=20, sandbox_login_budget_ms=1))


def test_new_settings_are_documented():
    env = (REPO / ".env.example").read_text()
    fleet = (REPO / "config" / "fleet.yaml").read_text()
    page = (REPO / "man" / "man1" / "mu2edaq-dotfiles-deploy.1").read_text()
    for name, (env_name, ypath, _default, flag) in SETTINGS.items():
        assert "MU2EDAQ_DOTFILES_%s" % env_name in env, name
        assert ypath.split(".")[1] in fleet, name
        assert flag.replace("-", "\\-") in page, name
    report_page = (REPO / "man" / "man1" / "mu2edaq-dotfiles-report.1").read_text()
    assert "\\-\\-pacing\\-state" in report_page
