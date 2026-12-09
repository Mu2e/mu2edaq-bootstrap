"""Recording shims: locations, environment and log reader (owner: stream E).

The shims themselves are POSIX sh scripts in tests/fakes/bin; their contract is in
tests/fakes/README.md and docs/INTERFACES.md section 15. Python 3.9, standard library only.
"""

import json
import os
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

from .layout import BASE_PATH

TESTS_DIR = Path(__file__).resolve().parent.parent
FAKES_DIR = TESTS_DIR / "fakes"
FAKES_BIN = FAKES_DIR / "bin"
FAKES_LIB = FAKES_DIR / "lib"

#: The shims required by INTERFACES section 15, plus ``stat`` (extension, fleet-only behaviour).
SHIM_NAMES = ("kinit", "klist", "kdestroy", "curl", "gpg", "bao", "ssh", "getent", "findmnt",
              "runuser", "hostname", "id")
EXTRA_SHIM_NAMES = ("stat",)
#: Hooks in tests/fakes/bin that record nothing: ``env`` keeps the fakes and the fleet context through
#: ``env -i`` on a fake fleet host (login-mode payloads; tests/fakes/README.md) and is plain env elsewhere.
HOOK_NAMES = ("env",)


def shim_environment(log_path, base_path=BASE_PATH, python=None):
    # type: (Union[str, Path], str, Optional[str]) -> Dict[str, str]
    """Environment entries that put the fakes first on PATH and record into ``log_path``.

    SHIM_PYTHON is the interpreter running the tests (it has PyYAML), used by the shims that
    hand over to tests/fakes/lib/fakefleet.py.
    """
    return {
        "PATH": "%s:%s" % (FAKES_BIN, base_path),
        "SHIM_LOG": str(log_path),
        "SHIM_PYTHON": python or sys.executable,
    }


def read_shim_log(path, cmd=None, events=("call",)):
    # type: (Union[str, Path], Optional[Union[str, Iterable[str]]], Optional[Iterable[str]]) -> List[dict]
    """Records from a SHIM_LOG file, in order.

    ``cmd`` filters by command name (a string or several); ``events`` selects record kinds:
    ``call`` (one per shim invocation, written by every shim), ``exit`` (the fake ssh's outcome:
    rc, result, host, user, jumps, secs) and ``hang``. ``events=None`` returns everything.
    Records without an ``event`` key count as ``call``.
    """
    path = Path(path)
    if not path.exists():
        return []
    wanted_cmds = None
    if cmd is not None:
        wanted_cmds = {cmd} if isinstance(cmd, str) else set(cmd)
    wanted_events = None if events is None else set(events)
    records = []
    with open(str(path), encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise ValueError("%s:%d: bad shim record %r: %s" % (path, n, line, exc))
            if wanted_events is not None and rec.get("event", "call") not in wanted_events:
                continue
            if wanted_cmds is not None and rec.get("cmd") not in wanted_cmds:
                continue
            records.append(rec)
    return records


def clear_shim_log(path):
    # type: (Union[str, Path]) -> None
    """Truncate a SHIM_LOG file (e.g. between the setup and the action under test)."""
    with open(str(path), "w"):
        pass


def shims_on_path(env):
    # type: (Dict[str, str]) -> bool
    """True when ``env['PATH']`` starts with the fakes directory."""
    return env.get("PATH", "").split(os.pathsep)[0] == str(FAKES_BIN)
