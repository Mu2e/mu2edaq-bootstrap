"""Stream R-FIX: adoption copies a secret exactly as the shell set it (review installer-trust-4).

_df_literal_value ended a bare word at '#', but in sh '#' starts a comment only at the start of
a word: `export DB_PASSWORD=Pa#ss123` sets `Pa#ss123`, and adoption wrote `Pa` to secrets.env,
replaced the legacy file and reported the name as adopted. Now '#' inside a word is part of
the value, a quoted value followed directly by more word characters is not adopted, and the
value read back through mu2edaq-secrets equals what bash exported.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A4"))
import a4_helpers as h  # noqa: E402

pytestmark = [pytest.mark.shell]

LEGACY = """# legacy ~/.bashrc
export DB_PASSWORD=Pa#ss123
export LITELLM_API_KEY=sk-ab#cd
export MY_TOKEN=plain # a comment after a blank
export QUOTED_SECRET='q'#x
export OTHER_KEY=~/not-a-literal
"""


def _bash_values(text):
    script = text + '\nprintf "%s|%s|%s|%s\\n" "$DB_PASSWORD" "$LITELLM_API_KEY" "$MY_TOKEN" "$QUOTED_SECRET"\n'
    return subprocess.run(["bash", "--norc", "--noprofile", "-c", script], stdout=subprocess.PIPE,
                          env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}).stdout.decode().strip()


def test_hash_inside_a_bare_word_is_part_of_the_secret(tmp_path):
    assert _bash_values(LEGACY) == "Pa#ss123|sk-ab#cd|plain|q#x"
    repo = h.Repo(tmp_path / "repo")
    repo.release("0.9.0")
    home = h.new_home(tmp_path)
    (home / ".bashrc").write_text(LEGACY)
    h.clone_into(repo.path, home, "v0.9.0")
    r = h.install(home, tmp_path)
    assert r.rc in (0, 1), r
    adopted = r.json["adopted"]
    assert adopted["secrets"] == ["DB_PASSWORD", "LITELLM_API_KEY", "MY_TOKEN"], adopted
    assert sorted(adopted["secrets_not_adopted"]) == ["OTHER_KEY", "QUOTED_SECRET"], adopted
    text = (h.mu(home) / "secrets.env").read_text()
    assert [l for l in text.splitlines() if not l.startswith("#")] == ["DB_PASSWORD=Pa#ss123", "LITELLM_API_KEY=sk-ab#cd",
                                                                     "MY_TOKEN=plain"], text
    assert "Pa#ss123" not in r.out + r.err
    # Read back the way every login does (the dotenv parser of mu2edaq-secrets).
    helper = h.REPO_ROOT / "runtime" / "libexec" / "mu2edaq-secrets"   # the A4 fixture release has none
    env = h.base_env(tmp_path, real_home=home)
    p = subprocess.run(["/bin/sh", str(helper), "--sh"], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    assert "export DB_PASSWORD='Pa#ss123';" in p.stdout.decode(), (p.stdout, p.stderr)
    assert "export LITELLM_API_KEY='sk-ab#cd';" in p.stdout.decode()
