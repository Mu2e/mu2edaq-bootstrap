"""Stream R-FIX: person, Vault and Kerberos state never crosses to another terminal or person
(review krb-identity-secrets-1 to -4; contract 1.4).

1. Binding by tty NAME only: devpts reuses the lowest free /dev/pts index, so a tmux pane or VNC
   xterm that inherits the old environment and gets the freed number kept another person's
   identity, Vault token and --krb cache. The markers are now paired with MU2EDAQ_TTY_SESSION
   (session id and leader start time from /proc); a different session on the same name unbinds.
2. MU2EDAQ_KRB_PREV was not tty-bound: mu2e-krb --back on another tty switched to a person's
   --krb TGT. It is now unset unless MU2EDAQ_KRB_TTY is this terminal, and --back refuses
   another terminal's or another person's cache.
3. mu2e-identity <other> / --clear kept the previous person's Vault token.
4. The person TGT of mu2e-identity <user> --krb outlived the logout; the logout drivers now
   destroy it (only from the terminal session's leader), and status counts an unreferenced
   person cache as stale.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A3"))
import a3_helpers as h  # noqa: E402
from helpers import layout  # noqa: E402

pytestmark = [pytest.mark.shell]

HAVE_PROC = os.path.isfile("/proc/self/stat")
needs_proc = pytest.mark.skipif(not HAVE_PROC, reason="terminal sessions are read from /proc (Linux)")

PTS = "/dev/pts/3"
IA = "FILE:/tmp/krb5cc_%s_mu2e_00000000000a11ce" % h.UID     # alice's --krb cache (ours)
G = "FILE:/tmp/krb5cc_%s_mu2e_00000000000000aa" % h.UID      # the group cache (ours)


def _setup(tmp_path):
    rt = h.make_rt(tmp_path)
    home = h.make_home(tmp_path)
    log = str(tmp_path / "shim.log")
    Path(log).write_text("")
    return rt, home, log


def _run(rt, env, helper, args, new_session=False):
    p = subprocess.run(["/bin/sh", str(rt / helper)] + list(args), env=env, cwd=env["HOME"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=60, start_new_session=new_session)
    return p.returncode, p.stdout.decode(), p.stderr.decode()


def _exports(code):
    out = {}
    for line in code.splitlines():
        if line.startswith("export ") and "=" in line:
            k, v = line[len("export "):].split("=", 1)
            out[k] = v.rstrip(";").strip("'")
    return out


def _unsets(code):
    return {l[len("unset "):].rstrip(";") for l in code.splitlines() if l.startswith("unset ")}


# 1. ---------------------------------------------------------------------------------------------

@needs_proc
def test_a_reused_pts_number_in_another_session_unbinds_everything(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    env = h.base_env(tmp_path, home, log, tty=PTS)
    h.write_cache(krb, h.DELEGATED, h.PERSON_P)
    # Alice's login on /dev/pts/3 (this test's session): person captured, markers emitted.
    rc, code, err = _run(rt, dict(env, KRB5CCNAME=h.DELEGATED), h.SESSION, ["--sh", "--login"])
    assert rc == 0, err
    alice = _exports(code)
    assert alice["MU2EDAQ_PERSON"] == h.PERSON and alice["MU2EDAQ_PERSON_TTY"] == PTS, code
    assert alice.get("MU2EDAQ_TTY_SESSION"), "the markers are paired with the terminal session"
    inherited = dict(env, **alice)
    inherited.update(VAULT_TOKEN=h.TOKEN, BAO_TOKEN=h.TOKEN, MU2EDAQ_VAULT_TTY=PTS)
    # A nested shell in the same terminal session keeps everything.
    rc, code, err = _run(rt, inherited, h.SESSION, ["--sh"])
    assert rc == 0 and "MU2EDAQ_PERSON" not in code and "VAULT_TOKEN" not in code, code
    # Bob's tmux pane: a new session that got the freed /dev/pts/3.
    rc, code, err = _run(rt, inherited, h.SESSION, ["--sh"], new_session=True)
    assert rc == 0, err
    gone = _unsets(code)
    for var in h.PERSON_VARS + h.VAULT_VARS:
        assert var in gone, (var, code)
    assert _exports(code).get("KRB5CCNAME") != alice["KRB5CCNAME"], "the pane gets its own cache"


@needs_proc
def test_identity_in_a_reused_pane_never_destroys_the_earlier_krb_cache(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    h.write_cache(krb, IA, h.PERSON_P)
    env = h.base_env(tmp_path, home, log, tty=PTS)
    rc, code, _ = _run(rt, env, h.SESSION, ["--sh"])  # learn this session's key
    sess = _exports(code).get("MU2EDAQ_TTY_SESSION")
    assert sess
    Path(log).write_text("")
    env.update(MU2EDAQ_PERSON=h.PERSON, MU2EDAQ_PERSON_TTY=PTS, MU2EDAQ_IDENTITY_CC=IA, KRB5CCNAME=IA,
               MU2EDAQ_TTY_SESSION=sess)
    rc, code, err = _run(rt, env, h.IDENTITY, ["--sh", "identity", h.PERSON_B], new_session=True)
    assert rc == 0, err
    assert not h.calls(log, "kdestroy"), "another terminal's --krb cache is never destroyed"
    assert h.read_cache_principal(krb, IA) == h.PERSON_P


# 2. ---------------------------------------------------------------------------------------------

def test_krb_prev_does_not_travel_to_another_tty(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    h.write_cache(krb, G, h.GROUP_P)
    h.write_cache(krb, IA, h.PERSON_P)
    env = h.base_env(tmp_path, home, log, tty="/dev/pts/4",
                     extra={"KRB5CCNAME": G, "MU2EDAQ_KRB_CC": G, "MU2EDAQ_KRB_TTY": "/dev/pts/1",
                            "MU2EDAQ_KRB_PREV": IA})
    rc, code, err = _run(rt, env, h.SESSION, ["--sh"])
    assert rc == 0 and "MU2EDAQ_KRB_PREV" in _unsets(code), code
    # mu2e-krb --back in a shell that still carries it (an older release unset nothing).
    rc, code, err = _run(rt, env, h.IDENTITY, ["--sh", "krb", "--back"])
    assert rc == 1 and "KRB5CCNAME" not in code, (code, err)
    assert "another terminal" in err


def test_krb_back_refuses_a_person_cache_that_is_not_this_shells_identity(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    h.write_cache(krb, G, h.GROUP_P)
    h.write_cache(krb, IA, h.PERSON_P)
    base = {"KRB5CCNAME": G, "MU2EDAQ_KRB_CC": G, "MU2EDAQ_KRB_TTY": h.TTY, "MU2EDAQ_KRB_PREV": IA}
    env = h.base_env(tmp_path, home, log, extra=base)
    rc, code, err = _run(rt, env, h.IDENTITY, ["--sh", "krb", "--back"])
    assert rc == 1 and "KRB5CCNAME" not in code, (code, err)
    # The bound person whose ticket it is may go back to it.
    env.update(MU2EDAQ_PERSON=h.PERSON, MU2EDAQ_PERSON_TTY=h.TTY)
    rc, code, err = _run(rt, env, h.IDENTITY, ["--sh", "krb", "--back"])
    assert rc == 0 and _exports(code)["KRB5CCNAME"] == IA, (code, err)


# 3. ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("args", [["identity", "--clear"], ["identity", h.PERSON_B]], ids=["clear", "other"])
def test_a_new_or_no_identity_drops_the_marked_vault_token(args, tmp_path):
    rt, home, log = _setup(tmp_path)
    env = h.base_env(tmp_path, home, log, extra={
        "MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_SRC": "mu2e-identity", "MU2EDAQ_PERSON_TTY": h.TTY,
        "VAULT_TOKEN": h.TOKEN, "BAO_TOKEN": h.TOKEN, "MU2EDAQ_VAULT_TTY": h.TTY})
    rc, code, err = _run(rt, env, h.IDENTITY, ["--sh"] + args)
    assert rc == 0, err
    assert {"VAULT_TOKEN", "BAO_TOKEN", "MU2EDAQ_VAULT_TTY"} <= _unsets(code), code
    assert h.TOKEN not in err


def test_the_same_identity_or_an_unmarked_token_is_kept(tmp_path):
    rt, home, log = _setup(tmp_path)
    marked = {"MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_TTY": h.TTY, "VAULT_TOKEN": h.TOKEN,
              "MU2EDAQ_VAULT_TTY": h.TTY}
    rc, code, _ = _run(rt, h.base_env(tmp_path, home, log, extra=marked), h.IDENTITY,
                       ["--sh", "identity", h.PERSON])
    assert rc == 0 and "VAULT_TOKEN" not in _unsets(code), code
    unmarked = {"MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_TTY": h.TTY, "VAULT_TOKEN": h.TOKEN}
    rc, code, _ = _run(rt, h.base_env(tmp_path, home, log, extra=unmarked), h.IDENTITY,
                       ["--sh", "identity", "--clear"])
    assert rc == 0 and "VAULT_TOKEN" not in _unsets(code), code


# 4. ---------------------------------------------------------------------------------------------

def test_identity_logout_destroys_the_bound_krb_cache_of_the_session_leader(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    h.write_cache(krb, IA, h.PERSON_P)
    env = h.base_env(tmp_path, home, log, extra={
        "MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_TTY": h.TTY, "MU2EDAQ_IDENTITY_CC": IA,
        "KRB5CCNAME": IA, "MU2EDAQ_KRB_CC": G})
    # The exiting shell leads its session: sh started in a new session, exec'ing the helper.
    cmd = 'exec /bin/sh %s --sh identity --logout "$$"' % h.sq(rt / h.IDENTITY)
    p = subprocess.run(["/bin/sh", "-c", cmd], env=env, cwd=str(home), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, start_new_session=True)
    assert p.returncode == 0, p.stderr
    assert h.calls(log, "kdestroy"), "the person's --krb TGT is destroyed at logout"
    assert h.read_cache_principal(krb, IA) is None


@needs_proc
def test_identity_logout_of_a_nested_login_shell_keeps_the_cache(tmp_path):
    rt, home, log = _setup(tmp_path)
    krb = tmp_path / "krb"
    h.write_cache(krb, IA, h.PERSON_P)
    env = h.base_env(tmp_path, home, log, extra={
        "MU2EDAQ_PERSON": h.PERSON, "MU2EDAQ_PERSON_TTY": h.TTY, "MU2EDAQ_IDENTITY_CC": IA, "KRB5CCNAME": IA})
    cmd = '/bin/sh %s --sh identity --logout "$$"' % h.sq(rt / h.IDENTITY)
    p = subprocess.run(["/bin/sh", "-c", cmd], env=env, cwd=str(home), stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    assert p.returncode == 0, p.stderr
    assert not h.calls(log, "kdestroy") and h.read_cache_principal(krb, IA) == h.PERSON_P


@pytest.mark.pty
@pytest.mark.parametrize("kind", ["bash", "tcsh"])
def test_logout_of_a_login_shell_destroys_the_krb_cache(kind, tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    log = str(tmp_path / "shim.log")
    Path(log).write_text("")
    krb = tmp_path / "krb"
    (krb / "tmp").mkdir(parents=True)
    h.write_cache(krb, IA, h.PERSON_P)
    # macOS login shells run path_helper, which moves every PATH entry behind /usr/bin; 10-path
    # puts ~/.local/bin first again, so the shims are reached through wrappers there.
    local_bin = home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    for name in ("id", "klist", "kdestroy", "kinit"):
        (local_bin / name).write_text("#!/bin/sh\nexec '%s/%s' \"$@\"\n" % (h.FAKES_BIN, name))
        os.chmod(str(local_bin / name), 0o755)
    env = {"PATH": "%s:%s" % (h.FAKES_BIN, layout.BASE_PATH), "SHIM_LOG": log, "SHIM_PYTHON": sys.executable,
           "SHIM_KRB5_ROOT": str(krb), "SHIM_ID_UID": h.UID, "SHIM_ID_USER": "mu2etest",
           "MU2EDAQ_DOTFILES_KRB": "off", "MU2EDAQ_DOTFILES_UPDATE_MODE": "off",
           "MU2EDAQ_DOTFILES_INTEGRITY": "off", "MU2EDAQ_DOTFILES_BANNER": "never"}
    if kind == "bash":
        setup = ("export MU2EDAQ_IDENTITY_CC=%s KRB5CCNAME=%s MU2EDAQ_PERSON=%s; "
                 "export MU2EDAQ_PERSON_TTY=`tty`; echo R:SET-$((1+1))\n" % (IA, IA, h.PERSON))
    else:
        setup = ("setenv MU2EDAQ_IDENTITY_CC %s; setenv KRB5CCNAME %s; setenv MU2EDAQ_PERSON %s; "
                 "setenv MU2EDAQ_PERSON_TTY `tty`; echo R:SET-`expr 1 + 1`\n" % (IA, IA, h.PERSON))
    layout.run_pty(kind, home, [(None, setup), ("R:SET-2", "exit\n")], env=env, login=True, timeout=30)
    assert h.read_cache_principal(krb, IA) is None, h.calls(log)


@needs_proc
def test_status_counts_an_unreferenced_person_cache_as_stale(tmp_path, repo_root):
    home = layout.make_installed_home(tmp_path, repo_root)
    ccdir = tmp_path / "cc"
    ccdir.mkdir()
    uid = str(os.getuid())
    log = str(tmp_path / "shim.log")
    Path(log).write_text("")
    person_cc = ccdir / ("krb5cc_%s_mu2e_00000000000a11ce" % uid)
    group_cc = ccdir / ("krb5cc_%s_mu2e_00000000000000aa" % uid)
    for path, princ in ((person_cc, h.PERSON_P), (group_cc, h.GROUP_P)):
        h.write_cache(tmp_path, "FILE:" + str(path), princ)
    env = layout.shell_env(home, {"PATH": "%s:%s" % (h.FAKES_BIN, layout.BASE_PATH), "SHIM_LOG": log,
                                  "SHIM_PYTHON": sys.executable, "DF_CCACHE_DIR": str(ccdir),
                                  "MU2EDAQ_DOTFILES_NO_NETWORK": "1"})
    tool = home / ".mu2edaq" / "current" / "bin" / "mu2edaq-dotfiles"
    p = subprocess.run(["/bin/sh", str(tool), "status", "--json", "--no-network"], env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    doc = json.loads(p.stdout.decode())
    assert doc["kerberos"]["ccache"]["stale_count"] == 1, doc["kerberos"]
    # Named in a live process's environment: no longer orphaned.
    holder = subprocess.Popen(["sleep", "30"], env=dict(env, MU2EDAQ_IDENTITY_CC="FILE:" + str(person_cc)))
    try:
        p = subprocess.run(["/bin/sh", str(tool), "status", "--json", "--no-network"], env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    finally:
        holder.kill()
        holder.wait()
    assert json.loads(p.stdout.decode())["kerberos"]["ccache"]["stale_count"] == 0
