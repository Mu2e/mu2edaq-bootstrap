---
title: mu2edaq-bootstrap
group: operations
tier: A
audience: expert
summary: >
  Signed, versioned, hash-manifested login environment (bash, sh, tcsh) for the Mu2e DAQ group accounts, with a
  POSIX sh installer per account and Python fleet tools that deploy it across the DAQ cluster and report its state
---

# mu2edaq-bootstrap: architecture

> Signed, versioned, hash-manifested login environment (bash, sh, tcsh) for the Mu2e DAQ group accounts, with a
> POSIX sh installer per account and Python fleet tools that deploy it across the DAQ cluster and report its state.

| | |
|---|---|
| Repository | `Mu2e/mu2edaq-bootstrap` (public) |
| Languages | POSIX sh, tcsh, bash (one helper); Python 3.9 (operator side only) |
| Ports | none of its own; clients of sshd (22), OpenBao (8200 on mu2e-mgr-01), GitHub (443) |
| Depends on | mu2edaq-cluster-tools (inventory, ssh-selector), mu2edaq-shifter-tools (commands), mu2edaq-kerberos >= 1.3.0 (`mu2e-krb` only) |
| Binding contract | [`docs/INTERFACES.md`](INTERFACES.md) (contract 1.3); rationale in [`docs/DESIGN.md`](DESIGN.md) |

This document summarises; every path, flag, format and exit code is defined in `docs/INTERFACES.md`, which wins
when the two disagree.

## Purpose

The Mu2e DAQ group accounts are shared by many people and used by otsdaq, scp, rsync and cron as well as by
shifters at a terminal. Their login files were copies of a template, with drift per host and five defects
(DESIGN B.0). mu2edaq-bootstrap makes the login environment a release: one signed tag, verified before install,
immutable once installed, checked at every interactive login, identical on every host class, and switchable off
without a working login.

## Components

```mermaid
flowchart LR
  subgraph Operator["Operator laptop or operator host (Python 3.9)"]
    D["mu2edaq-dotfiles-deploy"]
    R["mu2edaq-dotfiles-report"]
    C[("checkout: config/, release-signers.fpr, tags")]
  end
  subgraph Account["DAQ account on a target host (POSIX sh and tcsh, no Python)"]
    S["stubs in $HOME"]
    CUR["~/.mu2edaq/current (symlink to releases/id)"]
    T["mu2edaq-dotfiles"]
    H["libexec helpers"]
    ST[("state/: locks, latest, trust-pinned, history")]
    CL[("~/.mu2edaq/bootstrap clone")]
  end
  GH[("GitHub: signed vX.Y.Z tags")]
  KDC[("FNAL KDC")]
  BAO[("OpenBao mu2e-mgr-01:8200")]
  D -- "ssh -F run cfg 'exec /bin/sh -s' + POSIX payload" --> T
  R -- "same, read-only: staged status --json" --> T
  T -- fetch tag, verify --> CL
  CL --> GH
  T -- install, swap --> CUR
  S --> CUR
  CUR --> H
  H -- kinit/klist --> KDC
  H -- SPNEGO, kv get --> BAO
  H -- update check --> GH
  T --> ST
```

| Component | Path | Language | Role |
|---|---|---|---|
| Stubs (stub API 1, frozen for 1.x) | `home/{bashrc,bash_profile,bash_logout,profile,cshrc,login,logout}` | POSIX sh, tcsh | re-entry guard, kill switches, safe mode, then the driver of `current` |
| Drivers | `runtime/init/{bash.sh.in,sh.sh.in,shrc.sh,bash_logout.sh,csh.csh.in,login.csh.in,logout.csh}` | POSIX sh, tcsh | knob resolution, fragment loops with guards, the tail |
| Fragments | `runtime/sh.d/NN-*.sh` (+ `.bash` twins), `runtime/csh.d/NN-*.csh` | sh, bash, tcsh | ENV phase `00-19`; INTERACTIVE phase `20-89` |
| Libraries | `runtime/lib/{core,common,emit,krb,trust,install,status,packages}.sh`, `runtime/lib/*.csh` | sh, tcsh | in-shell helpers (core), helper-process helpers, code emission, Kerberos, trust, installer |
| Helpers | `runtime/libexec/{mu2edaq-session,-identity,-secrets,-dotenv,-tail,-integrity,-update-check,-verify-tag,gh-credential}` | POSIX sh (tail: bash) | everything that forks or blocks, bounded by timeouts, printing eval-able code |
| Account tool | `runtime/bin/mu2edaq-dotfiles` | POSIX sh | install, update, status, verify, diff, repair, rollback, uninstall, disable/enable, doctor |
| Generated tables | `runtime/generated/` | sh, csh, TSV | `config/*.yaml` rendered at release time by `tools/render-config.py` (D24) |
| ssh fragments | `ssh/config.d/NN-*.conf` | ssh_config | concatenated per ssh class into the release's `ssh/config` |
| Fleet core | `src/mu2edaq_bootstrap/{settings,inventory,accounts,selectors,versions,sshcmd,classify,payload,executor,access}.py` | Python | settings, inventory, selection, ssh, payload framing, bounded parallel execution |
| Deploy | `src/mu2edaq_bootstrap/{deploy,discovery,domains,journal,printer}.py`, `share/remote/*.sh` | Python, POSIX sh | plan, discovery, home domains, per-domain install, journal, rollback, print mode |
| Report | `src/mu2edaq_bootstrap/report/*`, `share/report/*`, `share/schema/*.json` | Python, POSIX sh | read-only collection, 50 issue rules, domains, matrix, text/JSON/HTML |

## Startup phases

| Invocation | Files read | Phases |
|---|---|---|
| bash interactive login (ssh, `bash -l`) | `/etc/profile` → `.bash_profile` → `.bashrc` (→ `/etc/bashrc`) | ENV, INTERACTIVE, TAIL (login) |
| bash interactive non-login (VNC xterm, tmux pane) | `.bashrc` | ENV, INTERACTIVE, TAIL (one-line integrity) |
| bash non-interactive (`ssh host cmd`, scp, rsync, otsdaq) | `.bashrc` (sshd rule) | ENV only, silent, fork-free |
| sh/dash | `.profile` (login), `$ENV` = `current/init/shrc.sh` (interactive) | as bash; sh flavour of the same driver |
| tcsh | `/etc/csh.cshrc` → `.cshrc` → `.login` | ENV; INTERACTIVE only if `$?prompt` **and** a terminal on stdin |

```mermaid
sequenceDiagram
  participant Stub as ~/.bashrc (stub)
  participant Drv as init/bash.sh
  participant Frag as sh.d fragments
  participant Sess as mu2edaq-session
  participant Tail as mu2edaq-tail
  Stub->>Stub: guard and kill switches (env, cmdline, disable, disable.host, no-runtime)
  Stub->>Drv: source current/init/bash.sh (errors contained)
  Drv->>Drv: lib/core.sh, df_cfg_load env, guards on
  Drv->>Frag: 10-path 12-manpath 14-env, local/env.sh (builtins only)
  Note over Drv: non-interactive shells stop here
  Drv->>Drv: df_cfg_load all, INSTALLED.sh
  Drv->>Sess: 20-session (code evaluated only on exit 0)
  Drv->>Frag: 30-identity ... 85-account, local/interactive.sh
  Drv->>Tail: foreground, terminal fds, once, last
```

- **ENV phase** (every shell): `10-path`, `12-manpath`, `14-env`, then `~/.mu2edaq/local/env.sh`. Builtins only: no
  `$(...)`, no external command, no stdin read, no output (non-interactive shells source with
  `</dev/null >/dev/null 2>&1`). Measured cost 2-3 ms in bash/sh, about 5 ms in tcsh.
- **INTERACTIVE phase**: `20-session` (Kerberos, identity, Vault), `30-identity` (user commands), `40-tools`,
  `50-aliases`, `55-functions`, `60-prompt`, `70-secrets`, `80-host`, `85-account`, then `local/interactive.sh`.
- **TAIL**: banner, install-lock state, integrity, update notice, the detached update check, the prompt (last).
- **Guards** (sh/bash, both flavours): `exit`/`logout` neutralised, `set -e -u -f` off and reverted, working
  directory restored, SIGINT trapped so Ctrl-C stops one command and the login completes. **tcsh cannot contain an
  error**: one error unwinds the rest of the csh startup, so the csh files are written and tested not to fail and
  helper output is evaluated only through `lib/evalcode.csh`.
- **Knob resolution**: environment > `~/.mu2edaq/dotfiles.env` > `generated/config.*` > built-in (INTERFACES 5).

## Data flow

### Install on one account (`mu2edaq-dotfiles install`, INTERFACES 8)

1. `state/install.lock` (mkdir lock, NFS-safe; busy = exit 3).
2. Verify the tag with `mu2edaq-verify-tag` against `state/trust-pinned/signers.fpr` ∪ `--trust-fingerprint`.
3. Stage `releases/<id>.tmp` from `git archive <verified commit>`, never from the work tree.
4. Render `@RT@`/`@HOME@`; concatenate the ssh fragments of the host's ssh class (mode 0644).
5. `INSTALLED.sh/.csh`, `MANIFEST` (sha256), `INSTALLED.json`.
6. Smoke tests on this host in a scratch home: every driver and stub sourced non-interactively must exit 0 with no
   output, stdin must survive, `bash -n`/`dash -n`/`tcsh -n`, `ssh -G` expectations. Failure: exit 7, nothing
   activated.
7. Rename, back up drifted and legacy files to `backups/<UTC>/`, adopt legacy material (secrets, the controlroom
   block, `safe.directory`).
8. Write the stubs, `.gitconfig`, `.ssh/config` atomically (signals ignored from here to the swap).
9. Swap `current` with one `rename(2)`.
10. Pin trust, `history.log`, `home-id`, GC (keep `current`, two previous, anything younger than 7 days), packages.

### Fleet deploy (`mu2edaq-dotfiles-deploy`, DESIGN C.1)

```mermaid
flowchart TD
  P["preflight: klist -s, ls-remote tag = local tag, release-signers.fpr, payload tree"] --> DIS["discovery: probe as mu2edaq or mu2eshift, root only after auth_denied"]
  DIS --> DOM["home domains: marker:uuid, fs:owner:inode:basename"]
  DOM --> PLAN["plan table, confirm"]
  PLAN --> PRE["per domain: staged status on the primary"]
  PRE --> INS["install session: the installed release verifies the candidate (first install: the clean clone)"]
  INS --> POST["post-state status and verify on the primary"]
  POST --> MEM["verify.sh on every member: same home-id and release, silent non-interactive shells"]
  MEM --> J[("runs/id/journal.jsonl, result.json")]
```

Each session is `ssh -F <run>/ssh_config [-J jump_user@jump] login@host 'exec /bin/sh -s'` with a payload
base64-encoded in one here-document (all or nothing, even when a legacy rc file eats stdin), framed output per
account, reserved per-account codes 100-105. Root mode runs each account through
`runuser -u <acct> -- env -i ... /bin/sh <script>` and reads no rc file; the root sessions of one step that go to one
host are one session for all their accounts (contract 1.6), and `config/fleet.yaml` puts root first on mgr and
mc1-worker, so a 21-account host costs one connection per step. `--print-commands` writes each round to
`commands.sh` for the operator to run; `ingest` replays the recorded rounds through the same logic.

### Report (`mu2edaq-dotfiles-report`, DESIGN C.2)

Staged `status --json --source <payload tree> --no-network` per account (read-only, schema
`share/schema/status-v1.json`) → raw records (`report-raw/1`) → 50 rules (`report/rules.py`) → domains, matrix,
`--compare` → `report.{json,txt,html}`, all redacted (no person principal, e-mail or secret value).

### Update at login (DESIGN B.9, B.10)

The tail spawns `mu2edaq-update-check` detached when due (24 h, 4 h after an error): isolated `git ls-remote`,
fetch and verify up to three newer strict tags while holding `install.lock`, write `state/latest`. The next
interactive login shows the notice or the `[y/N]` prompt (15 s); `y` runs the **installed** release's
`mu2edaq-dotfiles update --to vX`, which verifies everything again. Anything else snoozes that version for 24 h.

## Threading and concurrency model of the fleet tools

- **One scheduler thread.** `executor.run_tasks` is called from the main thread, which alone schedules. Each cap is
  a `threading.BoundedSemaphore` per jump host (`per_jump`, at most 8, so the shared gateways stay inside sshd's
  default `MaxStartups 10:30:100`), per host (`per_host`) and per home domain (`per_domain` = 1: one mutating
  session per NFS home), plus the total (`parallel`, 12). The scheduler takes all of a task's semaphores without
  blocking, or none, and only then starts a **daemon worker thread** for it, so no cap is ever exceeded, there is
  no deadlock on a partial acquisition, and a task blocked on one busy host does not hold up others.
- **Pacing** (contract 1.6, independent of the caps). One `executor.Pacer` per tool run keeps a sliding window of
  connection starts per target host: a task for host H starts only while H had fewer than `connect_rate_per_host`
  (3) starts in the last `connect_rate_window_s` (60 s), over every round and retry; a held task waits in H's queue
  while other hosts proceed. mu2e-mgr-01 refuses every new connection from the shared gateway for about a minute
  after a burst, so a refusal from a host that accepted a connection earlier in the run is `throttled`: the
  scheduler re-queues the task after `throttle_backoff_s` (65 s), at most `throttle_retries` (2) times, then
  reports reach `throttled`. The pacer's clock is injected (tests run the windows fast). `commands.sh` applies the
  same window in whole seconds through files under `runs/<id>/rate/`.
- **Pacing across runs** (contract 1.7). The window lives in `pacing_state.PacingState`
  (`~/.cache/mu2edaq-bootstrap/pacing-state.json`), which every run of both tools reads at start and claims each new
  connection in under an `flock` (read, check, append, atomic replace), so runs one after the other, or side by
  side, share the host's limit. A session through a jump host counts on the jump host too unless
  `sshcmd.MasterProbe` finds a live ControlMaster for that hop; direct sessions never use a master
  (`-o ControlPath=none`). A connect timeout on a host (or its jump host) that accepted a connection within the
  window is throttled like a refusal (`executor.throttle_candidate`, `Pacer.evidence`).
- **Workers** each run one `ssh` subprocess in its own session (`start_new_session`), so a terminal Ctrl-C reaches
  only the tool; on timeout or interrupt the whole process group is killed. `Interrupted` carries the results so
  far; deploy journals them and exits 4.
- **Rounds.** Deploy works in rounds (discovery attempts, pre-state, install, member verification); each round is a
  list of sessions whose results the logic needs before deciding the next. Domains progress independently, one
  step at a time within a domain.
- **Jump hosts.** One ControlMaster connection per (jump host, jump user), `ControlPersist 120`; `LogLevel INFO`
  keeps the dead-jump message that `classify` needs to tell "jump down" from "target refused".
- **Remote side.** The account scripts are single-threaded POSIX sh; `account_timeout` adds a remote
  `timeout -k 10` so a hung install cannot hold `install.lock` after the operator's ssh died. Locks on the account
  are mkdir locks with owner files (NFS-safe, stale after 1800 s); deploy never breaks a lock.
- **Login side.** No threads; the only background process is the detached update check, which takes
  `check.lock` and never prompts.

## Trust model

- **Anchor.** `config/release-signers.fpr` (key B94450DB…4BF4, RSA-4096, expires 2030-04-09) and
  `keys/release-signers.asc`. A first install gets the fingerprints as `--trust-fingerprint` (deploy passes the
  checkout's list); afterwards each account pins its own list in `state/trust-pinned/`.
- **Tag rules.** Strict `vX.Y.Z`, annotated, tag header = ref name, `VERSION` = tag, `git verify-tag --raw` with a
  `VALIDSIG` and none of `EXPKEYSIG REVKEYSIG EXPSIG BADSIG ERRSIG NO_PUBKEY`, every signing primary fingerprint
  pinned. Keys are imported from the tagged commit, never from the work tree; key material never confers trust.
- **Isolation.** A private GnuPG home (`~/.mu2edaq/gnupg`, `trust-model always`, no agent); git with no global or
  system config, no hooks, fsmonitor, `ext::` or credential helpers (`df_git`). gpg never runs at login.
- **Which code verifies.** Updates from the login prompt and deploy installs on an account that already has a
  release run the **installed** release's tooling against the candidate (OD-2). A first install necessarily runs
  the candidate's own tool; the clone must then be clean (`git status --porcelain` empty, else `E_CLONE_BROKEN`),
  and the release itself is always `git archive` of the verified commit.
- **Integrity at login.** The sha256 MANIFEST covers every stub, `.gitconfig`, `.ssh/config` and every release file;
  the tail reports drift (full list once per terminal session in a login shell).
- **Not a privilege boundary.** Whoever can write the home can edit its stubs; the checks protect against supply-
  chain substitution (a tampered tag or clone), accidents and drift, not against the account itself.
- **Secrets and credentials.** Tokens only in the environment (never `~/.vault-token`, never in argv); secrets in
  `~/.mu2edaq/secrets.env` (0600, parsed, never sourced) or Vault; person-bound state bound to the tty; no
  `ssh-add`, no `kdestroy -A`, private caches never destroyed by another shell.

## File layout

### Repository

| Path | Content |
|---|---|
| `home/` | stubs and the `gitconfig.in` / `ssh_config.in` templates |
| `runtime/` | everything that becomes a release (`init lib sh.d csh.d functions.d host.d libexec bin generated`) |
| `ssh/config.d/` | ssh fragments |
| `config/` | YAML sources and `release-signers.fpr` |
| `keys/` | public release keys |
| `share/remote/`, `share/report/`, `share/schema/` | deploy account scripts, report account script and assets, JSON schemas |
| `share/legacy-fingerprints.json` | sha256 of every historical legacy login file |
| `src/mu2edaq_bootstrap/`, `bin/` | fleet tools and their launchers |
| `tools/` | renderers and generators (developer side) |
| `tests/`, `man/`, `docs/` | tests, man pages, documentation |

### Installed (per account, `H=$HOME`; INTERFACES 2)

| Path | Mode | Managed | Notes |
|---|---|---|---|
| `H/.bashrc .bash_profile .bash_logout .profile .cshrc .login .logout` | 0644 | MANIFEST | stubs |
| `H/.gitconfig`, `H/.ssh/config` | 0644, 0600 | MANIFEST | local changes go to `.gitconfig.local`, `.ssh/config.local` |
| `H/.mu2edaq/bootstrap/` | | no | git clone, detached at the installed tag; never read at login |
| `H/.mu2edaq/current` | symlink | | → `releases/<tag>-<UTC>` |
| `H/.mu2edaq/releases/<id>/` | 0755 | MANIFEST | immutable release: `init lib sh.d csh.d functions.d host.d account.d libexec bin generated ssh home man trust`, `MANIFEST`, `INSTALLED.*` (`man/` since contract 1.5, on `MANPATH` as `current/man`) |
| `H/.mu2edaq/state/` | 0750 | no | `install.lock/ check.lock/ latest update-snooze history.log trust-pinned/ home-id tty/` |
| `H/.mu2edaq/gnupg/` | 0700 | no | private GnuPG home |
| `H/.mu2edaq/backups/<UTC>/` | 0700 | no | displaced files and the index `.mu2edaq-backup`; never pruned automatically |
| `H/.mu2edaq/local/` | 0750 | no | user drop-ins |
| `H/.mu2edaq/dotfiles.env`, `secrets.env` | 0640, 0600 | no | knob overrides, secrets |
| `H/.mu2edaq/disable`, `disable.<shorthost>` | | no | kill switches |
| `H/.mu2edaq/packages/` | | no | supporting-package checkouts |

## Configuration

| What | Where | Precedence |
|---|---|---|
| Login knobs `MU2EDAQ_DOTFILES_<KNOB>` | `config/defaults.yaml` (rendered), `~/.mu2edaq/dotfiles.env` | environment > dotfiles.env > rendered > built-in |
| Fleet tool settings | `config/fleet.yaml`, `~/.config/mu2edaq/bootstrap/{fleet.yaml,.env}`, `<repo>/.env`, `MU2EDAQ_DOTFILES_*` | CLI > environment > .env > YAML > built-in |
| Host classes, ssh fragments, expectations | `config/host-classes.yaml`, `config/ssh-expectations.yaml` | rendered at release time |
| Accounts, people, secrets map, tools, packages, Vault | `config/*.yaml` | rendered (Vault cross-checked) |

Man pages: section 5 for every file (`man defaults.yaml`, `man fleet.yaml`, ...).

## Interactions with other packages

| Package | How | Evidence |
|---|---|---|
| mu2edaq-cluster-tools | inventory `mu2e_daq.yaml` read by the fleet tools; `ssh-selector` installed by the packages step (`t01.01.01`), aliases `sshx`, `nodes` | `src/mu2edaq_bootstrap/inventory.py:53`, `config/packages.yaml:5`, `runtime/sh.d/40-tools.sh:40` |
| mu2edaq-shifter-tools | `install-commands.sh` run by the packages step (`t01.02.00`); its `login/` and `install-login.sh` are retired by v2.0.0 after gate G3 | `config/packages.yaml:11` |
| mu2edaq-kerberos | `get-kerberos-ticket` >= 1.3.0 behind `mu2e-krb` (v1.3.0 held); its `docs/OPENBAO.md` is the server runbook | `runtime/libexec/mu2edaq-identity:372` |
| mu2edaq-trigger-cluster, mu2edaq-batch-queues, mu2edaq-controlroom-setup | their login-file writers are retired or switched to `mu2edaq-dotfiles install` (DESIGN C.3) | DESIGN C.3 |

## Key decisions

D2 immutable releases + atomic `current` + frozen stubs + MANIFEST; D3 background check and `[y/N]` prompt last;
D4 bash primary, sh and tcsh at parity; D5 per-shell git identity, `user.useConfigOnly`; D13 Vault login by
SPNEGO before the kdestroy, token only in the environment; D18 no kdestroy at logout; D20/D21 strict signed tags,
pinned fingerprints; D22/D23 legacy-equivalent Kerberos defaults and tty binding (to be re-confirmed at the G3
pause, OD-16); D24 YAML rendered at release time, install pure POSIX sh. Open and decided items: INTERFACES 17
and 17.1.
