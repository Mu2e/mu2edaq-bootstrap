# Installing, building and testing mu2edaq-bootstrap

Every section says where its commands run:

- **operator laptop**: your workstation with a checkout of this repository;
- **operator host**: a Linux machine inside the lab network where you run the fleet tools as yourself (for example
  mu2e-mgr-01); the instructions are the same as for the laptop;
- **DAQ account**: a shell as the group account itself (mu2eshift, mu2edcs, ...) on a DAQ host.

The login environment that ends up in the DAQ accounts needs no Python and is never built: an account installs a
signed release tag with the POSIX sh tool `mu2edaq-dotfiles`. Python, CMake and the test suite exist only on the
operator side.

## 1. Requirements

| Side | Required | Optional |
|---|---|---|
| Operator laptop / host | Python 3.9 or later, PyYAML 5.4+, git, OpenSSH client with GSSAPI, MIT or Heimdal Kerberos client (`kinit`, `klist`) | pytest 7+ (6.2 works), CMake 3.16+, Docker (container suites), shellcheck, mandoc, groff, tcsh, dash, Homebrew bash 5 on macOS |
| DAQ account | POSIX `/bin/sh`, bash 4.2-5.2, git 2.31+, gpg 2.2+, curl 7.61+, OpenSSH 8.0+, `kinit`/`klist`, `sha256sum` (or `shasum`), coreutils `timeout` | tcsh 6.22+ (csh accounts), tmux; gh, bao and uv are installed in user space by the packages step when missing |

Supported target platforms: AlmaLinux 9 (bash 5.1, tcsh 6.22, OpenSSH 9.9) and AlmaLinux 10 (bash 5.2, tcsh 6.24),
x86_64. macOS (bash 3.2, tcsh 6.21) is a development platform: everything runs, slower, and features that need bash
4 degrade silently. Windows 11: use WSL; there is no native Windows target (the DAQ cluster is Linux).

## 2. Bootstrap the operator side (operator laptop or host)

```sh
git clone https://github.com/Mu2e/mu2edaq-bootstrap.git
cd mu2edaq-bootstrap
./bootstrap.sh                        # creates ./venv (Python >= 3.9), pip install -e '.[dev]'
./bootstrap.sh --help                 # options: --python PY, --recreate, --version
```

`bootstrap.sh` creates `venv/` in the checkout if it is missing, upgrades pip, installs this checkout editable with
the `dev` extra (PyYAML, pytest) and checks the imports. Re-running it upgrades in place; `--recreate` rebuilds the
venv; `--python python3.9` (or `PYTHON=python3.9`) picks the interpreter of a new venv. The launchers
`bin/mu2edaq-dotfiles-deploy` and `bin/mu2edaq-dotfiles-report` use `venv/bin/python` when it exists, else
`python3` with `src/` on `PYTHONPATH`; they exit 3 without Python 3.9 and PyYAML.

Without the script:

```sh
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt     # or: venv/bin/pip install -e '.[dev]'
```

On an AlmaLinux 9 host the system packages are enough: `sudo dnf install python3 python3-pyyaml python3-pytest`.

**Behind the Fermilab TLS-inspecting proxy** (Zscaler on managed laptops), pip and Docker fail with "unable to get
local issuer certificate". Export the proxy's root CA once and point the tools at it:

```sh
security find-certificate -a -c Zscaler -p /Library/Keychains/System.keychain > ~/extra-ca.pem   # macOS
PIP_CERT=~/extra-ca.pem ./bootstrap.sh
```

## 3. Build and test (operator laptop or host)

### pytest

```sh
venv/bin/pytest                                   # the whole hermetic suite (about 3700 tests)
venv/bin/pytest -m "not slow"                     # what the macOS CI job runs
venv/bin/pytest tests/unit                        # what the ubuntu CI job runs (Python tools, static checks)
venv/bin/pytest tests/shell/test_A4_install.py -k dry_run      # one file, one selection
MU2EDAQ_TEST_BASH=/opt/homebrew/bin/bash venv/bin/pytest       # macOS: run the bash >= 4 tests too
```

The tests drive real shells (bash, sh, dash, tcsh) in temporary homes with recording shims for kinit, klist,
kdestroy, curl, gpg, bao and ssh, and a fake fleet for the fleet tools; they touch neither your home nor the
network. Missing shells (tcsh, dash) skip the tests that need them. Details: `docs/TESTING.md`.

### Container suites (AlmaLinux 9 and 10; needs Docker)

```sh
tests/container/run.sh alma9 -q                   # full suite on EL9 (bash 5.1, tcsh 6.22), no network
tests/container/run.sh alma10 -q                  # EL10 (bash 5.2, tcsh 6.24)
MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9 tests/shell/test_A1_*.py   # reuse the image, some files
MU2EDAQ_TEST_CA_FILE=~/extra-ca.pem tests/container/run.sh alma9               # behind the Zscaler proxy
```

Run both container suites before any release: they are the target platforms. The image copies the tree to `/work`
and runs pytest as an unprivileged user with `--network none`; the extra CA file is trusted only while the image
installs packages. Other variables: `MU2EDAQ_DOCKER`, `MU2EDAQ_TEST_NETWORK`, `MU2EDAQ_TEST_PLATFORM`
(`linux/amd64` to run the x86_64 packages under emulation on Apple silicon), `MU2EDAQ_TEST_IMAGE`.

### CMake and ctest

```sh
cmake -S . -B build                    # configure (nothing to compile; LANGUAGES NONE)
cmake --build build                    # no-op; "cmake --build build --target venv" runs ./bootstrap.sh
ctest --test-dir build -L quick --output-on-failure    # tests/unit, shellcheck, mandoc and groff on every
                                                       # man page, render-config/-tracker checks (minutes)
ctest --test-dir build --output-on-failure             # everything: adds tests/shell, tests/fleet, tests/integration
```

ctest uses `venv/bin/python` when it existed at configure time, else the first `python3` on `PATH` that is >= 3.9
and has PyYAML and pytest, else what CMake's FindPython3 finds (configure warns when that one lacks them); override
with `-DMU2EDAQ_PYTHON=...`;
`-DMU2EDAQ_PYTEST_ARGS="-ra -m 'not slow'"` passes extra pytest arguments. The shellcheck and mandoc tests are
reported as disabled when the tool is missing.

### Static checks that CI runs

```sh
python3 tests/helpers/shellfiles.py --shellcheck runtime home share/remote tests/fakes tests/container
python3 tools/render-config.py --check            # runtime/generated/ is current
python3 tools/render-tracker.py --check           # tracker HTML and matrix are current
python3 tools/gen-legacy-fingerprints.py --validate
mandoc -T lint -W warning man/man*/*.[1-9]
```

### After a configuration change

`runtime/generated/` is rendered from `config/*.yaml`, `ssh/config.d/` and `share/legacy-fingerprints.json` and is
committed (the login runtime never reads YAML). After editing any of them:

```sh
python3 tools/render-config.py && python3 tools/render-config.py --check
git add config runtime/generated     # in the same commit
```

## 4. Optional: install the operator tools and man pages with CMake (operator laptop or host)

```sh
cmake -S . -B build && cmake --install build --prefix ~/.local
man mu2edaq-dotfiles-deploy          # ~/.local/share/man is on MANPATH (in the managed environment too)
```

This installs `~/.local/bin/mu2edaq-dotfiles-{deploy,report}` (symlinks to the launchers in
`~/.local/share/mu2edaq-bootstrap/bin/`), the tree they need, the man pages and the documentation. An installed
copy is not a git checkout: give the deploy tool a clone with `--checkout DIR` and a `--runs-dir DIR`. It does
**not** install the login environment into any account. A DAQ account needs no CMake for the man pages: every release
carries them (`~/.mu2edaq/current/man`, on `MANPATH` in every managed shell, contract 1.5), so `man mu2edaq-dotfiles`
and `man mu2edaq-bootstrap` work there after the install.

## 5. Install into one account by hand (DAQ account)

Run these as the account, on a host of the account's home (on MC-2 any host: the home is mu2e-mgr-01's NFS
export). The account needs git and gpg on `PATH`.

```sh
# 1. The clone, detached at the release tag. The work tree must be clean.
git clone https://github.com/Mu2e/mu2edaq-bootstrap.git ~/.mu2edaq/bootstrap
git -C ~/.mu2edaq/bootstrap checkout --detach v0.9.0

# 2. The trust anchor: the pinned release-signer fingerprint. Compare it with config/release-signers.fpr of
#    YOUR OWN checkout (operator side), not with the clone you just made.
FPR=B94450DBD9531A10F22952440C158B13A02A4BF4

# 3. Dry run: verify the tag, stage and smoke-test in a temporary directory; nothing changes in the home.
~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version v0.9.0 --trust-fingerprint "$FPR" --dry-run

# 4. Install. Legacy login files are backed up to ~/.mu2edaq/backups/<UTC>/ and adopted.
~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version v0.9.0 --trust-fingerprint "$FPR"

# 5. Check in a new login shell.
exec bash -l
mu2edaq-dotfiles status
mu2edaq-dotfiles verify
mu2e-whoami
```

What the install does (`man mu2edaq-dotfiles`): verifies the annotated, GPG-signed tag against the pinned list,
builds the release from `git archive` of the verified commit under `~/.mu2edaq/releases/<tag>-<UTC>/`, smoke-tests
it on this host (every non-interactive shell must stay silent; exit 7 activates nothing), backs up and replaces
`.bashrc .bash_profile .bash_logout .profile .cshrc .login .logout .gitconfig .ssh/config`, moves secret-looking
exports of a legacy `.profile`/`.bashrc` into `~/.mu2edaq/secrets.env` (by name only) and `safe.directory`
entries into `~/.gitconfig.local`, swaps `~/.mu2edaq/current` atomically, pins the signer list, and runs the
supporting-packages step (`--no-packages` skips it). A first install without `--trust-fingerprint` is exit 6 "no
pinned release signers". A verification that fails for an environment reason (a timeout, gpg or git missing, no
clone, the tag or the commit not in the clone) is exit 4; only a trust failure is exit 6. Without `--version` the
install takes the newest annotated `vX.Y.Z` tag of the clone that verifies (at most three candidates, newest
first). The JSON report of the install: add `--json`.

Development install of a working tree into a scratch home (never into a real account):

```sh
runtime/bin/mu2edaq-dotfiles install --source . --home /tmp/h --allow-unsigned-dev --yes --no-packages --json
```

## 6. Install across the fleet (operator laptop or host)

```sh
kinit you@FNAL.GOV                                   # >= 60 min left; operator principal in the accounts' .k5login
export MU2EDAQ_DOTFILES_INVENTORY=../mu2edaq-cluster-tools/config/mu2e_daq.yaml
bin/mu2edaq-dotfiles-report --all-accounts --out reports/baseline          # read-only baseline (gate G1)
bin/mu2edaq-dotfiles-deploy sandbox --targets mu2eshift@mu2e-mgr-01        # throwaway home, real home untouched
bin/mu2edaq-dotfiles-deploy canary --targets mu2eextmon@mu2e-mgr-01        # install, checklist, pause
bin/mu2edaq-dotfiles-deploy install --dry-run --wave W1 --hosts 'mu2e-mc1-worker-{02..16}' --all-accounts
bin/mu2edaq-dotfiles-deploy install --wave W1 --version v0.9.0 --hosts 'mu2e-mc1-worker-{02..16}' --all-accounts
```

The deploy tool passes `config/release-signers.fpr` of its checkout as `--trust-fingerprint` and installs once per
home domain (all MC-2 hosts share mu2e-mgr-01's home). The full workflow with gates, print mode, rollback and the
emergency switch is in `docs/OPERATIONS.md`; options and settings in `man mu2edaq-dotfiles-deploy` and
`.env.example`.

## 7. Uninstall and recover

### One account (DAQ account)

```sh
mu2edaq-dotfiles uninstall --restore latest      # remove the managed files and releases; restore the legacy files
mu2edaq-dotfiles rollback                        # back to the previous release
~/.mu2edaq/current/bin/mu2edaq-dotfiles repair   # restore managed files, fix a dangling current
```

`repair` runs from an installed release: `~/.mu2edaq/current/bin/`, or `~/.mu2edaq/releases/<id>/bin/` when `current`
is missing or dangles (`ls ~/.mu2edaq/releases`). Never run it from the clone `~/.mu2edaq/bootstrap`: its work tree is
not verified code. A clone that repair has to re-create is checked out only at the installed commit, and only when
the installed release's verifier accepts the installed tag (otherwise it is left without a checkout: exit 6, or 4
for an environment failure).

`uninstall` keeps `~/.mu2edaq/local/`, `secrets.env`, `state/` (trust, history), `backups/`, the clone, the package
checkouts and the `*.local` files. `--restore latest` restores the legacy files over all backup sets (newest copy of
each path wins); `--restore <UTC>` restores one set.

### Fleet (operator laptop or host)

```sh
bin/mu2edaq-dotfiles-deploy rollback --run <run-id> --yes            # undo one deploy run
bin/mu2edaq-dotfiles-deploy uninstall --restore latest --targets ACCOUNT@HOST
bin/mu2edaq-dotfiles-deploy disable --hosts mu2e-mgr-01 --accounts mu2eshift   # emergency: safe mode
```

### A login that does not work (from any machine)

```sh
ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'
```

This starts a bash login shell in safe mode (system defaults plus a minimal `PATH`) from any login shell, tcsh
included. Then `mu2edaq-dotfiles disable`, `rollback` or `repair` as above. `docs/OPERATIONS.md` has the full
account runbook.
