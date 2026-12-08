"""Shared helpers for the stream A6 tests (tests/{unit,shell}/test_A6_*.py).

Import with
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "fixtures" / "A6"))
    import a6_helpers as a6

Contents
- paths of the A6 sources (home/*.in, ssh/config.d, config/ssh-expectations.yaml, gh-credential);
- the ssh class -> fragments table read from runtime/generated/ssh-classes.tsv exactly as the
  contract (INTERFACES 13, contract 1.1) defines it: sshclass<TAB>frag,frag,...;
- a small model of ssh_config matching (Host patterns with * ? and !, first value wins), used to
  cross-check config/ssh-expectations.yaml against the fragments without running ssh;
- ssh_g(): "ssh -G -F <config> <dest> true" with a controlled HOME, parsed;
- check(): the comparison rules of config/ssh-expectations.yaml (yes/no == true/false, proxyjump
  none == no proxyjump line, keywords this ssh never prints are skipped);
- make_ssh_home(): a fake HOME with the rendered ~/.ssh/config, ~/.ssh/config.local and a
  release whose ssh/config is the concatenation for one ssh class.

Standard library plus PyYAML; Python 3.9.
"""

import fnmatch
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
HOME_SRC = REPO / "home"
SSH_CONFIG_IN = HOME_SRC / "ssh_config.in"
GITCONFIG_IN = HOME_SRC / "gitconfig.in"
FRAGMENT_DIR = REPO / "ssh" / "config.d"
GENERATED = REPO / "runtime" / "generated"
SSH_CLASSES_TSV = GENERATED / "ssh-classes.tsv"
EXPECTATIONS_YAML = REPO / "config" / "ssh-expectations.yaml"
GH_CREDENTIAL = REPO / "runtime" / "libexec" / "gh-credential"
# ~mu2eshift/.ssh/config on mu2e-mgr-01 as read by the 2026-12-08 survey (DESIGN A.2), byte for byte
# as the survey printed it. Only host names that INTERFACES 0 allows in the public repo.
LIVE_SSH_CONFIG = HERE / "live-mgr01-ssh-config"

STUB_HEADER = "# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/"
IGNORE_UNKNOWN = "IgnoreUnknown GSSAPIKeyExchange,WarnWeakCrypto,UseKeychain,GSSAPIRenewalForcesRekey"
SSH_CLASSES = ("gateway", "mc1", "mc2", "teststand")
BOOL_WORDS = {"true": "yes", "false": "no"}


# --------------------------------------------------------------------------------------------
# Rendering and fragment selection (what the installer does, per the contract)
# --------------------------------------------------------------------------------------------
def render_in(path: Path, rt: Path, home: Path) -> bytes:
    """A home/*.in file rendered as INTERFACES 2 says (@RT@, @HOME@)."""
    return path.read_bytes().replace(b"@RT@", os.fsencode(str(rt))).replace(
        b"@HOME@", os.fsencode(str(home)))


def ssh_classes_table(path: Path = SSH_CLASSES_TSV) -> Dict[str, List[str]]:
    """sshclass -> fragment names (without .conf), from the contract 1.1 TSV."""
    table = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        cls, frags = line.split("\t")
        table[cls] = frags.split(",")
    return table


def class_fragments(cls: str) -> List[Path]:
    return [FRAGMENT_DIR / (name + ".conf") for name in ssh_classes_table()[cls]]


def class_config_bytes(cls: str) -> bytes:
    return b"".join(p.read_bytes() for p in class_fragments(cls))


# --------------------------------------------------------------------------------------------
# A model of ssh_config matching
# --------------------------------------------------------------------------------------------
class Block(NamedTuple):
    patterns: Tuple[str, ...]      # () for the top level (before the first Host line)
    options: Dict[str, str]        # lower-case keyword -> value (first occurrence in the block)
    source: str                    # "<file>:<line>" of the Host line


def parse_blocks(text: str, source: str = "config") -> List[Block]:
    blocks = [Block((), {}, "%s:top" % source)]
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # "Keyword value", "Keyword=value" or "Keyword = value" (ssh_config(5)).
        m = re.match(r"([A-Za-z]+)(?:\s*=\s*|\s+)(.*)\Z", line)
        key, value = (m.group(1).lower(), m.group(2).strip()) if m else (line.lower(), "")
        if key == "host":
            blocks.append(Block(tuple(value.split()), {}, "%s:%d" % (source, n)))
        elif key == "match":
            raise AssertionError("%s:%d: Match blocks are not modelled" % (source, n))
        else:
            blocks[-1].options.setdefault(key, value)
    return blocks


def host_matches(host: str, patterns: Sequence[str]) -> bool:
    """ssh's Host rule: case-insensitive glob (* and ?); a matching !pattern vetoes the line."""
    host = host.lower()
    hit = False
    for pat in patterns:
        neg = pat.startswith("!")
        if fnmatch.fnmatchcase(host, (pat[1:] if neg else pat).lower()):
            if neg:
                return False
            hit = True
    return hit


def effective(blocks: Sequence[Block], host: str) -> Dict[str, Tuple[str, int]]:
    """keyword -> (value, block index) as ssh resolves it: the first value obtained wins."""
    out: Dict[str, Tuple[str, int]] = {}
    for i, block in enumerate(blocks):
        if block.patterns and not host_matches(host, block.patterns):
            continue
        for key, value in block.options.items():
            out.setdefault(key, (value, i))
    return out


# --------------------------------------------------------------------------------------------
# config/ssh-expectations.yaml
# --------------------------------------------------------------------------------------------
class Row(NamedTuple):
    cls: str
    dest: str
    expect: Dict[str, str]


def expectation_rows(path: Path = EXPECTATIONS_YAML) -> List[Row]:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Row(r["class"], r["dest"], {k: str(v) for k, v in r["expect"].items()})
            for r in doc["expectations"]]


# --------------------------------------------------------------------------------------------
# Running ssh -G
# --------------------------------------------------------------------------------------------
class SshG(NamedTuple):
    rc: int
    options: Dict[str, str]        # first value of each keyword
    stderr: str
    argv: List[str]


def find_ssh() -> Optional[str]:
    for cand in (shutil.which("ssh"), "/usr/bin/ssh"):
        if cand and os.access(cand, os.X_OK):
            return cand
    return None


def ssh_g(ssh: str, config: Path, dest: str, home: Path, extra_env: Optional[Dict[str, str]] = None,
          command: Sequence[str] = ("true",)) -> SshG:
    """ssh -G -F <config> <dest> true with HOME=home, stdin /dev/null and a minimal environment.
    The trailing command keeps OpenSSH from printing its "Pseudo-terminal will not be allocated"
    notice, which a missing command and a non-terminal stdin cause (OpenSSH 9.9 and 10.x)."""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "LC_ALL": "C"}
    if extra_env:
        env.update(extra_env)
    argv = [ssh, "-G", "-F", str(config), dest] + list(command)
    res = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    options: Dict[str, str] = {}
    for line in res.stdout.decode("utf-8", "replace").splitlines():
        key, _, value = line.partition(" ")
        options.setdefault(key, value)
    return SshG(res.returncode, options, res.stderr.decode("utf-8", "replace"), argv)


def check(actual: Dict[str, str], expect: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """Compare ssh -G output with one expectation row: (mismatches, skipped keywords)."""
    bad, skipped = [], []
    for key, want in sorted(expect.items()):
        if key == "proxyjump":
            got = actual.get("proxyjump", "none")
            if want == "none" and "proxycommand" in actual:
                bad.append("proxycommand %r set where a direct route is expected" % actual["proxycommand"])
            if got != want:
                bad.append("proxyjump: want %r, got %r" % (want, got))
            continue
        if key not in actual:
            skipped.append(key)
            continue
        got = BOOL_WORDS.get(actual[key], actual[key])
        if got != want:
            bad.append("%s: want %r, got %r" % (key, want, actual[key]))
    return bad, skipped


# --------------------------------------------------------------------------------------------
# A fake installed HOME for the ssh tests
# --------------------------------------------------------------------------------------------
def make_ssh_home(root: Path, cls: str, local: str = "", release_id: str = "test") -> Path:
    """root/home: .ssh (0700) with config (rendered ssh_config.in, 0600) and config.local (0600),
    and .mu2edaq/current -> releases/<id>, whose ssh/config (0644) is the concatenation of the
    fragments of ssh class cls. Returns the home."""
    home = root / "home"
    rel = home / ".mu2edaq" / "releases" / release_id
    (rel / "ssh").mkdir(parents=True, exist_ok=True)
    (rel / "ssh" / "config").write_bytes(class_config_bytes(cls))
    os.chmod(str(rel / "ssh" / "config"), 0o644)
    link = home / ".mu2edaq" / "current"
    if link.is_symlink() or link.exists():
        link.unlink()
    os.symlink("releases/" + release_id, str(link))
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(str(ssh_dir), 0o700)
    (ssh_dir / "config").write_bytes(render_in(SSH_CONFIG_IN, rel, home))
    (ssh_dir / "config.local").write_text(local)
    for name in ("config", "config.local"):
        os.chmod(str(ssh_dir / name), 0o600)
    return home
