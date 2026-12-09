"""Stream C test helpers: a release repository, a fake fleet, and the deploy tool run against both.

- :func:`make_release_repo` builds a git repository from ``stubtree/`` (a stand-in release tree whose
  ``runtime/bin/mu2edaq-dotfiles`` is the stub of INTERFACES 8/9.4) with one annotated tag per version. It is both
  the deploy *checkout* and, by path, the *repo_url* that remote clones fetch from. git runs with no global or
  system configuration (the developer's config signs commits and tags).
- :class:`CFleet` writes a fake-fleet topology (tests/fakes/README.md) in which every host's payload sees the shims
  first on ``MU2EDAQ_PAYLOAD_PATH`` (their ``env`` hook keeps the fleet alive through the login-mode ``env -i``)
  and a sandbox ``/tmp`` (``MU2EDAQ_PAYLOAD_TMPDIR``), a matching cluster-tools inventory, a fake Kerberos ticket,
  a short ControlPath directory, and runs ``python -m mu2edaq_bootstrap.deploy`` with that environment.

Python 3.9, standard library plus PyYAML.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import yaml

FIX = Path(__file__).resolve().parent
REPO = FIX.parents[2]
TESTS = REPO / "tests"
for _p in (str(REPO / "src"), str(TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from helpers.fleet import fleet_env, sandbox_home, write_fleet  # noqa: E402
from helpers.shims import FAKES_BIN, read_shim_log, shim_environment  # noqa: E402

STUBTREE = FIX / "stubtree"
FPR = "0123456789ABCDEF0123456789ABCDEF01234567"
HEADER = "# Managed by mu2edaq-bootstrap (stub API 1)"
NFS_HOME = {"source": "mu2e-mgr-01.fnal.gov:/home", "fstype": "nfs4", "target": "/home"}

# A small fleet with every shape the deploy logic distinguishes (tests copy and edit it):
# MC-2 NFS domain (mgr-01 exports /home to trk-01 and dcs-01), MC-1 workers behind g2gateway01 with
# local homes and a root path, a console, and two hosts that are down.
BASE_HOSTS: Dict[str, Dict[str, Any]] = {
    "mu2e-mgr-01.fnal.gov": {"logins": ["mu2edaq", "mu2eshift", "mu2etrk", "mu2edcs", "root"],
                             "accounts": {"mu2etrk": {"uid": 47001}, "mu2edcs": {"uid": 47002}}},
    "mu2e-trk-01.fnal.gov": {"fs": dict(NFS_HOME), "accounts": {"mu2etrk": {"uid": 47001}, "mu2edcs": {"uid": 47002}}},
    "mu2e-dcs-01.fnal.gov": {"fs": dict(NFS_HOME), "accounts": {"mu2edcs": {"uid": 47002}}},
    "g2gateway01.fnal.gov": {"logins": ["mu2edaq", "mu2eshift"]},
    "mu2e-mc1-worker-05.fnal.gov": {"via": ["g2gateway01.fnal.gov"], "logins": ["mu2edaq", "mu2eshift", "root"],
                                    "accounts": {"mu2etem": {"uid": 48100}}},
    "mu2e-mc1-worker-16.fnal.gov": {"via": ["mu2edaq@g2gateway01.fnal.gov"], "logins": ["mu2edaq", "root"],
                                    "accounts": {"mu2etem": {"uid": 48100}}},
}
INVENTORY_GROUPS = {
    "mu2e-mgr-01.fnal.gov": "DAQ Control",
    "mu2e-trk-01.fnal.gov": "Tracker",
    "mu2e-dcs-01.fnal.gov": "DCS",
    "mu2e-calo-08.fnal.gov": "Calorimeter",
    "mu2e-mgr-02.fnal.gov": "DAQ Control",
    "mu2e-mc1-worker-05.fnal.gov": "Farm MC1",
    "mu2e-mc1-worker-16.fnal.gov": "Farm MC1",
    "mu2e-mc1-worker-07.fnal.gov": "Farm MC1",
    "mu2e-mc1-cr-01.fnal.gov": "Farm MC1",
}


def git_env(home: Path) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(HOME=str(home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="mu2edaq test",
               GIT_AUTHOR_EMAIL="test@localhost", GIT_COMMITTER_NAME="mu2edaq test",
               GIT_COMMITTER_EMAIL="test@localhost", GIT_TERMINAL_PROMPT="0")
    return env


def git(repo: Path, *args: str, env: Optional[Dict[str, str]] = None) -> str:
    proc = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", "-C", str(repo)] + list(args),
                          env=dict(git_env(repo.parent), **(env or {})), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), proc.stderr))
    return proc.stdout.strip()


#: Commit and tag dates of the release repositories: fixed, so that the same tree gives the same commit and tag
#: ids whenever it is built (two fleets built in different seconds must agree, as in test_C_print).
RELEASE_EPOCH = 1796731200  # 2026-12-08T12:00:00Z


def make_release_repo(path: Path, versions: Sequence[str] = ("0.9.0", "0.9.1"), mutate=None) -> Path:
    """A git repository built from ``stubtree/`` with one annotated tag ``v<version>`` per version. Commits and
    tags are reproducible (fixed dates): only ``mutate`` makes two repositories differ."""
    shutil.copytree(str(STUBTREE), str(path))
    git(path, "init", "-q")
    for number, version in enumerate(versions):
        stamp = "@%d +0000" % (RELEASE_EPOCH + 60 * number)
        dates = {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        (path / "VERSION").write_text(version + "\n")
        if mutate is not None:
            mutate(path, version)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "release v%s" % version, env=dates)
        git(path, "tag", "-a", "v" + version, "-m", "mu2edaq-bootstrap v%s" % version, env=dates)
    return path


def short_tmpdir(prefix: str) -> str:
    """A short directory for ssh ControlPath sockets (<= 45 characters on macOS)."""
    return tempfile.mkdtemp(prefix=prefix, dir="/tmp")


class Result:
    def __init__(self, proc: subprocess.CompletedProcess) -> None:
        self.rc = proc.returncode
        self.out = proc.stdout
        self.err = proc.stderr

    def json(self) -> Dict[str, Any]:
        return json.loads(self.out)

    def __repr__(self) -> str:
        return "Result(rc=%s)\n--- stdout\n%s\n--- stderr\n%s" % (self.rc, self.out[-4000:], self.err[-6000:])


class CFleet:
    """A fake fleet plus everything the deploy tool needs to run against it (see the module documentation)."""

    def __init__(self, tmp_path: Path, hosts: Optional[Dict[str, Dict[str, Any]]] = None,
                 versions: Sequence[str] = ("0.9.0", "0.9.1"), mutate=None, defaults: Optional[dict] = None,
                 extra_inventory: Optional[Dict[str, str]] = None,
                 inventory_jumps: Optional[Dict[str, Optional[str]]] = None) -> None:
        self.tmp = Path(tmp_path)
        self.root = self.tmp / "fleet-root"
        hosts = json.loads(json.dumps(hosts if hosts is not None else BASE_HOSTS))
        for fqdn, spec in hosts.items():
            env = dict(spec.get("env") or {})
            env.setdefault("MU2EDAQ_PAYLOAD_PATH", "%s:/usr/bin:/bin:/usr/sbin:/sbin" % FAKES_BIN)
            env.setdefault("MU2EDAQ_PAYLOAD_TMPDIR", str(self.root / "hosts" / fqdn / "fs" / "tmp"))
            spec["env"] = env
        topology = {"defaults": defaults or {"shell": "/bin/bash", "accounts": {"mu2edaq": {"uid": 51937},
                                                                                "mu2eshift": {"uid": 55438}}},
                    "hosts": hosts}
        self.fleet_file = write_fleet(self.tmp / "fleet.yaml", topology)
        self.hosts = hosts
        self.repo = make_release_repo(self.tmp / "release", versions, mutate)
        groups = dict(INVENTORY_GROUPS)
        groups.update(extra_inventory or {})
        for fqdn in hosts:
            groups.setdefault(fqdn, "Other")
        entries = []
        for fqdn, group in sorted(groups.items()):
            if fqdn.startswith("g2gateway"):
                continue
            entry = {"hostname": fqdn, "group": group}
            if inventory_jumps and fqdn in inventory_jumps:
                entry["proxy_jump"] = inventory_jumps[fqdn]
            entries.append(entry)
        inventory = {"groups": {"Farm MC1": {"proxy_jump": "g2gateway01.fnal.gov"}}, "hosts": entries}
        self.inventory = self.tmp / "mu2e_daq.yaml"
        self.inventory.write_text(yaml.safe_dump(inventory, sort_keys=False))
        self.runs = self.tmp / "runs"
        self.operator_home = self.tmp / "operator"
        self.operator_home.mkdir()
        self.control = short_tmpdir("mdqc")
        self.stub_log = self.tmp / "stub.log"
        self.shim_log = self.tmp / "shim.log"
        self.shim_log.write_text("")
        self.ccache = self.tmp / "krb5cc_operator"
        self.ticket(hours=24)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C"}
        env.update(shim_environment(self.shim_log))
        env.update(fleet_env(self.fleet_file, self.root))
        env.update({
            "HOME": str(self.operator_home), "USER": "operator", "LOGNAME": "operator",
            "PYTHONPATH": str(REPO / "src"),
            "KRB5CCNAME": "FILE:%s" % self.ccache,
            "MU2EDAQ_DOTFILES_INVENTORY": str(self.inventory),
            "MU2EDAQ_DOTFILES_CHECKOUT": str(self.repo),
            "MU2EDAQ_DOTFILES_REPO_URL": str(self.repo),
            "MU2EDAQ_DOTFILES_RUNS_DIR": str(self.runs),
            "MU2EDAQ_DOTFILES_CONTROL_DIR": self.control,
            "MU2EDAQ_DOTFILES_LOCK_RETRY_DELAY": "0",
            # No connection pacing in the fake fleet unless a test asks for it (tests/fleet/test_P_pacing.py):
            # the built-in 3 new connections per host per 60 s would turn every multi-session test into minutes.
            "MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST": "0",
            "MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S": "0.5",
            "SHIM_C_STUBLOG": str(self.stub_log),
        })
        self.env = env

    def close(self) -> None:
        shutil.rmtree(self.control, ignore_errors=True)

    # -- operator side -------------------------------------------------------------------------------------
    def ticket(self, hours: float) -> None:
        now = int(time.time())
        self.ccache.write_text("fake-krb5-ccache 1\nprincipal operator@FNAL.GOV\nissued %d\nexpires %d\n"
                               % (now, now + int(hours * 3600)))
        os.chmod(str(self.ccache), 0o600)

    def deploy(self, *args: str, env: Optional[Dict[str, str]] = None, timeout: float = 600,
               stdin: Optional[str] = None) -> Result:
        run_env = dict(self.env)
        run_env.update(env or {})
        before = set(self.run_dirs())
        proc = subprocess.run([sys.executable, "-m", "mu2edaq_bootstrap.deploy"] + list(args), env=run_env,
                              input=stdin if stdin is not None else "", stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout, cwd=str(self.tmp))
        created = sorted(set(self.run_dirs()) - before)
        if len(created) == 1:
            self._last_run = created[0]
        return Result(proc)

    def run_dirs(self) -> List[Path]:
        if not self.runs.is_dir():
            return []
        return sorted((p for p in self.runs.iterdir() if (p / "meta.json").exists()), key=lambda p: p.name)

    def last_run(self) -> Path:
        """The run directory the most recent deploy() created. Run ids are <UTC seconds>-<command>-<hex>, so two
        runs started within one second do not sort by time ("...-install-..." sorts before "...-plan-...", and
        two installs by their random suffix): sorting the names picked the plan run after a fast plan+install,
        which failed test_C_domains_fleet once in a full alma9 run. The name order is only the fallback for a
        deploy() that created no run directory, or for runs created outside deploy()."""
        last = getattr(self, "_last_run", None)
        if last is not None and (last / "meta.json").exists():
            return last
        runs = self.run_dirs()
        assert runs, "no run directory"
        return runs[-1]

    @staticmethod
    def journal(run: Path) -> List[Dict[str, Any]]:
        return [json.loads(line) for line in (run / "journal.jsonl").read_text().splitlines() if line.strip()]

    @staticmethod
    def result(run: Path) -> Dict[str, Any]:
        return json.loads((run / "result.json").read_text())

    def statuses(self, run: Optional[Path] = None) -> Dict[str, str]:
        data = self.result(run or self.last_run())
        return {t["target"]: t["status"] for t in data["targets"]}

    # -- fleet side ----------------------------------------------------------------------------------------
    def home(self, host: str, account: str) -> Path:
        return sandbox_home(self.fleet_file, host, account, self.root)

    def ssh_exits(self) -> List[Dict[str, Any]]:
        return read_shim_log(self.shim_log, cmd="ssh", events=("exit",))

    def ssh_calls(self) -> List[Dict[str, Any]]:
        return read_shim_log(self.shim_log, cmd="ssh", events=("call",))

    def clear_logs(self) -> None:
        self.shim_log.write_text("")
        if self.stub_log.exists():
            self.stub_log.write_text("")

    def stub_calls(self, command: Optional[str] = None) -> List[Dict[str, Any]]:
        if not self.stub_log.exists():
            return []
        calls = [json.loads(line) for line in self.stub_log.read_text().splitlines() if line.strip()]
        return [c for c in calls if command is None or c["cmd"] == command]

    def installed(self, host: str, account: str) -> Optional[Dict[str, Any]]:
        info = self.home(host, account) / ".mu2edaq" / "current" / "INSTALLED.json"
        return json.loads(info.read_text()) if info.exists() else None
