# mu2edaq-bootstrap — interface contract (binding)

This file defines the boundaries between the components and the parallel work streams that build them.
When `docs/DESIGN.md` and this file disagree, **this file wins**. Change it only through the merge captain,
and update every consumer named in the affected section in the same change.

Contract version: **1.7** (the 0.9.x/1.x series; 1.1, 1.2 and 1.3 fold in the Phase-1 and Phase-2 hand-offs, 1.4 the
fixes of the adversarial review and of OD-3, OD-4, OD-9 and OD-14 (stream R-FIX), 1.5 the release preparation of
v0.9.0 (man pages in the release), 1.6 the fix of the first live run (connection pacing, throttled retries, root
first on mgr and mc1-worker), 1.6 (lock) the lock races of CI run 48350991281 and 1.6 (report) the defects of the
baseline report S-09, 1.7 the sandbox measurement of gate G2 (baseline, samples, added p95, output heads) and the
persistent pacing (window across runs, jump hosts, connect timeouts, no ControlMaster for direct sessions) after the
first live G2 sandbox runs, 1.7 (krb collections) the person capture from a KEYRING/KCM collection, see §16; decisions still open are in §17). "Stub API 1" (§3) stays frozen for the whole 1.x
major series.

---------------------------------------------------------------------------------------------------------

## 0. Conventions

- **Shell dialects.**
  - Files named `*.sh`, the `home/` stubs `profile` / `bashrc` / `bash_profile` / `bash_logout`, and every
    `runtime/libexec/*` and `runtime/bin/*` script whose shebang is `#!/bin/sh` are **POSIX sh**.
    They must run under dash and under `bash --posix`.
  - `*.bash` files are bash. Supported versions: 4.2 to 5.2. The reference is EL9 bash 5.1 and EL10 bash 5.2.
    bash 3.2 (macOS) must not produce errors; features that need bash 4 or later degrade silently.
  - `*.csh` files and the `home/` stubs `cshrc`, `login` and `logout` are tcsh. Reference tcsh is 6.22 (EL9) and
    6.24 (EL10); tests also run 6.21 (macOS). A csh that is not tcsh is not supported (`$%`, `:x`, `-t` are tcsh
    features; on EL `/bin/csh` is tcsh), nor is a tcsh build that reads `~/.login` before `~/.cshrc` (A2 §4).
  - `runtime/libexec/mu2edaq-tail` is bash (it needs `read -t`).
- **Python.** Only the operator tools under `src/`, and `tools/`, may use Python. Python 3.9 compatible; standard
  library plus PyYAML >= 5.4 and nothing else. **Nothing that runs on a target host needs Python**; the one
  exception is the optional `packages` step, which runs other packages' own installers.
- **Command-line conventions.** Every executable accepts `-h`/`--help` and `--version`. Configuration precedence
  is **command line > environment > `.env` > YAML config > built-in default**.
- **Public repo.** No secrets, person principals, personal emails, `.k5login` contents or keytab material may be
  committed. Hostnames that already appear in `mu2edaq-cluster-tools/config/mu2e_daq.yaml` or in the live
  ssh config are allowed.
- **Time.** All on-disk timestamps are UTC in the form `YYYYMMDDTHHMMSSZ` (compact) or ISO-8601 with `Z`.
  Epochs are integer seconds.
- **Charset of managed relative paths:** `[A-Za-z0-9._/@+-]`.

## 1. Repository layout and stream ownership

A stream may create or modify only the paths it owns. If a stream needs a change somewhere else, it writes the
request into `docs/rollout/handoff/<stream>.md`; the merge captain applies or delegates it. Tests live in
`tests/<area>/test_<stream>_*.py`, so file names never collide between streams.

| Path | Owner |
|---|---|
| `docs/INTERFACES.md`, `docs/DESIGN.md`, `docs/REQUIREMENTS.md`, `VERSION`, `keys/*`, `config/release-signers.fpr` | captain |
| `config/{defaults,accounts,hosts,host-classes,people,vault,secrets,tools,packages}.yaml` | captain; phase 2: A6 adds `ssh_fragments` to `host-classes.yaml`, A4 fills `tools.yaml` pins |
| `runtime/lib/{core.sh,common.sh,emit.sh}` | A0 (done; captain maintains) |
| `tools/render-config.py`, `runtime/generated/*` (rendered and committed, D24), `tests/unit/test_A0_render_config.py`, `tests/fixtures/A0/*` | A0 in phase 1; **A6 in phase 2** (additive: `ssh-classes.tsv`, `legacy-fingerprints.tsv`, §12, §13) |
| `home/{bashrc,bash_profile,bash_logout,profile}` | A1 |
| `runtime/init/{bash.sh.in,sh.sh.in,shrc.sh,bash_logout.sh}` | A1 |
| `runtime/sh.d/*`, `runtime/functions.d/*.sh`, `runtime/host.d/*.sh`, `runtime/account.d/*.sh` | A1 |
| `home/{cshrc,login,logout}`, `runtime/init/{csh.csh.in,login.csh.in,logout.csh}` | A2 |
| `runtime/csh.d/*`, `runtime/functions.d/*.csh`, `runtime/lib/*.csh`, `runtime/host.d/*.csh`, `runtime/account.d/*.csh` | A2 |
| `runtime/libexec/{mu2edaq-session,mu2edaq-identity,mu2edaq-secrets,mu2edaq-dotenv}`, `runtime/lib/krb.sh` | A3 |
| `runtime/bin/mu2edaq-dotfiles`, `runtime/lib/{install.sh,status.sh,packages.sh}` | A4 |
| `runtime/libexec/{mu2edaq-tail,mu2edaq-integrity,mu2edaq-update-check,mu2edaq-verify-tag}`, `runtime/lib/trust.sh` | A5 |
| `home/{gitconfig.in,ssh_config.in}`, `ssh/config.d/*`, `config/ssh-expectations.yaml` (rendered to `generated/ssh-expectations.tsv`), `runtime/libexec/gh-credential` | A6 |
| `src/mu2edaq_bootstrap/{__init__,settings,inventory,accounts,selectors,versions,sshcmd,classify,payload,executor,access,pacing_state}.py`, `bin/*` | B |
| `src/mu2edaq_bootstrap/{discovery,domains,journal,printer,deploy}.py`, `share/remote/*`, `config/{fleet,inventory-overrides}.yaml` | C |
| `src/mu2edaq_bootstrap/report/*`, `share/report/*`, `share/schema/*` | D |
| `tests/conftest.py`, `tests/helpers/*`, `tests/fakes/*`, `tests/container/*`, `.github/workflows/*`, `pytest.ini` | E |
| `README.md`, `INSTALL.md`, `CHANGELOG.md`, `CLAUDE.md`, `CMakeLists.txt`, `bootstrap.sh`, `.env.example`, `requirements*.txt`, `docs/{ARCHITECTURE,OPERATIONS,TESTING,OPENBAO}.md`, `docs/package.yaml`, `man/**` | F (`pyproject.toml` is shared: the captain made the initial version; B adds entry points) |
| `docs/rollout/{tracker.yaml,ROLLOUT-TRACKER.html,compat-matrix.md}`, `tools/render-tracker.py`, `tools/gen-legacy-fingerprints.py`, `share/legacy-fingerprints.json` | T (captain updates statuses at each merge) |
| `docs/rollout/handoff/<stream>.md` | that stream |

## 2. Installed layout (one per account; `H=$HOME`)

| Path | Mode | Managed | Notes |
|---|---|---|---|
| `H/.bashrc .bash_profile .bash_logout .profile .cshrc .login .logout` | 0644 | yes (MANIFEST) | stub API 1 (§3), real files |
| `H/.gitconfig` | 0644 | yes | rendered from `home/gitconfig.in`; includes `~/.gitconfig.local` |
| `H/.ssh/config` | 0600 | yes | rendered from `home/ssh_config.in`; install forces `H/.ssh` to 0700 |
| `H/.gitconfig.local`, `H/.ssh/config.local` | user | no | created empty, mode 0644 / 0600, only if absent |
| `H/.mu2edaq/` | 0750 | dir | the same directory shifter-tools already uses; existing content is preserved |
| `H/.mu2edaq/bootstrap/` | — | no | git clone, detached at the installed tag; **never read at login** |
| `H/.mu2edaq/current` | symlink | — | points to `releases/<release-id>`; atomic swap: `ln -s` to a temporary name, then GNU `mv -T` or BSD `mv -h` (one rename(2)); install refuses to start (exit 4) where neither works |
| `H/.mu2edaq/releases/<release-id>/` | 0755 | yes | immutable once activated; see the next table. `releases/<id>.tmp` is a staging directory; an interrupted install leaves it, and the next install's GC removes it |
| `H/.mu2edaq/state/` | 0750 | no | `install.lock/`, `check.lock/`, `latest`, `update-snooze`, `history.log`, `trust-pinned/`, `home-id`, `tty/` (§9.3) |
| `H/.mu2edaq/gnupg/` | 0700 | no | private GNUPGHOME (`gpg.conf`, `common.conf`, keyrings, `trustdb.gpg`; §11); used by install, update-check and `mu2edaq-verify-tag`, never at login |
| `H/.mu2edaq/backups/<UTC>/` | 0700 | no | files that installs displaced, with their relative paths preserved, and the index `.mu2edaq-backup` (§9.3), which is never restored. Never pruned automatically (`W_BACKUPS_LARGE` above 256 MiB or 30 sets) |
| `H/.mu2edaq/local/` | 0750 | no | user drop-ins: `env.sh env.csh interactive.sh interactive.csh logout.sh logout.csh functions.d/` |
| `H/.mu2edaq/dotfiles.env` | 0640 | no | `MU2EDAQ_DOTFILES_*` overrides (§9.6) |
| `H/.mu2edaq/secrets.env` | 0600 | no | dotenv secrets (§9.7); never in MANIFEST or backups listings |
| `H/.mu2edaq/disable`, `H/.mu2edaq/disable.<shorthost>` | — | no | kill switches (§3) |
| `H/.mu2edaq/packages/<name>/`, `packages/<name>.installed` | — | no | supporting-package checkouts and their install records (§12) |
| `H/.mu2edaq/manifests/<name>.manifest` | — | no | written by each supporting package's own installer |
| `H/.mu2edaq/env` | — | no | **owned by mu2edaq-shifter-tools** (MU2EDAQ_ROOT, …); mu2edaq-bootstrap never writes it |

**Release id:** `<tag>-<UTCcompact>`, for example `v0.9.0-20261208T150405Z`. For a development install from a
working tree it is `dev-<sha7>-<UTCcompact>`: `<sha7>` is HEAD of a git tree, else the first 7 hex of a hash of
the tree's file list and contents (a plain tree; A4 §3.11).

**Contents of a release directory:**
`init/ lib/ sh.d/ csh.d/ functions.d/ host.d/ account.d/ libexec/ bin/ generated/ ssh/ home/ man/`, plus
`MANIFEST`, `INSTALLED.sh`, `INSTALLED.csh`, `INSTALLED.json` and `trust/{signers.fpr,release-signers.asc}`.
- `man/` (1.5) holds the release's man pages, `man/man{1,3,5,7}/*` of the repository, files 0644; `12-manpath` puts
  `$HOME/.mu2edaq/current/man` on MANPATH (§4) and the MANIFEST covers them like every release file. A release made
  from a source without `man/` (before 1.5, or deploy's payload tree, §14.4) has none.
- The `*.in` files in `init/` are rendered: `@ID@` becomes the release id, `@RT@` the absolute release directory and
  `@HOME@` the absolute home. The drivers carry **only `@ID@`** and build `$HOME/.mu2edaq/releases/<id>` (csh:
  `$home/...`) at run time (1.4): an absolute `@RT@` is the installing host's physical path, which an NFS client that
  mounts the export elsewhere does not have (every login there was in SAFE MODE, tcsh silently bare). `status`
  reports a release of contract <= 1.3 whose absolute path this host cannot see as `no-runtime`/`E_INSTALL_FAILED`.
- `home/` holds the exact rendered stubs and gitconfig for this release; repair and rollback restore from it.
- `ssh/config` is the concatenation of the fragments selected for this host's ssh class (§13).

**Retention:** keep `current`, the two previous releases, and any release younger than 7 days. Never delete the
release that `current` points to. As implemented (A4 §3.9): "previous" = the two most recent other releases by the
UTC in their id; GC also removes `*.tmp` staging directories and stray symlinks and never removes an id without a
UTC suffix.

## 3. Stub API 1 (frozen for 1.x)

The stubs in `H` contain only the logic below; everything else lives in the release. The stubs carry no `@RT@`/
`@HOME@` tokens; they are POSIX sh (sh/bash stubs) or tcsh, builtins only (no command substitution, pipeline or
subshell). **Interactive** means `$-` contains `i` (sh/bash) and, in csh, `$?prompt` **and** a terminal on stdin
(`-t 0`): tcsh also sets `prompt` when it reads commands from a pipe (`echo cmd | ssh host` into a tcsh login
shell), and such a shell must take the silent path (A2 §2.1). Each stub:

1. Sources the system rc where the system expects that: `.bashrc` sources `/etc/bashrc` first, as today, with
   `|| :` and with `set -u` lifted around it when the caller has it on (the EL and macOS files read unset
   variables, so `set -eu; . ~/.bashrc` would die there). `.cshrc` relies on tcsh's own `/etc/csh.cshrc`.
2. Has a re-entry guard: the shell variable `_mu2edaq_rc` (sh/bash, and csh `set`). Children do not inherit it.
3. Checks the kill switches, in this order. The first match selects **safe mode** and names its reason:
   - `env`: environment `MU2EDAQ_DOTFILES_DISABLE` is non-empty and not `0`;
   - `cmdline` (bash only): `BASH_EXECUTION_STRING` contains `MU2EDAQ_DOTFILES_DISABLE=1`, the out-of-band switch:
     `ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'`. Every login shell parses this
     form; the POSIX prefix form `'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'` is `Command not found` in a tcsh
     login shell (C-3);
   - `file`: the file `H/.mu2edaq/disable` exists;
   - `host-file`: the file `H/.mu2edaq/disable.<short hostname>` exists (sh/bash: `${HOSTNAME%%.*}`, and where
     `HOSTNAME` is unset (dash) the first line of `/proc/sys/kernel/hostname` read with `read` (`.profile`,
     `init/shrc.sh`); csh: `"$HOST:ar"`; skipped if the name is empty);
   - `no-runtime`: the entry file is not a readable regular file (csh: not readable), e.g. a dangling `current`.
     The driver also reports `no-runtime` when `lib/core.sh` (or, from `init/sh.sh`, `init/bash.sh`) is missing;
   - `no-bashrc`: only `.bash_profile`, when `~/.bashrc` is not a readable regular file.
4. **Safe mode:** builtins only.
   - PATH: `~/.local/bin` is prepended, and `~/bin` and `~/.mu2edaq/current/bin` are appended. Each is added only
     if not already present; no empty element is added. Nothing else is set (no MANPATH, ENV, PAGER, aliases or
     prompt).
   - Interactive shells print one line on stderr (csh: `>> /dev/stderr`):
     `mu2edaq-dotfiles: SAFE MODE (<reason>): system defaults only; run mu2edaq-dotfiles doctor`.
   - Non-interactive shells print nothing.
5. **Normal mode:** source the entry file. sh/bash source it as `command . FILE || :`, so a syntax error in it
   cannot end dash or `bash --posix` and its status cannot trigger a caller's `set -e`. Interactive shells
   source it plainly; non-interactive shells source it with `</dev/null >/dev/null 2>&1` (csh:
   `source FILE < /dev/null >& /dev/null`).

| Stub | Entry file it sources (from `H/.mu2edaq/current/init/`) | Notes |
|---|---|---|
| `.bashrc` | `bash.sh` | |
| `.bash_profile` | — | sources `~/.bashrc` (`command . … \|\| :`); if that is not a readable regular file, runs the safe-mode block with reason `no-bashrc` |
| `.profile` | `sh.sh` | if running under bash, not in posix mode, `.bash_profile` is absent and `.bashrc` is readable: sources `~/.bashrc` instead. Otherwise the switches, then `_mu2edaq_login=1` (the sh driver's login flag) and `sh.sh` |
| `.cshrc` | `csh.csh` | `< /dev/null >& /dev/null` when not interactive; sets `_mu2edaq_csh_ok` after the entry returns. An error anywhere in the csh startup unwinds the rest of `.cshrc` (§4), so `_mu2edaq_csh_ok` stays unset and `_mu2edaq_rc` stays set in that shell |
| `.login` | `login.csh` | only if `$?_mu2edaq_csh_ok`; `< /dev/null >& /dev/null` when not interactive |
| `.bash_logout` | `bash_logout.sh` | honours the kill switches (any switch: nothing runs); `bash_logout.sh` sources `H/.mu2edaq/local/logout.sh`, then, only when `MU2EDAQ_IDENTITY_CC` is set, runs `mu2edaq-identity --sh identity --logout $$` (no output): a person's `--krb` TGT bound to this terminal is destroyed when this shell leads the terminal session (1.4). The group cache is **never** destroyed (D18) |
| `.logout` | `logout.csh` | only if `$?_mu2edaq_csh_ok` and no kill switch is set at logout time; `logout.csh` sources `H/.mu2edaq/local/logout.csh`, then the same `identity --logout $$` as `.bash_logout` (1.4); the group cache is never destroyed |

Every stub starts with this header line, which the integrity check and adoption rely on:
`# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/`
The managed `~/.gitconfig` and `~/.ssh/config` start with the same exact line (so adoption and integrity recognise
them); their next comment line names where local changes really go: `~/.gitconfig.local` / `~/.ssh/config.local`.

## 4. Startup phases and fragments

- **ENV phase:** fragments `00`–`19`. Runs in **every** shell, interactive or not. Builtins only.
- **INTERACTIVE phase:** fragments `20`–`89`. Runs in interactive shells only ("interactive" as in §3).
- **TAIL:** `mu2edaq-tail`, once per interactive process, after everything else (§7).

**One driver for bash and sh** (A1-C2a). `init/bash.sh` (rendered from `bash.sh.in`) is POSIX sh and serves both;
what only bash can do sits in `eval` strings. It runs in the **bash flavour** under bash outside posix mode, which
includes bash started as `sh` (EL and macOS `/bin/sh` read `~/.profile` and `$ENV` before they enter posix mode),
and in the **sh flavour** under dash and under bash in posix mode (`bash --posix`, `POSIXLY_CORRECT`).
`init/sh.sh` (from `sh.sh.in`) sets `_mu2edaq_sh_done=1`, exports `ENV=$HOME/.mu2edaq/current/init/shrc.sh` and
sources `init/bash.sh`. `init/shrc.sh` is the `$ENV` file: interactive only, the same guard and kill switches as
`.profile`, `_mu2edaq_login=0`, then `current/init/sh.sh`; it does nothing in a process that already ran `sh.sh`
(an interactive login sh reads `$ENV` after `.profile`). Of the sh/bash entry files only `bash.sh.in` and
`sh.sh.in` are templates (`@ID@`, 1.4); `shrc.sh` and `bash_logout.sh` are copied as they are (csh:
`csh.csh.in` and `login.csh.in` are templates, `logout.csh` is copied). The driver has its own re-entry
guard (`_mu2edaq_drv`), so a local file that sources a login file or the driver again changes nothing.

Driver sequence (sh/bash): `_mu2edaq_rt=${HOME:-}/.mu2edaq/releases/'@ID@'` (1.4); `lib/core.sh`; `df_cfg_load env`; guards on; `sh.d/[01][0-9]-*.sh`,
then `$H/.mu2edaq/local/env.sh`; a non-interactive shell stops here. Interactive: `df_cfg_load all`, `INSTALLED.sh`,
`sh.d/[2-8][0-9]-*.sh`, `$H/.mu2edaq/local/interactive.sh`, exit guard off, the TAIL, guards off. Every file is
picked with `df_frag_pick` and sourced at top level as `command . "$_df_frag" || :`, so a `declare` stays global.
In the bash flavour a file `NN-name.bash` replaces `NN-name.sh`. SKIP names and `.bash` twins also apply to
`functions.d`, `local/functions.d`, `host.d`, `account.d` and the `local/` files (A1-C2f); in the globbed
directories (`sh.d`, `functions.d`, `local/functions.d`) a `.bash` twin needs its `.sh` sibling, for the named
files (`local/env`, `local/interactive`, `host.d`, `account.d`) a `.bash` file alone is used under bash.
The login flag passed on as `--login` is bash's `shopt -q login_shell`, or in the sh flavour `_mu2edaq_login=1`
from `.profile` (not `$0`, which misses `sh -l`; see §17 OD-14). Fragments may use `_mu2edaq_rt`, `_mu2edaq_lg`
(login flag, 0/1) and `_mu2edaq_host` (short host, `[A-Za-z0-9_-]` or empty).

**csh** uses `csh.d/NN-name.csh` with the same names (A2 §2.2). `init/csh.csh` sets
`_mu2edaq_rt="$home/.mu2edaq/releases/@ID@"`; when `lib/frag.csh` is unreadable it applies the safe-mode PATH of §3
and, in an interactive shell, prints one `SAFE MODE (no-runtime)` line, as the sh driver does without `lib/core.sh`
(1.4). Then, in interactive shells, first
`mu2edaq-dotenv --csh ~/.mu2edaq/dotfiles.env` (through `lib/evalcode.csh`, §7), then `generated/env.csh`,
`lib/knobs.csh`, the ENV loop `csh.d/[01][0123456789]-*.csh` and `local/env.csh`; interactive only:
`generated/config.csh`, `lib/knobs-interactive.csh`, `INSTALLED.csh`, `csh.d/[2345678][0123456789]-*.csh`,
`local/interactive.csh`, and the TAIL (`--login=0`) when not `$?loginsh`. The globs spell their digit sets out
(tcsh 6.21 matches `[2-8]` against `1`) and run with `nonomatch` set and `noglob` unset, both restored before any
fragment runs. `lib/frag.csh` is the csh twin of `df_frag_pick` (readable regular file, SKIP, TRACE) and leaves
`_mu2edaq_frag` naming the file being sourced until the driver finishes. `init/login.csh` (from `~/.login`)
re-applies the managed ENV fragments (not `local/env.csh`, which already ran) and, in an interactive login
shell, runs the TAIL with `--login=1`.

Fixed fragment names. The parity test requires each to exist in both `sh.d` and `csh.d`:

| NN-name | Phase | Responsibility |
|---|---|---|
| `10-path` | ENV | Prepend `PATH_PREPEND` (default `$HOME/.local/bin`). Append `PATH_APPEND` (default `$HOME/bin`) and `$HOME/.mu2edaq/current/bin`. Deduplicate, keeping the first occurrence. Idempotent |
| `12-manpath` | ENV | The directories are those of `MANPATH_PREPEND` (default `$HOME/.local/share/man:$HOME/man`), then `$HOME/.mu2edaq/current/man`, the release's man pages (1.5), added by the fragment as `10-path` adds `current/bin`; relative and empty entries are ignored. If MANPATH is unset or empty, set it to those directories + `:` (the trailing colon keeps the man-db defaults). Otherwise prepend the missing ones, in that order, and keep the rest verbatim. Exported. Idempotent |
| `14-env` | ENV | `PAGER=less` if unset or empty. `ENV=$HOME/.mu2edaq/current/init/shrc.sh` (sh/bash), always. `CETPKG_J` only if unset or empty: sh/bash count the CPUs in `/sys/devices/system/cpu/online` with builtins (plain decimals only; untouched when the file is missing or odd, e.g. macOS); csh only in interactive shells, from `getconf _NPROCESSORS_ONLN` by absolute path, `1` when getconf is missing or prints anything but a positive integer. `EDITOR` is untouched |
| `20-session` | INT | Once per process (`_mu2edaq_session_done`, not exported): `mu2edaq-session --sh\|--csh [--login]` (§10); skipped silently when the helper is not executable; output consumed by the §7 convention (sh: eval only on exit 0; csh: `lib/evalcode.csh`) |
| `30-identity` | INT | Defines `mu2e-identity`, `mu2e-krb`, `mu2e-vault-login` and `mu2e-whoami`: real functions in bash (`30-identity.bash`; `declare -F mu2e-identity` works), aliases over the helper function `_mu2edaq_id` in POSIX sh (dash rejects `-` in a function name), aliases in csh. Status rules in §7 |
| `40-tools` | INT | `VAULT_ADDR` and `BAO_ADDR` each set from the `VAULT_ADDR` knob only if unset or empty (`BAO_ADDR` from the knob, not from `VAULT_ADDR`). `SSH_SELECTOR_CONFIG` set to the first **regular file** of `~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml`, `~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml`, `~/config/mu2e_daq.yaml`, also over an inherited value; unchanged when none exists. Aliases `sshx` and `nodes` → `ssh-selector` |
| `50-aliases` | INT | The legacy aliases: `ll l rgrep ccgrep hgrep srcgrep less(-S) setup_online setup-online daq-status start-daq stop-daq restart_ots`. `setup_online`/`setup-online` source `~/bin/setup-online.sh` under bash only; under POSIX sh and csh they print one line containing "bash only" on stderr (sh: status 1) |
| `55-functions` | INT | `reset` and `envreset` (sh/bash), then `functions.d/*.sh\|*.csh`, then `$H/.mu2edaq/local/functions.d/*` (define-only, D17) |
| `60-prompt` | INT | bash: `PS1='[\[\e[34m\]\u@\h\[\e[0m\]: \[\e[32m\]\W\[\e[0m\]]: '`. sh: `[${USER}@<short host>: ${PWD##*/}]: ` (expanded at each prompt). csh: `%n@%m %c` with `%{ %}` colour escapes. Not exported. `PROMPT_COMMAND` is never touched |
| `70-secrets` | INT | If `MU2EDAQ_SECRETS_LOADED` is unset or empty and (the `SECRETS_FILE` exists or `VAULT_SECRETS=on`): `mu2edaq-secrets --sh\|--csh` (no `--file`; the helper resolves `SECRETS_FILE` itself), consumed as for `20-session` |
| `80-host` | INT | Uses `generated/hostgroups.*` (the short host passed explicitly: dash sets no `HOSTNAME`) to source `host.d/group-<g>.*` for each of the host's groups, then `host.d/<shorthost>.*` (e.g. `mu2e-dcs-01`: `crv-poe`, `crv-cmd`, `crv-roc1`, `crv-roc2`) |
| `85-account` | INT | `account.d/<account>.*`, the account being `$USER`, else `$LOGNAME`, else `MU2EDAQ_DF_ACCOUNT` (names `[A-Za-z0-9._-]`, not starting with `.`) |

**Fragment lint rules** (tests enforce these). Forbidden in `sh.d`, `csh.d`, `functions.d`, `host.d` and
`account.d`: `set -e`, `set -u`, `exit`, `exec` (except inside a function body that only runs when the user calls
it), `logout`, `read`, `cd`, and `declare` without `-g`. Network or Kerberos commands (`curl`, `wget`, `git`, `bao`,
`vault`, `ssh`, `kinit`, `kdestroy`, `klist`, `gpg`) may appear only inside function bodies or helper calls,
never at top level. Under `00`–`19` nothing may fork at all: no `$(...)`, no backticks, no external commands.
**The one exception** is `14-env.csh`'s `getconf` in its interactive-only branch (A2 R7); it never runs in a
non-interactive shell. Additional rules for every csh file, generated ones included (A2 §2.5): no bracket ranges
in globs (spell the set out), no `:ar:q` (tcsh 6.21 strips only one domain; write `"$HOST:ar"`), no `!` before a
word (history substitution applies to files an interactive tcsh sources), block `if`s around every guarded
reference (a one-line `if` expands its whole line first), `>> /dev/stderr` rather than `>` (fails under
`noclobber`), `$%VAR` to test emptiness and `:q` for environment values (`"$VAR"` aborts tcsh on a newline).
`runtime/generated/hostgroups.csh` still uses `$HOST:ar:q` (A2 R3, open: §16).

**Driver guards, sh/bash** (both flavours; A1-C2b), while a fragment or local file is sourced:
- `exit` and `logout` do not end the shell. Bash flavour: shadow functions that check the call stack and heal
  themselves when called from outside the driver. sh flavour (special builtins beat functions in POSIX shells):
  aliases to `_mu2edaq_noexit`, which stays defined after the login so that a function parsed with the alias still
  exits when it is called later. Interactive shells get `mu2edaq-dotfiles: <label>: "exit" ignored: login files
  must not end the shell`. A user's own `exit`/`logout` alias wins. Known limit (A1 open issue 8): inside such a
  file, `x=$(exit 3)` and `(exit 4)` also give status 0.
- `set -e`, `-u` and `-f` are off during the run; a file that turns one on, or turns on `-x`/`-v` that were off,
  has it turned off again (`mu2edaq-dotfiles: <label>: turned on "set -e -u"; turned off again`). The caller's own
  options come back at the end. **Limit (1.4):** the options are reverted only after the file returns, so a failure
  inside the file that turned them on is not contained: a nounset error or `${VAR?}` ends bash's command list that
  sourced `~/.bashrc` (`bash -c '. ~/.bashrc; cmd'`, scripts that source it), and an errexit failure ends dash and
  bash 3.2. No in-process form contains it; `mu2edaq-dotfiles doctor` names every local drop-in that turns on
  `set -e`/`-u`, `set -o errexit`/`nounset` or uses `${VAR?}`.
- A caller's `set -x`/`-v` stays on (it is the caller's), but `20-session`, `70-secrets` and the identity functions
  switch both off around the helper call and its eval and back on afterwards: that code carries secret values and
  tokens (1.4).
- The working directory and `OLDPWD` are restored.
- One file failing never stops the next; a syntax error ends only that file (`command .`).
- Interactive shells trap SIGINT (`trap ': mu2edaq-dotfiles login' INT`) from the first fragment to after the
  TAIL, so Ctrl-C stops one command and the login still completes; the previous trap is restored (bash), dash
  gets the default back.
- `<label>` is the file name (`15-x.sh`, `30-identity.bash`) or `local/<name>`.

**csh interrupts** (1.4): `20-session.csh` and `70-secrets.csh` run `onintr -` before the backquote of their helper
and `onintr` after `lib/evalcode.csh`, so a Ctrl-C cannot discard the code of a helper that has already done its
Kerberos work (the sh driver's SIGINT trap does the same for sh/bash).

**csh has no containment** (A2 §2.4, R1). An error in any sourced file (undefined variable, unmatched quote,
`source` of a missing file, a bad `eval`, …) unwinds every enclosing `source` up to the startup reader: the rest of
`~/.cshrc` and all of `~/.login` are skipped. Non-interactive shells stay silent and their command still runs;
interactive shells show the error, skip the rest of the startup and the TAIL, and keep `_mu2edaq_frag` naming the
file that failed. `exit` in a sourced file only ends that file, so there is no exit shadowing in csh (`logout` is
linted out). The managed csh files are therefore written, and tested with every knob unset, empty and set, not to
fail, and at startup a helper's output is only evaluated through `lib/evalcode.csh` (§7).

## 5. Configuration knobs

At login each knob is a **shell variable** `MU2EDAQ_DOTFILES_<KNOB>`, never exported. Resolution order:
1. the real environment (an exported variable with that name);
2. `H/.mu2edaq/dotfiles.env`;
3. `generated/config.*` (rendered from `config/defaults.yaml`; each assignment applies only if the variable is unset; an empty value counts as unset);
4. the built-in default.

Helpers re-resolve the same way through `lib/common.sh` (`df_load_config`). **Exception:** a non-interactive csh
cannot read `dotfiles.env` (csh has no fork-free way to read a file), so it resolves environment > generated >
built-in only; interactive csh applies `dotfiles.env` through `mu2edaq-dotenv --csh` before the generated files
(A2 §2.2). In csh, `PATH_PREPEND`, `PATH_APPEND` and `MANPATH_PREPEND` are split on `:` and white space, so list
entries containing blanks are not supported there (A2 §2.6).

Names with the `MU2EDAQ_DOTFILES_` prefix that are **not** rendered knobs (the renderer refuses them in
`config/defaults.yaml`, and the table below is exactly the renderer's knob list):
- `DISABLE` (table): environment only.
- `NO_PROMPT`: any value other than empty or `0` and the TAIL never prompts (DESIGN B.9). Read from the
  environment or, like any `MU2EDAQ_DOTFILES_<NAME>` line, from `dotfiles.env` (A5 R5).
- `NO_NETWORK`: any value other than empty or `0` and `mu2edaq-dotfiles` behaves as with `--no-network` (the
  sandbox smoke logins of DESIGN C.1 set it; A4 §3.13).
- The fleet tools' settings (§14.4, §14.5). A fleet-tool setting must never reuse a knob name: operators run the
  tools from managed accounts (B).

| Knob | Default | Values / meaning |
|---|---|---|
| `DISABLE` | — | environment only; any value other than empty or `0` selects safe mode |
| `SKIP` | `""` | space-separated fragment names to skip, e.g. `50-aliases 60-prompt` |
| `TRACE` | `0` | `1`: per-fragment timing written to stderr (interactive only) |
| `BANNER` | `login` | `login \| always \| never` |
| `PATH_PREPEND` | `$HOME/.local/bin` | colon list |
| `PATH_APPEND` | `$HOME/bin` | colon list (`current/bin` is always appended last) |
| `MANPATH_PREPEND` | `$HOME/.local/share/man:$HOME/man` | colon list |
| `KRB` | `on` | `on \| off` |
| `KRB_GROUP_KINIT` | `login` | `login`: kinit the group keytab in login shells, and in any shell where a delegated person ticket was just destroyed. `always`: every interactive shell that creates a new private cache. `never` |
| `KRB_PURGE_SHARED` | `always` | `always`: the shared uid cache is always purged (the legacy behaviour). `person`: purged only when it holds a person principal. `never` |
| `KRB_KEYTAB_DIR` | `$HOME/.krb5` | |
| `KRB_FALLBACK_KEYTAB` | `mu2edaq.keytab` | the value `none` disables the fallback (an empty value counts as unset, so it would bring the default back); a relative name is relative to `KRB_KEYTAB_DIR` |
| `KRB_PRINCIPAL` | `""` | overrides the group principal taken from the keytab |
| `KRB_REALM` | `FNAL.GOV` | |
| `KRB_TIMEOUT` | `5` | seconds for each `kinit` (a KDC round trip); calls that touch only a cache or a keytab (`klist`, `klist -k`, `kdestroy`) are bounded by `min(KRB_TIMEOUT, 2)` (1.4: a hung sssd-kcm costs one 2 s wait). `0` or a non-integer falls back to `5` in the helpers: `0` would mean "no limit" to `df_timeout`, which a login must never get. The renderer accepts `0`, so the helpers' fallback is the guard (A3 R2) |
| `KRB_COLLECTION_PERSON` | `ssh-login` | `ssh-login \| off` (1.7 (krb collections)). `ssh-login`: in a login shell with `SSH_CONNECTION` set, capture the person from a *shared* KEYRING/KCM collection cache when its ticket is the one sshd just delegated (§10). `off`: never; the shared cache is only purged. Fail closed: in the environment any value other than `ssh-login` counts as `off`; the renderer refuses other values in YAML |
| `KRB_COLLECTION_WINDOW` | `0` | `0`: no age check (default). A positive number: the start time of that ticket may be at most that many seconds old (and at most 60 s in the future). A non-integer counts as `0`. The start time is not the login's: live mu2e-mc1-worker-17 (2026-12-10): the forwarded TGT of a fresh `ssh -K` login showed a start time 21 min old, the client's first forward of that TGT (macOS reuses it) |
| `IDENTITY_AUTO` | `on` | capture the person from the delegated login ticket (also the collection capture above) |
| `IDENTITY_BIND` | `tty` | `tty` (D23) \| `off` |
| `VAULT_ADDR` | `https://mu2e-mgr-01.fnal.gov:8200` | |
| `VAULT_KV_MOUNT` | `mu2edaq` | |
| `VAULT_AUTH_PATH` | `auth/kerberos/login` | |
| `VAULT_LOGIN` | `off` | `on`: SPNEGO login at session start (D13) |
| `VAULT_SECRETS` | `off` | `on`: secrets read from Vault (§9.7) |
| `VAULT_TIMEOUT` | `3` | seconds; `0` or a non-integer falls back to `3` in the helpers, as for `KRB_TIMEOUT` |
| `UPDATE_MODE` | `prompt` | `prompt \| notify \| off` |
| `UPDATE_REMOTE` | `https://github.com/Mu2e/mu2edaq-bootstrap.git` | |
| `UPDATE_INTERVAL_H` | `24` | hours between successful checks |
| `UPDATE_RETRY_H` | `4` | hours before retrying after an error |
| `PROMPT_TIMEOUT` | `15` | seconds |
| `SNOOZE_H` | `24` | |
| `INTEGRITY` | `on` | `on \| off` (the login-time check) |
| `SECRETS_FILE` | `$HOME/.mu2edaq/secrets.env` | |

## 6. Shared shell libraries (function signatures)

Each `*.sh` library is POSIX sh; the `*.csh` libraries are tcsh (A2, last bullet). All shell functions are
prefixed `df_` and return 0 on success.

- **`lib/core.sh` (A0):** only in-shell helpers, builtins only. `df_frag_pick FILE` returns the file to source in
  `_df_frag` (the `.bash` twin under non-posix bash): drivers must source `"$_df_frag"`, never the loop variable.
  Set `_mu2edaq_rt` before `df_cfg_load`. Details: `docs/rollout/handoff/A0.md` §1.
  - `df_path_prepend VAR DIR...`, `df_path_append VAR DIR...`, `df_path_dedup VAR`
  - `df_cfg_load {env|all}`: applies the knob resolution from §5 using builtins; `dotfiles.env` is parsed with `read`.
  - `df_frag_pick FILE`: returns 0 if the fragment should be sourced (readable, not in `SKIP`, `.bash` override chosen).
    The drivers use it for every file they source (§4), not only `sh.d`.
  - `df_trace LABEL`.
- **`lib/common.sh` (A0; used by A3, A4 and A5):** only in helper processes.
  - `df_load_config`: resolves every knob (§5) into shell variables.
  - `df_rt`: prints the release directory of the running helper: `$DF_RT`, else the physical parent of `$0`'s
    directory, so helpers must run by their real path (also through `current`) or with `DF_RT` set.
  - `df_now`: epoch.
  - `df_utc`: compact UTC.
  - `df_short_host`, `df_fqdn`.
  - `df_lock_acquire NAME TIMEOUT_S`: exit status 0 means acquired, 3 busy, 2 usage, 4 state directory unusable. A lock directory without any owner file is claimed once it has been ownerless for `DF_LOCK_GRACE` seconds (default 5), watched also with `TIMEOUT_S` 0 (1.4, 1.6 (lock); §9.5). `df_lock_release NAME`. `df_lock_state NAME`: prints `free`, `held <owner> <age_s>` or `stale <owner> <age_s>`, where `<owner>` is `<who>@<host>:<pid>` (`<who>` the person, else the account; `unknown` for a lock directory without an owner file, which is `stale` once older than `DF_LOCK_GRACE`) and `<age_s>` is `-` when unknown. The lock home is `DF_HOME` (default `$HOME`) or `DF_STATE_DIR`; the owner file records `DF_LOCK_PERSON` (default `$MU2EDAQ_PERSON`), `DF_LOCK_VERSION` and `DF_LOCK_CMD`. Semantics in §9.5.
  - `df_atomic_write DEST MODE`: content comes on stdin; written to a temp file in the same directory, then renamed.
  - `df_sha256 FILE`: uses `sha256sum`, falling back to `shasum -a 256`.
  - `df_vercmp A B`: prints `-1`, `0` or `1` for strict `vX.Y.Z` (never `$(( ))` arithmetic on leading zeros);
    status 2 if either argument is not a strict `vX.Y.Z`.
  - `df_is_strict_vtag TAG`.
  - `df_json_str STRING`: prints a complete JSON string literal, **quotes included**.
  - `df_log LEVEL MSG`: writes to stderr only if `DF_VERBOSE` is set or LEVEL is `error`.
  - `df_timeout SECS CMD...`: wraps `timeout -k 2`. Where `timeout` is unavailable it falls back to a background
    kill timer. CMD must be an external command; SECS 0 means no limit; returns CMD's status, 124 on timeout,
    125 on usage. **Never wrap a command that prompts on the terminal** (GNU timeout moves CMD to its own
    process group, so a tty read stops it with SIGTTIN).
- **`lib/emit.sh` (A0; used by A3):** builds code for the caller to `eval`.
  - `df_emit_init {sh|csh} [FD]` (FD defaults to 1; after `exec 3>&1 1>&2` use `df_emit_init sh 3`).
  - `df_emit_export NAME VALUE` (sh: `export NAME='v';`; csh: `setenv NAME 'v';`).
  - `df_emit_unset NAME`.
  - `df_emit_var NAME VALUE` (a non-exported variable).
  - `df_emit_note MSG`: writes to stderr.
  - Values are single-quoted, and `'` becomes `'\''` in sh. For csh, any value containing `` ' ! \ ` $ `` or a newline
    is **dropped**, with a note (status 1: not emitted; the note names the variable, never the value).
- **`lib/krb.sh` (A3):**
  - `df_cc_class CCNAME UID`: prints `shared`, `delegated`, `ours` or `other` (§10). With an invalid UID everything
    but `""` and `KCM:` is `other`.
  - `df_cc_principal CCNAME`: bounded `klist`, prints the default principal or nothing (MIT `Default principal:`
    and Heimdal `Principal:`); status 124 when klist got no answer (1.4: the session then leaves that cache alone). For an empty CCNAME it runs klist with `KRB5CCNAME` **unset** (MIT reads an empty
    `KRB5CCNAME` as a FILE cache named "").
  - `df_is_person PRINCIPAL`: fails closed (no person) when `generated/accounts.tsv` is unreadable, so a delegated
    cache is then kept rather than destroyed.
  - `df_keytab_for ACCOUNT`: prints **two lines**, the keytab path and the principal, or fails with the reason in
    `_df_kt_why`. The keytab name comes from the `accounts.tsv` keytab column (`-` = the account name).
  - `df_new_private_cc UID`: prints `FILE:/tmp/krb5cc_<uid>_mu2e_<16 hex>` from 8 bytes of `/dev/urandom` (fallback
    pid and time), never an existing name; MIT kinit then creates the file 0600 with `O_EXCL`.
  - `df_person_lookup USER`: sets `df_person_name`, `df_person_email` and `df_person_bad` (the `people.tsv` fields
    ignored because csh cannot quote them: `name`, `email`, `name and email` or empty; §10).
  - Terminal binding (1.4): `df_tty_session` (`df_tty_sess` = `<sid>.<leader start time>` from `/proc`, empty
    elsewhere), `df_bind_stale`, `df_emit_bind_session`, `df_pid_is_session_leader PID`; `df_krb_timeout` also sets
    `df_krb_cache_to`.
  - A3-internal, documented in the file: `df_with_cc`, `df_valid_name`, `df_valid_token`, `df_ssh_key_for`,
    `df_identity_emit`, `df_vault_spnego`, `df_krb_timeout`, `df_person_vars`, `df_vault_vars`.
- **`lib/trust.sh` (A5; sourced after `lib/common.sh`, never by a login shell; R1):**
  - `df_gnupg_init`: prepares `$DF_HOME/.mu2edaq/gnupg` (§11) and exports `GNUPGHOME`; status 1 if it cannot.
  - `df_verify_tag CLONE TAG PINNED_FPR_FILE [KEYFILE...]`: prints `ok <fpr> <tag object> <commit>` or
    `reject <reason>` (§11); returns 0, 6 for a trust reason or 4 for an environment reason (1.4, OD-4) and leaves
    `_df_vt_why` (the reason), `_df_vt_detail` (one line), `_df_vt_fpr`, `_df_vt_tagobj` and `_df_vt_commit`.
  - `df_git SECS ARG...`: git isolated as in §11 and bounded by `df_timeout SECS`; git's status, 124 on timeout.
  - `df_pinned_fprs FILE`: the fingerprints of a pinned list (40 or 64 hex per line, blanks inside allowed, `#`
    comments), upper case, one per line; status 1 if FILE is unreadable or holds none.
  - `df_trust_reason_is_env REASON`: status 0 for a reason that describes the environment rather than the tag
    (`timeout no-clone no-git no-gpg no-pinned no-tag no-commit gnupg-init`, plus the internal `no-lib usage`).
  - `df_installed_value RELEASE_DIR KEY`: prints `MU2EDAQ_DF_<KEY>` from `INSTALLED.sh`, which is read, never sourced.
  - `df_latest_read FILE`: parses `state/latest` (§9.3) into `_df_latest_{status,tag,obj,commit,epoch,host}`.
  - `df_check_due FILE INTERVAL_H RETRY_H [NOW]`: status 0 when a check is due (epochs from the file's content,
    never from mtimes).
  - `df_snoozed FILE TAG [NOW]`: status 0 when `update-snooze` covers TAG (§9.3).
  - Variables: `DF_HOME`; `DF_TRUST_TIMEOUT` (seconds per local git or gpg call, default 20); `DF_NET_TIMEOUT`
    (seconds for `ls-remote` and each fetch, default 30).
- **`lib/install.sh`, `lib/status.sh`, `lib/packages.sh` (A4):** the installer's own libraries, sourced only by
  `bin/mu2edaq-dotfiles`. Two functions are named here because other streams align with them:
  `df_integrity_scan HOME RELEASE_DIR` (sets `df_int_state` `ok|not-installed|manifest-missing|manifest-corrupt`
  and `df_int_findings`; it runs `libexec/mu2edaq-integrity --json` of the running tree, bounded to 120 s: one rule
  set, §9.1, OD-3 done in 1.4) and `df_ssh_expect` (the shared `ssh -G` expectation checker; §13).
- **csh libraries (A2, tcsh, builtins only):** `lib/frag.csh` (source one fragment: the csh twin of
  `df_frag_pick`, §4), `lib/knobs.csh` and `lib/knobs-interactive.csh` (the built-in knob defaults; equal to
  `core.sh`'s and to `config/defaults.yaml`, tested), `lib/evalcode.csh` (evaluate a helper's output, §7),
  `lib/ejc.csh` (the body of the csh `ejc`).

## 7. Helper command-line interfaces (`runtime/libexec`)

Every helper prints **only `eval`-able code** on stdout when called with `--sh` or `--csh`. Every human-readable
message goes to stderr. Every external call is bounded by `df_timeout`. The exit status is 0 unless stated otherwise.
Further rules for the A3 helpers (A3 §1.1), which their consumers rely on:
- All of the code is printed **at the very end** (the work runs in `$( … )` with fd 3 as the buffer), so a helper
  that dies half-way changes nothing.
- csh code is one statement per line, each ending in `;` with no trailing blank (`lib/emit.sh`), nothing else.
- Messages are prefixed `<helper>: `, one line each; notes name variables, never values or tokens.
- External commands run with stdin `/dev/null` and fd 3 closed (a child holding the caller's `$(…)` pipe would
  block the login). The only exceptions are the two password `kinit`s of `mu2edaq-identity`, which read
  `/dev/tty` and are not under `df_timeout` (§6).
- `-h`/`--help`; `--version` prints `<helper> (mu2edaq-bootstrap) <version>` (`INSTALLED.sh`, else `../VERSION`
  "(working tree)", else `unknown`). A usage error is exit 2 with nothing on stdout.

**Consumer convention** (A1-C3, A2 §2.3). The status of `eval "$(helper …)"` is eval's, not the helper's.
- sh/bash: the code of `mu2edaq-session` and `mu2edaq-secrets` is evaluated **only on exit 0** (they exit 0, or 2
  with an empty stdout). sh/bash never call `mu2edaq-dotenv` at login (`lib/core.sh` parses `dotfiles.env`).
  `mu2e-identity`, `mu2e-krb` and `mu2e-vault-login` evaluate the code of `mu2edaq-identity` **whatever its
  status** (a failing subcommand may already have changed something and prints the matching code) and return the
  helper's status when it is non-zero, else eval's: `_c=$(helper --sh …); _r=$?; eval "$_c"`. `mu2e-whoami` runs
  the helper without eval.
- csh: the startup calls (`mu2edaq-dotenv`, `mu2edaq-session`, `mu2edaq-secrets`) are evaluated through
  `lib/evalcode.csh`, which evaluates the output only if every non-empty line ends in `;`; otherwise nothing is
  evaluated and one line `mu2edaq-dotfiles: <helper> printed something that is not csh code; ignored` goes to
  stderr (an eval error could not be contained, §4). The four identity aliases run
  `` eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh <sub> \!*`" `` at the prompt; csh aliases return no
  helper status.
- `mu2edaq-session` gets the terminal on stdin (it binds to the output of `tty`); `--login` comes from bash's
  `shopt -q login_shell`, the sh driver's `_mu2edaq_login` (§4) or csh's `$?loginsh`.

**TAIL calling convention** (A1 §1.4, A2 §2.3, A5 §2): `"$_mu2edaq_rt/libexec/mu2edaq-tail" --shell=… --login=0|1`
in the foreground with the shell's own fds 0, 1 and 2 (the terminal); never inside `$(…)`, never with
`</dev/null`, never under `df_timeout` (it prompts, and GNU timeout would put it in a background process group);
only if it is an executable regular file; at most once per process (`_mu2edaq_tail_done`); last; its status
ignored; under the driver's SIGINT trap. `--shell=bash` in the bash flavour (also `sh -l`/`sh -i` on EL, where sh
is bash), `--shell=sh` in the sh flavour, `--shell=csh` from `init/login.csh` (`--login=1`) and from
`init/csh.csh` in interactive non-login tcsh (`--login=0`). Never in a non-interactive shell.

| Helper | Usage | Notes |
|---|---|---|
| `mu2edaq-session` | `--sh\|--csh [--login]` | The Kerberos, identity and Vault critical section (§10). Ignores HUP, INT, QUIT and TSTP. Reads `tty` first, then only `/dev/null`. Never prompts. Exit 0 (2 usage) |
| `mu2edaq-identity` | `--sh\|--csh identity [<user> [--krb]\|--clear\|--logout PID\|""]` · `krb <id>\|--group\|--back\|--list` · `vault-login` · `whoami` | `identity <user> --krb` prompts for a password on `/dev/tty` and writes a new private cache; `vault-login` kinits the person into a temporary cache on `/dev/tty`. `identity`/`identity ""` = whoami. `identity --logout PID` (the logout drivers, 1.4) destroys the `--krb` cache bound to this terminal when PID leads its terminal session, nothing else. `whoami` with `--sh`/`--csh` prints its report on stderr (no code); **without a mode** on stdout (A3 R2). `krb <id>` needs `VAULT_TOKEN` or `BAO_TOKEN` and `get-kerberos-ticket --version` >= 1.3.0 (mu2edaq-kerberos v1.3.0 is held, §16: until it is released, `mu2e-krb` refuses with one line and changes nothing) |
| `mu2edaq-secrets` | `--sh\|--csh [--file F]` | Precedence: environment > Vault (only when `VAULT_SECRETS=on` and a token is present) > `secrets.env` (§9.7). Exports `MU2EDAQ_SECRETS_LOADED=1`. The fragments pass no `--file` |
| `mu2edaq-dotenv` | `--sh\|--csh FILE [--prefix P]` | dotenv to code; used by csh for `dotfiles.env`. Without a prefix (or `MU2EDAQ_DOTFILES_`) the §9.6 grammar, and rule "a non-empty knob wins" is decided at eval time (csh cannot pass its shell variables to the helper); other prefixes: the §9.7 grammar. A missing file: no output, status 0. Sourceable as a library: `_DF_DOTENV_LIB=1; . <rt>/libexec/mu2edaq-dotenv` defines `_dv_each_knob FILE CB` and `_dv_each_generic FILE PREFIX CB` |
| `mu2edaq-tail` | `--shell=bash\|sh\|csh --login=0\|1` | stdin, stdout and stderr are the terminal. Runs: banner → lock state → integrity → update notice → spawn the check → prompt (last) (DESIGN B.9). Reads no stdin (the prompt reads `/dev/tty`); never takes a lock. Always exit 0 (2 usage) |
| `mu2edaq-integrity` | `[--json] [--home DIR] [--release DIR]` | The one integrity scanner (1.4, OD-3: `status`, `verify`, `repair` and the install no-op check run it too). Exit 0 clean, 1 drift, 2 usage, **4 nothing to check against** (no release: `current` missing or dangling; MANIFEST missing or corrupt, which includes a MANIFEST whose sha256 differs from `INSTALLED.json` `manifest_sha256`; release outside the home; no sha256 tool). Text lines `missing <path>`, `modified <path>`, `unexpected <path>`, sorted by path then status. `--json`: one object, schema `mu2edaq-dotfiles/integrity/1`, `{schema, home, release, release_id, status, clean, counts{missing, modified, unexpected}, files[{status, path}]}`, `status` ∈ `clean drift no-release manifest-missing manifest-corrupt outside-home no-hash-tool no-home`, same exit status. Never writes. Its own local commands are not wrapped one by one; callers bound the whole run (the TAIL: `df_timeout 10`) |
| `mu2edaq-update-check` | `[--force] [--home DIR]` | Detached; takes `check.lock` without waiting; writes `state/latest` (§9.3; DESIGN B.10). Exit 0 done or nothing to do (also `UPDATE_MODE=off` without `--force`), 2 usage, 3 `check.lock` busy (nothing written), 4 state directory unusable |
| `mu2edaq-verify-tag` | `CLONE TAG --pinned FILE [--keys FILE]... [--home DIR]` | Exit 0 and prints `ok <fpr> <tag object> <commit>` (1.4: the objects it verified; the installer archives exactly that commit), or prints `reject <reason>` with exit 6 for a trust reason and exit 4 for an environment reason (`df_trust_reason_is_env`; 1.4, OD-4; vocabulary in §11); exit 2 usage. `--home` (default `$DF_HOME`, else `$HOME`) selects the GnuPG home |
| `gh-credential` | git credential-helper protocol | Uses the system gh first (the first executable `gh` in an absolute PATH directory outside `$HOME`; an empty PATH means `/usr/bin:/bin`), then `~/.local/bin/gh`; no `min_version` check. A silent no-op (exit 0, no output) when gh is absent |

## 8. `mu2edaq-dotfiles` (`runtime/bin/mu2edaq-dotfiles`, POSIX sh)

```
mu2edaq-dotfiles install  [--version vX.Y.Z] [--source DIR] [--home DIR] [--host-class C] [--yes] [--dry-run] [--json]
                          [--no-network] [--on-drift abort|backup|keep] [--no-packages|--packages-only]
                          [--trust-fingerprint FPR]... [--allow-downgrade] [--deploy-run ID] [--skip-smoke]
                          [--allow-unsigned-dev]
mu2edaq-dotfiles update   [--to vX.Y.Z] [--check] [--from-prompt] [--yes] [--json] [--home DIR]
                          [--on-drift abort|backup|keep] [--no-packages]
mu2edaq-dotfiles status   [--json] [--home DIR] [--source DIR] [--no-network] [--operator-principal P]   (read-only, §9.4)
mu2edaq-dotfiles verify   [--home DIR] [--json]                                (integrity; exit 1 on drift, 4 not installed)
mu2edaq-dotfiles diff     [PATH] [--home DIR]
mu2edaq-dotfiles repair   [--yes] [--home DIR] [--json] [--no-network]
mu2edaq-dotfiles rollback [--to RELEASE-ID] [--yes] [--home DIR] [--json]
mu2edaq-dotfiles uninstall [--restore latest|<UTC>] [--yes] [--home DIR] [--json]
mu2edaq-dotfiles disable  [--host] [--home DIR]   |  enable [--host] [--home DIR]
mu2edaq-dotfiles doctor   [--json] [--clean-caches] [--timing] [--vault] [--home DIR] [--no-network]
mu2edaq-dotfiles version
```
Every command also accepts `--home DIR`, `--json` (where it has a document) and `-v`/`--verbose` (A4 R2).
`--home DIR` sets `HOME` for the whole process and, when DIR differs from the real home, unsets `XDG_*`,
`GNUPGHOME`, `PYTHONUSERBASE`, `UV_*`, `CARGO_HOME`, `GH_CONFIG_DIR` and the like, so git, the verifier, the smoke
shells and the package installers all stay inside DIR. For commands other than `install`, `--version` prints the
tool's version.

**Exit codes:**

| Code | Meaning |
|---|---|
| 0 | ok |
| 1 | drift or warnings |
| 2 | usage |
| 3 | lock busy |
| 4 | precondition failed (home not writable, git missing, …) |
| 5 | network |
| 6 | trust/verification failed |
| 7 | smoke test failed (nothing was activated) |

A verification that fails for an environment reason (timeout, no gpg, clone, pinned list, tag or commit) is
**4**; only a trust failure is **6** (1.4, OD-4). Per command (A4 §2.1, §2.4 and the `--help` texts): `status` exits 0 without warn/error issues, 1 with them, 2 usage, 4 when the home is
unusable (a home that does not exist, or that the account cannot enter, still gets its §9.4 document on stdout,
with exit 4; every other command refuses such a home with exit 4 and creates nothing; 1.6 (report)); `verify` 0 clean, 1 drift, 4 not installed; `install --on-drift abort` with drift exits 1 with
`aborted:"drift"` and changes nothing; a downgrade without `--allow-downgrade` is 4 (use `rollback`); an unsigned
dev install into the real `$HOME` without `--yes` is **2** (usage); `repair` exits 5 when it must re-clone and
cannot.

`--source DIR` takes the release from DIR instead of the clone: **with `--version`**, DIR is a git clone in which
the tag is fetched if needed and verified (§11), and the release content still comes from `git archive` of the
verified commit; **without `--version`**, DIR is a plain tree (a deploy payload or a working tree): an unsigned dev
install, which requires `--trust-fingerprint` to be absent **and** an explicit `--allow-unsigned-dev`, and is
refused when `--home` is the real `$HOME` unless `--yes` is also given. A dry run of a plain tree needs no
`--allow-unsigned-dev`. `--on-drift` defaults to **`backup`** (deploy always passes it explicitly).

**`--json`** output is a single JSON object on stdout; logs go to stderr. Schemas:
- `install`, `update`: `mu2edaq-dotfiles/install/1` with the keys `schema command ok exit_code error aborted changed
  dry_run home account host version commit release_id previous_release verified signer_fpr pinned_from
  trust_pinned_updated host_class ssh_class ssh_fragments on_drift drift kept backup backed_up[{path,reason,class}]
  legacy[{path,class}] review adopted{secrets,secrets_not_adopted,secrets_already_present,controlroom_block,
  safe_directory,gitconfig_review} smoke{ran,ok,checks,failures[{check,detail}]} gc_removed
  packages{ran,ok,tools,packages}|null deploy_run warnings notes` (A4 §2.1). `changed` is what Ansible's
  `changed_when` uses; `backup` is the `backups/<UTC>` set this run wrote (null if none), which `rollback --run`
  of the deploy tool passes to `uninstall --restore` (C-4). Secrets appear by NAME only; `gitconfig_review` lists
  git config key NAMES with URL credentials stripped.
- `update --check`: `mu2edaq-dotfiles/update-check/1` (`ok exit_code error installed candidate available verified
  signer_fpr`).
- `verify`: `mu2edaq-dotfiles/verify/1` (`home release_id state clean modified missing unexpected exit_code`;
  `state` is `ok not-installed manifest-missing manifest-corrupt`).
- `repair`, `rollback`, `uninstall`, `disable`, `enable`: `mu2edaq-dotfiles/<command>/1` (`ok exit_code error home
  release_id previous_release backup restored restored_from removed warnings`).
- `status`: `mu2edaq-dotfiles/status/1` (§9.4). `doctor`: `mu2edaq-dotfiles/doctor/1`.

**Idempotence:** the same version, commit and host class, with `current` intact, is a no-op (`changed:false`, no
release, no backup, no `history.log` line); the packages step still runs (itself idempotent). The no-op finishes what
an install killed after the swap left undone (1.4): the trust pin when the verified signer is pinned and the list
differs, a `history.log` line when none names the current release, `home-id` when absent. A missing or empty
`state/trust-pinned` differs too, so an identical reinstall with `--trust-fingerprint` re-pins it by the §11 rule and
clears `error:no-pinned`; without the flag there is nothing to pin from and it is exit 6 (1.5 states this; BS-004).

**Choosing a tag (1.4):** `install` without `--version` and `update` without `--to` take the newest **annotated**
strict tag (newer than the installed one, for update) that verifies, at most 3 candidates newest first, as the update
check does; a stray lightweight or unsigned tag no longer blocks them. `update` takes `install.lock` before it fetches
tags.

**Install sequence** (abort before step 8 leaves the account unchanged; checkpoint names of A4 §1 in brackets):
1. Take the lock, `df_lock_acquire install 0` (busy: exit 3) [`lock`].
2. Resolve and verify the tag (§11); the release content is taken from `git archive <verified commit>` (`runtime home
   ssh keys config man VERSION`; `man` since 1.5) of exactly the commit the verifier named, never from the clone's
   work tree, and `VERSION` must equal the tag again; when `refs/tags/<tag>` no longer names the verified tag object
   after the extraction, nothing is installed (exit 6; 1.4) [`verify`].
3. Stage `releases/<id>.tmp`: one tar pipeline each for `runtime/` (the top of the release) and `man/` (its `man/`,
   1.5); files 0644/0755, directories 0755; editor debris skipped; a symlink or a path outside the §0 charset stops
   the install (exit 4) [`stage`].
4. Render `@ID@`, `@RT@` (the final `releases/<id>` path) and `@HOME@` in `init/*.in` and every `home/` stub; select the
   ssh fragments (§13): the release's `ssh/config` is `chmod 0644` whatever the umask; a missing `ssh-classes.tsv`
   table or row installs no fragments and warns (exit 1) [`render`].
5. Write `INSTALLED.sh`, `INSTALLED.csh`, then `MANIFEST`, then `INSTALLED.json` with `manifest_sha256` [`manifest`].
6. **Smoke tests on this host** [`smoke`], in a scratch HOME whose `.mu2edaq/current` points at the staged release
   (empty `local/`; `current -> releases/<id> ->` the staged release, so the drivers' `$HOME/.mu2edaq/releases/<id>`
   resolves; `@RT@` through a temporary `releases/<id>` symlink). Each must exit 0 with no output:
   - the drivers sourced directly, non-interactively: `bash -c '. ~/.mu2edaq/current/init/bash.sh'`, the same with
     `sh`/`dash` and `init/sh.sh`, `tcsh -f -c 'source $home/.mu2edaq/current/init/csh.csh'`;
   - through the stubs: `. ~/.bashrc`, `. ~/.bash_profile`, `. ~/.profile` under sh, dash and `bash --posix`,
     `source ~/.cshrc`; and `printf X | bash -c '. ~/.bashrc; cat'` must print `X` (stdin survives);
   - syntax: `bash -n` (and `sh -n` where `/bin/sh` is not bash), `dash -n` when installed, for `*.sh`, the sh
     stubs, `generated/*.sh`, `INSTALLED.sh` and the `#!/bin/sh` scripts of `bin/` and `libexec/`; `bash -n` for
     `*.bash` and `libexec/mu2edaq-tail`; `tcsh -f -n` for `*.csh` and the csh stubs (when tcsh is installed);
   - ssh: §13, against the configuration ssh would read (the rendered `ssh_config` without its `Include` lines,
     then the staged release's `ssh/config`; never `~/.ssh/config`, whose `current` is still the old release).
   A failure is exit 7 and activates nothing; it is reported as `smoke.failures[{check, detail}]`.
7. Rename `.tmp` to the release id [`rename`]. Back up drifted and legacy files to `backups/<UTC>/` [`backup`]. Adopt
   legacy material (§12, adoption) [`adopt`].
8. Write the stubs, `.gitconfig` and `.ssh/config` with `df_atomic_write` [`stubs`]; force `~/.ssh` to 0700; create
   `.gitconfig.local` / `.ssh/config.local` empty if absent.
9. Swap `current` (§2) [`swap`]. Steps 7–9 ignore HUP, INT, QUIT and TERM, so a dropped ssh session cannot leave
   half the stubs written.
10. Pin the trust list (§11) [`trust`]. Append to `history.log` [`history`]. Write `state/home-id` if absent
    [`homeid`]. Run GC (§2) [`gc`]. Run the packages step (§12) unless `--no-packages` [`packages`].

**Lifecycle commands** (A4 §3.2, §3.5–§3.8; recorded as implemented):
- **Drift vs legacy.** `--on-drift` applies to managed files changed after an install. Files that were never managed
  (legacy) are always backed up, replaced and adopted. A symlink at a managed path is replaced by a real file (the
  backup keeps the symlink).
- **`uninstall`** removes the managed files (drifted ones backed up first), `current` and `releases/`; it keeps
  `local/`, `secrets.env`, `state/` (trust, history), `backups/`, `bootstrap/`, `packages/` and the `*.local`
  companions. A file at a managed path that is neither in the MANIFEST nor a stub is left. `--restore <UTC>`
  restores that backup set; **`--restore latest`** restores the legacy files over **all** backup sets (newest copy
  of each path wins), so an interrupted first install followed by a rerun still restores everything; without legacy
  entries it falls back to the newest set. The restore is checked before anything changes (exit 4); files a restore
  would overwrite are backed up first. Without `--json` the result is text on stdout.
- **`repair`** re-points a dangling `current` to the newest complete release; restores the stubs from `current/home`
  (drifted ones backed up); moves unexpected files out of the release into the backup; rebuilds a damaged release
  by reinstalling its version from the clone as a new release; re-clones a missing clone from `UPDATE_REMOTE` (exit
  5 if that fails) and checks out only the commit the installed verifier accepts for the installed tag, and only if
  it is the installed commit; otherwise the clone is left without a checkout (exit 6, or 4 for an environment
  failure; 1.4). It does not remove `releases/*.tmp` (the next install's GC does).
- **`rollback`** without `--to` switches to the release the current one replaced (`history.log`), else the newest
  other complete release, and restores that release's stubs (drifted ones backed up). It never changes
  `trust-pinned`.
- A **legacy `~/.gitconfig`** carry-over (§12) also runs when a drifted managed `~/.gitconfig` is replaced
  (`install`/`update --on-drift backup`, `repair`, `rollback`), because `git config --global --add safe.directory`
  edits the managed file.

## 9. Formats

### 9.1 MANIFEST
Each line is `<sha256 hex>  <path relative to $HOME>` (64 lower-case hex, two spaces), **sorted by path** in byte
order (`LC_ALL=C`), using only the §0 charset; a path is relative, with no empty, `.` or `..` component. Release
files are named through the **physical release directory**, `.mu2edaq/releases/<release-id>/<path>`, never through
`.mu2edaq/current/` (A5 R11): the `unexpected` scan lists physical release paths, so `current/` names would report
every release file as unexpected at every interactive start. One malformed line makes the whole MANIFEST corrupt.
- **Covered:** every stub, `.gitconfig`, `.ssh/config`, and every regular file in the release directory except
  `MANIFEST` itself and `INSTALLED.json` (so `INSTALLED.sh` and `INSTALLED.csh`, which are sourced, are covered).
- **Integrity reports** (lines sorted by path, then status):
  - `missing`: the file is absent or unreadable, or not a regular file, which is never opened (a FIFO in place of a
    stub cannot hang a login or `verify`);
  - `modified`: the hash differs;
  - `unexpected`: a file in the release's `sh.d`, `csh.d`, `functions.d`, `host.d`, `account.d`, `init`, `lib`,
    `libexec` or `bin` that is not in the MANIFEST, **or** a `H/.tcshrc` (it shadows `.cshrc`; reported once).
    Every non-directory there is listed (symlinks not followed: the drivers' `[ -f ]` follows them).
- **Manifest state:** `manifest-missing`; `manifest-corrupt` for a malformed line (an absolute path, an empty, `.` or
  `..` component included) and when the sha256 of MANIFEST differs from `INSTALLED.json` `manifest_sha256`. One rule
  set, implemented once in `mu2edaq-integrity`, which `status`, `verify`, `repair` and the install no-op check run
  (1.4, OD-3). `mu2edaq-integrity` maps its `--json` status to the status document's `integrity.status` as: `clean`,
  `drift`, `manifest-missing`, `manifest-corrupt` to themselves; `no-release` to `not-installed` when `current` is
  absent (a dangling `current` is `E_INSTALL_FAILED`; `error`); `outside-home`, `no-hash-tool`, `no-home`, a timeout
  or another exit status to `error`. `skipped` (`INTEGRITY=off`, or `install.lock` held) is the status command's
  own value (A5 §2).
- **Never scanned:** `local/`, `secrets.env`, `dotfiles.env`, `state/`, `gnupg/`, `backups/`, `packages/`, `*.local`;
  a MANIFEST line naming one of them is ignored unread.

### 9.2 INSTALLED.sh / INSTALLED.csh / INSTALLED.json
The `.sh` file uses single-quoted shell assignments with the `MU2EDAQ_DF_` prefix; the `.csh` file uses `set`; the
`.json` file has the same keys, lower-cased, with no prefix:
`VERSION COMMIT RELEASE_ID INSTALLED_AT INSTALLED_BY ACCOUNT HOST_CLASS STUB_API SIGNER_FPR DEPLOY_RUN`.
JSON also carries `"schema":"mu2edaq-dotfiles/installed/1"` and `"manifest_sha256"`: the sha256 of the complete
`MANIFEST` file (no circularity: `INSTALLED.json` is not covered by MANIFEST, and the `.sh`/`.csh` files carry no hash).
Values: `VERSION` is the tag (`v0.9.0`) or `dev-<sha7>`; `INSTALLED_AT` is ISO-8601 UTC (`2026-12-08T15:04:05Z`), the
same instant as the UTC stamp of the release id; `INSTALLED_BY` is `<person|unknown>@<shorthost>`; empty
`SIGNER_FPR`/`DEPLOY_RUN` are `''` (JSON `null`). `COMMIT` is empty only for a dev install from a plain tree (no
git, so no commit): `''` in `INSTALLED.sh`, `null` in `INSTALLED.json` (A4 §3.14); `share/schema/installed-v1.json`
does not accept that `null` yet (§17 OD-7).
The release's `home/` holds the rendered stubs under the repo names without `.in` (`bashrc`, …, `gitconfig`,
`ssh_config`); `init/*.in` are rendered to `init/*` and the `.in` files are not kept.

### 9.3 state files
- **`latest`:** one line, `<status> <tag|-> <tagobj|-> <commit|-> <checked-epoch> <checking-shorthost>`, written
  atomically (mode 0644) by `mu2edaq-update-check` (A5 R3).
  - `status` is one of `none` (nothing newer; `none - - - <epoch> <host>`), `ok-verified` (tag fields are the
    fetched objects), `ok-unverified` (the newest candidate, recorded when `install.lock` was busy),
    `rejected:<reason>` (the newest rejected tag; reasons: the trust reasons of §11), `error:<reason>`.
  - `error:` reasons: `bad-remote` (empty after resolution, starting with `-`, or containing blanks), `no-git`,
    `ls-remote`, `timeout`, `fetch`, `no-clone`, `no-pinned`, `state`, `verify`, and the environment reasons of §11.
    `bad-remote`, `no-git`, `ls-remote` and a `timeout` of ls-remote carry `- - -`; every later error carries tag
    fields: `no-clone`, `no-pinned` and `state` those of the newest candidate, the others those of the candidate
    being fetched or verified.
  - A check is due when the file is absent or malformed, when `checked-epoch` is at least `UPDATE_RETRY_H` hours old
    after an `error:*` result or `UPDATE_INTERVAL_H` hours old after any other, or when it lies more than 300 s in the
    future (clock skew between NFS clients). Epochs come from the content, never from mtimes.
- **`update-snooze`:** `<tag> <until-epoch> <who>@<shorthost>` (`<who>` = `MU2EDAQ_PERSON`, else `USER`). It covers
  its tag **and older ones**; a newer candidate ignores it (A5 R3).
- **`history.log`** (append-only): `<ISO-UTC> <action> <from-id|-> <to-id|-> <who>@<shorthost> <deploy-run|->`
  (`<who>` = `MU2EDAQ_PERSON`, else `unknown`). `action` is one of `install`, `update`, `rollback`, `repair`,
  `uninstall`, `disable`, `enable`; the deploy tool's root-path switch also appends `disable`/`enable` lines when
  `state/` exists (C §2.14).
- **`home-id`:** the key=value lines `uuid= host= path= inode= created=` (`host` the FQDN, `inode` from `stat`,
  `created` ISO-8601 UTC with `Z`; A4 R3). Written by an install only when absent.
- **`trust-pinned/signers.fpr`:** the same format as `config/release-signers.fpr`. Also `trust-pinned/release-signers.asc`.
- **`tty/<shorthost>.<tty>`** (A5 R4): one line, the id of the terminal session that already saw the full integrity
  list (`<tty>` is the `tty` name without `/dev/`, other characters mapped to `-`). One small file per terminal
  name, rewritten in place, written only when drift is shown; the session id comes from `/proc` (elsewhere every
  login shell shows the full list).
- **`backups/<UTC>/.mu2edaq-backup`** (A4 R3): the index of a backup set, lines `created=`, `action=`, `release=`
  and one `file=<reason> <class> <path>` per file; never restored.
- **`packages/<name>.installed`** (A4 R3): `name= ref= commit= installed_at=`, written when `install_cmd` succeeded
  (§12).

### 9.4 `status --json` (schema `mu2edaq-dotfiles/status/1`)

The full field list is in `share/schema/status-v1.json` (owner D, who writes it from this section). Top-level keys:
`schema collected_at host short account uid home home_stat home_id installed version commit release_id
installed_at installed_by host_class stub_api safe_mode integrity legacy clone update lock backups trust
packages shells kerberos ssh git vault secrets_scan issues exit_code`.

**Kerberos fields never include `.k5login` principals.**
- `kerberos.k5login` holds `present`, `mode`, `owner_ok`, `principals_count`, `malformed`, `duplicates`, and
  `operator_listed` (only when `--operator-principal` is given).
- `kerberos.keytab` lists group service principals only.

Every issue has the form `{"code","severity":"error|warn|info","detail","hint"}`, and its code comes from the list in DESIGN §C.2.
There is **one issue per code**: the details of a repeated code are joined with `"; "` (at most 1000 characters)
(A4 R14). The status command derives its own issues with the rules it shares with the report (DESIGN C.2), so the
local command and the report agree, apart from A4's deliberate differences (§17 OD-11); the codes that need the
fleet view (`E_UNREACHABLE E_AUTH_DENIED E_HOME_MISSING E_TAG_MISMATCH W_KEYTAB_KINIT_FAILED I_ACCOUNT_ABSENT
I_NO_HOME I_ROOT_PATH_USED I_SHARED_HOME I_ACTIVE_SESSIONS I_THROTTLED W_DOMAIN_MIXED_SSH_CLASS`) are never emitted
locally.
- `exit_code` is the status command's own exit status (§8).
- **A home that does not exist** (not a directory: absent, a dangling symlink; 1.6 (report)) is described, not an
  error without output: `home_stat.exists` is `false` and its other fields `null`, `home_id` `null`, `installed`
  `false`, `integrity.status` `not-installed`, `safe_mode` as for a never-installed home (`no-runtime`), the
  sections that only test files in the home are empty, `shells` and `git` keep their passwd and PATH facts,
  `packages`, `kerberos` and `ssh` are empty (not probed), no network is used (`vault.reachable` `null`), `issues`
  is empty (a missing home is `E_HOME_MISSING` or `I_NO_HOME`, fleet codes) and `exit_code` is **4** (the home is
  unusable, §8). Nothing is created and nothing is printed on stderr. The report turns it into `E_HOME_MISSING`
  where `config/accounts.yaml` expects the account on the host class, else `I_NO_HOME`, and derives nothing else
  from that document, as deploy's plan skips the target (`skipped` `E_HOME_MISSING` / `absent` `I_NO_HOME`).
- **A home the account cannot enter** (a directory `cd` refuses: the MC-1 provisioning bug, `root:root 0750`; 1.6
  (report)) is described the same way, except that `home_stat` comes from `stat` and `findmnt` of the directory
  itself (owner, owner_uid, owner_ok, mode, inode and file system, as far as the parent directory allows),
  `writable` is `false` and the optional **`home_stat.enterable`** is `false` (`true` for every usable home, `null`
  for a missing one), and `issues` holds only the home codes `E_HOME_NOT_OWNED` (when another uid owns it) and
  `E_HOME_NOT_WRITABLE` ("cannot enter"). `exit_code` is **4**. The report gives such a target only those codes
  (never `E_TOOL_BROKEN`), as deploy's plan blocks it. A home that the account can enter keeps the full document
  (an enterable root-owned home: `E_HOME_NOT_OWNED` with the rest, exit 1). Modes are printed with 4 digits
  (`0000`, not `0`).
- `safe_mode.reason` is the first matching switch of §3 that can be seen from outside a login: `env`, `file`,
  `host-file`, `no-runtime` (`cmdline` and `no-bashrc` are never reported).
- Status is read-only (it writes, locks and creates nothing in the home), prints nothing but the document on
  stdout, and never prints a principal other than a group service principal or a secret value.

The authoritative machine-readable form is `share/schema/status-v1.json` (stream D; interpretations in
`docs/rollout/handoff/D.md` §2; how A4 fills each field: `docs/rollout/handoff/A4.md` §2.4); INSTALLED.json is
described by `share/schema/installed-v1.json`.

### 9.5 Locks
- **Acquire:** `mkdir state/<name>.lock`, then write `state/<name>.lock/owner.<shorthost>.<pid>` containing the
  lines `host= pid= started=<epoch> person= version= cmd=` (written to a temporary file in `state/` and renamed into
  the directory). The claimant then lists the directory once: it holds the lock only if its owner file is the only
  one; otherwise it withdraws its file (`rm`, then `rmdir`) and retries. `<shorthost>` is resolved once per process,
  so acquire and release name the same file (1.6 (lock)).
- **If the directory already exists:** if our own owner file is in it, NFS lost the reply or this process holds the
  lock: the file is rewritten (so the file of a dead process that had our pid is not adopted with its old
  `started=`) and the only-owner check decides (1.6 (lock)). If it holds no owner file at all (its creator between
  its `mkdir` and its owner file, a holder between its `rm` and `rmdir`, a lost mkdir reply whose retransmission got
  EEXIST, a creator that died in between), it belongs to its creator, who writes the owner file right after its
  `mkdir`: nobody else claims it until it has been ownerless for `DF_LOCK_GRACE` seconds (default 5), by its mtime or
  by the acquirer's own clock while it watches it, also with a wait of 0 (so a lost mkdir reply is recovered after
  the grace). Then it is claimed, and the only-owner check settles contention (1.4; the grace 1.6 (lock)).
  `df_lock_state` reports such a directory as `held unknown` while it is younger than the grace and `stale unknown`
  after, aged by its mtime.
- **Stale:** the lock is stale if its host is this host and the pid is dead, or its age is more than 1800 s
  (`install`) or 600 s (`check`).
- **Break a stale lock,** each time an acquirer finds one (1.6 (lock); before, once per call): move each **owner
  file** judged stale (not the directory) to `state/<name>.lock.stale.<host>.<pid>`, judge the moved file again there
  and put it back at once if it is not stale (a live owner's fresh file with the same name), `rm -rf` that
  directory, `rmdir` the lock directory (not a breaker that found every file gone already: it could remove the next
  creator's fresh directory), then retry. (Moving the directory lets two breakers delete a lock a third process has
  just taken; `rmdir` removes only an empty directory, whose creator then retries.)
- **Login code never takes a lock**; it only reads lock state. The TAIL shows a held `install` lock as
  `install in progress by <who>@<host>` and skips the integrity check and the prompt; a lock whose owner file says
  `cmd=mu2edaq-update-check` only blocks the prompt (A5 §1.4).
- **The update check holds `install.lock`** while it pre-verifies candidates (at most about 3 × (30 s fetch + 20 s
  per git/gpg step), normally seconds); an `install` started meanwhile exits 3.
- **The deploy tool never breaks a lock** (C §2.10, open issue 4): a held lock is re-checked `lock_retries` times
  `lock_retry_delay` apart, then blocks the target (`E_LOCK_HELD`); a stale lock blocks it at plan time
  (`E_LOCK_STALE`), so an operator looks at it first.

### 9.6 dotfiles.env
The grammar (A0 §1.5; `lib/core.sh`, `mu2edaq-dotenv --csh` and `doctor` implement the same):
- A line counts only if it starts in column 1 with `MU2EDAQ_DOTFILES_<KNOB>=`, `<KNOB>` matching `[A-Z0-9_]+`.
  Comments, blank lines, `export X=...` and indented lines are ignored, and `doctor` reports them.
- In the value, `#` starts a comment; then leading and trailing white space (a CRLF's CR included) is removed.
- The value must then match `[A-Za-z0-9 _./:@%+=,~-]*`, or the line is ignored.
- No quotes and no expansion, except that a leading `~/` becomes `$HOME/`.
- `MU2EDAQ_DOTFILES_DISABLE` is ignored (environment only).
- For a repeated knob the last valid line wins. An empty value counts as unset. A knob that is already non-empty
  (the environment, or an earlier load in the same shell) wins, so after editing the file a new shell is needed.
- A non-interactive csh never reads the file (§5).

### 9.7 secrets.env and the Vault secret map
- **secrets.env** is dotenv: `[export ]KEY=VALUE`, where KEY matches `[A-Za-z_][A-Za-z0-9_]*` (A3 §1.4, §1.5).
  - Leading blanks are allowed; `#` starts a comment only as a whole line.
  - VALUE may be wrapped in one pair of `'…'` or `"…"`, which is stripped; there is no expansion and no escape
    processing. For a repeated key the last line wins; a non-empty environment variable wins over the file.
  - Invalid lines are noted by line number only; the reserved internal names `_x_* _dv_* _df_* df_*` are ignored.
  - The file is parsed by `mu2edaq-dotenv`'s parser, never sourced. Mode 0600 is expected; any group or other bit
    produces one warning, and the file is still read.
- **Vault map:** the source is `config/secrets.yaml`, rendered to `generated/secrets.tsv` with the tab-separated
  columns `ENV name field accounts` (`accounts` comma-separated, `-` = every account). Only the rows whose
  `accounts` column holds `id -un` or `-` are read, each with `timeout VAULT_TIMEOUT bao kv get
  -mount=$VAULT_KV_MOUNT -field=<field> secrets/<account>/<name>` (`BAO_ADDR`/`BAO_TOKEN` in bao's environment);
  without bao, `curl -q -s --fail -K -` with the header `X-Vault-Token: …` on stdin (the JSON escapes `\" \\ \/`
  are decoded, any other escape refuses the value with a note). The token is never placed in argv. A Vault that
  times out is not asked again in the same run.
- **csh:** a value that csh cannot carry (`lib/emit.sh`) is dropped with a note naming the variable; a dropped
  Vault value is not replaced by the file's.

## 10. Kerberos, identity and Vault (`mu2edaq-session`; D13, D22, D23)

- `T` is the output of `tty`, or `notty`. `uid` comes from `id -u`; it is never hard-coded.
- **Cache classes** (`df_cc_class`):
  - `shared`: an empty `KRB5CCNAME`, `FILE:/tmp/krb5cc_<uid>`, `/tmp/krb5cc_<uid>`, `KCM:`, `KCM:<uid>`, or `KEYRING:persistent:<uid>`;
  - `delegated`: `FILE:/tmp/krb5cc_<uid>_` followed by 6 to 16 characters from `[A-Za-z0-9]` (sshd's per-login
    cache: OpenSSH's template `krb5cc_<uid>_XXXXXXXXXX`, of which glibc's `mkstemp` fills only the last 6, e.g.
    `FILE:/tmp/krb5cc_51937_XXXX43y1Bv`; 1.7 (krb), was "exactly 6"), or `KCM:<uid>:*` when `SSH_CONNECTION` is set;
  - `ours`: `FILE:/tmp/krb5cc_<uid>_mu2e_*`;
  - `other`: anything else.
- **Collection cache** (1.7 (krb collections)): a `shared` cache that is a KEYRING or KCM collection, i.e.
  `KRB5CCNAME` is empty and the default cache (the `Ticket cache:` line of `klist`, from `krb5.conf`
  `default_ccache_name`, e.g. `KEYRING:persistent:%{uid}` on the EL10 workers) is `KEYRING:...` or `KCM:...`, or
  `KRB5CCNAME` itself is `KEYRING:persistent:<uid>[:...]`, `KCM:<uid>[:...]` or `KCM:`. (Only the `shared` forms
  of `df_cc_class` reach the check.) A plain `FILE:/tmp/krb5cc_<uid>` is not a collection.
- **Person:** a principal `name@KRB_REALM` where `name` contains no `/` and is not a group account (`generated/accounts.tsv`).
  If `accounts.tsv` is unreadable nothing counts as a person (fail closed: a delegated cache is then kept).

**Decision table** (interactive shells only). Before it, and also with `KRB=off`, the **binding** below is applied
(A3 R1); `KRB=off` then skips the table. Without `klist` on PATH only the binding runs; with an unknown uid
nothing changes (one note). The name of a new private cache is made **before** anything is destroyed; if none
can be had, nothing is destroyed or emitted.

| Situation | Action |
|---|---|
| `T` = `MU2EDAQ_KRB_TTY` (and `T` is not `notty`) and the class is not `shared` | Keep the cache (nested shell or re-source); bind identity (below) only |
| `delegated` and holds a person P | **capture** P (if `IDENTITY_AUTO=on`) → Vault SPNEGO login (if `VAULT_LOGIN=on`) → `kdestroy` that cache → new private cache → group kinit (`login` or `always`) |
| `delegated` without a person (a group principal, no principal, or an empty sshd cache) | **Left to sshd** (not destroyed; sshd removes it at logout) → new private cache → group kinit as in the `shared` rows (A3 R1) |
| `shared`, a collection cache (above), login shell with `SSH_CONNECTION` set, `IDENTITY_AUTO=on`, `KRB_COLLECTION_PERSON=ssh-login`, and its primary cache holds a krbtgt ticket of a person P that is **forwarded** (the `f` in the flags of `klist -f`), and, only when `KRB_COLLECTION_WINDOW` > 0, whose start time is at most that many seconds in the past (and at most 60 s in the future) | Like the `delegated` person row: **capture** P → Vault SPNEGO login (if `VAULT_LOGIN=on`) → `kdestroy` that cache → new private cache → group kinit. The cache is destroyed **whatever `KRB_PURGE_SHARED` says**, `never` included (one note): the forwarded ticket must not stay readable in the shared collection. Only the primary cache is destroyed, never `kdestroy -A`. If any condition fails, the next two rows apply and no person is captured |
| `shared` and holds a person | Purge if `KRB_PURGE_SHARED` is `always` or `person` → new private cache → group kinit if `always`, or if `login` and this is a login shell |
| `shared` with no person (or empty) | Purge if `KRB_PURGE_SHARED=always` → new private cache → group kinit as in the previous row |
| `ours` or `other`, inherited from another tty | **Never destroyed.** If it holds a person and `IDENTITY_BIND=tty`: new private cache plus group kinit as above. Otherwise keep it |

**Collection capture, as implemented** (`df_cc_collection_ticket`): one `klist -f` under `LC_ALL=C`, bounded as every
cache call (`min(KRB_TIMEOUT, 2)` s), with `KRB5CCNAME` set to the cache or unset when it is empty. From its output:
the principal is the `Default principal:` line; the ticket is the first `krbtgt/<realm>@<realm>` line (realm
`KRB_REALM`) and its flags those of the `Flags:` field that follows it (MIT letters: `f` forwarded, `F` forwardable;
case matters); the start time is its first two fields, `MM/DD/YY HH:MM:SS` or `MM/DD/YYYY HH:MM:SS` in local time (a
two-digit year below 70 is 20YY), turned into epoch seconds by GNU `date -d` on the ISO form (EL9, EL10) or, where that
fails, BSD `date -j -f` (macOS), each bounded by 2 s, only in this helper. Then `df_is_person` judges the principal. A
`klist` that times out, fails, or prints none of this leaves the shared behaviour unchanged (a hung KCM is destroyed
or not as before, without a person). A ticket from a person's own `kinit` has no `f`; that is what tells sshd's
delegation apart. The ENV phase never runs any of it. The capture runs only when `KRB_COLLECTION_PERSON` is `ssh-login` (or unset), so a mistyped
value disables it.

**Residual risk** (accepted, DESIGN A.2): the primary cache of the collection is the latest delegated login's. sshd
replaces it at each delegated login, every interactive login purges it, and sshd removes it when that session ends
(`GSSAPICleanupCredentials`). So a shell captures another person only if, at the moment it starts, the primary holds
another person's forwarded ticket: two people logging in to one account on one host at nearly the same time, or a
login that forwarded nothing while another person's session (for example a running `ssh -K host cmd`) still has its
ticket there. Only the identity label is taken (the ticket is destroyed), and the binding (D23) ties it to that
shell's terminal and terminal session. A positive `KRB_COLLECTION_WINDOW` narrows the second case further where the
clients' start times are fresh. `KRB_COLLECTION_PERSON=off` removes the capture (the shared cache is then only
purged and the banner says `person none`; `mu2e-identity <user>` sets the person by hand).

**Group kinit:**
- Keytab `KRB_KEYTAB_DIR/<account>.keytab`; else `KRB_FALLBACK_KEYTAB`; the principal is the first line of `klist -k` that ends in `@KRB_REALM`, unless `KRB_PRINCIPAL` is set.
- Command: `KRB5CCNAME=<new> df_timeout KRB_TIMEOUT kinit -k -t KT PRINC </dev/null`.
- A failure produces one warning line and leaves the private cache empty.

**Emitted variables:**
- Kerberos: `KRB5CCNAME`, `MU2EDAQ_KRB_CC`, `MU2EDAQ_KRB_TTY` for a new cache; with them, `MU2EDAQ_KRB_PREV` and
  `MU2EDAQ_IDENTITY_CC` are unset (they name caches of the old context).
- When a person is captured: `MU2EDAQ_PERSON`, `MU2EDAQ_PERSON_SRC=krb5-login`, `MU2EDAQ_PERSON_TTY`, `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` and `GIT_SSH_COMMAND` (only when a key exists).
- When the Vault login succeeds: `VAULT_TOKEN`, `BAO_TOKEN`, `MU2EDAQ_VAULT_TTY`.
- From `mu2edaq-identity` (A3 R1): `identity <user>` sets the person with `MU2EDAQ_PERSON_SRC=mu2e-identity`;
  `identity <user> --krb` with `MU2EDAQ_PERSON_SRC=mu2e-identity-krb`, plus `KRB5CCNAME=<new>`,
  `MU2EDAQ_IDENTITY_CC=<new>` (the `--krb` cache, tty-bound with the person variables) and
  `MU2EDAQ_KRB_PREV=<previous cache>`; `krb <id>` sets `KRB5CCNAME=<new>` and `MU2EDAQ_KRB_PREV=<old>`; `krb --back`
  swaps them. `MU2EDAQ_PERSON_SRC` is one of `krb5-login`, `mu2e-identity`, `mu2e-identity-krb`.

**Identity values:**
- Name and email come from `generated/people.tsv`. Otherwise the name is `<user>` and the email `<user>@fnal.gov`.
- `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` are **always exported
  together** and always unset together (A3 R11): the managed `.gitconfig` sets `user.useConfigOnly=true` and its `c`
  alias checks them, so a partial identity would fail every commit (A6 §1.3). A `people.tsv` name or email that
  contains a character csh cannot quote (`` ' ! \ ` $ ``) is therefore ignored **in every shell** (one note; the
  default is used), so bash and tcsh get the same identity; the renderer already refuses such values in
  `people.yaml`, so only a hand-edited table is affected.
- `GIT_SSH_COMMAND="ssh -i $HOME/.ssh/<key> -o IdentitiesOnly=yes"`, where `<key>` is the first existing of `id_<user>_ed25519`, `id_<user>_rsa`, `id_<user>`. If none exists the variable is not set; a `GIT_SSH_COMMAND` of an earlier identity (marker `MU2EDAQ_PERSON_TTY` set) is then unset, and a user's own unmarked one is kept.

**Terminal session** (1.4): wherever a tty marker (`MU2EDAQ_PERSON_TTY`, `MU2EDAQ_VAULT_TTY`, `MU2EDAQ_KRB_TTY`) is
emitted, `MU2EDAQ_TTY_SESSION=<sid>.<leader start time>` (from `/proc`; not emitted where it is unknown) is emitted
too. devpts reuses the lowest free `/dev/pts` number, so a tmux pane, screen window or VNC xterm that inherits an old
environment can get the same name: a marker whose `MU2EDAQ_TTY_SESSION` differs from this process's session belongs
to another terminal. Without `/proc`, or for markers without a session (an older release), the name alone decides.

**Binding** (`IDENTITY_BIND=tty`), applied on every interactive start, also with `KRB=off`:
- If `MU2EDAQ_PERSON_TTY` is set and differs from `T` (or `MU2EDAQ_TTY_SESSION` names another session), unset the
  person variables (`MU2EDAQ_PERSON`, `_SRC`, `_TTY`), the `GIT_*` variables listed above and `MU2EDAQ_IDENTITY_CC`.
- If `MU2EDAQ_VAULT_TTY` differs from `T` (or the session differs), unset `VAULT_TOKEN`, `BAO_TOKEN` and
  `MU2EDAQ_VAULT_TTY`.
- `MU2EDAQ_KRB_PREV` (it can name a person's `--krb` TGT) is unset unless `MU2EDAQ_KRB_TTY` is this terminal (1.4).
- Variables the user set without the `MU2EDAQ_*_TTY` markers are never touched.
- For the TAIL banner (A3 §1.2): the session ran on this tty iff `MU2EDAQ_KRB_TTY` equals `tty` (or the cache was
  legitimately kept); the person's source is `MU2EDAQ_PERSON_SRC`.

**Identity commands** (`mu2edaq-identity`, A3 §1.3; DESIGN B.7):
- `identity <user>`: `<user>` matches `[A-Za-z0-9_][A-Za-z0-9._-]*` (at most 64) and is not a group account. A
  `--krb` cache made earlier on this tty is destroyed first and `KRB5CCNAME` goes back to the cache before it.
- `identity --clear`: destroys the `--krb` cache only if it is `ours` and bound to this tty (otherwise the marker
  is just dropped), restores `MU2EDAQ_KRB_PREV` (else `MU2EDAQ_KRB_CC`, else unset) and unsets the person variables.
- A Vault token this machinery obtained (`MU2EDAQ_VAULT_TTY` set) belongs to its person: `identity --clear` and
  `identity <user>` for another user unset `VAULT_TOKEN`, `BAO_TOKEN` and `MU2EDAQ_VAULT_TTY` (1.4); an unmarked token
  stays.
- `identity --logout PID` (the logout drivers): the bound `--krb` cache is destroyed when PID leads its terminal
  session (1.4). `status` counts a valid private cache holding a person principal that no live process of the
  account names (`/proc/*/environ`) as stale (`W_STALE_CACHES`; `doctor --clean-caches` removes it).
- `krb --back` refuses when `MU2EDAQ_KRB_TTY` names another terminal, or when the previous cache holds a person who
  is not this shell's bound identity (1.4).
- `krb --group`: kinit the group keytab (same lookup as the session) into `MU2EDAQ_KRB_CC` if it is `ours` and this
  tty's, else into a new private cache. `krb --list` reports the current, group, previous and identity caches
  (class, principal, expiry) on stderr. Private caches accumulate (one per interactive tty plus `mu2e-krb` service
  caches): `doctor --clean-caches` removes stale ones (A3 R5).
- `vault-login`: needs `MU2EDAQ_PERSON` bound to this tty (or `IDENTITY_BIND=off`) and a terminal; HUP, INT, QUIT
  and TSTP are ignored from after the password until the temporary cache is destroyed.

**Always:**
- Never write `~/.vault-token`.
- Never run `ssh-add`.
- Never `kdestroy` an `ours` or `other` cache, except a person's `--krb` cache bound to this terminal
  (`identity --clear`, `identity <user>` replacing it, `identity --logout`).
- Never `kdestroy -A`.

## 11. Trust and tags (D20, D21)

A release tag is accepted only if **all** of the following hold:
1. The ref name matches `^v[0-9]+\.[0-9]+\.[0-9]+$`.
2. The tag is annotated (`git cat-file -t` returns `tag`), and the tag object's `tag` header equals the ref name.
3. The tagged commit's `VERSION` file equals the tag without its `v`. Trailing newlines are tolerated, nothing else
   (no blanks, no CR) (A5 R6). Every other check of VERSION must apply the same rule; CI's `tag-version` job strips
   all white space and is therefore weaker (open for E, §16).
4. `git verify-tag --raw` succeeds with `GNUPGHOME=H/.mu2edaq/gnupg`, and its status lines include `VALIDSIG`. It is
   rejected on any of `EXPKEYSIG`, `REVKEYSIG`, `EXPSIG`, `BADSIG`, `ERRSIG` or `NO_PUBKEY`, and when the tag carries
   no OpenPGP signature (none, SSH or X.509). verify-tag runs with `-c gpg.format=openpgp -c gpg.program=gpg
   -c gpg.openpgp.program=gpg -c gpg.minTrustLevel=undefined`, so no git configuration can substitute gpg.
5. The **primary-key fingerprint** (the last field of `VALIDSIG`) is in the **pinned** list; with several
   `VALIDSIG` lines, every one must be pinned.

**Reject reasons** (`reject <reason>`; checked in this order, the first failure wins; A5 §1.1, R2):
`not-strict-tag`; the environment: `no-clone no-git no-gpg no-pinned` (pinned list unreadable or without a
fingerprint); rule 2: `no-tag lightweight bad-tag-object` (unreadable or larger than 9 999 999 bytes)
`name-mismatch not-a-commit`; rule 3: `no-commit` (the tagged commit is not in the clone) `no-version
version-mismatch`; rule 4: `unsigned gnupg-init revoked-key expired-key expired-sig bad-sig no-pubkey err-sig
verify-failed` (git verify-tag failed without one of those) `no-validsig`; rule 5: `unpinned`; and `timeout` from
any step. **Environment reasons** (`df_trust_reason_is_env`): `timeout no-clone no-git no-gpg no-pinned no-tag
no-commit gnupg-init`; the update check records them as `error:<reason>`, every other reason as
`rejected:<reason>` (§9.3); the verifier exits 4 for them and 6 for the others, and so do install and update (1.4,
OD-4).

**git isolation** (`df_git`, used by the verifier and the update check): `GIT_CONFIG_GLOBAL=/dev/null
GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false GIT_OPTIONAL_LOCKS=0
LC_ALL=C`; `DISPLAY`, `GIT_SSH_COMMAND`, `GIT_DIR`, `GIT_CONFIG_COUNT`/`GIT_CONFIG_PARAMETERS` and the other
repository-redirecting variables unset; `-c core.hooksPath=/dev/null -c core.fsmonitor=false
-c protocol.ext.allow=never -c gc.auto=0 -c maintenance.auto=false -c credential.helper=
-c core.sshCommand="ssh -o BatchMode=yes"`; stdin `/dev/null`; each call bounded (`DF_TRUST_TIMEOUT`,
`DF_NET_TIMEOUT`).

**Which list is pinned** (the installer builds a temporary `--pinned` file; A4 §2.2):
- For an existing install, it is `state/trust-pinned/signers.fpr` **plus every `--trust-fingerprint`** given on
  the command line (A4 §3.1; **open decision §17 OD-1**). A pinned list taken from the candidate release is never
  used.
- For a first install, the list comes from `--trust-fingerprint` (repeatable), or from the deploy checkout's
  `config/release-signers.fpr` passed through the payload. As implemented, a first install without either takes
  `DIR/config/release-signers.fpr` of `--source DIR`; with `--version`, DIR is the candidate clone, which this
  section forbids (§17 OD-1). Deploy always passes `--trust-fingerprint` and never reaches that path.

**Keys:** before verifying, the armored public keys of every `--keys FILE` (missing ones are skipped; the installer
passes `current/trust/release-signers.asc` and `state/trust-pinned/release-signers.asc`) and the candidate's
`keys/release-signers.asc`, **read from the tagged commit, never from the work tree**, are imported into the private
keyring. Only key material is imported; trust still comes from the pinned list. The verifier never reads the
candidate's `config/release-signers.fpr`.

**The installer's call** (A4 §2.2): `/bin/sh "$RT/libexec/mu2edaq-verify-tag" CLONE TAG --pinned FILE [--keys
FILE]...`, `RT` = the runtime of the running `mu2edaq-dotfiles`, `HOME` = the target home (a dry run uses a
temporary HOME, so nothing is written), stdin `/dev/null`, bounded to 180 s by `df_timeout`. Accepted only on exit 0
with a first line `ok <40 hex> <tag object> <commit>` whose fingerprint is in the pinned file; the installer then
archives exactly that commit and refuses (exit 6) when the tag ref moved meanwhile. `reject <reason>` with exit 4, a
verifier timeout and a missing verifier or gpg are exit 4; `reject` with exit 6 and any other outcome are exit 6 (1.4,
OD-4). Deploy runs the installed release's verifier where a release exists (OD-2).

**After activation:** `trust-pinned` is replaced with the candidate's `config/release-signers.fpr` only if the
candidate was signed by a key that is currently pinned (a verified tag always was). Dev installs and `rollback`
never change `trust-pinned`. Without `trust-pinned`, every update check ends as `error:no-pinned` and no prompt
appears.

**`gnupg/`** (A5 R6): directory 0700. `gpg.conf` holds exactly `batch`, `no-tty`, `no-autostart`,
`no-auto-key-retrieve`, `trust-model always` (plus a comment line); `common.conf` holds only a comment, so keyboxd
stays off on GnuPG 2.4 (EL10); both are rewritten only when they differ. `trustdb.gpg` is created once with
`gpg --trust-model pgp --list-keys`: with `trust-model always` gpg never creates it, and importing a revocation
certificate then fails ("Fatal: can't open trustdb.gpg") and skips the rest of the key file. `no-autostart` holds:
no agent, dirmngr or keyboxd socket appears. GnuPG's own dotlocks stay on (§17 OD-6). gpg never runs at login.

## 12. Supporting packages (D8)

`config/tools.yaml` and `config/packages.yaml` are rendered to `generated/tools.tsv` and `generated/packages.tsv`.

- **Tools** (`generated/tools.tsv`: `name required min_version method version url sha256 bin_relpath`; `required` is
  `1`/`0`; `-` marks an empty or TBD field), installed by the `method` column:
  - `none`: report only;
  - `tarball`: download (https only: `curl --proto =https`), verify sha256, extract to `~/.local/opt/<name>-<ver>/`,
    symlink into `~/.local/bin`. The pinned tarballs are for `DF_PLATFORM` (default from `uname`) `linux-x86_64`.
  - A system copy that meets `min_version` always wins. A file in `~/.local/bin` that is not our symlink into
    `~/.local/opt` (uv's own install, say) is never replaced.
  - Pins (A4 §1; each sha256 from the project's official checksum file): gh 2.104.0 (= `/usr/bin/gh` on mgr-01),
    bao 2.6.6 (= the openbao server), uv 0.13.13.
- **Packages** (`generated/packages.tsv`: `name repo ref install_cmd post_install status_cmd`; a `ref` of `-` means
  not released yet: skip the package): clone or fetch into `~/.mu2edaq/packages/<name>`, check out `ref` (the
  package's own tag scheme: shifter-tools and cluster-tools use `tMM.mm.pp`), run `install_cmd`, then `post_install`,
  from there.
  - mu2edaq-cluster-tools: `./install.sh` (ssh-selector), then copy `config/mu2e_daq.yaml` to `~/.config/mu2edaq/cluster-tools/`.
  - mu2edaq-shifter-tools (`t01.02.00`): `./install-commands.sh --yes` (commands to `~/bin`; it sets `MU2EDAQ_ROOT` in
    `~/.mu2edaq/env` by key). `--status` exits 0 clean, 1 drift, 3 not installed; `--status --json` has schema
    `mu2edaq-shifter-tools/install-commands-status/1`. Its manifest `~/.mu2edaq/manifests/mu2edaq-shifter-tools.manifest`
    uses the §9.1 line format preceded by `# key=value` header lines: readers skip lines starting with `#`.
  - mu2edaq-cluster-tools is pinned at `t01.01.01` (MC1 gateways, `proxy_user: mu2eshift` on Farm MC1).
  - Each successful `install_cmd` is recorded in `packages/<name>.installed` (§9.3); a package whose checkout is at
    that commit is skipped. `install_cmd` and `post_install` run with stdin `/dev/null`, output to stderr,
    `UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1`, bounded to 900 s and 300 s (A4 §3.12). Package tags are
    pinned but not signature-verified (no signer list exists for those repositories).
  - Package states (status, A4 §2.4): `not-released` (ref `-`), `not-installed` (no checkout, or no
    `<name>.installed`), `unknown` (no git), `error` (`status_cmd` failed), `clean` (HEAD = ref = installed commit),
    else `drift`.
- The packages step **never runs at login**. If one package fails, the install still succeeds with a warning (exit 1).
- **Legacy classification** (T-2): `share/legacy-fingerprints.json` is rendered to `generated/legacy-fingerprints.tsv`
  (`sha256 installed_as source path commit date`, sorted, `LC_ALL=C`). A replaced `.bashrc`, `.bash_profile`,
  `.bash_logout`, `.aliases` or `.profile` is **pristine legacy** if its sha256 is in the table with a matching
  `installed_as`, else **hand-edited** (listed for manual review; also when the table or a hash tool is missing).
  Both are backed up. `status`/report expose this as `legacy.files`. The retired `~/.aliases` is backed up on a first
  install and **left in place**; `status` then reports it in `W_LEGACY_FILES` (A4 §3.3; DESIGN B.5).
- **Adoption of legacy material** (install step 7; A4 §3.4, A6 §1.2 items 6–7):
  - `export NAME=VALUE` lines (optionally indented) in a replaced `.profile`, `.bashrc` or `.bash_profile` whose NAME
    matches `*KEY*`, `*TOKEN*`, `*SECRET*` or `*PASSWORD*` (case-sensitive) and whose VALUE is a literal (`'…'`,
    `"…"` without `$`, backquote or `\`, or a bare word) are appended to `secrets.env` (0600) unless the name is
    already there. The value is what sh sets (1.4): a bare word ends at a blank or `;`, a `#` inside it is data
    (`Pa#ss` is one word); a quoted part followed directly by more characters, and a word starting with `~`, are not
    adopted (`secrets_not_adopted`). Non-literal values (e.g. `$(cat …)`) are only reported (`secrets_not_adopted`). All of them are
    reported by name only.
  - The `# >>> mu2edaq-controlroom >>>` block is moved to `local/env.sh` (only with its end marker).
  - A legacy `~/.gitconfig`: every `safe.directory` value is appended to `~/.gitconfig.local` with
    `git config --file ~/.gitconfig.local --add safe.directory <value>` (each value once; the file's mode kept,
    0644 when new). Dropped: `user.name`/`user.email` (D5), `credential.*helper`, `core.pager`, `push.default`,
    `include.path`, `user.useConfigOnly` and the aliases `co b s f c` (the managed file has the equivalents). Any
    other key is listed by NAME for review (`gitconfig_review`; `user:pass@` stripped from URL key names). The same
    carry-over runs when a drifted managed `~/.gitconfig` is replaced (§8).
  - A legacy `~/.ssh/config` is backed up and listed for review; the managed one reproduces every live mgr-01
    option (§13), and other hand edits belong in `~/.ssh/config.local`.
  - Any other hand-edited legacy content is backed up only; the install report lists it for manual review in `local/`.

## 13. ssh configuration (A6)

`~/.ssh/config` is rendered from `home/ssh_config.in` and contains, in order:
1. the stub header;
2. `IgnoreUnknown GSSAPIKeyExchange,WarnWeakCrypto,UseKeychain,GSSAPIRenewalForcesRekey`;
3. `Include ~/.ssh/config.local`;
4. `Include ~/.mu2edaq/current/ssh/config`.

`current/ssh/config` is the concatenation of `ssh/config.d/NN-*.conf` files selected by **ssh class**. The class
comes from `generated/hostclass.tsv` (`pattern class sshclass`, first match wins, final `*` row = default class) and
the selection from `generated/ssh-classes.tsv` (`sshclass<TAB>frag,frag,...`, fragment basenames without `.conf`),
rendered from an `ssh_fragments: {<sshclass>: [<fragment>, ...]}` map in `config/host-classes.yaml` (A6 defines it). Host classes are `mgr mc2 mc1-worker mc1-console gateway mc1-gateway teststand`; `mgr` and
`mc2` share one ssh class because they share the NFS home.

**The ssh class follows the home domain** (captain decision 2026-12-09, 17.1): a rule of `classes` may carry its
own `ssh_class`, which overrides the `ssh_class` map for the hosts it matches, and `hostclass.tsv` column 3 carries
it. `mu2egateway*` is host class `gateway` with ssh class **`mc2`** (mu2egateway01 mounts mgr-01's `/home`, so one
`~/.ssh` serves both; the mc2 routes are right from any MC-2 gateway); `mu2edaq-gateway*` keeps ssh class `gateway`
(no `50-ierc-teststands-via-gateway`: no self-jump). The first rule of a class carries no override (render-config
checks it). `df_host_class TSV SHORT CLASS` (`install --host-class C`, `status` of an installed home) takes the
first row of CLASS whose pattern matches SHORT, else the first row of CLASS. Deploy refuses a home domain whose
member hosts have different ssh classes (`E_DOMAIN_MIXED_SSH_CLASS`, §14.4) and the report flags it
(`W_DOMAIN_MIXED_SSH_CLASS`, §14.5).

**The first release must reproduce the live mgr-01 options verbatim:**
- `WarnWeakCrypto no` for `*.fnal.gov mu2e-* 10.226.*` and the `mu2e-cfo-01*` names;
- `*-data*`: GSSAPI off, pubkey on;
- `mu2e-*`: `GSSAPIDelegateCredentials no`;
- the `calo-NN` to `mu2e-calo-NN` aliases.

**Jumps added inside the cluster:**
- direct within MC-2;
- `mu2e-mc1-worker-*` through `g2gateway01.fnal.gov` as `mu2eshift`, from non-MC-1 classes only (the cluster-tools
  inventory now says the same: Farm MC1 `proxy_user: mu2eshift`);
- `mu2e-mc1-cr-*`: the surveyed laptop route is via `mu2egateway01` as mu2eshift (VNC-Connection-Guide §6.4); from
  inside MC-2 A6 chose **direct**, as the live mgr-01 configuration does today; this is **unverified** and S-01/S-04
  confirm it live (if only the gateway works, a new mc2 fragment adds `Host mu2e-mc1-cr-*` /
  `ProxyJump mu2egateway01.fnal.gov`). From the consoles the workers are reached directly; if that fails live,
  `mc1-console` needs its own ssh class (A6 §4 items 1–2);
- IERC test stands through `mu2edaq-gateway.fnal.gov`.

`~/.ssh/config.local` is read first and wins, but it cannot extend `IgnoreUnknown` (ssh keeps the first one it reads):
additions to that list go into the managed line. A missing `config.local` or a dangling `current` is silent (ssh
falls back to its defaults). The managed files carry no `@RT@`/`@HOME@` tokens (OpenSSH expands the `~` of an
`Include` from `$HOME`).

`config/ssh-expectations.yaml` has a top-level `expectations:` list of `{class, dest, expect:{...}}`; `class` is the
**ssh class**; the keywords are `user hostname port proxyjump gssapiauthentication gssapidelegatecredentials
gssapikeyexchange pubkeyauthentication warnweakcrypto`; `proxyjump: none` means direct. It is rendered to
`generated/ssh-expectations.tsv` (`sshclass dest keyword value`; a dest starts with a letter or digit) for the POSIX
installer smoke test and `status` (D24).

**Evaluation** (A4 R1, A6 §1.2 item 3): `ssh -G -T -F <cfg> <dest> true </dev/null`, once per dest of the ssh class
(the rows of one class and dest are adjacent). The trailing command and `-T` are required: without them OpenSSH
9.9 and later print `Pseudo-terminal will not be allocated because stdin is not a terminal.` whenever stdin is not
a terminal, and stderr is never empty. A dest passes with exit 0, **empty stderr**, and every row matching:
- `yes`/`no` also match `true`/`false` (OpenSSH prints `pubkeyauthentication true`);
- `proxyjump none`: no `proxyjump` line and no `proxycommand` line;
- a keyword that this `ssh -G` does not print at all is unknown to that build and skipped (`warnweakcrypto` before
  OpenSSH 10.1, `gssapikeyexchange` without the GSSAPI patch); it is not counted as checked.
A failure is reported as `{"check":"ssh -G <dest>","detail":"<keyword>: expected <v>, got <w>"}` or
`"exit N: <first stderr line>"`. The **install smoke test** evaluates the configuration ssh would read after the swap
(the rendered `ssh_config` without its `Include` lines, then the staged release's `ssh/config`), with the rows of
the ssh class only (before 1.6 (report) it also took the rows named like the host class, which for `mu2egateway*`
would be the `gateway` rows); with no rows for the
class, or no fragments, `localhost` must still give exit 0 and empty stderr. **`status`** evaluates the same rows
with `-F ~/.ssh/config`, so `config.local` counts and a user's override shows as `W_SSH_EXPECTATION`, by design.
The shared checker is `df_ssh_expect` (`lib/install.sh`). Reference implementation: `tests/fixtures/A6/a6_helpers.py`.

`ssh_fragments` rules: each list is in concatenation order (ascending NN); every class starts with
`00-ignore-unknown, 10-mgr01-live`; every fragment file must be selected by at least one class. Route table (A6.md
§1.1): MC-1 workers via g2gateway01 as mu2eshift from non-MC-1 classes; the IERC jump is not selected for `gateway`
(mu2edaq-gateway would jump through itself) or `teststand`; `*-data*` names are never jumped. The release
`ssh/config` is the concatenation in list order and is installed mode **0644** regardless of umask (ssh refuses a
group-writable included file: every ssh of the account would fail).

## 14. Operator tools (Python) and the remote protocol

### 14.1 Packaging
`pyproject.toml` declares the package `mu2edaq_bootstrap` under `src/`, with entry points
`mu2edaq-dotfiles-deploy = mu2edaq_bootstrap.deploy:main` and
`mu2edaq-dotfiles-report = mu2edaq_bootstrap.report.cli:main`. `bin/` holds bash launchers that use
`./venv/bin/python` when it exists, and otherwise `python3` with `PYTHONPATH=<repo>/src` prepended; symlinks to
them are resolved; they exit 3 without Python >= 3.9 and PyYAML (B).

### 14.2 Core API (B), consumed by C and D

```python
# settings.py
Settings = types.SimpleNamespace  # attribute per option; .sources: dict[name, "cli"|"env"|"dotenv"|"yaml"|"default"]
def load_settings(ns: argparse.Namespace, defaults: dict, env: Mapping[str,str] = os.environ,
                  dotenv_paths: Sequence[Path] = (), yaml_paths: Sequence[Path] = ()) -> Settings
# inventory.py
@dataclass(frozen=True) class Host: fqdn: str; short: str; groups: Tuple[str,...]; host_class: str;
                                     jump: Optional[str]; jump_user: Optional[str]
@dataclass class Inventory: hosts: Dict[str, Host]; source: Path; sha256: str
def load_inventory(path: Optional[Path], overrides: Sequence[Path], host_classes: Path) -> Inventory
def find_inventory(cli: Optional[str], env: Mapping[str,str], repo_root: Path) -> Path
# accounts.py
@dataclass(frozen=True) class Account: name: str; kind: str; expected_on: Tuple[str,...]; keytab: str
def load_accounts(path: Path) -> Dict[str, Account]
# selectors.py
@dataclass(frozen=True) class Target: host: Host; account: str
def select(inv: Inventory, accounts: Dict[str,Account], args) -> List[Target]
# versions.py
@dataclass(frozen=True) class Release: tag: str; tag_object: str; commit: str
def remote_releases(url: str, timeout: float = 20) -> List[Release]   # strict v-tags only, peeled, sorted ascending
def parse_vtag(tag: str) -> Optional[Tuple[int,int,int]]
# sshcmd.py
def write_ssh_config(run_dir: Path, inv: Inventory, settings) -> Path      # GSSAPI only, no delegation, ControlMaster on jumps
def ssh_argv(cfg: Path, host: Host, login: str, jump_user: Optional[str], remote_cmd: str = "exec /bin/sh -s") -> List[str]
# classify.py
REACH = ("ok","auth_denied","jump_down","timeout","dns","refused","unreachable","error")
def classify(rc: int, stderr: str, timed_out: bool) -> str
# payload.py
def build_payload(kind: str, *, nonce: str, accounts: Sequence[str], mode: str, tree_tar: Optional[bytes],
                  args: Sequence[str]) -> bytes                              # POSIX sh script for stdin
def parse_output(stdout: str, nonce: str) -> Dict[str, "AccountResult"]    # per account: rc, body
# executor.py
@dataclass class Limits: total: int = 12; per_jump: int = 4; per_host: int = 2; per_domain: int = 1
def run_tasks(tasks: Sequence["Task"], limits: Limits, timeout: float) -> List["TaskResult"]
# 1.6 (additive): run_tasks(..., *, pacer=None, on_hold=None, on_throttle=None); Task.domains: Tuple[str, ...]
@dataclass class Pacing: rate: int = 3; window: float = 60.0; backoff: float = 65.0; retries: int = 2   # from_settings
class Pacer: Pacer(pacing, clock=time.monotonic)   # one per tool run: per-host windows, hosts that accepted
THROTTLED = "throttled"   # TaskResult.reach after the retries; TaskResult.throttles (retried attempts), .throttled
# 1.7 (additive): Pacer(pacing, clock, *, state=None, wall=time.time, jump_live=None, owner=None)
#   .counted(task) -> [host, jump?]  .ready_for(task, now)  .claim(task, now) -> None | retry time
#   .accepted_within(host, since)  .evidence(host, kind, started)  .jump_starts  .blocker
# Task.jump_user: Optional[str]; TaskResult.throttle_on: Optional[str]; ThrottledAttempt.host (to_json "host")
def throttle_candidate(task, result) -> Optional[Tuple[str, str]]   # ("refusal"|"timeout", failing host) or None
# pacing_state.py (1.7)
class PacingState: PacingState(path, wall=time.time)   # .load() .claim(hosts, now, rate, window, owner) .accept()
                                                       # .accepted_at(host) .merge(starts, accepted, owner) .error
def open_state(settings) -> Optional[PacingState]; def state_path(settings) -> Optional[Path]   # "none": None
# sshcmd.py (1.7): DIRECT_OPTIONS = ("-o", "ControlPath=none") on every direct session
class MasterProbe: MasterProbe(cfg, ssh="ssh", ttl=1.0)   # .control_path(jump, user) .alive(jump, user) -> bool
# report/redact.py (1.7): Redactor(..., long_tokens=None)   # N: every run of N+ [A-Za-z0-9+=_-] -> <redacted>
# access.py
def access_order(host: Host, settings) -> Tuple[str,...]                   # ("login","root") etc.
```

### 14.3 Remote protocol
- **Invocation:** `ssh -F <run cfg> [-J <jump_user>@<jump> | -o ControlPath=none] <login>@<host> 'exec /bin/sh -s'
  < payload`. Since 1.7 every direct session (no `-J`) carries `-o ControlPath=none`: a direct session to a jump host
  matched the jump block and its `%C` equals that of the ProxyJump hop, so it attached to (or became) the hop's
  master, and a ControlMaster client prints nothing at `LogLevel INFO` when its master dies (live 2026-12-09, S-07:
  exit 255 after 33 s, empty stderr). The hops of jumped sessions keep sharing one master per (jump host, jump user).
- **root mode:**
  - each account runs as `runuser -u <acct> -- env -i HOME=<home> USER=<acct> LOGNAME=<acct> SHELL=<shell> PATH=/usr/bin:/bin /bin/sh <script>`;
  - no rc file is read;
  - the payload's temporary directory comes from `mktemp -d`, with mode 0755 and files 0644.
- **Output framing:** each account's frame is `__MU2EDAQ_BEGIN__ <nonce> <acct>`, stdout,
  `__MU2EDAQ_STDERR__ <nonce> <acct>`, stderr, `__MU2EDAQ_END__ <nonce> <acct> rc=<N>` (a newline precedes BEGIN;
  `parse_output` strips the framing newlines, so `body` and `stderr` are byte-exact; frames without a STDERR section
  parse with `stderr=""`). Bytes outside frames are discarded.
- **Transport:** the program travels base64-encoded inside one here-document and is `eval`ed only after it decoded
  completely, so a truncated or stdin-eating session runs all of it or none (payload exit 4 = undecodable).
- **Reserved per-account codes:** 100 account absent, 101 logged in as another account, 103 `runuser` missing,
  104 root mode without uid 0, 105 payload setup failed. Payload exit: 0 all frames printed, 3 setup failed, 4 not
  decoded. Account scripts must not use 100–105.
- **Environment** of the account script (both modes): the `env -i` list above plus `LC_ALL=C` and
  `MU2EDAQ_PAYLOAD_{DIR,TREE,KIND,MODE,ACCOUNT}`; cwd `/`, stdin `/dev/null`. Staged tools are run as
  `/bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" …` (the tree may sit on a `noexec` `/tmp`).
- **Per-run ssh_config** additionally sets `ControlMaster no` (jump hosts: `auto`), `RequestTTY no` and `LogLevel INFO`
  (INFO is required: OpenSSH reports a dead jump only as `Connection closed by UNKNOWN port 65535` at INFO).
  `ControlPath` is absolute; its directory may be at most 45 (macOS) / 49 (Linux) characters. `per_jump > 8` is refused.
  The run-directory path must not contain spaces or shell metacharacters: OpenSSH pastes `-F <path>` unquoted into
  the jump's ProxyCommand (B).
- **Remote time limit:** `build_payload(account_timeout=N)` adds a remote `timeout -k 10` (exit 124), so a hung
  remote install cannot hold `install.lock` after the operator's ssh died (B).
- **Test hooks:** `MU2EDAQ_PAYLOAD_PATH` and `MU2EDAQ_PAYLOAD_TMPDIR` are read from the remote session's environment;
  only root's own rc files (root mode) or the account's own (login mode) could set them, so no privilege boundary is
  crossed (B open issue 4).
- **Account scripts** (C §2.12): POSIX sh; arguments are `key=value` words (an unknown one: exit 2); each prints one
  JSON object on stdout (logs on stderr; schemas in §14.4); the tools' own exit statuses 0–7 or 124 pass through,
  anything else, the reserved 100–105 included, becomes 4.
- **Payload kinds:**
  - `probe`: discovery facts (OS, kernel, SELinux, Puppet, tool versions, default ccache, `/tmp` noexec, repository
    reachability; per account `getent`, home, `stat`, `findmnt -T` after the stat, sessions, and, only in the
    account's own view, `home-id`, installed version, lock, kill switches, clone, legacy rc files) as JSON
    (`mu2edaq-bootstrap/probe/1`);
  - `status`: a staged `mu2edaq-dotfiles status --json [--source <staged>] --no-network [--operator-principal P]`.
    The report passes `--source "$MU2EDAQ_PAYLOAD_TREE"`; deploy's self-contained `share/remote/status.sh` omits it,
    which selects the same tables (the staged tool's own tree; C §2.11). The report sends its own account script
    instead (§14.5);
  - `install`: git transport (clone or fetch into `~/.mu2edaq/bootstrap`, `checkout --detach` of the tag, HEAD must
    equal the release commit, else exit 6 `E_TAG_MISMATCH`), or bundle transport (the clone from the shipped bundle,
    then `origin` points at GitHub); a `~/.mu2edaq/bootstrap` that is not a work tree is moved aside to
    `bootstrap.broken.<UTC>`, never deleted; then the clone's `mu2edaq-dotfiles install --version V --yes --json
    --on-drift P --deploy-run ID [--host-class C] [--allow-downgrade] --trust-fingerprint F...` (which runtime runs
    it: §17 OD-2). `dry_run=1` clones nothing and runs the staged `install --dry-run --json --yes --source <tree>
    --allow-unsigned-dev --no-network`;
  - `sandbox`, `verify`, `uninstall`, `disable`, `enable` (DESIGN C.1). `disable`/`enable` need no release and no
    discovery: the root path where the class has one, else (or when root is refused) one login session per account
    whose remote command is `exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 /bin/sh -s`, which triggers the bash stub's
    `cmdline` switch (§3) and parses in every login shell (C §2.14). The switch itself uses only `mkdir`, a
    redirection and `rm`.

### 14.4 Deploy tool (`mu2edaq-dotfiles-deploy`, C; C-1, C-2)

- **Subcommands and options:** DESIGN C.1, plus `--checkout DIR`, `--runs-dir DIR`, `uninstall --restore
  latest|<UTC>` (passed through to the tool), `disable|enable --host-only` (writes `disable.<shorthost>`) and
  `canary --resume ID --decision go|no-go|rollback`.
- **Exit codes:**

  | Code | Meaning |
  |---|---|
  | 0 | every target at the target version, or the operation done everywhere |
  | 1 | some targets blocked, skipped or with a warning code |
  | 2 | failures (a run with a failure is 2 even if others are blocked) |
  | 3 | precondition failed (before a run directory exists) |
  | 4 | aborted: declined, interrupted, canary `no-go` |
  | 5 | **waiting for the operator**: `--print-commands` printed its `! bash` line; `canary` paused for a decision |
  | 64 | usage |

- **Target statuses** (`result.json`, `show-run`): `in-scope blocked skipped absent current installed would-install
  failed verified passed uninstalled rolled-back disabled enabled would-rollback would-disable would-enable`. A
  missing account or home is `absent` (info), or `skipped` where `config/accounts.yaml` `expected_on` covers the
  host's class (§17 OD-12).
- **Codes:** DESIGN C.2 codes where one fits. Deploy-local codes appear in `result.json` and the journal only, never
  in a status or report document: `E_DOWNGRADE` (installed newer than the target: use rollback), `E_LOCK_HELD`,
  `E_SANDBOX_LEAK`, `E_ROLLBACK_MANUAL` (the previous install was a dev tree), `E_SWITCH_FAILED`,
  `E_NOT_PROCESSED`, `E_PRECONDITION`, `E_PAYLOAD`, `E_NETWORK`, `E_TICKET`, `E_CHECKOUT`, `E_CONFIG`,
  `E_INVENTORY`, `E_SSH_CONFIG`, `E_REPLAY`, `W_VERSION` (installed version differs, not older), and since 1.4
  `E_OUTCOME_UNKNOWN` (the session ended before its frame; the step may have run) and `E_INTERNAL`, and since
  1.6 (report) `E_DOMAIN_MIXED_SSH_CLASS`, and since 1.7 `W_LOGIN_BUDGET` (sandbox: the added time of an
  interactive smoke login is not below `sandbox_login_budget_ms`; the target stays `passed`, exit 1).
- **Ssh class guard (1.6 (report)):** `plan`, `install`, `update`, `canary` and `sandbox` refuse a home domain whose
  member hosts resolve to more than one ssh class (`config/host-classes.yaml` as the installer resolves it, §13):
  every member is `blocked` `E_DOMAIN_MIXED_SSH_CLASS` with the detail `home domain Dn spans ssh classes (<short>
  <class>, ...)`, the domain stays in `plan.json`, and no session is opened for it. One install writes one `~/.ssh`
  for every member, so no install can serve both classes. `verify` and `uninstall` do not write the ssh
  configuration and are not guarded. Only the selected targets form domains: a domain member left out of the
  selection is not seen (the report, with full coverage, is).
- **Local modes (1.4):** `--local` accepts only an account of `config/accounts.yaml`, never root (exit 64; as root,
  `--local-accounts`). A local run records its uid (`selection.local_uid`); `rollback`, `--resume` and `ingest` of a
  local run refuse (exit 3) on another host than the recorded one, or for `--local` as another uid, unless
  `--allow-other-host` (a home both hosts share).
- **Rollback (1.4)** acts with the source run's settings snapshot (only options given on its own command line, and
  `runs_dir`, override it) and gives each target the transport its install used (the source run's `tasks.json`);
  an explicit `--transport git|bundle` wins. An install step journaled with `E_OUTCOME_UNKNOWN` is undone too.
- **Sessions (1.4):** a session that ended without a frame counts as never started (`blocked`) only for reach
  `auth_denied dns refused unreachable jump_down` (1.6: and `throttled`) or a connect/banner timeout; a local timeout or an ssh error after
  the payload was sent may have run the account script: `failed`, for install, uninstall and rollback with
  `E_OUTCOME_UNKNOWN`. The remote limit is `account_timeout = kind_timeout - (10 + 2 x connect_timeout + 30)`, at
  least 10 s, so it fires before the local one. With the defaults (verify 180 s, connect 15 s) a verify or status account gets 110 s (1.7: it was 10 s with verify 60). An account that `config/accounts.yaml` expects on the host's class is
  taken out of scope as absent only on its own view or the root path, never on a probe account's login session
  (blocked `E_UNREACHABLE` otherwise). `--print-commands`: `commands.sh` holds every session to the total cap with
  round-wide slot directories. An error that ends the tool (a run directory that cannot be created or read, any
  internal error) is exit 3 (`E_PRECONDITION`, `E_INTERNAL`), never 1.
- **Connections (1.6):** both tools pace new ssh connections per target host and retry throttled sessions; the
  rules are the same in deploy and the report:
  - **pacing:** a session to host H starts only while H had fewer than `connect_rate_per_host` (default 3) session
    starts in the last `connect_rate_window_s` (default 60) seconds. The window spans every round of the run
    (discovery probe included) and counts every attempt, retries included; it is independent of the concurrency
    caps, and holds back only H's queue. 0 turns pacing off. `--print-commands`: `commands.sh` applies the same
    window in whole seconds (`<run>/rate/<host>`, all rounds of the run);
  - **throttled:** a session that `classify` calls `refused` or `jump_down` is `throttled` when H accepted a
    connection (reach `ok` or `auth_denied`) earlier in the run, or when another session to H that started within
    the window is still running and then proves acceptance (the decision waits for it). A throttled session is
    queued again after `throttle_backoff_s` (default 65), at most `throttle_retries` (default 2) times; then its
    reach is `throttled` (`executor.THROTTLED`, a deploy `blocked` `E_UNREACHABLE`). A host that refuses from its
    first connection stays `refused`, without a retry. `throttled` is never `auth_denied`: no access fallback.
    `commands.sh` retries an ssh exit 255 whose stderr reads as a refusal on a host that accepted a session in an
    earlier round or in this one, and writes `out/<i>.throttled` (`N FINAL`);
  - **record:** journal `session` records carry `throttled` (attempts the limit refused) and, in direct mode,
    `throttles` (`[{reach rc secs stderr backoff}]`, the retried attempts); `end` carries `throttled` (sessions with
    a throttled attempt); `result.json` adds `summary.throttled_sessions` when non-zero;
  - **across runs, jump hosts, connect timeouts (1.7):**
    - the window is kept in the **pacing state** (`pacing_state`, default
      `~/.cache/mu2edaq-bootstrap/pacing-state.json`, schema `mu2edaq-bootstrap/pacing-state/1`: per host the starts
      `[epoch, owner]` and the last acceptance `accepted`), shared by every run of deploy and the report of the
      operator's account: a run starts from the other runs' starts within the window, and claims each start under
      an exclusive `flock` of `<file>.lock` (read, check every counted host's window, append, replace the file
      atomically), so back-to-back and concurrent runs together keep within `connect_rate_per_host` per
      `connect_rate_window_s`. Entries older than `max(3600 s, window)` and more than 256 per host are dropped. A
      file that cannot be read counts as empty and is rewritten; one that cannot be written turns the state off
      for the run (a note on stderr, a report run warning), which then paces itself alone. `none` turns it off;
    - a session through a jump host J (`-J`, J other than the target) also counts as a new connection to J,
      unless a live ControlMaster for (J, jump user) carries the hop: `ssh -G -F <cfg> -l <user> J` (no connection)
      gives the `ControlPath`, a Unix-socket `connect()` to it tells whether a master listens (cached 1 s). The
      session starts only when every host it counts against has room;
    - a failed attempt is judged on the host that failed: J when the hop's own ssh reports `ssh: connect to host J
      port N: ...` or `Connection to J port N timed out`, else the target. Besides a refusal (`refused`,
      `jump_down`), a **connect timeout** of ssh itself (`classify` says `timeout` and the tool did not stop the
      session) is a throttle candidate. The evidence: for a refusal, an acceptance by that host earlier in this
      run (1.6) or within `connect_rate_window_s` before the attempt started in another run (the state); for a
      timeout, an acceptance within `connect_rate_window_s` before the attempt started, in any run. Each retry is
      judged again by its own start. A jumped attempt that reached or was judged by the target (`classify.HOP_PROVEN`)
      is an acceptance by J. An ssh exit 255 with an empty stderr is never a candidate (`error`);
    - `commands.sh`: `rate/<host>.seed` (the state's other starts when the script is written) counts in the
      gate, a session through a jump host without a live master (`ssh -F <cfg> -O check -l <user> J`) passes J's
      gate too, `rate/<host>.seen` holds the epoch of the last acceptance (seeded from the state, then written
      by the script) for the timeout evidence; `ingest` merges `rate/` into the state (owner `commands:<run>`);
    - journal `throttles[]` entries add `host` (the host whose limit the attempt met);
  - **root sessions per host:** root-mode items of one round that go to the same host with the same payload (kind,
    arguments, tree, remote command) run as **one** session for all their accounts (`runuser` per account, each
    account's files written by that account; key `<step>:<n>:root:<host>[<accounts>]`, `meta.targets`, `domains`
    for the `per_domain` cap; session timeout = per-kind timeout x accounts, `account_timeout` per account).
    `access_order` in `config/fleet.yaml` is `[root, login]` for `mgr` and `mc1-worker` (17.1, 2026-12-09).
- **Settings:** B's `FLEET_DEFAULTS` (1.6 adds `connect_rate_per_host` 3, `connect_rate_window_s` 60,
  `throttle_backoff_s` 65, `throttle_retries` 2: YAML `limits.*`, environment `MU2EDAQ_DOTFILES_{CONNECT_RATE_PER_HOST,
  CONNECT_RATE_WINDOW_S,THROTTLE_BACKOFF_S,THROTTLE_RETRIES}`, options of the same names on both tools; 1.7 adds
  `pacing_state` (`limits.pacing_state`, `MU2EDAQ_DOTFILES_PACING_STATE`, `--pacing-state FILE` on both tools),
  `sandbox_samples` 5 (1-20; `sandbox.samples`, `MU2EDAQ_DOTFILES_SANDBOX_SAMPLES`, `sandbox --sandbox-samples N`)
  and `sandbox_login_budget_ms` 250 (`sandbox.login_budget_ms`, `MU2EDAQ_DOTFILES_SANDBOX_LOGIN_BUDGET_MS`,
  `sandbox --sandbox-login-budget-ms MS`); no login knob collides) plus the
  deploy-only `checkout` (release source checkout, default this repository), `runs_dir` (default `<repo>/runs`, git-ignored), `lock_retries` (3) and `lock_retry_delay` (15 s);
  environment `MU2EDAQ_DOTFILES_{CHECKOUT,RUNS_DIR,LOCK_RETRIES,LOCK_RETRY_DELAY}`. They are kept out of the shared
  `config/fleet.yaml` (§17 OD-10). `meta.json` stores a snapshot of every setting, so `--resume`, `ingest` and
  `rollback` act with the settings of the original run.
- **Run directory:** `<runs_dir>/<id>/`, mode 0700, files 0600. The id is `<UTCcompact>-<command>[-<wave>]-<4 hex>`
  (e.g. `20261208T150405Z-install-W1-3fa2`; a wave label matches `[A-Za-z0-9_]{1,16}`) and is also the
  `--deploy-run` recorded in `INSTALLED.*` and `history.log`. Files:

  | File | Content |
  |---|---|
  | `meta.json` | `mu2edaq-bootstrap/run-meta/1`: command, selection, settings, release, trust list, run options |
  | `plan.json` | `mu2edaq-bootstrap/plan/1`: targets, domains, release |
  | `journal.jsonl` | the journal (below) |
  | `ssh_config` | the per-run ssh configuration (§14.3) |
  | `tree.tar.gz`, `tree-bundle.tar.gz` | the staged payload tree (`git archive <tag> VERSION runtime home ssh config keys`, deterministic gzip); the bundle tree adds `bundle/mu2edaq-bootstrap.bundle` with every strict tag |
  | `rounds/<NN>-<name>/` | one directory per round of sessions: `tasks.json`, `out/<i>.{stdout,stderr,rc,secs,timedout}` (and `payload/<i>` in print mode) |
  | `commands.sh` | `--print-commands`: the commands of the round that waits for the operator |
  | `result.json` | `mu2edaq-bootstrap/deploy-result/1`: summary, per-target results, exit code; also the `--json` output |
  | `canary.json` | `canary` runs: the pause state and the decision |

  `show-run --json` prints `mu2edaq-bootstrap/show-run/1`.
- **Journal** (`journal.jsonl`, append-only, one JSON object per line): every record has `seq`, `t` (ISO-8601 UTC)
  and `event` ∈ `run preflight session discovery plan confirm step decision end`; `session` records come one per
  session, in spec order after their round; `discovery` one per host. A `step` record has `step` ∈ `pre-state install
  member-verify split verify sandbox uninstall rollback disable enable`, the fields `target host account domain label
  outcome code detail access`, `attempts[{mode reach rc frame_rc}]`, and `before`/`after` states `{installed version
  release_id drift legacy backups home_id}` (`after.backup`: the backup set the install wrote). A `sandbox` step adds
  `sandbox{stage transport real_home_unchanged samples budget smoke}` (1.7): `budget{limit_ms ok over unknown}`
  (`ok` false: an interactive command is over, null: not judged for want of a baseline) and per smoke command
  `{cmd interactive available}`, then for an available one `rc samples samples_ms median_ms p95_ms
  baseline_median_ms baseline_p95_ms added_ms_p95 over_budget stdout_bytes stderr_bytes stdout_head stderr_head
  baseline{rc samples samples_ms stdout_bytes stderr_bytes stdout_head stderr_head}` (definitions under
  "Sandbox" below). `show-run --json` adds `sandbox[{target outcome code sandbox}]`. Rollback reads only
  `step` records with `step=install, outcome=installed`. `ingest` re-runs the logic over the recorded rounds and
  writes only the records past those already in the file (replay numbering from 1), so no record appears twice.
- **Account-script documents** (`share/remote/*.sh`; `lib.sh` is prepended to all but `status.sh`):
  `mu2edaq-bootstrap/{probe,install-session,verify-session,uninstall-session,switch}/1` and (1.7)
  `mu2edaq-bootstrap/sandbox/2`, the tools' own JSON embedded as strings; `status.sh` prints the tool's status
  document unchanged (and `mu2edaq-bootstrap/error/1` with exit 4 when the payload has no staged tool).
- **Sandbox (1.7, gate G2):** `sandbox.sh ... samples=N` first runs the smoke commands (`bash -l -i`, `sh -l`,
  `tcsh -l` when installed, `bash -c true`) with an **empty** throwaway home (the baseline: system rc files only,
  never the account's own or legacy ones), then installs and runs them in the installed throwaway home; both with
  `env -i HOME=H USER LOGNAME SHELL PATH=/usr/bin:/bin TERM=dumb KRB5CCNAME=FILE:H/krb5cc
  MU2EDAQ_DOTFILES_NO_NETWORK=1`, stdin `/dev/null`, at most 20 s per run, N runs per command (no further one once
  the command's runs took 20 s together). `sandbox/2` adds `samples` and per smoke command `interactive`,
  `available` (false and nothing else for a shell that is not installed), `samples_ms`, the largest
  `stdout_bytes`/`stderr_bytes` of a run, `stdout_head`/`stderr_head` (the first 512 bytes of the first run) and
  `baseline` (the same for the empty home); `ms` is gone. Exit 7 when an installed run exits non-zero, or when
  `sh -l` or `bash -c true` prints a byte on stdout or stderr; the baseline never fails the run. Deploy computes,
  with nearest-rank percentiles (`pP` = the ceil(P/100 x n)-th smallest of n samples; the median is `p50`),
  `median_ms`, `p95_ms`, `baseline_median_ms`, `baseline_p95_ms` and `added_ms_p95 = p95_ms - baseline_median_ms`;
  the interactive commands (`bash -l -i`, `tcsh -l`) must have `added_ms_p95 < sandbox_login_budget_ms`, else
  `W_LOGIN_BUDGET` (a passed target with a warning; it never fails the sandbox). The heads go into the step record
  through the report's redactor with `long_tokens=24`; `show-run` prints the table and the stderr heads of the
  interactive commands, control characters as `\xNN`.

### 14.5 Report tool (`mu2edaq-dotfiles-report`, D; D-10)

- **Settings:** B's `FLEET_DEFAULTS` plus `report_checks` (YAML `report.checks`, environment
  `MU2EDAQ_DOTFILES_REPORT_CHECKS`) and `report_fail_on` (`report.fail_on`, `MU2EDAQ_DOTFILES_REPORT_FAIL_ON`);
  `--out`, `--source`, `--operator-principal`, `--run-id` and `--ssh-probe-dest` are command line only.
  `SOURCE_DATE_EPOCH` fixes the run timestamps (golden tests). The `report.*` keys in `config/fleet.yaml`: §17 OD-10.
- **Exit codes:** DESIGN C.2 (0 clean, 1 warnings, 2 errors, 3 incomplete coverage, 64 usage). Usage and
  configuration errors are found before any session starts. An internal error or Ctrl-C before a report exists is 3
  (never 1); Ctrl-C during collection still writes the partial report (3).
- **Account script** `share/report/collect.sh` (payload kind `status`; read-only: it writes nothing anywhere). Its
  stdout, in order (anything else goes to stderr):
  - `@@mu2edaq-report 1`;
  - `@@facts`, then `key=value` lines (host facts, collected only as `--facts-account`);
  - `@@exists` (only with `--exists LIST`), then one line per account: `ACCOUNT<TAB>1<TAB>HOME<TAB>SHELL`,
    `ACCOUNT<TAB>0` or `ACCOUNT<TAB>?` (no getent);
  - `@@status rc=N`, then the staged status document verbatim (`rc=127` when the payload carries no tool);
    omitted with `--skip-status`;
  - `@@end`.

  Options: `--facts-account NAME --checks LIST --vault-addr URL --github-url URL --realm REALM
  --operator-principal P --exists LIST --skip-status --ssh-probe DEST --probe-timeout N`. The staged status runs as
  `/bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" status --json --source "$MU2EDAQ_PAYLOAD_TREE"
  --no-network [--operator-principal P]`. The Vault probe uses only the staged tree's `generated/config.sh`
  address. Its facts (1.6 (report)): `vault.addr`, `vault.health` (`ok standby sealed uninitialized unreachable
  error skipped`), and only for `unreachable` or `error` `vault.curl_rc` (curl's exit status) and `vault.reason`:
  `dns` (6), `refused` (7), `timeout` (28; 124 or 137 when `timeout(1)` fired), `tls` (35 51 53 54 58 59 60 64 66
  77 80 82 83 90 91), `http:<code>` (an answer that is not openbao's), `other:<rc>`. The host record's `vault`
  carries them as `reason` and `curl_rc` (`fleet-report-v1.json`, optional keys); `W_VAULT_UNREACHABLE`'s detail
  ends with `<reason> (curl exit N)` and its hint is the reason's (the port on the server for refused and timeout,
  the host's CA trust for tls, its resolver for dns).
- **Connections (1.6):** pacing and throttled retries as in 14.4. Each throttled attempt is an `attempts[]` entry
  with reach `throttled`, and gives the info code `I_THROTTLED` (fleet-only, `core`); a target whose attempts were
  all throttled has reach `throttled` and `E_UNREACHABLE`; a run warning counts the throttled sessions. Root mode
  is one session per host for every pending account; a root path that answers with the reserved 103/104 moves the
  accounts to the next mode, as `auth_denied` does. `--local` sessions are not paced. Since 1.7 the report shares
  deploy's pacing state (`--pacing-state`; a state that cannot be used is a run warning), counts jump hosts, judges
  connect timeouts, and runs direct sessions with `-o ControlPath=none`, all as in 14.4.
- **Domains and caps (1.4):** home domains come from deploy's `domains.build_domains` (OD-9; ids keep the report's
  form `marker:<uuid>`, `nfs|local:<owner>:<inode>`, `unknown:<target>`); a session to a host that is a jump host of
  the selection counts against its `per_jump` cap; an account expected on the host's class is collected through its
  own login even when the probe account's `@@exists` says it is absent. A domain whose member hosts map to more
  than one ssh class gives every member `W_DOMAIN_MIXED_SSH_CLASS` (warn, check `home`; 1.6 (report)), with the
  hosts and classes in the detail: deploy refuses that domain (§14.4).
- **`--out DIR`** (created 0700, files 0600, written atomically): `report.json` (`mu2edaq-dotfiles/fleet-report/1`,
  `share/schema/fleet-report-v1.json`), `report.txt`, `report.html`, and `raw/` with one redacted raw record per
  target (`raw/<account>@<fqdn>.json`) plus `raw/_run.json`; raw records of targets that are not in the run are
  removed, nothing else is touched.
- **Raw record** `mu2edaq-dotfiles/report-raw/1` (observations only; issues, symbol and domain are re-evaluated on
  load, so old raw data gets new rules): `schema key ("<account>@<fqdn>") host{fqdn short class groups jump
  jump_user} account kind expected attempts[{mode login reach rc secs}] reach absent payload_rc error facts{}
  status (the status/1 document or null) status_rc stderr collected_at collector{via (ssh|local|file), mode
  (login|root), run}`. `reach` is one of B's `REACH` values, `throttled` (1.6) or `skipped`.
- **Run file** `mu2edaq-dotfiles/report-run/1` (`raw/_run.json`): `schema id started_at finished_at mode
  (fleet|local|from-dir) tool tool_version collector_host checks fail_on access source from_dir compare interrupted
  warnings repo{url latest releases error} inventory{source sha256 hosts overrides warnings}`.
- **`--from-dir DIR`** reads `DIR/raw/*.json` (or `DIR/*.json`): raw records, the run file and bare `status/1`
  documents; anything else is skipped with a run warning; selection options are refused (64).

## 15. Test harness (E)

- **`tests/helpers/layout.py`:**
  - `make_installed_home(tmp_path, repo_root, account="mu2etest", release_id="test") -> Path`: builds
    `~/.mu2edaq/releases/<id>` from `runtime/`, renders `@RT@` and `@HOME@`, copies the `home/` stubs, writes a
    MANIFEST and the `current` symlink. It is independent of A4, so the runtime streams can test before the installer lands.
  - `run_shell(kind, home, cmd=None, interactive=False, login=False, env=None, stdin=b"", timeout=10) -> Result(rc, out, err, secs)`,
    where `kind` is one of `bash`, `sh`, `posix`, `dash`, `tcsh`. For tcsh, `interactive=True` is **not**
    interactive for this runtime (no terminal on stdin, §3): interactive tcsh tests use `run_pty` (A2 §2.1, R8).
  - `run_pty(kind, home, script, env, timeout, *, login=False)`; a step is `(expect, send)` or
    `(expect, send, step_timeout)`; returns a `Transcript` (str) with `.raw`, `.rc`, `.secs`.
- **`tests/fakes/bin/`:** recording shims for `kinit`, `klist`, `kdestroy`, `curl`, `gpg`, `bao`, `ssh`, `getent`, `findmnt`,
  `runuser`, `hostname` and `id`.
  - Each appends a JSON line to `$SHIM_LOG`.
  - Behaviour is controlled by `SHIM_<NAME>_RC`, `SHIM_<NAME>_STDOUT_FILE`, `SHIM_<NAME>_STDERR_FILE`,
    `SHIM_<NAME>_SLEEP` and `SHIM_<NAME>_PASSTHROUGH=1`; also `SHIM_RECORD_ENV`, `SHIM_KRB5_ROOT` (relocates
    `/tmp/krb5cc*`), `SHIM_ID_UID`/`SHIM_ID_USER`. A 13th shim, `stat`, emulates GNU `stat` on fake-fleet hosts.
  - `ssh`/`getent`/`findmnt` read the fake fleet topology from `$FAKE_FLEET` (YAML). Since 1.6 a host may carry
    `rate_limit: {count, window, style}`: the fake ssh refuses a connection when `count` connections from the same
    source (the previous hop, or the client) arrived within `window` seconds, every attempt counted, with OpenSSH's
    messages (`style: channel`, or `mux` for the dead forward seen through a ControlMaster, or since 1.7 `drop`: a
    connect timeout on the leg that hit the limit), and logs `result: throttled`. Known limit (C-5, D-7): a
    login-mode payload runs its account scripts under `env -i … PATH=/usr/bin:/bin`, which drops `FAKE_FLEET_*` and
    the fakes; C works around it with `tests/fixtures/C/bin/env` first on `MU2EDAQ_PAYLOAD_PATH`.
- **pytest markers:**
  - `shell`, `csh`, `pty`, `slow`;
  - `container`: runs inside `tests/container/run.sh alma9|alma10`;
  - `live`: only when `MU2EDAQ_LIVE=1`;
  - `needs_bash5`: skipped on macOS bash 3.2.
- **Container images:** almalinux:9 and almalinux:10, with `bash tcsh python3 python3-pyyaml python3-pytest
  krb5-workstation gnupg2 git openssh-clients util-linux coreutils procps-ng diffutils findutils dnf-plugins-core
  epel-release hostname tar gawk sed grep file`, plus `dash ShellCheck mandoc` from EPEL. Builds behind a
  TLS-inspecting proxy need `MU2EDAQ_TEST_CA_FILE` (see `tests/helpers/README.md`).
- **CI (`.github/workflows/*`): every `uses:` names an action by its full 40-hex commit SHA**, with the version in a
  trailing comment (`actions/checkout@11d5960a…  # v4.4.0`). This is the Mu2e organisation's policy
  (`sha_pinning_required`): a tag or branch reference ends the whole run in `startup_failure` (cb69db3, decided). Pins
  today: `actions/checkout` v4.4.0, `actions/setup-python` v5.6.0. A version bump changes the SHA and the comment
  together.

## 16. Revision log

- **1.1 (2026-12-08, after Phase 1).** Folded in the Phase-1 hand-offs (`docs/rollout/handoff/{A0,B,E,T}.md`):
  - §0 tcsh versions; §1 ownership (A6 owns the renderer in phase 2; T narrowed; captain maintains the A0 libs).
  - §5 `KRB_FALLBACK_KEYTAB=none` sentinel (empty = unset = default).
  - §6 `df_frag_pick`→`_df_frag`, `df_emit_init MODE [FD]`, `df_json_str` prints quotes, `df_lock_acquire` 2/4,
    `df_timeout` rules (fallback timer is killed with KILL since 63f9167).
  - §9.1 sort by path; MANIFEST excludes `INSTALLED.json`; §9.2 `manifest_sha256` only in JSON, value formats,
    release `home/` and `init/` rendering; §9.5 stale-lock break moves owner files; §9.7 `accounts` column.
  - §12 TSV column orders, `post_install`, `-` refs, package refs and status semantics, legacy classification.
  - §13 `hostclass.tsv` sshclass column and `*` row, `ssh-classes.tsv` from `ssh_fragments`, corrected MC-1 routes.
  - §14.3 framing with stderr, base64 here-document transport, reserved codes 100–105, script environment,
    ssh_config additions. B's additive API (keyword args with defaults, `JumpLedger`, `may_fall_back_to_root`,
    `settings.describe`, …) is documented in the module docstrings and `docs/rollout/handoff/B.md`.
  - §15 harness extensions and container package list.
  - Account `kind` ∈ `expert shifter subsystem console batch hwtest`; host-group names match `[a-z0-9][a-z0-9-]*`.
- **1.2 (2026-12-08, Phase 2 A6/D merged).** §1 `generated/ssh-expectations.tsv`; §3 header of the managed
  `.gitconfig`/`.ssh/config`; §7 "system gh"; §8 `status --source DIR`; §9.4 issue codes live in DESIGN C.2 and the
  schemas in `share/schema/`; §13 expectation schema, `ssh_fragments` rules, route table, release `ssh/config` mode
  0644. INSTALLED.json: empty `signer_fpr`/`deploy_run` are JSON `null` (harness fixed). The report's raw formats
  (`mu2edaq-dotfiles/report-raw/1`, `report-run/1`) and account-script protocol (`@@facts`, `@@exists`,
  `@@status rc=N`, `@@end`) are specified in `docs/rollout/handoff/D.md`. Open for integration: `report.*` keys in
  `config/fleet.yaml` must not warn in deploy (D-5).
- **1.3 (2026-12-08, Phase 2 merged: A1–A6, C, D).** Folds in every request to the captain, and every request for a
  contract or DESIGN change, of the twelve hand-offs (`docs/rollout/handoff/{A0,A1,A2,A3,A4,A5,A6,B,C,D,E,T}.md`)
  that 1.2 did not contain; DESIGN changed with it (A.1, B.1–B.15, C.1–C.3, C.5). Source tags in brackets.
  - **Corrections of what 1.2 stated wrongly:**
    - §3 the out-of-band line: 1.2's `'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'` is `Command not found` in a tcsh
      login shell; now `'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'` [C-3].
    - §3, §4 csh "interactive" is `$?prompt` **and** `-t 0`; non-interactive csh redirects `< /dev/null >& /dev/null`
      [A2 R2, §2.1].
    - §4 "under 00–19 nothing may fork" now names its one exception, `14-env.csh`'s interactive `getconf` [A2 R7].
    - §4 "one fragment failing never stops the next" holds for sh/bash only: tcsh unwinds the whole startup [A2 R1].
    - §4 the guards are not bash-only: the sh flavour neutralises `exit`/`logout` with aliases [A1-C2b].
    - §4 `14-env`, `30-identity`, `40-tools`, `50-aliases` rows [A1-C2c–e].
    - §8 smoke-test ssh form `ssh -G -T -F <file> <dest> true </dev/null` (stderr is never empty without it on
      OpenSSH >= 9.9) [A4 R1]; the dangling "§12.3" reference.
    - §13 the MC-1 console route is A6's choice (direct, unverified), no longer "A6 picks" [A6 §4].
    - §14.3 the payload kind `uninstall` was missing [C §1].
  - §0: only tcsh, and only builds that read `.cshrc` before `.login` [A2 §4].
  - §2: `state/tty/` [A5 R4]; the backup index `.mu2edaq-backup`, `packages/<name>.installed` [A4 R3]; `current` swap
    with BSD `mv -h` and its pre-flight, `releases/*.tmp`, dev release ids of a plain tree, GC as implemented
    [A4 §1, §3.9, §3.11]; `gnupg/` contents [A5 R6].
  - §3: reasons `env cmdline file host-file no-runtime no-bashrc`, `/proc/sys/kernel/hostname` under dash,
    `.bash_logout` honours the switches, `command . … || :`, `set -u` lifted around `/etc/bashrc` [A1-C1]; `.logout`
    re-checks the switches at logout, `.login` redirect, csh `no-runtime` = unreadable [A2 §2.6, §1].
  - §4: one driver for bash and sh, its flavours, `sh.sh`/`shrc.sh` [A1-C2a]; driver guards incl. `-u`/`-f`, `-x`/`-v`,
    SIGINT trap, `_mu2edaq_noexit` [A1-C2b] and their known limit in subshells [A1 open issue 8]; SKIP and `.bash`
    twins beyond `sh.d` [A1-C2f]; the login flag [A1 §1.2; OD-14]; the `14-env`/`40-tools` semantics of A2 §2.6, which
    both streams implement (A1 open issue 6 offers the earlier ones) [A1-C2e]; the csh driver order, `frag.csh`,
    spelled-out digit sets, `login.csh` [A2 §2.2, §2.5, §2.6]; csh lint rules [A2 §2.5]; no csh error containment
    [A2 §2.4, R1].
  - §5: non-interactive csh skips `dotfiles.env`, csh list knobs with blanks [A2 §2.2, §2.6]; timeouts of `0` fall
    back in the helpers [A3 R2]; `NO_PROMPT` [A5 R5] and `NO_NETWORK` [A4 §3.13] are not rendered knobs; fleet
    settings never reuse a knob name [B]; relative `KRB_FALLBACK_KEYTAB` [A3 §1.6].
  - §6: `df_rt`, the `df_lock_state` owner form, `df_vercmp` status 2 [A0 §1.3]; `lib/krb.sh` details [A3 §1.6];
    `lib/trust.sh` functions, `DF_TRUST_TIMEOUT`, `DF_NET_TIMEOUT` [A5 R1]; A4's `df_integrity_scan` and
    `df_ssh_expect` [A4 §2.2, §2.3]; the csh libraries [A2 §1].
  - §7: helper output rules (code printed at the end, csh line form, `--version` form, usage exit 2) [A3 §1.1];
    consumer convention: sh evaluates session/secrets only on exit 0, identity whatever the status; csh through
    `lib/evalcode.csh` [A1-C3, A2 §2.3, R4, A3 R3]; the TAIL calling convention [A1 §1.4, A2 R5, A5 §2]; `whoami`
    without a mode prints on stdout [A3 R2]; `mu2edaq-verify-tag --home`, `mu2edaq-integrity` exit 4 and its
    `integrity/1` document, `mu2edaq-update-check` exits 0/2/3/4 [A5 R2]; `mu2e-krb` needs get-kerberos-ticket
    >= 1.3.0 [A3 §1.3, R8].
  - §8: the options every command accepts, `--home` isolation, exit 2 for a refused dev install [A4 R2, §2.1];
    `--source` with and without `--version`; default `--on-drift backup` [A4 R3]; the `--json` schemas incl. the
    `backup` key [A4 §2.1, C-4]; idempotence; the detailed install steps and smoke tests [A4 §1, §2.3, R1]; drift vs
    legacy, `uninstall` and `--restore latest`, `repair`, `rollback` [A4 §3.2, §3.5–§3.8, R3].
  - §9.1: MANIFEST paths through `releases/<id>/` [A5 R11]; both scanners' rules and the `integrity.status` mapping
    [A4 §2.2, R6; A5 §1.3, §2; OD-3]. §9.2: `COMMIT` null for a plain-tree dev install, `INSTALLED_AT` = the release
    id's stamp [A4 §3.10, §3.14; OD-7]. §9.3: `latest` vocabularies, tag fields on errors and the due rules, the
    snooze covers older tags [A5 R3]; `history.log` `<who>` [A4 §3.10] and deploy's switch lines [C §2.14];
    `home-id` values [A4 R3]; `tty/` [A5 R4]; the backup index and package records [A4 R3]. §9.4: one issue per code
    [A4 R14]; fleet-only codes, `safe_mode.reason`, read-only rules [A4 §2.4; D-3]. §9.5: the update check holds
    `install.lock`, the TAIL's lock display [A5 §1.4, §2]; deploy never breaks a lock [C §2.10, open issue 4].
    §9.6: the complete grammar [A0 §1.5, A3 R5]. §9.7: the generic grammar, the Vault rows, the curl path, csh drops
    [A3 §1.4, §1.5].
  - §10: binding also with `KRB=off`, no `klist`, unknown uid, the cache name made before anything is destroyed,
    the row "delegated without a person" [A3 R1, §1.2]; `MU2EDAQ_IDENTITY_CC`, `MU2EDAQ_KRB_PREV` and the
    `MU2EDAQ_PERSON_SRC` values [A3 R1]; the four `GIT_*` variables always together, csh-unquotable `people.tsv`
    values ignored in every shell [A3 R11, A6 §1.3]; the identity commands [A3 §1.3, R5].
  - §11: the VERSION newline rule [A5 R6]; no OpenPGP signature = `unsigned`, the gpg configuration git cannot
    override, every `VALIDSIG` pinned, the reject and environment reasons, git isolation [A5 §1.1, R2]; the pinned
    list = `trust-pinned` + `--trust-fingerprint`, and the `--source` fallback [A4 §3.1, R4; OD-1]; keys read from
    the tagged commit [A5 §1.1, A4 §2.2]; the installer's verifier call [A4 §2.2; OD-2, OD-4]; `common.conf`, the
    one-time `trustdb.gpg`, dotlocks [A5 R6, R8; OD-6].
  - §12: tool pins, https only, `DF_PLATFORM`, foreign files in `~/.local/bin` [A4 §1, §3.12]; package records,
    bounds and states [A4 §2.4, §3.12]; `~/.aliases` left in place [A4 §3.3]; adoption: literal values only, the
    `.gitconfig` carry-over with `safe.directory`, the legacy `.ssh/config` [A4 §3.4, A6 §1.2 items 6–7].
  - §13: `config.local` and `IgnoreUnknown`, no tokens [A6 §1.1, §4]; the evaluation form, the comparison rules,
    smoke versus status [A4 R1, §2.3; A6 §1.2 items 3–4]; the MC-1 console routes [A6 §4].
  - §14: launcher exit 3 [B]; §14.3 run-directory charset, `account_timeout`, test hooks [B], account scripts,
    payload kinds and the disable/enable login fallback [C §2.11, §2.12, §2.14]; **§14.4** deploy exit 5 and target
    statuses [C-1], run directory, journal and account-script documents [C-2], deploy-local codes and settings
    [C §2.3, §2.4]; **§14.5** the report's settings and exit codes, the `collect.sh` protocol, the `--out` layout,
    `report-raw/1`, `report-run/1` and `--from-dir` [D-10, D §3].
  - §15: tcsh needs `run_pty` [A2 §2.1, R8]; the fake fleet's `env -i` limit [C-5, D-7]; CI actions pinned by SHA.
  - **Decisions recorded** (already taken, not open):
    - mu2edaq-kerberos **v1.3.0 is held** on `origin/feat/openbao-mgr01` (174913c) until the openbao setup and the
      keytab migration (U1, U2): power-recovery mints tickets through the sibling checkout. Merging and tagging wait
      for the user's approval after U2 (U6). Until then `mu2e-krb <id>` refuses the older tool with one line and
      changes nothing; nothing else in this repository depends on it [A3 R8; §7; DESIGN C.3].
    - **CI actions are pinned by full commit SHA** (Mu2e organisation policy `sha_pinning_required`; cb69db3) [§15].
  - **Open for integration** (code owned elsewhere; the contract text already says what is wanted):
    - `generated/hostgroups.csh` uses `$HOST:ar:q`, which tcsh 6.21 strips to one domain; render
      `set _mu2edaq_hg_h="$HOST:ar"`, and drop the renderer comment "a quoted pattern is compared literally" (quoted
      `=~` patterns glob on 6.21–6.24) [A2 R3; A6/captain].
    - The 1.2 out-of-band line is still printed by the stub comments (`home/bashrc`) and `mu2edaq-dotfiles --help`
      [C-3; A1, A2, A4].
    - CI's `tag-version` job strips all white space from VERSION; apply the §11 rule [A5 R6; E].
    - `df_timeout`'s fallback (no `timeout(1)`, i.e. macOS only) signals CMD but not its children; two load-dependent
      test failures were seen; consider running CMD in its own process group [A2 R11, A3 R4; captain, `lib/common.sh`].
    - One interactive login per shell through the real A3/A5 helpers (all tests so far used stand-ins), then the
      canary on a real terminal [A1-C4, A1 open issue 1, A2 open issue 2; DESIGN B.14 item 14].
  - **Open decisions:** §17, OD-1 to OD-16. The interpretations A4 §3.2–§3.15, C §2 and D §2–§3 asked to be
    confirmed are recorded here as implemented: they fill gaps of 1.2 and contradict no other hand-off, except where
    §17 says so.

- **1.4 (2026-12-09, stream R-FIX: the confirmed findings of the adversarial review, OD-3, OD-4, OD-9, OD-14).**
  Hand-off `docs/rollout/handoff/RFIX.md` (findings by id, commits, what was not done). Contract changes:
  - §2, §4, §8: the drivers carry the release id (`@ID@`) and build `$HOME/.mu2edaq/releases/<id>`; the csh driver's
    safe-mode fallback without `lib/frag.csh`; the smoke-test scratch HOME has the account layout [shell-runtime-1,
    installer-trust-3].
  - §3, §7, §10: `identity --logout PID` and its call from the logout drivers (a person's `--krb` TGT does not outlive
    the login); `MU2EDAQ_TTY_SESSION` paired with every tty marker; `MU2EDAQ_KRB_PREV` bound to `MU2EDAQ_KRB_TTY`;
    a marked Vault token dropped with its identity; `krb --back` refusals; stale person caches
    [krb-identity-secrets-1 to -4].
  - §4: the containment limit of the guards (errexit/nounset inside a local file) and doctor's note; `set -x`/`-v` off
    around secret-carrying evals; `onintr -` around the csh helper calls [shell-runtime-2, -3, -4].
  - §5, §6: cache-only Kerberos calls bounded by `min(KRB_TIMEOUT, 2)`; `df_cc_principal` 124; the binding functions
    of `lib/krb.sh` [performance-failure-modes-1].
  - §6, §7, §8, §11: the verifier answers `ok <fpr> <tag object> <commit>`, environment reasons exit 4 (OD-4); the
    installer archives exactly the verified commit and refuses a moved tag; `update` locks before it fetches; the
    newest annotated verifying tag when no version is given; the no-op path finishes trust, history and home-id;
    `repair` checks out only the verified installed commit [installer-trust-2, -5, -6, -8].
  - §6, §7, §9.1: one integrity rule set in `mu2edaq-integrity` (OD-3), linear in the MANIFEST size
    [performance-failure-modes-2].
  - §6, §9.5: an ownerless lock directory is claimed [installer-trust-7].
  - §12: adoption takes a bare word as sh does (`#` inside a word is data) [installer-trust-4].
  - §14.4: local-mode checks and `--allow-other-host`, rollback settings and transports, `E_OUTCOME_UNKNOWN`,
    `E_INTERNAL`, internal errors exit 3, the remote time limit margin, the probe-trust rule, the print-mode total cap
    [fleet-tools-2, -3, -4, -5, -6, -7, -9].
  - §14.5: domains through `build_domains` (OD-9), the gateway's `per_jump` cap, expected accounts collected through
    their own login [fleet-tools-5, -8].
  - Not part of the contract text: doctor's 30-day key-expiry note (DESIGN B.15) [installer-trust-9]; the tail's
    fork savings [performance-failure-modes-3, -4, -5] and the unwritable-snooze notice [-6]; the measurement rig's
    `secrets.env` [-7]; OD-14 in A3's hand-off.
  - DESIGN changes requested from the captain (DESIGN is not edited by R-FIX): RFIX.md section 4.

- **1.5 (2026-12-09, release preparation of v0.9.0: the findings BS-001..BS-005 of `docs/package.yaml`).** Branch
  `release/0.9.0-prep`. DESIGN changed with it (the RFIX section 4 items, and B.15 below).
  - §2, §8: **releases ship the man pages** (captain, BS-003). `man` joins the installer's `git archive` list
    (`runtime home ssh keys config man VERSION`) and is staged as `releases/<id>/man/` (files 0644, directories 0755,
    editor debris skipped), so the pages are part of the release and of its MANIFEST: integrity checks them at login
    like every release file, and a hand edit is drift. A source without `man/` (a release before 1.5) installs
    without one. Deploy's payload tree (§14.4 `tree.tar.gz`, for dry runs and the staged status) stays without
    `man/`, so a deploy dry run's release has no man pages.
  - §4 `12-manpath`: `$HOME/.mu2edaq/current/man` after the `MANPATH_PREPEND` directories, added by the fragment as
    `10-path` adds `current/bin`, in sh and csh. The unset or empty case now builds the list as the other case
    always did (absolute entries only, no duplicates) and adds the trailing `:`; the parity test compares csh with
    the sh fragment itself [BS-003].
  - §8 idempotence: a missing or empty `state/trust-pinned` counts as a differing list, so an identical reinstall
    with `--trust-fingerprint` re-pins it (the 1.4 behaviour, now stated and pinned by regression tests) [BS-004].
  - Closes the 1.3 item "the 1.2 out-of-band line is still printed by the stub comments": `home/bashrc` names
    `'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'` [BS-001].
  - Not part of the contract text: `tests/helpers/README.md` names the container user `dfbuild` [BS-002]; doctor's
    key-expiry note stays a note: no C.2 code, and an expired key that is still pinned stays a trust rejection
    (captain's decision, DESIGN B.15) [BS-005].

- **1.6 (2026-12-09, fix of the first live run: connection pacing, throttled retries, root first).** Branch
  `fix/connection-pacing`. The first live `mu2edaq-dotfiles-report --hosts mu2e-mgr-01` (21 accounts, login mode,
  through mu2egateway01 with a ControlMaster) opened a probe and three account sessions within seconds; mgr-01's
  per-source new-connection rate limit then refused every connection from the shared gateway for 50-60 s, and 16
  accounts were reported `E_UNREACHABLE` ("refused"), exit 3. DESIGN C.2 changed with it (one code).
  - §14.2: executor `Pacing`, `Pacer`, `THROTTLED`, `run_tasks(..., pacer, on_hold, on_throttle)`,
    `TaskResult.throttles/.throttled/.raw_reach`, `Task.domains`; `classify.REACH` is unchanged (`classify` never
    returns `throttled`).
  - §14.4: pacing of new connections per target host (`connect_rate_per_host` 3 per `connect_rate_window_s` 60 s,
    across rounds and retries, independent of the caps); throttle classification (refused or jump_down after an
    accepted connection, or next to a session that proves acceptance) with `throttle_backoff_s` 65 and
    `throttle_retries` 2, then reach `throttled` (`blocked` `E_UNREACHABLE`), never a root fallback; the same in
    `commands.sh` (`rate/<host>`, `out/<i>.throttled`); journal `session.throttled/.throttles`, `end.throttled`,
    `summary.throttled_sessions`; root-mode sessions of one step and host share one session for all accounts.
  - §14.5: throttled attempts and reach `throttled` in raw records and `fleet-report-v1.json`, the info code
    `I_THROTTLED` (49 codes; `status-v1.json` lists it as a fleet-only code), the run warning, root path 103/104
    falls back to the next mode; §9.4 lists `I_THROTTLED` with the fleet-only codes.
  - Settings `connect_rate_per_host`, `connect_rate_window_s`, `throttle_backoff_s`, `throttle_retries`
    (`FLEET_DEFAULTS`, YAML `limits.*`, `MU2EDAQ_DOTFILES_*`, options on both tools; no login knob collides).
  - User decision (17.1, 2026-12-09): `access_order` `[root, login]` for `mgr` and `mc1-worker`.
  - Test harness (§15): the fake fleet's per-host `rate_limit: {count, window, style: channel|mux}`; fleet test
    fixtures turn pacing off (`MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST=0`) unless a test asks for it.
- **1.6 (lock) (2026-12-09, the lock races of CI run 48350991281: `test_lock_concurrent_break_of_one_stale_lock[dash]`
  on alma10 at 419df89, a contender `(1, 'FAIL 3', '')` after 60 s).** Branch `fix/lock-race`. §6, §9.5; the on-disk
  format is unchanged.
  - **Pile-on livelock (the CI failure).** 1.4 let every waiter claim a lock directory without an owner file at
    once. The directory of the process that has just won the `mkdir` is ownerless for the time its claim takes
    (`date`, three command substitutions, `mv`: a few forks), so every waiter that looks then claims it too. When
    two claim renames land before either claimant has listed the directory (the listing is a builtin, the
    withdrawal an `rm` fork), every claimant sees two owner files and withdraws, and the lock stays free.
    Contenders that retry in step (the same code, the same `sleep 1`) meet again in the next round, and in a quiet
    container they stay in step until their wait runs out. Now nobody but its creator claims an ownerless directory
    until it has been ownerless for `DF_LOCK_GRACE` seconds.
  - A waiter broke at most one stale lock per call: a lock whose holder died after that first break blocked it for
    its whole wait. It now breaks each stale lock it finds.
  - A breaker moved owner files by name: a live owner's fresh file with the stale file's name (re-acquired, or a
    reused pid) was deleted and two processes held the lock. The moved file is judged again and put back if it is
    not stale; our own name is rewritten rather than adopted.
  - `df_lock_state` reports an ownerless directory older than the grace as `stale unknown` (the TAIL then says
    "previous install interrupted", deploy blocks it as `E_LOCK_STALE`), not `held` for 30 minutes.
  - The host name is resolved once per process (a laptop that changes networks between acquire and release left a
    lock under its old name that nobody could break for 30 minutes).
  - Not part of the contract text: the test hook `_df_lock_hook STEP` (a no-op that the tests redefine), the stress
    harness `tests/fixtures/A0/lock_stress.py`, the regression tests `tests/shell/test_R_lock_race.py`.

- **1.6 (report) (2026-12-09, defects of the read-only baseline report S-09).** Branch `fix/report-s09b`.
  - §8, §9.4: **`status` describes a home that does not exist** instead of dying with exit 4 and no output (live:
    mu2ecrv and mu2ecr01..06 on mu2e-mc1-worker-05, whose `/home` is nfs4 from mu2e-mc1-worker-17:/nfshome, were
    reported `E_TOOL_BROKEN`). The document has `home_stat.exists` false (other `home_stat` fields null), nothing
    found, no issues, `exit_code` 4 (the §8 "home is unusable" code); text mode prints one line, also exit 4.
    Read-only and silent on stderr. Every other command still refuses a missing home with 4 and creates nothing.
  - §14.5: the report gives a target whose status says `home_stat.exists` false only `E_HOME_MISSING` (expected on
    the class) or `I_NO_HOME`, plus host facts, as deploy's plan skips it; the empty document is not mined for
    other codes.
  - §14.5: the Vault probe records why it failed: `vault.reason` and `vault.curl_rc`, in the host record
    (`fleet-report-v1.json` `hosts[].vault.reason`, `.curl_rc`, optional) and in `W_VAULT_UNREACHABLE`'s detail and
    hint (live: health ok on mu2e-mgr-01, unreachable from mu2e-trk-01, mu2egateway01, mu2e-mc1-worker-05 and
    mu2e-mc1-cr-01, with nothing to tell a firewall from DNS or TLS trust).
  - Test harness (§15): the fake curl prints `-w`/`--write-out` (`%{http_code}`: `000` on failure, else 200,
    `SHIM_CURL_HTTP_CODE` or the URL map's 4th column).
  - Not part of the contract text: DESIGN A.2/C.4/C.7 and OPERATIONS 1.3/1.5/1.6 record that MC-1 homes are
    NFS-shared and that mu2egateway01 and mu2e-trk-01 are in the mgr-01 NFS domain.
  - §9.4: **a home the account cannot enter** (MC-1 provisioning bug, `root:root 0750`) is described as well:
    `home_stat` from `stat`/`findmnt` of the directory, the new optional `home_stat.enterable` (`false`; `true` for
    a usable home, `null` for a missing one; `status-v1.json`), only `E_HOME_NOT_OWNED`/`E_HOME_NOT_WRITABLE`, exit
    4; the report gives only those codes. Modes are printed with 4 digits (`0000`).
  - §13, §17.1 (captain decision 2026-12-09): **the ssh class follows the home domain**; a host-class rule may
    carry its own `ssh_class` (`mu2egateway*`: class `gateway`, ssh class `mc2`; `mu2edaq-gateway*` keeps
    `gateway`); `df_host_class` with a class prefers that class's row matching the host; the install smoke test
    checks the expectation rows of the ssh class only.
  - §14.4, §14.5: deploy refuses a home domain whose member hosts map to more than one ssh class (deploy-local
    `E_DOMAIN_MIXED_SSH_CLASS`, no session) and the report flags it with the new warn code
    `W_DOMAIN_MIXED_SSH_CLASS` (fleet-only; 50 codes, DESIGN C.2 and both schemas).

- **1.7 (2026-12-09, sandbox measurement and persistent pacing, after the first live G2 sandbox runs).** Branch
  `fix/sandbox-measure`. Evidence: `mu2edaq-dotfiles-deploy sandbox --version v0.9.0 --yes`, one run per target,
  back to back (22:41:23-22:42:49 UTC): seven targets passed with `real_home_unchanged`; each smoke command was
  timed once (`bash -l -i` 267-623 ms, `sh -l` 53-175 ms, `bash -c true` 3-8 ms) with no baseline, so G2's "added"
  time was unknown, and `bash -l -i` wrote 254-266 bytes to stderr that were counted, not kept. S-07 (mu2edaq@
  g2gateway01, direct) ended with ssh exit 255 after 32.95 s and an empty stderr at 22:42:05, 16 s after S-03r's
  last session through g2gateway01 as `-J mu2edaq@g2gateway01`. DESIGN C.1/C.5 and OPERATIONS 1.4/1.11/1.12
  changed with it.
  - **Why the stderr was empty** (not part of the contract text, the reason for §14.3): `ssh -G` of the live run's
    configuration gives the direct `mu2edaq@g2gateway01.fnal.gov` and the hop `-l mu2edaq g2gateway01.fnal.gov`
    the same `ControlPath` (`%C` hashes local host, host, port and user), `ControlMaster auto` and
    `ControlPersist 120`, and the master of the S-03/S-03r hops was within its 120 s. So the probe was a
    ControlMaster client. Its stderr did not even hold the post-quantum key-exchange warning that every new
    connection to g2gateway01 prints (S-03's probe: 2 x 219 bytes), so it never made a connection of its own. A
    client logs nothing at INFO when its master dies (`debug2` "Control master terminated unexpectedly"), and a
    `ControlPersist` master detaches with stderr on `/dev/null`; reproduced with a local sshd (the server drops the
    master's connection: the client exits 255 with 0 bytes; with `-o ControlPath=none` it prints `Connection to
    ... closed by remote host.`). Ruled out: two addresses (g2gateway01 has one A record; a timed-out connect prints
    `ssh: connect to host ...: Operation timed out` after one `ConnectTimeout`), `LogLevel` (INFO prints connect
    errors), the probe's stderr capture (the executor pipes every session's stderr). What made g2gateway01 drop or
    stall the master's session is not known from this side.
  - §14.2: executor `Pacer(..., state, wall, jump_live, owner)` with `counted`, `ready_for`, `claim`,
    `accepted_within`, `evidence`; `Task.jump_user`, `TaskResult.throttle_on`, `ThrottledAttempt.host`,
    `throttle_candidate`; module `pacing_state` (`PacingState`, `open_state`, `state_path`); `sshcmd.MasterProbe`,
    `sshcmd.DIRECT_OPTIONS`; `Redactor(long_tokens=)`.
  - §14.3: every direct session carries `-o ControlPath=none`.
  - §14.4: the pacing state (window across runs and tools, claims under `flock`), jump hosts counted unless a live
    master carries the hop, connect timeouts judged as throttles on the failing host (target or jump), each
    attempt by its own start; `commands.sh` `rate/<host>.seed`/`.seen`, the jump gate (`ssh -O check`), `ingest`
    merges `rate/` into the state; journal `throttles[].host`; discovery details carry ssh's last message.
  - §14.4: sandbox `sandbox/2` (empty-home baseline, `samples=N`, heads, `available`), the operator-side metrics
    (`median_ms`, `p95_ms` nearest rank, `baseline_*`, `added_ms_p95 = p95_ms - baseline_median_ms`), the G2 budget
    over `bash -l -i` and `tcsh -l` (deploy-local warning `W_LOGIN_BUDGET`, never a failure), non-interactive
    output on stdout or stderr is a failure (exit 7), redacted heads (512 bytes, `long_tokens=24`), the step's
    `sandbox{samples budget smoke[...]}` and `show-run`'s table, heads and `sandbox[]`.
  - Settings `pacing_state` (both tools), `sandbox_samples` 5 and `sandbox_login_budget_ms` 250 (`FLEET_DEFAULTS`,
    YAML `limits.pacing_state`, `sandbox.samples`, `sandbox.login_budget_ms`, `MU2EDAQ_DOTFILES_*`, options; no
    login knob collides).
  - §14.5: the report shares the pacing state and the 1.7 connection rules.
  - Test harness (§15): the fake fleet's `rate_limit` `style: drop`. Fleet test fixtures keep the state in their
    private `HOME`; a settings namespace without `pacing_state` (a run recorded before 1.7, unit tests) has none.

- **1.7 (verify timeout) (2026-12-10).** `timeouts.verify` (`verify_timeout`) defaults to 180 s (was 60). With
  `connect_timeout` 15 the remote per-account limit of a verify or status session, `kind_timeout - (10 + 2 x connect
  + 30)`, was the 10 s floor: `status --json`, `verify --json` (two sha256 passes over the release, man pages
  included since 1.5) and the shell checks of one account sometimes took longer on GitHub's container runners, and
  the frame ended 124 with empty status output (`E_TOOL_BROKEN`; CI runs 48422518096, 48452752790, 48465387626,
  `test_plan_install_verify_and_report_with_the_real_tree`). Now 110 s. The report's per-account limit follows the
  same setting.
- **1.7 (krb) (2026-12-10).** §10: a `delegated` cache is `FILE:/tmp/krb5cc_<uid>_` followed by 6 to 16 characters
  from `[A-Za-z0-9]` (was exactly 6). sshd's real per-login cache on EL9/EL10 is `FILE:/tmp/krb5cc_<uid>_XXXX` plus
  six random characters (OpenSSH's 10-X template, of which glibc's `mkstemp` fills the last 6); the survey of
  2026-12-08 read it as `_XXXXXX`. Found on canary C-03 (mu2e-mc1-cr-04): `person none` after `ssh -K`, and the
  person's TGT was neither captured nor destroyed. Release 0.9.2.
- **1.7 (krb collections) (2026-12-10).** §5, §10: person capture from a shared KEYRING/KCM collection cache, the new
  knobs `KRB_COLLECTION_PERSON` (`ssh-login` \| `off`) and `KRB_COLLECTION_WINDOW` (`0`, no age check: the live
  `klist -f` on worker-17 showed `12/10/26 07:31:50 ... krbtgt/FNAL.GOV@FNAL.GOV` / `\tFlags: FfAT`, a start time
  21 min before the login, so a 120 s window would refuse real logins), release 0.9.3. Live facts
  (`ssh -K` as mu2eshift, non-interactive `klist`, 2026-12-10): mu2e-mc1-worker-01..16 are AlmaLinux 9.9 with
  openssh-server-9.9p1-17.el9_9 and no `default_ccache_name`; `KRB5CCNAME=FILE:/tmp/krb5cc_51937_XXXXhyXh9I` and the
  person is captured (since 0.9.2). mu2e-mc1-worker-17 and -18 are AlmaLinux 10.3 with openssh-server-9.9p1-34.el10_3
  and `default_ccache_name = KEYRING:persistent:%{uid}` in `krb5.conf`: after the login `KRB5CCNAME` is unset and
  `klist` shows `Ticket cache: KEYRING:persistent:51937:51937`, `Default principal: <person>@FNAL.GOV`. With 0.9.2 the
  banner said `person none`: `df_cc_class("")` is `shared`, the default `KRB_PURGE_SHARED=always` purges it without
  reading the principal. mu2e-mc1-cr-04 is AlmaLinux 10.3 without `default_ccache_name` (a per-login FILE cache, like
  EL9). The user decided to make the runtime work in a mixed host environment rather than change the hosts. The
  non-interactive path is untouched; `mu2edaq-session` is the only consumer (the sh and csh drivers already pass
  `--login` in login shells).

## 17. Open decisions

Items the hand-offs left for the captain or the user, or on which two hand-offs disagree. Each has the behaviour
that is implemented today, a recommended default and the reason. Until decided, the implemented behaviour stands
and the sections that depend on it point here.

- **OD-1. The pinned list of an existing install, and the `--source` fallback** [A4 §3.1, R4; A4 §2.2; §11].
  Implemented: `install` pins `state/trust-pinned/signers.fpr` **plus** every `--trust-fingerprint` (1.2 named
  `trust-pinned` alone). For a first install without either, it falls back to `DIR/config/release-signers.fpr` of
  `--source DIR`; with `--version`, DIR is the candidate clone, so the candidate chooses its own trust, which §11
  forbids. Deploy always passes `--trust-fingerprint` (C §2.7) and never reaches the fallback; a person running
  `install --source <clone> --version V` on a fresh account does.
  **Recommended:** confirm the union; remove the fallback for `--version` installs, so a first install needs
  `--trust-fingerprint` (exit 6 "no pinned release signers" otherwise, as today without `--source`).
  **Why:** the union is what DESIGN B.15's recovery from an expired or rotated key needs (an out-of-band
  `--trust-fingerprint`), whoever can pass the flag already runs code as the account, and re-pinning stays tied to a
  verified install whose signer is in the list. No legitimate flow uses the fallback: deploy hands the checkout's
  list over as `--trust-fingerprint`.
- **OD-2. Which `mu2edaq-dotfiles` runs a deploy install** [A4 R7 to C; DESIGN C.1 step 4b; §14.3].
  Implemented: `share/remote/install.sh` runs the candidate clone's `runtime/bin/mu2edaq-dotfiles`, so the verifier
  that checks the candidate comes from the candidate's work tree. `install.sh` checks HEAD = release commit, but
  `git checkout --detach` without `-f` keeps local modifications of files that are equal in both commits, so the
  code that runs is not necessarily the commit's (the release itself is clean: `git archive` of the verified
  commit). Updates from the login prompt already run the installed release's code.
  **Recommended:** where a release is installed, deploy runs `~/.mu2edaq/current/bin/mu2edaq-dotfiles install
  --source ~/.mu2edaq/bootstrap --version V …` (A4's proposal; §8: with `--version`, `--source` names the clone in
  which the tag is verified); for a first install it keeps the clone's tool and `install.sh` refuses a clone whose
  work tree is not clean after the checkout.
  **Why:** an already verified release, integrity-checked at every login, then verifies the next one, as on the
  prompt path; the change is confined to C's account script. It is defence in depth, not a privilege boundary:
  whatever can write the home can also edit its stubs. The cost is the one the prompt path already has: the
  installed, older installer installs the newer release, so a release that needs a newer installer must say so in
  its release notes and be installed with the clone's tool.
- **OD-3. Two integrity scanners with different rules** [A4 §2.2, R6 vs A5 §1.3; §9.1].
  Implemented: the TAIL and `mu2e-whoami` use `mu2edaq-integrity` (A5); `status`, `verify`, `repair` and the
  install no-op check use `df_integrity_scan` (A4). (1) Only A4 compares `INSTALLED.json` `manifest_sha256`, so only
  A4 catches an edited but well-formed MANIFEST. (2) Only A5 reports a symlink in a scanned release directory as
  `unexpected`; A4 lists regular files only, yet the drivers' `[ -f ]` test follows symlinks and sources them.
  (3) A5 never opens a non-regular file; A4 runs `xargs sha256sum` over every listed path, which blocks on a FIFO, and
  nothing bounds it in `status`/`verify`. (4) Only A5 rejects absolute, `.` and `..` MANIFEST paths.
  **Recommended:** one rule set, the stricter side of each point, implemented once (A4's commands call
  `mu2edaq-integrity --json` under `df_timeout`, or A4 ports points 2–4 and A5 adds point 1), with one shared test
  corpus.
  **Why:** the login notice and `mu2edaq-dotfiles verify` must agree, and each scanner misses a case the other
  catches.
- **OD-4. Exit status of an install whose verification failed for an environment reason** [A4 §2.2 vs A5 §2; §11].
  Implemented: every `reject <reason>` (and any other verifier outcome) is exit 6, also `timeout`, `no-tag`,
  `no-commit`, `gnupg-init`; deploy turns exit 6 into `E_TRUST`. A5 asked consumers to split on
  `df_trust_reason_is_env`.
  **Recommended:** environment reasons exit 4 (5 for a failed network fetch, as today); only trust reasons exit 6.
  **Why:** exit 6 is a security finding; a slow NFS home or the GnuPG lock of OD-6 would otherwise page as a trust
  failure. The update check already makes this split (`error:` vs `rejected:`).
- **OD-5. A dev install counts as v0.0.0 in the update check** [A5 R7; A4 §2.4, D §3].
  Implemented (A5's default): every signed release is offered to a `dev-*` install (notice or prompt); `status`
  (`update.available`) and the report (`W_UPDATE_AVAILABLE`) never flag one for a dev install, they show the `dev-*`
  version. Alternative: no update check for dev installs.
  **Recommended:** keep the default.
  **Why:** dev installs are refused into a real HOME without `--yes`, so they live in sandboxes and on developer
  accounts, where the newest signed release is the way back to a verified state; accepting re-verifies everything and
  needs a human "y", and `UPDATE_MODE=notify|off` in `dotfiles.env` silences it.
- **OD-6. GnuPG's own dotlocks on NFS homes** [A5 R8; §11].
  Implemented (A5's default): on. A gpg killed by a timeout on host A leaves `pubring.kbx.lock` naming A; gpg on host
  B cannot judge it and waits, so checks from B end as `error:timeout` (retried every 4 h; no prompt, no security
  notice) until a check runs on A, where gpg removes the stale lock. `lock-never` removes the wait but needs every gpg
  user of the home, manual `mu2edaq-verify-tag` runs included, serialised by `install.lock`.
  **Recommended:** keep the dotlocks on, together with OD-4.
  **Why:** the failure is bounded, visible (`W_UPDATE_CHECK_FAILING`) and heals itself, whereas `lock-never` relies on
  a serialisation that manual runs cannot be held to, and a damaged keyring is worse than a late check.
- **OD-7. `commit: null` in INSTALLED.json** [A4 §3.11, §3.14, R11 vs D `share/schema/installed-v1.json`; §9.2].
  Implemented: A4 writes `null` for the `commit` of a dev install from a plain tree; D's schema requires a hex string,
  so that document does not validate (A4 pins this in `test_installed_json_of_a_plain_tree_has_a_null_commit`).
  **Recommended:** D's schema allows `null` when `version` is `dev-*`.
  **Why:** there is no commit to record, `null` is §9.2's convention for an empty value, and a made-up value would
  look like a real object id; only dev installs are concerned.
- **OD-8. Automation that commits as a group account** [A6-C6; DESIGN D5, B.15].
  Implemented: the managed `.gitconfig` sets `user.useConfigOnly=true` without an identity, so `git commit` fails
  unless the four `GIT_*` variables are set or `~/.gitconfig.local` has a `[user]` section; the `c` alias refuses
  without the variables in any case. The "exception in `account.d`" that DESIGN B.15 proposed until 1.3 cannot reach
  automation: `account.d` runs in the INTERACTIVE phase, and cron jobs, `ssh host cmd` and otsdaq scripts never get
  there. Options: (a) a
  `[user]` in that account's `~/.gitconfig.local` (every git process sees it; a person's `GIT_*` still win; a shell
  without a captured person then commits silently as the group); (b) the automation sets `GIT_AUTHOR_*` and
  `GIT_COMMITTER_*` itself.
  **Recommended:** (b) for automation we control, (a) only for an account whose sole committer is automation; decide
  per account from the baseline report (gate G1, S-09).
  **Why:** (b) keeps `useConfigOnly`'s protection against a silent group identity for every person who logs in.
- **OD-9. Home-domain keys and class ranks differ between deploy and report** [C §2.9 and its D-6 section, D §3].
  Implemented: deploy keys on `marker:<uuid>` (a valid `home-id`) unified with `fs:<owner>:<inode>:<basename of the
  home>`, never merges two valid markers, and ranks primaries in the §13 class order; the report keys on `(home
  server, inode, full home path)`, uses the marker only without an inode, and ranks `mgr mc2 mc1-gateway gateway
  mc1-worker mc1-console teststand`. They agree on MC-2 and MC-1 as they are. DESIGN C.1 described the full-path key
  until 1.3; it now describes deploy's implementation.
  **Recommended:** one implementation for both tools, deploy's `domains.build_domains`, with the §13 order. D-6 (a)
  and (b) (deploy's pre-state through `collect.sh`; `report-raw/1` records in run directories) can
  come with it.
  **Why:** deploy acts on its domains and its mistakes are cheap (a wrong merge is caught by member verification and
  split; a wrong split costs a no-op install); the basename survives an export mounted elsewhere; the report should
  show the domains deploy will use.
- **OD-10. Tool-specific keys in the shared `config/fleet.yaml`** [D-5, C-6].
  Implemented: `load_settings` warns about unknown keys, so `report.checks`/`report.fail_on` in the shared file would
  warn in deploy; neither tool writes the file, so nothing warns today. Options: (a) both `report_*` options in B's
  `FLEET_DEFAULTS`; (b) `load_settings(…, foreign=("report",))`.
  **Recommended:** (a).
  **Why:** two keys; one table keeps the rule "never reuse a knob name" (§5) testable in one place, and `--show-config`
  of either tool shows every key of the shared file.
- **OD-11. Local status and the report derive three codes differently** [A4 §2.4, R12 vs D §3; §9.4].
  Implemented: `status` raises `W_K5LOGIN_MISSING` and `W_KEYTAB_MISSING` only for accounts of
  `generated/accounts.tsv`, `W_SSH_SELECTOR` only when `packages.tsv` releases mu2edaq-cluster-tools, and keeps
  `~/.tcshrc` out of `W_DRIFT` (it is `W_TCSHRC_SHADOW`); the report raises them without those conditions (and
  `W_DRIFT` for `.tcshrc` as well).
  **Recommended:** the report adopts A4's three conditions.
  **Why:** the fleet result does not change (the report collects only accounts of `config/accounts.yaml`, and
  packages.tsv releases cluster-tools), one code is not reported twice, and §9.4's "the local command and the report
  agree" becomes true.
- **OD-12. Expected but absent accounts** [DESIGN C.1 step 3 vs C §2.2 vs D §3].
  Implemented: DESIGN C.1 asked, until 1.3, for "a warning when `expected_on` covers that host's class"; it now
  describes what the tools do. Deploy marks such a target `skipped` (run exit 1); the report keeps `I_ACCOUNT_ABSENT` at info (C.2 fixes its severity) with the detail
  "config/accounts.yaml expects it on <class> hosts". A missing home is `E_HOME_MISSING` where expected, else
  `I_NO_HOME`.
  **Recommended:** keep both tools as they are (as DESIGN C.1 now says); add no new code.
  **Why:** D10 acts on accounts only where they exist, so absences are normal (mu2epro on mgr-01) and a warning per
  wave would be noise; the absence stays visible in both outputs.
- **OD-13. A Ctrl-C in the payload's first moments** [A2 R12; B].
  Observed once under load: `test_B_payload.py::test_signal_removes_the_work_directory[posix-2-130]` timed out because
  `bash --posix -s` did not exit within 20 s of a SIGINT sent a fixed 0.3 s after `run.sh` appeared; the payload ran
  its `sleep 30`. It passed 3 of 3 runs in isolation. A2 asks whether a SIGINT before the payload's handling is in
  place may be lost.
  **Recommended:** no; make the test wait for a readiness marker instead of the fixed delay, reproduce, and fix the
  start-up order in B if the loss is real.
  **Why:** remote runs never receive the operator's SIGINT (no tty; the local ssh is killed and `account_timeout`
  bounds the remote side), so only `--local` runs and the test are exposed, but an interrupt that is silently lost must
  not be designed in.
- **OD-14. How the sh driver tells a login shell** [A1 §1.2 and A1-A3 vs A3 §1.2].
  A3's documentation tells callers to pass `--login` for sh when `$0` starts with `-`; A1's driver uses `.profile`'s
  `_mu2edaq_login=1`, because `$0` misses `sh -l`.
  **Recommended:** A1's rule, as §4 and §7 state; A3 updates its header comment and §1.2.
  **Why:** the caller decides, and A1's rule is the one tested for `sh -l`.
- **OD-15. Rollout tracker** [T-5.1, T-5.4, T-5.5].
  (a) The scopes of streams G2, I, J and M come from DESIGN C.3 and still carry a `note`; (b) the `mc1-console` and
  `teststand` rows of the compatibility matrix are provisional until the G1 baseline lists the accounts present;
  (c) the tracker artifact of P1 step 4 was not published (T may only write files). Also, `tracker.yaml` marks gate
  **G1** `done` while P4 and S-09 are pending, which looks like a confusion with stream G1 (shifter-tools 1.2.0).
  **Recommended:** (a) confirm the C.3 scopes and drop the notes; (b) re-derive both rows from S-09; (c) publish
  `docs/rollout/ROLLOUT-TRACKER.html` (self-contained) as a private artifact; set gate G1 back to `pending`.
  **Why:** (a) the scopes are DESIGN C.3's rows; (b) only the baseline knows which accounts exist; (c) the plan calls
  for it; G1 is where OD-8 and the root-owned homes are decided.
- **OD-16. D22 and D23** [DESIGN A.1; A3 §4; tracker U5].
  Defaults taken while the user was away: `KRB_PURGE_SHARED=always`, `KRB_GROUP_KINIT=login`, `IDENTITY_BIND=tty`. A3
  notes that `always` purges the shared cache at every interactive start whose `KRB5CCNAME` is shared, VNC xterms
  included, which is the legacy behaviour.
  **Recommended:** keep the defaults through the canaries and re-confirm them at the G3 pause, with the VNC-xterm
  purge put to the user explicitly.
  **Why:** they reproduce the legacy behaviour, and each can be reversed per account through `dotfiles.env` without a
  release.

### 17.1 Captain decisions (2026-12-09)

Each open decision above is settled as follows. "Default" means the recommended default given there.
The owner of the remaining work is shown in brackets.

| OD | Decision | Remaining work |
|---|---|---|
| OD-1 | Default: the pinned list is trust-pinned ∪ `--trust-fingerprint`; the fallback to the candidate clone's `config/release-signers.fpr` is removed for `--version` installs | [X / 3b fix] |
| OD-2 | Default: a deploy install runs the INSTALLED release's `current/bin/mu2edaq-dotfiles install --source ~/.mu2edaq/bootstrap --version V` when a release exists. A first install uses the clone's tool and refuses a dirty work tree | [X, required] |
| OD-3 | Default: one integrity rule set, taking the stricter side, implemented once and used by both `status` and `mu2edaq-integrity` | done in 1.4 (R-FIX) |
| OD-4 | Default: verifier failures for environment reasons exit 4 (5 for the network); only trust failures exit 6 | done in 1.4 (R-FIX) |
| OD-5 | Default: a dev install counts as v0.0.0 | none |
| OD-6 | Default: GnuPG dotlocks stay on | none |
| OD-7 | Default: `installed-v1.json` allows `commit: null` for `dev-*` releases | [X] |
| OD-8 | **User decision (2026-12-09):** automation that commits as a group account sets `GIT_AUTHOR_*`/`GIT_COMMITTER_*` itself; an automation-only account may put a `[user]` block in `~/.gitconfig.local`. Before install, the G1 baseline lists crontabs that run git so they can be checked | [captain, G1] |
| OD-9 | Default: one home-domain implementation, deploy's `build_domains`, using the section 13 class order | done in 1.4 for the report (R-FIX); D-6 (a)/(b) open |
| OD-10 | Default: `report_checks` and `report_fail_on` join `FLEET_DEFAULTS` | [X] |
| OD-11 | Default: the report adopts A4's issue conditions | [X] |
| OD-12 | Default: unchanged | none |
| OD-13 | Default: readiness marker, reproduce, and fix B if the loss is real | [X] |
| OD-14 | Default: A1's rule (the `.profile` flag); A3's documentation follows | done in 1.4 (A3 hand-off and helper; F for the user docs) |
| OD-15 | Done: gate G1 is reset to pending and stream G1 is done; the G2/I/J/M scopes are confirmed as DESIGN C.3; the tracker artifact is published | none |
| OD-16 | **Confirmed by the user at the G3 canary pause (2026-12-10):** D22 and D23 as shipped (the shared-cache purge in VNC xterms included) | none |

**User decision (2026-12-09): root mode for reports and installs on mgr and mc1-worker.** `config/fleet.yaml`
`access_order` is `[root, login]` for the `mgr` and `mc1-worker` classes (the other classes keep `[login]`). Root
first keeps a multi-account host to one ssh connection per step: one root session runs every selected account
through `runuser` (each account's files are written by that account; no rc file is read), for the report and for
deploy's discovery, pre-state, install and verify. This matters because mu2e-mgr-01 throttles new ssh connections
from the shared gateway (contract 1.6): one login per account (21 on mgr-01) costs minutes of pacing and spends a
budget every user of the gateway shares. Login stays the fallback, tried only when root is denied (`auth_denied`,
or the reserved 103/104 on the root path), so a host that refuses root to an operator still works through the
accounts' own `~/.k5login`; the fallback rule itself is unchanged (never after a timeout, a refusal, a dead jump or
a throttled session). Supersedes the captain's earlier "do not change the default access order". [done in 1.6]

**User decision (2026-12-10): root after a denied login on mc2 and gateway.** `access_order` is `[login, root]` for
the `mc2` and `gateway` classes. Canary C-01 could not verify the members mu2e-trk-01 and mu2egateway01 of
mu2eextmon's mgr-01 NFS home: those classes were login-only and mu2eextmon's `~/.k5login` does not authorize the
operator (`E_AUTH_DENIED`). Login stays first; root is tried only after `auth_denied`, under the same fallback rule.
Where root is not accepted either, the member stays blocked as before. [done in 1.7]

**Captain decision (2026-12-09): the ssh class follows the home domain; `mu2egateway*` -> `mc2`.** The 2026-12-09
baseline report showed mu2egateway01 mounting mu2e-mgr-01's `/home` (same inode for `~mu2edaq`), so mgr-01's
domain install writes one `~/.ssh` for both and the gateway's own routes could never apply there. `mu2egateway*`
hosts get the mc2 fragments and the mc2 ssh expectations (direct inside MC-2, MC-1 via g2gateway01, IERC test
stands via mu2edaq-gateway); this is right for mu2egateway02/03 too even if they turn out not to share the home,
because the routes from any MC-2 gateway are the mc2 routes. `mu2edaq-gateway*` keeps the gateway fragments (no
`50-ierc-teststands-via-gateway`: no self-jump). The host class stays `gateway` (accounts' `expected_on`, access
order, domain rank unchanged); a per-rule `ssh_class` in `config/host-classes.yaml` carries the mapping (§13).
Guard: deploy refuses, and the report flags, a home domain whose member hosts map to different ssh classes.
[done in 1.6 (report)]
