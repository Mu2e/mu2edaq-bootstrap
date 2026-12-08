"""Stream T: legacy fingerprint generator and share/legacy-fingerprints.json.

Self-contained: builds throw-away git repos in tmp_path with fixed dates; the live sibling
repos are used only by the reproducibility test, which skips when they are absent.
"""

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FPR = REPO / "share" / "legacy-fingerprints.json"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _load_tool():
    spec = importlib.util.spec_from_file_location("gen_legacy_fingerprints",
                                                  str(REPO / "tools" / "gen-legacy-fingerprints.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gf = _load_tool()


def _git_env(when):
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    env.update({
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when,
    })
    return env


def _git(repo, *args, when="2020-01-01T12:00:00+0000"):
    return subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
                          + list(args), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=_git_env(when)).stdout.decode().strip()


def _commit(repo, files, msg, when):
    for rel, content in files.items():
        p = repo / rel
        if content is None:
            _git(repo, "rm", "-q", rel, when=when)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
        _git(repo, "add", rel, when=when)
    _git(repo, "commit", "-q", "-m", msg, when=when)
    return _git(repo, "rev-parse", "HEAD")


def _sha(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture()
def fixture_repos(tmp_path):
    """Small shifter-tools and Bootstrap histories. Returns (repos, expectations)."""
    st = tmp_path / "mu2edaq-shifter-tools"
    bs = tmp_path / "Bootstrap"
    for r in (st, bs):
        r.mkdir()
        _git(r, "init", "-q", "-b", "main")
    v1, v2, v3 = b"# bashrc v1\n", b"# bashrc v2\n", b"# bashrc v3 (side branch)\n"
    prof = b"# bash_profile\n"
    c1 = _commit(st, {"login/bashrc": v1, "login/bash_profile": prof, "login/profile": b"# profile\n",
                      "README": b"x\n"}, "add", "2026-06-30T10:00:00+0000")
    c2 = _commit(st, {"login/bashrc": v2, "login/profile": None, "login/aliases": b"alias ll='ls -l'\n"},
                 "edit", "2026-07-01T10:00:00+0000")
    _commit(st, {"README": b"y\n"}, "unrelated", "2026-07-02T10:00:00+0000")
    c4 = _commit(st, {"login/bashrc": v1}, "revert to v1", "2026-07-03T10:00:00+0000")
    _git(st, "checkout", "-q", "-b", "side", c2)
    c5 = _commit(st, {"login/bashrc": v3}, "side", "2026-07-04T10:00:00+0000")
    _git(st, "checkout", "-q", "main")
    # a file named like a managed one but outside the tracked set must be ignored
    _commit(st, {"other/bashrc": b"# not legacy\n"}, "other", "2026-07-05T10:00:00+0000")

    b1 = _commit(bs, {"dotFiles/.bashrc": b"# collab bashrc\n", "dotFiles/.bash_profile": prof,
                      "dotFiles/.vimrc": b"set nu\n"}, "start", "2022-04-06T10:00:00+0000")
    expect = {
        _sha(v1): ("mu2edaq-shifter-tools", "login/bashrc", c1[:7], "2026-06-30", ".bashrc"),
        _sha(v2): ("mu2edaq-shifter-tools", "login/bashrc", c2[:7], "2026-07-01", ".bashrc"),
        _sha(v3): ("mu2edaq-shifter-tools", "login/bashrc", c5[:7], "2026-07-04", ".bashrc"),
        _sha(b"# profile\n"): ("mu2edaq-shifter-tools", "login/profile", c1[:7], "2026-06-30", ".profile"),
        _sha(b"alias ll='ls -l'\n"): ("mu2edaq-shifter-tools", "login/aliases", c2[:7], "2026-07-01", ".aliases"),
        # identical content in both repos: attributed to the earliest commit (Bootstrap, 2022)
        _sha(prof): ("Bootstrap", "dotFiles/.bash_profile", b1[:7], "2022-04-06", ".bash_profile"),
        _sha(b"# collab bashrc\n"): ("Bootstrap", "dotFiles/.bashrc", b1[:7], "2022-04-06", ".bashrc"),
    }
    assert c4  # the revert must not create a new entry nor move v1's attribution
    return {"mu2edaq-shifter-tools": st, "Bootstrap": bs}, expect


def _repo_state(repo):
    return (_git(repo, "rev-parse", "HEAD"), _git(repo, "status", "--porcelain"),
            _git(repo, "for-each-ref"), sorted(p.name for p in repo.iterdir()))


# ---------------------------------------------------------------- generator

def test_generate_fixture(fixture_repos):
    repos, expect = fixture_repos
    table = gf.generate(repos)
    got = {k: (v["source"], v["path"], v["commit"], v["date"], v["installed_as"]) for k, v in table.items()}
    assert got == expect
    assert gf.validate(table) == []


def test_generate_is_deterministic_and_sorted(fixture_repos):
    repos, _ = fixture_repos
    a, b = gf.dumps(gf.generate(repos)), gf.dumps(gf.generate(repos))
    assert a == b
    assert a.endswith("}\n")
    keys = list(json.loads(a))
    assert keys == sorted(keys)


def test_generate_is_read_only(fixture_repos):
    repos, _ = fixture_repos
    before = {s: _repo_state(r) for s, r in repos.items()}
    gf.generate(repos)
    assert {s: _repo_state(r) for s, r in repos.items()} == before


def test_cli_write_check_stdout(fixture_repos, tmp_path):
    repos, expect = fixture_repos
    out = tmp_path / "fp.json"
    base = ["--shifter-tools-repo", str(repos["mu2edaq-shifter-tools"]),
            "--bootstrap-repo", str(repos["Bootstrap"]), "-o", str(out)]
    assert gf.main(["--check"] + base) == 1                 # missing file is stale
    assert gf.main(base) == 0
    assert set(json.loads(out.read_text())) == set(expect)
    assert gf.main(["--check"] + base) == 0
    assert gf.main(["--validate", str(out)]) == 0
    out.write_text(out.read_text().replace('"2026-07-01"', '"2026-07-02"'))
    assert gf.main(["--check"] + base) == 1


def test_cli_bad_repo_exit_2(tmp_path):
    empty = tmp_path / "not-a-repo"
    empty.mkdir()
    assert gf.main(["--shifter-tools-repo", str(empty), "--bootstrap-repo", str(empty),
                    "-o", str(tmp_path / "x.json")]) == 2
    assert not (tmp_path / "x.json").exists()


# ---------------------------------------------------------------- schema of the committed file

def test_committed_json_validates():
    table = json.loads(FPR.read_text(encoding="utf-8"))
    assert gf.validate(table) == []
    assert gf.main(["--validate", str(FPR)]) == 0
    assert FPR.read_text(encoding="utf-8") == gf.dumps(table), "not in canonical form"


def test_committed_json_covers_every_legacy_path():
    table = json.loads(FPR.read_text(encoding="utf-8"))
    seen = {(v["source"], v["path"]) for v in table.values()}
    for source, (_env, paths) in gf.SOURCES.items():
        for path in paths:
            assert (source, path) in seen, (source, path)


@pytest.mark.parametrize("mutate,expect", [
    (lambda t, k: t.__setitem__(k.upper(), t.pop(k)), "not a lower-case sha256"),
    (lambda t, k: t[k].__setitem__("extra", "x"), "keys must be exactly"),
    (lambda t, k: t[k].pop("date"), "keys must be exactly"),
    (lambda t, k: t[k].__setitem__("source", "elsewhere"), "unknown source"),
    (lambda t, k: t[k].__setitem__("path", "login/zshrc"), "unknown path"),
    (lambda t, k: t[k].__setitem__("installed_as", ".zshrc"), "installed_as"),
    (lambda t, k: t[k].__setitem__("commit", "abc"), "7-character sha"),
    (lambda t, k: t[k].__setitem__("date", "30/06/2026"), "YYYY-MM-DD"),
    (lambda t, k: t[k].__setitem__("commit", 1234567), "must be a string"),
])
def test_schema_rejects(mutate, expect):
    table = json.loads(FPR.read_text(encoding="utf-8"))
    bad = copy.deepcopy(table)
    mutate(bad, sorted(bad)[0])
    errors = gf.validate(bad)
    assert any(expect in e for e in errors), errors


def test_schema_rejects_non_object_and_empty():
    assert gf.validate([]) != []
    assert gf.validate({}) != []


# ---------------------------------------------------------------- reproducibility against the real history

def test_committed_json_matches_live_history():
    repos = {s: gf.default_repo(s) for s in gf.SOURCES}
    if not all((p / ".git").exists() for p in repos.values()):
        pytest.skip("sibling mu2edaq-shifter-tools / Bootstrap checkouts not present")
    assert gf.dumps(gf.generate(repos)) == FPR.read_text(encoding="utf-8")
