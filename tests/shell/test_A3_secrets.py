"""Stream A3: runtime/libexec/mu2edaq-secrets (INTERFACES 9.7, DESIGN B.8).

Precedence environment > Vault (VAULT_SECRETS=on and a token) > secrets.env, rows of
generated/secrets.tsv filtered by the accounts column, bao first and curl (token on stdin via
-K -) without bao, secrets.env parsed and never sourced, the 0600 warning, csh value dropping,
MU2EDAQ_SECRETS_LOADED, and the rule that no value is ever printed except as emitted code.
"""

import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

SECRETS_TSV = ("DCS_KEY\tdcskey\tvalue\tmu2edcs,mu2etrk\n"
               "GLOBAL_TOKEN\tglobal\ttoken\t-\n"
               "LITELLM_API_KEY\tlitellm\tapi_key\tmu2eshift\n"
               "bad name\tx\ty\t-\n"
               "OK_BUT_BAD_PATH\t../up\tfield\t-\n")
FILE_VALUES = {"LITELLM_API_KEY": "sk-file-litellm", "OPENAI_API_KEY": "sk-file-openai",
               "DB_PASSWORD": "p#w d=1", "GLOBAL_TOKEN": "glob-file"}
SECRETS_ENV = ("# moved here from the legacy .profile\n"
               "LITELLM_API_KEY=sk-file-litellm\n"
               'export OPENAI_API_KEY="sk-file-openai"\n'
               "DB_PASSWORD='p#w d=1'\n"
               "GLOBAL_TOKEN=glob-file\n")
VAULT_VALUES = {("mu2eshift", "litellm", "api_key"): "sk-vault-litellm",
                ("mu2eshift", "global", "token"): "glob-vault",
                ("mu2edcs", "dcskey", "value"): "dcs-vault",
                ("mu2edcs", "global", "token"): "glob-vault-dcs"}
ALL_SECRET_VALUES = list(FILE_VALUES.values()) + list(VAULT_VALUES.values())


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    return h.make_rt(tmp_path_factory.mktemp("a3rt"), secrets=SECRETS_TSV)


@pytest.fixture
def home(tmp_path):
    home = h.make_home(tmp_path)
    f = home / ".mu2edaq" / "secrets.env"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(SECRETS_ENV)
    os.chmod(str(f), 0o600)
    return home


def _kv(tmp_path):
    kv = tmp_path / "kv"
    for (acct, name, field), value in VAULT_VALUES.items():
        d = kv / "mu2edaq" / "secrets" / acct / name
        d.mkdir(parents=True, exist_ok=True)
        (d / field).write_text(value + "\n")
    return kv


def _env(tmp_path, home, shim_env, **extra):
    return h.base_env(tmp_path, home, shim_env["SHIM_LOG"], extra)


def _vault_env(tmp_path, home, shim_env, **extra):
    base = {"MU2EDAQ_DOTFILES_VAULT_SECRETS": "on", "VAULT_TOKEN": h.TOKEN,
            "SHIM_BAO_KV_DIR": str(_kv(tmp_path)), "SHIM_RECORD_ENV": "BAO_TOKEN BAO_ADDR VAULT_ADDR"}
    base.update(extra)
    return _env(tmp_path, home, shim_env, **base)


def _no_secret_leaks(r_err, shim_log):
    for value in ALL_SECRET_VALUES + [h.TOKEN]:
        assert value not in r_err, value
    for c in h.calls(shim_log):
        for value in ALL_SECRET_VALUES + [h.TOKEN]:
            assert value not in " ".join(c["argv"]), (value, c)


def _mode(consumer):
    return "--csh" if consumer == "tcsh" else "--sh"


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_secrets_env_only(consumer, rt, home, tmp_path, shim_env):
    r = h.run_helper(consumer, rt, h.SECRETS, [_mode(consumer)], _env(tmp_path, home, shim_env), tmp_path / "w")
    assert r.rc == 0 and r.err == "", r.err
    assert h.code_lines_are_eval_only(r.code, _mode(consumer)[2:])
    for k, v in FILE_VALUES.items():
        assert r.env.get(k) == v, k
    assert r.env["MU2EDAQ_SECRETS_LOADED"] == "1"
    assert h.calls(shim_env["SHIM_LOG"], ("bao", "curl")) == []
    _no_secret_leaks(r.err, shim_env["SHIM_LOG"])


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_environment_wins(consumer, rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env, LITELLM_API_KEY="sk-from-env", OPENAI_API_KEY="")
    r = h.run_helper(consumer, rt, h.SECRETS, [_mode(consumer)], env, tmp_path / "w")
    assert r.env["LITELLM_API_KEY"] == "sk-from-env"
    assert "LITELLM_API_KEY" not in r.code
    assert r.env["OPENAI_API_KEY"] == "sk-file-openai", "an empty environment value counts as unset"
    # no Vault read for a variable the environment already provides
    assert [c["argv"][-1] for c in h.calls(shim_env["SHIM_LOG"], "bao")] == ["secrets/mu2eshift/global"]


@pytest.mark.parametrize("consumer", h.CONSUMERS)
def test_vault_wins_over_the_file(consumer, rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env)
    r = h.run_helper(consumer, rt, h.SECRETS, [_mode(consumer)], env, tmp_path / "w")
    assert r.rc == 0 and r.err == "", r.err
    assert r.env["LITELLM_API_KEY"] == "sk-vault-litellm"
    assert r.env["GLOBAL_TOKEN"] == "glob-vault"
    assert "DCS_KEY" not in r.env, "row for other accounts"
    assert r.env["OPENAI_API_KEY"] == "sk-file-openai" and r.env["DB_PASSWORD"] == "p#w d=1"
    bao = h.calls(shim_env["SHIM_LOG"], "bao")
    assert [c["argv"] for c in bao] == [
        ["kv", "get", "-mount=mu2edaq", "-field=token", "secrets/mu2eshift/global"],
        ["kv", "get", "-mount=mu2edaq", "-field=api_key", "secrets/mu2eshift/litellm"]]
    for c in bao:
        assert c["env"]["BAO_TOKEN"] == h.TOKEN and c["env"]["BAO_ADDR"] == h.VAULT_ADDR
    _no_secret_leaks(r.err, shim_env["SHIM_LOG"])


def test_accounts_column_selects_the_rows(rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env, SHIM_ID_USER="mu2edcs", USER="mu2edcs", LOGNAME="mu2edcs")
    r = h.run_helper("dash", rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.env["DCS_KEY"] == "dcs-vault" and r.env["GLOBAL_TOKEN"] == "glob-vault-dcs"
    assert r.env["LITELLM_API_KEY"] == "sk-file-litellm"
    assert [c["argv"][-1] for c in h.calls(shim_env["SHIM_LOG"], "bao")] == [
        "secrets/mu2edcs/dcskey", "secrets/mu2edcs/global"]


@pytest.mark.parametrize("extra", [{"MU2EDAQ_DOTFILES_VAULT_SECRETS": "off"},
                                   {"VAULT_TOKEN": None},
                                   {"VAULT_TOKEN": ""}])
def test_no_vault_without_the_knob_and_a_token(extra, rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env)
    for k, v in extra.items():
        if v is None:
            env.pop(k)
        else:
            env[k] = v
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.env["LITELLM_API_KEY"] == "sk-file-litellm"
    assert h.calls(shim_env["SHIM_LOG"], ("bao", "curl")) == []


def test_bao_token_alone_is_enough(rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env, VAULT_TOKEN=None, BAO_TOKEN=h.TOKEN)
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.env["LITELLM_API_KEY"] == "sk-vault-litellm"


def test_vault_errors_fall_back_to_the_file(rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env)
    os.unlink(str(tmp_path / "kv" / "mu2edaq" / "secrets" / "mu2eshift" / "global" / "token"))
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.env["GLOBAL_TOKEN"] == "glob-file"
    assert r.env["LITELLM_API_KEY"] == "sk-vault-litellm"
    assert h.notes(r.err, "mu2edaq-secrets") == [
        "mu2edaq-secrets: GLOBAL_TOKEN not read from Vault (bao exit 1)"]


@pytest.mark.slow
def test_a_hanging_vault_is_asked_once(rt, home, tmp_path, shim_env):
    env = _vault_env(tmp_path, home, shim_env, MU2EDAQ_DOTFILES_VAULT_TIMEOUT="1", SHIM_BAO_SLEEP="4")
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.secs < (1 if h.has_timeout1() else 4) + 4, r.secs
    assert len(h.calls(shim_env["SHIM_LOG"], "bao")) == 1
    assert r.env["GLOBAL_TOKEN"] == "glob-file" and r.env["LITELLM_API_KEY"] == "sk-file-litellm"
    assert h.notes(r.err, "mu2edaq-secrets") == [
        "mu2edaq-secrets: GLOBAL_TOKEN not read from Vault (no answer from Vault within 1 s)"]


def _path_without_bao(tmp_path):
    """A PATH whose fakes are wrappers of tests/fakes/bin, minus bao."""
    d = tmp_path / "nobao"
    d.mkdir()
    for shim in h.FAKES_BIN.iterdir():
        if shim.name == "bao":
            continue
        w = d / shim.name
        w.write_text('#!/bin/sh\nexec %s "$@"\n' % h.sq(shim))
        os.chmod(str(w), 0o755)
    return "%s:%s:%s" % (h.FIXTURE_BIN, d, h.BASE_PATH)


def _kv_answer(path, fields):
    data = ",".join('"%s":"%s"' % (k, v) for k, v in fields.items())
    path.write_text('{"request_id":"r","lease_id":"","renewable":false,"lease_duration":0,'
                    '"data":{"data":{%s},"metadata":{"created_time":"2026-12-08T00:00:00Z","version":3}},'
                    '"wrap_info":null,"warnings":null,"auth":null}\n' % data)
    return path


@pytest.mark.parametrize("consumer", ["bash", "dash"])
def test_curl_without_bao_token_on_stdin(consumer, rt, home, tmp_path, shim_env):
    lit = _kv_answer(tmp_path / "lit.json", {"api_key": 'sk-\\"quoted\\"\\\\back\\/slash'})
    glob = _kv_answer(tmp_path / "glob.json", {"other": "x", "token": "line1\\nline2"})
    urlmap = tmp_path / "urlmap"
    urlmap.write_text("%s/v1/mu2edaq/data/secrets/mu2eshift/litellm\t%s\t0\n"
                      "%s/v1/mu2edaq/data/secrets/mu2eshift/global\t%s\t0\n" % (h.VAULT_ADDR, lit, h.VAULT_ADDR, glob))
    stdin_copy = tmp_path / "curl-stdin"
    env = _vault_env(tmp_path, home, shim_env, PATH=_path_without_bao(tmp_path), SHIM_CURL_URL_MAP=str(urlmap),
                     SHIM_CURL_STDIN_FILE=str(stdin_copy))
    r = h.run_helper(consumer, rt, h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.env["LITELLM_API_KEY"] == 'sk-"quoted"\\back/slash'
    assert r.env["GLOBAL_TOKEN"] == "glob-file", "an escape the helper does not decode falls back to the file"
    assert h.notes(r.err, "mu2edaq-secrets") == [
        "mu2edaq-secrets: GLOBAL_TOKEN not read from Vault (field token uses a JSON escape this helper does "
        "not decode (use bao))"]
    curls = h.calls(shim_env["SHIM_LOG"], "curl")
    assert len(curls) == 2
    for c in curls:
        assert c["argv"][:1] == ["-q"] and "-K" in c["argv"] and c["argv"][c["argv"].index("-K") + 1] == "-"
        assert h.TOKEN not in " ".join(c["argv"])
    assert stdin_copy.read_text() == ('header = "X-Vault-Token: %s"\n' % h.TOKEN) * 2
    assert h.calls(shim_env["SHIM_LOG"], "bao") == []


@pytest.mark.parametrize("perm,warn", [(0o600, False), (0o400, False), (0o640, True), (0o644, True), (0o604, True)])
def test_mode_warning(perm, warn, rt, home, tmp_path, shim_env):
    f = home / ".mu2edaq" / "secrets.env"
    os.chmod(str(f), perm)
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], _env(tmp_path, home, shim_env), tmp_path / "w")
    assert r.env["LITELLM_API_KEY"] == "sk-file-litellm", "the file is read in any case"
    got = h.notes(r.err, "mu2edaq-secrets")
    if warn:
        assert len(got) == 1 and re.match(r"^mu2edaq-secrets: %s has permissions \S+; it should be 0600 "
                                          r"\(chmod 600 %s\)$" % (re.escape(str(f)), re.escape(str(f))), got[0]), got
    else:
        assert got == []


def test_csh_drops_values_it_cannot_carry(rt, home, tmp_path, shim_env):
    f = home / ".mu2edaq" / "secrets.env"
    f.write_text("PLAIN=ok-value\nDOLLAR=a$b\nBANG=a!b\nQUOTE=it's\nBACKTICK=`x`\nBSLASH=a\\b\nSPACE='a b'\n")
    os.chmod(str(f), 0o600)
    r = h.run_helper("tcsh", rt, h.SECRETS, ["--csh"], _env(tmp_path, home, shim_env), tmp_path / "w")
    assert r.rc == 0 and r.consumer_rc == 0
    assert r.env["PLAIN"] == "ok-value" and r.env["SPACE"] == "a b" and r.env["MU2EDAQ_SECRETS_LOADED"] == "1"
    dropped = ["DOLLAR", "BANG", "QUOTE", "BACKTICK", "BSLASH"]
    for k in dropped:
        assert k not in r.env, k
    assert sorted(h.notes(r.err, "mu2edaq-secrets")) == sorted(
        "mu2edaq-secrets: %s not set: its value contains a character csh cannot quote (' ! \\ ` $ or newline)" % k
        for k in dropped)
    for v in ("a$b", "a!b", "it's", "`x`", "a\\b"):
        assert v not in r.err
    # sh carries them all
    r = h.run_helper("dash", rt, h.SECRETS, ["--sh"], _env(tmp_path, home, shim_env), tmp_path / "w2")
    assert [r.env[k] for k in dropped] == ["a$b", "a!b", "it's", "`x`", "a\\b"]


def test_secrets_env_is_parsed_never_sourced(rt, home, tmp_path, shim_env):
    pwned = tmp_path / "pwned"
    f = home / ".mu2edaq" / "secrets.env"
    f.write_text("A=$(touch %s)\nB=`touch %s`\ntouch %s\nC=x; touch %s\n$(touch %s)=1\n_x_names=1\n"
                 % ((pwned,) * 5))
    os.chmod(str(f), 0o600)
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], _env(tmp_path, home, shim_env), tmp_path / "w")
    assert not pwned.exists()
    assert r.env["A"] == "$(touch %s)" % pwned and r.env["B"] == "`touch %s`" % pwned
    assert r.env["C"] == "x; touch %s" % pwned
    assert "_x_names" not in r.env
    assert h.notes(r.err, "mu2edaq-secrets") == ["mu2edaq-secrets: _x_names in the secrets file ignored (reserved name)"]
    assert [l for l in r.err.splitlines() if l.startswith("mu2edaq-dotenv")] == [
        "mu2edaq-dotenv: secrets.env:3 ignored (not [export ]KEY=VALUE)",
        "mu2edaq-dotenv: secrets.env:5 ignored (not [export ]KEY=VALUE)"]


def test_loaded_marker_without_any_source(rt, tmp_path, shim_env):
    home = h.make_home(tmp_path)
    r = h.run_helper("tcsh", rt, h.SECRETS, ["--csh"], _env(tmp_path, home, shim_env), tmp_path / "w")
    assert r.code == "setenv MU2EDAQ_SECRETS_LOADED '1';\n" and r.err == ""
    assert r.env["MU2EDAQ_SECRETS_LOADED"] == "1"


def test_file_option_and_knob(rt, home, tmp_path, shim_env):
    other = tmp_path / "other.env"
    other.write_text("FROM_OPTION=1\n")
    os.chmod(str(other), 0o600)
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh", "--file", str(other)], _env(tmp_path, home, shim_env),
                     tmp_path / "w")
    assert r.env.get("FROM_OPTION") == "1" and "LITELLM_API_KEY" not in r.env
    r = h.run_helper("bash", rt, h.SECRETS, ["--sh"], _env(tmp_path, home, shim_env,
                                                         MU2EDAQ_DOTFILES_SECRETS_FILE=str(other)), tmp_path / "w2")
    assert r.env.get("FROM_OPTION") == "1"


@pytest.mark.parametrize("args", [[], ["--sh", "--csh"], ["--sh", "--file"], ["--sh", "--bogus"], ["x"]])
def test_command_line(args, rt, home, tmp_path, shim_env):
    p = h.run_direct(rt, h.SECRETS, args, _env(tmp_path, home, shim_env))
    assert p.returncode == 2 and p.stdout == ""


def test_secrets_through_the_installed_current_symlink(installed_home, tmp_path, shim_env):
    f = installed_home / ".mu2edaq" / "secrets.env"
    f.write_text("LITELLM_API_KEY=sk-file-litellm\n")
    os.chmod(str(f), 0o600)
    env = h.base_env(tmp_path, installed_home, shim_env["SHIM_LOG"])
    r = h.run_helper("bash", installed_home / ".mu2edaq" / "current", h.SECRETS, ["--sh"], env, tmp_path / "w")
    assert r.rc == 0 and r.env["LITELLM_API_KEY"] == "sk-file-litellm"
