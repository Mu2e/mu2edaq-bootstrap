"""Stream A2: the csh fragments one by one (INTERFACES section 4; DESIGN B.5; B.14 item 9).

Each fragment is sourced by a ``tcsh -f`` script with _mu2edaq_rt pointing at an installed
release (with the stub helpers) and, where the fragment belongs to the INTERACTIVE phase, a
``prompt`` set as in an interactive shell.
- 10-path and 12-manpath are compared, case by case and over three runs, with the reference
  implementation in runtime/lib/core.sh (df_path_prepend, df_path_append, df_path_dedup), which
  is what sh.d/10-path and sh.d/12-manpath use (A0 hand-off 1.1).
- B.14 item 9: every fragment runs cleanly with every knob unset, set empty, and set, both
  standalone and through the stub on a pty.
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A2"))
import a2_helpers as a2  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.csh]

CSH_D = sorted((a2.RUNTIME / "csh.d").glob("*.csh"))


@pytest.fixture
def home(tmp_path):
    return a2.a2_home(tmp_path)


def source_frags(tmp_path, home, names, body="", env=None, interactive=True, pre=""):
    rt = a2.release(home)
    lines = ["set _mu2edaq_rt='%s'" % rt]
    if interactive:
        lines.append("set prompt='> '")
    if pre:
        lines.append(pre)
    for name in names:
        path = name if "/" in name else str(rt / "csh.d" / ("%s.csh" % name))
        lines.append("source %s" % path)
    lines.append(body)
    full = {"HOME": str(home), "USER": "mu2etest"}
    full.update(env or {})
    res = a2.tcsh_script(tmp_path, "\n".join(lines), env=full, cwd=home)
    return res.returncode, res.stdout.decode(), res.stderr.decode()


# ------------------------------------------------------------------------------------------------
# 10-path and 12-manpath against core.sh
# ------------------------------------------------------------------------------------------------

PATH_CASES = [
    # (initial PATH, PATH_PREPEND, PATH_APPEND)
    ("/usr/bin:/bin", "H/.local/bin", "H/bin"),
    ("/usr/bin:/bin:/usr/bin", "H/.local/bin", "H/bin"),
    ("/usr/bin:H/.local/bin:/bin", "H/.local/bin", "H/bin"),
    ("H/bin:/usr/bin", "H/.local/bin", "H/bin"),
    ("/usr/bin:H/.mu2edaq/current/bin:/bin", "H/.local/bin", "H/bin"),
    ("/usr/bin", "/opt/a:relative:/opt/b::/opt/a", "/opt/c:./x:/opt/c"),
    ("/usr/bin", "", ""),
    ("/usr/bin:/opt/b", "/opt/a:/opt/b", "/usr/bin"),
    ("/a b/bin:/usr/bin", "H/.local/bin", "H/bin"),
    ("/usr/bin:/x*y:/b[1]", "/opt/*:/q?", "/r[2]"),
    # The =~ fast path (entries without * ? [ :) and the word-by-word path for the others:
    ("/usr/bin:/x*y", "/x*y", "/x*y"),
    ("/opt/a:/usr/bin", "/opt/*", "/opt/?"),
    ("/opt/ab:/usr/bin", "/opt/a", "/opt/abc"),
    ("/qa:/usr/bin:/r1", "/q?", "/r[1]"),
    ("/usr/bin:/usr/bin/x", "/usr/bin", "/usr/bin/x"),
    ("/u/b:/usr/bin:/u/b:/v:/bin:/u/b:/v", "/v", "/u/b"),
]


def _sh_path(home, path, pre, app):
    script = (". %s/runtime/lib/core.sh\nfor i in 1 2 3; do df_path_prepend PATH \"$PRE\"; "
              "df_path_append PATH \"$APP\" \"$HOME/.mu2edaq/current/bin\"; df_path_dedup PATH; done\n"
              "printf '%%s' \"$PATH\"" % a2.REPO)
    res = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True,
                         env={"PATH": path, "HOME": str(home), "PRE": pre, "APP": app})
    assert res.stderr == ""
    return res.stdout


@pytest.mark.parametrize("path,pre,app", PATH_CASES)
def test_10_path_matches_core_sh(path, pre, app, tmp_path, home):
    path, pre, app = (s.replace("H/", "%s/" % home) for s in (path, pre, app))
    expected = _sh_path(home, path, pre, app)
    pre_csh = "set MU2EDAQ_DOTFILES_PATH_PREPEND=$PRE:q\nset MU2EDAQ_DOTFILES_PATH_APPEND=$APP:q"
    rc, out, err = source_frags(tmp_path, home, ["10-path"] * 3, "printf '%s' \"$PATH\"",
                                env={"PATH": path, "PRE": pre, "APP": app}, interactive=False, pre=pre_csh)
    assert err == "" and out == expected


def test_10_path_assigns_only_on_change(tmp_path, home):
    """set path rehashes every directory, so an unchanged path is not assigned again."""
    rt = a2.release(home)
    path = "%s/.local/bin:/usr/bin:/bin:%s/bin:%s/.mu2edaq/current/bin" % (home, home, home)
    body = "set path=(/nonexistent-sentinel $path:q)\nset path=($path[2-]:q)\necho $path[1]"
    pre = ("set MU2EDAQ_DOTFILES_PATH_PREPEND=%s/.local/bin\nset MU2EDAQ_DOTFILES_PATH_APPEND=%s/bin\n"
           "alias set_path_spy 'echo'" % (home, home))
    rc, out, err = source_frags(tmp_path, home, ["10-path"], body, env={"PATH": path}, interactive=False, pre=pre)
    assert err == "" and out == "%s/.local/bin\n" % home
    text = (rt / "csh.d" / "10-path.csh").read_text()
    assert "if ($_mu2edaq_p_chg == 1) set path=($_mu2edaq_p_out:q)" in text


MANPATH_CASES = [None, "", ":", "/usr/share/man", ":/usr/share/man", "/usr/share/man:",
                 "H/man:/x", "/x:H/.local/share/man", "a b:/c", "/q*:/r[1]"]


@pytest.mark.parametrize("manpath", MANPATH_CASES)
@pytest.mark.parametrize("knob", ["H/.local/share/man:H/man", "/opt/m:rel::/opt/m", ""])
def test_12_manpath_matches_core_sh(manpath, knob, tmp_path, home):
    knob = knob.replace("H/", "%s/" % home)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "K": knob}
    if manpath is not None:
        env["MANPATH"] = manpath.replace("H/", "%s/" % home)
    # The sh fragment itself, three times, is the reference the csh twin must equal (contract 1.5:
    # ~/.mu2edaq/current/man after the knob's directories).
    script = (". %s/runtime/lib/core.sh\nMU2EDAQ_DOTFILES_MANPATH_PREPEND=$K\nfor i in 1 2 3; do "
              ". %s/runtime/sh.d/12-manpath.sh; done\n"
              "printf '%%s' \"$MANPATH\"" % (a2.REPO, a2.REPO))
    expected = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env).stdout
    rc, out, err = source_frags(tmp_path, home, ["12-manpath"] * 3, 'printf "%s" "$MANPATH"', env=env,
                                interactive=False, pre="set MU2EDAQ_DOTFILES_MANPATH_PREPEND=$K:q")
    assert err == "" and out == expected


def test_12_manpath_without_the_knob_leaves_manpath_alone(tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["12-manpath"], "echo $?MANPATH", interactive=False)
    assert (out, err) == ("0\n", "")


# ------------------------------------------------------------------------------------------------
# 14-env, 40-tools, 50-aliases, 55-functions, 60-prompt, 70-secrets, 80-host, 85-account
# ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pager,expected", [(None, "less"), ("", "less"), ("most", "most")])
def test_14_env_pager(pager, expected, tmp_path, home):
    env = {} if pager is None else {"PAGER": pager}
    rc, out, err = source_frags(tmp_path, home, ["14-env"], "printenv PAGER; echo $?CETPKG_J", env=env)
    assert (out, err) == ("%s\n0\n" % expected, ""), "no CETPKG_J without a terminal on stdin"


def test_14_env_leaves_editor_and_env_alone(tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["14-env"], "echo $?EDITOR $?ENV", env={})
    assert (out, err) == ("0 0\n", "")


@pytest.mark.parametrize("vault,bao,exp_vault,exp_bao", [
    (None, None, "K", "K"), ("", "", "K", "K"), ("https://mine:1", None, "https://mine:1", "K"),
    (None, "https://b:2", "K", "https://b:2")])
def test_40_tools_vault_addresses(vault, bao, exp_vault, exp_bao, tmp_path, home):
    env = {}
    if vault is not None:
        env["VAULT_ADDR"] = vault
    if bao is not None:
        env["BAO_ADDR"] = bao
    rc, out, err = source_frags(tmp_path, home, ["40-tools"], "printenv VAULT_ADDR; printenv BAO_ADDR",
                                env=env, pre="set MU2EDAQ_DOTFILES_VAULT_ADDR=https://knob.example:8200")
    k = "https://knob.example:8200"
    assert (out, err) == ("%s\n%s\n" % (exp_vault.replace("K", k), exp_bao.replace("K", k)), "")


@pytest.mark.parametrize("present,expected", [
    ([], None),
    (["config/mu2e_daq.yaml"], "config/mu2e_daq.yaml"),
    (["config/mu2e_daq.yaml", ".local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml"],
     ".local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml"),
    (["config/mu2e_daq.yaml", ".config/mu2edaq/cluster-tools/mu2e_daq.yaml"],
     ".config/mu2edaq/cluster-tools/mu2e_daq.yaml"),
])
def test_40_tools_ssh_selector_config(present, expected, tmp_path, home):
    for rel in present:
        a2.write(home / rel, "hosts: {}\n")
    rc, out, err = source_frags(tmp_path, home, ["40-tools"], "echo $?SSH_SELECTOR_CONFIG; printenv SSH_SELECTOR_CONFIG; alias sshx; alias nodes")
    lines = out.splitlines()
    assert err == ""
    if expected is None:
        assert lines == ["0", "ssh-selector", "ssh-selector"]
    else:
        assert lines == ["1", str(home / expected), "ssh-selector", "ssh-selector"]


def test_50_aliases_values_and_quoting(tmp_path, home):
    src = home / "src"
    for name in ("a.cc", "a.h", "a.py"):
        a2.write(src / name, "needle\n")
    body = ("alias ll; alias l; alias less; alias restart_ots; alias daq-status\n"
            "ccgrep -l needle src\nhgrep -l needle src\nsrcgrep -l needle src | sort")
    rc, out, err = source_frags(tmp_path, home, ["50-aliases"], body)
    assert err == ""
    assert out.splitlines() == ["ls -l --color=auto", "ll", "less -S", "~/ots_ops/daq-operations/restart_ots.sh",
                                "daq-status.sh", "src/a.cc", "src/a.h", "src/a.cc", "src/a.h"]


def test_50_setup_online_prints_bash_only_on_stderr(tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["50-aliases"], "setup_online; setup-online")
    assert out == ""
    assert err.count("bash only") == 2


def test_55_functions_sources_release_and_local_definitions(tmp_path, home):
    a2.write(home / ".mu2edaq" / "local" / "functions.d" / "mine.csh", "alias a2-mine true\n")
    a2.write(home / ".mu2edaq" / "local" / "functions.d" / "not-csh.sh", "a2_sh() { :; }\n")
    rc, out, err = source_frags(tmp_path, home, ["55-functions"], "alias ejc; alias a2-mine; echo $?nonomatch")
    assert (out, err) == ("source ~/.mu2edaq/current/lib/ejc.csh\ntrue\n0\n", "")


def test_55_functions_without_any_file(tmp_path, home):
    for p in (a2.release(home) / "functions.d").glob("*"):
        p.unlink()
    rc, out, err = source_frags(tmp_path, home, ["55-functions"], "echo ok $?nonomatch $?noglob")
    assert (out, err) == ("ok 0 0\n", "")


def test_55_functions_keeps_the_callers_glob_settings(tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["55-functions"], "echo $?nonomatch $?noglob; alias ejc",
                                pre="set nonomatch\nset noglob")
    assert out.splitlines()[0] == "1 1" and "lib/ejc.csh" in out and err == ""


@pytest.mark.parametrize("interactive", [True, False])
def test_60_prompt_only_where_a_prompt_exists(interactive, tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["60-prompt"], 'echo $?prompt', interactive=interactive)
    assert (out, err) == ("%d\n" % interactive, "")


@pytest.mark.parametrize("loaded,file_exists,vault,calls", [
    (False, False, "off", 0), (False, True, "off", 1), (False, False, "on", 1), (True, True, "on", 0),
])
def test_70_secrets_conditions(loaded, file_exists, vault, calls, tmp_path, home):
    secrets = home / ".mu2edaq" / "secrets.env"
    if file_exists:
        a2.write(secrets, "X=1\n", mode=0o600)
    env = a2.stub_env(tmp_path)
    if loaded:
        env["MU2EDAQ_SECRETS_LOADED"] = "1"
    pre = "set MU2EDAQ_DOTFILES_SECRETS_FILE=%s\nset MU2EDAQ_DOTFILES_VAULT_SECRETS=%s" % (secrets, vault)
    rc, out, err = source_frags(tmp_path, home, ["70-secrets"], "printenv MU2EDAQ_SECRETS_LOADED", env=env, pre=pre)
    assert err == ""
    assert len(a2.stub_calls(env, "secrets")) == calls
    assert out == "1\n" if (calls or loaded) else out == ""


@pytest.mark.parametrize("host,expect_crv", [("mu2e-dcs-01.fnal.gov", True), ("mu2e-dcs-01", True),
                                             ("mu2e-dcs-02.fnal.gov", False), ("mu2e-mgr-01.fnal.gov", False)])
def test_80_host_crv_aliases(host, expect_crv, tmp_path, home):
    a2.write(a2.release(home) / "host.d" / "group-dcs.csh", "alias a2-group-dcs true\n")
    rc, out, err = source_frags(tmp_path, home, ["80-host"], "alias; echo $?_mu2edaq_groups",
                                pre="setenv HOST %s" % host)
    assert err == ""
    aliases = a2.parse_aliases(out.rsplit("\n", 2)[0] + "\n")
    assert out.endswith("0\n"), "the group list is not left behind"
    if expect_crv:
        assert {k: v for k, v in aliases.items() if k.startswith("crv-")} == a2.CRV_ALIASES
    else:
        assert not [k for k in aliases if k.startswith("crv-")]
    assert ("a2-group-dcs" in aliases) == host.startswith("mu2e-dcs-"), "host.d/group-<g>.csh per host group"


def test_80_host_without_host(tmp_path, home):
    rc, out, err = source_frags(tmp_path, home, ["80-host"], "echo ok", pre="unsetenv HOST")
    assert (out, err) == ("ok\n", "")


@pytest.mark.parametrize("user,sourced", [("mu2etest", True), ("../mu2etest", False), ("other", False)])
def test_85_account(user, sourced, tmp_path, home):
    rt = a2.release(home)
    a2.write(rt / "account.d" / "mu2etest.csh", "alias a2-account true\n")
    rc, out, err = source_frags(tmp_path, home, ["85-account"], "alias a2-account", pre="set user=%s" % user)
    assert err == "" and (out == "true\n") == sourced


# ------------------------------------------------------------------------------------------------
# B.14 item 9: every knob unset, empty, set
# ------------------------------------------------------------------------------------------------

def knob_states(home):
    secrets = str(home / ".mu2edaq" / "secrets.env")
    values = {
        "PATH_PREPEND": "/opt/a/bin:/opt/b/bin", "PATH_APPEND": "/opt/c/bin", "MANPATH_PREPEND": "/opt/man",
        "SKIP": "99-none", "TRACE": "1", "BANNER": "never", "KRB": "off", "KRB_GROUP_KINIT": "never",
        "KRB_PURGE_SHARED": "never", "KRB_KEYTAB_DIR": "/opt/krb5", "KRB_FALLBACK_KEYTAB": "none",
        "KRB_PRINCIPAL": "svc/host@EXAMPLE.ORG", "KRB_REALM": "EXAMPLE.ORG", "KRB_TIMEOUT": "2",
        "KRB_COLLECTION_PERSON": "off", "KRB_COLLECTION_WINDOW": "30",
        "IDENTITY_AUTO": "off", "IDENTITY_BIND": "off", "VAULT_ADDR": "https://vault.example:8200",
        "VAULT_KV_MOUNT": "kv", "VAULT_AUTH_PATH": "auth/x/login", "VAULT_LOGIN": "on", "VAULT_SECRETS": "on",
        "VAULT_TIMEOUT": "1", "UPDATE_MODE": "off", "UPDATE_REMOTE": "https://example.org/x.git",
        "UPDATE_INTERVAL_H": "1", "UPDATE_RETRY_H": "1", "PROMPT_TIMEOUT": "1", "SNOOZE_H": "1",
        "INTEGRITY": "off", "SECRETS_FILE": secrets,
    }
    names = ["MU2EDAQ_DOTFILES_" + k for k in values]
    assert sorted(names) == sorted(a2.knob_defaults("/h")), "the table covers every knob"
    return {
        "unset": {},
        "empty": {n: "" for n in names},
        "set": {"MU2EDAQ_DOTFILES_" + k: v for k, v in values.items()},
    }


FRAGMENT_FILES = CSH_D + sorted((a2.RUNTIME / "functions.d").glob("*.csh")) + \
    sorted((a2.RUNTIME / "host.d").glob("*.csh")) + sorted((a2.RUNTIME / "account.d").glob("*.csh"))


@pytest.mark.parametrize("state", ["unset", "empty", "set"])
@pytest.mark.parametrize("frag", FRAGMENT_FILES, ids=lambda p: p.relative_to(a2.RUNTIME).as_posix())
def test_fragment_with_every_knob_state(frag, state, tmp_path, home):
    """B.14 item 9, standalone: no csh error, nothing on stdout, and the fragment ran to its end
    (the marker after it prints). Knobs given as environment variables, as a user would."""
    rt = a2.release(home)
    env = dict(a2.stub_env(tmp_path), **knob_states(home)[state])
    rc, out, err = source_frags(tmp_path, home, [str(rt / frag.relative_to(a2.RUNTIME))], "echo A2-END", env=env)
    assert (out, err) == ("A2-END\n", "")


@pytest.mark.pty
@pytest.mark.parametrize("state", ["unset", "empty", "set"])
def test_startup_with_every_knob_state(state, tmp_path, home):
    """B.14 item 9 through the stub on a pty: the whole interactive startup completes (the TAIL
    ran) and prints no csh error, for every knob unset, empty and set."""
    env = dict(a2.stub_env(tmp_path), **knob_states(home)[state])
    if state == "set":
        a2.write(home / ".mu2edaq" / "secrets.env", "X=1\n", mode=0o600)
    t = a2.run_interactive("tcsh", home, "echo PATH=$PATH", env=env, login=True)
    assert not re.search(r"Undefined variable|Unmatched|Bad : modifier|Event not found|Syntax|No match|"
                         r"not csh code|Missing", t), t
    assert len(a2.stub_calls(env, "tail")) == 1
    path = re.search(r"^PATH=(.*)$", t, re.MULTILINE).group(1).split(":")
    if state == "set":
        assert path[:2] == ["/opt/a/bin", "/opt/b/bin"] and path[-2:] == ["/opt/c/bin", "%s/.mu2edaq/current/bin" % home]
        # A login shell: csh.csh traces every fragment, login.csh the three ENV ones again.
        assert len(re.findall(r"mu2edaq-dotfiles: trace ", t)) == len(a2.FRAGMENTS) + 3
    else:
        assert path[0] == "%s/.local/bin" % home and path[-1] == "%s/.mu2edaq/current/bin" % home
