"""Self-tests of tests/helpers/layout.make_installed_home and the MANIFEST helpers (stream E).

A dummy repository (runtime/, home/, ssh/, config/, keys/, VERSION) is generated per test, so
the harness is proven independently of what the runtime streams have landed; one test also runs
against the real repository, whatever exists there now.
"""

import hashlib
import json
import os
import re
import stat
import subprocess

import pytest

from helpers import layout
from helpers.layout import STUB_HEADER, check_manifest, make_installed_home, read_manifest, run_shell

DUMMY_FILES = {
    "VERSION": "9.9.9\n",
    "runtime/init/bash.sh.in": (
        "# dummy driver (bash)\n_mu2edaq_rt='@RT@'\n_mu2edaq_home='@HOME@'\n"
        "for _f in \"$_mu2edaq_rt\"/sh.d/[01][0-9]-*.sh; do [ -r \"$_f\" ] && . \"$_f\"; done\nunset _f\n"),
    "runtime/init/sh.sh.in": (
        "# dummy driver (sh)\n_mu2edaq_rt='@RT@'\n"
        "for _f in \"$_mu2edaq_rt\"/sh.d/[01][0-9]-*.sh; do [ -r \"$_f\" ] && . \"$_f\"; done\nunset _f\n"),
    "runtime/init/csh.csh.in": "set _mu2edaq_rt='@RT@'\nsource \"${_mu2edaq_rt}/csh.d/10-dummy.csh\"\n",
    "runtime/sh.d/10-dummy.sh": 'DUMMY_FRAG="from-$_mu2edaq_rt"\nexport DUMMY_FRAG\n',
    "runtime/csh.d/10-dummy.csh": 'setenv DUMMY_FRAG "from-${_mu2edaq_rt}"\n',
    "runtime/lib/core.sh": "df_dummy() { :; }\n",
    "runtime/libexec/mu2edaq-hello": "#!/bin/sh\necho hello-from-libexec\n",
    "runtime/generated/ssh-classes.tsv": "# class fragments\nmc2 10-base 20-mc2\nmc1 10-base.conf 30-mc1\n",
    "runtime/.DS_Store": "junk",
    "runtime/sh.d/10-dummy.sh~": "editor backup",
    "home/bashrc": STUB_HEADER + "\n# home=@HOME@\n[ -r \"$HOME/.mu2edaq/current/init/bash.sh\" ] && "
                   ". \"$HOME/.mu2edaq/current/init/bash.sh\"\n",
    "home/bash_profile": STUB_HEADER + "\n[ -f ~/.bashrc ] && . ~/.bashrc\n",
    "home/profile": STUB_HEADER + "\n. \"$HOME/.mu2edaq/current/init/sh.sh\"\n",
    "home/cshrc": STUB_HEADER + "\nif ( -r \"$home/.mu2edaq/current/init/csh.csh\" ) "
                  "source \"$home/.mu2edaq/current/init/csh.csh\"\n",
    "home/gitconfig.in": STUB_HEADER + "\n[include]\n\tpath = @HOME@/.gitconfig.local\n",
    "home/ssh_config.in": STUB_HEADER + "\nInclude @HOME@/.mu2edaq/current/ssh/config\n",
    "ssh/config.d/10-base.conf": "# base\nHost *\n  ServerAliveInterval 60\n",
    "ssh/config.d/20-mc2.conf": "# mc2\nHost mu2e-*\n  GSSAPIDelegateCredentials no\n",
    "ssh/config.d/30-mc1.conf": "# mc1\nHost mu2e-mc1-*\n  ProxyJump g2gateway01.fnal.gov\n",
    "config/release-signers.fpr": "# pinned\nB94450DBD9531A10F22952440C158B13A02A4BF4\n",
    "keys/release-signers.asc": "-----BEGIN PGP PUBLIC KEY BLOCK-----\nfake\n-----END PGP PUBLIC KEY BLOCK-----\n",
}


def write_tree(root, files, executable=("runtime/libexec/mu2edaq-hello",)):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(str(path), 0o755 if rel in executable else 0o644)
    return root


@pytest.fixture
def dummy_repo(tmp_path):
    """A complete dummy repository tree with a working runtime, stubs and ssh fragments."""
    return write_tree(tmp_path / "repo", DUMMY_FILES)


def mode(path):
    return stat.S_IMODE(os.lstat(str(path)).st_mode)


# --- structure -----------------------------------------------------------------------------------

def test_layout_from_dummy_runtime(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    rel = home / ".mu2edaq" / "releases" / "test"
    assert home == (tmp_path / "home" / "mu2etest").resolve()
    assert os.readlink(str(home / ".mu2edaq" / "current")) == "releases/test"
    assert (home / ".mu2edaq" / "current").resolve() == rel.resolve()
    for d, m in ((home / ".mu2edaq", 0o750), (home / ".mu2edaq/state", 0o750), (home / ".mu2edaq/local", 0o750),
                 (rel, 0o755), (home / ".ssh", 0o700)):
        assert mode(d) == m, d
    # runtime copied, init rendered, .in removed, debris skipped, exec bit kept
    assert sorted(p.name for p in (rel / "init").iterdir()) == ["bash.sh", "csh.csh", "sh.sh"]
    bash_sh = (rel / "init" / "bash.sh").read_text()
    assert "_mu2edaq_rt='%s'" % rel in bash_sh and "_mu2edaq_home='%s'" % home in bash_sh
    assert "@RT@" not in bash_sh and "@HOME@" not in bash_sh
    assert not (rel / ".DS_Store").exists() and not (rel / "sh.d" / "10-dummy.sh~").exists()
    assert mode(rel / "libexec" / "mu2edaq-hello") == 0o755
    assert mode(rel / "sh.d" / "10-dummy.sh") == 0o644
    # stubs as dotfiles, rendered; release home/ holds the same bytes
    for src, dest in (("bashrc", ".bashrc"), ("bash_profile", ".bash_profile"), ("profile", ".profile"),
                      ("cshrc", ".cshrc"), ("gitconfig", ".gitconfig"), ("ssh_config", ".ssh/config")):
        installed = (home / dest).read_bytes()
        assert installed == (rel / "home" / src).read_bytes(), dest
        assert installed.startswith(STUB_HEADER.encode())
        assert b"@HOME@" not in installed and b"@RT@" not in installed
        assert mode(home / dest) == (0o600 if dest == ".ssh/config" else 0o644)
        assert not os.path.islink(str(home / dest))
    assert "# home=%s\n" % home in (home / ".bashrc").read_text()
    assert "Include %s/.mu2edaq/current/ssh/config" % home in (home / ".ssh/config").read_text()
    assert not (home / ".bash_logout").exists(), "only stubs present in home/ are installed"
    # companions created empty
    assert (home / ".gitconfig.local").read_text() == "" and mode(home / ".gitconfig.local") == 0o644
    assert (home / ".ssh/config.local").read_text() == "" and mode(home / ".ssh/config.local") == 0o600
    # ssh/config = fragments of ssh class mc2, in order
    assert (rel / "ssh" / "config").read_text() == (
        DUMMY_FILES["ssh/config.d/10-base.conf"] + DUMMY_FILES["ssh/config.d/20-mc2.conf"])
    # trust material
    assert (rel / "trust" / "signers.fpr").read_text() == DUMMY_FILES["config/release-signers.fpr"]
    assert (rel / "trust" / "release-signers.asc").read_text() == DUMMY_FILES["keys/release-signers.asc"]


def test_existing_home_content_is_preserved(dummy_repo, tmp_path):
    home = tmp_path / "home" / "mu2etest"
    (home / ".mu2edaq" / "local").mkdir(parents=True)
    (home / ".mu2edaq" / "local" / "env.sh").write_text("MINE=1\n")
    (home / ".gitconfig.local").write_text("[user]\n")
    (home / "notes.txt").write_text("keep me\n")
    make_installed_home(tmp_path, dummy_repo)
    assert (home / ".mu2edaq" / "local" / "env.sh").read_text() == "MINE=1\n"
    assert (home / ".gitconfig.local").read_text() == "[user]\n", "companions only if absent"
    assert (home / "notes.txt").read_text() == "keep me\n"


def test_second_release_swaps_current_and_keeps_the_first(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo, release_id="v9.9.8-20261201T000000Z")
    (dummy_repo / "runtime" / "sh.d" / "10-dummy.sh").write_text('DUMMY_FRAG=second\nexport DUMMY_FRAG\n')
    again = make_installed_home(tmp_path, dummy_repo, release_id="v9.9.9-20261208T000000Z")
    assert again == home
    releases = home / ".mu2edaq" / "releases"
    assert sorted(p.name for p in releases.iterdir()) == ["v9.9.8-20261201T000000Z", "v9.9.9-20261208T000000Z"]
    assert os.readlink(str(home / ".mu2edaq" / "current")) == "releases/v9.9.9-20261208T000000Z"
    assert "second" in (home / ".mu2edaq/current/sh.d/10-dummy.sh").read_text()
    assert "second" not in (releases / "v9.9.8-20261201T000000Z" / "sh.d" / "10-dummy.sh").read_text()
    # rebuilding the same id replaces it, and no staging debris remains
    (dummy_repo / "runtime" / "sh.d" / "10-dummy.sh").write_text('DUMMY_FRAG=third\nexport DUMMY_FRAG\n')
    make_installed_home(tmp_path, dummy_repo, release_id="v9.9.9-20261208T000000Z")
    assert "third" in (home / ".mu2edaq/current/sh.d/10-dummy.sh").read_text()
    assert not [p for p in (home / ".mu2edaq").rglob("*") if p.name.endswith((".tmp", ".tmp-harness"))]
    assert check_manifest(home) == []


@pytest.mark.parametrize("variant", ["absent", "empty-dirs", "home-only", "runtime-only"])
def test_partial_or_absent_runtime(tmp_path, variant):
    repo = tmp_path / "repo"
    files = {"VERSION": "0.0.0\n"}
    if variant in ("home-only",):
        files.update({k: v for k, v in DUMMY_FILES.items() if k.startswith("home/")})
    if variant == "runtime-only":
        files.update({k: v for k, v in DUMMY_FILES.items() if k.startswith("runtime/")})
    write_tree(repo, files)
    if variant == "empty-dirs":
        for d in ("runtime/sh.d", "runtime/csh.d", "runtime/init", "home", "ssh/config.d"):
            (repo / d).mkdir(parents=True)
    home = make_installed_home(tmp_path, repo)
    rel = home / ".mu2edaq" / "current"
    assert (rel / "MANIFEST").is_file() and (rel / "INSTALLED.json").is_file()
    assert not (rel / "ssh" / "config").exists()
    assert check_manifest(home) == []
    if variant == "home-only":
        assert (home / ".bashrc").is_file()
        # the stub's entry file is missing: what a "no-runtime" safe-mode test needs
        assert not (rel / "init" / "bash.sh").exists()


# --- MANIFEST --------------------------------------------------------------------------------------

def test_manifest_format_and_coverage(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    rel = home / ".mu2edaq" / "releases" / "test"
    text = (rel / "MANIFEST").read_text()
    lines = text.splitlines()
    assert text.endswith("\n")
    for line in lines:
        assert re.match(r"^[0-9a-f]{64}  [A-Za-z0-9._/@+-]+$", line), line
    paths = [line[66:] for line in lines]
    assert paths == sorted(paths, key=lambda p: p.encode()), "sorted by path, LC_ALL=C order"
    expected = {".bashrc", ".bash_profile", ".profile", ".cshrc", ".gitconfig", ".ssh/config"}
    for path in rel.rglob("*"):
        if path.is_file() and path.name not in ("MANIFEST", "INSTALLED.json"):  # contract 1.1, 9.1
            expected.add(str(path.relative_to(home)))
    assert set(paths) == expected
    assert ".mu2edaq/releases/test/INSTALLED.sh" in paths
    for digest, relpath in read_manifest(rel / "MANIFEST"):
        assert hashlib.sha256((home / relpath).read_bytes()).hexdigest() == digest, relpath


def test_manifest_verifies_with_sha256sum(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    for tool in (["sha256sum", "-c", "--quiet"], ["shasum", "-a", "256", "-c", "--quiet"]):
        try:
            proc = subprocess.run(tool + [".mu2edaq/current/MANIFEST"], cwd=str(home),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            continue
        assert proc.returncode == 0, proc.stdout.decode() + proc.stderr.decode()
        return
    pytest.skip("neither sha256sum nor shasum is installed")


def test_installed_files(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo, account="mu2eshift", release_id="v9.9.9-20261208T150405Z")
    rel = home / ".mu2edaq" / "current"
    doc = json.loads((rel / "INSTALLED.json").read_text())
    assert doc["schema"] == "mu2edaq-dotfiles/installed/1"
    assert set(doc) == {"schema", "manifest_sha256"} | {k.lower() for k in layout.INSTALLED_KEYS}
    assert doc["version"] == "v9.9.9" and doc["release_id"] == "v9.9.9-20261208T150405Z"
    assert doc["account"] == "mu2eshift" and doc["stub_api"] == "1" and doc["host_class"] == "mc2"
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", doc["installed_at"])
    manifest = (rel / "MANIFEST").read_text()
    assert "/INSTALLED.json" not in manifest and "/INSTALLED.sh" in manifest  # contract 1.1, 9.1
    assert doc["manifest_sha256"] == hashlib.sha256(manifest.encode()).hexdigest()
    r = run_shell("sh", home, '. "$HOME/.mu2edaq/current/INSTALLED.sh"; echo "$MU2EDAQ_DF_VERSION $MU2EDAQ_DF_STUB_API"')
    assert (r.rc, r.out) == (0, "v9.9.9 1\n")
    if layout.shell_path("tcsh"):
        r = run_shell("tcsh", home, 'source "$home/.mu2edaq/current/INSTALLED.csh"; echo "$MU2EDAQ_DF_ACCOUNT"')
        assert r.out.splitlines()[-1] == "mu2eshift"


def test_check_manifest_reports_drift(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    rel = home / ".mu2edaq" / "releases" / "test"
    assert check_manifest(home) == []
    (home / ".bashrc").write_text("hand edited\n")
    (rel / "sh.d" / "10-dummy.sh").unlink()
    (rel / "sh.d" / "50-stray.sh").write_text(":\n")
    (home / ".tcshrc").write_text("")
    (home / ".mu2edaq" / "local" / "env.sh").write_text("ignored\n")
    (home / ".mu2edaq" / "secrets.env").write_text("ignored\n")
    assert check_manifest(home) == [
        ("modified", ".bashrc"),
        ("missing", ".mu2edaq/releases/test/sh.d/10-dummy.sh"),
        ("unexpected", ".mu2edaq/releases/test/sh.d/50-stray.sh"),
        ("unexpected", ".tcshrc"),
    ]


def test_read_manifest_rejects_malformed(tmp_path):
    bad = tmp_path / "MANIFEST"
    bad.write_text("%s .bashrc\n" % ("0" * 64))  # one space
    with pytest.raises(ValueError):
        read_manifest(bad)


# --- validation ------------------------------------------------------------------------------------

def test_paths_outside_the_charset_are_refused(dummy_repo, tmp_path):
    (dummy_repo / "runtime" / "sh.d" / "bad name.sh").write_text(":\n")
    with pytest.raises(ValueError) as err:
        make_installed_home(tmp_path, dummy_repo)
    assert "charset" in str(err.value)


@pytest.mark.parametrize("release_id", ["", "a/b", "../x", "has space"])
def test_bad_release_ids(dummy_repo, tmp_path, release_id):
    with pytest.raises(ValueError):
        make_installed_home(tmp_path, dummy_repo, release_id=release_id)


def test_select_ssh_fragments(dummy_repo):
    names = lambda frags: [f.name for f in frags]  # noqa: E731
    assert names(layout.select_ssh_fragments(dummy_repo, "mc2")) == ["10-base.conf", "20-mc2.conf"]
    assert names(layout.select_ssh_fragments(dummy_repo, "mc1")) == ["10-base.conf", "30-mc1.conf"]
    assert layout.select_ssh_fragments(dummy_repo, "nosuchclass") == []
    (dummy_repo / "runtime" / "generated" / "ssh-classes.tsv").unlink()
    assert len(layout.select_ssh_fragments(dummy_repo, "mc2")) == 3


# --- shells run the rendered tree ---------------------------------------------------------------

@pytest.mark.parametrize("kind", ["bash", "sh", "posix", "dash"])
def test_sh_family_sources_the_rendered_driver(dummy_repo, tmp_path, kind):
    home = make_installed_home(tmp_path, dummy_repo)
    rel = home / ".mu2edaq" / "releases" / "test"
    r = run_shell(kind, home, '. "$HOME/.mu2edaq/current/init/sh.sh"; echo "$DUMMY_FRAG"')
    assert (r.rc, r.out, r.err) == (0, "from-%s\n" % rel, "")
    r = run_shell(kind, home, "mu2edaq-hello", env={"PATH": "%s/libexec:/usr/bin:/bin" % rel})
    assert r.out == "hello-from-libexec\n"


def test_interactive_bash_reads_the_bashrc_stub(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    r = run_shell("bash", home, 'echo "$DUMMY_FRAG"', interactive=True)
    assert r.rc == 0 and r.out.splitlines()[-1].startswith("from-" + str(home)), r


@pytest.mark.csh
def test_tcsh_sources_the_rendered_driver(dummy_repo, tmp_path):
    home = make_installed_home(tmp_path, dummy_repo)
    r = run_shell("tcsh", home, 'echo "$DUMMY_FRAG"')
    assert r.rc == 0, r
    assert r.out.splitlines()[-1] == "from-%s" % (home / ".mu2edaq" / "releases" / "test")


def test_real_repository(repo_root, tmp_path):
    """Whatever runtime/ and home/ hold right now must install and verify cleanly."""
    home = make_installed_home(tmp_path, repo_root)
    rel = home / ".mu2edaq" / "current"
    assert check_manifest(home) == []
    runtime = repo_root / "runtime"
    if runtime.is_dir():
        for src in layout._tree_files(runtime):
            sub = src.relative_to(runtime).as_posix()
            if sub.startswith("init/") and sub.endswith(".in"):
                sub = sub[:-3]
            assert (rel / sub).is_file(), sub
