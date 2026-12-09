# mu2edaq-bootstrap — design

The binding interfaces (paths, flags, formats, knob names, exit codes) are in `docs/INTERFACES.md`. If this file and
that one ever disagree, `INTERFACES.md` wins. The requirements are in `docs/REQUIREMENTS.md`, a verbatim copy of the
superproject's `dotfile-design.md`.

- [Part A — decisions and facts](#part-a)
- [Part B — the login runtime](#part-b)
- [Part C — fleet tools, migration, testing and rollout](#part-c)

<a id="part-a"></a>
## Part A — decisions and facts

### A.1 Decisions

The user confirmed every decision on 2026-12-08, except D22 and D23. Those two are defaults taken while the user was
away; they are to be re-confirmed at the canary pause.

| # | Decision |
|---|---|
| D1 | New public repo Mu2e/mu2edaq-bootstrap, a submodule of mu2edaq-main. The collaboration `Bootstrap` repo is not touched |
| D2 | Each account gets a clone in `~/.mu2edaq/bootstrap`. Immutable release directories plus an atomic `current` symlink. Frozen stubs in `$HOME`. sha256 MANIFEST |
| D3 | Background update check (24 h; 4 h after an error). An interactive TTY login prompts `[y/N]` (15 s), with a 24 h snooze per version. The prompt comes last |
| D4 | bash is primary. sh and csh/tcsh have full parity |
| D5 | Per-shell git identity, taken from the login principal. The managed `.gitconfig` has no `user.name`/`user.email` and sets `user.useConfigOnly=true` (group automation: a `[user]` in `~/.gitconfig.local` or `GIT_*` variables; decided at G1). `mu2e-identity` and `mu2e-whoami` |
| D6 | Everything goes to the openbao on mgr-01, including the mu2edaq-kerberos keytabs (the user runs the migration) |
| D7 | Interim secrets live in `~/.mu2edaq/secrets.env` (0600, dotenv). Legacy `*KEY*/*TOKEN*` exports are moved there |
| D8 | Supporting tools are detected. Missing ones are installed in user space (pinned + sha256). Never at login |
| D9 | Every host class: MC-2/mgr-01 NFS, MC-1 workers, MC-1 consoles, gateways, test stands |
| D10 | Accounts: the 18 from the design plus mu2ebatch, mu2ehwdev and mu2etem, acted on only where they exist |
| D11 | Fleet tools are Python 3.9 (stdlib + PyYAML) and read the mu2edaq-cluster-tools inventory |
| D12 | shifter-tools: `login/`, `install-login.sh` and the `get_krb_*`/`set_git_env` helpers are removed (v2.0.0). `install-commands.sh` is added (v1.2.0) |
| D13 | Vault login uses Kerberos SPNEGO with the login ticket, before the kdestroy. The token lives only in the environment. The keytab files stay. Placeholders are off |
| D14 | Hermetic → baseline report → sandbox → canaries → **pause for the user** → waves |
| D15 | `.k5login`, keytabs and private keys are diagnosed, never written |
| D16 | Push directly to main and bump the submodule pointers. Branches live in worktrees under `mu2edaq-main/wt/` and are fast-forwarded |
| D17 | `functions.d` only defines functions. A person runs theirs by name (`ejc`) |
| D18 | No kdestroy at logout. `doctor --clean-caches` |
| D19 | openbao kv-v2 mount `mu2edaq`: `kerberos/<identity>` and `secrets/<account>/<name>` |
| D20 | Strict annotated `vX.Y.Z` tags, and `VERSION` must equal the tag. Excluded from `mu2edaq-tag-release.sh` |
| D21 | Tags are GPG-signed (B94450DBD9531A10F22952440C158B13A02A4BF4). Verification uses a private GNUPGHOME and pinned fingerprints |
| D22 | *Default:* legacy-equivalent Kerberos (`KRB_PURGE_SHARED=always`, `KRB_GROUP_KINIT=login`). The defects are fixed |
| D23 | *Default:* identity and Vault token are bound to the tty (`IDENTITY_BIND=tty`) |
| D24 | YAML is rendered into `runtime/generated/` at release time (`tools/render-config.py`, checked in CI). Install is pure POSIX sh |

### A.2 Facts from the live survey (2026-12-08)

**mu2e-mgr-01 (AlmaLinux 9.9)**
- `/home` is local XFS, 5 TB, 85% full, and NFS-exported to the MC-2 hosts.
- 17 of the 18 design accounts exist, all with `/bin/bash`. mu2epro is missing.
- Not installed: tcsh, csh, zsh.
- In `/usr/bin`: git 2.52.1, gh 2.104.0, bao. In `~/.local/bin`: uv and ssh-selector. Python 3.9.25.
- github.com is reachable.
- openbao 2.6.6:
  - cluster "mu2e-vault", raft storage, HA active;
  - valid TLS at `https://mu2e-mgr-01.fnal.gov:8200`;
  - `/etc/openbao.d/krb5` exists.
- `/etc/krb5.conf` has no `default_ccache_name`, so the default cache is `FILE:/tmp/krb5cc_<uid>`. sshd gives each login its own `FILE:/tmp/krb5cc_<uid>_XXXXXX`.

**Live ~mu2eshift**
- Login files:
  - `.bash_profile` matches the shifter-tools `login/bash_profile`.
  - `.bashrc` matches the template except that the `ejc` pager is `less -RS`.
  - `.aliases` adds `crv-cmd` (`python3 ~/CRVFirmware/scripts/rocCmd.py`) on mu2e-dcs-01.
  - `.profile` contains `. "$HOME/.local/bin/env"` and a **plaintext `LITELLM_API_KEY`**.
- `.gitconfig`:
  - `[user]` holds whoever logged in last, because `set_git_env.sh --global` races.
  - Also: `push.default simple`, the aliases `co b s f` plus a `c` guard, gh credential helpers, `[safe] directory`, `core.pager less`.
- `~/.ssh/config` is hand-written and load-bearing for otsdaq:
  - `IgnoreUnknown GSSAPIKeyExchange,WarnWeakCrypto`;
  - `WarnWeakCrypto no` for the cfo hosts and for `*.fnal.gov mu2e-* 10.226.*`;
  - `*-data*` uses pubkey only;
  - `mu2e-*` has delegation off;
  - aliases `calo-01..12`.
- `~/.ssh`: 36 `id_*` keys. `~/.krb5`: 8 keytabs. `.k5login`: 138 lines.
- `~/bin` holds stale files: the misspelled `get_krb_daq_principle.sh` and more than 20 `.bak.*` files.

**MC-1**
- Workers 01–18 (AlmaLinux 9.8 and 10) have local LVM homes. Some were provisioned root-owned.
- The only way in is through g2gateway01, as mu2eshift or mu2edaq.
- Root works on the workers, but only through a mu2edaq jump.
- About 216 homes were installed by `install-login.sh` (the trigger-cluster scripts).

**Inventory** (`mu2e_daq.yaml`)
- 75 entries, 69 distinct hosts (mgr-01 appears 7 times).
- No g2gateway01/02.
- `Farm MC1` has no `proxy_user`.

**Other writers of login files** (all retired or changed by this project)
- shifter-tools `install-login.sh`.
- trigger-cluster `deploy_login_files.sh`, `deploy_shifter_tools.sh` and `deploy_shifter_root.sh`.
- trigger-cluster `deploy_credentials.sh` / `deploy_creds_root.sh`, which also copy `.ssh/config`.
- batch-queues role `accounts` (install-login.sh, plus copies of `.gitconfig` and `.ssh/config`).
- controlroom-setup `install-controlroom.sh`, which appends a marked block to `.bash_profile`.

---------------------------------------------------------------------------------------------------------

<a id="part-b"></a>
## Part B — the login runtime

### B.0 Defects in the current template that this design removes
1. **Ctrl-C skips the kdestroy.** `set_git_env.sh` runs `ssh-add`, which asks for a passphrase, before `kdestroy`.
   Ctrl-C at that prompt aborts `.bash_profile` and leaves the person's TGT in the cache.
2. **The person can be picked wrongly.** `get_krb_principal.sh` takes the first `FNAL.GOV` principal from
   `klist -l`. That can be a group principal, or someone else's ticket sitting in the shared cache.
3. **Kerberos code runs in non-interactive shells.**
   - The `.bashrc` cache hack runs for `ssh host cmd`. When the command arrives without delegated credentials (otsdaq
     node-to-node) it can `kdestroy` the **shared default cache** that other processes rely on.
   - `get_krb_daq_principal.sh` prints `Pass/Fail` on stdout in non-interactive login shells.
4. **The group ticket dies at logout.** It is kinit'ed into sshd's delegated cache, which sshd destroys when the
   session ends, so tmux and nohup children lose it.
5. **Identity and uid races.** `git config --global user.*` races on shared NFS homes, and the uids 51937 and 55438
   are hardcoded.

### B.1 Invariants (each enforced by tests)
| # | Invariant |
|---|---|
| I1 | The non-interactive path uses builtins only. No forks, network, Kerberos, prompts or writes. It is sourced with `</dev/null >/dev/null 2>&1`, so scp, sftp, rsync and otsdaq keep their stdin |
| I2 | In-shell code is passive. Anything that can block runs in a helper under a timeout. Login never waits on a lock |
| I3 | The Kerberos critical section is one helper that ignores HUP, INT, QUIT and TSTP. Every call in it is bounded |
| I4 | Prompts come last. `ssh-add` at login is off |
| I5 | Releases are immutable. Activation is one atomic rename of `current`. Stub API 1 is frozen |
| I6 | Fragments are isolated: a missing one is skipped and a failing one does not stop the next. `exit` and `logout` are shadowed (bash). A newly set `set -e` is reverted. The working directory is restored |
| I7 | One implementation. Code that changes the environment lives in POSIX-sh helpers that print `--sh` or `--csh` code to `eval` |
| I8 | Person-bound state is bound to the tty (D23) |

### B.2 Startup sequences

| Invocation | Files read | Phases |
|---|---|---|
| bash interactive login (ssh, `su -`, `bash -l`, tmux login panes) | /etc/profile → `.bash_profile` → `.bashrc` (→ /etc/bashrc) | ENV, INTERACTIVE, TAIL (login) |
| bash interactive non-login (VNC xterm, GNOME Terminal, nested `bash`) | `.bashrc` (→ /etc/bashrc) | ENV, INTERACTIVE, TAIL (non-login) |
| bash non-interactive (`ssh host cmd`, scp/sftp, rsync, otsdaq, DAQInterface) | `.bashrc` (bash's sshd rule on EL) | ENV, silent |
| bash non-interactive login (`bash -lc`, GNOME/xrdp session start) | `.bash_profile` → `.bashrc` | ENV, silent |
| sh login / an Xsession run by /bin/sh | /etc/profile → `.profile` | ENV (+INTERACTIVE+TAIL if interactive) |
| sh interactive non-login | `$ENV` = `~/.mu2edaq/current/init/shrc.sh` | ENV, INTERACTIVE, TAIL |
| csh/tcsh, any invocation | /etc/csh.cshrc → `.cshrc` | ENV (builtins only). INTERACTIVE if `$?prompt`. TAIL here only if not `$?loginsh` |
| tcsh login | /etc/csh.cshrc, /etc/csh.login → `.cshrc` → `.login` | as above. `.login` re-applies ENV (idempotent) and runs TAIL (login) |
| logout | `.bash_logout` / `.logout` | `local/logout.*` only. Never kdestroy |

**bash interactive login, step by step:**
1. `/etc/profile`.
2. The `.bash_profile` stub sources `~/.bashrc`.
3. The `.bashrc` stub sources `/etc/bashrc`, checks the re-entry guard and the kill switches, then sources `current/init/bash.sh`.
4. The driver loads `lib/core.sh` and the config (env > `dotfiles.env` > `generated/env.sh`).
5. ENV fragments `10-path`, `12-manpath`, `14-env`, then `local/env.sh`.
6. Interactive check: a non-interactive shell returns here.
7. `generated/config.sh` and `INSTALLED.sh`.
8. `20-session` (once per process).
9. `30-identity`, `40-tools`, `50-aliases`, `55-functions`, `60-prompt`, `70-secrets`, `80-host`, `85-account`.
10. `local/interactive.sh`.
11. `mu2edaq-tail --login=1`.

A non-login shell runs the same steps without 1–2. It differs only in verbosity: a one-line integrity notice and
no banner.

### B.3 Stub sketch (`home/bashrc`, stub API 1)
```bash
# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/
[ -f /etc/bashrc ] && . /etc/bashrc
if [ -z "${_mu2edaq_rc:-}" ] && [ -n "${HOME:-}" ]; then
  _mu2edaq_rc=1; _mu2edaq_safe=
  case "${MU2EDAQ_DOTFILES_DISABLE:-}" in ''|0) ;; *) _mu2edaq_safe=env ;; esac
  case "${BASH_EXECUTION_STRING:-}" in *MU2EDAQ_DOTFILES_DISABLE=1*) _mu2edaq_safe=cmdline ;; esac
  [ -e "$HOME/.mu2edaq/disable" ] && _mu2edaq_safe=file
  [ -n "${HOSTNAME:-}" ] && [ -e "$HOME/.mu2edaq/disable.${HOSTNAME%%.*}" ] && _mu2edaq_safe=host-file
  [ -r "$HOME/.mu2edaq/current/init/bash.sh" ] || _mu2edaq_safe=${_mu2edaq_safe:-no-runtime}
  if [ -n "$_mu2edaq_safe" ]; then
    case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) PATH=$HOME/.local/bin:$PATH ;; esac
    for _d in "$HOME/bin" "$HOME/.mu2edaq/current/bin"; do
      case ":$PATH:" in *":$_d:"*) ;; *) PATH=$PATH:$_d ;; esac; done; export PATH
    case $- in *i*) printf 'mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor\n' "$_mu2edaq_safe" >&2 ;; esac
  else
    case $- in *i*) . "$HOME/.mu2edaq/current/init/bash.sh" ;;
               *)  . "$HOME/.mu2edaq/current/init/bash.sh" </dev/null >/dev/null 2>&1 ;; esac
  fi
  unset _mu2edaq_rc _mu2edaq_safe _d
fi
```
**Other stubs:**
- `.bash_profile`: `[ -f ~/.bashrc ] && . ~/.bashrc`, or the same safe-mode block when `.bashrc` is missing.
- `.profile`: the POSIX twin of `.bashrc` (entry `init/sh.sh`). `init/sh.sh` exports `ENV`.
- `.cshrc`:
  - uses only builtins and the idioms verified on tcsh;
  - guards on `$?_mu2edaq_rc`;
  - checks the kill switches with `-e "$home/.mu2edaq/disable"` and `-e "$home/.mu2edaq/disable.$HOST:ar"`;
  - in safe mode, edits `set path` and writes the safe-mode line to `/dev/stderr`, the latter only if `$?prompt`;
  - otherwise sources `init/csh.csh`, wrapped in `>& /dev/null` when non-interactive;
  - sets `_mu2edaq_csh_ok`.
- `.login`: `if ($?_mu2edaq_csh_ok) source "$home/.mu2edaq/current/init/login.csh"`.

### B.4 Driver sketch (`runtime/init/bash.sh.in`)
```bash
_mu2edaq_rt='@RT@'                                 # must be set before df_cfg_load (A0 hand-off 1.1)
. "$_mu2edaq_rt/lib/core.sh" || return 0
df_cfg_load env
_mu2edaq_guard_on                                  # bash: exit()/logout() shadows; remember $- and $PWD
for _mu2edaq_f in "$_mu2edaq_rt"/sh.d/[01][0-9]-*.sh "$HOME/.mu2edaq/local/env.sh"; do
  df_frag_pick "$_mu2edaq_f" || continue; . "$_df_frag"; _mu2edaq_after   # _df_frag = chosen file (.bash twin)
done
case $- in *i*) ;; *) _mu2edaq_guard_off; return 0 ;; esac
df_cfg_load all; _mu2edaq_login=0; shopt -q login_shell && _mu2edaq_login=1
for _mu2edaq_f in "$_mu2edaq_rt"/sh.d/[2-8][0-9]-*.sh "$HOME/.mu2edaq/local/interactive.sh"; do
  df_frag_pick "$_mu2edaq_f" || continue; . "$_df_frag"; _mu2edaq_after
done
_mu2edaq_guard_off
[ -n "${_mu2edaq_tail_done:-}" ] || { _mu2edaq_tail_done=1
  "$_mu2edaq_rt/libexec/mu2edaq-tail" --shell=bash --login=$_mu2edaq_login; }
```
- The loops run at top level, not inside a function, so a `declare` in a fragment does not become local.
- `init/sh.sh` is the POSIX twin. It cannot shadow `exit`, because special builtins win over functions, so it
  relies on the lint rules instead.
- `init/csh.csh`:
  - loops over `csh.d/[01]?-*.csh`, saving and restoring `nonomatch`, with `if (-r $f) source $f`;
  - in interactive shells, before the ENV fragments, it evaluates `mu2edaq-dotenv --csh ~/.mu2edaq/dotfiles.env` (a fork is acceptable there).

### B.5 Fragment notes
- **`ejc`:** moves to `functions.d/ejc.sh`, and to `functions.d/ejc.csh` + `lib/ejc.csh`.
  - Guard `bind` behind `$BASH_VERSION`.
  - Use `unalias less 2>/dev/null`.
  - Fix the `visual` → `VISUAL` typo.
  - Replace the `git -c user.*` alias with `mu2e-identity edcallaghan`: `GIT_AUTHOR_*` in the environment already
    overrides `-c user.*`, so the alias no longer works.
  - Keep `vim -u ~mu2etrk/.ejc/vimrc` and `core.pager="less -RS"`. The pager becomes `GIT_PAGER='less -RS'` inside the function.
- **`10-path`:** reproduces the live order. `~/.local/bin` first, then the system path, then `~/bin`, then
  `current/bin`. uv's `~/.local/bin/env` is not sourced, because it only adds `~/.local/bin`.
- **`80-host`:** `host.d/mu2e-dcs-01.{sh,csh}` gets `crv-poe`, `crv-cmd`, `crv-roc1` and `crv-roc2`, copied from the live `.aliases`.
- **The old `.aliases` file** is retired. Its contents move to `50-aliases`, and the integrity check reports a leftover
  `~/.aliases` as legacy (it is backed up at install).

### B.6 The session helper
INTERFACES §10 gives the decision table. Sketch:
```sh
exec 3>&1 1>&2; trap '' HUP INT QUIT TSTP; umask 077          # stdout (fd 3) = code only
. "$RT/lib/common.sh"; . "$RT/lib/krb.sh"; . "$RT/lib/emit.sh"; df_load_config
T=$(tty 2>/dev/null) || T=notty; uid=$(id -u); acct=$(id -un)
cc=${KRB5CCNAME:-}; cls=$(df_cc_class "$cc" "$uid")
[ "$T" != notty ] && [ "$T" = "${MU2EDAQ_KRB_TTY:-}" ] && [ "$cls" != shared ] && { bind_identity; exit 0; }
P=$(df_cc_principal "$cc"); df_is_person "$P" || P=
case "$cls:$P" in
  delegated:?*) [ "$IDENTITY_AUTO" = on ] && emit_identity "${P%@*}" krb5-login "$T"; captured=1
                [ "$VAULT_LOGIN" = on ] && vault_spnego_login "$cc"       # BEFORE kdestroy
                KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q; want_kinit=1 ;;
  shared:?*)    [ "$KRB_PURGE_SHARED" != never ] && KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q ;;
  shared:)      [ "$KRB_PURGE_SHARED" = always ] && KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q ;;
  ours:?*|other:?*) [ "$IDENTITY_BIND" = tty ] || { bind_identity; exit 0; } ;;   # inherited person cache: new private cache
  ours:|other:) bind_identity; exit 0 ;;
esac
[ -n "$captured" ] || bind_identity
new=$(df_new_private_cc "$uid")
should_kinit && group_kinit "$new"         # see KRB_GROUP_KINIT semantics in INTERFACES §5
emit_export KRB5CCNAME "$new"; emit_export MU2EDAQ_KRB_CC "$new"; emit_export MU2EDAQ_KRB_TTY "$T"
```
**`vault_spnego_login`:**
- Command: `curl -sS --fail --negotiate -u : --delegation none --connect-timeout 1 --max-time $VAULT_TIMEOUT -X POST $VAULT_ADDR/v1/$VAULT_AUTH_PATH`, using the person's cache.
- `client_token` is parsed out of the response with sed.
- It emits `VAULT_TOKEN`, `BAO_TOKEN` and `MU2EDAQ_VAULT_TTY`.
- Nothing is written to `~/.vault-token`, and the token never appears in argv.

**Changes to Kerberos behaviour.** These are documented, and every one can be reversed with a knob.
- Login shells put the group ticket in a private FILE cache, which survives ssh logout for tmux and nohup.
- Non-interactive shells never touch Kerberos.
- The uid is never hard-coded.

### B.7 Identity and credential commands
- **`mu2e-identity <user> [--krb]`** sets the person's git identity and ssh key for this shell only, bound to this tty.
  With `--krb` it also runs `kinit <user>@FNAL.GOV` into a new private cache, reading the password from `/dev/tty`.
- **`mu2e-identity --clear`** undoes it. If `--krb` created a cache, that cache is destroyed and `MU2EDAQ_KRB_PREV`
  is restored. With no argument the command behaves like `mu2e-whoami`.
- **`mu2e-krb <identity>|--group|--back|--list`**, for service identities. It calls mu2edaq-kerberos as
  `get-kerberos-ticket <id> --addr $VAULT_ADDR --kv-mount mu2edaq --base-path kerberos --no-auto-login --cache FILE:/tmp/krb5cc_<uid>_mu2e_<rand>`,
  then switches this shell to that cache. `--no-auto-login` stops vault_client from writing the shared `~/.vault-token`.
- **`mu2e-vault-login`** recovers a missing or expired token. It kinits the person into a temporary cache (password),
  does the SPNEGO login, exports the token, then destroys the temporary cache.
- **`mu2e-whoami`** prints:
  - account@host and the shell mode;
  - the person, where that identity came from, and the tty it is bound to;
  - git author and committer, and the ssh key (and whether it exists);
  - the cache, its principal and expiry;
  - the Vault address and whether a token is present (also whether `~/.vault-token` exists);
  - gh status (`GH_TOKEN` or a shared `hosts.yml`);
  - the dotfiles version, integrity and any available update.
- **Wiring.** sh/bash define functions:
  `mu2e-identity() { eval "$("$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh identity "$@")"; }`.
  csh defines aliases with `eval "`…`"` and `\!*`. Both call through `current`, so shells that are days old survive
  release GC.

### B.8 Secrets
- **Precedence:** a value already in the environment wins, then Vault (only when `VAULT_SECRETS=on` and a token is
  present), then `secrets.env`.
- **`secrets.env` is parsed, never sourced.** It cannot execute code, behaves the same in csh, and a syntax error
  cannot break login.
- Secrets load in interactive shells only. Children inherit them through the `MU2EDAQ_SECRETS_LOADED` marker. A
  script can load them itself with `eval "$(~/.mu2edaq/current/libexec/mu2edaq-secrets --sh)"`.

### B.9 TAIL (`mu2edaq-tail`, bash)
1. **Banner** (login shells, `BANNER` knob), for example
   `mu2edaq-dotfiles v1.4.2 | mu2eshift@mu2e-mgr-01 | person anorman (krb5-login) | krb5 mu2eshift/… | vault off`.
2. **Lock state.** If the install lock is held, print `install in progress by X@host` and skip the integrity check.
   If the lock is stale, print `previous install interrupted; run mu2edaq-dotfiles repair`.
3. **Integrity**, via `mu2edaq-integrity`.
   - Login shells, first time on a given tty: the full list, then
     `Restore: mu2edaq-dotfiles repair (local copies are backed up) / local changes belong in ~/.mu2edaq/local/`.
   - Non-login shells: one line.
4. **Update notice**, based on `state/latest`.
   - `ok-verified` and newer than the installed version: a one-line notice, or the prompt.
   - `rejected:<reason>`: a one-line security notice on login shells. Never a prompt.
5. **Spawn the check if it is due:** more than 24 h since the last success, or more than 4 h since an error.
   Epochs are read from the file contents, never from mtimes.
   `(setsid "$RT/libexec/mu2edaq-update-check" </dev/null >/dev/null 2>&1 &)`.
6. **Prompt, always last.** All of these must hold:
   - a TTY on stdin and stdout, `TERM` is not `dumb`, no `INSIDE_EMACS`, no `MU2EDAQ_DOTFILES_NO_PROMPT`;
   - mode is `prompt`, the install lock is free, and the clone is present;
   - this version is not snoozed.

   It runs `read -r -t PROMPT_TIMEOUT … </dev/tty` with the text
   `install v1.4.3 now? (signature verified; 1 locally modified file will be backed up) [y/N]`.
   - `y` runs `mu2edaq-dotfiles update --to v1.4.3 --from-prompt` in the foreground, which verifies everything
     again. Afterwards the user is told to start a new shell.
   - `N`, a timeout or Ctrl-C (trapped) writes a 24 h snooze. A newer candidate ignores the snooze.

### B.10 Background update check (`mu2edaq-update-check`)
- **Lock and git isolation.** It takes `check.lock` without waiting and re-checks that a check is due. git runs isolated:
  `GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false`,
  with `DISPLAY` and `GIT_SSH_COMMAND` unset.
- **Candidates.** `timeout -k 5 30 git ls-remote --tags $UPDATE_REMOTE 'refs/tags/v*'`. Keep only strict `v` tags
  that have a `^{}` line (annotated), compared numerically.
- **Pre-verification.** For up to 3 candidates newer than the installed version: if `install.lock` can be taken
  without waiting, fetch the tag and run `mu2edaq-verify-tag`. Otherwise record `ok-unverified`, which produces no
  prompt.
- **Result.** `state/latest` is written atomically.

### B.11 Failure behaviour
| Failure | Non-interactive | Interactive |
|---|---|---|
| `current` missing or dangling | safe mode, silent | safe mode + one line |
| fragment missing | skipped | skipped; integrity reports it *missing* |
| fragment syntax or runtime error | output discarded; next fragment runs | error shown; next fragment runs |
| `exit` / `logout` in a fragment (bash) | ignored | ignored + warning |
| leaked `set -e` | reverted | reverted + warning |
| generated config missing | built-in defaults | defaults + integrity notice |
| MANIFEST missing or corrupt | n/a | "manifest missing: run repair" |
| clone missing | n/a | login unaffected; the prompt becomes "clone missing: run repair" |
| GitHub unreachable | n/a | the check fails silently, retries every 4 h, and doctor reports it |
| KDC down / keytab missing | n/a | kinit bounded at 5 s, one warning, the private cache stays empty |
| Vault down or not configured | n/a | no token (one line if login is enabled); secrets fall back to `secrets.env` |
| `mu2edaq-session` crashes or times out | n/a | environment unchanged; the person's TGT stays in sshd's cache (as with no dotfiles); the banner says so |
| gh, bao or gpg missing | n/a | nothing at login; doctor reports it; install refuses to run without gpg (unless dev) |
| install lock held or interrupted | n/a | integrity skipped; one line naming the owner, or "run repair" |
| error in a csh fragment | that file is aborted; output discarded | rest of that file skipped; next file runs |

**Recovery, in order of escalation:**
1. `ssh -t acct@host 'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'`
2. `touch ~/.mu2edaq/disable`, or `mu2edaq-dotfiles rollback`
3. `~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles repair`

### B.12 csh/tcsh and AlmaLinux 10
**tcsh**, as verified with tcsh 6.21:
- `.cshrc` is read by every csh invocation, so its non-interactive path must use builtins only.
- A `~/.tcshrc` shadows `.cshrc`; the integrity check and `doctor` flag it.
- Login order is `/etc/csh.cshrc`, `/etc/csh.login`, `.cshrc`, `.login`. `.login` re-applies ENV for csh builds that use the other order.
- Undefined variables are fatal. `if ($?FOO && "$FOO" != "")` errors and aborts the line, so use nested `if`s.
  Use `$home`, `$user` and `$HOST:ar` (which gives the short hostname).
- `$var:` is parsed as a modifier ("Bad : modifier"), so always write `${var}`.
- `source f >& /dev/null` silences the sourced file.
- An error aborts only the file being sourced; the caller continues.
- tcsh closes descriptors 3 and above at startup, so helpers must return their code on stdout only.
- Consume helper output as `eval "`helper --csh`"`, one statement per line, each ending in `;`. The quotes keep spaces.
- Glob loops need `set nonomatch` saved and restored.
- tcsh has no `read -t`, so prompts go through the bash tail.

**AlmaLinux 10:**
- GNOME on Wayland, xrdp and Xsession start through a non-interactive login shell, or source `.profile` with /bin/sh.
  Both must stay silent, and the ENV-only path guarantees that.
- sssd-kcm may make `KCM:` the default cache. It is classified as shared; our private caches are always `FILE:`.
- Do not touch `PROMPT_COMMAND`, which VTE sets.
- gnupg 2.4: no keyboxd.

### B.13 Performance budget
- Interactive login target: under 150 ms. Non-interactive: about 0 ms.
- Fork-free ENV path: 1–3 ms.
- Interactive fragments: 3–6 ms.
- Session helper: 25–60 ms, dominated by the KDC.
- Tail (sha256 of about 60 files over NFS): 10–25 ms.
- Vault login adds 30–150 ms, which is why it ships off.
- Measure with `doctor --timing`, which runs a per-fragment trace using `$EPOCHREALTIME`.

### B.14 Runtime tests
1. **Zero output.** Every non-interactive invocation (bash, sh, `bash --posix`, dash, tcsh; plain and `-l`; through
   `.bashrc` as sshd would run it) produces exactly the command's own output. This must hold even with broken
   fixtures, a KDC shim that sleeps, and no network.
2. **stdin and blocking.** `printf PAYLOAD | bash -c '. ~/.bashrc; cat'` prints `PAYLOAD` within a time limit.
3. **No side effects.** Shims record every call; non-interactive shells may make none.
4. **Kerberos.** Every row of the decision table; tty binding; nested-shell idempotence.
5. **Interactive (pty).** The banner, full vs one-line integrity output, the prompt (timeout, snooze, Ctrl-C).
6. **Parity.** The normalised environment and alias names from bash and tcsh match, minus an allow-list.
7. **Idempotence.** PATH and MANPATH are unchanged after 3 re-sources and 3 nested shells.
8. **Lint.** shellcheck, checkbashisms (when available), `tcsh -n`, and the forbidden-construct rules.
9. **csh variables.** Each csh fragment runs with every knob unset, set empty, and set.
10. **functions.d** only defines functions.
11. **Verifier fixtures.** Unsigned, lightweight, unpinned, expired, revoked, name mismatch, VERSION mismatch,
    and key rotation through a pinned key.
12. **Lock races.**
13. **Timing budget and secret scan.**

### B.15 Runtime risks
| Risk | Mitigation |
|---|---|
| A broken non-interactive path takes out scp, sftp, otsdaq and every `ssh cmd`, which locks people out | ENV path uses builtins only; tests 1–3; install-time smoke test on the target host; canaries; frozen stubs; out-of-band disable; root `disable` path |
| An interactive error, or `exit` or `set -e` in a local file, logs people out | Fragment isolation and safe mode |
| Logins hang (KDC, Vault, NFS, locks) | Timeouts everywhere; the update check is detached; login never takes a lock |
| Concurrent or interrupted installs on an NFS home | mkdir lock with lost-reply handling; immutable releases; atomic `current`; `repair` |
| Stub and runtime out of step on another host's NFS cache | Stub API frozen; old releases kept at least 7 days |
| Kerberos behaviour changes | Documented, with reversing knobs; doctor reports cache counts |
| Identity misattributed through inherited environment | tty binding; the identity's source shown in the banner and in `mu2e-whoami` |
| Shared credential stores (gh `hosts.yml`, `~/.vault-token`, agents) | Doctor warnings; no `ssh-add`; `--no-auto-login` |
| Supply chain (public repo, login prompt) | Human confirmation; GPG with pinned fingerprints; tag-name and VERSION checks; isolated git config |
| Suite tagger adds `v` tags | Unsigned tags are rejected; VERSION mismatch is rejected; repo excluded from `mu2edaq-tag-release.sh` |
| Pinned key expires | Releases ship the refreshed public key; doctor warns 30 days ahead; out-of-band `--trust-fingerprint` |
| `user.useConfigOnly` breaks automation that commits as a group account | Audit at gate G1; per-account exception in `account.d` (`git config` via `GIT_CONFIG_*` env) |
| Tools rewriting managed files (`gh auth setup-git`, the uv installer) | `.gitconfig.local` include; `UV_NO_MODIFY_PATH=1` and `INSTALLER_NO_MODIFY_PATH=1`; doctor flags legacy `~/bin/get_krb_*` and `set_git_env.sh` |

---------------------------------------------------------------------------------------------------------

<a id="part-c"></a>
## Part C — fleet tools, migration, testing and rollout

### C.0 Facts that shape the fleet tools
- **Inventory.** It has 75 entries but only 69 hosts. Merge entries by hostname (union of groups) and ignore the
  `default` user.
- **Jump users.** `Farm MC1` has no `proxy_user`, and g2gateway01 accepts only mu2eshift and mu2edaq. The tools
  therefore set the jump user themselves (`config/fleet.yaml`); the inventory also gets fixed in cluster-tools.
- **Gateway limits.** sshd's default `MaxStartups 10:30:100` applies to the gateways that shifters share. Limit
  sessions per jump host and use one ControlMaster per jump host.
- **Code to port** from `mu2edaq-trigger-cluster/scripts/verify_mc1_access.py` (copy it; trigger-cluster is a
  personal repo and not a submodule):
  - the GSSAPI-only ssh options;
  - the stdout markers;
  - the ssh-failure classifier;
  - telling "jump failed" apart from "target refused".
- **Never run a real login shell from the tools.** Remote work always runs as `'exec /bin/sh -s'` with a POSIX
  payload on stdin.
- **Use runuser, not su.** The old `deploy_shifter_root.sh` ran `su -`, which reads rc files and writes a predictable
  `/tmp` path. The new tools use `runuser -u <acct> -- env -i …` and a `mktemp -d` directory.

### C.1 Deploy algorithm (`mu2edaq-dotfiles-deploy`)
**Subcommands:** `plan` (the default, read-only), `install`, `update`, `verify`, `sandbox`, `canary`, `rollback --run ID`,
`uninstall`, `disable` / `enable`, `ingest RUN_DIR` and `show-run ID`.

**Options:**
- Target selection: `--hosts`, `--groups`, `--host-class`, `--accounts` / `--all-accounts`, `--targets acct@host`,
  `--exclude-hosts` / `--exclude-accounts`, `--local`, `--local-accounts` (as root on this host).
- Access: `--access auto|login|root`, `--jump-user`, `--connect-timeout`, `--command-timeout`.
- Concurrency: `--parallel 12`, `--per-jump 4` (refused above 8), `--per-host 2`.
- Release: `--version`, `--transport auto|git|bundle`, `--on-drift abort`.
- Run control: `--dry-run`, `--yes`, `--wave`, `--resume`, `--json`, `--print-commands`.
- Configuration: `--config`, `--inventory`, `--inventory-override`, `--env-file`, `--show-config`.

**Precedence:** command line > `MU2EDAQ_DOTFILES_*` environment variables > `.env` (repo root, then
`~/.config/mu2edaq/bootstrap/.env`) > YAML (`--config`, then `~/.config/mu2edaq/bootstrap/fleet.yaml` over the repo's
`config/fleet.yaml`) > defaults.

**Inventory search order:** `--inventory`, then `$MU2EDAQ_DOTFILES_INVENTORY`, then `../mu2edaq-cluster-tools/config/mu2e_daq.yaml`,
then `~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml`. `config/inventory-overrides.yaml` is applied on top
and adds g2gateway01/02.

**Access modes:**
- **auto:** each host class has an order in `fleet.yaml`, for example `[login, root]` for mgr and mc1-worker and
  `[login]` for everything else.
- **Root fallback** happens only on `auth_denied`, never on a timeout or a dead jump. The path that was used is
  recorded.

**Steps:**
1. **Preflight.**
   - `klist -s`, and at least 60 minutes of ticket lifetime left.
   - Resolve the version with `git ls-remote --tags <url> 'refs/tags/v*'`, keeping strict tags only and recording
     the peeled commit. The local checkout's tag must point at the same commit (`E_TAG_MISMATCH`).
   - Build the payloads from `git archive <tag>`.
   - Create `runs/<id>/` (mode 700) holding `plan.json`, `journal.jsonl` and `ssh_config`.
2. **Discovery (read-only).**
   - One session per host, as `probe_accounts: [mu2edaq, mu2eshift]`, falling back to root, then to per-account.
   - The probe reports OS, kernel, SELinux, the Puppet agent, tool versions and the default ccache type.
   - For each account it reports: `getent`, the home directory, `stat`, `findmnt -no SOURCE,FSTYPE,TARGET -T home`
     (after a `stat`, to trigger the automount), the `home-id`, the installed version and the number of active
     sessions.
   - Checking existence first means fewer failed logins.
3. **Plan.**
   - A target is in scope only if its account exists and its home exists. A missing account is info, or a warning
     when `expected_on` covers that host's class.
   - A target is blocked when: the home is not owned by the account or not writable, the shell is `nologin`, git is
     missing, there is no access path, or the lock is held.
   - The plan table is printed. Without `--yes`, the operator must confirm.
4. **Execute.** Domains run in parallel, each domain one step at a time.
   - (a) Pre-state on the primary: a staged `status --json`. Already at the target version with no drift means
     nothing to do. Drift together with `--on-drift abort` blocks the target.
   - (b) As the account:
     - Git transport: clone or fetch `~/.mu2edaq/bootstrap`, `checkout --detach` at the tag, and require that HEAD
       equals the expected commit.
     - Bundle transport: build the clone from the shipped bundle, then point origin back at GitHub.
     - Then `~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version V --yes --json --on-drift P --deploy-run ID --trust-fingerprint <pinned>…`.
   - (c) Verify the primary.
   - (d) Verify every member host of the domain with a staged `status`: same `home-id`, same version, working host
     tools. A member that does not see the marker is split into its own domain, at most 3 rounds.
   - (e) Every step goes to the journal.
5. **Post-run.** The report is written to `runs/<id>/report.{json,txt,html}`. Exit codes: 0 all at the target
   version, 1 some blocked or skipped, 2 failures, 3 precondition failed, 4 aborted, 64 usage.

**Home domains:**
- **Key**, in order of preference:
  1. `marker:<uuid>`, when the `home-id` is valid (its inode and path match).
  2. NFS `(server fqdn, inode, path)`.
  3. Local `(fqdn, inode, path)`.

  On mgr-01's NFS clients the NFS file id equals the XFS inode, so the server and its clients collapse into one domain.
- **Primary:** the NFS server, if it is in the inventory and reachable. Otherwise the host with the best-ranked
  class, then alphabetical order.
- **Mistakes are harmless:**
  - Grouping two separate homes by mistake is caught when the member sees no marker; it is split and installed separately.
  - Splitting one home by mistake makes the second install a no-op.
  - Concurrent installs on one NFS home are serialised by the lock: the loser exits 3 and retries.

**Modes:**
- `--dry-run`: stage the release in a temporary directory, then run `install --dry-run --json --source`.
- `sandbox`:
  - `install --home $SBX`, verify, then smoke-test logins with
    `env -i HOME=$SBX … KRB5CCNAME=FILE:$SBX/krb5cc MU2EDAQ_DOTFILES_NO_NETWORK=1 timeout 20` running
    `bash -l -i`, `sh -l`, `tcsh -l` (when tcsh is installed) and non-interactive `bash -c true`.
  - Record the timings and stdout byte counts.
  - Then uninstall, and check sha256 of the real home's managed paths before and after.
- `canary`: install, verify, print the checklist (C.6), then wait for `go`, `no-go` or `rollback`, or exit `paused`.
- `--print-commands`: write `runs/<id>/commands.sh` (xargs -P per jump host) and print one `! bash …` line.
  `ingest` then aggregates the results offline.

**Rollback and emergencies:**
- `rollback --run ID` walks the journal in reverse. For each target it runs `install --version <before>`, or
  `uninstall --restore <ts>` if the target had legacy files.
- `disable` touches `~/.mu2edaq/disable`. It works through the root path, which reads no rc files, on mgr-01 (that
  covers all of MC-2 through NFS) and on MC-1.
- Hosts with no root path depend on the stub guards. Those guards are a merge gate.
- Jump hosts stay usable regardless, because `-J` only forwards and never starts a shell there.

### C.2 Report (`mu2edaq-dotfiles-report`)
- **Collection.** Same selection, access and precedence rules as deploy, plus:
  - `--local`;
  - `--from-dir DIR` (offline aggregation);
  - `--compare PREV.json`;
  - `--checks all|…`, with `keytab-kinit` (using a `MEMORY:` cache) and `ssh-probe` as opt-ins;
  - `--out DIR`;
  - `--fail-on never|warn|error`.

  It always stages its own copy of `status`, so the schema is the same everywhere and never-installed homes work.
  Results are bit-for-bit read-only.
- **JSON:** `mu2edaq-dotfiles/fleet-report/1`.
  - Top level: `schema run repo inventory hosts domains targets summary`.
  - Host records: identity, reach, os, tools, krb5, vault health, github reachability, accounts seen.
  - Domain records: id, kind, server, home_path, inode, account, primary, members, home_id, versions, consistent.
  - Target records:
    - ids, access attempts, account, home;
    - dotfiles: installed version, clone, latest, update_available, manifest, drift list, legacy, backups, lock, disabled, update_check;
    - packages, shells, kerberos (counts and flags, never principals), ssh, git, vault_token, secrets_scan (counts only);
    - issues, severity, collected_at, collector.
- **Issue codes:**

  | Severity | Codes |
  |---|---|
  | error | `E_UNREACHABLE E_AUTH_DENIED E_HOME_MISSING E_HOME_NOT_OWNED E_HOME_NOT_WRITABLE E_SHELL_INVALID E_GIT_MISSING E_CLONE_BROKEN E_TAG_MISMATCH E_MANIFEST_CORRUPT E_RC_SYNTAX E_LOCK_STALE E_TOOL_BROKEN E_INSTALL_FAILED E_TRUST` |
  | warn | `W_NOT_INSTALLED W_UPDATE_AVAILABLE W_DRIFT W_LEGACY_BLOCK W_LEGACY_FILES W_KEYTAB_MISSING W_KEYTAB_PERMS W_KEYTAB_PRINCIPAL_UNKNOWN W_KEYTAB_KINIT_FAILED W_K5LOGIN_MISSING W_K5LOGIN_PERMS W_K5LOGIN_MALFORMED W_SSH_PERMS W_SSH_CONFIG_PARSE W_SSH_EXPECTATION W_SSH_SELECTOR W_TOOL_MISSING W_SECRET_IN_DOTFILE W_SHARED_VAULT_TOKEN W_VAULT_UNREACHABLE W_UPDATE_CHECK_FAILING W_BACKUPS_LARGE W_HOME_ID_CONFLICT W_CCACHE_SHARED W_STALE_CACHES W_DISABLED W_TCSHRC_SHADOW` |
  | info | `I_ACCOUNT_ABSENT I_NO_HOME I_ROOT_PATH_USED I_SHARED_HOME I_K5LOGIN_OPERATOR_ABSENT I_ACTIVE_SESSIONS` |

  Rules live in a table in `report/rules.py`, each with a remediation hint.
- **Text summary.** Headline counts, versions, drift and severity totals; a group × account matrix
  (`. ok  u update  d drift  x error  ~ jump down  N denied  - absent`); and the top issues with hints.
- **HTML.** One self-contained file: inline CSS and JS, no external URLs, light and dark themes, with a server-side
  rendered fallback.
- **Exit codes:** 0 clean, 1 warnings, 2 errors, 3 incomplete coverage, 64 usage. `--fail-on` sets the threshold.

### C.3 Changes in other repos
| Repo | Change |
|---|---|
| mu2edaq-shifter-tools | **v1.2.0:** add `install-commands.sh` (with man page and its own manifest at `~/.mu2edaq/manifests/mu2edaq-shifter-tools.manifest`; backups go under `~/.mu2edaq/backups/<ts>/`). Add `daq_env_set` / `daq_env_unset` to `daq-common.sh` (atomic, keyed, keeps foreign keys and comments, mode 600). `install-ssh-config.sh` and, for now, `install-login.sh` use them. `setup-online.sh` calls the runtime identity function when it exists. Tests and docs. **v2.0.0 (after G3):** delete `login/`, `install-login.sh(.1)`, `get_krb_principal.sh`, `get_krb_daq_principal.sh`, `set_git_env.sh` and their man pages; update CMake, tests, README, INSTALL, ARCHITECTURE (the Kerberos order moves to bootstrap) and CLAUDE.md |
| mu2edaq-kerberos v1.3.0 | `config/vault.yaml`: addr `https://mu2e-mgr-01.fnal.gov:8200`, `kv_mount: mu2edaq`, `cli: auto\|bao\|vault`, `login_method: kerberos`, `kerberos_mount`, `ca_cert`. `identities-mu2e.yaml`: `base_path: kerberos`. An identity set may override addr, mount and method; NOvA pins ssivault, `td` and `ldap`. `vault_client.py`: tries `bao`, then `vault`; SPNEGO login through `curl --negotiate`; a `--print-export` option so the token is never written to `~/.vault-token`. New `migrate-keytabs` (dry run by default; `--execute` writes with cas=0; `--verify`; separate source and destination tokens; never prints keytabs). Optional `vault-client secret get ACCOUNT NAME`. New `docs/OPENBAO.md` runbook: `bao secrets enable -path=mu2edaq kv-v2`, Kerberos auth with an `HTTP/mu2e-mgr-01.fnal.gov` keytab, policies, entity aliases, migration steps. Tests, docs, VERSION, CHANGELOG |
| mu2edaq-cluster-tools | `MC1 Gateways` group (g2gateway01/02); `proxy_user: mu2eshift` on Farm MC1; tests; version 1.0.2 |
| mu2edaq-trigger-cluster | Delete `deploy_login_files.sh`, `deploy_shifter_tools.sh` and `deploy_shifter_root.sh`. `deploy_credentials.sh` / `deploy_creds_root.sh` copy only `id_*` and `known_hosts`, never `config*`. README and CLAUDE.md get an old→new map |
| mu2edaq-batch-queues | group_vars: replace `login_env_from` and `login_files_copy` with `login_env: bootstrap`, `mc1_bootstrap_repo`, `mc1_bootstrap_version` and `mc1_bootstrap_on_drift`. Role: clone via runuser, then `mu2edaq-dotfiles install --version … --yes --json`, with `changed_when` taken from the JSON. Docs |
| mu2edaq-controlroom-setup | Deprecation note in the README, the `install-controlroom.sh` header and `doc/install.html` |
| mu2edaq-main | `.gitmodules` and the gitlink; README table; `testing/common.sh` (`pkg_list`, `pkg_editable_spec .[dev]`, `pkg_cmake_dirs .`); `html/apps/bootstrap.html` plus cards in `index.html` and `tools.html`; `html/apps/shifter-tools.html`; `DAQ-ControlRoom-Instructions.md`; `VNC-Connection-Guide.md` (untracked, edited in place); exclude this repo from `mu2edaq-tag-release.sh` |

### C.4 Test matrix
- **Hermetic tests (H):**

  | ID | Covers |
  |---|---|
  | H-01 | settings precedence |
  | H-02 | inventory: 75 entries → 69 hosts |
  | H-03 | host classes |
  | H-04 | strict v-tags |
  | H-05 | ssh argv and config |
  | H-06 | failure classifier |
  | H-07 | payload under dash, `bash --posix` and tcsh-exec, with noisy rc files |
  | H-08 | domains |
  | H-09 | concurrency caps |
  | H-10 | deploy converges, and is a no-op on a second run |
  | H-11 | root fallback |
  | H-12 | drift policies |
  | H-13 | rollback |
  | H-14 | print/ingest equivalence |
  | H-15 | report rules, golden outputs, HTML without external URLs, schema |
  | H-16 | report is read-only |
  | H-17 | no principals or secrets in output |
  | H-18 | man pages and docs |
  | H-19 | CMake/ctest |
  | H-20 | Python 3.9, stdlib + yaml only |
  | H-21 | shellcheck |
  | H-22 | runtime contract (B.14) |
  | H-23 | H-07 and H-22 inside the almalinux:9 and almalinux:10 containers |

- **Live sandbox (S).** Each run checks zero writes to the real home.

  | ID | Target |
  |---|---|
  | S-01 | mgr-01 as mu2eshift |
  | S-02 | mu2e-trk-01 (NFS client) |
  | S-03 | mc1-worker-05, login mode |
  | S-03r | mc1-worker-05 as mu2etem, root mode |
  | S-04 | mc1-cr-01 (AlmaLinux 10) |
  | S-05 | mu2egateway01 |
  | S-06 | mu2edaq04 (test stand) |
  | S-07 | g2gateway01 |
  | S-08 | bundle transport |
  | S-09 | baseline report across the whole fleet |
  | S-10 | `deploy --dry-run` across the whole fleet |

- **Canaries (C):**

  | ID | Covers |
  |---|---|
  | C-01 | mu2eextmon on the mgr-01 NFS domain, with every MC-2 member verified |
  | C-02 | mu2etem on mc1-worker-16, root path |
  | C-03 | mu2eshift on mc1-cr-04 |
  | C-04 | the user's checklist |
  | C-05 | rollback drill |
  | C-06 | update drill: v0.9.1 offered at login |

- **Fleet (F):** one per wave, plus F-VNC, which restarts a spare VNC display after the shift-account wave.

- **Compatibility matrix.** Rows are host classes and OS; columns are invocation modes:
  - **Host classes:** mgr EL9 NFS server; mc2 EL9 NFS clients; mc1-worker EL9.8 local; mc1-console EL10.2 local; gateway; mc1-gateway; teststand.
  - **Account kinds within each row:** expert, shifter, subsystem, console (VNC), batch, hw/test.
  - **Invocation modes:** bash login, bash interactive non-login (tmux, VNC), non-interactive `ssh cmd`, scp/sftp/rsync,
    `sh -l`, `tcsh -l`, `runuser -l`/`su -`, VNC session start, cron.
  - A second table covers OS × tools.

### C.5 Gates
| Gate | Pass condition |
|---|---|
| G0 | CI is green (H-01…H-23), shellcheck and mandoc are clean, the runtime contract tests pass. Then the signed tag `v0.9.0` |
| G1 | The baseline report (S-09) has been reviewed: domain map, root-needed targets, blockers (root-owned homes via Ansible `fix_home_ownership`), automation that commits as a group account, and legacy hand edits listed for adoption |
| G2 | S-01…S-08 pass. Zero writes to real homes. p95 of the added interactive login time is under 250 ms. Zero bytes of output from non-interactive shells. tcsh works |
| G3 | C-01…C-06 pass. **The user approves after the pause.** 24 h with no problems. Then shifter-tools v2.0.0, plus the trigger-cluster and batch-queues switches |
| G4.n | After each wave: every reachable target is at V; no errors; any drift was already documented; no login complaints after 1 h |
| G5 | Batch-queues switch merged; Ansible `--check` reports no changes; docs pushed; signed `v1.0.0`; tracker closed |

### C.6 Canary checklist (for the user)
1. Login prints no errors and shows the banner and version.
2. PATH contains `~/bin` and `~/.local/bin`; `manpath` contains the user man directories.
3. `klist` shows the group ticket in a private cache.
4. `mu2e-whoami` shows your identity, and `git var GIT_AUTHOR_IDENT` is yours.
5. `mu2e-identity <other>` and then `--clear` behave as expected.
6. `ssh-selector --version` works, and `ssh -G mu2e-trk-01` shows the expected options.
7. `mu2edaq-dotfiles status` and `verify` are clean.
8. `sh -l` and `tcsh -l` start (where tcsh is installed).
9. A new tmux window and a VNC terminal start.
10. `scp` prints nothing extra.
11. After the signed `v0.9.1`, the next login offers the update, and accepting it works.

### C.7 Waves
1. MC-1 workers 02–16.
2. Workers 01, 17 and 18, plus g2gateway01.
3. MC-2 subsystem accounts.
4. mu2edaq, mu2eshift and mu2ecr01–06, outside data taking, followed by the F-VNC check.
5. Consoles.
6. mu2egateway01–03.
7. Test stands.

Each wave runs `--dry-run`, then `install --wave Wn`, then the report, then its gate.
