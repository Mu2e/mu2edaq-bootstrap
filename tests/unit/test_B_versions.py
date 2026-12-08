"""H-04: strict, annotated vX.Y.Z release tags from git ls-remote (fake git on PATH)."""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "tests" / "fixtures" / "B"
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from mu2edaq_bootstrap import versions  # noqa: E402
from mu2edaq_bootstrap.versions import Release, VersionsError, parse_vtag, remote_releases  # noqa: E402

URL = "https://github.com/Mu2e/mu2edaq-bootstrap.git"

# A fake git: records argv and selected environment as JSON, prints $FAKE_GIT_OUTPUT, exits $FAKE_GIT_RC.
FAKE_GIT = r"""#!/bin/sh
python3 - "$@" <<'PY' >> "$FAKE_GIT_LOG"
import json, os, sys
keys = ["GIT_TERMINAL_PROMPT", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_GLOBAL", "GIT_ASKPASS", "SSH_ASKPASS",
        "GIT_SSH_COMMAND", "LC_ALL", "DISPLAY", "GIT_DIR"]
print(json.dumps({"argv": sys.argv[1:], "env": {k: os.environ.get(k) for k in keys}}))
PY
if [ -n "${FAKE_GIT_SLEEP:-}" ]; then
    sleep "$FAKE_GIT_SLEEP" &
    echo $! > "$FAKE_GIT_LOG.sleep-pid"
    wait
fi
[ -n "${FAKE_GIT_OUTPUT:-}" ] && cat "$FAKE_GIT_OUTPUT"
[ -n "${FAKE_GIT_STDERR:-}" ] && printf '%s\n' "$FAKE_GIT_STDERR" >&2
exit "${FAKE_GIT_RC:-0}"
"""


@pytest.fixture
def fake_git(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    git = bindir / "git"
    git.write_text(FAKE_GIT)
    git.chmod(0o755)
    log = tmp_path / "git.log"
    monkeypatch.setenv("PATH", "%s%s%s" % (bindir, os.pathsep, os.environ.get("PATH", "")))
    monkeypatch.setenv("FAKE_GIT_LOG", str(log))
    monkeypatch.setenv("FAKE_GIT_OUTPUT", str(FIX / "ls_remote_tags.txt"))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("GIT_DIR", "/somewhere/else")

    def calls():
        return [json.loads(line) for line in log.read_text().splitlines()]

    return calls


def oid(text):
    return hashlib.sha1(text.encode()).hexdigest()


def test_strict_annotated_tags_sorted_numerically(fake_git):
    releases = remote_releases(URL)
    assert [r.tag for r in releases] == ["v0.9.0", "v0.9.1", "v0.10.0", "v1.9.0", "v1.10.0"]
    first = releases[0]
    assert first == Release("v0.9.0", oid("tagobj:v0.9.0"), oid("commit:v0.9.0"))
    assert first.version == (0, 9, 0)
    assert versions.latest(releases).tag == "v1.10.0"


def test_exact_invocation_and_isolation(fake_git):
    remote_releases(URL)
    (call,) = fake_git()
    assert call["argv"] == ["ls-remote", "--tags", URL, "refs/tags/v*"]
    env = call["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert env["GIT_SSH_COMMAND"] == "ssh -o BatchMode=yes"
    assert env["LC_ALL"] == "C"
    assert env["DISPLAY"] is None and env["GIT_DIR"] is None


def test_git_failure_reports_last_stderr_line(fake_git, monkeypatch):
    monkeypatch.setenv("FAKE_GIT_RC", "128")
    monkeypatch.setenv("FAKE_GIT_STDERR", "fatal: unable to access 'https://github.com/...': Could not resolve host")
    with pytest.raises(VersionsError, match=r"exit 128.*Could not resolve host"):
        remote_releases(URL)


def test_timeout_kills_the_whole_process_group(fake_git, monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_GIT_SLEEP", "30")
    started = time.monotonic()
    with pytest.raises(VersionsError, match="timed out"):
        remote_releases(URL, timeout=0.5)
    assert time.monotonic() - started < 10
    pid = int((tmp_path / "git.log.sleep-pid").read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and _alive(pid):
        time.sleep(0.05)
    assert not _alive(pid), "the descendant of git survived the timeout"


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie is dead for our purposes, but os.kill cannot tell; ps can
    status = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(status) and not status.startswith("Z")


def test_git_missing(tmp_path, monkeypatch):
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(VersionsError, match="git is not installed"):
        remote_releases(URL)


@pytest.mark.parametrize("url", ["", "--upload-pack=touch /tmp/x", None])
def test_invalid_url_rejected_before_running_git(url):
    with pytest.raises(VersionsError, match="invalid repository URL"):
        remote_releases(url)


def test_no_tags_is_an_empty_list(fake_git, monkeypatch, tmp_path):
    empty = tmp_path / "none.txt"
    empty.write_text("")
    monkeypatch.setenv("FAKE_GIT_OUTPUT", str(empty))
    assert remote_releases(URL) == []
    assert versions.latest([]) is None


@pytest.mark.parametrize(
    "tag,expected",
    [
        ("v0.9.0", (0, 9, 0)),
        ("v1.10.0", (1, 10, 0)),
        ("v10.0.123", (10, 0, 123)),
        ("v01.2.3", (1, 2, 3)),  # leading zeros match the contract regex and compare numerically
        ("v1.2", None),
        ("v1.2.3.4", None),
        ("1.2.3", None),
        ("V1.2.3", None),
        ("v1.2.3-rc1", None),
        ("v1.2.3t", None),
        ("t1.2.3", None),
        (" v1.2.3", None),
        ("v1.2.3\n", None),  # re '$' would accept this; fullmatch does not
        ("v1.２.3", None),  # full-width digit: \d would accept it, [0-9] does not
        ("v١.2.3", None),  # Arabic-Indic digit one
        ("", None),
        (None, None),
    ],
)
def test_parse_vtag(tag, expected):
    assert parse_vtag(tag) == expected


def test_parse_ls_remote_ignores_noise():
    text = (FIX / "ls_remote_tags.txt").read_text(encoding="utf-8")
    tags = [r.tag for r in versions.parse_ls_remote(text)]
    for rejected in ("v1.0.0-rc1", "v0.9.2", "t0.9.3", "v0.9.3t", "v0.9.3-t1", "v1.2", "v1.2.3.4", "V2.0.0",
                     "v2.0.0", "v3.0.0", "v4.0.0", "vfoo"):
        assert rejected not in tags


def test_sha256_object_ids_accepted():
    a, b = "a" * 64, "b" * 64
    (release,) = versions.parse_ls_remote("%s\trefs/tags/v2.0.0\n%s\trefs/tags/v2.0.0^{}\n" % (a, b))
    assert (release.tag_object, release.commit) == (a, b)
