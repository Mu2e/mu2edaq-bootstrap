"""Stream A0: tools/render-config.py (config/*.yaml -> runtime/generated/).

Golden output, --check, determinism, option precedence and input validation. Hermetic: the
renderer runs on copies of tests/fixtures/A0/config in pytest's tmp_path. Since contract 1.1
(stream A6) the fixture tree also holds ssh/config.d and share/legacy-fingerprints.json, which the
renderer finds next to the config directory; the A6 outputs are tested further in
tests/unit/test_A6_render_config.py.

Regenerate the golden files after an intended change with
    A0_UPDATE_GOLDEN=1 python3 -m pytest tests/unit/test_A0_render_config.py -k golden
and review the diff before committing it.
"""

import ast
import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

EXPECTED_FILES = sorted([
    "README", "accounts.tsv", "config.csh", "config.sh", "env.csh", "env.sh", "hostclass.tsv",
    "hostgroups.csh", "hostgroups.sh", "kerberos-principals.txt", "packages.tsv", "people.tsv",
    "secrets.tsv", "tools.tsv", "ssh-classes.tsv", "ssh-expectations.tsv",
    "legacy-fingerprints.tsv",
])
TSV_COLUMNS = {
    "hostclass.tsv": 3, "accounts.tsv": 4, "people.tsv": 3, "secrets.tsv": 4, "tools.tsv": 8,
    "packages.tsv": 6, "ssh-classes.tsv": 2, "ssh-expectations.tsv": 4,
    "legacy-fingerprints.tsv": 6,
}
# The non-YAML inputs (stream A6), found by the renderer next to the config directory.
FIXTURE_TREE = h.FIXTURE_CONFIG.parent
TREE_INPUTS = ("ssh", "share")


def _files(d: Path):
    return {p.name: p.read_bytes() for p in sorted(d.iterdir())}


def _copy_tree_inputs(dest_parent: Path) -> None:
    for name in TREE_INPUTS:
        shutil.copytree(str(FIXTURE_TREE / name), str(dest_parent / name))


def _copy_config(tmp_path: Path) -> Path:
    dest = tmp_path / "config"
    shutil.copytree(str(h.FIXTURE_CONFIG), str(dest))
    _copy_tree_inputs(tmp_path)
    return dest


def _mutate(cfg: Path, fname: str, old: str, new: str) -> None:
    path = cfg / fname
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, "fixture drifted: %r not found exactly once in %s" % (old, fname)
    path.write_text(text.replace(old, new), encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------------------------
def test_golden_fixture_render(tmp_path):
    out = tmp_path / "out"
    res = h.render(h.FIXTURE_CONFIG, out)
    assert res.returncode == 0, res.stderr
    if os.environ.get("A0_UPDATE_GOLDEN") == "1":
        if h.GOLDEN.exists():
            shutil.rmtree(str(h.GOLDEN))
        shutil.copytree(str(out), str(h.GOLDEN))
    assert sorted(_files(out)) == EXPECTED_FILES
    assert _files(out) == _files(h.GOLDEN), "render differs from tests/fixtures/A0/golden"


def test_committed_runtime_generated_is_current():
    """The CI check: runtime/generated must equal a fresh render of config/."""
    res = h.render(h.CONFIG, h.GENERATED, "--check")
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout == ""


def test_check_detects_stale_missing_and_unexpected(tmp_path):
    out = tmp_path / "out"
    assert h.render(h.FIXTURE_CONFIG, out).returncode == 0
    assert h.render(h.FIXTURE_CONFIG, out, "--check").returncode == 0

    env_sh = out / "env.sh"
    original = env_sh.read_text()
    env_sh.write_text(original + "echo hand-edit\n")
    res = h.render(h.FIXTURE_CONFIG, out, "--check")
    assert res.returncode == 1
    assert "stale: env.sh" in res.stdout and "+echo hand-edit" not in res.stdout
    assert "-echo hand-edit" in res.stdout  # unified diff, committed -> rendered
    env_sh.write_text(original)

    (out / "tools.tsv").unlink()
    res = h.render(h.FIXTURE_CONFIG, out, "--check")
    assert res.returncode == 1 and "missing: tools.tsv" in res.stdout
    assert not (out / "tools.tsv").exists(), "--check must not write"

    assert h.render(h.FIXTURE_CONFIG, out).returncode == 0
    (out / "old-file.tsv").write_text("x\n")
    res = h.render(h.FIXTURE_CONFIG, out, "--check")
    assert res.returncode == 1 and "unexpected: old-file.tsv" in res.stdout
    res = h.render(h.FIXTURE_CONFIG, out)  # a write never deletes, it warns
    assert res.returncode == 0 and "old-file.tsv" in res.stderr
    assert (out / "old-file.tsv").exists()


def test_check_on_missing_output_dir(tmp_path):
    res = h.render(h.FIXTURE_CONFIG, tmp_path / "nope", "--check")
    assert res.returncode == 1
    assert not (tmp_path / "nope").exists()


def test_write_rewrites_only_changed_files(tmp_path):
    out = tmp_path / "out"
    assert h.render(h.FIXTURE_CONFIG, out).returncode == 0
    for p in out.iterdir():
        os.utime(str(p), (1_000_000_000, 1_000_000_000))
    (out / "people.tsv").write_text("stale\n")
    os.utime(str(out / "people.tsv"), (1_000_000_000, 1_000_000_000))
    res = h.render(h.FIXTURE_CONFIG, out)
    assert res.returncode == 0
    assert "wrote people.tsv in" in res.stderr
    changed = [p.name for p in out.iterdir() if p.stat().st_mtime != 1_000_000_000]
    assert changed == ["people.tsv"]
    assert _files(out) == _files(h.GOLDEN)


def test_output_modes_and_no_temp_files(tmp_path):
    out = tmp_path / "out"
    assert h.render(h.FIXTURE_CONFIG, out).returncode == 0
    for p in out.iterdir():
        assert p.stat().st_mode & 0o777 == 0o644, p.name
        assert not p.name.startswith("."), "temporary file left behind: %s" % p.name


def test_deterministic_and_independent_of_yaml_mapping_order(tmp_path):
    """Reversing every YAML mapping must not change the output; only list order (the class
    rules, patterns) is meaningful and is kept."""
    cfg = tmp_path / "reordered"
    cfg.mkdir()
    _copy_tree_inputs(tmp_path)

    def reverse(node):
        if isinstance(node, dict):
            return {k: reverse(node[k]) for k in reversed(list(node))}
        if isinstance(node, list):
            return [reverse(x) for x in node]
        return node

    for src in sorted(h.FIXTURE_CONFIG.iterdir()):
        doc = yaml.safe_load(src.read_text(encoding="utf-8"))
        (cfg / src.name).write_text(yaml.safe_dump(reverse(doc), sort_keys=False,
                                                   allow_unicode=True), encoding="utf-8")
    out1, out2 = tmp_path / "o1", tmp_path / "o2"
    assert h.render(cfg, out1).returncode == 0
    assert h.render(cfg, out2).returncode == 0
    assert _files(out1) == _files(out2) == _files(h.GOLDEN)


def test_cli_beats_environment_beats_default(tmp_path):
    env_out = tmp_path / "from-env"
    cli_out = tmp_path / "from-cli"
    env = dict(os.environ, MU2EDAQ_RENDER_CONFIG_DIR=str(h.FIXTURE_CONFIG),
               MU2EDAQ_RENDER_OUT=str(env_out))
    import subprocess
    res = subprocess.run([sys.executable, str(h.RENDER)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert _files(env_out) == _files(h.GOLDEN)
    res = subprocess.run([sys.executable, str(h.RENDER), "--out", str(cli_out)], env=env,
                         capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert _files(cli_out) == _files(h.GOLDEN)
    res = subprocess.run([sys.executable, str(h.RENDER), "--config-dir", str(h.CONFIG), "--check",
                          "--out", str(h.GENERATED)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr


def test_help_and_version():
    import subprocess
    res = subprocess.run([sys.executable, str(h.RENDER), "--help"], capture_output=True, text=True)
    assert res.returncode == 0 and "--check" in res.stdout and "--out" in res.stdout
    res = subprocess.run([sys.executable, str(h.RENDER), "--version"], capture_output=True,
                         text=True)
    version = (h.REPO / "VERSION").read_text().strip()
    assert res.returncode == 0 and res.stdout.strip().endswith(version)
    res = subprocess.run([sys.executable, str(h.RENDER), "--bogus"], capture_output=True, text=True)
    assert res.returncode == 2


def test_source_is_python39_grammar_and_stdlib_plus_yaml():
    src = h.RENDER.read_text(encoding="utf-8")
    tree = ast.parse(src, feature_version=(3, 9))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add(node.module.split(".")[0])
    stdlib = getattr(sys, "stdlib_module_names", None)
    third_party = {m for m in imported if m != "yaml" and (stdlib is None or m not in stdlib)}
    if stdlib is not None:
        assert third_party == set(), "non-stdlib imports: %s" % third_party
    assert "yaml" in imported


@pytest.mark.parametrize("gen_dir", [h.GENERATED, h.GOLDEN], ids=["repo", "golden"])
def test_tsv_shape(gen_dir):
    for name, ncols in TSV_COLUMNS.items():
        lines = (gen_dir / name).read_text(encoding="utf-8").split("\n")
        assert lines[-1] == "", "%s must end with a newline" % name
        for line in lines[:-1]:
            fields = line.split("\t")
            assert len(fields) == ncols, (name, line)
            assert all(f != "" and f == f.strip() for f in fields), (name, line)
            assert "TBD" not in fields, (name, line)
    rows = (gen_dir / "hostclass.tsv").read_text().splitlines()
    assert rows[-1].split("\t")[0] == "*", "the default class row comes last"
    for name in ("accounts.tsv", "people.tsv", "secrets.tsv", "tools.tsv", "packages.tsv",
                 "ssh-classes.tsv", "ssh-expectations.tsv", "legacy-fingerprints.tsv"):
        keys = [l.split("\t")[0] for l in (gen_dir / name).read_text().splitlines()]
        assert keys == sorted(keys), name


def test_home_forms_are_equivalent(tmp_path):
    cfg = _copy_config(tmp_path)
    current = "~/.local/fixture-bin"
    for i, form in enumerate(("$HOME/x", "${HOME}/x", "~/x")):
        _mutate(cfg, "defaults.yaml", 'PATH_PREPEND: "%s"' % current, 'PATH_PREPEND: "%s"' % form)
        current = form
        out = tmp_path / ("out-%d" % i)
        assert h.render(cfg, out).returncode == 0
        line = [l for l in (out / "env.sh").read_text().splitlines()
                if l.startswith('[ -n "${MU2EDAQ_DOTFILES_PATH_PREPEND:-}"')][0]
        assert line.endswith('MU2EDAQ_DOTFILES_PATH_PREPEND="${HOME:-}/x"'), line
        cline = [l for l in (out / "env.csh").read_text().splitlines()
                 if l.startswith("if ($%MU2EDAQ_DOTFILES_PATH_PREPEND ")][0]
        assert cline.endswith('="${_mu2edaq_cfg_home}/x"'), cline


# ---------------------------------------------------------------------------------------------
# Validation: every mutation must be rejected (exit 3, nothing written) with a clear message.
# ---------------------------------------------------------------------------------------------
BAD = [
    ("unsafe-semicolon", "defaults.yaml", 'KRB_PRINCIPAL: ""', 'KRB_PRINCIPAL: "svc;rm -rf"',
     "unsafe character(s) ';'"),
    ("other-variable", "defaults.yaml", 'MANPATH_PREPEND: "$HOME/fixture-man"',
     'MANPATH_PREPEND: "$USER/man"', "unsafe character(s) '$'"),
    ("backtick", "defaults.yaml", "VAULT_KV_MOUNT: fixture", 'VAULT_KV_MOUNT: "fix`id`"',
     "unsafe character(s) '`'"),
    ("newline", "defaults.yaml", "KRB_FALLBACK_KEYTAB: fixture.keytab",
     'KRB_FALLBACK_KEYTAB: "a\\nb"', "unsafe character(s) '\\n'"),
    ("quote", "defaults.yaml", "KRB_FALLBACK_KEYTAB: fixture.keytab",
     "KRB_FALLBACK_KEYTAB: \"it's\"", "unsafe character(s) \"'\""),
    ("unknown-knob", "defaults.yaml", "  INTEGRITY: \"off\"",
     "  INTEGRITY: \"off\"\n  FROBNICATE: \"1\"", "interactive.FROBNICATE: unknown knob"),
    ("disable-knob", "defaults.yaml", "  INTEGRITY: \"off\"", "  INTEGRITY: \"off\"\n  DISABLE: \"1\"",
     "environment-only"),
    ("prefixed-knob", "defaults.yaml", "  INTEGRITY: \"off\"",
     "  INTEGRITY: \"off\"\n  MU2EDAQ_DOTFILES_KRB: \"on\"", "without the MU2EDAQ_DOTFILES_ prefix"),
    ("wrong-section", "defaults.yaml", '  SKIP: "13-none"', '  SKIP: "13-none"\n  KRB_TIMEOUT: "5"',
     "env.KRB_TIMEOUT: belongs in the 'interactive' section"),
    ("env-knob-in-interactive", "defaults.yaml", "  INTEGRITY: \"off\"",
     "  INTEGRITY: \"off\"\n  PATH_PREPEND: \"/x\"", "belongs in the 'env' section"),
    ("both-sections", "defaults.yaml", "  INTEGRITY: \"off\"", "  INTEGRITY: \"off\"\n  SKIP: \"\"",
     "interactive.SKIP: also defined in section 'env'"),
    ("yaml-boolean", "defaults.yaml", 'KRB: "off"', "KRB: off", "is a YAML boolean"),
    ("enum", "defaults.yaml", "BANNER: always", "BANNER: sometimes", "'sometimes' is not one of"),
    ("int", "defaults.yaml", "KRB_TIMEOUT: 11", 'KRB_TIMEOUT: "11s"', "not a non-negative integer"),
    ("float", "defaults.yaml", "KRB_TIMEOUT: 11", "KRB_TIMEOUT: 1.5", "expected a string, got float"),
    ("empty-default", "defaults.yaml", "UPDATE_MODE: notify", 'UPDATE_MODE: ""', "must not be empty"),
    ("relative-path", "defaults.yaml", 'PATH_APPEND: "${HOME}/fixture-bin:/opt/fixture/bin"',
     'PATH_APPEND: "${HOME}/fixture-bin:opt/bin"', "'opt/bin' of the colon list is not an absolute"),
    ("path-not-single", "defaults.yaml", 'KRB_KEYTAB_DIR: "$HOME/.krb5-fixture"',
     'KRB_KEYTAB_DIR: "/a:/b"', "is not a single absolute path"),
    ("http-url", "defaults.yaml", 'UPDATE_REMOTE: "https://example.org/fixture.git"',
     'UPDATE_REMOTE: "http://example.org/fixture.git"', "is not an https:// URL"),
    ("realm-case", "defaults.yaml", "KRB_REALM: EXAMPLE.ORG", "KRB_REALM: example.org",
     "is not a Kerberos realm"),
    ("skip-name", "defaults.yaml", 'SKIP: "13-none"', 'SKIP: "aliases"', "is not a fragment name"),
    ("missing-knob", "defaults.yaml", '  SNOOZE_H: "48"\n', "", "knob SNOOZE_H has no default"),
    ("duplicate-key", "accounts.yaml", '  mid:   {kind: console, expected_on: [alpha-class], keytab: ""}',
     '  mid:   {kind: console, expected_on: [alpha-class], keytab: ""}\n  zeta: {kind: expert}',
     "duplicate key 'zeta'"),
    ("invalid-yaml", "hosts.yaml", "  zeta-grp: [box-z*]", "  zeta-grp: [box-z*", "invalid YAML"),
    ("account-kind", "accounts.yaml", "kind: console", "kind: wizard", "'wizard' is not one of"),
    ("account-unknown-class", "accounts.yaml", "{kind: console, expected_on: [alpha-class]",
     "{kind: console, expected_on: [nosuch]", "unknown host class 'nosuch'"),
    ("account-name", "accounts.yaml", "  alpha: {kind", "  Alpha!: {kind", "invalid account name"),
    ("account-unknown-key", "accounts.yaml", 'keytab: "alpha-svc"}', 'keytab: "alpha-svc", shell: x}',
     "unknown key 'shell'"),
    ("person-principal", "kerberos-principals.yaml", "- svc-a/host/box.example.org@EXAMPLE.ORG",
     "- svc-a/host/box.example.org@EXAMPLE.ORG\n- jdoe@EXAMPLE.ORG", "looks like a person principal"),
    ("principal-realm", "kerberos-principals.yaml", "- svc-a/host/box.example.org@EXAMPLE.ORG",
     "- svc-a/host/box.example.org@OTHER.ORG", "is not in realm EXAMPLE.ORG"),
    ("secret-unknown-account", "secrets.yaml", "accounts: [zeta, alpha]", "accounts: [zeta, nobody]",
     "unknown account 'nobody'"),
    ("secret-env-name", "secrets.yaml", "  API_KEY:", "  API-KEY:", "invalid environment variable"),
    ("tool-sha256", "tools.yaml",
     'sha256: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"',
     'sha256: "0123"', "is not 64 lower-case hex digits"),
    ("tool-unknown-key", "tools.yaml", 'aa: {required: true, min_version: "", method: none}',
     'aa: {required: true, min_version: "", method: none, chekc: x}', "unknown key 'chekc'"),
    ("tool-http", "tools.yaml", 'url: "https://example.org/dl/', 'url: "http://example.org/dl/',
     "is not an https:// URL"),
    ("tool-method", "tools.yaml", "method: none}", "method: rpm}", "'rpm' is not one of: none, tarball"),
    ("tool-required", "tools.yaml", "aa: {required: true,", 'aa: {required: "yes",',
     "aa.required: must be true or false"),
    ("tool-relpath", "tools.yaml", 'bin_relpath: "zz-1.2.3/bin/zz"', 'bin_relpath: "../../bin/zz"',
     "is not a relative path"),
    ("package-ref", "packages.yaml", "ref: v1.0.0", 'ref: "--upload-pack=x"', "is not a safe git ref"),
    ("package-install", "packages.yaml", "    install_cmd: ./install.sh\n", "\n",
     "packages.pkg-a.install_cmd: is required"),
    ("package-control-char", "packages.yaml", 'status_cmd: "pkg-b --version"',
     'status_cmd: "pkg-b\\t--version"', "contains control characters"),
    ("people-quote", "people.yaml", 'name: "Jane Doe"', "name: \"Jane O'Doe\"", "forbidden characters"),
    ("people-email", "people.yaml", "email: jdoe@example.org", 'email: "jdoe at example"',
     "is not a plain e-mail address"),
    ("group-name", "hosts.yaml", "  beta:", "  Beta_X:", "invalid group name"),
    ("group-pattern", "hosts.yaml", "[box-z*]", "[box/z*]", "pattern 'box/z*'"),
    ("class-no-ssh", "host-classes.yaml", "  alpha-class: alpha\n", "",
     "host class 'alpha-class' has no ssh_class entry"),
    ("class-unused-ssh", "host-classes.yaml", "  other: shared", "  other: shared\n  ghost: shared",
     "ssh_class.ghost: is not a host class"),
    # A rule's own ssh_class (the ssh class follows the home domain, INTERFACES 17.1, 2026-12-09).
    ("class-rule-ssh-first", "host-classes.yaml", "patterns: [box-mgr-*]}", "patterns: [box-mgr-*], ssh_class: alpha}",
     "the first rule of class 'mgr' cannot carry an ssh_class"),
    ("class-rule-ssh-same", "host-classes.yaml", "patterns: [box-m*]}", "patterns: [box-m*], ssh_class: shared}",
     "'shared' is already ssh_class.mgr"),
    ("class-rule-ssh-no-fragments", "host-classes.yaml", "patterns: [box-m*]}",
     "patterns: [box-m*], ssh_class: ghost}", "ssh class 'ghost' has no fragment list"),
    ("class-rule-ssh-name", "host-classes.yaml", "patterns: [box-m*]}", 'patterns: [box-m*], ssh_class: "Bad X"}',
     "invalid ssh class name 'Bad X'"),
    ("class-rule-unknown-key", "host-classes.yaml", "patterns: [box-m*]}", "patterns: [box-m*], sshclass: alpha}",
     "unknown key 'sshclass' (allowed: class, patterns, ssh_class)"),
    ("top-level-key", "hosts.yaml", "groups:", "extra: 1\ngroups:", "unknown top-level key 'extra'"),
    ("vault-addr", "vault.yaml", 'addr: "https://vault.example.org:8200"',
     'addr: "https://other.example.org:8200"', "differs from config/vault.yaml vault.addr"),
    ("vault-flag", "vault.yaml", "login_at_session_start: true", "login_at_session_start: false",
     "contradicts config/vault.yaml vault.login_at_session_start"),
    ("realm-mismatch", "defaults.yaml", "KRB_REALM: EXAMPLE.ORG", "KRB_REALM: OTHER.ORG",
     "differs from config/kerberos-principals.yaml realm"),
]


@pytest.mark.parametrize("fname,old,new,message", [b[1:] for b in BAD], ids=[b[0] for b in BAD])
def test_invalid_config_is_rejected(tmp_path, fname, old, new, message):
    cfg = _copy_config(tmp_path)
    _mutate(cfg, fname, old, new)
    out = tmp_path / "out"
    res = h.render(cfg, out)
    assert res.returncode == 3, res.stderr
    assert message in res.stderr, res.stderr
    assert "render-config: error: config/" in res.stderr
    assert not out.exists(), "nothing may be written when the configuration is invalid"


def test_a_rule_can_carry_its_own_ssh_class(tmp_path):
    """mu2egateway* is host class gateway with ssh class mc2 (INTERFACES 13, 17.1): a later rule of a class can
    name its own ssh class, which hostclass.tsv carries in column 3 for that rule's patterns only."""
    cfg = _copy_config(tmp_path)
    _mutate(cfg, "host-classes.yaml", "patterns: [box-m*]}", "patterns: [box-m*], ssh_class: alpha}")
    out = tmp_path / "out"
    res = h.render(cfg, out)
    assert res.returncode == 0, res.stderr
    rows = [line.split("\t") for line in (out / "hostclass.tsv").read_text().splitlines()]
    assert ["box-mgr-*", "mgr", "shared"] in rows and ["box-m*", "mgr", "alpha"] in rows
    assert rows[0] == ["box-mgr-*", "mgr", "shared"], "the class's first row stands for ssh_class.mgr"


def test_missing_input_file(tmp_path):
    cfg = _copy_config(tmp_path)
    (cfg / "tools.yaml").unlink()
    res = h.render(cfg, tmp_path / "out")
    assert res.returncode == 3
    assert "config/tools.yaml: required input file is missing" in res.stderr


def test_vault_yaml_is_optional(tmp_path):
    cfg = _copy_config(tmp_path)
    (cfg / "vault.yaml").unlink()
    out = tmp_path / "out"
    assert h.render(cfg, out).returncode == 0
    assert _files(out) == _files(h.GOLDEN)


def test_all_problems_are_reported_in_one_run(tmp_path):
    cfg = _copy_config(tmp_path)
    _mutate(cfg, "defaults.yaml", "BANNER: always", "BANNER: sometimes")
    _mutate(cfg, "people.yaml", "email: jdoe@example.org", 'email: "nope"')
    _mutate(cfg, "tools.yaml", "method: none}", "method: rpm}")
    res = h.render(cfg, tmp_path / "out")
    assert res.returncode == 3
    assert "BANNER" in res.stderr and "people.jdoe.email" in res.stderr and "tools.aa.method" in res.stderr
