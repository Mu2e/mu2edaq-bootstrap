# Hand-off: stream E (test harness, fakes, containers, CI)

Branch `feat/test-harness`. Delivered paths: `pytest.ini`, `tests/conftest.py`, `tests/helpers/*`,
`tests/fakes/*`, `tests/container/*`, `.github/workflows/ci.yml`, `tests/unit/test_E_*.py`.
Usage: `tests/helpers/README.md` (harness API, fixtures, markers) and `tests/fakes/README.md`
(shim contract, fake fleet topology schema).

Verified on 2026-12-08: macOS (bash 3.2.57, tcsh 6.21, dash, Python 3.12, pytest 9.0.2)
190 passed, 8 skipped (7 container-only, 1 needs_bash5); `tests/container/run.sh alma9`
(AlmaLinux 9.9, Python 3.9.25, pytest 6.2.2, bash 5.1.8, tcsh 6.22.03) 198 passed;
`tests/container/run.sh alma10` (AlmaLinux 10.3, Python 3.12.16, pytest 7.4.3, bash 5.2.26,
tcsh 6.24.10) 198 passed; actionlint on `ci.yml` clean; shellcheck clean. The GitHub jobs
themselves have not run yet (nothing is pushed).

## Requests to the captain (`docs/INTERFACES.md`)

1. **§9.1 / §9.2: MANIFEST_SHA256 is circular.** §9.1 says MANIFEST covers every regular file
   of the release except MANIFEST, so it covers `INSTALLED.*`, while `INSTALLED.*` must carry
   the MANIFEST's sha256. The harness uses: MANIFEST covers `INSTALLED.*`, and
   `MANIFEST_SHA256` = sha256 of the MANIFEST text without its three `INSTALLED.*` lines.
   Please write one rule into §9.2 (that one, or "INSTALLED.* are not covered and
   MANIFEST_SHA256 hashes the whole MANIFEST"); A4 and A5 must agree, and I will align
   `layout.make_installed_home`.
2. **§9.1 sort key.** "sorted with LC_ALL=C" can be read as sorting whole lines, which sorts by
   hash. The harness sorts by path in byte order. Please say "sorted by path (LC_ALL=C)".
3. **§15 additive extensions** (no existing call changes meaning), please record them:
   - `run_pty(kind, home, script, env, timeout, *, login=False)`; steps may be
     `(expect, send, step_timeout)`; returns a `Transcript` (str) with `.raw`, `.rc`, `.secs`.
   - shim controls `SHIM_<NAME>_STDERR_FILE` and `SHIM_<NAME>_PASSTHROUGH=1` next to RC,
     STDOUT_FILE and SLEEP; `SHIM_RECORD_ENV`; `SHIM_KRB5_ROOT` (relocates `/tmp/krb5cc*`).
   - a 13th shim, `stat`: GNU `stat -c/--printf/-t/-f` emulation on fake fleet hosts (C's probe
     needs owner and inode, also on macOS); outside a fleet it execs the real stat unchanged.
4. **§15 container package list.** The images also install `dnf-plugins-core epel-release
   hostname tar gawk sed grep file`, and `dash ShellCheck mandoc` from EPEL (present for both
   EL9 and EL10 today). dash is needed for the §0 rule "must run under dash"; please list it.
5. **§0 tcsh reference.** EL10 ships tcsh 6.24.10 (the alma10 image), not 6.22. Suggest
   "6.22 (EL9), 6.24 (EL10); tests also run 6.21 (macOS)".

## Requests to A4 (installer)

6. **Release layout details the harness had to choose** (§2 leaves them open); confirm or tell
   E, and the harness follows:
   - the release's `home/` holds the rendered stubs under the repo names without `.in`
     (`bashrc`, `bash_profile`, ..., `gitconfig`, `ssh_config`);
   - `init/*.in` are rendered to `init/*` and the `.in` files are not kept;
   - `INSTALLED.*` values: `VERSION` is `v<VERSION file>`, `COMMIT` 40 zeros (harness),
     `INSTALLED_AT` compact UTC, `INSTALLED_BY` `<account>@harness`, `HOST_CLASS` `mc2`,
     `SIGNER_FPR` and `DEPLOY_RUN` empty.

## Requests to F (docs)

7. CLAUDE.md section 5 and `docs/TESTING.md`: point to `tests/helpers/README.md` and
   `tests/fakes/README.md`, and document the run.sh variables, in particular
   `MU2EDAQ_TEST_CA_FILE`. On the Fermilab network Docker Desktop's traffic passes a Zscaler
   TLS-inspecting proxy, so image builds fail with "unable to get local issuer certificate"
   until the public Zscaler root CA is given:
   `security find-certificate -a -c Zscaler -p /Library/Keychains/System.keychain > ~/extra-ca.pem`
   then `MU2EDAQ_TEST_CA_FILE=~/extra-ca.pem tests/container/run.sh alma9`. The CA is trusted
   only while packages install; the test run itself has no network.
8. macOS developers with Homebrew bash can run the bash 4+ tests with
   `MU2EDAQ_TEST_BASH=/opt/homebrew/bin/bash venv/bin/pytest`.

## Notes for the stream owners (no change requested)

- **All shell streams:** CI runs `python3 tests/helpers/shellfiles.py --shellcheck runtime home
  share/remote tests/fakes tests/container` at shellcheck's default severity (style). `*.sh`
  files and the sh stubs are checked as POSIX sh whatever their shebang. A non-constant `.` /
  `source` needs a `# shellcheck source=...` (or `source=/dev/null`) directive, else SC1090/SC1091
  fail the job. `*.csh` files are not shellchecked (A2: `tcsh -n`).
- **A1 (sh/bash), platform facts measured here:**
  - EL9: `dash -l` sources `/etc/profile`, whose `profile.d/lang.sh` has bash-only syntax;
    dash aborts there and never reads `~/.profile` (argv[0] `-dash` behaves the same).
  - `bash --posix -l` reads no profile at all (3.2 and 5.x); `bash --posix -i` reads `$ENV` on
    bash >= 4 but `~/.bashrc` on macOS bash 3.2.
  - bash run by sshd sources `~/.bashrc` when `SSH_CLIENT` is set (EL, Debian and the macOS
    build); the fake ssh reproduces it.
  - `bash -i` without a terminal prints two job-control lines on bash 5; `run_shell(...,
    interactive=True)` removes exactly those lines. For exact terminal output use `run_pty`.
  - A ^C must wait until the target is running: see the run_pty notes in the helpers README.
- **A2 (tcsh):** `tcsh -l` cannot be combined with other flags; `run_shell(..., login=True)`
  starts tcsh with argv[0] `-tcsh` (reads `.cshrc` then `.login`). `tcsh -i -c` never sets
  `$prompt`, so interactive tcsh runs read the command as their first stdin line and print
  their prompts on stdout. EL's `/etc/csh.cshrc` exports `DEBUGINFOD_*` through profile.d.
- **A3 (Kerberos/identity):** the fake klist/kdestroy wording and exit codes match MIT krb5 on
  EL9/EL10 (checked in the containers: kdestroy without a cache prints the message and exits
  0). Use `SHIM_ID_UID`/`SHIM_ID_USER` plus `SHIM_KRB5_ROOT` for session-helper tests so no file
  lands in the real `/tmp`. Fake keytabs are text files (one principal per line).
- **C and D (deploy/report):** the fake fleet runs the 14.3 protocol end to end, including the
  root path (`runuser -u <acct> -- env -i ... PATH=/usr/bin:/bin /bin/sh <script>`; the fake
  runuser keeps the fakes first on that PATH). Paths seen remotely are sandbox paths; ownership
  is reported through `stat` only (not `ls -l`); `ProxyCommand` and `-W` are not supported; `-q`
  is ignored. Each ssh session also writes an `exit` record (rc, result, host, user, jumps,
  secs, pid) for outcome and concurrency assertions. `fleet-example.yaml` is a starting
  topology with every failure class.
- **T (tracker):** infrastructure for H-21 (shellcheck job) and H-23 (container suites) is in
  place; H-22 tests can be written against `installed_home`, `run_shell` and `run_pty` now.
