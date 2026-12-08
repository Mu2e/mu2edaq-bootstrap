"""Shared test harness for mu2edaq-bootstrap (owner: stream E, docs/INTERFACES.md section 15).

tests/conftest.py puts ``tests/`` on ``sys.path``, so test modules import these as::

    from helpers.layout import make_installed_home, run_shell, run_pty
    from helpers.shims import read_shim_log
    from helpers.fleet import write_fleet, sandbox_home

See tests/helpers/README.md for the full API and the fixtures in tests/conftest.py.
"""
