"""Stream R-FIX: the TAIL (review performance-failure-modes-5 and -6).

5. The tail forked hostname twice (once more inside df_lock_state), date once and four banner
   subshells ($(_tail_clean ...)). It now resolves the host once, takes the clock from printf
   %(%s)T (bash >= 4.2) and cleans the banner fields in place.
6. A snooze that could not be written (state/ not writable: NFS quota, read-only export) was
   reported as "asking again in 24 h", so every new shell blocked on the prompt for
   PROMPT_TIMEOUT. A provisional snooze is now recorded before asking; when that fails the shell
   gets the notice line instead of the prompt.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "fixtures" / "A5"))
import a5_helpers as a5  # noqa: E402
import test_A5_tail as t5  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = [pytest.mark.shell]

LAST_PID = "/proc/sys/kernel/ns_last_pid"


@pytest.fixture
def th(tmp_path):
    return t5.TailHome(tmp_path)


@pytest.mark.pty
def test_an_unwritable_state_never_blocks_on_the_prompt(th):
    th.latest("ok-verified")
    os.chmod(str(th.state), 0o555)
    try:
        for _ in range(2):
            tr = layout.run_pty("bash", th.home, t5.bash_script(), env=th.pty_env(MU2EDAQ_DOTFILES_PROMPT_TIMEOUT="5"),
                                timeout=30)
            text = str(tr)
            assert "now? (signature verified)" not in text, text[-800:]
            assert "v1.1.0 is available (signature verified): mu2edaq-dotfiles update --to v1.1.0 (not asked" in text
            assert tr.secs < 5, "no wait for an answer that cannot be remembered"
    finally:
        os.chmod(str(th.state), 0o755)
    assert th.snoozed() is None


@pytest.mark.pty
def test_answering_y_removes_the_provisional_snooze(th):
    th.latest("ok-verified")
    th.dotfiles_stub()
    tr = layout.run_pty("bash", th.home, t5.bash_script((t5.PROMPT_RE, "y\n")), env=th.pty_env(), timeout=30)
    assert tr.rc == 0
    assert th.snoozed() is None, "a 'y' leaves no snooze behind"


@pytest.mark.skipif(not (os.path.exists(LAST_PID) and os.environ.get("MU2EDAQ_TEST_CONTAINER")),
                    reason="counts pids through ns_last_pid (the Linux test containers)")
def test_the_banner_path_forks_little(th):
    env = th.env(MU2EDAQ_DOTFILES_BANNER="always", MU2EDAQ_DOTFILES_UPDATE_MODE="off",
                 MU2EDAQ_DOTFILES_INTEGRITY="off", MU2EDAQ_DOTFILES_KRB="off", MU2EDAQ_PERSON="someone",
                 MU2EDAQ_PERSON_SRC="mu2e-identity")
    tail = th.rel / "libexec" / "mu2edaq-tail"
    body = 'read a <%s; bash %s --shell=bash --login=1; read b <%s; echo "pids=$((b - a))"' % (LAST_PID, tail, LAST_PID)
    p = subprocess.run(["bash", "-c", body], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=60)
    assert "person someone (mu2e-identity)" in p.stderr.decode(), p.stderr
    pids = int(p.stdout.decode().split("pids=")[1])
    # the tail's own bash, one hostname (3), the INSTALLED read and the lock state: 21 before
    assert pids <= 12, pids
