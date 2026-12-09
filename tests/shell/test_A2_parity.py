"""Stream A2: csh/tcsh parity (D4; DESIGN B.14 item 6; INTERFACES sections 4 and 5).

1. Against the contract: the normalised exported environment and the alias names of an
   interactive tcsh equal the table below, built from INTERFACES 4 and config/defaults.yaml.
2. Against bash (integration time): the same comparison between tcsh and bash running stream
   A1's runtime with the same stub helpers, minus the documented exceptions. It skips while
   runtime/sh.d, home/bashrc or init/bash.sh.in is absent (A1 works in parallel); it runs as
   soon as both streams are merged.

Normalisation: the environment is compared as the delta against the same invocation with a
home that has no rc files (system rc files differ between bash and tcsh); PATH and MANPATH are
checked as the 10-path/12-manpath transformation of each shell's own baseline; CETPKG_J as a
positive integer (equal between the shells on Linux, where both count the online CPUs); the
session and secrets variables come from the stubs.
"""

import re
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh, pytest.mark.pty]

#: INTERFACES 4: exported by the fragments (and by the helpers they call, here the stubs).
CONTRACT_ENV = ("PATH", "MANPATH", "PAGER", "CETPKG_J", "VAULT_ADDR", "BAO_ADDR", "SSH_SELECTOR_CONFIG")
HELPER_ENV = ("KRB5CCNAME", "MU2EDAQ_KRB_CC", "MU2EDAQ_KRB_TTY", "MU2EDAQ_SECRETS_LOADED", "A2_STUB_SECRET")
#: The documented exceptions (INTERFACES 4): ENV is sh/bash only (14-env); reset and envreset
#: are sh/bash only (55-functions).
BASH_ONLY_ENV = {"ENV"}
BASH_ONLY_NAMES = {"reset", "envreset"}


def _prepare(home):
    a2.write(home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml", "hosts: {}\n")
    a2.write(home / ".mu2edaq" / "secrets.env", "A2_UNUSED=1\n", mode=0o600)


def _normalise(kind, home, environ, benv):
    """The managed part of the environment: {name: value or a class marker}."""
    changed = a2.delta(environ, benv)
    out = {}
    for name, value in changed.items():
        if name == "PATH":
            out[name] = "ok" if value == a2.expected_path(str(home), benv["PATH"]) else value
        elif name == "MANPATH":
            out[name] = "ok" if value == a2.expected_manpath(str(home), benv.get("MANPATH")) else value
        elif name == "CETPKG_J":
            out[name] = "int" if re.match(r"^[1-9][0-9]*$", value) else value
        elif name in ("MU2EDAQ_KRB_TTY",):
            out[name] = "tty" if value.startswith("/dev/") else value
        else:
            out[name] = value
    return out


def _names(kind, aliases, balias):
    """Alias (and, for bash, function) names the runtime defines: the contract names that are
    present (a system rc file may define the same alias with the same value, as EL's
    colorls.csh does for ll), plus every name the baseline lacks; internal helpers excluded."""
    known = {n for names in a2.EXPECTED_ALIASES.values() for n in names} | BASH_ONLY_NAMES
    names = (set(aliases) & known) | (set(aliases) - set(balias))
    return {n for n in names if not n.startswith(("_", "df_"))}


def _expected_env(home, env):
    vault = a2.knob_defaults(str(home))["MU2EDAQ_DOTFILES_VAULT_ADDR"]
    cc = "FILE:%s/krb5cc_stub_mu2e_0123456789abcdef" % env["A2_STUB_DIR"]
    return {
        "PATH": "ok", "MANPATH": "ok", "PAGER": "less", "CETPKG_J": "int",
        "VAULT_ADDR": vault, "BAO_ADDR": vault,
        "SSH_SELECTOR_CONFIG": str(home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml"),
        "KRB5CCNAME": cc, "MU2EDAQ_KRB_CC": cc, "MU2EDAQ_KRB_TTY": "tty",
        "MU2EDAQ_SECRETS_LOADED": "1", "A2_STUB_SECRET": "from-stub",
    }


def _run(kind, home, env, login):
    base = a2.empty_home(Path(env["A2_STUB_DIR"]) / kind)
    if kind == "bash":
        # The managed .bashrc sources /etc/bashrc first (as the legacy one did); on EL that pulls
        # in /etc/profile.d (LANG, LS_COLORS, LESSOPEN, ...) even for non-login shells. The fair
        # baseline is a home whose .bashrc does only that, so system variables are not counted
        # as ours.
        (base / ".bashrc").write_text("[ -f /etc/bashrc ] && . /etc/bashrc\n")
    _, benv, balias = a2.capture_interactive(kind, base, env=env, login=login)
    _, environ, aliases = a2.capture_interactive(kind, home, env=env, login=login)
    return _normalise(kind, home, environ, benv), _names(kind, aliases, balias), environ


def test_contract_table_is_complete():
    assert set(_expected_env(Path("/h"), {"A2_STUB_DIR": "/t"})) == set(CONTRACT_ENV) | set(HELPER_ENV)
    text = (a2.REPO / "docs" / "INTERFACES.md").read_text()
    row14 = re.search(r"^\| `14-env` \|.*$", text, re.MULTILINE).group(0)
    row55 = re.search(r"^\| `55-functions` \|.*$", text, re.MULTILINE).group(0)
    assert "ENV=" in row14 and "(sh/bash)" in row14, "ENV is sh/bash only"
    assert "`reset` and `envreset` (sh/bash)" in row55


@pytest.mark.parametrize("login", [False, True], ids=["non-login", "login"])
def test_csh_matches_the_contract_table(login, tmp_path):
    home = a2.a2_home(tmp_path)
    _prepare(home)
    env = a2.stub_env(tmp_path)
    got_env, got_names, _ = _run("tcsh", home, env, login)
    assert got_env == _expected_env(home, env)
    assert got_names == {n for names in a2.EXPECTED_ALIASES.values() for n in names}


def _bash_runtime_present():
    missing = [p for p in (a2.RUNTIME / "sh.d", a2.REPO / "home" / "bashrc",
                           a2.RUNTIME / "init" / "bash.sh.in") if not p.exists()]
    return missing


@pytest.mark.parametrize("login", [False, True], ids=["non-login", "login"])
def test_csh_matches_bash(login, tmp_path):
    """Integration: tcsh and bash (stream A1's runtime) agree, minus BASH_ONLY_ENV and
    BASH_ONLY_NAMES. Runs once runtime/sh.d, home/bashrc and init/bash.sh.in exist."""
    missing = _bash_runtime_present()
    if missing:
        pytest.skip("stream A1's runtime is not in this tree: %s" % ", ".join(
            str(p.relative_to(a2.REPO)) for p in missing))
    home = a2.a2_home(tmp_path)
    _prepare(home)
    env = a2.stub_env(tmp_path)
    csh_env, csh_names, csh_raw = _run("tcsh", home, env, login)
    a2.install_stubs(home)  # the same stubs for bash
    open(env["A2_STUB_LOG"], "w").close()
    bash_env, bash_names, bash_raw = _run("bash", home, env, login)

    want = {k: v for k, v in bash_env.items() if k not in BASH_ONLY_ENV}
    got = dict(csh_env)
    if not os.path.exists("/sys/devices/system/cpu/online"):
        # INTERFACES 4: sh/bash derive CETPKG_J from /sys with builtins only; without /sys
        # (macOS) bash leaves it unset, while csh's interactive branch uses getconf.
        want.pop("CETPKG_J", None)
        got.pop("CETPKG_J", None)
    assert want == got
    assert bash_names - BASH_ONLY_NAMES == csh_names
    if os.path.exists("/sys/devices/system/cpu/online"):
        assert bash_raw["CETPKG_J"] == csh_raw["CETPKG_J"]
    calls = a2.stub_calls(env)
    assert [c["login"] for c in calls if c["name"] == "session"] == ["1" if login else "0"]
    assert [(c["shell"], c["login"]) for c in calls if c["name"] == "tail"] == [("bash", "1" if login else "0")]


def test_bash_side_parsing_and_normalisation():
    """The bash half of test_csh_matches_bash cannot run before stream A1 is merged; its parsing
    and normalisation are checked here on synthetic bash output."""
    text = ("alias ll='ls -l --color=auto'\nalias ccgrep='grep -R --include='\\''*.cc'\\'''\n"
            "alias sshx='ssh-selector'\ndeclare -f mu2e-identity\ndeclare -f _mu2edaq_guard_on\n"
            "declare -f df_path_dedup\ndeclare -fx exported_fn\ndeclare -f reset\n")
    names = a2.parse_aliases(text, "bash")
    assert set(names) == {"ll", "ccgrep", "sshx", "mu2e-identity", "_mu2edaq_guard_on", "df_path_dedup",
                          "exported_fn", "reset"}
    assert _names("bash", names, {"exported_fn": "()"}) - BASH_ONLY_NAMES == {"ll", "ccgrep", "sshx",
                                                                             "mu2e-identity"}
    home = Path("/h")
    benv = {"PATH": "/usr/bin:/bin", "TERM": "xterm", "HOME": "/elsewhere"}
    environ = {"PATH": "/h/.local/bin:/usr/bin:/bin:/h/bin:/h/.mu2edaq/current/bin", "TERM": "xterm",
               "HOME": "/h", "MANPATH": "/h/.local/share/man:/h/man:/h/.mu2edaq/current/man:", "CETPKG_J": "8",
               "MU2EDAQ_KRB_TTY": "/dev/pts/3", "ENV": "/h/.mu2edaq/current/init/shrc.sh"}
    got = _normalise("bash", home, environ, benv)
    assert got == {"PATH": "ok", "MANPATH": "ok", "CETPKG_J": "int", "MU2EDAQ_KRB_TTY": "tty",
                   "ENV": "/h/.mu2edaq/current/init/shrc.sh"}
    assert {k: v for k, v in got.items() if k not in BASH_ONLY_ENV} == \
        {"PATH": "ok", "MANPATH": "ok", "CETPKG_J": "int", "MU2EDAQ_KRB_TTY": "tty"}
    environ["PATH"] = "/usr/bin:/bin:/h/.local/bin"
    assert _normalise("bash", home, environ, benv)["PATH"] == "/usr/bin:/bin:/h/.local/bin", \
        "a wrong PATH is reported verbatim"
