"""Stream R-FIX: what mu2edaq-session costs on its common paths (review
performance-failure-modes-1 and -4; DESIGN B.13).

1. A hung sssd-kcm stalled every interactive shell with a shared cache for 2 x KRB_TIMEOUT
   (10 s): a klist whose answer the default KRB_PURGE_SHARED=always never reads, then a
   kdestroy of the same cache, with Ctrl-C ignored. Now the klist is skipped where its answer is
   unused, cache-only calls (klist, klist -k, kdestroy) are bounded to 2 s, and a cache that did
   not answer klist is not destroyed.
4. `id -u` was run under df_timeout (it cannot block: geteuid, no NSS) and `id -un` ran in every
   shell although only the group kinit reads it.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402

pytestmark = [pytest.mark.shell]

# Without timeout(1) (macOS) df_timeout's fallback signals the shim but not its sleeping child,
# which keeps the $(...) pipe open: the bound is real only where GNU timeout runs (EL).
needs_timeout1 = pytest.mark.skipif(not h.has_timeout1(), reason="needs timeout(1) (EL)")


def _setup(tmp_path, **extra):
    rt = h.make_rt(tmp_path)
    home = h.make_home(tmp_path)
    log = str(tmp_path / "shim.log")
    Path(log).write_text("")
    env = h.base_env(tmp_path, home, log, extra=extra)
    return rt, env, log


def _session(rt, env, *args):
    t0 = time.monotonic()
    p = subprocess.run(["/bin/sh", str(rt / h.SESSION), "--sh"] + list(args), env=env, cwd=env["HOME"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    return p.returncode, p.stdout.decode(), p.stderr.decode(), time.monotonic() - t0


@needs_timeout1
@pytest.mark.parametrize("cc", [None, "KCM:"], ids=["unset", "kcm"])
def test_a_hung_kcm_costs_at_most_one_short_wait(cc, tmp_path):
    rt, env, log = _setup(tmp_path, KRB5CCNAME=cc, SHIM_KLIST_SLEEP="30", SHIM_KDESTROY_SLEEP="30")
    rc, code, err, secs = _session(rt, env)
    assert rc == 0, err
    assert [c["cmd"] for c in h.calls(log) if c["cmd"] in ("klist", "kdestroy")] == ["kdestroy"], h.calls(log)
    assert "within 2 s" in err, err
    assert secs < 6, "one bounded kdestroy (2 s), not klist + kdestroy at KRB_TIMEOUT each: %.1f s" % secs
    assert "export KRB5CCNAME=" in code, "the shell still moves to its private cache"


@needs_timeout1
def test_a_cache_that_did_not_answer_klist_is_not_destroyed(tmp_path):
    rt, env, log = _setup(tmp_path, KRB5CCNAME="KCM:", SHIM_KLIST_SLEEP="30",
                          MU2EDAQ_DOTFILES_KRB_PURGE_SHARED="person")
    rc, code, err, secs = _session(rt, env)
    assert rc == 0, err
    assert not h.calls(log, "kdestroy"), h.calls(log)
    assert "did not answer klist" in err and secs < 6


def test_nested_shell_and_shared_nonlogin_paths_skip_id_un(tmp_path):
    rt, env, log = _setup(tmp_path, KRB5CCNAME=h.OURS, MU2EDAQ_KRB_TTY=h.TTY)
    rc, code, err, _ = _session(rt, env)
    assert rc == 0 and code == "", (code, err)
    assert [c["argv"] for c in h.calls(log, "id")] == [["-u"]], "only the uid of a nested shell"
    Path(log).write_text("")
    rt, env, log = _setup(tmp_path)
    rc, code, err, _ = _session(rt, env)
    assert rc == 0 and "export KRB5CCNAME=" in code
    assert ["-un"] not in [c["argv"] for c in h.calls(log, "id")], "no group kinit, no account name"
    # A login shell kinits the group keytab of the account: id -un is asked then.
    Path(log).write_text("")
    rc, code, err, _ = _session(rt, env, "--login")
    assert ["-un"] in [c["argv"] for c in h.calls(log, "id")]
    assert h.calls(log, "kinit"), err
