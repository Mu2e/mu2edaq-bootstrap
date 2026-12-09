"""Stream A5: runtime/libexec/mu2edaq-integrity (INTERFACES 7 and 9.1, contract 1.1).

The MANIFEST check: missing, modified and unexpected files (including a shadowing ~/.tcshrc),
compared against the harness's reference implementation (helpers.layout.check_manifest); the
never-scanned paths are never read (FIFOs prove it: reading one would hang); a corrupt or
missing MANIFEST and a missing release exit 4; --json, --home, --release; the shasum fallback.
"""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402

layout = a5.layout
pytestmark = pytest.mark.shell

STUB_TEXT = "# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/\n"


@pytest.fixture
def home(tmp_path):
    """An installed home with a (fake) .bashrc stub covered by the MANIFEST, so drift of a stub
    can be tested whether or not stream A1's real stubs exist in this tree."""
    h = a5.a5_home(tmp_path, version="v1.0.0", stubs=True)
    rel = layout.current_release(h)
    if not (h / ".bashrc").exists():
        (rel / "home").mkdir(exist_ok=True)
        (rel / "home" / "bashrc").write_text(STUB_TEXT)
        (h / ".bashrc").write_text(STUB_TEXT)
        layout.write_manifest(h, rel)
    return h


def integrity(home, *args, shell=None, env=None, timeout=60):
    e = a5.helper_env(home, home.parent / "shim.log", tmpdir=home.parent / "tmpdir")
    e.update(env or {})
    # The installed copy, as the tail runs it (through the current symlink).
    script = home / ".mu2edaq" / "current" / "libexec" / "mu2edaq-integrity"
    return a5.run(list(shell or []) + [script] + list(args), e, timeout=timeout)


def lines(res):
    return [tuple(l.split(" ", 1)) for l in res.stdout.splitlines()]


def oracle(home):
    return [(s, p) for s, p in layout.check_manifest(home)]


def rel_of(home):
    return layout.current_release(home)


def relpath(home, path):
    return Path(path).resolve().relative_to(home.resolve()).as_posix()


# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("shell", a5.POSIX_SHELLS, ids=a5.POSIX_IDS)
def test_clean(home, shell):
    res = integrity(home, shell=shell[1])
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert not list((home.parent / "tmpdir").iterdir())
    res = integrity(home, "--json", shell=shell[1])
    doc = json.loads(res.stdout)
    assert res.returncode == 0 and res.stderr == ""
    assert doc["schema"] == "mu2edaq-dotfiles/integrity/1"
    assert doc["status"] == "clean" and doc["clean"] is True and doc["files"] == []
    assert doc["counts"] == {"missing": 0, "modified": 0, "unexpected": 0}
    assert doc["release_id"] == rel_of(home).name
    assert doc["home"] == str(home.resolve()) and doc["release"] == str(rel_of(home))


@pytest.mark.parametrize("shell", a5.POSIX_SHELLS, ids=a5.POSIX_IDS)
def test_drift_matches_the_reference(home, shell):
    rel = rel_of(home)
    (home / ".bashrc").write_text(STUB_TEXT + "alias x=y\n")                       # modified stub
    (rel / "lib" / "emit.sh").write_text("broken\n")                               # modified file
    (rel / "generated" / "README").unlink()                                        # missing
    (rel / "INSTALLED.sh").unlink()                                                # missing (covered)
    for d in ("sh.d", "csh.d", "functions.d", "host.d", "account.d", "init", "lib", "libexec", "bin"):
        (rel / d).mkdir(exist_ok=True)
        (rel / d / "99-extra").write_text("x\n")                                   # unexpected
    os.symlink("/etc/passwd", str(rel / "libexec" / "evil-link"))                  # unexpected link
    (home / ".tcshrc").write_text("echo shadow\n")                                 # shadows .cshrc
    res = integrity(home, shell=shell[1])
    assert res.returncode == 1, res.stderr
    assert res.stderr == ""
    got = lines(res)
    want = oracle(home) + [("unexpected", relpath(home, rel) + "/libexec/evil-link")]
    assert sorted(got) == sorted(set(want))
    assert got == sorted(got, key=lambda sp: (sp[1].encode(), sp[0]))           # sorted by path
    assert ("modified", ".bashrc") in got and ("unexpected", ".tcshrc") in got
    doc = json.loads(integrity(home, "--json", shell=shell[1]).stdout)
    assert doc["status"] == "drift" and doc["clean"] is False
    assert doc["counts"] == {"missing": 2, "modified": 2, "unexpected": 11}
    assert [(f["status"], f["path"]) for f in doc["files"]] == got


def test_never_scanned_paths_are_never_read(home):
    """Files under local/ state/ gnupg/ backups/ packages/, secrets.env, dotfiles.env and *.local
    are not reported, and are not opened even when the MANIFEST names them (FIFOs would hang)."""
    mu = home / ".mu2edaq"
    rel = rel_of(home)
    for d in ("local", "state", "gnupg", "backups", "packages"):
        (mu / d).mkdir(exist_ok=True)
        (mu / d / "file").write_text("x\n")
        os.mkfifo(str(mu / d / "fifo"))
    for name in ("secrets.env", "dotfiles.env"):
        os.mkfifo(str(mu / name))
    gl = home / ".gitconfig.local"     # the installed home already has it (INTERFACES 2): replace it
    if gl.exists() or gl.is_symlink():
        gl.unlink()
    os.mkfifo(str(gl))
    (rel / "lib" / "site.local").write_text("x\n")
    manifest = rel / "MANIFEST"
    extra = ["%s  %s" % ("0" * 64, p) for p in (
        ".mu2edaq/secrets.env", ".mu2edaq/dotfiles.env", ".mu2edaq/local/fifo", ".mu2edaq/state/fifo",
        ".mu2edaq/gnupg/fifo", ".mu2edaq/backups/fifo", ".mu2edaq/packages/fifo", ".gitconfig.local",
        relpath(home, rel) + "/lib/site.local")]
    entries = manifest.read_text().splitlines() + extra
    entries.sort(key=lambda l: l[66:].encode())
    manifest.write_text("\n".join(entries) + "\n")
    layout.set_manifest_sha256(rel)
    res = integrity(home, timeout=20)
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


def test_special_files_in_place_of_managed_files(home):
    rel = rel_of(home)
    target = rel / "lib" / "emit.sh"
    target.unlink()
    os.mkfifo(str(target))                         # a FIFO: missing, never opened
    d = rel / "lib" / "core.sh"
    d.unlink()
    d.mkdir()                                       # a directory: missing
    res = integrity(home, timeout=20)
    assert res.returncode == 1
    assert lines(res) == [("missing", relpath(home, rel) + "/lib/core.sh"),
                          ("missing", relpath(home, rel) + "/lib/emit.sh")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads unreadable files")
def test_unreadable_file_is_missing(home):
    rel = rel_of(home)
    target = rel / "lib" / "emit.sh"
    os.chmod(str(target), 0)
    try:
        res = integrity(home)
    finally:
        os.chmod(str(target), 0o644)
    assert res.returncode == 1 and lines(res) == [("missing", relpath(home, rel) + "/lib/emit.sh")]


def test_symlinked_stub_with_the_same_content_is_clean(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text((home / ".bashrc").read_text())
    (home / ".bashrc").unlink()
    os.symlink(str(elsewhere), str(home / ".bashrc"))
    assert integrity(home).returncode == 0


# ---------------------------------------------------------------------------------------------
# Nothing to check against: exit 4
# ---------------------------------------------------------------------------------------------
def test_manifest_missing(home):
    (rel_of(home) / "MANIFEST").unlink()
    res = integrity(home)
    assert res.returncode == 4 and res.stdout == ""
    assert "manifest missing: run mu2edaq-dotfiles repair" in res.stderr
    doc = json.loads(integrity(home, "--json").stdout)
    assert doc["status"] == "manifest-missing" and doc["clean"] is False and doc["files"] == []


@pytest.mark.parametrize("bad", [
    "%s  .bashrc" % ("0" * 63),                    # short hash
    "%s .bashrc" % ("0" * 64),                     # one space
    "%s  .bashrc" % ("G" * 64),                    # not hex
    "%s  /etc/passwd" % ("0" * 64),                # absolute
    "%s  .mu2edaq/../../x" % ("0" * 64),           # parent directory
    "%s  .mu2edaq//x" % ("0" * 64),                # empty component
    "%s  .ma ny" % ("0" * 64),                     # outside the charset
    "%s  ./.bashrc" % ("0" * 64),                  # "." component
])
def test_manifest_corrupt(home, bad):
    manifest = rel_of(home) / "MANIFEST"
    manifest.write_text(manifest.read_text() + bad + "\n")
    res = integrity(home)
    assert res.returncode == 4 and res.stdout == "" and "manifest corrupt" in res.stderr
    assert json.loads(integrity(home, "--json").stdout)["status"] == "manifest-corrupt"


def test_no_release(home):
    rel = rel_of(home)
    link = home / ".mu2edaq" / "current"
    link.unlink()
    os.symlink("releases/does-not-exist", str(link))
    argv = [rel / "libexec" / "mu2edaq-integrity"]
    env = a5.helper_env(home, home.parent / "shim.log")
    res = a5.run(argv, env)
    assert res.returncode == 4 and "no release" in res.stderr
    doc = json.loads(a5.run(argv + ["--json"], env).stdout)
    assert doc["status"] == "no-release" and doc["release"] is None and doc["release_id"] is None


def test_release_outside_home(home, tmp_path):
    outside = tmp_path / "outside"
    shutil.copytree(str(rel_of(home)), str(outside))
    res = integrity(home, "--release", str(outside))
    assert res.returncode == 4 and "not inside the home" in res.stderr


# ---------------------------------------------------------------------------------------------
# Options
# ---------------------------------------------------------------------------------------------
def test_home_and_release_options(home, tmp_path):
    rel = rel_of(home)
    env = a5.helper_env(tmp_path / "elsewhere", tmp_path / "shim.log", HOME=None)
    script = a5.LIBEXEC / "mu2edaq-integrity"
    res = a5.run([script, "--home", str(home)], env)
    assert (res.returncode, res.stdout) == (0, ""), res.stderr
    (home / ".bashrc").write_text("changed\n")
    res = a5.run([script, "--home=%s" % home], env)
    assert res.returncode == 1 and lines(res) == [("modified", ".bashrc")]
    # A second release becomes current; --release checks the old one against its own MANIFEST.
    layout.make_installed_home(tmp_path, a5.REPO, release_id="second")
    a5.strip_stubs(home)
    (home / ".bashrc").write_text(STUB_TEXT)
    a5.set_installed(home, "v1.1.0")
    (rel / "lib" / "core.sh").write_text("old release drifted\n")
    assert a5.run([script, "--home", str(home)], env).returncode == 0
    res = a5.run([script, "--home", str(home), "--release", str(rel)], env)
    assert res.returncode == 1
    assert ("modified", relpath(home, rel) + "/lib/core.sh") in lines(res)


def test_shasum_fallback(home, tmp_path):
    """Without sha256sum the check uses "shasum -a 256"."""
    shasum = shutil.which("shasum", path=os.environ.get("PATH", "") + ":/usr/bin:/bin")
    if not shasum:
        pytest.skip("shasum is not installed")
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("sh", "awk", "find", "sort", "cat", "rm", "mktemp", "perl"):
        found = shutil.which(name, path="/usr/bin:/bin")
        if found:
            os.symlink(found, str(tools / name))
    os.symlink(shasum, str(tools / "shasum"))
    assert not (tools / "sha256sum").exists()
    (home / ".bashrc").write_text("changed\n")
    env = a5.helper_env(home, tmp_path / "shim.log", PATH=str(tools))
    res = a5.run([str(tools / "sh"), rel_of(home) / "libexec" / "mu2edaq-integrity"], env)
    assert res.returncode == 1 and lines(res) == [("modified", ".bashrc")], res.stderr


def test_command_line(home):
    for args in (["--bogus"], ["--home"], ["--release"], ["extra"]):
        res = integrity(home, *args)
        assert res.returncode == 2 and "usage:" in res.stderr and res.stdout == "", args
    res = integrity(home, "--help")
    assert res.returncode == 0 and res.stdout.startswith("usage: mu2edaq-integrity")
    res = integrity(home, "--version")
    assert (res.returncode, res.stdout) == (0, "mu2edaq-integrity v1.0.0\n")
