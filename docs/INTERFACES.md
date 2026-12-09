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
    6.24 (EL10); tests also run 6.21 (macOS).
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

The stubs in `H` contain only the logic below; everything else lives in the release. Each stub:

1. Sources the system rc where the system expects that: `.bashrc` sources `/etc/bashrc` first, as today.
   `.cshrc` relies on tcsh's own `/etc/csh.cshrc`.
2. Has a re-entry guard: the variable `_mu2edaq_rc` (sh/bash) or `_mu2edaq_rc` (csh `set`).
3. Checks the kill switches, in this order. The first match selects **safe mode**:
   - environment `MU2EDAQ_DOTFILES_DISABLE` is non-empty and not `0`;
   - (bash only) `BASH_EXECUTION_STRING` contains `MU2EDAQ_DOTFILES_DISABLE=1`, the out-of-band switch:
     `ssh -t acct@host 'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'`;
   - the file `H/.mu2edaq/disable` exists;
   - the file `H/.mu2edaq/disable.<short hostname>` exists (sh/bash: `${HOSTNAME%%.*}`; csh: `$HOST:ar`; skipped
     if the name is empty);
   - the entry file is unreadable (`no-runtime`).
4. **Safe mode:** builtins only.
   - PATH: `~/.local/bin` is prepended, and `~/bin` and `~/.mu2edaq/current/bin` are appended. Each is added only if not already present.
   - Interactive shells print one line on stderr:
     `mu2edaq-dotfiles: SAFE MODE (<reason>): system defaults only; run mu2edaq-dotfiles doctor`.
   - Non-interactive shells print nothing.
5. **Normal mode:** source the entry file. Interactive shells source it plainly; non-interactive shells
   source it with `</dev/null >/dev/null 2>&1`.

| Stub | Entry file it sources (from `H/.mu2edaq/current/init/`) | Notes |
|---|---|---|
| `.bashrc` | `bash.sh` | |
| `.bash_profile` | — | sources `~/.bashrc`; if that is missing, runs the same safe-mode block |
| `.profile` | `sh.sh` | if running under bash, not in posix mode, and `.bash_profile` is absent: sources `~/.bashrc` instead |
| `.cshrc` | `csh.csh` | sets `_mu2edaq_csh_ok` on success; uses `>& /dev/null` when `$?prompt` is unset |
| `.login` | `login.csh` | only if `$?_mu2edaq_csh_ok` |
| `.bash_logout` / `.logout` | `bash_logout.sh` / `logout.csh` | those only source `H/.mu2edaq/local/logout.*`; **never kdestroy** |

Every stub starts with this header line, which the integrity check and adoption rely on:
`# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/`
The managed `~/.gitconfig` and `~/.ssh/config` start with the same exact line (so adoption and integrity recognise
them); their next comment line names where local changes really go: `~/.gitconfig.local` / `~/.ssh/config.local`.

## 4. Startup phases and fragments

- **ENV phase:** fragments `00`–`19`. Runs in **every** shell, interactive or not. Builtins only.
- **INTERACTIVE phase:** fragments `20`–`89`. Runs in interactive shells only.
- **TAIL:** `mu2edaq-tail`, once per interactive process, after everything else.

The drivers loop over `sh.d/[01][0-9]-*.sh` (ENV), then `$H/.mu2edaq/local/env.sh`. In interactive shells they then loop over
`sh.d/[2-8][0-9]-*.sh`, then `$H/.mu2edaq/local/interactive.sh`. Under bash, a file `NN-name.bash` replaces
`NN-name.sh`. csh uses `csh.d/NN-name.csh` with the same names.

Fixed fragment names. The parity test requires each to exist in both `sh.d` and `csh.d`:

| NN-name | Phase | Responsibility |
|---|---|---|
| `10-path` | ENV | Prepend `PATH_PREPEND` (default `$HOME/.local/bin`). Append `PATH_APPEND` (default `$HOME/bin`) and `$HOME/.mu2edaq/current/bin`. Deduplicate, keeping the first occurrence. Idempotent |
| `12-manpath` | ENV | If MANPATH is unset or empty, set it to `MANPATH_PREPEND` + `:` (the trailing colon keeps the man-db defaults). Otherwise prepend the missing directories and keep the rest verbatim. Default prepend is `$HOME/.local/share/man:$HOME/man`. Exported |
| `14-env` | ENV | `PAGER=less` if unset. `ENV=$HOME/.mu2edaq/current/init/shrc.sh` (sh/bash). `CETPKG_J` from `/sys/devices/system/cpu/online` using builtins (csh: interactive only, using `getconf`). `EDITOR` is untouched |
| `20-session` | INT | Once per process: `eval "$(…/libexec/mu2edaq-session --sh [--login])"` (§10) |
| `30-identity` | INT | Defines `mu2e-identity`, `mu2e-krb`, `mu2e-vault-login` and `mu2e-whoami` (functions in sh/bash, aliases in csh) |
| `40-tools` | INT | `VAULT_ADDR`/`BAO_ADDR` if unset. `SSH_SELECTOR_CONFIG` set to the first existing of `~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml`, `~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml`, `~/config/mu2e_daq.yaml`. Aliases `sshx` and `nodes` → `ssh-selector` |
| `50-aliases` | INT | The legacy aliases: `ll l rgrep ccgrep hgrep srcgrep less(-S) setup_online setup-online daq-status start-daq stop-daq restart_ots` (`setup_online` prints "bash only" under csh) |
| `55-functions` | INT | `reset` and `envreset` (sh/bash), then `functions.d/*.sh|*.csh`, then `$H/.mu2edaq/local/functions.d/*` (define-only, D17) |
| `60-prompt` | INT | bash: `PS1='[\[\e[34m\]\u@\h\[\e[0m\]: \[\e[32m\]\W\[\e[0m\]]: '`. sh: a plain equivalent. csh: `%n@%m %c` with `%{ %}` colour escapes. `PROMPT_COMMAND` is never touched |
| `70-secrets` | INT | If `MU2EDAQ_SECRETS_LOADED` is unset and (`secrets.env` exists or `VAULT_SECRETS=on`): `eval "$(…/libexec/mu2edaq-secrets --sh)"` |
| `80-host` | INT | Uses `generated/hostgroups.*` to source `host.d/group-<g>.*` for each of the host's groups, then `host.d/<shorthost>.*` (e.g. `mu2e-dcs-01`: `crv-poe`, `crv-cmd`, `crv-roc1`, `crv-roc2`) |
| `85-account` | INT | `account.d/<account>.*` |

**Fragment lint rules** (tests enforce these). Forbidden in `sh.d`, `csh.d`, `functions.d`, `host.d` and
`account.d`: `set -e`, `set -u`, `exit`, `exec` (except inside a function body that only runs when the user calls
it), `logout`, `read`, `cd`, and `declare` without `-g`. Network or Kerberos commands (`curl`, `wget`, `git`, `bao`,
`vault`, `ssh`, `kinit`, `kdestroy`, `klist`, `gpg`) may appear only inside function bodies or helper calls,
never at top level. Under `00`–`19` nothing may fork at all: no `$(...)`, no backticks, no external commands.

**Driver guards (bash):**
- While a fragment is being sourced, `exit` and `logout` are shadowed by functions that warn.
- A `set -e` the fragment turned on is turned back off.
- The working directory is restored.
- One fragment failing never stops the next.

## 5. Configuration knobs

At login each knob is a **shell variable** `MU2EDAQ_DOTFILES_<KNOB>`, never exported. Resolution order:
1. the real environment (an exported variable with that name);
2. `H/.mu2edaq/dotfiles.env`;
3. `generated/config.*` (rendered from `config/defaults.yaml`; each assignment applies only if the variable is unset; an empty value counts as unset);
4. the built-in default.

Helpers re-resolve the same way through `lib/common.sh` (`df_load_config`).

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
| `KRB_FALLBACK_KEYTAB` | `mu2edaq.keytab` | the value `none` disables the fallback (an empty value counts as unset, so it would bring the default back) |
| `KRB_PRINCIPAL` | `""` | overrides the group principal taken from the keytab |
| `KRB_REALM` | `FNAL.GOV` | |
| `KRB_TIMEOUT` | `5` | seconds for each Kerberos call |
| `IDENTITY_AUTO` | `on` | capture the person from the delegated login ticket |
| `IDENTITY_BIND` | `tty` | `tty` (D23) \| `off` |
| `VAULT_ADDR` | `https://mu2e-mgr-01.fnal.gov:8200` | |
| `VAULT_KV_MOUNT` | `mu2edaq` | |
| `VAULT_AUTH_PATH` | `auth/kerberos/login` | |
| `VAULT_LOGIN` | `off` | `on`: SPNEGO login at session start (D13) |
| `VAULT_SECRETS` | `off` | `on`: secrets read from Vault (§9.7) |
| `VAULT_TIMEOUT` | `3` | |
| `UPDATE_MODE` | `prompt` | `prompt \| notify \| off` |
| `UPDATE_REMOTE` | `https://github.com/Mu2e/mu2edaq-bootstrap.git` | |
| `UPDATE_INTERVAL_H` | `24` | hours between successful checks |
| `UPDATE_RETRY_H` | `4` | hours before retrying after an error |
| `PROMPT_TIMEOUT` | `15` | seconds |
| `SNOOZE_H` | `24` | |
| `INTEGRITY` | `on` | `on \| off` (the login-time check) |
| `SECRETS_FILE` | `$HOME/.mu2edaq/secrets.env` | |

## 6. Shared shell libraries (function signatures)

Each library is POSIX sh. All functions are prefixed `df_` and return 0 on success.

- **`lib/core.sh` (A0):** only in-shell helpers, builtins only. `df_frag_pick FILE` returns the file to source in
  `_df_frag` (the `.bash` twin under non-posix bash): drivers must source `"$_df_frag"`, never the loop variable.
  Set `_mu2edaq_rt` before `df_cfg_load`. Details: `docs/rollout/handoff/A0.md` §1.
  - `df_path_prepend VAR DIR...`, `df_path_append VAR DIR...`, `df_path_dedup VAR`
  - `df_cfg_load {env|all}`: applies the knob resolution from §5 using builtins; `dotfiles.env` is parsed with `read`.
  - `df_frag_pick FILE`: returns 0 if the fragment should be sourced (readable, not in `SKIP`, `.bash` override chosen).
  - `df_trace LABEL`.
- **`lib/common.sh` (A0; used by A3, A4 and A5):** only in helper processes.
  - `df_load_config`: resolves every knob (§5) into shell variables.
  - `df_rt`: prints the release directory of the running helper.
  - `df_now`: epoch.
  - `df_utc`: compact UTC.
  - `df_short_host`, `df_fqdn`.
  - `df_lock_acquire NAME TIMEOUT_S`: exit status 0 means acquired, 3 busy, 2 usage, 4 state directory unusable. `df_lock_release NAME`. `df_lock_state NAME`: prints `free`, `held <owner> <age_s>` or `stale <owner> <age_s>`. Semantics in §9.5.
  - `df_atomic_write DEST MODE`: content comes on stdin; written to a temp file in the same directory, then renamed.
  - `df_sha256 FILE`: uses `sha256sum`, falling back to `shasum -a 256`.
  - `df_vercmp A B`: prints `-1`, `0` or `1` for strict `vX.Y.Z` (never `$(( ))` arithmetic on leading zeros).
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
  - `df_cc_class CCNAME UID`: prints `shared`, `delegated`, `ours` or `other`.
  - `df_cc_principal CCNAME`: bounded `klist`, prints the default principal or nothing.
  - `df_is_person PRINCIPAL`.
  - `df_keytab_for ACCOUNT`: prints the keytab path and principal, or fails.
  - `df_new_private_cc UID`: prints `FILE:/tmp/krb5cc_<uid>_mu2e_<16 hex>`.
- **`lib/trust.sh` (A5):**
  - `df_gnupg_init`.
  - `df_verify_tag CLONE TAG PINNED_FPR_FILE KEYFILE...`: prints `ok <fpr>` or `reject <reason>`. Exit 0 or 6.

## 7. Helper command-line interfaces (`runtime/libexec`)

Every helper prints **only `eval`-able code** on stdout when called with `--sh` or `--csh`. Every human-readable
message goes to stderr. Every external call is bounded by `df_timeout`. The exit status is 0 unless stated otherwise.

| Helper | Usage | Notes |
|---|---|---|
| `mu2edaq-session` | `--sh\|--csh [--login]` | The Kerberos, identity and Vault critical section (§10). Ignores HUP, INT, QUIT and TSTP. Never prompts |
| `mu2edaq-identity` | `--sh\|--csh identity <user>\|--clear\|""` · `krb <id>\|--group\|--back\|--list` · `vault-login` · `whoami` | `identity <user> --krb` prompts for a password on `/dev/tty` and writes a new private cache |
| `mu2edaq-secrets` | `--sh\|--csh [--file F]` | Precedence: environment > Vault (only when `VAULT_SECRETS=on` and a token is present) > `secrets.env`. Exports `MU2EDAQ_SECRETS_LOADED=1` |
| `mu2edaq-dotenv` | `--sh\|--csh FILE [--prefix P]` | dotenv to code; used by csh for `dotfiles.env` |
| `mu2edaq-tail` | `--shell=bash\|sh\|csh --login=0\|1` | stdin, stdout and stderr are the terminal. Runs: banner → lock state → integrity → update notice → spawn the check → prompt (last) |
| `mu2edaq-integrity` | `[--json] [--home DIR] [--release DIR]` | Exit 0 clean, 1 drift. Text lines: `modified <path>`, `missing <path>`, `unexpected <path>` |
| `mu2edaq-update-check` | `[--force] [--home DIR]` | Detached; takes `check.lock` without waiting; writes `state/latest` (§9.3) |
| `mu2edaq-verify-tag` | `CLONE TAG --pinned FILE [--keys FILE]...` | Exit 0 and prints `ok <fpr>`, or exit 6 and prints `reject <reason>` |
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

**Decision table** (interactive shells only; `KRB=off` skips it entirely):

| Situation | Action |
|---|---|
| `T` = `MU2EDAQ_KRB_TTY` and the class is not `shared` | Keep the cache (nested shell or re-source); bind identity (below) only |
| `delegated` and holds a person P | **capture** P (if `IDENTITY_AUTO=on`) → Vault SPNEGO login (if `VAULT_LOGIN=on`) → `kdestroy` that cache → new private cache → group kinit (`login` or `always`) |
| `shared` and holds a person | Purge if `KRB_PURGE_SHARED` is `always` or `person` → new private cache → group kinit if `always`, or if `login` and this is a login shell |
| `shared` with no person (or empty) | Purge if `KRB_PURGE_SHARED=always` → new private cache → group kinit as in the previous row |
| `ours` or `other`, inherited from another tty | **Never destroyed.** If it holds a person and `IDENTITY_BIND=tty`: new private cache plus group kinit as above. Otherwise keep it |

**Group kinit:**
- Keytab `KRB_KEYTAB_DIR/<account>.keytab`; else `KRB_FALLBACK_KEYTAB`; the principal is the first line of `klist -k` that ends in `@KRB_REALM`, unless `KRB_PRINCIPAL` is set.
- Command: `KRB5CCNAME=<new> df_timeout KRB_TIMEOUT kinit -k -t KT PRINC </dev/null`.
- A failure produces one warning line and leaves the private cache empty.

**Emitted variables:**
- Kerberos: `KRB5CCNAME`, `MU2EDAQ_KRB_CC`, `MU2EDAQ_KRB_TTY`.
- When a person is captured: `MU2EDAQ_PERSON`, `MU2EDAQ_PERSON_SRC=krb5-login`, `MU2EDAQ_PERSON_TTY`, `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL` and `GIT_SSH_COMMAND`.
- When the Vault login succeeds: `VAULT_TOKEN`, `BAO_TOKEN`, `MU2EDAQ_VAULT_TTY`.

**Identity values:**
- Name and email come from `generated/people.tsv`. Otherwise the name is `<user>` and the email `<user>@fnal.gov`.
- `GIT_SSH_COMMAND="ssh -i $HOME/.ssh/<key> -o IdentitiesOnly=yes"`, where `<key>` is the first existing of `id_<user>_ed25519`, `id_<user>_rsa`, `id_<user>`. If none exists the variable is not set.

**Binding** (`IDENTITY_BIND=tty`), applied on every interactive start:
- If `MU2EDAQ_PERSON_TTY` is set and differs from `T`, unset the person variables and the `GIT_*` variables listed above.
- If `MU2EDAQ_VAULT_TTY` differs from `T`, unset `VAULT_TOKEN`, `BAO_TOKEN` and `MU2EDAQ_VAULT_TTY`.
- Variables the user set without the `MU2EDAQ_*_TTY` markers are never touched.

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
