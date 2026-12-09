"""Stream R-FIX: the B.13 measurement measures an adopted production account (review
performance-failure-modes-7).

measure_login.py installed and made a keytab but no ~/.mu2edaq/secrets.env, so 70-secrets did
nothing, while on an adopted account (mu2eshift) mu2edaq-secrets runs in every fresh interactive
shell (about 9-10 ms in alma9). The rig now carries a one-line secrets.env; --no-secrets leaves it
out.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "X"))
import measure_login as m  # noqa: E402
import x_helpers as x  # noqa: E402

pytestmark = [pytest.mark.shell, pytest.mark.pty, pytest.mark.slow]


def test_the_measured_account_loads_secrets_like_an_adopted_one(tmp_path):
    rig, _base = m.make_rigs(tmp_path)
    path = rig.home / ".mu2edaq" / "secrets.env"
    assert path.read_text() == m.SECRET_LINE and (os.stat(str(path)).st_mode & 0o777) == 0o600
    tr, env, _names = x.capture("bash", rig, login=True, tag="measure-secrets")
    assert env.get("MU2EDAQ_SECRETS_LOADED") == "1" and env.get("LITELLM_API_KEY", "").startswith("sk-made-up")


def test_no_secrets_leaves_it_out(tmp_path):
    rig, _base = m.make_rigs(tmp_path, secrets=False)
    assert not (rig.home / ".mu2edaq" / "secrets.env").exists()
