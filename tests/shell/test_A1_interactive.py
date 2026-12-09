"""Stream A1: the interactive environment (INTERFACES sections 4, 5, 7; DESIGN B.2, B.5, B.7, B.8).

The A3/A5 helpers are the contract stubs of tests/fixtures/A1/libexec, so these tests check what
the runtime itself does: PATH order, MANPATH with its trailing colon, PAGER, ENV, CETPKG_J,
aliases, functions, prompts, 20-session (once, --login, eval only on success), 30-identity (eval
whatever the status, the helper's status returned), 40-tools (VAULT_ADDR/BAO_ADDR,
SSH_SELECTOR_CONFIG, as csh.d/40-tools.csh), 70-secrets conditions, 80-host, 85-account,
the SKIP and TRACE knobs, local files, INSTALLED.sh, the tail (once, last), and the fragment guards
in interactive shells (warnings for exit and set -e, cwd restored).

Modes: bash (~/.bashrc), bash -l (~/.bash_profile), sh -l (~/.profile), dash -i and bash --posix -i
(bash 4+) with ENV=init/shrc.sh. Where /bin/sh is bash (EL, macOS) "sh -l" gets the bash flavour:
bash invoked as sh reads ~/.profile and $ENV *before* it enters posix mode (measured on bash 3.2,
5.1 and 5.2), so the driver sees plain bash there; posix mode starts only after the startup files.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A1"))
import a1_helpers as a1  # noqa: E402
from helpers import layout  # noqa: E402
from helpers.layout import run_shell  # noqa: E402

pytestmark = pytest.mark.shell

SHRC = "{home}/.mu2edaq/current/init/shrc.sh"
#: id, kind, login, env, flavour
MODES = [
    ("bash", "bash", False, {}, "bash"),
    ("bash-login", "bash", True, {}, "bash"),
    ("sh-login", "sh", True, {}, "sh"),
    ("dash-env", "dash", False, {"ENV": SHRC}, "sh"),
    ("posix-env", "posix", False, {"ENV": SHRC}, "sh"),
]
MODE_IDS = [m[0] for m in MODES]
VARS = ["PATH", "MANPATH", "ENV", "PAGER", "PS1", "PROMPT_COMMAND", "CETPKG_J", "VAULT_ADDR",
        "BAO_ADDR", "SSH_SELECTOR_CONFIG", "A1_SESSION", "A1_SECRET", "MU2EDAQ_SECRETS_LOADED",
        "A1_LOCAL_ENV", "A1_LOCAL_INT", "MU2EDAQ_DF_VERSION", "MU2EDAQ_DF_ACCOUNT", "EDITOR"]
NAMES = (a1.LEGACY_ALIASES + a1.TOOL_ALIASES + a1.IDENTITY_NAMES +
         ("reset", "envreset", "ejc", "crv-poe", "crv-cmd", "crv-roc1", "crv-roc2", "_mu2edaq_id"))


def report(names=NAMES, variables=VARS):
    """sh code that prints A1:<var>=..., A1:type.<name>=function|alias|none and the alias text
    (unquoted, the same under bash and dash) as A1:alias.<name>=..."""
    parts = [a1.print_vars(variables)]
    for n in names:
        parts.append('case $(type %s 2>/dev/null) in *function*) echo "A1:type.%s=function";; '
                     '*alias*) echo "A1:type.%s=alias";; *) echo "A1:type.%s=none";; esac' % (n, n, n, n))
        # "alias NAME" prints  alias NAME='v' (bash), NAME='v' (dash 0.5.11, bash --posix) or
        # 'NAME=v' (dash 0.5.13, EL10): unquote the way each one needs.
        parts.append('if _a1v=$(alias %s 2>/dev/null); then _a1v=${_a1v#alias }; '
                     'case $_a1v in %s=*) _a1v=${_a1v#%s=}; eval "_a1v=$_a1v" ;; '
                     '*) eval "_a1v=$_a1v"; _a1v=${_a1v#%s=} ;; esac; '
                     'printf "A1:alias.%%s=%%s\\n" %s "$_a1v"; fi' % (n, n, n, n, n))
    return "; ".join(parts)


def _bin_sh_is_bash():
    return run_shell("sh", Path("/"), 'echo "${BASH_VERSION:+bash}"').out == "bash\n"


def _flavour(mode):
    if mode[0] == "sh-login":
        return "bash" if _bin_sh_is_bash() else "sh"
    return mode[4]


def _skip_mode(mode):
    if mode[1] == "posix" and a1.bash_version() < (4,):
        pytest.skip("bash 3.2 --posix -i reads ~/.bashrc, not $ENV (see test_A1_platform)")


def _run(mode, home, tmp_path, cmd, extra=None, name="run"):
    logdir = tmp_path / ("log-" + name)
    logdir.mkdir(exist_ok=True)
    env = a1.stub_env(logdir, {"HOSTNAME": "mu2e-a1test-01.fnal.gov", "PROMPT_COMMAND": "echo a1-pc"})
    for k, v in mode[3].items():
        env[k] = v.format(home=home)
    env.update(extra or {})
    r = run_shell(mode[1], home, cmd, interactive=True, login=mode[2], env=env)
    return r, a1.kv_lines(r.out), env


@pytest.fixture
def home(tmp_path):
    h = a1.install(tmp_path)
    a1.local(h, "env.sh", "A1_LOCAL_ENV=ran\n")
    a1.local(h, "interactive.sh", "A1_LOCAL_INT=ran\necho A1-LOCAL-INTERACTIVE\n")
    return h


@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
def test_environment(mode, home, tmp_path):
    _skip_mode(mode)
    r, got, env = _run(mode, home, tmp_path, report())
    assert r.rc == 0 and r.err == "", r
    flavour = _flavour(mode)
    h = str(home)
    # PATH: ~/.local/bin, the system path in order, ~/bin, current/bin.
    path = got["PATH"].split(":")
    assert path[0] == h + "/.local/bin"
    assert path[-2:] == [h + "/bin", h + "/.mu2edaq/current/bin"]
    system = [p for p in path[1:-2]]
    assert [p for p in system if p in layout.BASE_PATH.split(":")] == layout.BASE_PATH.split(":")
    assert len(path) == len(set(path)), "no duplicates"
    # MANPATH: our two directories, then the release's man pages (1.5), first; the trailing ":"
    # when it started empty (non-login).
    assert got["MANPATH"].startswith(h + "/.local/share/man:" + h + "/man:" + h + "/.mu2edaq/current/man")
    if not mode[2]:
        assert got["MANPATH"] == h + "/.local/share/man:" + h + "/man:" + h + "/.mu2edaq/current/man:"
    assert got["ENV"] == h + "/.mu2edaq/current/init/shrc.sh"
    assert got["PAGER"] == "less"
    assert got["PROMPT_COMMAND"] == "echo a1-pc", "PROMPT_COMMAND is never touched"
    if flavour == "bash":
        assert got["PS1"] == a1.LEGACY_PS1
    else:
        assert got["PS1"] == "[${USER:-${LOGNAME:-}}@mu2e-a1test-01: ${PWD##*/}]: "
    # Knob default VAULT_ADDR for both variables; the helpers' code was evaluated.
    assert got["VAULT_ADDR"] == got["BAO_ADDR"] == "https://mu2e-mgr-01.fnal.gov:8200"
    assert got["A1_SESSION"] == "login=%d" % int(mode[2])
    assert got["A1_SECRET"] == "<unset>", "no secrets.env and VAULT_SECRETS=off: not loaded"
    assert got["A1_LOCAL_ENV"] == got["A1_LOCAL_INT"] == "ran"
    assert got["MU2EDAQ_DF_ACCOUNT"] == "mu2etest" and got["MU2EDAQ_DF_VERSION"].startswith("v")
    # Aliases (legacy values) and functions.
    alias = {k[len("alias."):]: v for k, v in got.items() if k.startswith("alias.")}
    kinds = {k[len("type."):]: v for k, v in got.items() if k.startswith("type.")}
    assert alias["ll"] == "ls -l --color=auto" and alias["l"] == "ll"
    assert alias["rgrep"] == "grep -R"
    assert alias["ccgrep"] == "grep -R --include='*.cc'"
    assert alias["hgrep"] == "grep -R --include='*.h'"
    assert alias["srcgrep"] == "grep -R --include='*.cc' --include='*.h'"
    assert alias["less"] == "less -S"
    assert alias["daq-status"] == "daq-status.sh" and alias["start-daq"] == "start-daq.sh"
    assert alias["stop-daq"] == "stop-daq.sh"
    assert alias["restart_ots"] == "~/ots_ops/daq-operations/restart_ots.sh"
    assert alias["sshx"] == alias["nodes"] == "ssh-selector"
    if mode[1] == "dash" or (mode[1] == "sh" and not _bin_sh_is_bash()):  # dash, also as /bin/sh (Debian)
        assert alias["setup_online"] == 'echo "setup_online: bash only" >&2; false'
        assert alias["setup-online"] == 'echo "setup-online: bash only" >&2; false'
    else:
        assert alias["setup_online"] == alias["setup-online"] == 'source "$HOME/bin/setup-online.sh"'
    for f in ("reset", "envreset", "ejc", "_mu2edaq_id"):
        assert kinds[f] == "function", f
    for f in a1.IDENTITY_NAMES:
        assert kinds[f] == ("function" if flavour == "bash" else "alias"), f
    assert not any(kinds[c] != "none" for c in ("crv-poe", "crv-cmd")), "host.d only on mu2e-dcs-01"
    # Helpers: session once (--login in login shells), tail once and last, no tty here.
    calls = a1.stub_calls(env)
    assert calls == ["mu2edaq-session --sh%s tty=-" % (" --login" if mode[2] else ""),
                     "mu2edaq-tail --shell=%s --login=%d tty=-" % (flavour, int(mode[2]))], calls
    assert r.out.index("A1-LOCAL-INTERACTIVE") < r.out.index("TAIL-STUB"), "tail after local/interactive.sh"


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_cetpkg_j(mode, home, tmp_path):
    r, got, _ = _run(mode, home, tmp_path, a1.print_vars(["CETPKG_J"]), extra={"CETPKG_J": None})
    want = a1.proc_online_cpus()
    assert got["CETPKG_J"] == ("<unset>" if want is None else str(want)), r
    # exported, so builds started from this shell see it
    r, got, _ = _run(mode, home, tmp_path, "sh -c 'echo A1:CHILD=${CETPKG_J:-<unset>}'", name="child")
    assert got["CHILD"] == ("<unset>" if want is None else str(want))
    # an inherited value wins (as in csh); an empty one counts as unset
    r, got, _ = _run(mode, home, tmp_path, a1.print_vars(["CETPKG_J"]), extra={"CETPKG_J": "3"}, name="inh")
    assert got["CETPKG_J"] == "3", r
    r, got, _ = _run(mode, home, tmp_path, a1.print_vars(["CETPKG_J"]), extra={"CETPKG_J": ""}, name="empty")
    assert got["CETPKG_J"] == ("" if want is None else str(want)), r


def test_pager_and_inherited_values_win(home, tmp_path):
    r, got, _ = _run(MODES[0], home, tmp_path, a1.print_vars(["PAGER", "VAULT_ADDR", "BAO_ADDR"]),
                     extra={"PAGER": "most", "VAULT_ADDR": "https://elsewhere.example:8200"})
    assert got["PAGER"] == "most"
    assert got["VAULT_ADDR"] == "https://elsewhere.example:8200"
    assert got["BAO_ADDR"] == "https://mu2e-mgr-01.fnal.gov:8200", "BAO_ADDR comes from the knob"


@pytest.mark.parametrize("extra,dotenv,want_vault,want_bao", [
    ({}, None, "https://mu2e-mgr-01.fnal.gov:8200", "https://mu2e-mgr-01.fnal.gov:8200"),
    ({"BAO_ADDR": "https://b.example:8200"}, None, "https://mu2e-mgr-01.fnal.gov:8200", "https://b.example:8200"),
    ({"VAULT_ADDR": "https://v.example:8200"}, None, "https://v.example:8200", "https://mu2e-mgr-01.fnal.gov:8200"),
    ({"VAULT_ADDR": "https://v.example:8200", "BAO_ADDR": "https://b.example:8200"}, None,
     "https://v.example:8200", "https://b.example:8200"),
    ({"VAULT_ADDR": ""}, "MU2EDAQ_DOTFILES_VAULT_ADDR=https://knob.example:8200\n",
     "https://knob.example:8200", "https://knob.example:8200"),
], ids=["knob-default", "bao-only", "vault-only", "both-inherited", "knob-from-dotfiles-env"])
def test_vault_addresses(extra, dotenv, want_vault, want_bao, home, tmp_path):
    """Each variable from the knob only when it is unset or empty (csh.d/40-tools.csh: parity)."""
    if dotenv:
        a1.dotfiles_env(home, dotenv)
    cmd = "sh -c 'echo A1:VAULT_ADDR=$VAULT_ADDR; echo A1:BAO_ADDR=$BAO_ADDR'"  # exported?
    for mode in (MODES[0], MODES[3]):
        r, got, _ = _run(mode, home, tmp_path, cmd, extra=extra, name=mode[0])
        assert (got["VAULT_ADDR"], got["BAO_ADDR"]) == (want_vault, want_bao), (mode[0], r)


@pytest.mark.parametrize("present,expected", [
    ((), None),
    (("config/mu2e_daq.yaml",), "config/mu2e_daq.yaml"),
    ((".local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml", "config/mu2e_daq.yaml"),
     ".local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml"),
    ((".config/mu2edaq/cluster-tools/mu2e_daq.yaml", "config/mu2e_daq.yaml"),
     ".config/mu2edaq/cluster-tools/mu2e_daq.yaml"),
], ids=["none", "third", "second", "first"])
def test_ssh_selector_config(present, expected, home, tmp_path):
    """The first candidate that is a regular file, also over an inherited value; nothing changes
    when none exists (csh.d/40-tools.csh: parity). A directory is not a candidate."""
    (home / ".config" / "mu2edaq" / "cluster-tools" / "mu2e_daq.yaml").mkdir(parents=True)
    for rel in present:
        if rel.startswith(".config/"):
            (home / rel).rmdir()
        a1.write(home / rel, "groups: []\n")
    cmd = "sh -c 'echo A1:SSC=${SSH_SELECTOR_CONFIG-<unset>}'"
    for mode in (MODES[0], MODES[3]):
        r, got, _ = _run(mode, home, tmp_path, cmd, name=mode[0])
        assert got["SSC"] == ("<unset>" if expected is None else "%s/%s" % (home, expected)), mode[0]
        r, got, _ = _run(mode, home, tmp_path, cmd, extra={"SSH_SELECTOR_CONFIG": "/x/y.yaml"},
                         name=mode[0] + "-inh")
        assert got["SSC"] == ("/x/y.yaml" if expected is None else "%s/%s" % (home, expected)), mode[0]


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_identity_commands(mode, home, tmp_path):
    cmd = ('mu2e-identity alice --krb; echo "A1:ID1=$A1_IDENTITY rc=$?"; '
           'mu2e-krb --group; echo "A1:ID2=$A1_IDENTITY"; '
           'mu2e-vault-login; echo "A1:ID3=$A1_IDENTITY"; unset A1_IDENTITY; '
           'mu2e-whoami -v; echo "A1:ID4=${A1_IDENTITY-<unset>}"')
    r, got, env = _run(mode, home, tmp_path, cmd)
    assert r.err == "", r
    assert got["ID1"] == "identity alice --krb rc=0"
    assert got["ID2"] == "krb --group"
    assert got["ID3"] == "vault-login "
    assert "whoami-stub -v\n" in r.out and got["ID4"] == "<unset>", "whoami prints, never evals"
    assert [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-identity")] == [
        "mu2edaq-identity --sh identity alice --krb", "mu2edaq-identity --sh krb --group",
        "mu2edaq-identity --sh vault-login", "mu2edaq-identity --sh whoami -v"]
    # A failing helper: its code is still evaluated (it matches what the helper already did, as
    # in csh), and its status comes back.
    cmd = 'mu2e-identity bob; echo "A1:RC=$?"; echo "A1:ID=${A1_IDENTITY-<unset>}"'
    r, got, _ = _run(mode, home, tmp_path, cmd, extra={"A1_IDENTITY_RC": "3"}, name="fail")
    assert (got["RC"], got["ID"]) == ("3", "identity bob"), r
    # A helper that succeeds with no code changes nothing; code that fails gives eval's status.
    cmd = 'A1_IDENTITY=keep; mu2e-krb --list; echo "A1:RC=$?"; echo "A1:ID=$A1_IDENTITY"'
    r, got, _ = _run(mode, home, tmp_path, cmd, extra={"A1_IDENTITY_CODE": ""}, name="nocode")
    assert (got["RC"], got["ID"]) == ("0", "keep"), r
    cmd = 'mu2e-krb --back; echo "A1:RC=$?"'
    r, got, _ = _run(mode, home, tmp_path, cmd, extra={"A1_IDENTITY_CODE": "false"}, name="evalfail")
    assert got["RC"] == "1", r
    # Through ~/.mu2edaq/current: still there after current moved to a new release.
    cmd = ('mv ~/.mu2edaq/releases/test ~/.mu2edaq/releases/gone; mkdir -p ~/.mu2edaq/releases/next; '
           'cp -R ~/.mu2edaq/releases/gone/. ~/.mu2edaq/releases/next/; '
           'ln -sfn releases/next ~/.mu2edaq/current.new && mv -f ~/.mu2edaq/current.new ~/.mu2edaq/current; '
           'rm -rf ~/.mu2edaq/releases/gone; mu2e-identity carol; echo "A1:ID=$A1_IDENTITY"')
    r, got, _ = _run(mode, home, tmp_path, cmd, name="gc")
    assert got["ID"] == "identity carol", r


def test_identity_functions_are_real_bash_functions(home, tmp_path):
    """shifter-tools setup-online.sh asks "declare -F mu2e-identity"."""
    r, _got, _ = _run(MODES[0], home, tmp_path, "declare -F mu2e-identity mu2e-krb mu2e-vault-login mu2e-whoami")
    assert [l for l in r.out.splitlines() if l.startswith("mu2e-")] == [
        "mu2e-identity", "mu2e-krb", "mu2e-vault-login", "mu2e-whoami"]


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
@pytest.mark.parametrize("case", ["none", "file", "vault-on", "loaded", "helper-fails", "other-file"])
def test_secrets_conditions(mode, case, home, tmp_path):
    extra = {}
    if case == "file":
        a1.write(home / ".mu2edaq" / "secrets.env", "X=1\n", 0o600)
    elif case == "vault-on":
        extra["MU2EDAQ_DOTFILES_VAULT_SECRETS"] = "on"
    elif case == "loaded":
        a1.write(home / ".mu2edaq" / "secrets.env", "X=1\n", 0o600)
        extra["MU2EDAQ_SECRETS_LOADED"] = "1"
    elif case == "helper-fails":
        a1.write(home / ".mu2edaq" / "secrets.env", "X=1\n", 0o600)
        extra["A1_SECRETS_RC"] = "1"
    elif case == "other-file":
        a1.write(home / "elsewhere.env", "X=1\n", 0o600)
        a1.dotfiles_env(home, "MU2EDAQ_DOTFILES_SECRETS_FILE=~/elsewhere.env\n")
    r, got, env = _run(mode, home, tmp_path, a1.print_vars(["A1_SECRET", "MU2EDAQ_SECRETS_LOADED"]),
                       extra=extra)
    ran = [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-secrets")]
    want_run = case in ("file", "vault-on", "helper-fails", "other-file")
    assert ran == (["mu2edaq-secrets --sh"] if want_run else []), (case, ran)
    want = "from-stub" if case in ("file", "vault-on", "other-file") else "<unset>"
    assert got["A1_SECRET"] == want, (case, r)


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_session_runs_once_and_only_on_success(mode, home, tmp_path):
    cmd = ". ~/.bashrc; " if mode[4] == "bash" else ". ~/.mu2edaq/current/init/sh.sh; "
    cmd = cmd * 2 + a1.print_vars(["A1_SESSION"])
    r, got, env = _run(mode, home, tmp_path, cmd)
    assert [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-session")] == ["mu2edaq-session --sh tty=-"]
    assert [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-tail")] == [
        "mu2edaq-tail --shell=%s --login=0 tty=-" % mode[4]], "the tail runs once per process"
    r, got, _ = _run(mode, home, tmp_path, a1.print_vars(["A1_SESSION"]), extra={"A1_SESSION_RC": "1"}, name="f")
    assert got["A1_SESSION"] == "<unset>", "code of a failing session helper is not evaluated"
    for name in ("mu2edaq-session", "mu2edaq-tail", "mu2edaq-secrets"):
        os.unlink(str(a1.release(home) / "libexec" / name))
    r, got, env = _run(mode, home, tmp_path, a1.print_vars(["A1_SESSION"]) + "; alias ll",
                       extra={"MU2EDAQ_SECRETS_LOADED": None}, name="missing")
    assert r.err == "" and r.rc == 0 and got["A1_SESSION"] == "<unset>", "missing helpers: skipped silently"


def test_tail_needs_the_executable_bit(home, tmp_path):
    os.chmod(str(a1.release(home) / "libexec" / "mu2edaq-tail"), 0o644)
    r, _got, env = _run(MODES[0], home, tmp_path, "true")
    assert "TAIL-STUB" not in r.out and r.err == ""
    assert not [c for c in a1.stub_calls(env) if c.startswith("mu2edaq-tail")]


def test_tail_failure_does_not_matter(home, tmp_path):
    r, _got, _ = _run(MODES[0], home, tmp_path, "echo A1:AFTER=yes", extra={"A1_TAIL_RC": "9"})
    assert a1.kv_lines(r.out)["AFTER"] == "yes" and r.err == ""


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_host_and_group_fragments(mode, home, tmp_path):
    rel = a1.release(home)
    a1.write(rel / "host.d" / "group-crv.sh", "A1_GROUP_CRV=ran\n")
    a1.write(rel / "host.d" / "group-dcs.sh", "A1_GROUP_DCS=ran\n")
    show = report(names=("crv-poe", "crv-cmd", "crv-roc1", "crv-roc2"),
                  variables=("A1_GROUP_CRV", "A1_GROUP_DCS"))
    r, got, _ = _run(mode, home, tmp_path, show, extra={"HOSTNAME": "mu2e-dcs-01.fnal.gov"}, name="dcs1")
    assert r.err == "", r
    assert got["alias.crv-poe"] == "python3 ~/CRVFirmware/scripts/poe_ctl.py"
    assert got["alias.crv-cmd"] == "python3 ~/CRVFirmware/scripts/rocCmd.py"
    assert got["alias.crv-roc1"] == "telnet 192.168.157.91 5003"
    assert got["alias.crv-roc2"] == "telnet 192.168.157.92 5003"
    assert (got["A1_GROUP_DCS"], got["A1_GROUP_CRV"]) == ("ran", "<unset>")
    r, got, _ = _run(mode, home, tmp_path, show, extra={"HOSTNAME": "mu2e-crv-03"}, name="crv3")
    assert (got["A1_GROUP_DCS"], got["A1_GROUP_CRV"]) == ("<unset>", "ran")
    assert got["type.crv-poe"] == "none"
    r, got, _ = _run(mode, home, tmp_path, show,
                     extra={"HOSTNAME": "mu2e-dcs-01", "MU2EDAQ_DOTFILES_SKIP": "mu2e-dcs-01 group-dcs"}, name="skip")
    assert got["type.crv-poe"] == "none" and got["A1_GROUP_DCS"] == "<unset>", "SKIP names apply"


def test_host_file_bash_twin(home, tmp_path):
    rel = a1.release(home)
    a1.write(rel / "host.d" / "mu2e-a1test-01.sh", "A1_HOSTFILE=sh\n")
    a1.write(rel / "host.d" / "mu2e-a1test-01.bash", "A1_HOSTFILE=bash\n")
    r, got, _ = _run(MODES[0], home, tmp_path, a1.print_vars(["A1_HOSTFILE"]))
    assert got["A1_HOSTFILE"] == "bash"
    r, got, _ = _run(MODES[3], home, tmp_path, a1.print_vars(["A1_HOSTFILE"]), name="d")
    assert got["A1_HOSTFILE"] == "sh"


@pytest.mark.parametrize("user,want", [("mu2etest", "ran"), ("other", "<unset>"), ("../x", "<unset>")])
def test_account_fragment(user, want, home, tmp_path):
    a1.write(a1.release(home) / "account.d" / "mu2etest.sh", "A1_ACCOUNT=ran\n")
    a1.write(a1.release(home) / "x.sh", "A1_ACCOUNT=escaped\n")
    for mode in (MODES[0], MODES[3]):
        r, got, _ = _run(mode, home, tmp_path, a1.print_vars(["A1_ACCOUNT"]), extra={"USER": user},
                         name=mode[0])
        assert got["A1_ACCOUNT"] == want, (mode[0], user)


def test_skip_knob(home, tmp_path):
    show = report(names=("ll", "sshx"), variables=("PS1", "MANPATH", "PATH"))
    r, got, _ = _run(MODES[0], home, tmp_path, show,
                     extra={"MU2EDAQ_DOTFILES_SKIP": "50-aliases 60-prompt 12-manpath"})
    assert got["type.ll"] == "none" and got["type.sshx"] == "alias"
    assert got["PS1"] != a1.LEGACY_PS1 and got["MANPATH"] == "<unset>"
    a1.dotfiles_env(home, "MU2EDAQ_DOTFILES_SKIP=10-path 40-tools\n")
    r, got, _ = _run(MODES[3], home, tmp_path, show, name="dotenv")
    assert got["type.sshx"] == "none" and got["type.ll"] == "alias"
    assert not got["PATH"].startswith(str(home)), "10-path skipped through dotfiles.env"


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_trace_knob(mode, home, tmp_path):
    r, _got, _ = _run(mode, home, tmp_path, "true", extra={"MU2EDAQ_DOTFILES_TRACE": "1"})
    labels = [l.split()[-1] for l in r.err.splitlines() if l.startswith("mu2edaq-dotfiles: trace")]
    frag = [l for l in labels if l[:2].isdigit() or l.startswith("local/")]
    want = ["10-path.sh", "12-manpath.sh", "14-env.sh", "local/env.sh", "20-session.sh",
            "30-identity.%s" % ("bash" if mode[4] == "bash" else "sh"), "40-tools.sh", "50-aliases.sh",
            "55-functions.sh", "60-prompt.%s" % ("bash" if mode[4] == "bash" else "sh"), "70-secrets.sh",
            "80-host.sh", "85-account.sh", "local/interactive.sh"]
    assert frag == want, r.err
    assert "env" in labels[0] or labels[0] == "env", "df_cfg_load env comes first"
    r = run_shell(mode[1], home, ". ~/.bashrc" if mode[4] == "bash" else ". ~/.profile",
                  env={"MU2EDAQ_DOTFILES_TRACE": "1"})
    assert r.err == "", "no trace in non-interactive shells"


@pytest.mark.parametrize("mode", [MODES[0], MODES[3]], ids=["bash", "dash"])
def test_fragment_guards_interactive(mode, home, tmp_path):
    """B.11: exit/logout in a fragment -> ignored + warning; a leaked set -e -> reverted + warning;
    the working directory comes back; the next fragment still runs."""
    a1.fragment(home, "25-a1exit.sh", "exit 4\nA1_AFTER_EXIT=yes\n")
    a1.fragment(home, "26-a1logout.sh", "logout\n")
    a1.fragment(home, "27-a1sete.sh", "set -e\n")
    a1.fragment(home, "28-a1cd.sh", "cd /\n")
    cmd = 'false; echo "A1:ALIVE=yes"; echo "A1:CWD=$PWD"; echo "A1:OPTS=$-"; ' + a1.print_vars(["A1_AFTER_EXIT"])
    r, got, _ = _run(mode, home, tmp_path, cmd)
    err = r.err.splitlines()
    assert 'mu2edaq-dotfiles: 25-a1exit.sh: "exit" ignored: login files must not end the shell' in err
    assert 'mu2edaq-dotfiles: 26-a1logout.sh: "logout" ignored: login files must not end the shell' in err
    assert 'mu2edaq-dotfiles: 27-a1sete.sh: turned on "set -e"; turned off again' in err
    assert len(err) == 3, r.err
    assert got["ALIVE"] == "yes" and got["CWD"] == str(home) and "e" not in got["OPTS"]
    assert got["A1_AFTER_EXIT"] == "yes", "the fragment goes on after the ignored exit"
    assert "TAIL-STUB" in r.out, "later fragments and the tail still ran"
    # after the login, exit is the real exit again
    r, _got, _ = _run(mode, home, tmp_path, "exit 5; echo not-reached", name="exit")
    assert r.rc == 5 and "not-reached" not in r.out


def test_syntax_error_interactive_is_shown_and_next_runs(home, tmp_path):
    a1.fragment(home, "25-a1broken.sh", "if then fi (\n")
    r, got, _ = _run(MODES[0], home, tmp_path, "alias ll; echo A1:OK=1")
    assert "25-a1broken.sh" in r.err and "syntax error" in r.err, "B.11: the error is shown"
    assert got["OK"] == "1" and "ls -l --color=auto" in r.out, "the next fragments ran"


@pytest.mark.pty
@pytest.mark.parametrize("kind", ["bash", "dash"])
def test_ejc(kind, home, tmp_path):
    """ejc on a terminal, as people run it ("set -o vi" in "bash -i -c" without a terminal makes
    bash 3.2 hang at exit, so this runs on a pty)."""
    # The leading echo ends the line the prompt is on, so every marker starts a line.
    show = ('echo; alias less >/dev/null 2>&1 && echo A1:LESS_BEFORE=yes; ejc; echo "A1:RC=$?"; '
            + a1.print_vars(["EDITOR", "VISUAL", "GIT_PAGER", "ISEJC", "A1_IDENTITY"])
            + '; alias less >/dev/null 2>&1 || echo A1:LESS_AFTER=gone; '
            'case $(alias vim) in *"vim -u ~mu2etrk/.ejc/vimrc"*) echo A1:VIM=ok;; esac; '
            'set -o | grep -E "^vi[[:space:]]+on" >/dev/null && echo A1:VI=on; echo A1:DONE=$((40+2))\n')
    env = a1.stub_env(tmp_path)
    if kind == "dash":
        env["ENV"] = SHRC.format(home=home)
    t = layout.run_pty(kind, home, [(r"TAIL-STUB", show), (r"A1:DONE=42", "exit\n")], env=env, timeout=20)
    got = a1.kv_lines(str(t))
    assert got["LESS_BEFORE"] == "yes" and got["LESS_AFTER"] == "gone", str(t)
    assert (got["RC"], got["EDITOR"], got["VISUAL"], got["GIT_PAGER"], got["ISEJC"]) == (
        "0", "vim", "vim", "less -RS", "TRUE"), str(t)
    assert got["A1_IDENTITY"] == "identity edcallaghan", "mu2e-identity edcallaghan"
    assert got["VIM"] == "ok" and got["VI"] == "on"


def test_reset_and_envreset(home, tmp_path):
    fake = tmp_path / "fakebin"
    a1.write(fake / "reset", "#!/bin/sh\necho external-reset \"$@\"\n", 0o755)
    a1.write(fake / "fakeshell", "#!/bin/sh\necho \"argv=$*\"\nenv | sort\n", 0o755)
    path = "%s:%s" % (fake, layout.BASE_PATH)
    r, _got, _ = _run(MODES[0], home, tmp_path, "reset -q", extra={"PATH": path})
    assert r.out.endswith("external-reset -q\n\x1b[3J"), repr(r.out)
    # SHELL is set in the command: EL's /etc/bashrc sets SHELL=/bin/bash in non-login shells
    r, _got, _ = _run(MODES[0], home, tmp_path, "SHELL=%s; envreset; echo not-reached" % a1.sq(fake / "fakeshell"),
                      extra={"DISPLAY": ":7", "TERM": "xterm"}, name="e")
    lines = r.out.split("argv=")[1].splitlines()
    assert lines[0] == "--login"
    env = dict(l.split("=", 1) for l in lines[1:] if "=" in l)
    for k in ("PWD", "SHLVL", "_", "OLDPWD"):
        env.pop(k, None)
    assert env == {"HOME": str(home), "SHELL": str(fake / "fakeshell"), "TERM": "xterm", "DISPLAY": ":7"}


def test_local_files(home, tmp_path):
    a1.local(home, "env.sh", "PAGER=most\nA1_LOCAL_ENV=ran\n")
    a1.local(home, "functions.d/a1f.sh", "a1f() { echo a1f-called; }\n")
    a1.local(home, "functions.d/a1g.sh", "a1g() { echo a1g-sh; }\n")
    a1.local(home, "functions.d/a1g.bash", "a1g() { echo a1g-bash; }\n")
    a1.local(home, "interactive.bash", "A1_LOCAL_INT=bash-twin\n")
    cmd = "a1f; a1g; " + a1.print_vars(["PAGER", "A1_LOCAL_INT"])
    r, got, _ = _run(MODES[0], home, tmp_path, cmd)
    assert "a1f-called\n" in r.out and "a1g-bash\n" in r.out
    assert got["PAGER"] == "most", "local/env.sh runs after 14-env"
    assert got["A1_LOCAL_INT"] == "bash-twin"
    r, got, _ = _run(MODES[3], home, tmp_path, cmd, name="dash")
    assert "a1g-sh\n" in r.out and got["A1_LOCAL_INT"] == "ran"


def test_dash_setup_online_is_bash_only(home, tmp_path):
    r, _got, _ = _run(MODES[3], home, tmp_path, 'setup_online -z p; echo "A1:RC=$?"')
    assert r.err == "setup_online: bash only\n" and a1.kv_lines(r.out)["RC"] == "1"
