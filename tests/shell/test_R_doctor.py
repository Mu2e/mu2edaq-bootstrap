"""Stream R-FIX: doctor's diagnostics (review installer-trust-9, shell-runtime-3).

* DESIGN B.15 promises "doctor warns 30 days ahead" of a pinned release key's expiry; nothing
  implemented it. After the expiry a release signed by that key is rejected (expired-key) and
  every login of every account shows a SECURITY notice. doctor now notes a pinned key (primary or
  signing subkey) that expires within 30 days or has expired.
* A local drop-in that turns on set -e / set -u (or uses ${VAR?}) cannot be contained in-process
  (bash aborts the sourcing command list on a nounset error; dash exits on errexit inside a dot
  script): doctor names such files, so the limit is visible instead of promised away.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = [pytest.mark.shell]


def _doctor(home):
    tool = home / ".mu2edaq" / "current" / "bin" / "mu2edaq-dotfiles"
    env = layout.shell_env(home, {"PATH": os.pathsep.join([layout.BASE_PATH] + list(a5._EXTRA_DIRS)),
                                  "MU2EDAQ_DOTFILES_NO_NETWORK": "1"})
    p = subprocess.run(["/bin/sh", str(tool), "doctor", "--json"], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    return json.loads(p.stdout.decode())


@pytest.mark.skipif(not a5.GPG, reason="gpg is not installed")
def test_doctor_warns_before_a_pinned_key_expires(tmp_path, repo_root):
    kr = a5.Keyring()
    try:
        soon = kr.generate("S", expire="20d")
        later = kr.generate("L", expire="1y")
        home = layout.make_installed_home(tmp_path, repo_root)
        pinned = home / ".mu2edaq" / "state" / "trust-pinned"
        pinned.mkdir(parents=True)
        (pinned / "signers.fpr").write_text("%s\n%s\n" % (soon.fpr, later.fpr))
        (pinned / "release-signers.asc").write_text(soon.pub + later.pub)
        notes = _doctor(home)["notes"]
    finally:
        kr.close()
    hits = [n for n in notes if "pinned release key" in n]
    assert len(hits) == 1 and soon.fpr in hits[0] and "expires in" in hits[0], notes


@pytest.mark.skipif(not a5.GPG, reason="gpg is not installed")
def test_doctor_notes_an_expired_pinned_key_and_status_raises_no_code_for_it(tmp_path, repo_root):
    """BS-005 and DESIGN B.15 (captain, 2026-12-09): the key-expiry warning is a doctor note only.
    An already expired pinned key gets the EXPIRED note; no issue code is derived from it (C.2 has
    none; an expired key stays a trust rejection when a release it signed is verified)."""
    kr = a5.Keyring()
    try:
        old = kr.generate("X", expire="1d", faked_time="20200101T000000")
        home = layout.make_installed_home(tmp_path, repo_root)
        pinned = home / ".mu2edaq" / "state" / "trust-pinned"
        pinned.mkdir(parents=True)
        (pinned / "signers.fpr").write_text("%s\n" % old.fpr)
        (pinned / "release-signers.asc").write_text(old.pub)
        doc = _doctor(home)
    finally:
        kr.close()
    hits = [n for n in doc["notes"] if "pinned release key" in n]
    assert len(hits) == 1 and old.fpr in hits[0] and "EXPIRED" in hits[0], doc["notes"]
    assert not [i for i in doc["issues"] if "EXPIR" in i["code"] or old.fpr in i.get("detail", "")], doc["issues"]


@pytest.mark.parametrize("body", ["set -u\n: \"$OPTIONAL_VAR\"\n", "export X=${X?}\n", "set -eu\n",
                                  "set -o nounset\n"])
def test_doctor_names_a_local_file_that_turns_on_errexit_or_nounset(body, tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    (home / ".mu2edaq" / "local" / "env.sh").write_text("# my settings\nLOCALENV=1\n" + body)
    notes = _doctor(home)["notes"]
    assert any(n.startswith(".mu2edaq/local/env.sh (line 3") and "not contained" in n for n in notes), notes


def test_doctor_is_quiet_about_harmless_local_files(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    (home / ".mu2edaq" / "local" / "env.sh").write_text("# set -u would hurt\nset -x\nreset_x() { :; }\n")
    assert not [n for n in _doctor(home)["notes"] if "local/env.sh" in n]


@pytest.mark.parametrize("kind", ["bash", "dash"])
def test_the_containment_limit_is_real(kind, tmp_path, repo_root):
    """Why doctor names these files: a nounset failure inside a local file ends `bash -c '. ~/.bashrc;
    cmd'`, and errexit ends dash (and bash 3.2). If a later bash or dash contains it, this test
    tells; the note then becomes unnecessary."""
    home = layout.make_installed_home(tmp_path, repo_root)
    (home / ".mu2edaq" / "local" / "env.sh").write_text('set -u\n: "$OPTIONAL_VAR"\n' if kind == "bash"
                                                        else "set -e\nfalse\n")
    rc_file = ".bashrc" if kind == "bash" else ".profile"
    r = layout.run_shell(kind, home, '. "$HOME/%s"; echo R:RAN' % rc_file)
    assert "R:RAN" not in r.out
