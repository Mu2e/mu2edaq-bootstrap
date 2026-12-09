"""Stream A0: the rendered runtime/generated files, sourced by real shells.

- env.sh/config.sh under bash, bash --posix, dash and sh; env.csh/config.csh under tcsh:
  sourcing prints nothing (not even on stderr), sets every knob to its rendered value, and
  each assignment applies only if the variable is unset or empty.
- hostgroups.sh/.csh map short host names to groups exactly like shell globs (compared with
  Python's fnmatch); hostclass.tsv gives the first matching class when read by sh.
Both the repo's runtime/generated (from config/) and the fixture golden output are tested.
Builtins only: the shells run with PATH pointing at an empty directory.
"""

import fnmatch
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

GEN_SETS = [(h.GENERATED, h.CONFIG), (h.GOLDEN, h.FIXTURE_CONFIG)]
GEN_IDS = ["repo", "fixture"]
KNOB_VARS = [h.KNOB_PREFIX + k for k in h.ALL_KNOBS]
needs_tcsh = pytest.mark.skipif(h.find_tcsh() is None, reason="tcsh not installed")


def _env(tmp_path, home, extra=None):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir(exist_ok=True)
    env = h.clean_env(home, extra)
    env["PATH"] = str(empty_bin)  # any external command would fail loudly
    return env


def _home(tmp_path):
    home = tmp_path / "home dir"  # a space in HOME must survive both dialects
    home.mkdir(exist_ok=True)
    return home


# ---------------------------------------------------------------------------------------------
# sh
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("gen,cfg", GEN_SETS, ids=GEN_IDS)
@pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_sh_knob_files_are_silent_and_complete(tmp_path, shell, gen, cfg):
    home = _home(tmp_path)
    env = _env(tmp_path, home)
    src = ". %s; . %s" % (h.sq(gen / "env.sh"), h.sq(gen / "config.sh"))
    res = h.run_sh(shell[1], "set -eu; " + src, env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    res = h.run_sh(shell[1], "set -eu; %s\n%s" % (src, h.print_vars_sh(KNOB_VARS)), env)
    assert res.returncode == 0 and res.stderr == ""
    assert h.parse_kv(res.stdout) == h.defaults_expected(cfg, str(home))


@pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_sh_knob_files_apply_only_if_unset_or_empty(tmp_path, shell):
    home = _home(tmp_path)
    env = _env(tmp_path, home, {
        "MU2EDAQ_DOTFILES_KRB": "from-env",       # non-empty in the environment: kept
        "MU2EDAQ_DOTFILES_BANNER": "",            # empty counts as unset: default applies
    })
    script = ("set -u; MU2EDAQ_DOTFILES_PATH_PREPEND=/preset/bin; MU2EDAQ_DOTFILES_SKIP=;"
              ". %s; . %s\n%s" % (h.sq(h.GOLDEN / "env.sh"), h.sq(h.GOLDEN / "config.sh"),
                                  h.print_vars_sh(KNOB_VARS)))
    res = h.run_sh(shell[1], script, env)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    assert got["MU2EDAQ_DOTFILES_KRB"] == "from-env"
    assert got["MU2EDAQ_DOTFILES_BANNER"] == "always"
    assert got["MU2EDAQ_DOTFILES_PATH_PREPEND"] == "/preset/bin"
    assert got["MU2EDAQ_DOTFILES_SKIP"] == "13-none"


@pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_sh_knob_files_without_home(tmp_path, shell):
    env = _env(tmp_path, "unused")
    del env["HOME"]
    res = h.run_sh(shell[1], "set -eu; . %s; printf '%%s\\n' \"$MU2EDAQ_DOTFILES_PATH_PREPEND\""
                   % h.sq(h.GENERATED / "env.sh"), env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "/.local/bin\n", "")


# ---------------------------------------------------------------------------------------------
# csh
# ---------------------------------------------------------------------------------------------
def _csh_print_vars(names):
    lines = []
    for n in names:
        lines += ["if ($?%s) then" % n,
                  "  printf '%%s=%%s\\n' %s \"$%s\"" % (n, n),
                  "else",
                  "  printf '%%s<unset>\\n' %s" % n,
                  "endif"]
    return "\n".join(lines)


def _tcsh_file(tmp_path, body, env):
    script = tmp_path / "t.csh"
    script.write_text(body + "\n")
    return h.run([h.find_tcsh(), "-f", str(script)], env)


@needs_tcsh
@pytest.mark.csh
@pytest.mark.parametrize("gen,cfg", GEN_SETS, ids=GEN_IDS)
def test_csh_knob_files_are_silent_and_complete(tmp_path, gen, cfg):
    home = _home(tmp_path)
    env = h.clean_env(home)
    src = "source %s\nsource %s" % (h.sq(gen / "env.csh"), h.sq(gen / "config.csh"))
    res = _tcsh_file(tmp_path, src, env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    res = _tcsh_file(tmp_path, src + "\n" + _csh_print_vars(KNOB_VARS + ["_mu2edaq_cfg_home"]), env)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    expected = h.defaults_expected(cfg, str(home))
    assert got == expected
    assert "_mu2edaq_cfg_home<unset>" in res.stdout, "helper variable must not leak"


@needs_tcsh
@pytest.mark.csh
def test_csh_knob_files_apply_only_if_unset_or_empty(tmp_path):
    home = _home(tmp_path)
    env = h.clean_env(home, {
        "MU2EDAQ_DOTFILES_KRB": "from-env",
        "MU2EDAQ_DOTFILES_BANNER": "",
        "MU2EDAQ_DOTFILES_UPDATE_MODE": "multi\nline",  # "$VAR" would break tcsh here
    })
    body = ("set MU2EDAQ_DOTFILES_PATH_PREPEND=/preset/bin\n"
            "source %s\nsource %s\n%s" % (h.sq(h.GOLDEN / "env.csh"), h.sq(h.GOLDEN / "config.csh"),
                                          _csh_print_vars(["MU2EDAQ_DOTFILES_KRB",
                                                           "MU2EDAQ_DOTFILES_BANNER",
                                                           "MU2EDAQ_DOTFILES_PATH_PREPEND",
                                                           "MU2EDAQ_DOTFILES_SKIP"])))
    res = _tcsh_file(tmp_path, body, env)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    assert got == {"MU2EDAQ_DOTFILES_KRB": "from-env", "MU2EDAQ_DOTFILES_BANNER": "always",
                   "MU2EDAQ_DOTFILES_PATH_PREPEND": "/preset/bin",
                   "MU2EDAQ_DOTFILES_SKIP": "13-none"}


@needs_tcsh
@pytest.mark.csh
def test_csh_knob_files_without_home(tmp_path):
    env = h.clean_env("unused")
    del env["HOME"]
    body = "source %s\nprintf '%%s\\n' \"$MU2EDAQ_DOTFILES_PATH_PREPEND\"" % h.sq(h.GENERATED / "env.csh")
    res = _tcsh_file(tmp_path, body, env)
    assert (res.returncode, res.stdout, res.stderr) == (0, "/.local/bin\n", "")


# ---------------------------------------------------------------------------------------------
# Host groups and classes
# ---------------------------------------------------------------------------------------------
REPO_HOSTS = ["mu2e-dcs-01", "mu2e-dcs-01.fnal.gov", "mu2e-mgr-01.fnal.gov", "mu2e-dl-03",
              "mu2edaq07", "mu2edaq-gateway.fnal.gov", "mu2egateway01.fnal.gov", "g2gateway02",
              "mu2e-mc1-worker-05.fnal.gov", "mu2e-mc1-cr-01", "mu2e-worker-02", "mu2e-trk-01",
              "mu2e-calo-04", "mu2e-crv-01", "mu2e-stm-01", "mu2e-cfo-01", "localhost", "mu2edaqx",
              "x-mu2e-dcs-01"]
FIXTURE_HOSTS = ["box-a1x", "box-a2", "box-mgr-01", "box-m9", "box-b", "box-z9.example.org",
                 "box-aqx", "box-q", "other"]
HOST_SETS = [(h.GENERATED, h.CONFIG, REPO_HOSTS), (h.GOLDEN, h.FIXTURE_CONFIG, FIXTURE_HOSTS)]


def _expected_groups(cfg, host):
    short = host.split(".")[0]
    groups = h.load_yaml(cfg / "hosts.yaml")["groups"]
    return " ".join(sorted(g for g, pats in groups.items()
                           if any(fnmatch.fnmatchcase(short, p) for p in pats)))


def _expected_class(cfg, host):
    doc = h.load_yaml(cfg / "host-classes.yaml")
    short = host.split(".")[0]
    for rule in doc["classes"]:
        if any(fnmatch.fnmatchcase(short, p) for p in rule["patterns"]):
            # a rule's own ssh_class wins (mu2egateway*: gateway, ssh class mc2; INTERFACES 13)
            return "%s %s" % (rule["class"], rule.get("ssh_class") or doc["ssh_class"][rule["class"]])
    return "%s %s" % (doc["default_class"], doc["ssh_class"][doc["default_class"]])


@pytest.mark.parametrize("gen,cfg,hosts", HOST_SETS, ids=GEN_IDS)
@pytest.mark.parametrize("shell", h.POSIX_SHELLS, ids=h.POSIX_IDS)
def test_hostgroups_sh(tmp_path, shell, gen, cfg, hosts):
    env = _env(tmp_path, _home(tmp_path))
    script = ("set -eu; . %s\nfor x in %s; do _mu2edaq_hostgroups \"$x\"; "
              "printf '%%s=%%s\\n' \"$x\" \"$_mu2edaq_groups\"; done\n"
              "_mu2edaq_hostgroups ''; printf 'empty=%%s\\n' \"$_mu2edaq_groups\"\n"
              "HOSTNAME=%s; _mu2edaq_hostgroups; printf 'default=%%s\\n' \"$_mu2edaq_groups\"\n"
              "if [ -n \"${_mu2edaq_hg_h+x}\" ]; then echo leak; fi"
              % (h.sq(gen / "hostgroups.sh"), " ".join(hosts), hosts[0]))
    res = h.run_sh(shell[1], script, env)
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    for host in hosts:
        assert got[host] == _expected_groups(cfg, host), host
    assert got["empty"] == ""
    assert got["default"] == _expected_groups(cfg, hosts[0])
    assert "leak" not in res.stdout


@needs_tcsh
@pytest.mark.csh
@pytest.mark.parametrize("gen,cfg,hosts", HOST_SETS, ids=GEN_IDS)
def test_hostgroups_csh(tmp_path, gen, cfg, hosts):
    env = h.clean_env(_home(tmp_path))
    (tmp_path / "work").mkdir()
    for host in hosts:  # files that a glob would match must not change the result
        (tmp_path / "work" / host.split(".")[0]).write_text("")
    body = ("foreach x (%s)\n  setenv HOST $x\n  source %s\n"
            "  printf '%%s=%%s\\n' $x \"$_mu2edaq_groups\"\nend\n"
            "unsetenv HOST\nsource %s\nprintf 'nohost=%%s\\n' \"$_mu2edaq_groups\"\n"
            "if ($?_mu2edaq_hg_h) echo leak"
            % (" ".join(hosts), h.sq(gen / "hostgroups.csh"), h.sq(gen / "hostgroups.csh")))
    script = tmp_path / "t.csh"
    script.write_text(body + "\n")
    res = h.run([h.find_tcsh(), "-f", str(script)], env, cwd=str(tmp_path / "work"))
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    for host in hosts:
        assert got[host] == _expected_groups(cfg, host), host
    assert got["nohost"] == ""
    assert "leak" not in res.stdout


@pytest.mark.parametrize("gen,cfg,hosts", HOST_SETS, ids=GEN_IDS)
def test_hostclass_tsv_first_match_read_by_sh(tmp_path, gen, cfg, hosts):
    """The consumer idiom from the README: IFS=TAB read -r, then an unquoted case pattern."""
    shell = h.POSIX_SHELLS[0][1]
    script = ("tab=$(printf '\\t')\nfor x in %s; do s=${x%%%%.*}\n"
              "  while IFS=$tab read -r pat cls ssh; do\n"
              "    case $s in $pat) printf '%%s=%%s %%s\\n' \"$x\" \"$cls\" \"$ssh\"; break ;; esac\n"
              "  done < %s\ndone" % (" ".join(hosts), h.sq(gen / "hostclass.tsv")))
    res = h.run_sh(shell, script, h.clean_env(tmp_path))
    assert res.returncode == 0 and res.stderr == ""
    got = h.parse_kv(res.stdout)
    for host in hosts:
        assert got[host] == _expected_class(cfg, host), host


@pytest.mark.parametrize("gen", [h.GENERATED, h.GOLDEN], ids=GEN_IDS)
def test_generated_sh_is_builtins_only(gen):
    for name in ("env.sh", "config.sh", "hostgroups.sh"):
        code = [l for l in (gen / name).read_text().splitlines() if not l.lstrip().startswith("#")]
        text = "\n".join(code)
        assert "$(" not in text and "`" not in text, name
