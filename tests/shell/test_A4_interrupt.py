"""Stream A4: an install killed at every step (INTERFACES 8: "abort before step 8 leaves the
account unchanged"; current never dangles).

The installer's test hook DF_TEST_KILL_AT=<checkpoint> makes it SIGKILL itself at a named point
(no trap runs, as after "kill -9" or a power cut). For each checkpoint, of an upgrade and of a
first install over legacy files:
  - ~/.mu2edaq/current is absent or resolves to a complete release (MANIFEST + INSTALLED.sh);
  - before the swap it is the old release (or absent), from the swap on it is the new one;
  - every managed file is the old content or the new release's (stub API 1 makes both work),
    and each legacy file replaced by a stub has a copy in backups/;
  - the old release is intact while it is current;
  - a plain rerun converges: exit 0, verify clean, no staging leftovers, lock free, and
    uninstall --restore latest brings back every legacy file.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.slow]

LEGACY = [(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets"),
          (".bash_profile", "bash_profile.controlroom")]
AFTER_SWAP = set(h.CHECKPOINTS[h.CHECKPOINTS.index("swap-mid"):])


@pytest.fixture(scope="module")
def a4repo(tmp_path_factory):
    repo = h.Repo(tmp_path_factory.mktemp("a4kill") / "repo")
    repo.release("0.9.0")
    repo.release("0.9.1", edits={
        "home/bashrc": (h.TREE / "home" / "bashrc").read_text() + "# fixture release 0.9.1\n",
        "home/profile": (h.TREE / "home" / "profile").read_text() + "# fixture release 0.9.1\n"})
    return repo


def _killed_install(home, tmp_path, version, checkpoint):
    r = h.install(home, tmp_path, version=version, env={"DF_TEST_KILL_AT": checkpoint})
    assert r.rc == -9, "expected SIGKILL at %s: %r" % (checkpoint, r)
    return r


def _assert_current_sane(home):
    link = h.mu(home) / "current"
    if not os.path.lexists(str(link)):
        return None
    assert link.is_symlink(), "current is not a symlink"
    target = link.resolve()
    assert target.is_dir(), "current dangles: %s" % os.readlink(str(link))
    assert (target / "MANIFEST").is_file() and (target / "INSTALLED.sh").is_file()
    return target.name


def _release_files_intact(home, rid):
    rel = h.mu(home) / "releases" / rid
    for digest, path in layout.read_manifest(rel / "MANIFEST"):
        if path.startswith(".mu2edaq/releases/"):
            assert h.sha256_file(home / path) == digest, path


def _new_release(home, old):
    news = [d for d in h.release_dirs(home) if d != old and not d.endswith(".tmp") and
            not (h.mu(home) / "releases" / d).is_symlink()]
    assert len(news) <= 1, news
    return news[0] if news else None


def _converge(home, tmp_path, version):
    r = h.install(home, tmp_path, version=version)
    assert r.rc == 0, r
    v = h.run_df(home, ["verify", "--json"], tmp_path)
    assert v.rc == 0 and v.json["clean"], v
    rel = h.mu(home) / "releases"
    leftovers = [p.name for p in rel.iterdir() if p.name.endswith(".tmp") or p.is_symlink()]
    assert leftovers == []
    assert not (h.mu(home) / "state" / "install.lock").exists()
    assert h.current_id(home).startswith(version + "-")


@pytest.mark.parametrize("checkpoint", h.CHECKPOINTS)
def test_upgrade_killed_at(tmp_path, a4repo, checkpoint):
    home = h.new_home(tmp_path)
    h.clone_into(a4repo.path, home, "v0.9.0")
    assert h.install(home, tmp_path).rc == 0
    old = h.current_id(home)
    old_rel = h.mu(home) / "releases" / old
    _killed_install(home, tmp_path, "v0.9.1", checkpoint)
    cur = _assert_current_sane(home)
    new = _new_release(home, old)
    if checkpoint in AFTER_SWAP:
        assert cur == new and new is not None and new.startswith("v0.9.1-")
    else:
        assert cur == old
        _release_files_intact(home, old)
    for name, dest in h.STUB_MAP:
        allowed = {(old_rel / "home" / name).read_bytes()}
        if new:
            allowed.add((h.mu(home) / "releases" / new / "home" / name).read_bytes())
        assert (home / dest).read_bytes() in allowed, dest
    _converge(home, tmp_path, "v0.9.1")


@pytest.mark.parametrize("checkpoint", h.CHECKPOINTS)
def test_first_install_killed_at(tmp_path, a4repo, checkpoint):
    home = h.new_home(tmp_path)
    originals = {}
    for name, src in LEGACY:
        originals[name] = (h.LEGACY / src).read_bytes()
        (home / name).write_bytes(originals[name])
    h.clone_into(a4repo.path, home, "v0.9.0")
    _killed_install(home, tmp_path, "v0.9.0", checkpoint)
    cur = _assert_current_sane(home)
    new = _new_release(home, None)
    if checkpoint in AFTER_SWAP:
        assert cur == new and new is not None
    else:
        assert cur is None
    for name, data in originals.items():
        now = (home / name).read_bytes()
        if now == data:
            continue
        # Replaced: by the new release's stub, and the original is in a backup.
        assert new is not None
        assert now == h.stub_bytes(h.mu(home) / "releases" / new, name)
        copies = [h.mu(home) / "backups" / b / name for b in h.backups(home)]
        assert any(c.is_file() and c.read_bytes() == data for c in copies), name
    _converge(home, tmp_path, "v0.9.0")
    r = h.run_df(home, ["uninstall", "--restore", "latest", "--yes", "--json"], tmp_path)
    assert r.rc == 0, r
    for name, data in originals.items():
        assert (home / name).read_bytes() == data, name
