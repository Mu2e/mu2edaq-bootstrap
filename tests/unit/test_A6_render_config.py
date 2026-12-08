"""Stream A6: the renderer outputs added in contract 1.1 (tools/render-config.py).

- ssh-classes.tsv from the ssh_fragments map of config/host-classes.yaml, validated against the
  files in ssh/config.d (INTERFACES 13);
- ssh-expectations.tsv from config/ssh-expectations.yaml (for the POSIX installer and status);
- legacy-fingerprints.tsv from share/legacy-fingerprints.json in the T-1 format (INTERFACES 12).

The golden comparison of every output is in test_A0_render_config.py (tests/fixtures/A0/golden).
Here: the committed outputs against their sources, --check, option precedence, and one rejected
mutation per validation rule. Hermetic: the renderer runs on copies of the fixture tree
(tests/fixtures/A0/{config,ssh,share}) in tmp_path.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A0"))
import a0_helpers as h  # noqa: E402

FIXTURE_TREE = h.FIXTURE_CONFIG.parent
NEW_FILES = ("ssh-classes.tsv", "ssh-expectations.tsv", "legacy-fingerprints.tsv")
FINGERPRINTS = h.REPO / "share" / "legacy-fingerprints.json"


def _tree(tmp_path):
    """Copy of the fixture tree: tmp_path/{config,ssh,share}. Returns the config dir."""
    for name in ("config", "ssh", "share"):
        shutil.copytree(str(FIXTURE_TREE / name), str(tmp_path / name))
    return tmp_path / "config"


def _rows(path):
    return [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines()]


def _render_ok(cfg, out, *extra, env=None):
    res = h.render(cfg, out, *extra, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    return res


# ---------------------------------------------------------------------------------------------
# The committed runtime/generated files against their sources
# ---------------------------------------------------------------------------------------------
def test_ssh_classes_tsv_is_the_ssh_fragments_map():
    doc = h.load_yaml(h.CONFIG / "host-classes.yaml")
    rows = _rows(h.GENERATED / "ssh-classes.tsv")
    assert [r[0] for r in rows] == sorted(doc["ssh_fragments"])
    for cls, frags in rows:
        assert frags.split(",") == doc["ssh_fragments"][cls]
        for name in frags.split(","):
            assert (h.REPO / "ssh" / "config.d" / (name + ".conf")).is_file(), name
    # Every ssh class of hostclass.tsv (column 3, including the default "*" row) has a row.
    used = {r[2] for r in _rows(h.GENERATED / "hostclass.tsv")}
    assert used == {r[0] for r in rows} == {"mc2", "mc1", "gateway", "teststand"}


def test_every_fragment_is_selected_and_live_options_come_first():
    rows = dict(_rows(h.GENERATED / "ssh-classes.tsv"))
    selected = {n for frags in rows.values() for n in frags.split(",")}
    on_disk = {p.name[:-5] for p in (h.REPO / "ssh" / "config.d").glob("*.conf")}
    assert selected == on_disk
    for cls, frags in rows.items():
        names = frags.split(",")
        assert names[:2] == ["00-ignore-unknown", "10-mgr01-live"], cls
        assert names == sorted(names), cls


def test_ssh_classes_tsv_is_readable_by_posix_sh(tmp_path):
    """The installer reads the table with IFS=<TAB> read -r (A0 conventions)."""
    script = (
        'tab=$(printf "\\t"); '
        'while IFS=$tab read -r cls frags; do printf "%s:%s\\n" "$cls" "$frags"; done < "$1"')
    for shell in [s[1] for s in h.POSIX_SHELLS]:
        res = h.run(shell + ["-c", script, "sh", str(h.GENERATED / "ssh-classes.tsv")],
                    h.clean_env(tmp_path))
        assert res.returncode == 0 and res.stderr == "", (shell, res.stderr)
        want = "".join("%s:%s\n" % (c, f) for c, f in _rows(h.GENERATED / "ssh-classes.tsv"))
        assert res.stdout == want, shell


def test_ssh_expectations_tsv_is_the_yaml():
    doc = h.load_yaml(h.CONFIG / "ssh-expectations.yaml")
    want = sorted((r["class"], r["dest"], k, str(v))
                  for r in doc["expectations"] for k, v in r["expect"].items())
    rows = [tuple(r) for r in _rows(h.GENERATED / "ssh-expectations.tsv")]
    assert rows == want
    # The rows of one (class, dest) are adjacent, so a reader runs ssh -G once per dest.
    seen, last = set(), None
    for cls, dest, _key, _value in rows:
        if (cls, dest) != last:
            assert (cls, dest) not in seen, (cls, dest)
            seen.add((cls, dest))
            last = (cls, dest)


def test_legacy_fingerprints_tsv_is_the_T1_table(tmp_path):
    table = json.loads(FINGERPRINTS.read_text(encoding="utf-8"))
    text = (h.GENERATED / "legacy-fingerprints.tsv").read_text(encoding="utf-8")
    rows = _rows(h.GENERATED / "legacy-fingerprints.tsv")
    assert len(rows) == len(table) == 29
    for sha, installed_as, source, path, commit, date in rows:
        assert table[sha] == {"installed_as": installed_as, "source": source, "path": path,
                              "commit": commit, "date": date}
    # Sorted exactly as LC_ALL=C sort sorts it (T-1).
    sort = h.run(["sort"], dict(h.clean_env(tmp_path), LC_ALL="C"), input=text)
    assert sort.returncode == 0 and sort.stdout == text
    # The T-1 lookup: awk -F'\t' -v h=<sum> -v f=.bashrc '$1==h && $2==f'.
    sha, installed_as = rows[0][0], rows[0][1]
    awk = "$1==h && $2==f"
    for name, hits in ((installed_as, 1), (".not-a-login-file", 0)):
        res = h.run(["awk", "-F\t", "-v", "h=" + sha, "-v", "f=" + name, awk,
                     str(h.GENERATED / "legacy-fingerprints.tsv")], h.clean_env(tmp_path))
        assert res.returncode == 0 and len(res.stdout.splitlines()) == hits, (name, res.stdout)


def test_committed_fingerprints_pass_the_T_schema_check():
    spec = importlib.util.spec_from_file_location(
        "gen_legacy_fingerprints", str(h.REPO / "tools" / "gen-legacy-fingerprints.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.validate(json.loads(FINGERPRINTS.read_text(encoding="utf-8"))) == []


# ---------------------------------------------------------------------------------------------
# --check, determinism and option precedence
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", NEW_FILES)
def test_check_covers_the_new_outputs(tmp_path, name):
    cfg = _tree(tmp_path)
    out = tmp_path / "out"
    _render_ok(cfg, out)
    assert h.render(cfg, out, "--check").returncode == 0
    path = out / name
    original = path.read_text(encoding="utf-8")
    path.write_text(original + "hand\tedit\n", encoding="utf-8")
    res = h.render(cfg, out, "--check")
    assert res.returncode == 1 and "stale: %s" % name in res.stdout
    path.unlink()
    res = h.render(cfg, out, "--check")
    assert res.returncode == 1 and "missing: %s" % name in res.stdout
    assert not path.exists(), "--check must not write"
    _render_ok(cfg, out)
    assert path.read_text(encoding="utf-8") == original


def test_check_sees_a_changed_source(tmp_path):
    """Editing a fragment list, an expectation or the JSON makes the committed output stale."""
    cfg = _tree(tmp_path)
    out = tmp_path / "out"
    _render_ok(cfg, out)
    hc = cfg / "host-classes.yaml"
    hc.write_text(hc.read_text().replace("shared: [00-base, 20-shared]", "shared: [00-base]"))
    (tmp_path / "ssh" / "config.d" / "20-shared.conf").write_text("Host box-*\n\tUser x\n")
    res = h.render(cfg, out, "--check")
    assert res.returncode == 1 and "stale: ssh-classes.tsv" in res.stdout
    fp = tmp_path / "share" / "legacy-fingerprints.json"
    table = json.loads(fp.read_text())
    next(iter(table.values()))["date"] = "2020-01-01"
    fp.write_text(json.dumps(table))
    res = h.render(cfg, out, "--check")
    assert "stale: legacy-fingerprints.tsv" in res.stdout


def test_fingerprint_order_and_layout_do_not_matter(tmp_path):
    cfg = _tree(tmp_path)
    out1, out2 = tmp_path / "o1", tmp_path / "o2"
    _render_ok(cfg, out1)
    fp = tmp_path / "share" / "legacy-fingerprints.json"
    table = json.loads(fp.read_text())
    fp.write_text(json.dumps(dict(reversed(list(table.items()))), separators=(",", ":")))
    _render_ok(cfg, out2)
    assert (out1 / "legacy-fingerprints.tsv").read_bytes() == (out2 / "legacy-fingerprints.tsv").read_bytes()


def test_source_paths_cli_beats_environment_beats_derived_default(tmp_path):
    """--ssh-dir / --fingerprints > MU2EDAQ_RENDER_SSH_DIR / MU2EDAQ_RENDER_FINGERPRINTS >
    <config-dir>/../ssh/config.d and <config-dir>/../share/legacy-fingerprints.json."""
    cfg = tmp_path / "only-config"
    shutil.copytree(str(h.FIXTURE_CONFIG), str(cfg))  # no ssh/ or share/ next to it
    res = h.render(cfg, tmp_path / "o0")
    assert res.returncode == 3
    assert "render-config: error: ssh/config.d: fragment directory not found" in res.stderr
    assert "render-config: error: share/legacy-fingerprints.json: not found" in res.stderr

    env = dict(os.environ, MU2EDAQ_RENDER_SSH_DIR=str(FIXTURE_TREE / "ssh" / "config.d"),
               MU2EDAQ_RENDER_FINGERPRINTS=str(FIXTURE_TREE / "share" / "legacy-fingerprints.json"))
    _render_ok(cfg, tmp_path / "o1", env=env)
    for name in NEW_FILES:
        assert (tmp_path / "o1" / name).read_bytes() == (h.GOLDEN / name).read_bytes()

    bad_env = dict(os.environ, MU2EDAQ_RENDER_SSH_DIR=str(tmp_path / "nope"),
                   MU2EDAQ_RENDER_FINGERPRINTS=str(tmp_path / "nope.json"))
    res = h.render(cfg, tmp_path / "o2", env=bad_env)
    assert res.returncode == 3 and str(tmp_path / "nope") in res.stderr
    _render_ok(cfg, tmp_path / "o3", "--ssh-dir", str(FIXTURE_TREE / "ssh" / "config.d"),
               "--fingerprints", str(FIXTURE_TREE / "share" / "legacy-fingerprints.json"),
               env=bad_env)
    assert (tmp_path / "o3" / "ssh-classes.tsv").read_bytes() == (h.GOLDEN / "ssh-classes.tsv").read_bytes()


def test_help_names_the_new_options():
    res = subprocess.run([sys.executable, str(h.RENDER), "--help"], capture_output=True, text=True)
    assert res.returncode == 0
    for word in ("--ssh-dir", "--fingerprints", "MU2EDAQ_RENDER_SSH_DIR",
                 "MU2EDAQ_RENDER_FINGERPRINTS"):
        assert word in res.stdout


# ---------------------------------------------------------------------------------------------
# Validation: each mutation is rejected (exit 3, nothing written) with a clear message.
# ---------------------------------------------------------------------------------------------
def _edit_yaml(cfg, fname, old, new):
    path = cfg / fname
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, "fixture drifted: %r not found exactly once in %s" % (old, fname)
    path.write_text(text.replace(old, new), encoding="utf-8")


SHARED = "  shared: [00-base, 20-shared]\n"
ALPHA = "  alpha:  [00-base, 20-shared, 30-alpha]\n"
Z1 = '  - {class: shared, dest: box-z1, expect: {proxyjump: none, gssapidelegatecredentials: "no"}}\n'

YAML_BAD = [
    ("fragments-missing", "host-classes.yaml", "ssh_fragments:\n" + SHARED + ALPHA, "",
     "ssh_fragments is required"),
    ("fragments-unknown-class", "host-classes.yaml", SHARED, SHARED + "  ghost: [00-base]\n",
     "ssh_fragments.ghost: is not an ssh class named in ssh_class"),
    ("fragments-class-without-list", "host-classes.yaml", ALPHA, "",
     "ssh class 'alpha' has no fragment list"),
    ("fragments-empty-list", "host-classes.yaml", SHARED, "  shared: []\n",
     "ssh_fragments.shared: needs at least one fragment"),
    ("fragments-conf-suffix", "host-classes.yaml", SHARED, "  shared: [00-base, 20-shared.conf]\n",
     "'20-shared.conf': name the fragment without its .conf suffix"),
    ("fragments-bad-name", "host-classes.yaml", SHARED, "  shared: [00-base, shared]\n",
     "'shared' is not a fragment name NN-name"),
    ("fragments-duplicate", "host-classes.yaml", SHARED, "  shared: [00-base, 20-shared, 20-shared]\n",
     "ssh_fragments.shared: lists a fragment twice"),
    ("fragments-unsorted", "host-classes.yaml", SHARED, "  shared: [20-shared, 00-base]\n",
     "must be in ascending order"),
    ("fragments-missing-file", "host-classes.yaml", SHARED, "  shared: [00-base, 20-shared, 40-nope]\n",
     "ssh/config.d/40-nope.conf: is missing (named in config/host-classes.yaml ssh_fragments)"),
    ("fragments-orphan", "host-classes.yaml", ALPHA, "  alpha:  [00-base, 20-shared]\n",
     "ssh/config.d/30-alpha.conf: is not selected by any ssh class"),
    ("expect-missing-class", "ssh-expectations.yaml", Z1, "",
     "ssh class 'shared' has no expectation rows"),
    ("expect-unknown-class", "ssh-expectations.yaml", "class: shared,", "class: nosuch,",
     "'nosuch' is not an ssh class named in config/host-classes.yaml ssh_class"),
    ("expect-option-dest", "ssh-expectations.yaml", "dest: box-z1,", 'dest: "-oProxyCommand=x",',
     "is not a lower-case host name or IPv4 address"),
    ("expect-upper-dest", "ssh-expectations.yaml", "dest: box-z1,", "dest: Box-Z1,",
     "'Box-Z1' is not a lower-case host name"),
    ("expect-unknown-keyword", "ssh-expectations.yaml", "proxyjump: none, gssapi",
     "proxyjump: none, ProxyJump: none, gssapi", "expect.ProxyJump: is not a known ssh -G keyword"),
    ("expect-yaml-boolean", "ssh-expectations.yaml", 'gssapidelegatecredentials: "no"}}\n  - {class: alpha, dest: box-b1',
     'gssapidelegatecredentials: no}}\n  - {class: alpha, dest: box-b1', "is a YAML boolean; quote the value"),
    ("expect-bad-boolean", "ssh-expectations.yaml", 'gssapidelegatecredentials: "no"}}\n  - {class: alpha, dest: box-b1',
     'gssapidelegatecredentials: "off"}}\n  - {class: alpha, dest: box-b1', "'off' is not \"yes\" or \"no\""),
    ("expect-jump-chain", "ssh-expectations.yaml", 'proxyjump: "jump@gw.example.org"',
     'proxyjump: "a.example.org,b.example.org"', "is not \"none\" or [user@]host[:port]"),
    ("expect-port", "ssh-expectations.yaml", "port: 22", "port: 70000", "'70000' is not a port number"),
    ("expect-duplicate-row", "ssh-expectations.yaml", Z1, Z1 + Z1.replace("proxyjump: none, ", ""),
     "repeats class shared, dest box-z1 of expectations[0]"),
    ("expect-empty", "ssh-expectations.yaml", "{class: alpha, dest: box-a1, expect: {proxyjump: none}}",
     "{class: alpha, dest: box-a1, expect: {}}", "expectations[2].expect: needs at least one ssh -G keyword"),
    ("expect-row-key", "ssh-expectations.yaml", "{class: alpha, dest: box-a1,",
     "{class: alpha, host: x, dest: box-a1,", "unknown key 'host'"),
    ("expect-not-a-list", "ssh-expectations.yaml", "expectations:\n", "expectations: {}\nold:\n",
     "expected a non-empty list of {class, dest, expect}"),
]


@pytest.mark.parametrize("fname,old,new,message", [b[1:] for b in YAML_BAD], ids=[b[0] for b in YAML_BAD])
def test_invalid_ssh_yaml_is_rejected(tmp_path, fname, old, new, message):
    cfg = _tree(tmp_path)
    _edit_yaml(cfg, fname, old, new)
    out = tmp_path / "out"
    res = h.render(cfg, out)
    assert res.returncode == 3, res.stderr
    assert message in res.stderr, res.stderr
    assert not out.exists(), "nothing may be written when the configuration is invalid"


def _frag(tmp_path, name):
    return tmp_path / "ssh" / "config.d" / name


FRAGMENT_BAD = [
    ("no-final-newline", lambda t: _frag(t, "30-alpha.conf").write_bytes(b"Host box-b*\n\tProxyJump x"),
     "ssh/config.d/30-alpha.conf: does not end with a newline"),
    ("carriage-return", lambda t: _frag(t, "20-shared.conf").write_bytes(b"Host box-*\r\n\tUser x\r\n"),
     "contains bytes other than printable ASCII, TAB and LF: 0x0d"),
    ("non-ascii", lambda t: _frag(t, "20-shared.conf").write_bytes("# café\nHost x\n".encode()),
     "contains bytes other than printable ASCII, TAB and LF: 0xa9 0xc3"),
    ("empty", lambda t: _frag(t, "20-shared.conf").write_bytes(b""), "ssh/config.d/20-shared.conf: is empty"),
    ("bad-file-name", lambda t: _frag(t, "local.conf").write_text("Host x\n"),
     "ssh/config.d/local.conf: is not a fragment name NN-name.conf"),
    ("directory", lambda t: (_frag(t, "30-alpha.conf").unlink(), _frag(t, "30-alpha.conf").mkdir()),
     "ssh/config.d/30-alpha.conf: is not a regular file"),
    ("no-directory", lambda t: shutil.rmtree(str(t / "ssh")), "ssh/config.d: fragment directory not found"),
]


@pytest.mark.parametrize("mutate,message", [b[1:] for b in FRAGMENT_BAD], ids=[b[0] for b in FRAGMENT_BAD])
def test_invalid_fragment_files_are_rejected(tmp_path, mutate, message):
    cfg = _tree(tmp_path)
    mutate(tmp_path)
    out = tmp_path / "out"
    res = h.render(cfg, out)
    assert res.returncode == 3, res.stderr
    assert message in res.stderr, res.stderr
    assert not out.exists()


def test_other_files_in_the_fragment_directory_are_ignored(tmp_path):
    cfg = _tree(tmp_path)
    for junk in ("README", "30-alpha.conf~", "40-old.conf.orig"):
        _frag(tmp_path, junk).write_text("not a fragment\n")
    out = tmp_path / "out"
    _render_ok(cfg, out)
    assert (out / "ssh-classes.tsv").read_bytes() == (h.GOLDEN / "ssh-classes.tsv").read_bytes()


GOOD_ENTRY = {"source": "fixture-repo", "path": "login/bashrc", "commit": "abcdef1",
              "date": "2026-01-02", "installed_as": ".bashrc"}
SHA = "a" * 64


def _entry(**changes):
    entry = dict(GOOD_ENTRY)
    entry.update(changes)
    return {SHA: entry}


FP_BAD = [
    ("missing-file", None, "share/legacy-fingerprints.json: not found"),
    ("invalid-json", "{not json", "share/legacy-fingerprints.json: invalid JSON"),
    ("duplicate-key", '{"%s": %s, "%s": %s}' % (SHA, json.dumps(GOOD_ENTRY), SHA, json.dumps(GOOD_ENTRY)),
     "duplicate key"),
    ("not-an-object", "[]", "expected a JSON object keyed by sha256, got list"),
    ("empty", "{}", "share/legacy-fingerprints.json: no fingerprints"),
    ("upper-case-sha", {SHA.upper(): GOOD_ENTRY}, "key is not a lower-case sha256 hex digest"),
    ("short-sha", {"abc123": GOOD_ENTRY}, "key is not a lower-case sha256 hex digest"),
    ("missing-key", {SHA: {k: v for k, v in GOOD_ENTRY.items() if k != "date"}},
     "entry must be an object with exactly the keys source, path, commit, date, installed_as"),
    ("extra-key", _entry(note="x"), "entry must be an object with exactly the keys"),
    ("non-string", _entry(commit=1234567), "commit: every value must be a non-empty string"),
    ("tab-in-value", _entry(source="fixture\trepo"), "source: every value must be a non-empty string"),
    ("space-in-value", _entry(path="login/bash rc"), "path: every value must be"),
    ("trailing-newline", _entry(date="2026-01-02\n"), "date: every value must be"),
    ("empty-value", _entry(source=""), "source: every value must be"),
    ("unknown-installed-as", _entry(installed_as=".zshrc"), "installed_as '.zshrc' is not one of"),
    ("bad-commit", _entry(commit="xyz1234"), "commit 'xyz1234' is not an abbreviated commit sha"),
    ("bad-date", _entry(date="02/01/2026"), "date '02/01/2026' is not a YYYY-MM-DD date"),
    ("dotdot-path", _entry(path="../bashrc"), "path '../bashrc' is not a relative path"),
]


@pytest.mark.parametrize("content,message", [b[1:] for b in FP_BAD], ids=[b[0] for b in FP_BAD])
def test_invalid_fingerprints_are_rejected(tmp_path, content, message):
    cfg = _tree(tmp_path)
    fp = tmp_path / "share" / "legacy-fingerprints.json"
    if content is None:
        fp.unlink()
    else:
        fp.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    out = tmp_path / "out"
    res = h.render(cfg, out)
    assert res.returncode == 3, res.stderr
    assert message in res.stderr, res.stderr
    assert "render-config: error: share/legacy-fingerprints.json" in res.stderr
    assert not out.exists()


def test_all_new_problems_are_reported_in_one_run(tmp_path):
    cfg = _tree(tmp_path)
    _edit_yaml(cfg, "host-classes.yaml", SHARED, "  shared: [20-shared, 00-base]\n")
    _edit_yaml(cfg, "ssh-expectations.yaml", "dest: box-z1,", "dest: Box-Z1,")
    (tmp_path / "share" / "legacy-fingerprints.json").write_text(json.dumps(_entry(installed_as=".zshrc")))
    _frag(tmp_path, "30-alpha.conf").write_bytes(b"Host x")
    res = h.render(cfg, tmp_path / "out")
    assert res.returncode == 3
    for word in ("must be in ascending order", "'Box-Z1'", "'.zshrc'", "does not end with a newline"):
        assert word in res.stderr, word


def test_yaml_of_the_repository_round_trips(tmp_path):
    """The real config/ssh-expectations.yaml survives a YAML dump/load (no YAML 1.1 surprises:
    yes/no are quoted strings, IP addresses stay strings)."""
    doc = h.load_yaml(h.CONFIG / "ssh-expectations.yaml")
    for row in doc["expectations"]:
        assert all(isinstance(v, (str, int)) and not isinstance(v, bool) for v in row["expect"].values()), row
        assert isinstance(row["dest"], str), row
    assert yaml.safe_load(yaml.safe_dump(doc)) == doc
