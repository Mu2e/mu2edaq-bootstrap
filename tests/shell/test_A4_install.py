"""Stream A4: mu2edaq-dotfiles install (INTERFACES 8, 9.1, 9.2, 9.3, 11, 12, 13).

First install with an accepting and a rejecting verifier, MANIFEST/INSTALLED.* formats (checked
against the E harness oracle helpers.layout.check_manifest), idempotent reinstall, every
--on-drift policy, adoption of legacy material (secrets by name only, the controlroom block,
legacy classification), smoke tests that stop a broken release (exit 7), dev and dry-run
installs, trust pinning, and --home isolation. Everything runs in temporary homes with local
file:// repositories; the verifier is the contract stub in tests/fixtures/A4/.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = pytest.mark.shell

V091_EDITS = {
    "home/bashrc": (h.TREE / "home" / "bashrc").read_text() + "# fixture release 0.9.1\n",
    "config/release-signers.fpr": "# rotated list\n%s\n%s\n" % (h.TEST_FPR, h.OTHER_FPR),
}
SECRET_VALUES = ("sk-fake-a4-test-0000-value", "fake-a4-pw", "plainfakeA4")


@pytest.fixture(scope="module")
def a4repo(tmp_path_factory):
    repo = h.Repo(tmp_path_factory.mktemp("a4repo") / "repo")
    repo.release("0.9.0")
    repo.release("0.9.1", edits=V091_EDITS)
    return repo


def _home_with_clone(tmp_path, repo, tag="v0.9.0", legacy=()):
    home = h.new_home(tmp_path)
    for name, src in legacy:
        (home / name).write_bytes((h.LEGACY / src).read_bytes())
    h.clone_into(repo.path, home, tag)
    return home


def _release(home):
    return h.mu(home) / "releases" / h.current_id(home)


# ---------------------------------------------------------------------------------------------
# First install
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("shell", h.shells(), ids=[s[0] for s in h.shells()])
def test_first_install_accepting_verifier(tmp_path, a4repo, shell):
    home = _home_with_clone(tmp_path, a4repo, legacy=[(".bashrc", "bashrc.pristine")])
    vlog = tmp_path / "verify.log"
    r = h.install(home, tmp_path, shell=shell[1], env={"STUB_VERIFY_LOG": str(vlog)})
    assert r.rc == 0, r
    j = r.json
    assert j["schema"] == "mu2edaq-dotfiles/install/1" and j["ok"] is True and j["exit_code"] == 0
    assert j["changed"] is True and j["version"] == "v0.9.0" and j["verified"] is True
    assert j["commit"] == a4repo.commit_of("v0.9.0") and j["signer_fpr"] == h.TEST_FPR
    rid = h.current_id(home)
    assert rid == j["release_id"] and re.match(r"^v0\.9\.0-\d{8}T\d{6}Z$", rid)
    assert os.readlink(str(h.mu(home) / "current")) == "releases/" + rid
    assert h.release_dirs(home) == [rid]
    rel = h.mu(home) / "releases" / rid

    # The verifier was called per contract: CLONE TAG --pinned FILE [--keys FILE]...
    argv = vlog.read_text().split()[1:]
    assert argv[:3] == [str(home / ".mu2edaq" / "bootstrap"), "v0.9.0", "--pinned"]
    assert argv[4::2] == ["--keys"] * len(argv[4::2]) and len(argv[4::2]) >= 1

    # MANIFEST (9.1): the harness oracle finds nothing; sorted by path; coverage rules.
    assert layout.check_manifest(home) == []
    entries = layout.read_manifest(rel / "MANIFEST")
    paths = [p for _, p in entries]
    assert paths == sorted(paths, key=lambda p: p.encode())
    pre = ".mu2edaq/releases/%s/" % rid
    files = {pre + p.relative_to(rel).as_posix() for p in rel.rglob("*") if p.is_file()}
    assert files - set(paths) == {pre + "MANIFEST", pre + "INSTALLED.json"}
    for _, dest in h.STUB_MAP:
        assert dest in paths
    assert (rel / "MANIFEST").read_text().count("  ") == len(entries)

    # INSTALLED.* (9.2)
    ij = json.loads((rel / "INSTALLED.json").read_text())
    assert ij["schema"] == "mu2edaq-dotfiles/installed/1"
    assert ij["manifest_sha256"] == h.sha256_file(rel / "MANIFEST")
    assert (ij["version"], ij["commit"], ij["release_id"]) == ("v0.9.0", a4repo.commit_of("v0.9.0"), rid)
    assert (ij["account"], ij["host_class"], ij["stub_api"]) == ("mu2etest", "mc2", "1")
    assert ij["installed_by"] == "unknown@mu2e-trk-01"
    assert ij["signer_fpr"] == h.TEST_FPR and ij["deploy_run"] is None
    stamp = rid.rsplit("-", 1)[1]
    assert ij["installed_at"] == "%s-%s-%sT%s:%s:%sZ" % (stamp[0:4], stamp[4:6], stamp[6:8], stamp[9:11],
                                                         stamp[11:13], stamp[13:15])
    iv = h.installed_vars(rel)
    assert iv["VERSION"] == "v0.9.0" and iv["DEPLOY_RUN"] == "" and iv["SIGNER_FPR"] == h.TEST_FPR
    assert "set MU2EDAQ_DF_RELEASE_ID='%s'" % rid in (rel / "INSTALLED.csh").read_text()

    # Rendering (2): init/*.in rendered with the final path, .in files dropped, @HOME@ replaced.
    assert not list((rel / "init").glob("*.in"))
    # Contract 1.4: the drivers carry the release id and follow $HOME at run time.
    assert "_mu2edaq_rt=${HOME:-}/.mu2edaq/releases/'%s'" % rid in (rel / "init" / "bash.sh").read_text()
    assert '"$home/.mu2edaq/releases/%s"' % rid in (rel / "init" / "csh.csh").read_text()
    assert "@RT@" not in (rel / "init" / "csh.csh").read_text()
    assert "@ID@" not in (rel / "init" / "sh.sh").read_text()
    assert "path = %s/.gitconfig.local" % home in (home / ".gitconfig").read_text()
    assert not (rel / "home" / "gitconfig.in").exists() and (rel / "home" / "ssh_config").is_file()

    # Stubs (2): real files equal to the release's home/ copies, modes.
    for name, dest in h.STUB_MAP:
        assert not (home / dest).is_symlink()
        assert (home / dest).read_bytes() == (rel / "home" / name).read_bytes(), dest
    assert h.mode(home / ".ssh") == 0o700 and h.mode(home / ".ssh" / "config") == 0o600
    assert h.mode(home / ".bashrc") == 0o644 and h.mode(home / ".cshrc") == 0o644
    assert h.mode(h.mu(home)) == 0o750 and h.mode(h.mu(home) / "state") == 0o750
    assert (home / ".gitconfig.local").read_bytes() == b"" and h.mode(home / ".gitconfig.local") == 0o644
    assert (home / ".ssh" / "config.local").read_bytes() == b"" and h.mode(home / ".ssh" / "config.local") == 0o600

    # ssh fragments of ssh class mc2 (13).
    frags = h.TREE / "ssh" / "config.d"
    assert (rel / "ssh" / "config").read_bytes() == (frags / "00-base.conf").read_bytes() + \
        (frags / "10-mc2.conf").read_bytes()
    assert j["ssh_class"] == "mc2" and j["ssh_fragments"] == ["00-base", "10-mc2"]

    # Trust pinned from the candidate (11), history (9.3), home-id (9.3).
    state = h.mu(home) / "state"
    assert (state / "trust-pinned" / "signers.fpr").read_bytes() == (rel / "trust" / "signers.fpr").read_bytes()
    assert (state / "trust-pinned" / "release-signers.asc").is_file() and j["trust_pinned_updated"] is True
    hist = (state / "history.log").read_text().splitlines()
    assert len(hist) == 1
    fields = hist[0].split()
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", fields[0])
    assert fields[1:] == ["install", "-", rid, "unknown@mu2e-trk-01", "-"]
    hid = dict(line.split("=", 1) for line in (state / "home-id").read_text().splitlines())
    assert sorted(hid) == ["created", "host", "inode", "path", "uuid"]
    assert hid["path"] == str(home) and hid["inode"] == str(os.stat(str(home)).st_ino)
    assert re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", hid["uuid"])
    assert hid["host"] == "mu2e-trk-01.fnal.gov"

    # The pristine legacy .bashrc was backed up (12) and classified.
    assert j["legacy"] == [{"path": ".bashrc", "class": "pristine"}] and j["review"] == []
    (bk,) = h.backups(home)
    assert j["backup"] == bk and h.mode(h.mu(home) / "backups" / bk) == 0o700
    assert (h.mu(home) / "backups" / bk / ".bashrc").read_bytes() == (h.LEGACY / "bashrc.pristine").read_bytes()
    assert not (state / "install.lock").exists()
    v = h.run_df(home, ["verify", "--json"], tmp_path)
    assert v.rc == 0 and v.json["clean"] is True, v


def test_first_install_rejected_tag_activates_nothing(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", verifier="reject")
    home = _home_with_clone(tmp_path, repo, legacy=[(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets")])
    before = h.snapshot(home, exclude=(".mu2edaq",))
    r = h.install(home, tmp_path)
    assert r.rc == 6, r
    assert r.json["ok"] is False and r.json["exit_code"] == 6 and "rejected" in r.json["error"]
    assert "BADSIG" in r.err
    assert h.current_id(home) is None and h.release_dirs(home) == [] and h.backups(home) == []
    assert h.snapshot(home, exclude=(".mu2edaq",)) == before
    assert not (h.mu(home) / "secrets.env").exists() and not (h.mu(home) / "state" / "history.log").exists()
    assert not (h.mu(home) / "state" / "trust-pinned").exists()
    assert not (h.mu(home) / "state" / "install.lock").exists()


def test_rejected_update_keeps_the_current_release(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    assert h.install(home, tmp_path).rc == 0
    rid = h.current_id(home)
    before = h.snapshot(home, exclude=(".mu2edaq/bootstrap", ".mu2edaq/state"))
    # The running tree (the clone) carries a verifier that rejects everything now.
    shutil.copyfile(str(h.HERE / "verify-tag-reject"),
                    str(home / ".mu2edaq/bootstrap/runtime/libexec/mu2edaq-verify-tag"))
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 6, r
    assert h.current_id(home) == rid and h.release_dirs(home) == [rid]
    assert h.snapshot(home, exclude=(".mu2edaq/bootstrap", ".mu2edaq/state")) == before


def test_first_install_without_trust_anchor_is_refused(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--json", "--no-packages"], tmp_path)
    assert r.rc == 6 and "trust-fingerprint" in r.json["error"], r
    assert h.current_id(home) is None


def test_unpinned_fingerprint_is_rejected(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--json", "--no-packages",
                        "--trust-fingerprint", h.OTHER_FPR], tmp_path)
    assert r.rc == 6 and "unpinned" in r.json["error"], r
    assert h.current_id(home) is None


# ---------------------------------------------------------------------------------------------
# Idempotence and drift
# ---------------------------------------------------------------------------------------------
def test_reinstall_is_idempotent(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo, legacy=[(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets"),
                                                     (".aliases", "bashrc.pristine")])
    first = h.install(home, tmp_path)
    assert first.rc == 0, first
    before = h.snapshot(home)
    again = h.install(home, tmp_path)
    assert again.rc == 0, again
    assert again.json["changed"] is False and again.json["release_id"] == first.json["release_id"]
    assert again.json["backup"] is None and again.json["backed_up"] == []
    assert h.snapshot(home) == before  # no new release, backup, history line or secret
    assert len(h.backups(home)) == 1


@pytest.mark.parametrize("policy", ["abort", "backup", "keep"])
def test_on_drift_policies(tmp_path, a4repo, policy):
    home = _home_with_clone(tmp_path, a4repo)
    assert h.install(home, tmp_path).rc == 0
    old = h.current_id(home)
    edited = (home / ".bashrc").read_bytes() + b"alias mine='echo mine'\n"
    (home / ".bashrc").write_bytes(edited)
    r = h.install(home, tmp_path, version="v0.9.1", extra_args=["--on-drift", policy])
    j = r.json
    assert j["drift"] == [".bashrc"] and j["on_drift"] == policy, r
    if policy == "abort":
        assert r.rc == 1 and j["aborted"] == "drift" and j["ok"] is False, r
        assert h.current_id(home) == old and h.release_dirs(home) == [old]
        assert (home / ".bashrc").read_bytes() == edited and h.backups(home) == []
        return
    new = h.current_id(home)
    assert new != old and new.startswith("v0.9.1-")
    if policy == "backup":
        assert r.rc == 0, r
        assert (home / ".bashrc").read_bytes() == (_release(home) / "home" / "bashrc").read_bytes()
        (bk,) = h.backups(home)
        assert (h.mu(home) / "backups" / bk / ".bashrc").read_bytes() == edited
        assert "file=drift - .bashrc" in (h.mu(home) / "backups" / bk / ".mu2edaq-backup").read_text()
        assert j["backed_up"] == [{"path": ".bashrc", "reason": "drift", "class": None}]
        assert h.run_df(home, ["verify"], tmp_path).rc == 0
    else:
        assert r.rc == 1 and j["kept"] == [".bashrc"] and j["ok"] is True, r
        assert (home / ".bashrc").read_bytes() == edited and h.backups(home) == []
        v = h.run_df(home, ["verify", "--json"], tmp_path)
        assert v.rc == 1 and v.json["modified"] == [".bashrc"], v


def test_managed_unmodified_files_are_replaced_without_backup(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    assert h.install(home, tmp_path).rc == 0
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 0 and r.json["backed_up"] == [] and h.backups(home) == [], r
    assert r.json["previous_release"] and r.json["previous_release"].startswith("v0.9.0-")
    assert (home / ".bashrc").read_text().endswith("# fixture release 0.9.1\n")


def test_downgrade_needs_allow_downgrade(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo, tag="v0.9.1")
    assert h.install(home, tmp_path, version="v0.9.1").rc == 0
    r = h.install(home, tmp_path, version="v0.9.0")
    assert r.rc == 4 and "downgrade" in r.json["error"], r
    r = h.install(home, tmp_path, version="v0.9.0", extra_args=["--allow-downgrade"])
    assert r.rc == 0 and h.current_id(home).startswith("v0.9.0-"), r


# ---------------------------------------------------------------------------------------------
# Adoption of legacy material (12)
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["json", "text"])
def test_adoption_of_legacy_material(tmp_path, a4repo, mode):
    legacy = [(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets"),
              (".bash_profile", "bash_profile.controlroom"), (".aliases", "profile.secrets")]
    home = _home_with_clone(tmp_path, a4repo, legacy=legacy)
    originals = {name: (home / name).read_bytes() for name, _ in legacy}
    args = ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--no-packages"]
    if mode == "json":
        args.append("--json")
    r = h.run_df(home, args, tmp_path)
    assert r.rc == 0, r
    for value in SECRET_VALUES:
        assert value not in r.out and value not in r.err
    assert "LITELLM_API_KEY" in (r.out + r.err)
    secrets = h.mu(home) / "secrets.env"
    assert h.mode(secrets) == 0o600
    lines = [l for l in secrets.read_text().splitlines() if not l.startswith("#")]
    assert lines == ['LITELLM_API_KEY="sk-fake-a4-test-0000-value"', "DB_PASSWORD='fake-a4-pw'",
                     "MY_SECRET_THING=plainfakeA4"]
    env_sh = (h.mu(home) / "local" / "env.sh").read_text()
    assert "# >>> mu2edaq-controlroom >>>\nexport PATH=\"$HOME/controlroom/bin:$PATH\"\n# <<< mu2edaq-controlroom <<<\n" in env_sh
    (bk,) = h.backups(home)
    for name, data in originals.items():
        assert (h.mu(home) / "backups" / bk / name).read_bytes() == data, name
    # The retired ~/.aliases stays in place (backed up, listed); the others are now stubs.
    assert (home / ".aliases").read_bytes() == originals[".aliases"]
    assert (home / ".profile").read_text().startswith(h.STUB_HEADER)
    if mode == "json":
        j = r.json
        assert j["adopted"] == {"secrets": ["LITELLM_API_KEY", "DB_PASSWORD", "MY_SECRET_THING"],
                                "secrets_not_adopted": ["GH_TOKEN"], "secrets_already_present": [],
                                "controlroom_block": True, "safe_directory": [], "gitconfig_review": []}
        classes = {e["path"]: e["class"] for e in j["legacy"]}
        assert classes == {".bashrc": "pristine", ".profile": "hand-edited", ".bash_profile": "hand-edited",
                           ".aliases": "hand-edited"}
        assert sorted(j["review"]) == [".aliases", ".bash_profile", ".profile"]
    else:
        assert "secrets moved to ~/.mu2edaq/secrets.env (names only): LITELLM_API_KEY DB_PASSWORD MY_SECRET_THING" in r.out
        assert "review" in r.out
    # A second run changes nothing (no duplicate secrets, no second block).
    again = h.install(home, tmp_path)
    assert again.rc == 0 and again.json["changed"] is False
    assert secrets.read_text().count("LITELLM_API_KEY") == 1
    assert (h.mu(home) / "local" / "env.sh").read_text().count("mu2edaq-controlroom >>>") == 1


def test_adoption_keeps_existing_secrets_env_entries(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo, legacy=[(".profile", "profile.secrets")])
    h.mu(home).mkdir(exist_ok=True)
    (h.mu(home) / "secrets.env").write_text("LITELLM_API_KEY=already-set-a4\n")
    os.chmod(str(h.mu(home) / "secrets.env"), 0o644)
    r = h.install(home, tmp_path)
    assert r.rc == 0, r
    assert r.json["adopted"]["secrets_already_present"] == ["LITELLM_API_KEY"]
    text = (h.mu(home) / "secrets.env").read_text()
    assert text.startswith("LITELLM_API_KEY=already-set-a4\n") and "sk-fake" not in text
    assert h.mode(h.mu(home) / "secrets.env") == 0o600


# ---------------------------------------------------------------------------------------------
# Smoke tests (step 6)
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("breakage", ["syntax", "noise"])
def test_smoke_test_stops_a_broken_release(tmp_path, breakage):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    bad = {"syntax": "if then fi\n", "noise": "echo noisy-fragment\n"}[breakage]
    repo.release("0.9.1", edits={"runtime/sh.d/15-broken.sh": bad})
    home = _home_with_clone(tmp_path, repo)
    assert h.install(home, tmp_path).rc == 0
    rid = h.current_id(home)
    before = h.snapshot(home, exclude=(".mu2edaq/bootstrap", ".mu2edaq/state"))
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 7, r
    j = r.json
    assert j["ok"] is False and j["smoke"]["ran"] is True and j["smoke"]["ok"] is False
    detail = json.dumps(j["smoke"]["failures"])
    assert ("15-broken.sh" in detail) if breakage == "syntax" else ("noisy-fragment" in detail)
    assert h.current_id(home) == rid and h.release_dirs(home) == [rid]
    assert h.snapshot(home, exclude=(".mu2edaq/bootstrap", ".mu2edaq/state")) == before
    assert not (h.mu(home) / "state" / "install.lock").exists()


def test_smoke_failure_on_first_install_leaves_legacy_files(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/sh.d/15-broken.sh": "case x in\n"})
    home = _home_with_clone(tmp_path, repo, legacy=[(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets")])
    before = h.snapshot(home, exclude=(".mu2edaq",))
    r = h.install(home, tmp_path)
    assert r.rc == 7, r
    assert h.current_id(home) is None and h.release_dirs(home) == [] and h.backups(home) == []
    assert h.snapshot(home, exclude=(".mu2edaq",)) == before
    assert not (h.mu(home) / "secrets.env").exists()


def test_skip_smoke_installs_with_a_warning(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/sh.d/15-broken.sh": "echo noisy-fragment\n"})
    home = _home_with_clone(tmp_path, repo)
    r = h.install(home, tmp_path, extra_args=["--skip-smoke"])
    assert r.rc == 1 and r.json["smoke"]["ran"] is False, r
    assert any("skipped" in w for w in r.json["warnings"]) and h.current_id(home)


def test_smoke_test_checks_the_ssh_expectations(tmp_path):
    """A6 hand-off 1.2 item 3: every dest of the class in generated/ssh-expectations.tsv must
    give exit 0, an empty stderr and the expected values; otherwise nothing is activated."""
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    rows = (h.TREE / "runtime" / "generated" / "ssh-expectations.tsv").read_text()
    repo.release("0.9.1", edits={"runtime/generated/ssh-expectations.tsv": rows + "mc2\tcalo-02\thostname\tmu2e-calo-02\n"})
    repo.release("0.9.2", edits={"ssh/config.d/10-mc2.conf": "Host calo-01\n    HostName mu2e-calo-01\n    NoSuchOptionA4 yes\n"})
    home = _home_with_clone(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 0 and r.json["smoke"]["ok"] is True, r
    rid = h.current_id(home)
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 7, r
    assert r.json["smoke"]["failures"] == [{"check": "ssh -G calo-02",
                                            "detail": "hostname: expected mu2e-calo-02, got calo-02"}]
    r = h.install(home, tmp_path, version="v0.9.2")
    assert r.rc == 7, r
    failures = r.json["smoke"]["failures"]
    assert sorted(f["check"] for f in failures) == ["ssh -G calo-01", "ssh -G mu2e-trk-02.fnal.gov"]
    assert all(f["detail"].startswith("exit 255: ") and "nosuchoptiona4" in f["detail"].lower() for f in failures)
    assert h.current_id(home) == rid and h.release_dirs(home) == [rid]


# ---------------------------------------------------------------------------------------------
# ssh configuration (A6 hand-off 1.2 items 1-2) and git adoption (item 6)
# ---------------------------------------------------------------------------------------------
def test_release_ssh_config_follows_the_table_and_is_0644_whatever_the_umask(tmp_path):
    """The fragments are concatenated byte for byte in the order generated/ssh-classes.tsv lists
    them (here deliberately not sorted), and the release's ssh/config is 0644 (directories 0755)
    even under umask 002: ssh refuses a group-writable included file, which would fail every ssh
    of the account with "Bad owner or permissions"."""
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/generated/ssh-classes.tsv": "mc1\t00-base\nmc2\t10-mc2,00-base.conf\n"})
    home = _home_with_clone(tmp_path, repo)
    umask002 = ["/bin/sh", "-c", 'umask 002 && exec /bin/sh "$@"', "umask002"]
    r = h.run_df(home, ["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json", "--no-packages"],
                 tmp_path, shell=umask002)
    assert r.rc == 0, r
    rel = _release(home)
    frags = h.TREE / "ssh" / "config.d"
    assert (rel / "ssh" / "config").read_bytes() == (frags / "10-mc2.conf").read_bytes() + \
        (frags / "00-base.conf").read_bytes()
    assert r.json["ssh_fragments"] == ["10-mc2", "00-base"]
    assert h.mode(rel / "ssh" / "config") == 0o644 and h.mode(rel) == 0o755
    for dirpath, dirnames, filenames in os.walk(str(rel)):
        for name in dirnames:
            assert h.mode(Path(dirpath) / name) == 0o755, os.path.join(dirpath, name)
        for name in filenames:
            assert h.mode(Path(dirpath) / name) in (0o644, 0o755), os.path.join(dirpath, name)
    assert h.mode(home / ".ssh") == 0o700 and h.mode(home / ".ssh" / "config") == 0o600
    # ssh itself reads ~/.ssh/config, its includes and the release's file without a word.
    res = subprocess.run(["ssh", "-G", "-T", "-F", str(home / ".ssh" / "config"), "calo-01", "true"],
                         env={"PATH": "/usr/bin:/bin", "HOME": str(home), "LC_ALL": "C"},
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    assert res.returncode == 0 and res.stderr == b"", res.stderr
    assert b"\nhostname mu2e-calo-01\n" in b"\n" + res.stdout


def _git_global(home, *args):
    env = dict(h.git_env(), HOME=str(home))
    env.pop("GIT_CONFIG_GLOBAL")
    return subprocess.run(["git", "config", "--global"] + list(args), env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=30)


LEGACY_GITCONFIG = ("[user]\n\tname = Some Body A4\n\temail = sb@example.invalid\n"
                    "[safe]\n\tdirectory = /data/one\n\tdirectory = /data/two\n"
                    "[core]\n\tpager = less\n"
                    "[credential \"https://github.com\"]\n\thelper = !/usr/bin/gh auth git-credential\n"
                    "[url \"https://a4user:tok-a4-secret@github.com/\"]\n\tinsteadOf = gh:\n"
                    "[merge]\n\ttool = vimdiff\n")


def test_legacy_gitconfig_safe_directories_are_kept(tmp_path, a4repo):
    """A6 hand-off 1.2 item 6: the safe.directory values of a legacy ~/.gitconfig move to
    ~/.gitconfig.local (global scope through the managed file's include); user.name/email, the
    old gh helper and core.pager are dropped; other keys are listed by name only, with any URL
    credential stripped from the name."""
    home = _home_with_clone(tmp_path, a4repo)
    (home / ".gitconfig").write_text(LEGACY_GITCONFIG)
    (home / ".gitconfig.local").write_text("[safe]\n\tdirectory = /data/two\n")
    original = (home / ".gitconfig").read_bytes()
    dry = h.install(home, tmp_path, extra_args=["--dry-run"])
    assert dry.rc == 0 and dry.json["adopted"]["safe_directory"] == ["/data/one"], dry
    assert (home / ".gitconfig.local").read_text() == "[safe]\n\tdirectory = /data/two\n"
    r = h.install(home, tmp_path)
    assert r.rc == 0, r
    assert r.json["adopted"]["safe_directory"] == ["/data/one"]
    assert r.json["adopted"]["gitconfig_review"] == ["url.https://github.com/.insteadof", "merge.tool"]
    for word in ("tok-a4-secret", "a4user", "Some Body A4", "sb@example.invalid"):
        assert word not in r.out and word not in r.err, word
    local = (home / ".gitconfig.local").read_text()
    assert "Some Body" not in local and "sb@example" not in local
    got = _git_global(home, "--includes", "--get-all", "safe.directory")
    assert got.returncode == 0 and got.stdout.decode().split() == ["/data/two", "/data/one"], got
    assert _git_global(home, "--includes", "--get", "user.name").returncode == 1
    (bk,) = h.backups(home)
    assert (h.mu(home) / "backups" / bk / ".gitconfig").read_bytes() == original
    again = h.install(home, tmp_path)
    assert again.rc == 0 and again.json["changed"] is False
    assert (home / ".gitconfig.local").read_text().count("/data/one") == 1


def test_safe_directory_added_to_the_managed_gitconfig_survives_repair(tmp_path, a4repo):
    """"git config --global --add safe.directory" edits the managed ~/.gitconfig (drift); repair
    puts the managed file back and keeps the value in ~/.gitconfig.local."""
    home = _home_with_clone(tmp_path, a4repo)
    assert h.install(home, tmp_path).rc == 0
    assert _git_global(home, "--add", "safe.directory", "/data/three").returncode == 0
    v = h.run_df(home, ["verify", "--json"], tmp_path)
    assert v.rc == 1 and v.json["modified"] == [".gitconfig"], v
    r = h.run_df(home, ["repair", "--yes", "--json"], tmp_path)
    assert r.rc == 0 and ".gitconfig" in r.json["restored"], r
    assert (home / ".gitconfig").read_bytes() == (_release(home) / "home" / "gitconfig").read_bytes()
    assert _git_global(home, "--includes", "--get-all", "safe.directory").stdout.decode().split() == ["/data/three"]
    assert h.run_df(home, ["verify"], tmp_path).rc == 0


# ---------------------------------------------------------------------------------------------
# Dev installs, dry runs, deploy options
# ---------------------------------------------------------------------------------------------
def test_dev_install_from_a_tree(tmp_path):
    tree = h.build_tree(tmp_path / "tree")
    home = h.new_home(tmp_path)
    script = tree / "runtime" / "bin" / "mu2edaq-dotfiles"
    r = h.run_df(home, ["install", "--source", str(tree), "--json", "--no-packages"], tmp_path, script=script)
    assert r.rc == 6 and "--allow-unsigned-dev" in r.json["error"], r
    r = h.run_df(home, ["install", "--source", str(tree), "--allow-unsigned-dev", "--trust-fingerprint", h.TEST_FPR],
                 tmp_path, script=script)
    assert r.rc == 2, r
    r = h.run_df(home, ["install", "--source", str(tree), "--allow-unsigned-dev", "--json", "--no-packages"],
                 tmp_path, script=script)
    assert r.rc == 0, r
    j = r.json
    assert re.match(r"^dev-[0-9a-f]{7}$", j["version"]) and j["verified"] is False and j["signer_fpr"] is None
    assert re.match(r"^dev-[0-9a-f]{7}-\d{8}T\d{6}Z$", h.current_id(home))
    assert not (h.mu(home) / "state" / "trust-pinned").exists()
    assert layout.check_manifest(home) == []
    assert h.installed_vars(_release(home))["SIGNER_FPR"] == ""


MAN_PAGES = ("man/man1/mu2edaq-dotfiles.1", "man/man7/mu2edaq-bootstrap.7")


def test_a_release_carries_the_man_pages_of_its_commit(tmp_path):
    """Contract 1.5 (BS-003): the git archive of the verified commit includes man/, which becomes
    releases/<id>/man (files 0644, directories 0755, editor debris skipped) under the MANIFEST like
    every release file, so a hand edit is drift. A commit without man/ (a release before 1.5)
    installs without one."""
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    edits = {page: ".TH PAGE 1\n.SH NAME\npage \\- fixture\n" for page in MAN_PAGES}
    edits["man/man1/.mu2edaq-dotfiles.1.swp"] = "editor debris\n"
    repo.release("0.9.1", edits=edits)
    home = _home_with_clone(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 0, r
    assert not (_release(home) / "man").exists()
    r = h.install(home, tmp_path, version="v0.9.1")
    assert r.rc == 0, r
    rel = _release(home)
    assert sorted(str(p.relative_to(rel)) for p in (rel / "man").rglob("*") if p.is_file()) == sorted(MAN_PAGES)
    assert {h.mode(rel / page) for page in MAN_PAGES} == {0o644}
    assert {h.mode(rel / "man"), h.mode(rel / "man" / "man1"), h.mode(rel / "man" / "man7")} == {0o755}
    manifest = (rel / "MANIFEST").read_text()
    for page in MAN_PAGES:
        assert "  .mu2edaq/releases/%s/%s\n" % (rel.name, page) in manifest, page
    assert layout.check_manifest(home) == []
    tool = rel / "bin" / "mu2edaq-dotfiles"
    assert h.run_df(home, ["verify"], tmp_path, script=tool).rc == 0
    page = rel / "man" / "man1" / "mu2edaq-dotfiles.1"
    page.chmod(0o644)
    page.write_text(page.read_text() + "hand edit\n")
    r = h.run_df(home, ["verify"], tmp_path, script=tool)
    assert r.rc == 1 and "man/man1/mu2edaq-dotfiles.1" in r.out, r


def test_a_dev_install_of_a_tree_carries_its_man_pages(tmp_path):
    tree = h.build_tree(tmp_path / "tree", edits={MAN_PAGES[0]: ".TH PAGE 1\n"})
    home = h.new_home(tmp_path)
    r = h.run_df(home, ["install", "--source", str(tree), "--allow-unsigned-dev", "--json", "--no-packages"],
                 tmp_path, script=tree / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 0, r
    assert (_release(home) / MAN_PAGES[0]).read_text() == ".TH PAGE 1\n"
    assert layout.check_manifest(home) == []


def test_dev_install_from_a_git_tree_uses_its_head(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    script = a4repo.path / "runtime" / "bin" / "mu2edaq-dotfiles"
    r = h.run_df(home, ["install", "--source", str(a4repo.path), "--allow-unsigned-dev", "--json", "--no-packages"],
                 tmp_path, script=script)
    assert r.rc == 0, r
    head = h.git(a4repo.path, "rev-parse", "HEAD").strip()
    assert r.json["version"] == "dev-" + head[:7] and r.json["commit"] == head


def test_dev_install_into_the_real_home_needs_yes(tmp_path):
    tree = h.build_tree(tmp_path / "tree")
    home = h.new_home(tmp_path)
    script = tree / "runtime" / "bin" / "mu2edaq-dotfiles"
    args = ["install", "--source", str(tree), "--allow-unsigned-dev", "--json", "--no-packages"]
    r = h.run_df(home, args, tmp_path, script=script, use_home_opt=False)
    assert r.rc == 2 and "--yes" in r.json["error"], r
    assert not (h.mu(home) / "current").exists()
    r = h.run_df(home, args + ["--home", str(home)], tmp_path, script=script, use_home_opt=False)
    assert r.rc == 2, r
    r = h.run_df(home, args + ["--yes"], tmp_path, script=script, use_home_opt=False)
    assert r.rc == 0 and h.current_id(home), r


def test_tag_install_from_source_repository(tmp_path, a4repo):
    home = h.new_home(tmp_path)
    script = a4repo.path / "runtime" / "bin" / "mu2edaq-dotfiles"
    args = ["install", "--source", str(a4repo.path), "--version", "v0.9.0", "--json", "--no-packages"]
    # With --version, --source names the clone that holds the candidate: its config/release-signers.fpr is never
    # a pinned list (INTERFACES 17.1 OD-1), so a first install without --trust-fingerprint is refused.
    r = h.run_df(home, args, tmp_path, script=script)
    assert r.rc == 6 and "no pinned release signers" in r.json["error"], r
    assert not (h.mu(home) / "current").exists()
    r = h.run_df(home, args + ["--trust-fingerprint", h.TEST_FPR], tmp_path, script=script)
    assert r.rc == 0 and r.json["verified"] is True, r
    assert r.json["pinned_from"] == "--trust-fingerprint"
    assert h.installed_vars(_release(home))["COMMIT"] == a4repo.commit_of("v0.9.0")


def test_dry_run_changes_nothing(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo, legacy=[(".bashrc", "bashrc.pristine"), (".profile", "profile.secrets"),
                                                     (".bash_profile", "bash_profile.controlroom")])
    before = h.snapshot(home)
    r = h.install(home, tmp_path, extra_args=["--dry-run"])
    assert r.rc == 0, r
    j = r.json
    assert j["dry_run"] is True and j["changed"] is False and j["smoke"]["ok"] is True
    assert {e["path"] for e in j["backed_up"]} == {".bashrc", ".profile", ".bash_profile"}
    assert j["adopted"]["secrets"] == ["LITELLM_API_KEY", "DB_PASSWORD", "MY_SECRET_THING"]
    assert j["adopted"]["controlroom_block"] is True
    for value in SECRET_VALUES:
        assert value not in r.out and value not in r.err
    assert h.snapshot(home) == before
    assert list((tmp_path / "tmpdir").iterdir()) == []


def test_dry_run_of_a_staged_payload_tree(tmp_path):
    tree = h.build_tree(tmp_path / "payload")
    home = h.new_home(tmp_path)
    before = h.snapshot(home)
    r = h.run_df(home, ["install", "--dry-run", "--json", "--source", str(tree)], tmp_path,
                 script=tree / "runtime" / "bin" / "mu2edaq-dotfiles")
    assert r.rc == 0 and r.json["dry_run"] is True, r
    assert h.snapshot(home) == before


def test_deploy_options_are_recorded(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    r = h.install(home, tmp_path, extra_args=["--deploy-run", "run-20261208T1200Z", "--host-class", "mc1-worker",
                                              "--yes"], env={"MU2EDAQ_PERSON": "anorman"})
    assert r.rc == 0, r
    iv = h.installed_vars(_release(home))
    assert iv["DEPLOY_RUN"] == "run-20261208T1200Z" and iv["HOST_CLASS"] == "mc1-worker"
    assert iv["INSTALLED_BY"] == "anorman@mu2e-trk-01"
    assert r.json["ssh_class"] == "mc1" and r.json["ssh_fragments"] == ["00-base", "20-mc1"]
    hist = (h.mu(home) / "state" / "history.log").read_text().split()
    assert hist[-2:] == ["anorman@mu2e-trk-01", "run-20261208T1200Z"]
    bad = h.install(home, tmp_path, extra_args=["--host-class", "no-such-class"])
    assert bad.rc == 2, bad


def test_ssh_class_follows_the_home_domain(tmp_path):
    """Captain decision 2026-12-09 (INTERFACES 13, 17.1): mu2egateway* is host class gateway with ssh class mc2,
    because mu2egateway01 mounts mu2e-mgr-01's /home; mu2edaq-gateway* keeps ssh class gateway. The smoke test
    checks the expectation rows of the ssh class only: a gateway row (here one no configuration meets) applies to
    mu2edaq-gateway, never to a mu2egateway host whose host class happens to be called gateway."""
    rows = (h.TREE / "runtime" / "generated" / "ssh-expectations.tsv").read_text()
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/generated/ssh-expectations.tsv":
                                 rows + "gateway\tmu2e-trk-02.fnal.gov\tuser\tgateway-only-x\n"})
    cases = [("mu2egateway01.fnal.gov", [], 0, "mc2", ["00-base", "10-mc2"]),
             ("mu2egateway02.fnal.gov", ["--host-class", "gateway"], 0, "mc2", ["00-base", "10-mc2"]),
             ("mu2edaq-gateway.fnal.gov", [], 7, "gateway", ["00-base"])]
    for index, (fqdn, extra, rc, ssh_class, fragments) in enumerate(cases):
        work = tmp_path / ("case%d" % index)
        work.mkdir()
        home = _home_with_clone(work, repo)
        r = h.install(home, work, extra_args=extra, env={"SHIM_HOSTNAME_FQDN": fqdn})
        assert r.rc == rc, (fqdn, r)
        assert (r.json["host_class"], r.json["ssh_class"], r.json["ssh_fragments"]) == (
            "gateway", ssh_class, fragments), (fqdn, r.json)
        failures = [f for f in r.json["smoke"]["failures"] if "gateway-only-x" in f.get("detail", "")]
        assert bool(failures) is (rc == 7), (fqdn, r.json["smoke"])


def test_missing_ssh_classes_table_installs_no_fragments(tmp_path):
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0", edits={"runtime/generated/ssh-classes.tsv": None})
    home = _home_with_clone(tmp_path, repo)
    r = h.install(home, tmp_path)
    assert r.rc == 1 and r.json["ssh_fragments"] == [], r
    assert any("ssh-classes.tsv" in w for w in r.json["warnings"])
    assert not (_release(home) / "ssh" / "config").exists() and (home / ".ssh" / "config").is_file()


def test_trust_pinning_follows_a_pinned_signer(tmp_path, a4repo):
    home = _home_with_clone(tmp_path, a4repo)
    assert h.install(home, tmp_path).rc == 0
    pinned = h.mu(home) / "state" / "trust-pinned" / "signers.fpr"
    assert [l for l in pinned.read_text().splitlines() if not l.startswith("#")] == [h.TEST_FPR]
    # v0.9.1 is signed by a pinned key and ships a rotated list: the list is replaced (11).
    r = h.run_df(home, ["install", "--version", "v0.9.1", "--json", "--no-packages"], tmp_path)
    assert r.rc == 0 and r.json["pinned_from"] == "state/trust-pinned", r
    assert [l for l in pinned.read_text().splitlines() if not l.startswith("#")] == [h.TEST_FPR, h.OTHER_FPR]


def test_usage_errors(tmp_path):
    tree = h.build_tree(tmp_path / "tree")
    script = tree / "runtime" / "bin" / "mu2edaq-dotfiles"
    home = h.new_home(tmp_path)
    for args in (["install", "--version", "1.2.3"], ["install", "--on-drift", "sometimes"],
                 ["install", "--no-packages", "--packages-only"], ["install", "--trust-fingerprint", "abc"],
                 ["install", "--bogus"], ["frobnicate"], [], ["rollback", "--restore", "x"],
                 ["install", "--allow-unsigned-dev"]):
        r = h.run_df(home, args, tmp_path, script=script)
        assert r.rc == 2, r
    r = h.run_df(home, ["status", "--home", "relative/dir"], tmp_path, script=script, use_home_opt=False)
    assert r.rc == 2, r
    assert h.run_df(None, ["--help"], tmp_path, script=script).rc == 0
    assert h.run_df(None, ["install", "--help"], tmp_path, script=script).rc == 0
    v = h.run_df(None, ["version"], tmp_path, script=script)
    assert v.rc == 0 and v.out.startswith("v0.9.0 (tree "), v
    r = h.run_df(tmp_path / "missing-home", ["status"], tmp_path, script=script)
    assert r.rc == 4, r


# ---------------------------------------------------------------------------------------------
# --home isolation
# ---------------------------------------------------------------------------------------------
def test_home_option_never_touches_the_real_home(tmp_path, a4repo):
    real = tmp_path / "realhome"
    (real / ".mu2edaq" / "state").mkdir(parents=True)
    (real / ".bashrc").write_text("# the real home's own rc file\n")
    (real / ".mu2edaq" / "env").write_text("MU2EDAQ_ROOT=/somewhere\n")
    (real / ".ssh").mkdir(mode=0o700)
    (real / ".ssh" / "config").write_text("Host x\n")
    before = h.snapshot(real)
    home = _home_with_clone(tmp_path, a4repo, legacy=[(".profile", "profile.secrets")])
    steps = (["install", "--version", "v0.9.0", "--trust-fingerprint", h.TEST_FPR, "--json"],
             ["install", "--version", "v0.9.1", "--json", "--no-packages"],
             ["status", "--json", "--no-network"], ["verify"], ["diff"], ["doctor", "--json"],
             ["rollback", "--yes"], ["repair", "--yes"], ["disable"], ["enable"],
             ["install", "--packages-only"], ["uninstall", "--restore", "latest", "--yes"])
    for args in steps:
        r = h.run_df(home, args, tmp_path, real_home=real)
        assert r.rc in (0, 1), r
    assert h.snapshot(real) == before
    assert list((tmp_path / "tmpdir").iterdir()) == []
    assert (home / ".profile").read_bytes() == (h.LEGACY / "profile.secrets").read_bytes()
