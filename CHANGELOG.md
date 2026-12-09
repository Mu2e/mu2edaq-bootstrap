# Changelog

All notable changes to mu2edaq-bootstrap. Versions are strict, annotated, GPG-signed tags `vX.Y.Z` whose `VERSION`
file equals the tag (decisions D20, D21); see `docs/OPERATIONS.md` section 4 for cutting a release.

## [0.9.0] - unreleased

First release candidate of the managed login environment, contract 1.3 (`docs/INTERFACES.md`, including the
decisions of section 17.1). To be tagged at gate G0 once CI is green on GitHub; `VERSION` is set to `0.9.0` in the
release commit.

### Login runtime (DAQ accounts; POSIX sh, tcsh, one bash helper; no Python)

- Stub API 1, frozen for 1.x: `.bashrc .bash_profile .bash_logout .profile .cshrc .login .logout`, builtins only,
  with a re-entry guard and kill switches (`MU2EDAQ_DOTFILES_DISABLE` in the environment or in bash's command
  string, `~/.mu2edaq/disable`, `disable.<shorthost>`, a dangling `current`) that select safe mode.
- One driver for bash and POSIX sh (bash and sh flavours) and one for tcsh; ENV phase `00-19` in every shell,
  fork-free and silent; INTERACTIVE phase `20-89`; the tail last. Guards against `exit`, `set -e -u -f`, `cd` and
  Ctrl-C in fragments and local drop-ins (sh/bash); tcsh output of helpers evaluated only through
  `lib/evalcode.csh`.
- Fragments `10-path 12-manpath 14-env 20-session 30-identity 40-tools 50-aliases 55-functions 60-prompt
  70-secrets 80-host 85-account` with sh/bash/csh parity; host and account drop-ins; `~/.mu2edaq/local/`.
- `mu2edaq-session`: the Kerberos decision table (D22, D23): person captured from the delegated login ticket, which
  is destroyed; the group keytab's ticket in a private cache that survives logout; identity and Vault token bound
  to the tty; optional SPNEGO Vault login (off).
- `mu2e-identity`, `mu2e-krb`, `mu2e-vault-login`, `mu2e-whoami` (`mu2edaq-identity`); per-shell git identity with
  `user.useConfigOnly` (D5).
- `mu2edaq-secrets` (environment > Vault > `~/.mu2edaq/secrets.env`, parsed, never sourced), `mu2edaq-dotenv`.
- `mu2edaq-tail`: banner, lock state, integrity (full list once per terminal session), update notice, detached
  update check, `[y/N]` update prompt with snooze.
- Managed `~/.gitconfig` (gh credential helper `gh-credential`) and `~/.ssh/config` built from `ssh/config.d`
  fragments per ssh class, reproducing the live mu2e-mgr-01 options; 191 `ssh -G` expectations.

### Installer and trust (`mu2edaq-dotfiles`, POSIX sh)

- `install update status verify diff repair rollback uninstall disable enable doctor version`, exit codes 0-7,
  `--json` documents (`share/schema/{status,installed}-v1.json`).
- Immutable releases under `~/.mu2edaq/releases/`, atomic `current` swap, sha256 MANIFEST, smoke tests on the
  target host before activation, backups and adoption of legacy files (secrets, controlroom block,
  `safe.directory`), retention GC, supporting tools (gh 2.104.0, bao 2.6.6, uv 0.13.13, pinned by sha256) and
  packages (mu2edaq-cluster-tools `t01.01.01`, mu2edaq-shifter-tools `t01.02.00`).
- `mu2edaq-verify-tag`: strict annotated signed tags, `VERSION` = tag, every signing key pinned, private GnuPG
  home, isolated git. `mu2edaq-update-check` pre-verifies candidates in the background.

### Fleet tools (operator side, Python 3.9 + PyYAML)

- `mu2edaq-dotfiles-deploy`: plan, install/update per home domain, verify, sandbox, canary with pause and decision,
  rollback of a run, uninstall, emergency disable/enable through the root path or the out-of-band login, print
  mode with `ingest`, run directories with an append-only journal; exit 5 "waiting for the operator".
- `mu2edaq-dotfiles-report`: read-only collection with a staged status, 48 issue codes with fixes, home domains,
  group x account matrix, `--compare`, `--from-dir`, redacted text/JSON/HTML.
- Shared settings (`config/fleet.yaml`, `.env`, `MU2EDAQ_DOTFILES_*`, CLI) with `--show-config`.

### Documentation and build

- README, INSTALL, ARCHITECTURE, OPERATIONS (runbooks, every issue code), TESTING, OPENBAO; 42 man pages (16
  commands, 18 file formats, 7 library pages, the overview `mu2edaq-bootstrap(7)`), lint-clean with mandoc and
  groff.
- `bootstrap.sh` (`./venv`, `pip install -e '.[dev]'`), `requirements.txt`, `requirements-dev.txt`, `.env.example`,
  thin `CMakeLists.txt` (install of the operator tree and man pages; ctest runs pytest by layer, shellcheck,
  mandoc, groff and the render checks).

### Fixed during integration (stream X; each its own commit)

- Security: deploy installs now run the **installed** release's tooling against the candidate where a release
  exists (OD-2); a first install refuses a clone whose work tree is not clean (`E_CLONE_BROKEN`); the
  `--source` fallback to the candidate clone's signer list is removed, so a first install needs
  `--trust-fingerprint` (OD-1); deploy's git runs no hook, fsmonitor or `ext::` of the clone.
- "Read-only" probes (`gh --version`) wrote `~/.local/state/gh/device-id` into the homes they inspected: every
  third-party version probe now runs in a private scratch HOME.
- The out-of-band recovery line is `exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l` (the older prefix form
  is "Command not found" in tcsh login shells).
- `INSTALLED.json` `commit` may be null only for `dev-*` installs (OD-7); the report's `report.*` settings joined
  the shared table (OD-10); the report and `status` agree on `W_K5LOGIN_MISSING`, `W_KEYTAB_MISSING`,
  `W_SSH_SELECTOR` and `.tcshrc` (OD-11); an install that exits 1 without drift is no longer reported as drift.
- Test robustness on Debian/Ubuntu and under load (readiness markers instead of fixed delays; OD-13: a SIGINT in
  the payload's first moments is delayed, not lost).

### Known open items

Live sandboxes, canaries and waves; the Phase-3b fix pass (OD-3, OD-4, OD-9); mu2edaq-kerberos v1.3.0 held
(`mu2e-krb` refuses until then); D22/D23 and OD-8 to be decided by the user at G3 and G1. See
`docs/OPERATIONS.md` section 6.
