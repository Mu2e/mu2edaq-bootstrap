# mu2edaq-bootstrap

Managed login environment for the Mu2e DAQ group accounts (mu2edaq, mu2eshift, mu2edcs, the subsystem and
console accounts: 21 accounts in `config/accounts.yaml`) on the DAQ cluster only. One signed, versioned,
sha256-manifested set of dotfiles for bash, sh and csh/tcsh, installed per account as an immutable release, plus
two Python operator tools that deploy it to one account or the whole fleet (`mu2edaq-dotfiles-deploy`) and
produce a global diagnostic report (`mu2edaq-dotfiles-report`).

**Why.** Until now every account carried its own copy of a `.bashrc` template (shifter-tools `install-login.sh`,
trigger-cluster deploy scripts, hand edits), with five known defects: Ctrl-C at an `ssh-add` prompt skipped the
`kdestroy` of the person's ticket, the person could be picked from someone else's ticket, Kerberos code ran in
non-interactive shells (and could destroy the shared cache otsdaq relies on), the group ticket died at logout, and
`git config --global user.*` raced on the shared NFS homes. This repository replaces that with one release that is
verified before it is installed, checked at every login, and identical on every host class.

**Production infrastructure.** A broken rc file locks shifters out, and any output from a non-interactive shell
breaks scp, rsync and otsdaq. The non-interactive path is therefore builtins only, silent, and never touches
stdin; correctness beats features.

## Status

**0.9.0 release candidate; the rollout is gated.** `VERSION` is `0.9.0`; the signed tag `v0.9.0` is cut at gate G0,
once CI is green on GitHub (`docs/OPERATIONS.md` section 4.1).

| Done | Pending |
|---|---|
| Contract 1.5 (`docs/INTERFACES.md`, decisions of section 17.1) | Gate G0: CI green on GitHub, then the signed tag `v0.9.0` |
| Login runtime (sh/bash, tcsh), helpers, installer, verifier, ssh and git configuration | Gate G1: baseline report of the whole fleet (S-09) and its review (OD-8) |
| Fleet core, deploy and report tools; test harness, fake fleet, containers, CI | Live sandboxes S-01..S-10, canaries C-01..C-06, user pause (G3), waves W1..W7 |
| End-to-end integration (stream X) and the review fix pass (stream R-FIX: 31 findings, one integrity rule set OD-3, verifier exit codes OD-4, one home-domain implementation OD-9) | D-6 (a)/(b): deploy's pre-state through the report's account script, `report-raw/1` records in deploy runs (optional) |
| Documentation and man pages (stream F) | mu2edaq-kerberos v1.3.0 is **held** until the OpenBao setup and keytab migration; until then `mu2e-krb` refuses with one line |

Progress, gates and the compatibility matrix: `docs/rollout/ROLLOUT-TRACKER.html` (rendered from
`docs/rollout/tracker.yaml`). Changes: `CHANGELOG.md`.

## Where things run

| Side | What runs there | Needs |
|---|---|---|
| **Operator laptop** | this checkout, `./bootstrap.sh`, the tests, `mu2edaq-dotfiles-deploy` / `-report` | Python 3.9+, PyYAML, git, OpenSSH with GSSAPI, a Kerberos ticket (`kinit you@FNAL.GOV`) |
| **Operator host** (for example mu2e-mgr-01 as yourself) | the same tools, closer to the cluster; `--print-commands` mode when ssh fan-out must come from elsewhere | the same |
| **DAQ account** (target host) | the stubs in `$HOME`, `~/.mu2edaq/` (clone, releases, state), `mu2edaq-dotfiles`, the helpers | POSIX sh, bash 4.2-5.2, tcsh 6.22+ where used, git, gpg, curl, OpenSSH, MIT krb5 tools. **No Python** |

Every instruction in this repository's documents says which side it runs on.

## Quick start

### Operator laptop or operator host: set up and look at the fleet

```sh
git clone https://github.com/Mu2e/mu2edaq-bootstrap.git && cd mu2edaq-bootstrap
./bootstrap.sh                                   # ./venv with PyYAML and pytest (Python >= 3.9)
venv/bin/pytest -q -m "not slow"                 # hermetic tests without the slow ones (docs/TESTING.md)
kinit you@FNAL.GOV
export MU2EDAQ_DOTFILES_INVENTORY=../mu2edaq-cluster-tools/config/mu2e_daq.yaml
bin/mu2edaq-dotfiles-report --all-accounts --out reports/baseline     # read-only, whole fleet
bin/mu2edaq-dotfiles-deploy plan --targets mu2eextmon@mu2e-mgr-01      # read-only plan
```

The deploy workflow (sandbox, canary, waves, rollback, emergency switch-off) is in `docs/OPERATIONS.md`.

### One DAQ account by hand (run as that account, on the DAQ host)

```sh
git clone https://github.com/Mu2e/mu2edaq-bootstrap.git ~/.mu2edaq/bootstrap
git -C ~/.mu2edaq/bootstrap checkout --detach v0.9.0
FPR=B94450DBD9531A10F22952440C158B13A02A4BF4      # compare with config/release-signers.fpr of your own checkout
~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version v0.9.0 --trust-fingerprint "$FPR" --dry-run
~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version v0.9.0 --trust-fingerprint "$FPR"
exec bash -l                                       # new shell: banner, then
mu2edaq-dotfiles status && mu2e-whoami
```

A first install needs the pinned release signer (`--trust-fingerprint`); later updates are offered at login and
verified against the account's own pinned list.

### When a login is broken (from any machine)

```sh
ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'   # safe mode, also from tcsh accounts
mu2edaq-dotfiles rollback        # or: touch ~/.mu2edaq/disable ; or: ~/.mu2edaq/current/bin/mu2edaq-dotfiles repair
```

`repair` runs from the installed release (`~/.mu2edaq/releases/<id>/bin/mu2edaq-dotfiles repair` when `current` is
broken), never from the clone `~/.mu2edaq/bootstrap`, whose work tree is not verified code.

## Documentation

| Document | For | Content |
|---|---|---|
| [INSTALL.md](INSTALL.md) | operators, developers | bootstrap, build, tests, install into one account and across the fleet, uninstall, recovery |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | operators, experts | runbooks: fleet rollout, emergencies, every issue code and its fix, per-account recovery, releases, key rotation, tracker |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | developers, reviewers | components, startup phases, data flow, concurrency, trust model, file layout |
| [docs/TESTING.md](docs/TESTING.md) | developers | test layers, harness, markers, containers, CI |
| [docs/OPENBAO.md](docs/OPENBAO.md) | experts | Vault/OpenBao use on the bootstrap side, switch-on procedure |
| [docs/INTERFACES.md](docs/INTERFACES.md) | everyone changing code | **the binding contract** (paths, flags, formats, exit codes); wins over every other document |
| [docs/DESIGN.md](docs/DESIGN.md) | reviewers | decisions D1-D24, rationale, failure behaviour, performance budget, gates |
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | | the original requirements |
| `docs/rollout/` | | tracker, compatibility matrix, the stream hand-offs (`handoff/*.md`) |
| `man/` | everyone | man pages: `man mu2edaq-bootstrap` (overview, section 7), 16 commands (1), 18 file formats (5), 7 library pages (3) |

Read the man pages from the checkout with `man -l man/man1/mu2edaq-dotfiles.1` (Linux) or
`man man/man1/mu2edaq-dotfiles.1` (macOS), or install them (`cmake --install build --prefix ~/.local`, INSTALL.md).
On a DAQ account they come with the release (`~/.mu2edaq/current/man` is on `MANPATH` in every managed shell):
`man mu2edaq-dotfiles`.

## Repository layout

```
home/            frozen stubs (stub API 1) and the gitconfig / ssh_config templates
runtime/         the release: init/ drivers, sh.d/ csh.d/ fragments, lib/, libexec/ helpers, bin/mu2edaq-dotfiles,
                 functions.d/ host.d/, generated/ (rendered from config/, committed)
ssh/config.d/    ssh fragments, selected per ssh class
config/          YAML sources (knob defaults, accounts, host classes, tools, packages, fleet settings) and
                 release-signers.fpr
keys/            release-signers.asc (public keys)
share/           remote account scripts (deploy), report account script and assets, JSON schemas,
                 legacy-fingerprints.json
src/             Python package mu2edaq_bootstrap (fleet tools); bin/ holds their launchers
tools/           render-config.py, render-tracker.py, gen-legacy-fingerprints.py
tests/           unit, shell, fleet, integration; helpers, fakes, containers, fixtures
man/             man1 man3 man5 man7
docs/            this documentation, the contract, the design, the rollout tracker
```

## Deviations from the usual Mu2e DAQ project template

- No C/C++ library or Python bindings: the product is shell rc files plus Python operator tools; nothing needs them.
- Thin CMake: an install and ctest wrapper, nothing to compile.
- No Windows target: the scope is the Linux DAQ cluster; the operator tools run on Linux and macOS (WSL on Windows 11).
- No database, web About/API/sitemap pages, start/stop scripts: there is no service; state lives in files on each
  account, and the report and tracker are static self-contained HTML.

## License

MIT (`LICENSE`). Public repository: never commit secrets, person principals, `.k5login` contents or keytabs.
