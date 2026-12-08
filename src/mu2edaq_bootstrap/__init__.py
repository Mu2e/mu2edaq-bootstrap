"""mu2edaq-bootstrap operator tools: fleet deploy and diagnostics for the managed login environment.

Core modules (stream B, docs/INTERFACES.md section 14.2), consumed by ``deploy`` (stream C) and
``report`` (stream D):

==============  =====================================================================================
``settings``    option resolution, CLI > ``MU2EDAQ_DOTFILES_*`` env > ``.env`` > YAML > default,
                with the source of every value recorded (``--show-config``)
``inventory``   mu2edaq-cluster-tools ``mu2e_daq.yaml`` merged by host, overrides, host classes
``accounts``    ``config/accounts.yaml``
``selectors``   ``--hosts/--groups/--host-class/--accounts/--targets`` and ``--exclude-*``
``versions``    strict, annotated ``vX.Y.Z`` release tags from ``git ls-remote``
``sshcmd``      the per-run ssh_config (GSSAPI only, no delegation, ControlMaster on jumps) and argv
``classify``    ssh failure classification (``REACH``), jump failure versus target failure
``payload``     the POSIX sh payload read by ``exec /bin/sh -s`` and its output framing
``executor``    bounded parallel execution (total, per jump, per host, per home domain)
``access``      login/root access order per host class, root fallback policy
==============  =====================================================================================

Everything here is Python 3.9 compatible and uses only the standard library plus PyYAML.
Nothing in this package runs on a target host; remote work is always a POSIX sh payload.
"""

from pathlib import Path

__all__ = ["__version__"]


def _read_version() -> str:
    """Return the version from the checkout's VERSION file, else the installed metadata, else 0.0.0."""
    try:
        return (Path(__file__).resolve().parents[2] / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    try:
        from importlib.metadata import version

        return version("mu2edaq-bootstrap")
    except Exception:  # noqa: BLE001 - any metadata failure means "unknown"
        return "0.0.0"


__version__ = _read_version()
