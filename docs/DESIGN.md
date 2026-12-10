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
away; they are to be re-confirmed at the canary pause. The decisions the Phase-2 hand-offs left open are listed,
each with a recommended default, in INTERFACES §17 (D22/D23 are OD-16 there); decisions taken since (the
mu2edaq-kerberos v1.3.0 hold, SHA-pinned CI actions) are recorded in INTERFACES §16 under 1.3, and the captain's
decisions of 2026-12-09 in INTERFACES §17.1 (and B.15 below for the release-key expiry).

| # | Decision |
|---|---|
| D1 | New public repo Mu2e/mu2edaq-bootstrap, a submodule of mu2edaq-main. The collaboration `Bootstrap` repo is not touched |
| D2 | Each account gets a clone in `~/.mu2edaq/bootstrap`. Immutable release directories plus an atomic `current` symlink. Frozen stubs in `$HOME`. sha256 MANIFEST |
| D3 | Background update check (24 h; 4 h after an error). An interactive TTY login prompts `[y/N]` (15 s), with a 24 h snooze per version. The prompt comes last |
| D4 | bash is primary. sh and csh/tcsh have full parity |
| D5 | Per-shell git identity, taken from the login principal. The managed `.gitconfig` has no `user.name`/`user.email` and sets `user.useConfigOnly=true` (group automation: a `[user]` in `~/.gitconfig.local` or `GIT_*` variables; decided at G1, INTERFACES §17 OD-8). `mu2e-identity` and `mu2e-whoami` |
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
| D18 | No kdestroy at logout. `doctor --clean-caches`. *Scope (contract 1.4):* this is the group cache and every cache the login made; a person's own `mu2e-identity <user> --krb` TGT, bound to the terminal, is destroyed when the login shell of that terminal exits, because every later user of the account could read it (B.6, B.7) |
| D19 | openbao kv-v2 mount `mu2edaq`: `kerberos/<identity>` and `secrets/<account>/<name>` |
| D20 | Strict annotated `vX.Y.Z` tags, and `VERSION` must equal the tag. Excluded from `mu2edaq-tag-release.sh` |
| D21 | Tags are GPG-signed (B94450DBD9531A10F22952440C158B13A02A4BF4). Verification uses a private GNUPGHOME and pinned fingerprints |
| D22 | *Default:* legacy-equivalent Kerberos (`KRB_PURGE_SHARED=always`, `KRB_GROUP_KINIT=login`). The defects are fixed. *Note (0.9.3):* the shared-cache purge is skipped for the person only in one case: a shared KEYRING/KCM collection holding the ticket sshd just delegated is read first (person capture, A.2), and is then destroyed under every `KRB_PURGE_SHARED` value |
| D23 | *Default:* identity and Vault token are bound to the tty (`IDENTITY_BIND=tty`) |
| D24 | YAML is rendered into `runtime/generated/` at release time (`tools/render-config.py`, checked in CI). Install is pure POSIX sh |

### A.2 Facts from the live survey (2026-12-08)

**mu2e-mgr-01 (AlmaLinux 9.9)**
- `/home` is local XFS, 5 TB, 85% full, and NFS-exported to the MC-2 hosts. mu2egateway01 mounts it too (see the
  baseline report below).
- 17 of the 18 design accounts exist, all with `/bin/bash`. mu2epro is missing.
- Not installed: tcsh, csh, zsh.
- In `/usr/bin`: git 2.52.1, gh 2.104.0, bao. In `~/.local/bin`: uv and ssh-selector. Python 3.9.25.
- github.com is reachable.
- openbao 2.6.6:
  - cluster "mu2e-vault", raft storage, HA active;
  - valid TLS at `https://mu2e-mgr-01.fnal.gov:8200`;
  - `/etc/openbao.d/krb5` exists.
- `/etc/krb5.conf` has no `default_ccache_name`, so the default cache is `FILE:/tmp/krb5cc_<uid>`. sshd gives each login its own `FILE:/tmp/krb5cc_<uid>_XXXX<6 random>` (OpenSSH's 10-X template; glibc's
  `mkstemp` fills the last 6. Corrected 2026-12-10 on mu2e-mc1-cr-04: the survey's `_XXXXXX` reading made the
  runtime require exactly 6 characters and miss every forwarded login ticket).

**Mixed Kerberos cache environments (live, 2026-12-10, `ssh -K` as mu2eshift, non-interactive `klist`)**
- mu2e-mc1-worker-01..16: AlmaLinux 9.9, openssh-server-9.9p1-17.el9_9, no `default_ccache_name`;
  `KRB5CCNAME=FILE:/tmp/krb5cc_51937_XXXXhyXh9I`.
- mu2e-mc1-worker-17 and -18: AlmaLinux 10.3, openssh-server-9.9p1-34.el10_3, `krb5.conf` has
  `default_ccache_name = KEYRING:persistent:%{uid}`; after the login `KRB5CCNAME` is unset and `klist` shows
  `Ticket cache: KEYRING:persistent:51937:51937`. sshd's delegated ticket is the collection's primary cache; there is
  no per-login file to recognise. 0.9.2 purged it unread (`person none`).
- mu2e-mc1-cr-04: AlmaLinux 10.3, no `default_ccache_name`: a per-login FILE cache, like EL9.
- Decision (user, 2026-12-10): the runtime supports the mix; the hosts are not changed. A collection cache holds
  tickets of earlier logins too (the persistent keyring outlives sessions), so the capture needs more than the cache
  class: the forwarded flag (sshd's delegation; a person's own `kinit` lacks it). A start-time window was planned but
  is off by default (`KRB_COLLECTION_WINDOW=0`): a forwarded TGT keeps the start time of the client's first forward
  (21 min old on a fresh login to worker-17). INTERFACES §10 has the rule.
- **Residual risk.** Two people logging in to the same account on the same host within the window: the primary
  cache is the latest login's, so the earlier login's shell may capture the later person. Bounded by the window, by
  the tty/session binding (D23, the identity never leaves that terminal) and removable with
  `KRB_COLLECTION_PERSON=off`. Accepted: the legacy behaviour purged the shared cache unread, and kept no person at all.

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
- Workers 01–18 (AlmaLinux 9.8 and 10). Their homes are NFS-shared, not local as this survey first recorded (see the
  baseline report below). Some were provisioned root-owned.
- The only way in is through g2gateway01, as mu2eshift or mu2edaq.
- Root works on the workers, but only through a mu2edaq jump.
- About 216 homes were installed by `install-login.sh` (the trigger-cluster scripts).

**Baseline report (2026-12-09, read-only, S-09)** corrects and adds:
- MC-1 homes are NFS-shared: on mu2e-mc1-worker-05 `/home` is nfs4 from `mu2e-mc1-worker-17.fnal.gov:/nfshome`. One
  install per account covers every MC-1 worker that mounts `/nfshome` (deploy's home-domain dedupe groups them, C.1);
  the NFS server mu2e-mc1-worker-17 may see the homes through a local path, which deploy's per-member marker
  verification covers.
- mu2egateway01 and mu2e-trk-01 mount mgr-01's `/home` (the same inode for `~mu2edaq`): both are in the mgr-01 NFS
  domain. Captain decision (INTERFACES 17.1): the ssh class follows the home domain, so `mu2egateway*` take ssh
  class mc2.
- mu2e-mc1-cr-01 has a local XFS `/home`.
- On mu2e-mc1-worker-05, mu2ecrv and mu2ecr01–06 have passwd entries but no home (`I_NO_HOME`; contract 1.6 (report)).
- Vault health is ok on mu2e-mgr-01 itself and unreachable from mu2e-trk-01, mu2egateway01, mu2e-mc1-worker-05 and
  mu2e-mc1-cr-01; the report records the reason since 1.6 (report) (`vault.reason`).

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
| I1 | The non-interactive path uses builtins only. No forks, network, Kerberos, prompts or writes. It is sourced with `</dev/null >/dev/null 2>&1` (csh: `< /dev/null >& /dev/null`), so scp, sftp, rsync and otsdaq keep their stdin |
| I2 | In-shell code is passive. Anything that can block runs in a helper under a timeout. Login never waits on a lock |
| I3 | The Kerberos critical section is one helper that ignores HUP, INT, QUIT and TSTP. Every call in it is bounded |
| I4 | Prompts come last. `ssh-add` at login is off |
| I5 | Releases are immutable. Activation is one atomic rename of `current`. Stub API 1 is frozen |
| I6 | sh/bash fragments are isolated: a missing one is skipped and a failing one does not stop the next. `exit` and `logout` are neutralised in both flavours (bash: shadow functions; POSIX sh: aliases). `set -e`/`-u`/`-f` are off while fragments run, and a newly set `-e -u -f -x -v` is reverted. The working directory is restored. **tcsh cannot isolate**: an error unwinds the whole csh startup (B.12), so the csh files are written and tested not to fail and helper output is checked before it is evaluated |
| I7 | One implementation. Code that changes the environment lives in POSIX-sh helpers that print `--sh` or `--csh` code to `eval`; one driver serves bash and sh (B.4) |
| I8 | Person-bound state is bound to the terminal: its tty and, where `/proc` tells it, its session (D23; 1.4) |

### B.2 Startup sequences

| Invocation | Files read | Phases |
|---|---|---|
| bash interactive login (ssh, `su -`, `bash -l`, tmux login panes) | /etc/profile → `.bash_profile` → `.bashrc` (→ /etc/bashrc) | ENV, INTERACTIVE, TAIL (login) |
| bash interactive non-login (VNC xterm, GNOME Terminal, nested `bash`) | `.bashrc` (→ /etc/bashrc) | ENV, INTERACTIVE, TAIL (non-login) |
| bash non-interactive (`ssh host cmd`, scp/sftp, rsync, otsdaq, DAQInterface) | `.bashrc` (bash's sshd rule on EL) | ENV, silent |
| bash non-interactive login (`bash -lc`, GNOME/xrdp session start) | `.bash_profile` → `.bashrc` | ENV, silent |
| sh login / an Xsession run by /bin/sh | /etc/profile → `.profile` | ENV (+INTERACTIVE+TAIL if interactive). On EL, `dash -l` never reaches `~/.profile`: `/etc/profile.d/lang.sh` has bash-only syntax and dash aborts there (E, A1) |
| sh interactive non-login | `$ENV` = `~/.mu2edaq/current/init/shrc.sh` | ENV, INTERACTIVE, TAIL. Read by `dash -i`, by `sh -i` on EL (bash, before it enters posix mode) and by `bash --posix -i` on bash 4 and later; macOS bash 3.2 `--posix -i` reads `~/.bashrc` instead (same result, sh flavour) |
| csh/tcsh, any invocation | /etc/csh.cshrc → `.cshrc` | ENV (builtins only). INTERACTIVE if `$?prompt` **and** a terminal on stdin (`-t 0`): tcsh also sets `prompt` when it reads commands from a pipe. TAIL here only if not `$?loginsh` |
| tcsh login | /etc/csh.cshrc, /etc/csh.login → `.cshrc` → `.login` | as above. `.login` re-applies the managed ENV fragments (idempotent; not `local/env.csh`, which already ran) and runs TAIL (login) in an interactive shell. Builds that read `.login` first are not supported (B.12) |
| logout | `.bash_logout` / `.logout` | `local/logout.*` only, and nothing while a kill switch is set. Never kdestroy |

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
Condensed from the delivered stub (A1); the real file checks one switch at a time with `if` blocks.
```bash
# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/
# shellcheck shell=sh
if [ -f /etc/bashrc ]; then                       # a caller's "set -eu" must survive /etc/bashrc
  case $- in *u*) set +u; . /etc/bashrc || :; set -u ;; *) . /etc/bashrc || : ;; esac
fi
if [ -z "${_mu2edaq_rc:-}" ] && [ -n "${HOME:-}" ]; then
  _mu2edaq_rc=1; _mu2edaq_safe=                   # first match wins: env > cmdline > file > host-file > no-runtime
  case ${MU2EDAQ_DOTFILES_DISABLE:-} in ''|0) ;; *) _mu2edaq_safe=env ;; esac
  [ -z "$_mu2edaq_safe" ] && case ${BASH_EXECUTION_STRING:-} in *MU2EDAQ_DOTFILES_DISABLE=1*) _mu2edaq_safe=cmdline ;; esac
  [ -z "$_mu2edaq_safe" ] && [ -e "$HOME/.mu2edaq/disable" ] && _mu2edaq_safe=file
  _mu2edaq_h=${HOSTNAME:-}; _mu2edaq_h=${_mu2edaq_h%%.*}
  [ -z "$_mu2edaq_safe" ] && [ -n "$_mu2edaq_h" ] && [ -e "$HOME/.mu2edaq/disable.$_mu2edaq_h" ] && _mu2edaq_safe=host-file
  _mu2edaq_e=$HOME/.mu2edaq/current/init/bash.sh
  [ -z "$_mu2edaq_safe" ] && { [ -f "$_mu2edaq_e" ] && [ -r "$_mu2edaq_e" ] || _mu2edaq_safe=no-runtime; }
  if [ -n "$_mu2edaq_safe" ]; then                # safe mode: PATH only, one line when interactive
    case :${PATH:-}: in *":$HOME/.local/bin:"*) ;; *) PATH=$HOME/.local/bin${PATH:+:$PATH} ;; esac
    for _mu2edaq_d in "$HOME/bin" "$HOME/.mu2edaq/current/bin"; do
      case :${PATH:-}: in *":$_mu2edaq_d:"*) ;; *) PATH=${PATH:+$PATH:}$_mu2edaq_d ;; esac; done; export PATH
    case $- in *i*) printf 'mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor\n' "$_mu2edaq_safe" >&2 ;; esac
  else                                            # "command ." : a syntax error cannot end dash or bash --posix
    case $- in *i*) command . "$_mu2edaq_e" || : ;;
               *)  command . "$_mu2edaq_e" </dev/null >/dev/null 2>&1 || : ;; esac
  fi
  unset _mu2edaq_rc _mu2edaq_safe _mu2edaq_h _mu2edaq_d _mu2edaq_e
fi
```
**Other stubs:**
- `.bash_profile`: `command . ~/.bashrc || :` when it is a readable regular file; otherwise the safe-mode PATH
  itself, with reason `no-bashrc`.
- `.profile`: under bash outside posix mode with no `~/.bash_profile` it hands over to `~/.bashrc`; otherwise the
  POSIX twin of `.bashrc` (entry `init/sh.sh`, after `_mu2edaq_login=1`). Under dash, which sets no `HOSTNAME`, the
  host for `disable.<host>` is read from `/proc/sys/kernel/hostname` with `read`. `init/sh.sh` exports `ENV`.
- `.bash_logout`: the kill switches, then `init/bash_logout.sh`, which only sources `local/logout.sh`.
- `.cshrc`:
  - uses only builtins and the idioms verified on tcsh 6.21, 6.22 and 6.24 (B.12);
  - guards on `$?_mu2edaq_rc`;
  - "interactive" is `$?prompt` and `-t 0`;
  - checks the kill switches with `-e "$home/.mu2edaq/disable"` and `-e "$home/.mu2edaq/disable.$HOST:ar"`
    (written `"$HOST:ar"`, never `$HOST:ar:q`);
  - in safe mode, edits `set path` and writes the safe-mode line with `>> /dev/stderr`, the latter only when
    interactive;
  - otherwise sources `init/csh.csh`, with `< /dev/null >& /dev/null` when not interactive;
  - then sets `_mu2edaq_csh_ok` (skipped, like the rest of the file, when the startup unwinds on an error).
- `.login`: if `$?_mu2edaq_csh_ok`, sources `init/login.csh` (with `< /dev/null >& /dev/null` when not interactive).
- `.logout`: if `$?_mu2edaq_csh_ok` and no kill switch is set at logout time, sources `init/logout.csh`.

### B.4 Driver sketch (`runtime/init/bash.sh.in`, the one driver for bash and sh)
A1 delivered **one** driver for bash and POSIX sh (I7). `init/bash.sh` is POSIX sh; what only bash can do sits in
`eval` strings and runs only in the **bash flavour** (bash outside posix mode, including bash started as `sh`,
which reads `~/.profile` and `$ENV` before it enters posix mode). The **sh flavour** serves dash and bash in posix
mode. `init/sh.sh` (from `.profile` and from `$ENV`'s `init/shrc.sh`) only sets `_mu2edaq_sh_done=1`, exports
`ENV=$HOME/.mu2edaq/current/init/shrc.sh` and sources `init/bash.sh`. Condensed from the delivered file:
```bash
[ -n "${_mu2edaq_drv:-}" ] && return 0              # a local file re-sourcing a login file changes nothing
_mu2edaq_drv=1; _mu2edaq_rt='@RT@'                  # _mu2edaq_rt before df_cfg_load (A0 hand-off 1.1)
_mu2edaq_bash=; [ -n "${BASH_VERSION:-}" ] && case :${SHELLOPTS:-}: in *:posix:*) ;; *) _mu2edaq_bash=1 ;; esac
command . "$_mu2edaq_rt/lib/core.sh" || :           # missing: safe-mode PATH, SAFE MODE (no-runtime), return
df_cfg_load env
_mu2edaq_guard_on       # remember $- and PWD; set +e +u +f; exit/logout: shadow functions (bash flavour) or
                        # aliases to _mu2edaq_noexit (sh flavour); interactive: trap ': mu2edaq-dotfiles login' INT
for _mu2edaq_f in "$_mu2edaq_rt"/sh.d/[01][0-9]-*.sh "$HOME/.mu2edaq/local/env.sh"; do
  _mu2edaq_pick "$_mu2edaq_f" || continue           # df_frag_pick: SKIP, the .bash twin -> $_df_frag
  command . "$_mu2edaq_cur" || :; _mu2edaq_after    # revert -e -u -f (-x -v if new), restore PWD/OLDPWD, trace
done
case $- in *i*) ;; *) _mu2edaq_guard_off; _mu2edaq_cleanup; return 0 ;; esac
df_cfg_load all; command . "$_mu2edaq_rt/INSTALLED.sh" || :
_mu2edaq_lg=0; [ "${_mu2edaq_login:-0}" = 1 ] && _mu2edaq_lg=1      # sh: from ~/.profile, never from $0
[ -n "$_mu2edaq_bash" ] && shopt -q login_shell && _mu2edaq_lg=1
for _mu2edaq_f in "$_mu2edaq_rt"/sh.d/[2-8][0-9]-*.sh "$HOME/.mu2edaq/local/interactive.sh"; do
  _mu2edaq_pick "$_mu2edaq_f" || continue; command . "$_mu2edaq_cur" || :; _mu2edaq_after
done
_mu2edaq_unshadow
_mu2edaq_s=sh; [ -n "$_mu2edaq_bash" ] && _mu2edaq_s=bash
[ -n "${_mu2edaq_tail_done:-}" ] || { _mu2edaq_tail_done=1        # still under the INT trap
  "$_mu2edaq_rt/libexec/mu2edaq-tail" --shell=$_mu2edaq_s --login=$_mu2edaq_lg || :; }
_mu2edaq_guard_off; _mu2edaq_cleanup                # restore the caller's options and INT trap
```
- The loops run at top level, not inside a function, so a `declare` in a fragment does not become local.
- The sh flavour **does** guard `exit` and `logout` (this section used to say that it "relies on the lint
  rules"): special builtins beat functions in POSIX shells, so it uses aliases to `_mu2edaq_noexit`, which stays
  defined after the login so that a function parsed with the alias still exits when called later. dash cannot save the previous INT
  trap without a fork; it gets the default back. Inside a sourced file `x=$(exit 3)` also gives status 0 (A1 open
  issue 8; harmless to the login, and the lint keeps `exit` out of the managed fragments).
- `init/csh.csh` (A2):
  - in interactive shells first evaluates `mu2edaq-dotenv --csh ~/.mu2edaq/dotfiles.env` (a fork is acceptable
    there) through `lib/evalcode.csh`, **before** `generated/env.csh`, so dotfiles.env wins over the generated
    defaults and reaches the ENV fragments; a non-interactive csh never reads dotfiles.env;
  - then `generated/env.csh`, `lib/knobs.csh`, the loop over `csh.d/[01][0123456789]-*.csh` and `local/env.csh`
    through `lib/frag.csh` (readable regular file, SKIP, TRACE, the `_mu2edaq_frag` breadcrumb), with `nonomatch`
    set and `noglob` unset for the glob only; the digit sets are spelled out (tcsh 6.21 matches `[2-8]` against `1`);
  - interactive only: `generated/config.csh`, `lib/knobs-interactive.csh`, `INSTALLED.csh`, the 20–89 fragments,
    `local/interactive.csh`, and the TAIL with `--login=0` when not `$?loginsh` (`init/login.csh` runs it with
    `--login=1`).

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
- **`40-tools`:** it exports `VAULT_ADDR`/`BAO_ADDR` (the Mu2e OpenBao) where they are unset, and
  mu2edaq-kerberos 1.3.0 ranks the environment above an identity set's pin, so `vault-client --org nova` and
  `get-kerberos-ticket --org nova` then go to the Mu2e server, not to ssivault. That is the intended default on the
  DAQ accounts; for NOvA pass `--addr https://ssivault.fnal.gov:8200`, or run
  `env -u VAULT_ADDR -u BAO_ADDR get-kerberos-ticket --org nova …` (A1 §1.6).
- **`80-host`:** `host.d/mu2e-dcs-01.{sh,csh}` gets `crv-poe`, `crv-cmd`, `crv-roc1` and `crv-roc2`, copied from the live `.aliases`.
- **The old `.aliases` file** is retired. Its contents move to `50-aliases`; no shell reads `~/.aliases` any more.
  Install backs it up on a first install and leaves it in place, and `status` and the report list the leftover
  under `W_LEGACY_FILES` (A4 §3.3; the MANIFEST integrity check does not look at it).

### B.6 The session helper
INTERFACES §10 gives the decision table. Sketch of the delivered order (A3; the helper's header has the exact
list):
```sh
exec 3>&1 1>&2; trap '' HUP INT QUIT TSTP; umask 077   # stdout (fd 3) = code only, all of it printed by finish
. "$RT/lib/common.sh"; . "$RT/lib/krb.sh"; . "$RT/lib/emit.sh"; df_load_config
T=$(tty 2>/dev/null) || T=notty                         # then stdin is only /dev/null
bind_identity                                           # IDENTITY_BIND=tty (tty + terminal session), also with KRB=off
[ "$KRB" = off ] && finish                              # so is "no klist on PATH"
uid=$(id -u) || { note "cannot determine the uid: Kerberos left unchanged"; finish; }
cc=${KRB5CCNAME:-}; cls=$(df_cc_class "$cc" "$uid")
[ "$T" != notty ] && [ "$T" = "${MU2EDAQ_KRB_TTY:-}" ] && [ "$cls" != shared ] && finish   # nested shell: keep
new=$(df_new_private_cc "$uid") || { note "no name for a private cache: Kerberos left unchanged"; finish; }
P=$(df_cc_principal "$cc"); df_is_person "$P" || P=     # the name above is secured BEFORE anything is destroyed
case "$cls:$P" in
  delegated:?*) [ "$IDENTITY_AUTO" = on ] && emit_identity "${P%@*}" krb5-login "$T"
                [ "$VAULT_LOGIN" = on ] && vault_spnego_login "$cc"       # BEFORE kdestroy
                KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q ;;
  delegated:)   ;;                                      # no person: left to sshd, which removes it at logout
  shared:?*)    [ "$KRB_PURGE_SHARED" != never ] && KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q ;;
  shared:)      [ "$KRB_PURGE_SHARED" = always ] && KRB5CCNAME=$cc df_timeout "$KRB_TIMEOUT" kdestroy -q ;;
  ours:?*|other:?*) [ "$IDENTITY_BIND" = tty ] || finish ;;   # inherited person cache: new private cache
  ours:|other:) finish ;;                               # never destroyed
esac
should_kinit && group_kinit "$new"     # delegated+person: unless KRB_GROUP_KINIT=never; else always, or login+--login
emit_export KRB5CCNAME "$new"; emit_export MU2EDAQ_KRB_CC "$new"; emit_export MU2EDAQ_KRB_TTY "$T"
emit_unset MU2EDAQ_KRB_PREV; emit_unset MU2EDAQ_IDENTITY_CC   # they name caches of the old context
finish                                                  # print the buffered code on fd 3; exit 0
```
Every identity path (the capture above, `mu2e-identity <user>`, `--krb`) goes through one function that exports
the four `GIT_AUTHOR_*`/`GIT_COMMITTER_*` variables together, and every path that drops a person unsets all four
(A3 R11): under `user.useConfigOnly` a partial identity fails every commit.

**Binding by terminal session** (1.4, review krb-identity-secrets-1). Every tty marker (`MU2EDAQ_PERSON_TTY`,
`MU2EDAQ_VAULT_TTY`, `MU2EDAQ_KRB_TTY`) is emitted together with `MU2EDAQ_TTY_SESSION=<sid>.<leader start time>`,
read from `/proc` with builtins. devpts hands out the lowest free `/dev/pts` number, so a tmux pane, a screen window
or a VNC xterm that inherits an old environment can get the same tty name as the terminal that set the identity;
`bind_identity` treats a marker of another session as another terminal and drops the person, the token and
`MU2EDAQ_KRB_PREV` (which can name a person's `--krb` TGT; it survives only when `MU2EDAQ_KRB_TTY` is this
terminal). Without `/proc` (macOS) and for markers of a release of contract <= 1.3 the tty name alone decides until
the next login.

**Logout** (1.4, krb-identity-secrets-4; D18 keeps its meaning for every other cache). `init/bash_logout.sh` and
`init/logout.csh`, only when `MU2EDAQ_IDENTITY_CC` is set, run `mu2edaq-identity --sh identity --logout $$` (no
output): when that shell leads its terminal session, the `--krb` cache bound to the terminal is destroyed, as
`mu2e-identity --clear` would; a nested shell's exit leaves it. The group cache is never destroyed. A `--krb` TGT
made in an interactive non-login shell (a VNC xterm started without `-ls`) runs no logout file (an EXIT trap would
override users' traps), so it outlives that shell; `status` counts a valid private cache that holds a person and that
no live process names (`/proc/*/environ`) in `W_STALE_CACHES`, and `doctor --clean-caches` removes it.

**`vault_spnego_login`:**
- Command: `curl -sS --fail --negotiate -u : --delegation none --connect-timeout 1 --max-time $VAULT_TIMEOUT -X POST $VAULT_ADDR/v1/$VAULT_AUTH_PATH`, using the person's cache.
- `client_token` is parsed out of the response with shell builtins, without a fork (A3 `df_vault_spnego`). The
  answer format of OpenBao 2.6.6 is still to be confirmed on the canary.
- It emits `VAULT_TOKEN`, `BAO_TOKEN` and `MU2EDAQ_VAULT_TTY`.
- Nothing is written to `~/.vault-token`, and the token never appears in argv.

**Changes to Kerberos behaviour.** These are documented, and every one can be reversed with a knob.
- Login shells put the group ticket in a private FILE cache, which survives ssh logout for tmux and nohup.
- A person's own `--krb` TGT does not survive the login shell of its terminal (above).
- Non-interactive shells never touch Kerberos.
- The uid is never hard-coded.

### B.7 Identity and credential commands
- **`mu2e-identity <user> [--krb]`** sets the person's git identity and ssh key for this shell only, bound to this
  terminal (tty and session, B.6). With `--krb` it also runs `kinit <user>@FNAL.GOV` into a new private cache, reading
  the password from `/dev/tty`; that TGT is destroyed when the login shell of the terminal exits (B.6, Logout).
  Switching to another person drops a Vault token this machinery obtained (`MU2EDAQ_VAULT_TTY` set): a token belongs
  to the person it was obtained for (1.4); an unmarked token the user exported stays.
- **`mu2e-identity --clear`** undoes it. If `--krb` created a cache, that cache is destroyed and `MU2EDAQ_KRB_PREV`
  is restored; a marked Vault token is dropped. With no argument the command behaves like `mu2e-whoami`.
- **`mu2e-krb <identity>|--group|--back|--list`**, for service identities. It calls mu2edaq-kerberos as
  `get-kerberos-ticket <id> --addr $VAULT_ADDR --kv-mount mu2edaq --base-path kerberos --no-auto-login --cache FILE:/tmp/krb5cc_<uid>_mu2e_<rand>`,
  then switches this shell to that cache. `--no-auto-login` stops vault_client from writing the shared `~/.vault-token`.
  `mu2e-krb --back` refuses, changing nothing, when `MU2EDAQ_KRB_PREV` belongs to another terminal
  (`MU2EDAQ_KRB_TTY`) or holds a person's ticket that is not this shell's bound identity (1.4: it may be another
  shifter's `--krb` TGT).
  It needs a Vault token and `get-kerberos-ticket` >= 1.3.0: 1.2.0's `--no-auto-login` does not stop the Kerberos
  auto-login and 1.2.0 ignores `BAO_TOKEN`. **mu2edaq-kerberos v1.3.0 is held** (C.3; INTERFACES §16), so until it is
  released `mu2e-krb` refuses with one line and changes nothing; nothing else depends on it.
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

  With `--sh`/`--csh` the report goes to stderr; without a mode (`mu2edaq-identity whoami | less`) to stdout.
- **Wiring** (A1, A2, A3). bash defines real functions (`30-identity.bash`, so `declare -F mu2e-identity` works for
  `setup-online.sh`). POSIX sh cannot name a function `mu2e-identity` (dash: "Bad function name"), so it defines
  the helper function `_mu2edaq_id` and aliases over it. Both evaluate the helper's code **whatever its status**
  and return the helper's status:
  `_mu2edaq_id() { _c=$("$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh "$@"); _s=$?; eval "$_c"; … }`;
  `mu2e-whoami` runs the helper without eval. csh defines aliases with `` eval "`…`" `` and `\!*`. All of them call
  through `current`, so shells that are days old survive release GC.

### B.8 Secrets
- **Precedence:** a value already in the environment wins, then Vault (only when `VAULT_SECRETS=on` and a token is
  present), then `secrets.env`.
- **`secrets.env` is parsed, never sourced.** It cannot execute code, behaves the same in csh, and a syntax error
  cannot break login.
- Secrets load in interactive shells only. Children inherit them through the `MU2EDAQ_SECRETS_LOADED` marker. A
  script can load them itself with `eval "$(~/.mu2edaq/current/libexec/mu2edaq-secrets --sh)"`.
- A value that csh cannot carry (`` ' ! \ ` $ `` or a newline) is dropped in csh with a note; a dropped Vault value is
  not replaced by the file's. A Vault that times out is not asked again in the same run (A3 §1.4).

### B.9 TAIL (`mu2edaq-tail`, bash)
The delivered order and texts (A5 §1.4). Every message goes to stderr, the prompt to `/dev/tty`; nothing is read
from stdin; every external call is bounded; no lock is taken; the exit status is 0.
1. **Banner** (login shells, `BANNER` knob):
   `mu2edaq-dotfiles <ver> | <acct>@<short> | person <p> (<src>)|none | krb5 <principal>|none|off | vault off|token|no-token`,
   for example `mu2edaq-dotfiles v1.4.2 | mu2eshift@mu2e-mgr-01 | person anorman (krb5-login) | krb5 mu2eshift/… | vault off`.
   The principal comes from a `klist` bounded to 2 s; control characters are shown as `?`.
2. **Lock state.** If the install lock is held, print `install in progress by <who>@<host>` and skip the integrity
   check and the prompt. If the lock is stale, print `previous install interrupted; run mu2edaq-dotfiles repair`.
   A lock whose owner file says `cmd=mu2edaq-update-check` only blocks the prompt.
3. **Integrity**, via `mu2edaq-integrity` bounded to 10 s.
   - Login shells, the first time drift is shown **in this terminal session**: the full list, then
     `Restore: mu2edaq-dotfiles repair (local copies are backed up) / local changes belong in ~/.mu2edaq/local/`.
     `state/tty/<shorthost>.<tty>` remembers the session id, which comes from `/proc`; without `/proc` every login
     shell shows the full list. PID reuse of a session leader on the same tty and host could suppress one full list.
   - Otherwise one line: `<n> managed file(s) differ from release <ver> (mu2edaq-dotfiles verify)`.
   - Any exit 4 of the helper prints `manifest missing: run mu2edaq-dotfiles repair`.
4. **Update notice**, based on `state/latest`.
   - `ok-verified` and newer than the installed version: `<tag> is available (signature verified): mu2edaq-dotfiles
     update --to <tag>` unless snoozed, or the prompt (step 6).
   - Without the clone (also `error:no-clone`): `<tag> is available, but the clone ~/.mu2edaq/bootstrap is missing:
     run mu2edaq-dotfiles repair`, in every interactive shell (B.11).
   - `rejected:<reason>`: `SECURITY: release tag <tag> was rejected (<reason>) and is not offered; tell the DAQ
     experts`, on login shells only. Never a prompt.
5. **Spawn the check if it is due** (INTERFACES §9.3: 24 h after a success, 4 h after an error, or a checked-epoch more
   than 300 s in the future). Epochs are read from the file contents, never from mtimes.
   `(setsid "$RT/libexec/mu2edaq-update-check" </dev/null >/dev/null 2>&1 &)`, without `setsid` where it is missing.
6. **Prompt, always last.** All of these must hold:
   - a TTY on stdin and stdout, `TERM` set and not `dumb`, no `INSIDE_EMACS`, no `MU2EDAQ_DOTFILES_NO_PROMPT`
     (INTERFACES §5);
   - mode is `prompt`, the install lock is free, and the clone is present;
   - this version is not snoozed.

   It runs `read -r -t PROMPT_TIMEOUT … </dev/tty` with the text
   `mu2edaq-dotfiles: install v1.4.3 now? (signature verified; 1 locally modified file(s) will be backed up) [y/N]`.
   - `y`, `Y`, `yes`, `Yes` or `YES` runs `~/.mu2edaq/current/bin/mu2edaq-dotfiles update --to v1.4.3 --from-prompt`
     in the foreground with the terminal, which verifies everything again. Exit 0: the user is told to start a new
     shell; any other status is reported. Nothing is snoozed after a "y".
   - Anything else, a timeout, EOF or Ctrl-C writes `state/update-snooze` for `SNOOZE_H` hours. A snooze covers its
     tag and older ones; a newer candidate ignores it. Ctrl-\ and Ctrl-Z are ignored while the question is open.
   - Measured signal behaviour shaped this (bash 3.2, pty): a trap that fires during `read` in the same process is
     deferred until the read times out, so the question is printed and read by a command-substitution child that
     first runs `trap - INT`, and the parent's INT trap snoozes and returns. Ctrl-C then acts at once in bash, dash
     and tcsh callers.

### B.10 Background update check (`mu2edaq-update-check`)
- **Mode and lock.** With `UPDATE_MODE=off` it returns at once unless `--force` (no lock taken, nothing written).
  Otherwise it takes `check.lock` without waiting (busy: exit 3, nothing written) and re-checks that a check is due
  (skipped with `--force`). It ignores SIGHUP, runs from `/`, and releases its locks on EXIT, INT and TERM.
- **git isolation** is `df_git` (INTERFACES §11): no system or global config, no prompts or askpass, no hooks,
  fsmonitor, ext transport, auto gc or credential helpers, ssh in BatchMode, the repository-redirecting `GIT_*`
  variables unset.
- **Candidates.** `git ls-remote --tags $UPDATE_REMOTE 'refs/tags/v*'` bounded by `DF_NET_TIMEOUT` (30 s). Keep only
  strict `v` tags that have a `^{}` line (annotated) and are newer than the installed version (compared numerically;
  a `dev-<sha7>` install counts as `v0.0.0`: INTERFACES §17 OD-5).
- **Pre-verification.** If `install.lock` can be taken without waiting, fetch (`+refs/tags/T:refs/tags/T`,
  `--no-tags`) and verify up to 3 candidates, newest first; the first that verifies is the result, otherwise the
  newest rejection; an environment reason (INTERFACES §11) stops the check as `error:<reason>`. If `install.lock` is
  busy, the newest candidate is recorded `ok-unverified`, which produces no prompt. While it pre-verifies, the
  check holds `install.lock` (owner `cmd=mu2edaq-update-check`), so an install started then exits 3.
- **Result.** `state/latest` is written atomically (INTERFACES §9.3 has the vocabularies).
- **GnuPG locks.** On an NFS home a gpg killed on one host can leave a keyring lock that gpg on another host waits
  for; checks from there end as `error:timeout` until a check runs on the first host (INTERFACES §17 OD-6).

### B.11 Failure behaviour
| Failure | Non-interactive | Interactive |
|---|---|---|
| `current` missing or dangling | safe mode, silent | safe mode + one line |
| `lib/core.sh` missing in the release | safe-mode PATH, silent | safe mode (`no-runtime`) + one line |
| fragment missing | skipped | skipped; integrity reports it *missing* |
| sh/bash fragment syntax or runtime error | output discarded; next fragment runs (`command .`: dash and `bash --posix` survive) | error shown; next fragment runs |
| `exit` / `logout` in a fragment or local file (sh/bash, both flavours) | ignored | ignored + warning |
| leaked `set -e`, `-u`, `-f` (or a new `-x`/`-v`) | reverted | reverted + warning |
| Ctrl-C during the login (sh/bash) | n/a | stops the running command; the login completes (driver INT trap) |
| generated config missing | built-in defaults | defaults + integrity notice |
| MANIFEST missing or corrupt | n/a | "manifest missing: run mu2edaq-dotfiles repair" |
| clone missing | n/a | login unaffected; the update notice becomes "the clone ~/.mu2edaq/bootstrap is missing: run mu2edaq-dotfiles repair" |
| GitHub unreachable | n/a | the check fails silently, retries every 4 h, and doctor reports it |
| KDC down / keytab missing | n/a | kinit bounded at 5 s, one warning, the private cache stays empty |
| sssd-kcm hung | n/a | cache- and keytab-only calls bounded by `min(KRB_TIMEOUT, 2)` s: about 2 s per login in the default configuration (one bounded `kdestroy`); a cache whose principal cannot be read in time is not destroyed (1.4) |
| `set -e`/`-u` or `${VAR?}` inside a local drop-in (sh/bash) | a failure inside that file is **not contained**: it can end the command list of a script that sources `~/.bashrc`/`~/.profile` (nounset in bash; errexit in dash and bash 3.2) | the same; doctor names such files (INTERFACES 4, 1.4) |
| Vault down or not configured | n/a | no token (one line if login is enabled); secrets fall back to `secrets.env` |
| `mu2edaq-session` crashes or times out | n/a | environment unchanged (sh: its code is evaluated only on exit 0; csh: `lib/evalcode.csh` refuses a truncated output); the person's TGT stays in sshd's cache (as with no dotfiles); the banner says so |
| a helper prints something that is not csh code | n/a | nothing of it is evaluated; one line "`<helper>` printed something that is not csh code; ignored"; the startup continues |
| gh, bao or gpg missing | n/a | nothing at login; doctor reports it; install refuses to run without gpg (unless dev) |
| install lock held or interrupted | n/a | integrity skipped; one line naming the owner, or "run repair" |
| error in a csh file (fragment, local file, eval) | **the rest of the csh startup is aborted** (every enclosing `source` unwinds, `~/.login` included); silent; the command still runs | error shown; the rest of the startup and the TAIL are skipped; `echo $_mu2edaq_frag` names the file; the shell works. `_mu2edaq_rc` stays set, so `source ~/.cshrc` needs `unset _mu2edaq_rc` (a new shell is the remedy) |

**Recovery, in order of escalation:**
1. `ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'` (works from every login shell; the
   older `'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'` is `Command not found` in tcsh; C-3)
2. `touch ~/.mu2edaq/disable`, or `mu2edaq-dotfiles rollback`
3. `~/.mu2edaq/current/bin/mu2edaq-dotfiles repair`, or, when `current` is missing or dangling, the same tool of an
   installed release, `~/.mu2edaq/releases/<id>/bin/mu2edaq-dotfiles repair`. Never the clone's
   `~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles`: the clone's work tree is not verified code, whereas a release
   is `git archive` of a verified commit, integrity-checked at every login (1.4, installer-trust-5). A clone that
   repair re-creates is checked out only at the installed commit, after the installed verifier accepted the
   installed tag; otherwise it is left without a checkout (exit 6, or 4 for an environment failure).

### B.12 csh/tcsh and AlmaLinux 10
**tcsh**, as verified with tcsh 6.21, 6.22 and 6.24 (A2 `test_A2_tcsh_facts.py` pins each fact):
- `.cshrc` is read by every csh invocation, so its non-interactive path must use builtins only.
- **"Interactive" is `$?prompt` and `-t 0`.** tcsh sets `prompt` whenever it reads commands from stdin, also from a
  pipe (`echo cmd | ssh host` into a tcsh login shell, `tcsh < script`, `tcsh -i` over pipes); such a shell must
  stay on the silent, fork-free path. `-t 0` is a builtin file test (no fork). The stubs redirect stdin to
  `/dev/null` exactly when they decide "not interactive", so the drivers' own test agrees.
- A `~/.tcshrc` shadows `.cshrc`; the integrity check and `doctor` flag it.
- Login order is `/etc/csh.cshrc`, `/etc/csh.login`, `.cshrc`, `.login`. `.login` re-applies the managed ENV
  fragments, for system files that change the path between `.cshrc` and `.login`. Builds that read `.login`
  **before** `.cshrc` are **not supported**: there `.login` sees no `_mu2edaq_csh_ok` and login shells get no TAIL
  (A2 §4). EL9, EL10 and macOS read `.cshrc` first. A csh that is not tcsh is not supported either.
- **An error is not contained** (this section used to say "an error aborts only the file being sourced"; A2 §2.4,
  R1). An error in any sourced file (undefined variable, unmatched quote, `source` of a missing file, a bad `eval`)
  unwinds **every** enclosing `source` up to the startup reader: the rest of `~/.cshrc` and all of `~/.login` are
  skipped. Non-interactive shells stay silent (the stub's redirect also silences the message) and their command
  still runs; interactive shells show the error and skip the rest of the startup, the TAIL included.
  `_mu2edaq_frag` stays set and names the failing file, and `_mu2edaq_rc` stays set in that shell.
- `exit` in a sourced file ends only that file, so it cannot end a login shell; there is no exit shadowing in csh.
- Undefined variables are fatal. `if ($?FOO && "$FOO" != "")` errors and aborts the line, so use nested `if`s.
  A one-line `if (cond) cmd` expands the whole line before testing, so every guarded reference needs a block `if`.
  Use `$home`, `$user` and `"$HOST:ar"` (the short hostname). Test emptiness with `$%VAR`: `"$VAR"` aborts tcsh when
  the value holds a newline, so environment values are used through `:q`, and colon lists are split with `noglob`
  set for the split statements only.
- tcsh 6.21 applies `:r` only once in `$HOST:ar:q`, so never write `:ar:q`; `generated/hostgroups.csh` still does
  (A2 R3; harmless on 6.22/6.24 and hidden by the trailing `*` of today's patterns).
- tcsh 6.21 matches the bracket range `[2-8]` against `1`: glob digit sets are spelled out.
- `=~` patterns glob even when quoted (also with `:q`).
- `$var:` is parsed as a modifier ("Bad : modifier"), so always write `${var}`.
- `source f >& /dev/null` silences the sourced file. `> /dev/stderr` fails under `noclobber` (and truncates a log
  file), so messages use `>> /dev/stderr`.
- History substitution applies to files an interactive tcsh sources: no `!` before a word.
- tcsh closes descriptors 3 and above at startup, so helpers must return their code on stdout only.
- Consume helper output as `eval "`helper --csh`"`, one statement per line, each ending in `;`. The quotes keep
  spaces. At startup it goes through `lib/evalcode.csh`, which evaluates nothing unless every non-empty line ends
  in `;`, because an eval error would unwind the whole startup.
- tcsh substitutes variables for a whole eval'ed line before running any of it (`eval "set X=1; echo $X"` fails),
  so code that tests a variable it sets defers the test into an inner `eval` (A3 §1.5).
- Glob loops need `set nonomatch` saved and restored.
- tcsh has no `read -t`, so prompts go through the bash tail.
- tcsh has no fork-free way to read a file, so a non-interactive csh never reads `dotfiles.env` (INTERFACES §5).

**AlmaLinux 10:**
- GNOME on Wayland, xrdp and Xsession start through a non-interactive login shell, or source `.profile` with /bin/sh.
  Both must stay silent, and the ENV-only path guarantees that.
- sssd-kcm may make `KCM:` the default cache. It is classified as shared; our private caches are always `FILE:`.
- Do not touch `PROMPT_COMMAND`, which VTE sets.
- gnupg 2.4: no keyboxd. A `common.conf` holding only a comment keeps it off (A5).

**EL9 and EL10, measured by the streams:**
- `dash -l` never reaches `~/.profile`: `/etc/profile.d/lang.sh` has bash-only syntax and dash aborts there (E, A1).
- bash run by sshd sources `~/.bashrc` when `SSH_CLIENT` is set (EL, Debian and the macOS build) (E).
- OpenSSH 9.9 and later print "Pseudo-terminal will not be allocated" on stderr for `ssh -G` without a command, so
  every `ssh -G` check runs `ssh -G -T -F … <dest> true </dev/null` (A4, A6; INTERFACES §13).
- With `trust-model always`, gpg never creates `trustdb.gpg`, and importing a revocation certificate then fails;
  `df_gnupg_init` creates it once (A5; INTERFACES §11).

### B.13 Performance budget
- Interactive login target: under 150 ms. Non-interactive: about 0 ms.
- Fork-free ENV path: 1–3 ms. **Measured:** sh/bash stub + driver + ENV fragments 2.1–2.8 ms in-shell (bash 5,
  EL9/EL10 containers, median of 41); EL's own `/etc/bashrc` adds 17–30 ms, as it does today (A1). **csh misses the
  target:** about 4.5 ms per non-interactive tcsh on EL9/EL10 and 10 ms on macOS 6.21, because tcsh parses every
  line, comments included (about 6 µs a line); not re-measured after A2's last session and not pinned by a test (A2
  §2.8).
- Interactive fragments: 3–6 ms.
- Session helper: 25–60 ms, dominated by the KDC.
- Tail (sha256 of about 60 files over NFS): 10–25 ms. **Measured** in the alma9 container with a 26-line MANIFEST
  (local disk): `mu2edaq-integrity` 9 ms, tail 22 ms non-login and 32 ms for a login with banner (A5 §1.5).
- **A hung sssd-kcm costs about 2 s** per interactive login in the default configuration (1.4,
  performance-failure-modes-1): the calls that only touch a cache or a keytab (`klist`, `klist -k`, `kdestroy`, the
  banner's `klist`) are bounded by `min(KRB_TIMEOUT, 2)` s, the `klist` is skipped where its answer is unused (a
  shared cache with `KRB_PURGE_SHARED` other than `person`), and a cache whose principal cannot be read in time is
  not destroyed, so one bounded `kdestroy` remains. Before 1.4 it cost `2 x KRB_TIMEOUT` (10 s). The 2 s bound needs
  GNU `timeout(1)` (EL); macOS's fallback timer cannot end a child that keeps the pipe open.
- Vault login adds 30–150 ms, which is why it ships off.
- Measure with `doctor --timing`, which runs a per-fragment trace using `$EPOCHREALTIME` (bash 5; other shells and
  csh print the labels without times), and end to end with `tests/fixtures/X/measure_login.py`.

**Measured end to end** (stream X, then R-FIX; contract 1.4). `python3 tests/fixtures/X/measure_login.py --runs 21
--json` inside the test images (`docker run --rm --init --network none`, user `dfbuild`): a REAL dev install of the
tree with the real helpers, the Kerberos calls answered by the shims (no KDC), a one-line `secrets.env` (as the live
accounts have, so `70-secrets` runs). "Added" = managed minus a home whose only login file is a `.bashrc` that
sources `/etc/bashrc`; median of 21, total in brackets; aarch64 containers on Apple silicon (the DAQ hosts are
x86_64). "Before" = `a1c4f9e` (X), "after" = `1c2fb33` (R-FIX):

| Invocation | alma9 before | alma9 after | alma10 before | alma10 after |
|---|---|---|---|---|
| bash login, interactive (pty) | +105.1 ms (121.7) | **+82.6 ms** (98.8) | +108.1 ms (124.3) | **+81.5 ms** (97.9) |
| bash non-login, interactive | +81.0 (93.7) | **+54.5** (67.1) | +82.6 (95.6) | **+53.7** (66.7) |
| tcsh login, interactive | +125.3 (147.0) | **+99.7** (121.3) | +132.0 (156.3) | **+99.0** (123.6) |
| tcsh non-login, interactive | +94.9 (115.0) | **+64.4** (84.4) | +97.3 (118.9) | **+65.9** (87.6) |
| `bash -c true` as sshd starts it | +2.3 | +2.2 | +2.8 | +2.5 |
| `bash -l -c true` | +2.2 | +1.8 | +2.5 | +2.6 |
| `sh -l -c true` | +3.5 | +2.8 | +2.2 | +2.4 |
| `tcsh -c true` | +4.8 | +5.1 | +4.9 | +5.6 |

The R-FIX savings (fewer forks in the session helper and the tail: no `df_timeout` around `id -u`, `id -un` only
for the group kinit, `/proc/uptime` instead of a `$(df_now)` fork in `df_timeout`, no `$(df_rt)` when `DF_RT` is
set, the tail's `printf '%(%s)T'` and in-place banner fields, a linear MANIFEST check) make interactive shells 22-33
ms cheaper; non-interactive shells are unchanged within the run-to-run spread (5-8 ms). With a real KDC (25-60 ms
for the group kinit of a login shell) a bash login lands at about 110-145 ms and a tcsh login at about 125-160 ms:
inside the 150 ms target except tcsh with a slow KDC; gate G2's limit is 250 ms at p95. The session helper and the
tail's integrity hashing remain the largest costs; the fragments themselves cost about 5 ms.

**The man pages in the release (contract 1.5, BS-003)** add 42 files (about 240 KB) to the MANIFEST, which the tail
hashes at every interactive login. Measured with the same tool on the same tree with and without `man/` (alma9,
21 runs, 2026-12-09): bash login +90.1 against +82.3 ms (+7.8), tcsh login +111.5 against +102.7 ms (+8.8), the
non-login interactive shells +1 to +3 ms, the non-interactive shells unchanged (they never run the integrity
check); local disk in the container, so NFS homes will pay more per file. With a real KDC a bash login then lands
at about 115-150 ms and a tcsh login at about 135-170 ms. If the canaries show the login over budget, the cheapest
lever is to leave `man/` out of the login-time scan while `verify` and `status` keep checking it, which needs a
contract change of the one integrity rule set (INTERFACES 9.1, OD-3).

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
14. **Integration** (A1-C4; open). Every runtime stream tested against stand-ins of the others' helpers. Still to
    do: one interactive login per shell (bash, sh, tcsh) through `run_pty` with the real `mu2edaq-session` (harness
    Kerberos shims, `SHIM_KRB5_ROOT`) and the real `mu2edaq-tail` (`MU2EDAQ_DOTFILES_NO_PROMPT`), checking that each
    helper's `--csh` output passes `lib/evalcode.csh`; then `install --dry-run --source . --json` of the real tree
    (which also runs A6's expectation rows for the host's class); then the canary on a real terminal.

### B.15 Runtime risks
| Risk | Mitigation |
|---|---|
| A broken non-interactive path takes out scp, sftp, otsdaq and every `ssh cmd`, which locks people out | ENV path uses builtins only; tests 1–3; install-time smoke test on the target host; canaries; frozen stubs; out-of-band disable; root `disable` path |
| An interactive error, or `exit` or `set -e` in a local file, logs people out | Fragment isolation (sh/bash) and safe mode. tcsh cannot isolate, but an error there only ends the csh startup and `exit` only ends the sourced file, so the shell stays usable (B.12). Limit (1.4): the guards revert `set -e`/`-u` only after the file returns, so a failure inside a local file that turned them on (or uses `${VAR?}`) is not contained; no in-process form contains it, scanning local files at every start would change their meaning, so doctor names such files instead (INTERFACES 4) |
| Logins hang (KDC, Vault, NFS, locks) | Timeouts everywhere; the update check is detached; login never takes a lock |
| Concurrent or interrupted installs on an NFS home | mkdir lock with lost-reply handling; immutable releases; atomic `current`; `repair` |
| Stub and runtime out of step on another host's NFS cache | Stub API frozen; old releases kept at least 7 days |
| Kerberos behaviour changes | Documented, with reversing knobs; doctor reports cache counts |
| Identity misattributed through inherited environment | Binding to the terminal: the tty and its session (`MU2EDAQ_TTY_SESSION`, 1.4), so a tmux pane, screen window or VNC xterm on a reused `/dev/pts` number drops it; `mu2e-krb --back` refuses another terminal's or another person's cache; the identity's source shown in the banner and in `mu2e-whoami` |
| Shared credential stores (gh `hosts.yml`, `~/.vault-token`, agents) | Doctor warnings; no `ssh-add`; `--no-auto-login` |
| Supply chain (public repo, login prompt) | Human confirmation; GPG with pinned fingerprints; tag-name and VERSION checks; isolated git config (`df_git`); the release is built from `git archive` of exactly the commit the verifier named, never from the clone's work tree, and a tag that moved during the verification installs nothing (1.4). Decided (INTERFACES §17.1): where a release is installed, deploy runs the installed release's tool against the candidate and a first install refuses a dirty clone (OD-2); the pinned list is `trust-pinned` ∪ `--trust-fingerprint`, never the candidate clone's list (OD-1). Recovery runs from an installed release, never from the clone (B.11) |
| Suite tagger adds `v` tags | Unsigned tags are rejected; VERSION mismatch is rejected; repo excluded from `mu2edaq-tag-release.sh` |
| Pinned key expires | Releases ship the refreshed public key (extend the expiry, or rotate through a release that adds the new key, OPERATIONS 4.2); `mu2edaq-dotfiles doctor` notes a pinned key (primary or signing subkey) that expires within 30 days or has expired, read with `gpg --show-keys` in a throwaway GnuPG home (1.4, installer-trust-9); out-of-band `--trust-fingerprint` for an account that missed it. **Captain's decision (2026-12-09):** the expiry warning is a **doctor note only**: no C.2 issue code (no `W_TRUST_KEY_EXPIRING`), nothing at login and nothing in the report, and no change to the schemas or the rules table. An expired key that is still pinned stays a **trust rejection** (`rejected:expired-key`, the SECURITY notice at login, `E_TRUST`), not a maintenance error: the signature time is chosen by the signer, so after the expiry a signature by that key cannot be told from a backdated one; the expiry is a security boundary, and the verifier's rules (INTERFACES 11 rule 4) do not weaken with age. The key expires on 2030-04-09; the refreshed key ships well before |
| `user.useConfigOnly` breaks automation that commits as a group account | Audit at gate G1. An exception in `account.d` cannot help: `account.d` runs in the INTERACTIVE phase, which cron, `ssh host cmd` and otsdaq never reach. The options are a `[user]` in that account's `~/.gitconfig.local`, or `GIT_AUTHOR_*`/`GIT_COMMITTER_*` set by the automation itself; the `c` alias refuses without the variables either way (A6-C6; decision open: INTERFACES §17 OD-8) |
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
- **Target rate limit (live, 2026-12-09).** mu2e-mgr-01 limits *new* ssh connections per source address: about four
  within seconds through mu2egateway01 (a probe and three account sessions) and every later connection from the
  gateway was refused on the gateway-to-mgr-01 leg for 50-60 s. The throttled source is the shared gateway, so a
  burst blocks every user's new connections into the host. The tools therefore pace new connections per target
  host (3 per 60 s by default), treat a refusal after an accepted connection as `throttled` (retried after 65 s,
  at most twice), and use one root session per host for all accounts on mgr and mc1-worker (INTERFACES 14.4, 17.1).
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
`uninstall`, `disable` / `enable`, `ingest RUN_DIR` and `show-run ID`. The interface (exit codes, target statuses,
deploy-local codes, settings, run directory, journal) is INTERFACES §14.4.

**Options:**
- Target selection: `--hosts`, `--groups`, `--host-class`, `--accounts` / `--all-accounts`, `--targets acct@host`,
  `--exclude-hosts` / `--exclude-accounts`, `--local`, `--local-accounts` (as root on this host). `--local` accepts
  only an account of `config/accounts.yaml`, never root (exit 64). A local run records its host and uid; `rollback`,
  `--resume` and `ingest` of it refuse (exit 3) on another host, or for `--local` as another uid, unless
  `--allow-other-host` (a home both hosts share) (1.4, fleet-tools-4/-6).
- Access: `--access auto|login|root`, `--jump-user`, `--connect-timeout`, `--command-timeout`.
- Concurrency: `--parallel 12`, `--per-jump 4` (refused above 8), `--per-host 2`.
- Release: `--version`, `--transport auto|git|bundle`, `--on-drift abort`.
- Run control: `--dry-run`, `--yes`, `--wave`, `--resume`, `--json`, `--print-commands`; `canary --resume ID
  --decision go|no-go|rollback`; `uninstall --restore latest|<UTC>`; `disable|enable --host-only`.
- Configuration: `--config`, `--inventory`, `--inventory-override`, `--env-file`, `--show-config`; deploy-only
  `--checkout`, `--runs-dir` (with `lock_retries` and `lock_retry_delay`, environment and `.env` only, never in the
  shared `fleet.yaml`).

**Precedence:** command line > `MU2EDAQ_DOTFILES_*` environment variables > `.env` (repo root, then
`~/.config/mu2edaq/bootstrap/.env`) > YAML (`--config`, then `~/.config/mu2edaq/bootstrap/fleet.yaml` over the repo's
`config/fleet.yaml`) > defaults.

**Inventory search order:** `--inventory`, then `$MU2EDAQ_DOTFILES_INVENTORY`, then `../mu2edaq-cluster-tools/config/mu2e_daq.yaml`,
then `~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml`. `config/inventory-overrides.yaml` is applied on top
and adds g2gateway01/02.

**Access modes:**
- **auto:** each host class has an order in `fleet.yaml`: `[root, login]` for mgr and mc1-worker (user decision
  2026-12-09: one root session per host and step runs every account through `runuser`, one connection instead of
  one per account) and `[login]` for everything else.
- **Fallback** to the next mode happens only on `auth_denied` (or the reserved 103/104 on the root path), never on
  a timeout, a refusal, a dead jump or a throttled session. The path that was used is recorded.
- **Pacing** (1.6): at most `connect_rate_per_host` new connections per host per `connect_rate_window_s`, over the
  whole run; a refusal by a host that accepted a connection earlier is `throttled` and retried after
  `throttle_backoff_s`, at most `throttle_retries` times (INTERFACES 14.4).
- **Pacing across runs** (1.7): the window lives in a per-account state file (`pacing_state`) that every run of
  either tool reads and claims its starts in under a lock, because a per-source limit counts every run from that
  source; a session through a jump host counts on the jump host too unless a live ControlMaster carries the hop;
  a connect timeout on a host (or its jump host) that accepted a connection within the window is `throttled` like
  a refusal (a limit that drops). Direct sessions never use a ControlMaster (`-o ControlPath=none`): a master
  client reports nothing when its master dies, which hid the reason of the S-07 failure (INTERFACES 14.3, 16).

**Steps:**
1. **Preflight.**
   - `klist -s`, and at least 60 minutes of ticket lifetime left.
   - Resolve the version with `git ls-remote --tags <url> 'refs/tags/v*'`, keeping strict tags only and recording
     the peeled commit. The local checkout's tag must point at the same commit (`E_TAG_MISMATCH`).
   - Trust: the checkout's `config/release-signers.fpr` (40-hex lines, at least one; else `E_TRUST`), each passed as
     `--trust-fingerprint`.
   - Build the payloads from `git archive <tag> VERSION runtime home ssh config keys` (deterministic gzip); the bundle
     tree adds `bundle/mu2edaq-bootstrap.bundle` with every strict tag. `--transport auto` uses the bundle for a host
     whose probe could not `git ls-remote` the repository.
   - Create `runs/<id>/` (mode 700; INTERFACES §14.4 lists its files). A failed preflight exits 3 before a run exists;
     with `--print-commands` a missing ticket is only a warning and `commands.sh` checks again.
2. **Discovery (read-only).**
   - One session per host, as `probe_accounts: [mu2edaq, mu2eshift]`, then root, then login as each remaining
     account; each later attempt only after `auth_denied` (or the reserved 103/104 on the root path).
   - The probe reports OS, kernel, SELinux, the Puppet agent, tool versions, the default ccache type, a `noexec`
     `/tmp` and whether the repository is reachable.
   - For each account it reports: `getent`, the home directory, `stat`, `findmnt -no SOURCE,FSTYPE,TARGET -T home`
     (after a `stat`, to trigger the automount) and the active sessions; only the account's own view reads inside
     its home (`home-id`, installed version, lock, kill switches, clone, legacy rc files).
   - Checking existence first means fewer failed logins.
3. **Plan.**
   - A target is in scope only if its account exists and its home exists. A missing account or home is `absent`
     (info), or `skipped` (run exit 1) when `expected_on` covers that host's class; the report keeps
     `I_ACCOUNT_ABSENT` at info there (INTERFACES §17 OD-12).
   - **Probe trust** (1.4, fleet-tools-5). For an account that `expected_on` covers on the host's class, absence is
     trusted only from its own view or the root path: a probe account's login session that says it is absent does
     not take it out of scope (blocked `E_UNREACHABLE`, so a probe account cannot hide an expected account from a
     wave). Home path, inode and filesystem of other accounts still come from the probe's view in login mode; member
     verification after an install catches a wrong grouping, and a forged view can at worst make deploy install on
     another member of the same account's home.
   - A target is blocked when: the home is not owned by the account or not writable, the shell is `nologin`, git is
     missing, there is no access path, the installed version is newer than the target (`E_DOWNGRADE`: use rollback),
     the lock is stale (`E_LOCK_STALE`: deploy never breaks a lock, an operator looks first), or the lock stays held
     after `lock_retries` re-checks `lock_retry_delay` apart (`E_LOCK_HELD`).
   - The plan table is printed. Without `--yes`, the operator must confirm.
4. **Execute.** Domains run in parallel, each domain one step at a time.
   - (a) Pre-state on the primary: a staged `status --json`. Already at the target version with no drift means
     nothing to do (`current`). Drift together with `--on-drift abort` blocks the target. `update` skips homes
     without an install (`W_NOT_INSTALLED`). When the primary's pre-state session fails, the next candidate takes over.
   - (b) As the account, in the access mode that answered the pre-state:
     - Git transport: clone or fetch `~/.mu2edaq/bootstrap` (only the tag), `checkout --detach` at the tag, and
       require that HEAD equals the expected commit (else `E_TAG_MISMATCH`). A `bootstrap` that is not a work tree is
       moved aside to `bootstrap.broken.<UTC>`, never deleted.
     - Bundle transport: build the clone from the shipped bundle, then point origin back at GitHub.
     - Then, where the home holds a complete release (`current`, else the newest complete release), **that
       release's** `bin/mu2edaq-dotfiles install --source ~/.mu2edaq/bootstrap --version V --yes --json --on-drift P
       --deploy-run ID [--host-class C] [--allow-downgrade]`: an already verified verifier checks the candidate
       against `state/trust-pinned` (`--trust-fingerprint <pinned>…` only for an account without a pinned list).
       Without any release (first install), the clone's own
       `~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install ... --trust-fingerprint <pinned>…`, and only from a
       clean work tree (else exit 4, `E_CLONE_BROKEN`). Decided as OD-2 (INTERFACES §17.1); the session JSON names
       the `installer` (`installed`/`candidate`).
   - (c) Verify the primary: the same session returns the post-state status and the installed `verify --json`.
   - (d) Verify every other member host of the domain (`verify.sh`): the staged `status`, the same `home-id` and
     `release_id` as the primary, and the non-interactive shells as sshd and scp start them (`bash -c true` with
     `SSH_CLIENT` set, `bash -l -c true`, `sh -l -c true`, `tcsh -c true`), which must exit 0 with zero bytes
     (`E_RC_SYNTAX`). A member that does not see the marker is split into its own domain and installed, at most 3
     rounds, then `W_HOME_ID_CONFLICT`.
   - (e) Every step goes to the journal.
   - **Session outcome** (1.4, fleet-tools-2). A session that ended without its frame counts as never started
     (`blocked`) only when ssh never got there: reach `auth_denied`, `dns`, `refused`, `unreachable`, `jump_down`, or
     a connect or banner timeout. Any other loss (a local timeout, an ssh error after the payload was sent) may have
     run the account script: the target is `failed`, and for install, uninstall and rollback the code is
     `E_OUTCOME_UNKNOWN`; its pre-state is journaled and `rollback --run` undoes such an install. Deploy does not run
     an extra status round to learn the state (`deploy verify` shows it). The remote account script is bounded by
     `account_timeout = kind_timeout - (10 + 2 x connect_timeout + 30)`, at least 10 s, so it ends before the local
     limit. With the defaults (verify 180 s, connect 15 s) a verify or status account gets 110 s (1.7: it was 10 s with verify 60).
5. **Post-run.** `runs/<id>/result.json` (`mu2edaq-bootstrap/deploy-result/1`, also the `--json` output); the run
   writes no `report.{json,txt,html}` (this section used to say it did): a fleet report comes from
   `mu2edaq-dotfiles-report`. Writing `report-raw/1` records into the run directory, so that `--from-dir runs/<id>`
   aggregates a deploy run, is an option (D-6 b; INTERFACES §17 OD-9). Exit codes: 0 all at the target version, 1
   some blocked or skipped, 2 failures, 3 precondition failed, 4 aborted, **5 waiting for the operator**
   (`--print-commands`, a paused `canary`), 64 usage. An error that ends the tool (a run directory that cannot be
   created or read: `E_PRECONDITION`; any internal error: `E_INTERNAL`) is exit 3 with one line, never 1 (1.4,
   fleet-tools-9).

**Home domains** (deploy's `domains.build_domains`, C §2.9; since 1.4 the report computes its domains with the same
code and keeps only its own id form, OD-9):
- **Key:** `marker:<uuid>` when the `home-id` is valid (its inode and path match), and
  `fs:<owner>:<inode>:<basename of the home>`, where the owner is the NFS server (resolved to its inventory FQDN)
  or the host itself for a local home. All keys of a target unify; two different valid markers never merge; a
  copied or malformed `home-id` is flagged `W_HOME_ID_CONFLICT` and not used. The home's last path component is used
  rather than the full path, because a client may mount the export elsewhere.

  On mgr-01's NFS clients the NFS file id equals the XFS inode, so the server and its clients collapse into one domain.
- **Primary:** the NFS server, if it is a member and reachable. Otherwise the host with the best-ranked class (the
  INTERFACES §13 order `mgr mc2 mc1-worker mc1-console gateway mc1-gateway teststand`), then alphabetical order.
- **One ssh class per domain** (1.6 (report), 17.1): one install writes one `~/.ssh` for every member, so the ssh
  class follows the home domain (`mu2egateway*` takes mc2: mu2egateway01 mounts mgr-01's `/home`). Deploy refuses
  a domain whose member hosts map to more than one ssh class (`E_DOMAIN_MIXED_SSH_CLASS`, no session) and the report
  flags it (`W_DOMAIN_MIXED_SSH_CLASS`).
- **Mistakes are harmless:**
  - Grouping two separate homes by mistake is caught when the member sees no marker; it is split and installed separately.
  - Splitting one home by mistake makes the second install a no-op.
  - Concurrent installs on one NFS home are serialised by the lock: the loser exits 3 and retries.

**Modes:**
- `--dry-run`: no clone and no change; the staged tool runs `install --dry-run --json --yes --source <payload tree>
  --allow-unsigned-dev --no-network`.
- `sandbox`:
  - sha256 of the real home's managed paths; then the **baseline** (1.7): the smoke commands below with an empty
    throwaway home, so only the system rc files run (never the account's own or legacy rc files, whose Kerberos
    code can destroy shared caches); the transport into `$SBX/.mu2edaq/bootstrap`; `HOME=$SBX install --home
    $SBX … --no-packages`, `verify --home $SBX`, then smoke-test logins with
    `env -i HOME=$SBX … KRB5CCNAME=FILE:$SBX/krb5cc MU2EDAQ_DOTFILES_NO_NETWORK=1`, 20 s each, running
    `bash -l -i`, `sh -l`, `tcsh -l` (when tcsh is installed; otherwise reported as not installed) and
    non-interactive `bash -c true`, `sandbox_samples` (5) times each, with the same environment and bounds as the
    baseline.
  - Record the exit statuses, every sample's time, the byte counts of stdout and stderr, and the first 512 bytes of
    both streams of the first sample (redacted on the operator side). The non-interactive `sh -l` and `bash -c true`
    must print 0 bytes on both streams in the installed home.
  - **Added login time** (gate G2): per command the median and p95 of the samples by nearest rank, the same of the
    baseline, and `added_ms_p95 = p95(installed) - median(baseline)`. The baseline takes out what every login on
    the host costs (the system rc files, `env`, `timeout`, the clock reads) so the difference is ours; the p95 of
    the installed samples against the median of the baseline errs towards a larger "added" time. `bash -l -i` and
    `tcsh -l` must stay under `sandbox_login_budget_ms` (250); over it the target is flagged `W_LOGIN_BUDGET`, a
    warning, because a slow DAQ host on one run is not by itself a defect of the release. The empty home does not
    read `/etc/bashrc` (the EL skeleton `.bashrc` does), so a stub that sources it carries that cost in "added".
  - Then `HOME=$SBX uninstall --yes`, and compare the sha256 of the real home's managed paths before and after
    (`real_home.unchanged`; a difference is `E_SANDBOX_LEAK`).
- `canary`: install and verify, write `canary.json`, print the checklist (C.6), then read `go`, `no-go` or `rollback`
  on a tty, or exit **5** (`paused`); with failures it exits 2 at once, still paused, so `rollback` stays possible.
  `canary --resume ID --decision go|no-go|rollback` continues (exit 0, 4, or the rollback's).
- `--print-commands`: every round becomes `runs/<id>/commands.sh` (sessions through one jump host under one
  `xargs -P <per_jump>`, direct ones under the rest of the total cap, `mkdir` slots for `per_host` and, since 1.4,
  one of `total` round-wide slot directories per session, so the groups side by side never exceed the total cap; a
  watchdog per session) and one `! bash …` line is printed (exit 5). `ingest RUN_DIR` re-runs the deploy logic from the start,
  answering the recorded rounds from their outputs, so its decisions equal direct mode's (H-14).

**Rollback and emergencies:**
- `rollback --run ID` walks the journal in reverse (only `step=install, outcome=installed` records, and since 1.4
  `E_OUTCOME_UNKNOWN` install steps, newest first). It acts with the source run's settings snapshot (`meta.json`;
  only options given on its own command line, and `runs_dir`, override it) and gives each target the transport its
  install used (the source run's `tasks.json`); an explicit `--transport` wins (1.4, fleet-tools-3).
  For each target, in the access mode the install used: `install --version <before> --allow-downgrade --on-drift
  backup` when the target had a release tag before; else `uninstall --restore <the backup set this run's install
  wrote>`, or `--restore latest` when legacy files were displaced but the set id is unknown; a dev-tree install
  before is `E_ROLLBACK_MANUAL` (on the host: `mu2edaq-dotfiles rollback --to <id>`). If an earlier, interrupted
  first install had split the legacy originals over two sets, `--restore <set>` restores only this run's set; the
  rest stays in `~/.mu2edaq/backups/` (`uninstall --restore latest` on the host restores all of them).
- `uninstall` passes `--restore latest` through to the tool ("latest" is the tool's definition: the legacy files over
  all backup sets); a home with no backups is uninstalled without a restore.
- `disable` creates `~/.mu2edaq/disable` (`--host-only`: `disable.<shorthost>`), `enable` removes it. Neither needs
  discovery or the release (an emergency must not depend on GitHub). One root session per host where the class has
  a root path (`runuser`, no rc file read): on mgr-01 that covers all of MC-2 through NFS, and MC-1. Elsewhere, or
  when root is refused, one login session per account whose remote command is
  `exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 /bin/sh -s`: the substring triggers the bash stub's `cmdline` switch,
  and the `env(1)` form parses in every login shell (the POSIX prefix form is `Command not found` in tcsh, so the
  payload never ran for tcsh accounts; C-3). The switch uses only `mkdir`, a redirection and `rm`, and appends to
  `history.log` when `state/` exists.
- Hosts with no root path depend on the stub guards. Those guards are a merge gate.
- Jump hosts stay usable regardless, because `-J` only forwards and never starts a shell there.

### C.2 Report (`mu2edaq-dotfiles-report`)
- **Collection.** Same selection, access and precedence rules as deploy, plus:
  - `--local`;
  - `--from-dir DIR` (offline aggregation);
  - `--compare PREV.json`;
  - `--checks all|…` (`all` = `dotfiles home packages shells kerberos ssh git vault secrets network`), with
    `keytab-kinit` (using a `MEMORY:` cache, bounded to 10 s) and `ssh-probe` (BatchMode connections that write
    nothing, to each `--ssh-probe-dest`) as opt-ins; coverage, the root path, broken tools and active sessions are
    always reported; a disabled check also removes its section from the target records;
  - `--out DIR`;
  - `--fail-on never|warn|error`.

  It always stages its own copy of `status`, so the schema is the same everywhere and never-installed homes work.
  Results are bit-for-bit read-only. Status always runs `--no-network` (one GitHub and Vault check per account
  would be about 1500 requests per fleet run); with the `network` check, one account per host probes Vault health
  (the staged tree's address only) and GitHub. Login mode first runs one probe session as a `probe_accounts`
  account, which also lists which other accounts exist, so absent accounts cost no failed login. **An absence
  vouched for only by a probe account is not trusted for an account that `config/accounts.yaml` expects on the
  host's class** (1.4, fleet-tools-5): the report logs in as that account anyway and reports what its own session
  sees (deploy applies the same rule, C.1 step 3). A session to a host that is a jump host of the selection counts
  against that host's `per_jump` cap, as in deploy (fleet-tools-8). The account script, the raw records and the
  run file are INTERFACES §14.5 (D-10).
- **JSON:** `mu2edaq-dotfiles/fleet-report/1`.
  - Top level: `schema run repo inventory hosts domains targets summary`.
  - Host records: identity, reach, os, tools, krb5, vault health, github reachability, accounts seen.
  - Domain records: id, kind, server, home_path, inode, account, primary, members, home_id, versions, consistent.
    The grouping and the primary are deploy's `domains.build_domains` (marker, else NFS server or host, inode and
    the home's last path component; the class order of INTERFACES §13), so the report shows the domains deploy will
    act on; ids keep the report's form `marker:<uuid>`, `nfs|local:<owner>:<inode>`, `unknown:<target>` (1.4, OD-9).
  - Target records:
    - ids, access attempts, account, home;
    - dotfiles: installed version, clone, latest, update_available, manifest, drift list, legacy, backups, lock, disabled, update_check;
    - packages, shells, kerberos (counts and flags, never principals), ssh, git, vault_token, secrets_scan (counts only);
    - issues, severity, collected_at, collector.
- **Issue codes:**

  | Severity | Codes |
  |---|---|
  | error | `E_UNREACHABLE E_AUTH_DENIED E_HOME_MISSING E_HOME_NOT_OWNED E_HOME_NOT_WRITABLE E_SHELL_INVALID E_GIT_MISSING E_CLONE_BROKEN E_TAG_MISMATCH E_MANIFEST_CORRUPT E_RC_SYNTAX E_LOCK_STALE E_TOOL_BROKEN E_INSTALL_FAILED E_TRUST` |
  | warn | `W_NOT_INSTALLED W_UPDATE_AVAILABLE W_DRIFT W_LEGACY_BLOCK W_LEGACY_FILES W_KEYTAB_MISSING W_KEYTAB_PERMS W_KEYTAB_PRINCIPAL_UNKNOWN W_KEYTAB_KINIT_FAILED W_K5LOGIN_MISSING W_K5LOGIN_PERMS W_K5LOGIN_MALFORMED W_SSH_PERMS W_SSH_CONFIG_PARSE W_SSH_EXPECTATION W_SSH_SELECTOR W_TOOL_MISSING W_SECRET_IN_DOTFILE W_SHARED_VAULT_TOKEN W_VAULT_UNREACHABLE W_UPDATE_CHECK_FAILING W_BACKUPS_LARGE W_HOME_ID_CONFLICT W_DOMAIN_MIXED_SSH_CLASS W_CCACHE_SHARED W_STALE_CACHES W_DISABLED W_TCSHRC_SHADOW` |
  | info | `I_ACCOUNT_ABSENT I_NO_HOME I_ROOT_PATH_USED I_SHARED_HOME I_K5LOGIN_OPERATOR_ABSENT I_ACTIVE_SESSIONS I_THROTTLED` |

  Rules live in a table in `report/rules.py`, each with a remediation hint. The report keeps the status document's
  own issues (severity normalised to this table) and derives every code from the fields as well; `mu2edaq-dotfiles
  status` derives its issues with the same rules (A4 follows D §3), except for three gating conditions
  (INTERFACES §17 OD-11). Derivations agreed by A4 and D: `E_INSTALL_FAILED` = a dangling `current`, or
  `releases/*.tmp` left with a free install lock; `E_TRUST` = a `rejected:*` update candidate, a strict-tag install
  without pinned signers, or a signer that is not pinned; `E_TAG_MISMATCH` = the installed commit or the clone's
  HEAD differs from the repository's commit for that tag; `W_UPDATE_AVAILABLE` never for `dev-*` installs;
  `W_LEGACY_FILES` = hand-edited legacy files, stale helpers, or pristine legacy files still present on an installed
  home; `W_DRIFT` also covers package drift; `W_TOOL_MISSING` also covers a released package that is not installed;
  `E_TOOL_BROKEN` = a tool found but failing or too old, or a package whose status failed; `W_BACKUPS_LARGE` = more
  than 256 MiB or more than 30 backup sets; `W_SECRET_IN_DOTFILE` also covers a `secrets.env` wider than 0600;
  `I_SHARED_HOME` on every member of a multi-host domain. Deploy-local codes never appear here (INTERFACES §14.4).
- **Text summary.** Headline counts, versions, drift and severity totals; a group × account matrix
  (`. ok  u update  d drift  x error  ~ jump down  N denied  - absent`; `u` also marks a home not installed yet; a
  cell shows the worst of its targets in the order `x N ~ d u . -`); and the top issues with hints.
- **HTML.** One self-contained file: inline CSS and JS, no external URLs (no `://` at all), CSP `default-src 'none'`,
  light and dark themes, with a server-side rendered fallback.
- **Exit codes:** 0 clean, 1 warnings, 2 errors, 3 incomplete coverage, 64 usage. `--fail-on` sets the threshold.
  An internal error or Ctrl-C before a report exists is 3; Ctrl-C during collection still writes the partial report.
- **Redaction** of every output (H-17): person principals, e-mail addresses, token shapes and secret-looking
  `NAME=value` pairs, and the `--operator-principal` value; group principals, hosts, paths and digests stay. The
  operator principal travels to the hosts as a payload argument, so `ps` there shows it while status runs (D open
  issue 5).

### C.3 Changes in other repos
| Repo | Change |
|---|---|
| mu2edaq-shifter-tools | **v1.2.0:** add `install-commands.sh` (with man page and its own manifest at `~/.mu2edaq/manifests/mu2edaq-shifter-tools.manifest`; backups go under `~/.mu2edaq/backups/<ts>/`). Add `daq_env_set` / `daq_env_unset` to `daq-common.sh` (atomic, keyed, keeps foreign keys and comments, mode 600). `install-ssh-config.sh` and, for now, `install-login.sh` use them. `setup-online.sh` calls the runtime identity function when it exists. Tests and docs. **v2.0.0 (after G3):** delete `login/`, `install-login.sh(.1)`, `get_krb_principal.sh`, `get_krb_daq_principal.sh`, `set_git_env.sh` and their man pages; update CMake, tests, README, INSTALL, ARCHITECTURE (the Kerberos order moves to bootstrap) and CLAUDE.md |
| mu2edaq-kerberos v1.3.0 (**held**: on `origin/feat/openbao-mgr01`, 174913c, not on main and not tagged, until the openbao setup and the keytab migration, U1 and U2, because power-recovery mints tickets through the sibling checkout; merging and tagging then need the user's approval, U6. Until then `mu2e-krb` refuses the older tool; INTERFACES §16) | `config/vault.yaml`: addr `https://mu2e-mgr-01.fnal.gov:8200`, `kv_mount: mu2edaq`, `cli: auto\|bao\|vault`, `login_method: kerberos`, `kerberos_mount`, `ca_cert`. `identities-mu2e.yaml`: `base_path: kerberos`. An identity set may override addr, mount and method; NOvA pins ssivault, `td` and `ldap`. `vault_client.py`: tries `bao`, then `vault`; SPNEGO login through `curl --negotiate`; a `--print-export` option so the token is never written to `~/.vault-token`. New `migrate-keytabs` (dry run by default; `--execute` writes with cas=0; `--verify`; separate source and destination tokens; never prints keytabs). Optional `vault-client secret get ACCOUNT NAME`. New `docs/OPENBAO.md` runbook: `bao secrets enable -path=mu2edaq kv-v2`, Kerberos auth with an `HTTP/mu2e-mgr-01.fnal.gov` keytab, policies, entity aliases, migration steps. Tests, docs, VERSION, CHANGELOG |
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
  | C-02 | mu2etem on mc1-worker-16, root path; its home is on the MC-1 NFS share, so it reaches every MC-1 worker that mounts `/nfshome` |
  | C-03 | mu2eshift on mc1-cr-04 |
  | C-04 | the user's checklist |
  | C-05 | rollback drill |
  | C-06 | update drill: v0.9.1 offered at login |

- **Fleet (F):** one per wave, plus F-VNC, which restarts a spare VNC display after the shift-account wave.

- **Compatibility matrix.** Rows are host classes and OS; columns are invocation modes:
  - **Host classes:** mgr EL9 NFS server; mc2 EL9 NFS clients; mc1-worker EL9.8 NFS clients of
    `mu2e-mc1-worker-17:/nfshome`; mc1-console EL10.2 local (mu2e-mc1-cr-01: XFS); gateway (mu2egateway01: NFS client
    of mgr-01, so `mu2egateway*` take ssh class mc2; mu2edaq-gateway ssh class gateway); mc1-gateway; teststand.
  - **Account kinds within each row:** expert, shifter, subsystem, console (VNC), batch, hw/test.
  - **Invocation modes:** bash login, bash interactive non-login (tmux, VNC), non-interactive `ssh cmd`, scp/sftp/rsync,
    `sh -l`, `tcsh -l`, `runuser -l`/`su -`, VNC session start, cron.
  - A second table covers OS × tools.

### C.5 Gates
| Gate | Pass condition |
|---|---|
| G0 | CI is green (H-01…H-23; the workflow's actions are pinned by full commit SHA, as the Mu2e organisation requires, INTERFACES §15), shellcheck and mandoc are clean, the runtime contract tests pass, including the integration login of B.14 item 14. Then the signed tag `v0.9.0` |
| G1 | The baseline report (S-09) has been reviewed: domain map, root-needed targets, blockers (root-owned homes via Ansible `fix_home_ownership`), automation that commits as a group account, and legacy hand edits listed for adoption |
| G2 | S-01…S-08 pass. Zero writes to real homes. p95 of the added interactive login time is under 250 ms (since 1.7: `added_ms_p95` = p95 of the installed samples minus the median of the empty-home baseline, for `bash -l -i` and `tcsh -l`; no `W_LOGIN_BUDGET`). Zero bytes of output from non-interactive shells. tcsh works where installed (none of the surveyed hosts has it) |
| G3 | C-01…C-06 pass. **The user approves after the pause.** 24 h with no problems. Then shifter-tools v2.0.0, plus the trigger-cluster and batch-queues switches |
| G4.n | After each wave: every reachable target is at V; no errors; any drift was already documented; no login complaints after 1 h |
| G5 | Batch-queues switch merged; Ansible `--check` reports no changes; docs pushed; signed `v1.0.0`; tracker closed |

### C.6 Canary checklist (for the user)
1. Login prints no errors and shows the banner and version.
2. PATH contains `~/bin` and `~/.local/bin`; `manpath` contains the user man directories and
   `~/.mu2edaq/current/man`; `man mu2edaq-dotfiles` shows the installed release's page (1.5).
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
The MC-1 homes are NFS-shared (A.2): wave 1 installs once per account into the `/nfshome` homes, which every MC-1
worker that mounts them sees, 01, 17 and 18 included; wave 2 verifies those and installs what is not on the share.
mu2egateway01 mounts mgr-01's `/home`, so wave 4 already reaches its mu2edaq and mu2eshift; wave 6 verifies them.

1. MC-1 workers 02–16.
2. Workers 01, 17 and 18, plus g2gateway01.
3. MC-2 subsystem accounts.
4. mu2edaq, mu2eshift and mu2ecr01–06, outside data taking, followed by the F-VNC check.
5. Consoles.
6. mu2egateway01–03.
7. Test stands.

Each wave runs `--dry-run`, then `install --wave Wn`, then the report, then its gate.
