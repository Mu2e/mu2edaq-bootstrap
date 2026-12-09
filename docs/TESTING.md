# mu2edaq-bootstrap: testing

All tests are pytest (Python 3.9+, PyYAML; pytest 6.2 on EL9 or later) and run on the **operator laptop or a
developer machine**, never on a DAQ account. They are hermetic: real shells in temporary homes, recording shims for
every Kerberos, network and signing tool, a fake fleet for ssh, throwaway GPG keys. Nothing touches your home, the
network, a KDC or the release key.

The harness API is documented next to the code: [`tests/helpers/README.md`](../tests/helpers/README.md) (fixtures,
`run_shell`, `run_pty`, `make_installed_home`, markers, containers) and
[`tests/fakes/README.md`](../tests/fakes/README.md) (the shim contract and the fake-fleet topology schema). The
binding summary is `docs/INTERFACES.md` section 15.

## 1. Layers

| Layer | Path | Tests | What it proves |
|---|---|---|---|
| Unit | `tests/unit/` | about 1180 | the Python tools (settings precedence, inventory merge, selectors, ssh argv and config, failure classifier, payload framing, executor caps, deploy CLI, journal, domains, report rules, redaction, schemas), the renderers, the tracker and fingerprint generators, lint of every shell file (shellcheck, `sh -n`, `dash -n`, `bash --posix -n`, `tcsh -n`), the CI workflow and the container runner themselves |
| Shell | `tests/shell/` | about 2330 | the login runtime in real bash, sh, dash, `bash --posix` and tcsh: zero output and intact stdin in every non-interactive mode, also with broken installs and a hanging KDC; fork-free ENV path (recording PATH and `RLIMIT_NPROC=1`); kill switches and safe mode; guards; parity bash/tcsh; idempotence; every row of the Kerberos decision table; identity and git; secrets; dotenv grammar; the installer (every step, every drift policy, adoption, smoke failures, 18 SIGKILL checkpoints, rollback, repair, uninstall, packages, `status --json` against the schema); the verifier fixtures; the update check; the tail and the prompt on a pty; ssh expectations through `ssh -G` |
| Fleet | `tests/fleet/` | 40 | deploy and report end to end on the fake fleet: convergence and no-op second run, concurrency caps reached and never exceeded, root fallback only after `auth_denied`, drift policies, rollback, print mode + `ingest` equal to direct mode, NFS home domains, the report read-only (H-16) and redacted (H-17) |
| Integration | `tests/integration/` | 56 | a REAL install of this tree driven as sshd, scp and a person at a terminal would (13 non-interactive modes silent, the real session helper, identity, git, secrets, adoption of a legacy home, the tail, bash/tcsh parity, `ssh -G` of every expectation row through the installed `~/.ssh/config`, schemas); the signed update cycle with throwaway keys (verify, prompt, rotation, rejection of unsigned and tampered candidates, rollback, the dirty-clone refusal); deploy and report on the fake fleet with a release repository of this tree |
| Container | `tests/container/run.sh alma9\|alma10` | the whole suite | every layer on the target platforms (AlmaLinux 9: bash 5.1, tcsh 6.22, OpenSSH 9.9; AlmaLinux 10: bash 5.2, tcsh 6.24), as an unprivileged user, without network; `container` tests (real `runuser` as root) run only here |
| Live | `tests/live/` (not yet written) | | real hosts; skipped unless `MU2EDAQ_LIVE=1`. The live checks are the sandboxes S-01..S-10 and canaries of `docs/OPERATIONS.md` |

Test IDs of DESIGN C.4 map to files: H-01..H-07, H-09, H-20 `tests/unit/test_B_*`; H-08, H-10..H-14
`tests/{unit,fleet}/test_C_*`; H-15..H-17 `tests/{unit,fleet}/test_D_*`; H-18 (man pages and docs) the CI mandoc job
and ctest's `mandoc-lint`/`groff:*`; H-19 (CMake/ctest) `ctest`; H-21 shellcheck; H-22 `tests/shell` and
`tests/integration`; H-23 the container suites. File names carry the stream that wrote them
(`test_<stream>_*.py`).

The review fix pass (stream R-FIX, contract 1.4) added one regression test per confirmed finding, each failing on
the tree before its fix: `tests/shell/test_R_*.py` (drivers built from the release id, csh interrupts, xtrace around
secrets, the terminal-session binding of Kerberos and identity, install trust and adoption, one integrity rule set,
doctor's notes, the tail, the session's fork and time cost), `tests/fleet/test_R_*.py` (lost sessions and
`E_OUTCOME_UNKNOWN`, rollback settings and transports, local modes, internal errors exit 3),
`tests/unit/test_R_*.py` (report domains through `build_domains`, the gateway's `per_jump` cap, the probe-trust
rule, the print-mode total cap) and `tests/integration/test_R_measure_rig.py`. Tests that need `/proc` or GNU
`timeout(1)` (terminal sessions, hung-KCM bounds, pid counts) run only in the EL images.

The connection fix (contract 1.6) adds `tests/unit/test_P_pacing.py` (the executor's per-host window and throttle
retries with a fast injected clock and rate-limited fake hosts), `tests/unit/test_P_commands.py` (the same in
`commands.sh`), `tests/unit/test_P_root_batch.py` (container, root: one `runuser` session writes each account's
files as that account) and `tests/fleet/test_P_pacing_fleet.py` (21 accounts on a rate-limited mu2e-mgr-01: report
and deploy plan with zero refusals, throttled bursts retried, a refusing host not retried, no root fallback on a
throttle, one root session per host and step). The fake fleet's `rate_limit` host key drives them; the other fleet
fixtures turn pacing off (`MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST=0`).

Contract 1.7 (sandbox measurement, persistent pacing) adds `tests/unit/test_S_sandbox_measure.py` (nearest-rank
median and p95, `added_ms_p95`, the G2 budget flag, redacted heads, show-run, the settings),
`tests/unit/test_S_sandbox_script.py` (`share/remote/sandbox.sh` under sh, dash and `bash --posix`: the empty-home
baseline, samples, heads, `tcsh -l` not installed, a noisy non-interactive shell fails), `tests/unit/test_S_pacing_17.py`
(the window shared by back-to-back and concurrent runs, jump hosts counted unless a master carries them, connect
timeouts judged on the failing host, `-o ControlPath=none`, the master probe against a listening socket, `commands.sh`
seeds and timeout retries) and `tests/fleet/test_S_sandbox_pacing_fleet.py` (a slow, chatty release flagged
`W_LOGIN_BUDGET` with redacted heads in show-run; three runs within one host window; three workers behind a
dropping g2gateway01; a drop after an earlier run throttled and retried). The fake fleet's `rate_limit` has
`style: drop` for limits that drop instead of refusing. Fleet fixtures keep the pacing state in their private
`HOME`.

## 2. Running

```sh
# [operator laptop] after ./bootstrap.sh
venv/bin/pytest                                     # everything (about 3700 tests)
venv/bin/pytest -m "not slow"                       # the macOS CI job
venv/bin/pytest tests/unit                          # the ubuntu CI job (quick)
venv/bin/pytest tests/shell/test_A3_session.py -k delegated -x
venv/bin/pytest -m "shell and not slow" tests/shell/test_A1_*.py
MU2EDAQ_TEST_BASH=/opt/homebrew/bin/bash venv/bin/pytest -m needs_bash5    # macOS with Homebrew bash 5
python3 tests/fixtures/X/measure_login.py --runs 21 --json  # login cost of a real install (DESIGN B.13)

tests/container/run.sh alma9 -q                     # full suite in AlmaLinux 9
tests/container/run.sh alma10 -q
MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9 tests/unit -q          # reuse the image

cmake -S . -B build && ctest --test-dir build -L quick     # unit tests and static checks
ctest --test-dir build                                     # every layer plus the static checks
```

`measure_login.py` installs this tree into a scratch account that carries a one-line `secrets.env` (mode 0600), as
the live accounts do, so `70-secrets` runs in every fresh interactive shell; `--no-secrets` leaves it out. It
reports the median of `--runs N` (default 15) per invocation, added over a home whose only login file is a
`.bashrc` sourcing `/etc/bashrc`; run it inside the test images for target-platform figures.

The lock protocol (INTERFACES §9.5, contract 1.6 (lock)) has its own stress harness,
`tests/fixtures/A0/lock_stress.py`: rounds of N contenders (default 6) on one state directory, by default after
planting a stale lock, each taking `install.lock`, holding an exclusive critical section and releasing it; a round
fails on `FAIL <status>`, `VIOLATION`, `RELFAIL` or anything left behind. `--noise MS` sleeps 0..MS ms before every
protocol step through the test hook `_df_lock_hook`, `--shim-noise MS` around mkdir/mv/rm/rmdir through PATH shims
(any library, also an old one given with `--lib`), `--kill P` kills a contender in a fraction P of the rounds. The
regression tests of the 1.6 (lock) fixes are `tests/shell/test_R_lock_race.py` (`LOCK_LIB=<file>` runs them
against another library, e.g. the 1.5 one, where they fail).

```sh
python3 tests/fixtures/A0/lock_stress.py --rounds 300 --noise 20 --parallel 4      # dash and bash found here
git show 419df89:runtime/lib/common.sh > /tmp/common-1.5.sh
python3 tests/fixtures/A0/lock_stress.py --lib /tmp/common-1.5.sh --shim-noise 20 --rounds 300
LOCK_LIB=/tmp/common-1.5.sh venv/bin/pytest tests/shell/test_R_lock_race.py -m "not slow"   # fails: 1.5
```

Typical durations (stream R-FIX, 2026-12-09): macOS whole suite about 48 min on a loaded host; each container suite
about 16 min. Skips are platform facts and name their reason (`-rs`): bash 3.2 on macOS (`needs_bash5`, `--posix -i`
reading `~/.bashrc`), no `/proc` or `timeout(1)` on macOS, EL's `/etc/profile` stopping `dash -l` before
`~/.profile`, no `checkbashisms` or `shasum` in the images, container-only and root-only tests.

### Container runner variables

| Variable | Meaning |
|---|---|
| `MU2EDAQ_TEST_CA_FILE` | PEM file of extra root CAs, trusted only while the image installs packages. **Needed behind the Fermilab Zscaler TLS-inspecting proxy** ("unable to get local issuer certificate"): `security find-certificate -a -c Zscaler -p /Library/Keychains/System.keychain > ~/extra-ca.pem`, then `MU2EDAQ_TEST_CA_FILE=~/extra-ca.pem tests/container/run.sh alma9`. The test run itself has no network |
| `MU2EDAQ_TEST_NO_BUILD=1` | reuse the existing image, do not build |
| `MU2EDAQ_TEST_NETWORK` | docker network for the run (default `none`) |
| `MU2EDAQ_TEST_PLATFORM` | `docker --platform`, e.g. `linux/amd64` to run the x86_64 packages under emulation on Apple silicon (the DAQ hosts are x86_64; the recorded runs were aarch64) |
| `MU2EDAQ_TEST_IMAGE` | image name without tag (default `mu2edaq-bootstrap-test`) |
| `MU2EDAQ_DOCKER` | container CLI (default `docker`) |

The image copies the repository to `/work` (without `venv/`, `.git` and caches; a throwaway git repository with one
snapshot commit) and runs pytest there as the unprivileged user `dfbuild` with a real home. Inside,
`MU2EDAQ_TEST_CONTAINER=alma9|alma10` enables the `container` tests and `MU2EDAQ_TEST_REQUIRE_SHELLS` turns a missing
shell into a failure instead of a skip. Packages: `bash tcsh python3 python3-pyyaml python3-pytest
krb5-workstation gnupg2 git openssh-clients util-linux coreutils procps-ng diffutils findutils dnf-plugins-core
epel-release hostname tar gawk sed grep file`, plus `dash ShellCheck mandoc` from EPEL.

### Other test variables

| Variable | Meaning |
|---|---|
| `MU2EDAQ_TEST_BASH` | the bash the harness uses (default: the first bash >= 4 on PATH, else `/bin/bash`) |
| `MU2EDAQ_TEST_REQUIRE_SHELLS` | space-separated shell kinds whose absence fails instead of skipping |
| `MU2EDAQ_LIVE=1` | enables `live` tests |
| `MU2EDAQ_UPDATE_GOLDEN=1` | rewrites the report's golden files (`tests/fixtures/D/golden/`) |
| `MU2EDAQ_TEST_SCHEMA_DIR` | alternative directory of the JSON schemas |

## 3. Markers (`pytest.ini`, strict)

| Marker | Meaning |
|---|---|
| `shell` | drives a real POSIX shell or bash through `helpers.layout.run_shell` |
| `csh` | drives tcsh |
| `pty` | needs a pseudo-terminal (`helpers.layout.run_pty`); interactive tcsh tests always do (tcsh is interactive only with a terminal on stdin) |
| `slow` | more than a few seconds; skipped by the macOS CI job |
| `container` | only inside `tests/container/run.sh` |
| `live` | touches real DAQ hosts; skipped unless `MU2EDAQ_LIVE=1` |
| `needs_bash5` | needs bash 4 or later; skipped with macOS `/bin/bash` 3.2 |

Unknown markers are errors (`--strict-markers`).

## 4. The harness in one paragraph

`tests/conftest.py` puts `tests/` and `src/` on `sys.path`. Fixtures: `repo_root`, `tmp_home`, `installed_home`
(`make_installed_home`: a release from `runtime/` with MANIFEST and `current`, without the installer; a test that
edits release files rewrites the MANIFEST with `layout.write_manifest`, which also keeps `INSTALLED.json`
`manifest_sha256` current, since one MANIFEST not matching it is `manifest-corrupt`), `shim_env`
(PATH with `tests/fakes/bin` first and a `SHIM_LOG`), `shim_calls`, `fake_fleet`, `bash_kind`, `in_container`,
`container_only`. `run_shell(kind, home, cmd, interactive, login, env, stdin, timeout)` runs `bash`, `sh`, `posix`,
`dash` or `tcsh` with a controlled environment and raises `ShellTimeout` that tells "still running" from "a child holds
stdout open". `run_pty(kind, home, script, env, timeout, login=)` drives a shell on a real terminal with
`(expect, send[, timeout])` steps. The shims (`kinit klist kdestroy curl gpg bao ssh getent findmnt runuser hostname
id stat`, plus the `env` hook for the fake fleet) append JSON records to `$SHIM_LOG` and are controlled by
`SHIM_<NAME>_RC`, `_STDOUT_FILE`, `_STDERR_FILE`, `_SLEEP`, `_PASSTHROUGH`, `SHIM_RECORD_ENV`, `SHIM_KRB5_ROOT`
(relocates `/tmp/krb5cc*`), `SHIM_ID_UID`/`SHIM_ID_USER` and `SHIM_REAL_PATH`. The fake `ssh` runs the remote
protocol against a YAML topology (`$FAKE_FLEET`, `tests/fakes/fleet-example.yaml`), jump hosts and root mode
included. Test authors: run git with `GIT_CONFIG_GLOBAL=/dev/null`, a throwaway `HOME`/`GNUPGHOME` and
`-c tag.gpgSign=false`, so a developer's global config cannot sign with the real release key.

## 5. CI (`.github/workflows/ci.yml`)

Every `uses:` names an action by its full 40-hex commit SHA (Mu2e organisation policy `sha_pinning_required`; a tag
reference ends the run in `startup_failure`).

| Job | Runs | Notes |
|---|---|---|
| `unit` | `python -m pytest -ra tests/unit` on ubuntu-24.04, Python 3.9 and 3.12 | Ubuntu is not a target: the shell layers run in the containers and on macOS |
| `macos-smoke` | `python -m pytest -ra -m "not slow"` on macos-latest (bash 3.2, tcsh 6.21) | 35 min timeout |
| `container` | `tests/container/run.sh alma9\|alma10 -ra` | the whole suite on the targets (H-23) |
| `shellcheck` | `python3 tests/helpers/shellfiles.py --shellcheck runtime home share/remote tests/fakes tests/container` | default severity; `*.csh` are checked by `tcsh -n` in the tests |
| `render-config` | `tools/render-config.py --check`, `tools/render-tracker.py --check`, `tools/gen-legacy-fingerprints.py --validate` | generated files are current (D24) |
| `mandoc` | `mandoc -T lint -W warning` over `man/` | H-18 |
| `tag-version` | on a `v*` tag: the tag is strict and equals `VERSION` | D20 (it strips white space; the runtime's rule is stricter, INTERFACES 11) |

Gate G0 needs every job green, then the signed tag `v0.9.0` (`docs/OPERATIONS.md` section 4.1).

## 6. Writing tests

- File names `tests/<layer>/test_<stream>_<topic>.py`; fixtures under `tests/fixtures/<stream>/`.
- Python 3.9 syntax only, standard library plus PyYAML and pytest (a test enforces the grammar of the product code).
- A test that needs a shell marks itself `shell`/`csh`/`pty`; one that takes more than a few seconds `slow`.
- Non-interactive behaviour is asserted byte for byte: no output, stdin untouched, no shim call.
- Wait for a readiness marker printed by the child before sending a signal or a Ctrl-C (fixed delays caused the
  load-dependent failures of A2 R12 and OD-13).
- Golden files: `MU2EDAQ_UPDATE_GOLDEN=1`, then review the diff.
