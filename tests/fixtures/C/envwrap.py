"""Test fixture (stream C): the fake fleet's env -i rewrite for login-mode payloads (see bin/env)."""

import importlib.util
import os
import sys
from pathlib import Path

FAKEFLEET = Path(__file__).resolve().parents[2] / "fakes" / "lib" / "fakefleet.py"
REAL_ENV = "/usr/bin/env"


def main(argv):
    spec = importlib.util.spec_from_file_location("mu2edaq_fakefleet_envwrap", str(FAKEFLEET))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    context = {k: v for k, v in os.environ.items() if k.startswith(("SHIM_", "FAKE_"))}
    command = module.rewrite_env_command(["env"] + list(argv), context)
    os.execv(REAL_ENV, [REAL_ENV] + command[1:])


if __name__ == "__main__":
    main(sys.argv[1:])
