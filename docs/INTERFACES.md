# mu2edaq-bootstrap — interface contract (binding)

This file defines the boundaries between the components and the parallel work streams that build them.
When `docs/DESIGN.md` and this file disagree, **this file wins**. Change it only through the merge captain,
and update every consumer named in the affected section in the same change.

Contract version: **1.2** (the 0.9.x/1.x series; 1.1 and 1.2 fold in the Phase-1 and Phase-2 hand-offs, see §16). "Stub API 1" (§3) stays frozen for the whole 1.x major series.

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
| `src/mu2edaq_bootstrap/{__init__,settings,inventory,accounts,selectors,versions,sshcmd,classify,payload,executor,access}.py`, `bin/*` | B |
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
| `H/.ssh/config` | 0600 | yes | rendered from `home/ssh_config.in`; `H/.ssh` must be 0700 |
| `H/.gitconfig.local`, `H/.ssh/config.local` | user | no | created empty, mode 0644 / 0600, only if absent |
| `H/.mu2edaq/` | 0750 | dir | the same directory shifter-tools already uses; existing content is preserved |
| `H/.mu2edaq/bootstrap/` | — | no | git clone, detached at the installed tag; **never read at login** |
| `H/.mu2edaq/current` | symlink | — | points to `releases/<release-id>`; atomic swap with `ln -s` + `mv -T` (GNU) |
| `H/.mu2edaq/releases/<release-id>/` | 0755 | yes | immutable once activated; see the next table |
| `H/.mu2edaq/state/` | 0750 | no | `install.lock/`, `check.lock/`, `latest`, `update-snooze`, `history.log`, `trust-pinned/`, `home-id` |
| `H/.mu2edaq/gnupg/` | 0700 | no | private GNUPGHOME; only install and update-check use it |
| `H/.mu2edaq/backups/<UTC>/` | 0700 | no | files that installs displaced, with their relative paths preserved |
| `H/.mu2edaq/local/` | 0750 | no | user drop-ins: `env.sh env.csh interactive.sh interactive.csh logout.sh logout.csh functions.d/` |
| `H/.mu2edaq/dotfiles.env` | 0640 | no | `MU2EDAQ_DOTFILES_*` overrides (§9.6) |
| `H/.mu2edaq/secrets.env` | 0600 | no | dotenv secrets (§9.7); never in MANIFEST or backups listings |
| `H/.mu2edaq/disable`, `H/.mu2edaq/disable.<shorthost>` | — | no | kill switches (§3) |
| `H/.mu2edaq/packages/<name>/` | — | no | supporting-package checkouts (§12) |
| `H/.mu2edaq/manifests/<name>.manifest` | — | no | written by each supporting package's own installer |
| `H/.mu2edaq/env` | — | no | **owned by mu2edaq-shifter-tools** (MU2EDAQ_ROOT, …); mu2edaq-bootstrap never writes it |

**Release id:** `<tag>-<UTCcompact>`, for example `v0.9.0-20261208T150405Z`. For a development install from a
working tree it is `dev-<sha7>-<UTCcompact>`.

**Contents of a release directory:**
`init/ lib/ sh.d/ csh.d/ functions.d/ host.d/ account.d/ libexec/ bin/ generated/ ssh/ home/`, plus `MANIFEST`,
`INSTALLED.sh`, `INSTALLED.csh`, `INSTALLED.json` and `trust/{signers.fpr,release-signers.asc}`.
- The `*.in` files in `init/` are rendered: `@RT@` becomes the absolute release directory and `@HOME@` the absolute home.
- `home/` holds the exact rendered stubs and gitconfig for this release; repair and rollback restore from it.
- `ssh/config` is the concatenation of the fragments selected for this host's ssh class (§13).

**Retention:** keep `current`, the two previous releases, and any release younger than 7 days. Never delete the
release that `current` points to.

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
| `.bash_logout` | `bash_logout.sh` | honours the kill switches (any switch: nothing runs); `bash_logout.sh` only sources `H/.mu2edaq/local/logout.sh`; **never kdestroy** |
| `.logout` | `logout.csh` | only if `$?_mu2edaq_csh_ok` and no kill switch is set at logout time; `logout.csh` only sources `H/.mu2edaq/local/logout.csh`; **never kdestroy** |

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
(an interactive login sh reads `$ENV` after `.profile`). Only `bash.sh.in` and `sh.sh.in` are templates (`@RT@`,
inside single quotes); `shrc.sh` and `bash_logout.sh` are copied as they are. The driver has its own re-entry
guard (`_mu2edaq_drv`), so a local file that sources a login file or the driver again changes nothing.

Driver sequence (sh/bash): `_mu2edaq_rt='@RT@'`; `lib/core.sh`; `df_cfg_load env`; guards on; `sh.d/[01][0-9]-*.sh`,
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

**csh** uses `csh.d/NN-name.csh` with the same names (A2 §2.2). `init/csh.csh`: in interactive shells first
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
| `12-manpath` | ENV | If MANPATH is unset or empty, set it to `MANPATH_PREPEND` + `:` (the trailing colon keeps the man-db defaults). Otherwise prepend the missing directories and keep the rest verbatim. Default prepend is `$HOME/.local/share/man:$HOME/man`. Exported |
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
  options come back at the end.
- The working directory and `OLDPWD` are restored.
- One file failing never stops the next; a syntax error ends only that file (`command .`).
- Interactive shells trap SIGINT (`trap ': mu2edaq-dotfiles login' INT`) from the first fragment to after the
  TAIL, so Ctrl-C stops one command and the login still completes; the previous trap is restored (bash), dash
  gets the default back.
- `<label>` is the file name (`15-x.sh`, `30-identity.bash`) or `local/<name>`.

**csh has no containment** (A2 §2.4, R1). An error in any sourced file (undefined variable, unmatched quote,
`source` of a missing file, a bad `eval`, …) unwinds every enclosing `source` up to the startup reader: the rest of
`~/.cshrc` and all of `~/.login` are skipped. Non-interactive shells stay silent and their command still runs;
interactive shells show the error, skip the rest of the startup and the TAIL, and keep `_mu2edaq_frag` naming the
file that failed. `exit` in a sourced file only ends that file, so there is no exit shadowing in csh (`logout` is
linted out). The managed csh files are therefore written, and tested with every knob unset, empty and set, not to
fail; helper output is only evaluated through `lib/evalcode.csh` (§7).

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
| `KRB_TIMEOUT` | `5` | seconds for each Kerberos call. `0` or a non-integer falls back to `5` in the helpers: `0` would mean "no limit" to `df_timeout`, which a login must never get. The renderer accepts `0`, so the helpers' fallback is the guard (A3 R2) |
| `IDENTITY_AUTO` | `on` | capture the person from the delegated login ticket |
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
  - `df_lock_acquire NAME TIMEOUT_S`: exit status 0 means acquired, 3 busy, 2 usage, 4 state directory unusable. `df_lock_release NAME`. `df_lock_state NAME`: prints `free`, `held <owner> <age_s>` or `stale <owner> <age_s>`, where `<owner>` is `<who>@<host>:<pid>` (`<who>` the person, else the account; `unknown` for a lock directory without an owner file) and `<age_s>` is `-` when unknown. The lock home is `DF_HOME` (default `$HOME`) or `DF_STATE_DIR`; the owner file records `DF_LOCK_PERSON` (default `$MU2EDAQ_PERSON`), `DF_LOCK_VERSION` and `DF_LOCK_CMD`. Semantics in §9.5.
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
  - Values are single-quoted, and `'` becomes `'\''` in sh. For csh, any value containing `' ! \ \` $` or a newline is
    **dropped**, with a note.
- **`lib/krb.sh` (A3):**
  - `df_cc_class CCNAME UID`: prints `shared`, `delegated`, `ours` or `other` (§10). With an invalid UID everything
    but `""` and `KCM:` is `other`.
  - `df_cc_principal CCNAME`: bounded `klist`, prints the default principal or nothing (MIT `Default principal:`
    and Heimdal `Principal:`). For an empty CCNAME it runs klist with `KRB5CCNAME` **unset** (MIT reads an empty
    `KRB5CCNAME` as a FILE cache named "").
  - `df_is_person PRINCIPAL`: fails closed (no person) when `generated/accounts.tsv` is unreadable, so a delegated
    cache is then kept rather than destroyed.
  - `df_keytab_for ACCOUNT`: prints **two lines**, the keytab path and the principal, or fails with the reason in
    `_df_kt_why`. The keytab name comes from the `accounts.tsv` keytab column (`-` = the account name).
  - `df_new_private_cc UID`: prints `FILE:/tmp/krb5cc_<uid>_mu2e_<16 hex>` from 8 bytes of `/dev/urandom` (fallback
    pid and time), never an existing name; MIT kinit then creates the file 0600 with `O_EXCL`.
  - `df_person_lookup USER`: sets `df_person_name`, `df_person_email` and `df_person_bad` (the `people.tsv` fields
    ignored because csh cannot quote them: `name`, `email`, `name and email` or empty; §10).
  - A3-internal, documented in the file: `df_with_cc`, `df_valid_name`, `df_valid_token`, `df_ssh_key_for`,
    `df_identity_emit`, `df_vault_spnego`, `df_krb_timeout`, `df_person_vars`, `df_vault_vars`.
- **`lib/trust.sh` (A5; sourced after `lib/common.sh`, never by a login shell; R1):**
  - `df_gnupg_init`: prepares `$DF_HOME/.mu2edaq/gnupg` (§11) and exports `GNUPGHOME`; status 1 if it cannot.
  - `df_verify_tag CLONE TAG PINNED_FPR_FILE [KEYFILE...]`: prints `ok <fpr>` or `reject <reason>` (§11); returns 0
    or 6 and leaves `_df_vt_why` (the reason), `_df_vt_detail` (one line) and `_df_vt_fpr`.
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
  and `df_int_findings`; §9.1, §17 OD-3) and `df_ssh_expect` (the shared `ssh -G` expectation checker; §13).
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
  with an empty stdout). sh/bash never call `mu2edaq-dotenv` at login (`lib/core.sh` parses `dotfiles.env`). `mu2e-identity`, `mu2e-krb` and `mu2e-vault-login` evaluate the code of
  `mu2edaq-identity` **whatever its status** (a failing subcommand may already have changed something and prints
  the matching code) and return the helper's status when it is non-zero, else eval's:
  `_c=$(helper --sh …); _r=$?; eval "$_c"`. `mu2e-whoami` runs the helper without eval.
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
| `mu2edaq-identity` | `--sh\|--csh identity [<user> [--krb]\|--clear\|""]` · `krb <id>\|--group\|--back\|--list` · `vault-login` · `whoami` | `identity <user> --krb` prompts for a password on `/dev/tty` and writes a new private cache; `vault-login` kinits the person into a temporary cache on `/dev/tty`. `identity`/`identity ""` = whoami. `whoami` with `--sh`/`--csh` prints its report on stderr (no code); **without a mode** on stdout (A3 R2). `krb <id>` needs `VAULT_TOKEN` or `BAO_TOKEN` and `get-kerberos-ticket --version` >= 1.3.0 (mu2edaq-kerberos v1.3.0 is held, §16: until it is released, `mu2e-krb` refuses with one line and changes nothing) |
| `mu2edaq-secrets` | `--sh\|--csh [--file F]` | Precedence: environment > Vault (only when `VAULT_SECRETS=on` and a token is present) > `secrets.env` (§9.7). Exports `MU2EDAQ_SECRETS_LOADED=1`. The fragments pass no `--file` |
| `mu2edaq-dotenv` | `--sh\|--csh FILE [--prefix P]` | dotenv to code; used by csh for `dotfiles.env`. Without a prefix (or `MU2EDAQ_DOTFILES_`) the §9.6 grammar, and rule "a non-empty knob wins" is decided at eval time (csh cannot pass its shell variables to the helper); other prefixes: the §9.7 grammar. A missing file: no output, status 0. Sourceable as a library: `_DF_DOTENV_LIB=1; . <rt>/libexec/mu2edaq-dotenv` defines `_dv_each_knob FILE CB` and `_dv_each_generic FILE PREFIX CB` |
| `mu2edaq-tail` | `--shell=bash\|sh\|csh --login=0\|1` | stdin, stdout and stderr are the terminal. Runs: banner → lock state → integrity → update notice → spawn the check → prompt (last) (DESIGN B.9). Reads no stdin (the prompt reads `/dev/tty`); never takes a lock. Always exit 0 (2 usage) |
| `mu2edaq-integrity` | `[--json] [--home DIR] [--release DIR]` | Exit 0 clean, 1 drift, 2 usage, **4 nothing to check against** (no release: `current` missing or dangling; MANIFEST missing or corrupt; release outside the home; no sha256 tool). Text lines `missing <path>`, `modified <path>`, `unexpected <path>`, sorted by path then status. `--json`: one object, schema `mu2edaq-dotfiles/integrity/1`, `{schema, home, release, release_id, status, clean, counts{missing, modified, unexpected}, files[{status, path}]}`, `status` ∈ `clean drift no-release manifest-missing manifest-corrupt outside-home no-hash-tool no-home`, same exit status. Never writes. Its own local commands are not wrapped one by one; callers bound the whole run (the TAIL: `df_timeout 10`) |
| `mu2edaq-update-check` | `[--force] [--home DIR]` | Detached; takes `check.lock` without waiting; writes `state/latest` (§9.3; DESIGN B.10). Exit 0 done or nothing to do (also `UPDATE_MODE=off` without `--force`), 2 usage, 3 `check.lock` busy (nothing written), 4 state directory unusable |
| `mu2edaq-verify-tag` | `CLONE TAG --pinned FILE [--keys FILE]... [--home DIR]` | Exit 0 and prints `ok <fpr>`, or exit 6 and prints `reject <reason>` (vocabulary in §11); exit 2 usage. `--home` (default `$DF_HOME`, else `$HOME`) selects the GnuPG home |
| `gh-credential` | git credential-helper protocol | Uses the system gh first (the first executable `gh` in an absolute PATH directory outside `$HOME`; an empty PATH means `/usr/bin:/bin`), then `~/.local/bin/gh`; no `min_version` check. A silent no-op (exit 0, no output) when gh is absent |

## 8. `mu2edaq-dotfiles` (`runtime/bin/mu2edaq-dotfiles`, POSIX sh)

```
mu2edaq-dotfiles install  [--version vX.Y.Z] [--source DIR] [--home DIR] [--host-class C] [--yes] [--dry-run] [--json]
                          [--no-network] [--on-drift abort|backup|keep] [--no-packages|--packages-only]
                          [--trust-fingerprint FPR]... [--allow-downgrade] [--deploy-run ID] [--skip-smoke]
mu2edaq-dotfiles update   [--to vX.Y.Z] [--check] [--from-prompt] [--yes] [--json]
mu2edaq-dotfiles status   [--json] [--home DIR] [--source DIR] [--no-network] [--operator-principal P]   (read-only, §9.4)
mu2edaq-dotfiles verify   [--home DIR] [--json]                                               (integrity; exit 1 on drift)
mu2edaq-dotfiles diff     [PATH]
mu2edaq-dotfiles repair   [--yes]          restores managed files from current/home and current/; drifted files are backed up first
mu2edaq-dotfiles rollback [--to RELEASE-ID] [--yes]
mu2edaq-dotfiles uninstall [--restore latest|<UTC>] [--yes]
mu2edaq-dotfiles disable  [--host]   |  enable [--host]
mu2edaq-dotfiles doctor   [--json] [--clean-caches] [--timing] [--vault]
mu2edaq-dotfiles version
```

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

`--source DIR` installs from a tree, such as a deploy payload or a working tree, instead of the clone. A dev
install from a tree with no verified tag requires `--trust-fingerprint` to be absent **and** an explicit
`--allow-unsigned-dev`, and is refused when `--home` is the real `$HOME` unless `--yes` is also given.

**`--json`** output for install, update, verify and status is a single JSON object on stdout. Logs go to stderr.

**Install sequence** (abort before step 8 leaves the account unchanged):
1. Take the lock.
2. Resolve and verify the tag (§11).
3. Stage `releases/<id>.tmp`.
4. Render `@RT@` and `@HOME@`; select the ssh fragments.
5. Write `MANIFEST` and `INSTALLED.*`.
6. **Smoke tests on this host**: `bash -n`, `sh -n`, `tcsh -n` if tcsh is present; zero-output non-interactive runs of bash, sh and tcsh against the staged tree; `ssh -G -F <staged ssh config> <expectation hosts>` with empty stderr.
7. Rename `.tmp` to the release id. Back up drifted and legacy files to `backups/<UTC>/`. Adopt legacy material (§12.3).
8. Write the stubs, `.gitconfig` and `.ssh/config` atomically.
9. Swap `current`.
10. Pin the trust list. Append to `history.log`. Write `state/home-id` if absent. Run GC. Run the packages step (§12) unless `--no-packages`.

## 9. Formats

### 9.1 MANIFEST
Each line is `<sha256 hex>  <path relative to $HOME>` (two spaces), **sorted by path** in byte order (`LC_ALL=C`),
using only the §0 charset.
- **Covered:** every stub, `.gitconfig`, `.ssh/config`, and every regular file in the release directory except
  `MANIFEST` itself and `INSTALLED.json` (so `INSTALLED.sh` and `INSTALLED.csh`, which are sourced, are covered).
- **Integrity reports:**
  - `missing`: the file is absent or unreadable;
  - `modified`: the hash differs;
  - `unexpected`: a file in the release's `sh.d`, `csh.d`, `functions.d`, `host.d`, `account.d`, `init`, `lib`, `libexec` or `bin` that is not in the MANIFEST, **or** a `H/.tcshrc` (it shadows `.cshrc`).
- **Never scanned:** `local/`, `secrets.env`, `dotfiles.env`, `state/`, `gnupg/`, `backups/`, `packages/`, `*.local`.

### 9.2 INSTALLED.sh / INSTALLED.csh / INSTALLED.json
The `.sh` file uses single-quoted shell assignments with the `MU2EDAQ_DF_` prefix; the `.csh` file uses `set`; the
`.json` file has the same keys, lower-cased, with no prefix:
`VERSION COMMIT RELEASE_ID INSTALLED_AT INSTALLED_BY ACCOUNT HOST_CLASS STUB_API SIGNER_FPR DEPLOY_RUN`.
JSON also carries `"schema":"mu2edaq-dotfiles/installed/1"` and `"manifest_sha256"`: the sha256 of the complete
`MANIFEST` file (no circularity: `INSTALLED.json` is not covered by MANIFEST, and the `.sh`/`.csh` files carry no hash).
Values: `VERSION` is the tag (`v0.9.0`) or `dev-<sha7>`; `INSTALLED_AT` is ISO-8601 UTC (`2026-12-08T15:04:05Z`);
`INSTALLED_BY` is `<person|unknown>@<shorthost>`; empty `SIGNER_FPR`/`DEPLOY_RUN` are `''` (JSON `null`).
The release's `home/` holds the rendered stubs under the repo names without `.in` (`bashrc`, …, `gitconfig`,
`ssh_config`); `init/*.in` are rendered to `init/*` and the `.in` files are not kept.

### 9.3 state files
- **`latest`:** one line, `<status> <tag|-> <tagobj|-> <commit|-> <checked-epoch> <checking-shorthost>`.
  `status` is one of `none` (nothing newer), `ok-verified`, `ok-unverified`, `rejected:<reason>`, `error:<reason>`.
- **`update-snooze`:** `<tag> <until-epoch> <who>@<shorthost>`.
- **`history.log`** (append-only): `<ISO-UTC> <action> <from-id|-> <to-id|-> <who>@<shorthost> <deploy-run|->`.
  `action` is one of `install`, `update`, `rollback`, `repair`, `uninstall`, `disable`, `enable`.
- **`home-id`:** the key=value lines `uuid= host= path= inode= created=`.
- **`trust-pinned/signers.fpr`:** the same format as `config/release-signers.fpr`. Also `trust-pinned/release-signers.asc`.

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
The authoritative machine-readable form is `share/schema/status-v1.json` (stream D; interpretations in
`docs/rollout/handoff/D.md` §2); INSTALLED.json is described by `share/schema/installed-v1.json`.

### 9.5 Locks
- **Acquire:** `mkdir state/<name>.lock`, then write `state/<name>.lock/owner.<shorthost>.<pid>` containing the
  lines `host= pid= started=<epoch> person= version= cmd=`.
- **If the directory already exists:** if our own owner file is in it, NFS lost the reply and we hold the lock.
- **Stale:** the lock is stale if its host is this host and the pid is dead, or its age is more than 1800 s
  (`install`) or 600 s (`check`).
- **Break a stale lock:** move its **owner file(s)** (not the directory) to `state/<name>.lock.stale.<host>.<pid>`,
  `rm -rf` that, `rmdir` the lock directory, then retry once; after claiming, the new owner checks that its owner
  file is the only one. (Moving the directory lets two breakers delete a lock a third process has just taken.)
- **Login code never takes a lock**; it only reads lock state.

### 9.6 dotfiles.env
- Lines of the form `MU2EDAQ_DOTFILES_<KNOB>=<value>`.
- No quotes and no expansion, except that a leading `~/` becomes `$HOME/`.
- `#` starts a comment. Any other line is ignored, and `doctor` reports it.
- Allowed value characters: `[A-Za-z0-9 _./:@%+=,~-]`.

### 9.7 secrets.env and the Vault secret map
- **secrets.env** is dotenv: `[export ]KEY=VALUE`, where KEY matches `[A-Za-z_][A-Za-z0-9_]*`.
  - VALUE may be wrapped in `'…'` or `"…"`, which are stripped; there is no expansion and no escape processing.
  - Mode 0600 is expected; anything wider produces a warning, and the file is still read.
- **Vault map:** the source is `config/secrets.yaml`, rendered to `generated/secrets.tsv` with the tab-separated
  columns `ENV name field accounts` (`accounts` comma-separated, `-` = every account). Each entry is read with `timeout VAULT_TIMEOUT bao kv get -mount=$VAULT_KV_MOUNT
  -field=<field> secrets/<account>/<name>`; without bao, curl is used with the token on stdin through `-K -`.
  The token is never placed in argv.

## 10. Kerberos, identity and Vault (`mu2edaq-session`; D13, D22, D23)

- `T` is the output of `tty`, or `notty`. `uid` comes from `id -u`; it is never hard-coded.
- **Cache classes** (`df_cc_class`):
  - `shared`: an empty `KRB5CCNAME`, `FILE:/tmp/krb5cc_<uid>`, `/tmp/krb5cc_<uid>`, `KCM:`, `KCM:<uid>`, or `KEYRING:persistent:<uid>`;
  - `delegated`: `FILE:/tmp/krb5cc_<uid>_` followed by exactly 6 characters from `[A-Za-z0-9]`, or `KCM:<uid>:*` when `SSH_CONNECTION` is set;
  - `ours`: `FILE:/tmp/krb5cc_<uid>_mu2e_*`;
  - `other`: anything else.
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
| `shared` and holds a person | Purge if `KRB_PURGE_SHARED` is `always` or `person` → new private cache → group kinit if `always`, or if `login` and this is a login shell |
| `shared` with no person (or empty) | Purge if `KRB_PURGE_SHARED=always` → new private cache → group kinit as in the previous row |
| `ours` or `other`, inherited from another tty | **Never destroyed.** If it holds a person and `IDENTITY_BIND=tty`: new private cache plus group kinit as above. Otherwise keep it |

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

**Binding** (`IDENTITY_BIND=tty`), applied on every interactive start, also with `KRB=off`:
- If `MU2EDAQ_PERSON_TTY` is set and differs from `T`, unset the person variables (`MU2EDAQ_PERSON`, `_SRC`, `_TTY`),
  the `GIT_*` variables listed above and `MU2EDAQ_IDENTITY_CC`.
- If `MU2EDAQ_VAULT_TTY` differs from `T`, unset `VAULT_TOKEN`, `BAO_TOKEN` and `MU2EDAQ_VAULT_TTY`.
- Variables the user set without the `MU2EDAQ_*_TTY` markers are never touched.
- For the TAIL banner (A3 §1.2): the session ran on this tty iff `MU2EDAQ_KRB_TTY` equals `tty` (or the cache was
  legitimately kept); the person's source is `MU2EDAQ_PERSON_SRC`.

**Identity commands** (`mu2edaq-identity`, A3 §1.3; DESIGN B.7):
- `identity <user>`: `<user>` matches `[A-Za-z0-9_][A-Za-z0-9._-]*` (at most 64) and is not a group account. A
  `--krb` cache made earlier on this tty is destroyed first and `KRB5CCNAME` goes back to the cache before it.
- `identity --clear`: destroys the `--krb` cache only if it is `ours` and bound to this tty (otherwise the marker
  is just dropped), restores `MU2EDAQ_KRB_PREV` (else `MU2EDAQ_KRB_CC`, else unset) and unsets the person variables.
- `krb --group`: kinit the group keytab (same lookup as the session) into `MU2EDAQ_KRB_CC` if it is `ours` and this
  tty's, else into a new private cache. `krb --list` reports the current, group, previous and identity caches
  (class, principal, expiry) on stderr. Private caches accumulate (one per interactive tty plus `mu2e-krb` service
  caches): `doctor --clean-caches` removes stale ones (A3 R5).
- `vault-login`: needs `MU2EDAQ_PERSON` bound to this tty (or `IDENTITY_BIND=off`) and a terminal; HUP, INT, QUIT
  and TSTP are ignored from after the password until the temporary cache is destroyed.

**Always:**
- Never write `~/.vault-token`.
- Never run `ssh-add`.
- Never `kdestroy` an `ours` or `other` cache.
- Never `kdestroy -A`.

## 11. Trust and tags (D20, D21)

A release tag is accepted only if **all** of the following hold:
1. The ref name matches `^v[0-9]+\.[0-9]+\.[0-9]+$`.
2. The tag is annotated (`git cat-file -t` returns `tag`), and the tag object's `tag` header equals the ref name.
3. The tagged commit's `VERSION` file equals the tag without its `v`.
4. `git verify-tag --raw` succeeds with `GNUPGHOME=H/.mu2edaq/gnupg`, and its status lines include `VALIDSIG`. It is
   rejected on any of `EXPKEYSIG`, `REVKEYSIG`, `EXPSIG`, `BADSIG`, `ERRSIG` or `NO_PUBKEY`.
5. The **primary-key fingerprint** (the last field of `VALIDSIG`) is in the **pinned** list.

**Which list is pinned:**
- For an existing install, it is `state/trust-pinned/signers.fpr`. A pinned list taken from the candidate release is never used.
- For a first install, the list comes from `--trust-fingerprint` (repeatable), or from the deploy checkout's `config/release-signers.fpr` passed through the payload.

**Keys:** before verifying, the armored public keys from both the installed `trust/` and the candidate's
`keys/release-signers.asc` are imported into the private keyring. Only key material is imported; trust still
comes from the pinned list.

**After activation:** `trust-pinned` is replaced with the candidate's `config/release-signers.fpr` only if the
candidate was signed by a key that is currently pinned. `rollback` never changes `trust-pinned`.

**`gnupg/gpg.conf`:** `batch`, `no-tty`, `no-autostart`, `no-auto-key-retrieve`, `trust-model always`.
No keyboxd. gpg never runs at login.

## 12. Supporting packages (D8)

`config/tools.yaml` and `config/packages.yaml` are rendered to `generated/tools.tsv` and `generated/packages.tsv`.

- **Tools** (`generated/tools.tsv`: `name required min_version method version url sha256 bin_relpath`; `required` is
  `1`/`0`; `-` marks an empty or TBD field), installed by the `method` column:
  - `none`: report only;
  - `tarball`: download, verify sha256, extract to `~/.local/opt/<name>-<ver>/`, symlink into `~/.local/bin`.
  - A system copy that meets `min_version` always wins.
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
- The packages step **never runs at login**. If one package fails, the install still succeeds with a warning (exit 1).
- **Legacy classification** (T-2): `share/legacy-fingerprints.json` is rendered to `generated/legacy-fingerprints.tsv`
  (`sha256 installed_as source path commit date`, sorted, `LC_ALL=C`). A replaced `.bashrc`, `.bash_profile`,
  `.bash_logout`, `.aliases` or `.profile` is **pristine legacy** if its sha256 is in the table with a matching
  `installed_as`, else **hand-edited** (listed for manual review). Both are backed up. `status`/report expose this as
  `legacy.files`.
- **Adoption of legacy material** (install step 7):
  - `export` lines in a replaced `.profile`, `.bashrc` or `.bash_profile` whose name matches `*KEY*`, `*TOKEN*`, `*SECRET*` or `*PASSWORD*` are appended to `secrets.env` (0600). They are reported by name only.
  - The `# >>> mu2edaq-controlroom >>>` block is moved to `local/env.sh`.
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
  inside MC-2 the route is **unverified** — A6 picks direct-or-gateway with a comment, and S-01/S-04 confirm it live;
- IERC test stands through `mu2edaq-gateway.fnal.gov`.

`config/ssh-expectations.yaml` has a top-level `expectations:` list of `{class, dest, expect:{...}}`; `class` is the
**ssh class**; the keywords are `user hostname port proxyjump gssapiauthentication gssapidelegatecredentials
gssapikeyexchange pubkeyauthentication warnweakcrypto`; `proxyjump: none` means direct. Evaluation is
`ssh -G -F <cfg> <dest> true` with exit 0 and empty stderr (comparison rules: `docs/rollout/handoff/A6.md` §1.2). It is
rendered to `generated/ssh-expectations.tsv` (`sshclass dest keyword value`) for the POSIX installer smoke test and
`status` (D24).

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
`./venv/bin/python` when it exists, and otherwise `python3` with `PYTHONPATH=<repo>/src`.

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
# access.py
def access_order(host: Host, settings) -> Tuple[str,...]                   # ("login","root") etc.
```

### 14.3 Remote protocol
- **Invocation:** `ssh -F <run cfg> [-J <jump_user>@<jump>] <login>@<host> 'exec /bin/sh -s' < payload`.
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
- **Payload kinds:**
  - `probe`: discovery facts (OS, tools, accounts, homes, filesystems, home-id) as JSON;
  - `status`: a staged `mu2edaq-dotfiles status --json --source <staged>`;
  - `install`: git transport (clone or fetch into `~/.mu2edaq/bootstrap`, then install `--version`), or bundle transport;
  - `sandbox`, `verify`, `disable`, `enable`.

## 15. Test harness (E)

- **`tests/helpers/layout.py`:**
  - `make_installed_home(tmp_path, repo_root, account="mu2etest", release_id="test") -> Path`: builds
    `~/.mu2edaq/releases/<id>` from `runtime/`, renders `@RT@` and `@HOME@`, copies the `home/` stubs, writes a
    MANIFEST and the `current` symlink. It is independent of A4, so the runtime streams can test before the installer lands.
  - `run_shell(kind, home, cmd=None, interactive=False, login=False, env=None, stdin=b"", timeout=10) -> Result(rc, out, err, secs)`,
    where `kind` is one of `bash`, `sh`, `posix`, `dash`, `tcsh`.
  - `run_pty(kind, home, script, env, timeout, *, login=False)`; a step is `(expect, send)` or
    `(expect, send, step_timeout)`; returns a `Transcript` (str) with `.raw`, `.rc`, `.secs`.
- **`tests/fakes/bin/`:** recording shims for `kinit`, `klist`, `kdestroy`, `curl`, `gpg`, `bao`, `ssh`, `getent`, `findmnt`,
  `runuser`, `hostname` and `id`.
  - Each appends a JSON line to `$SHIM_LOG`.
  - Behaviour is controlled by `SHIM_<NAME>_RC`, `SHIM_<NAME>_STDOUT_FILE`, `SHIM_<NAME>_STDERR_FILE`,
    `SHIM_<NAME>_SLEEP` and `SHIM_<NAME>_PASSTHROUGH=1`; also `SHIM_RECORD_ENV`, `SHIM_KRB5_ROOT` (relocates
    `/tmp/krb5cc*`), `SHIM_ID_UID`/`SHIM_ID_USER`. A 13th shim, `stat`, emulates GNU `stat` on fake-fleet hosts.
  - `ssh`/`getent`/`findmnt` read the fake fleet topology from `$FAKE_FLEET` (YAML).
- **pytest markers:**
  - `shell`, `csh`, `pty`, `slow`;
  - `container`: runs inside `tests/container/run.sh alma9|alma10`;
  - `live`: only when `MU2EDAQ_LIVE=1`;
  - `needs_bash5`: skipped on macOS bash 3.2.
- **Container images:** almalinux:9 and almalinux:10, with `bash tcsh python3 python3-pyyaml python3-pytest
  krb5-workstation gnupg2 git openssh-clients util-linux coreutils procps-ng diffutils findutils dnf-plugins-core
  epel-release hostname tar gawk sed grep file`, plus `dash ShellCheck mandoc` from EPEL. Builds behind a
  TLS-inspecting proxy need `MU2EDAQ_TEST_CA_FILE` (see `tests/helpers/README.md`).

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
