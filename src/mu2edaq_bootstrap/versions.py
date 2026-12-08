"""Release discovery: strict, annotated ``vX.Y.Z`` tags of the release repository (D20, INTERFACES section 11).

:func:`remote_releases` runs ``git ls-remote --tags <url> 'refs/tags/v*'`` and keeps a tag only if

1. its name matches ``^v[0-9]+\\.[0-9]+\\.[0-9]+$`` exactly (ASCII digits only; no ``-rc1`` prereleases, no
   ``t``/test tags, no ``v1.2``, no ``v1.2.3.4``, nothing after the patch number); and
2. it is **annotated**: the listing has a peeled ``refs/tags/<tag>^{}`` line. Lightweight tags have no peeled
   line and are dropped, since the runtime installer refuses them anyway.

Each :class:`Release` records the tag object (the un-peeled id) and the commit (the peeled id); the deploy tool
compares the latter with its local checkout (``E_TAG_MISMATCH``). Releases are sorted ascending by
``(major, minor, patch)`` compared as integers, so ``v1.10.0`` sorts after ``v1.9.0``; leading zeros are
accepted (as the contract's regex does) and compare numerically.

git runs isolated, as in the runtime's update check (DESIGN B.10): no global or system git config (so ``url``
rewrites and credential helpers cannot interfere), no terminal prompts, no askpass, ``BatchMode`` for ssh URLs,
``LC_ALL=C``, stdin from ``/dev/null``, and a wall-clock timeout.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = ["Release", "VersionsError", "latest", "parse_ls_remote", "parse_vtag", "remote_releases"]

_VTAG_RE = re.compile(r"v([0-9]+)\.([0-9]+)\.([0-9]+)")
_OID_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_TAG_PREFIX = "refs/tags/"
_PEEL = "^{}"


class VersionsError(RuntimeError):
    """``git ls-remote`` could not be run, failed, or timed out."""


@dataclass(frozen=True)
class Release:
    """One release tag: its name, the annotated tag object id, and the commit it peels to."""

    tag: str
    tag_object: str
    commit: str

    @property
    def version(self) -> Tuple[int, int, int]:
        """``(major, minor, patch)`` of the tag."""
        parsed = parse_vtag(self.tag)
        if parsed is None:  # cannot happen for objects built by this module
            raise ValueError("not a strict release tag: %r" % self.tag)
        return parsed


def parse_vtag(tag: str) -> Optional[Tuple[int, int, int]]:
    """Return ``(major, minor, patch)`` for a strict ``vX.Y.Z`` tag, else ``None``.

    The whole string must match (``fullmatch``): no surrounding blanks, no trailing newline, ASCII digits only.
    """
    if not isinstance(tag, str):
        return None
    match = _VTAG_RE.fullmatch(tag)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def parse_ls_remote(text: str) -> List[Release]:
    """Parse ``git ls-remote`` output (``<oid>\\t<ref>`` lines) into sorted strict, annotated releases."""
    objects: Dict[str, str] = {}
    peeled: Dict[str, str] = {}
    for line in text.splitlines():
        oid, sep, ref = line.partition("\t")
        if not sep or not _OID_RE.fullmatch(oid) or not ref.startswith(_TAG_PREFIX):
            continue
        name = ref[len(_TAG_PREFIX):]
        if name.endswith(_PEEL):
            peeled[name[: -len(_PEEL)]] = oid
        else:
            objects[name] = oid
    releases = [
        Release(tag=name, tag_object=objects[name], commit=peeled[name])
        for name in objects
        if name in peeled and parse_vtag(name) is not None
    ]
    releases.sort(key=lambda release: (release.version, release.tag))
    return releases


def remote_releases(url: str, timeout: float = 20) -> List[Release]:
    """List the strict, annotated release tags of ``url``, sorted ascending.

    :raises VersionsError: when git is missing, exits non-zero, or exceeds ``timeout`` seconds.
    """
    if not isinstance(url, str) or not url or url.startswith("-"):
        raise VersionsError("invalid repository URL %r" % (url,))
    argv = ["git", "ls-remote", "--tags", url, _TAG_PREFIX + "v*"]
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=_isolated_env(),
            start_new_session=True,  # on timeout the whole group (git-remote-https, ssh) is killed
        )
    except FileNotFoundError:
        raise VersionsError("git is not installed (needed for git ls-remote)") from None
    except OSError as exc:
        raise VersionsError("cannot run git: %s" % exc) from None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise VersionsError("git ls-remote %s timed out after %ss" % (url, timeout)) from None
    if proc.returncode != 0:
        detail = err.decode("utf-8", "replace").strip().splitlines()
        raise VersionsError(
            "git ls-remote %s failed (exit %d): %s" % (url, proc.returncode, detail[-1] if detail else "no message")
        )
    return parse_ls_remote(out.decode("utf-8", "replace"))


def latest(releases: Sequence[Release]) -> Optional[Release]:
    """The highest release, or ``None`` for an empty sequence."""
    return max(releases, key=lambda release: (release.version, release.tag)) if releases else None


def _isolated_env() -> Dict[str, str]:
    env = dict(os.environ)
    for name in ("DISPLAY", "GIT_DIR", "GIT_WORK_TREE", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"):
        env.pop(name, None)
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="false",
        SSH_ASKPASS="false",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes",
        LC_ALL="C",
    )
    return env
