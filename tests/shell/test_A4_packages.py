"""Stream A4: the packages step (INTERFACES 12) against local git repositories and local
tarballs; no network.

Tools: a pinned tarball is downloaded (the curl shim serves https URLs from SHIM_CURL_URL_MAP),
sha256-verified, unpacked into ~/.local/opt/<name>-<version>/ and linked into ~/.local/bin; a
wrong checksum fails without installing anything; the user's own ~/.local/bin copy is never
replaced; TBD pins and other platforms are skipped. Packages: clone at the pinned ref,
install_cmd then post_install from the checkout, ref "-" skipped, a failing package is a
warning (exit 1) and does not stop the others, a rerun at the same ref does nothing.
"""

import hashlib
import io
import os
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

pytestmark = pytest.mark.shell

URL = "https://downloads.example.invalid/"


def _tarball(path, members):
    """Write a .tar.gz with {name: (bytes, mode)} members."""
    with tarfile.open(str(path), "w:gz") as tar:
        for name, (data, mode) in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tool_script(name, version):
    return ("#!/bin/sh\necho '%s version %s (A4 fake)'\n" % (name, version)).encode()


def _package_repo(root, name, install_sh, extra=None):
    repo = root / name
    repo.mkdir(parents=True)
    h.git(repo, "init", "-q")
    (repo / "install.sh").write_text(install_sh)
    os.chmod(str(repo / "install.sh"), 0o755)
    (repo / "status.sh").write_text("#!/bin/sh\n[ -f \"$HOME/%s.installs\" ]\n" % name)
    os.chmod(str(repo / "status.sh"), 0o755)
    for rel, text in (extra or {}).items():
        (repo / rel).write_text(text)
    h.git(repo, "add", "-A")
    h.git(repo, "commit", "-q", "-m", "init")
    h.git(repo, "tag", "-a", "t01.00.00", "-m", "t01.00.00")
    # A later commit that must not be installed (the ref is the tag).
    (repo / "install.sh").write_text("#!/bin/sh\necho WRONG-REF >> \"$HOME/%s.installs\"\n" % name)
    h.git(repo, "commit", "-q", "-am", "after the tag")
    return repo


@pytest.fixture
def world(tmp_path):
    """A release whose tools.tsv/packages.tsv point at local tarballs and repositories."""
    dl = tmp_path / "downloads"
    dl.mkdir()
    sha_gh = _tarball(dl / "fakegh.tar.gz", {
        "fakegh_2.50.0_linux_amd64/bin/fakegh": (_tool_script("fakegh", "2.50.0"), 0o755),
        "fakegh_2.50.0_linux_amd64/LICENSE": (b"fake\n", 0o644)})
    _tarball(dl / "fakebad.tar.gz", {"fakebad/bin/fakebad": (_tool_script("fakebad", "1.0.0"), 0o755)})
    sha_uv = _tarball(dl / "fakeuv.tar.gz", {"fakeuv-x86_64/fakeuv": (_tool_script("fakeuv", "0.5.0"), 0o755)})
    urlmap = tmp_path / "urlmap.tsv"
    urlmap.write_text("".join("%s%s.tar.gz\t%s\t0\n" % (URL, n, dl / (n + ".tar.gz"))
                              for n in ("fakegh", "fakebad", "fakeuv")))
    tools = "".join("\t".join(row) + "\n" for row in sorted([
        ("fakebad", "0", "1.0", "tarball", "1.0.0", URL + "fakebad.tar.gz", "0" * 64, "fakebad/bin/fakebad"),
        ("fakegh", "0", "2.40", "tarball", "2.50.0", URL + "fakegh.tar.gz", sha_gh,
         "fakegh_2.50.0_linux_amd64/bin/fakegh"),
        ("faketbd", "0", "-", "tarball", "-", "-", "-", "-"),
        ("fakeuv", "0", "0.4", "tarball", "0.5.0", URL + "fakeuv.tar.gz", sha_uv, "fakeuv-x86_64/fakeuv"),
        ("nosuchtool-a4", "1", "-", "none", "-", "-", "-", "-"),
        ("sh", "1", "-", "none", "-", "-", "-", "-"),
    ]))
    repos = tmp_path / "pkgrepos"
    a = _package_repo(repos, "pkgA", "#!/bin/sh\necho run >> \"$HOME/pkgA.installs\"\n"
                      "mkdir -p \"$HOME/bin\" && printf '#!/bin/sh\\necho pkga\\n' > \"$HOME/bin/pkga\" && "
                      "chmod 755 \"$HOME/bin/pkga\"\n", extra={"config.yaml": "inventory: fake\n"})
    b = _package_repo(repos, "pkgB", "#!/bin/sh\necho failing >&2\nexit 3\n")
    packages = "".join("\t".join(row) + "\n" for row in (
        ("pkgA", "file://" + str(a), "t01.00.00", "./install.sh",
         'mkdir -p "$HOME/.config/pkgA" && cp config.yaml "$HOME/.config/pkgA/config.yaml"', "./status.sh"),
        ("pkgB", "file://" + str(b), "t01.00.00", "./install.sh", "-", "-"),
        ("pkgC", "https://github.com/Mu2e/not-released.git", "-", "./install.sh", "-", "-"),
    ))
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", tools_tsv=tools, packages_tsv=packages)
    home = h.new_home(tmp_path)
    user_bin = home / ".local" / "bin"
    user_bin.mkdir(parents=True)
    (user_bin / "fakeuv").write_bytes(_tool_script("fakeuv", "0.6.0"))
    os.chmod(str(user_bin / "fakeuv"), 0o755)
    h.clone_into(repo.path, home, "v0.9.0")
    env = {"SHIM_CURL_URL_MAP": str(urlmap), "DF_PLATFORM": "linux-x86_64"}
    return home, env


def _by_name(items):
    return {item["name"]: item for item in items}


def test_packages_step_installs_tools_and_packages(tmp_path, world):
    home, env = world
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json"],
                 tmp_path, env=env)
    assert r.rc == 1, r  # pkgB failed, fakebad mismatched, a required tool is missing: warnings
    assert r.json["changed"] is True and h.current_id(home)
    pk = r.json["packages"]
    assert pk["ran"] is True and pk["ok"] is False
    tools = _by_name(pk["tools"])
    assert tools["fakegh"]["status"] == "installed" and tools["fakegh"]["version"] == "2.50.0"
    assert tools["fakebad"]["status"] == "failed" and "sha256 mismatch" in tools["fakebad"]["detail"]
    assert tools["fakeuv"]["status"] == "user" and tools["fakeuv"]["version"] == "0.6.0"
    assert tools["faketbd"]["status"] == "not-pinned"
    assert tools["nosuchtool-a4"]["status"] == "missing" and tools["sh"]["status"] == "system"
    opt = home / ".local" / "opt" / "fakegh-2.50.0"
    link = home / ".local" / "bin" / "fakegh"
    assert os.readlink(str(link)) == str(opt / "fakegh_2.50.0_linux_amd64" / "bin" / "fakegh")
    assert (opt / "fakegh_2.50.0_linux_amd64" / "LICENSE").is_file()
    assert not (home / ".local" / "opt" / "fakebad-1.0.0").exists() and not (home / ".local" / "bin" / "fakebad").exists()
    assert (home / ".local" / "bin" / "fakeuv").read_bytes() == _tool_script("fakeuv", "0.6.0")
    assert not [p for p in (home / ".local" / "opt").iterdir() if p.name.startswith(".")]
    pkgs = _by_name(pk["packages"])
    assert pkgs["pkgA"]["status"] == "installed" and pkgs["pkgB"]["status"] == "failed"
    assert pkgs["pkgC"]["status"] == "skipped"
    checkout = h.mu(home) / "packages" / "pkgA"
    tag_commit = h.git(checkout, "rev-parse", "t01.00.00^{commit}").strip()
    assert h.git(checkout, "rev-parse", "HEAD").strip() == tag_commit == pkgs["pkgA"]["commit"]
    assert (home / "pkgA.installs").read_text() == "run\n"
    assert (home / ".config" / "pkgA" / "config.yaml").read_text() == "inventory: fake\n"
    marker = (h.mu(home) / "packages" / "pkgA.installed").read_text()
    assert "ref=t01.00.00\n" in marker and "commit=%s\n" % tag_commit in marker
    assert not (h.mu(home) / "packages" / "pkgB.installed").exists()
    assert not (h.mu(home) / "packages" / "pkgC").exists()
    assert any("pkgB" in w for w in r.json["warnings"])
    # A rerun at the same ref changes nothing; status sees the packages.
    again = h.run_df(home, ["install", "--packages-only", "--json"], tmp_path, env=env)
    assert again.rc == 1, again
    pkgs = _by_name(again.json["packages"]["packages"])
    tools = _by_name(again.json["packages"]["tools"])
    assert pkgs["pkgA"]["status"] == "up-to-date" and tools["fakegh"]["status"] == "managed"
    assert (home / "pkgA.installs").read_text() == "run\n"
    st = h.run_df(home, ["status", "--json", "--no-network"], tmp_path, env=env)
    sp = _by_name(st.json["packages"]["packages"])
    assert sp["pkgA"]["at_ref"] is True and sp["pkgA"]["rc"] == 0 and sp["pkgA"]["installed_commit"] == tag_commit
    assert sp["pkgA"]["status"] == "clean" and sp["pkgA"]["present"] is True
    assert sp["pkgB"]["status"] == "not-installed" and sp["pkgC"]["status"] == "not-released"
    assert sp["pkgC"]["ref"] is None
    st_tools = _by_name(st.json["packages"]["tools"])
    assert st_tools["fakegh"]["managed"] is True and st_tools["fakegh"]["ok"] is True
    assert st_tools["fakegh"]["found"] is True and st_tools["nosuchtool-a4"]["found"] is False
    assert st_tools["nosuchtool-a4"]["ok"] is None
    codes = {i["code"] for i in st.json["issues"]}
    assert "W_TOOL_MISSING" in codes  # pkgB has a ref but no checkout


def test_packages_step_without_network_and_on_other_platforms(tmp_path, world):
    home, env = world
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json",
                        "--no-network"], tmp_path, env=env)
    tools = _by_name(r.json["packages"]["tools"])
    assert tools["fakegh"]["status"] == "skipped" and not (home / ".local" / "bin" / "fakegh").exists()
    pkgs = _by_name(r.json["packages"]["packages"])
    assert pkgs["pkgA"]["status"] == "installed"  # file:// repositories are local
    env2 = dict(env, DF_PLATFORM="linux-aarch64")
    r = h.run_df(home, ["install", "--packages-only", "--json"], tmp_path, env=env2)
    tools = _by_name(r.json["packages"]["tools"])
    assert tools["fakegh"]["status"] == "unsupported-platform" and "linux-aarch64" in tools["fakegh"]["detail"]
    assert not (home / ".local" / "opt" / "fakegh-2.50.0").exists()


def test_no_packages_skips_the_step(tmp_path, world):
    home, env = world
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json",
                        "--no-packages"], tmp_path, env=env)
    assert r.rc == 0 and r.json["packages"] is None, r
    assert not (h.mu(home) / "packages").exists() and not (home / ".local" / "opt").exists()
