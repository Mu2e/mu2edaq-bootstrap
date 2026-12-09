# CLAUDE.md — mu2edaq-bootstrap

## 1. Project overview
Managed, signed, hash-manifested login environment (bash, sh, csh/tcsh at parity) for the Mu2e DAQ group
accounts on the DAQ cluster, plus Python operator tools that deploy it to one account or the whole fleet
(`mu2edaq-dotfiles-deploy`) and report its state (`mu2edaq-dotfiles-report`). Production infrastructure: a broken
rc file locks shifters out and any output from a non-interactive shell breaks scp and otsdaq, so correctness beats
features. Status: 0.9.0 release candidate (contract 1.6 since, 0.9.1 unreleased), rollout gated (G0 signed tag,
G1 baseline, G2 sandboxes, G3 canaries and user pause, G4 waves); progress in `docs/rollout/ROLLOUT-TRACKER.html`.

**Read first:** `docs/INTERFACES.md` (binding contract, wins over everything else; section 17.1 holds the captain's
decisions), `docs/DESIGN.md` (rationale and detailed design), `docs/REQUIREMENTS.md` (the user's requirements),
`docs/rollout/handoff/*.md` (what each stream delivered, its requests and open issues; X.md lists the integration
defects already fixed). User documentation: `README.md`, `INSTALL.md`, `docs/{ARCHITECTURE,OPERATIONS,TESTING,
OPENBAO}.md`, `man/` (start with `man -l man/man7/mu2edaq-bootstrap.7`).

## 2. Setup and running
Operator laptop or host (Python >= 3.9; nothing on a DAQ account needs Python):
```
./bootstrap.sh                          # ./venv with PyYAML + pytest (pip install -e '.[dev]'); --help
venv/bin/pytest                         # whole hermetic suite (~3600 tests; macOS ~45 min); -m "not slow" for less
tests/container/run.sh alma9            # full suite in AlmaLinux 9 (and alma10); MU2EDAQ_TEST_CA_FILE behind Zscaler
cmake -S . -B build && ctest --test-dir build -L quick    # unit tests, shellcheck, mandoc/groff, render checks
python3 tools/render-config.py          # after any change to config/*.yaml, ssh/config.d, legacy fingerprints
bin/mu2edaq-dotfiles-deploy --show-config ; bin/mu2edaq-dotfiles-report --help
```
Per account on a DAQ host (first install needs the pinned signer):
`~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version vX.Y.Z --trust-fingerprint FPR`.
Recovery from anywhere: `ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'`.

## 3. Architecture
- `home/` frozen stubs (stub API 1) → `~/.mu2edaq/current/init/*` drivers (one for bash+sh, one for tcsh) →
  numbered fragments in `runtime/sh.d` and `runtime/csh.d` (ENV phase 00-19 in every shell, builtins only, silent;
  INTERACTIVE 20-89) → `mu2edaq-tail` last. tcsh cannot contain errors: csh files must not fail.
- `runtime/libexec/*` helpers (POSIX sh; tail is bash) do everything that forks or can block, bounded by
  `df_timeout`; with `--sh`/`--csh` they print only eval-able code, all at the end.
- `runtime/bin/mu2edaq-dotfiles` installs immutable releases under `~/.mu2edaq/releases/` from `git archive` of a
  verified, GPG-signed `vX.Y.Z` tag, smoke-tests them, swaps the `current` symlink atomically, writes the sha256
  MANIFEST, pins the signer list in `state/trust-pinned/`.
- `config/*.yaml` is rendered at release time into `runtime/generated/` (`tools/render-config.py`, D24; committed,
  CI checks it).
- `src/mu2edaq_bootstrap/` operator tools (Python 3.9, stdlib + PyYAML): ssh fan-out
  (`ssh -F run_cfg ... 'exec /bin/sh -s'`) with base64 POSIX payloads; one scheduler thread, daemon worker threads
  under semaphore caps (total 12, per jump host 4 (max 8), per host 2, per home domain 1) plus per-host pacing of
  new connections (3 per 60 s) with throttled retries (contract 1.6); root first on mgr and mc1-worker, one root
  session per host for all accounts; runs and journal in `runs/<id>/`; report rules in `report/rules.py` (49 codes).
- Details and diagrams: `docs/ARCHITECTURE.md`.

## 4. Configuration schema
Login knobs `MU2EDAQ_DOTFILES_<KNOB>` (shell variables, never exported): environment > `~/.mu2edaq/dotfiles.env`
> `config/defaults.yaml` (rendered) > built-in. Full table: `docs/INTERFACES.md` §5, `man defaults.yaml`.
```yaml
# config/defaults.yaml
env:                       # ENV phase, every shell
  PATH_PREPEND: "$HOME/.local/bin"
interactive:
  KRB_PURGE_SHARED: always # D22 default, re-confirm at G3
  VAULT_LOGIN: "off"       # stays off until the OpenBao server side is ready (docs/OPENBAO.md)
  UPDATE_MODE: prompt      # prompt | notify | off
```
Fleet tools: CLI > `MU2EDAQ_DOTFILES_*` env > `.env` (`--env-file`, `<repo>/.env`, `~/.config/mu2edaq/bootstrap/.env`)
> YAML (`--config`, `~/.config/mu2edaq/bootstrap/fleet.yaml`, `config/fleet.yaml`) > defaults
(`settings.FLEET_DEFAULTS` + deploy's `DEPLOY_OPTIONS`); template `.env.example`; `--show-config`. A fleet setting
never reuses a login knob name. Inventory: `--inventory` or `MU2EDAQ_DOTFILES_INVENTORY` (environment only).

## 5. Testing
pytest drives real shells (bash, sh, dash, `bash --posix`, tcsh) in temporary HOMEs with recording shims for
kinit/klist/kdestroy/curl/gpg/bao/ssh/getent/findmnt/runuser/hostname/id/stat (`tests/fakes/bin`) and a fake
fleet. Layers: `tests/unit`, `tests/shell`, `tests/fleet`, `tests/integration` (real install of this tree);
containers `tests/container/run.sh alma9|alma10`; `tests/live` (none yet) only with `MU2EDAQ_LIVE=1`. Markers
`shell csh pty slow container live needs_bash5` (strict). Harness API: `tests/helpers/README.md`,
`tests/fakes/README.md`; overview `docs/TESTING.md`. Non-interactive shells must print nothing, touch nothing and
leave stdin alone. Run both container suites before any release. CI (`.github/workflows/ci.yml`, actions pinned by
SHA): unit on ubuntu (3.9, 3.12), macOS smoke, alma9/alma10 containers, shellcheck, render checks, mandoc, tag/VERSION.

## Rules for contributors (humans and agents)
- Stay inside the paths your stream owns (`docs/INTERFACES.md` §1); request others via `docs/rollout/handoff/`.
- Never commit secrets, person principals, `.k5login` contents or keytabs (public repo).
- Never `git add -A`; add explicit paths.
- Non-interactive paths: builtins only, zero output, no stdin consumption.
- Man pages (`man/manN/`, man(7) macros, `.TH NAME N "date" "mu2edaq-bootstrap X.Y.Z" "Mu2e DAQ Manual"`) must stay
  clean under `mandoc -T lint` and `groff -mandoc -Tutf8 -ww -z`; derive options from the code, not from memory.
- Releases: `git tag -s -u <release key> vX.Y.Z` with `VERSION` = `X.Y.Z` (docs/OPERATIONS.md §4).
