# mu2edaq-bootstrap: operations runbooks

Every command block says where it runs:

- **[operator]**: an operator laptop or operator host, in a checkout of this repository (after `./bootstrap.sh`),
  with your Kerberos ticket (`kinit you@FNAL.GOV`, at least 60 minutes left) and your principal in the target
  accounts' `~/.k5login` (or root access where the host class allows the root path);
- **[account]**: a shell as the DAQ group account on the DAQ host;
- **[anywhere]**: any machine that can ssh to the host.

Reference pages: `man mu2edaq-dotfiles-deploy`, `man mu2edaq-dotfiles-report`, `man mu2edaq-dotfiles` (read them
from the checkout with `man -l man/man1/<page>.1` on Linux, `man man/man1/<page>.1` on macOS). Exact formats and exit
codes: `docs/INTERFACES.md`.

Contents: [1. Fleet](#1-fleet-runbook) · [2. Issue codes](#2-issue-codes-and-their-fixes) ·
[3. Account](#3-account-runbook) · [4. Releases](#4-releases-and-keys) · [5. Tracker](#5-tracker-workflow) ·
[6. Known limits](#6-known-limits)

---------------------------------------------------------------------------------------------------------------

## 1. Fleet runbook

The rollout order is fixed (DESIGN D14, C.5): hermetic tests → baseline report (G1) → sandboxes (G2) → canaries →
**pause for the user** (G3) → waves (G4.n) → batch-queues switch and `v1.0.0` (G5). The tracker
(`docs/rollout/ROLLOUT-TRACKER.html`) records each step.

### 1.1 Before every run [operator]

```sh
cd mu2edaq-bootstrap && git fetch --tags && git checkout --detach v0.9.0   # must hold the tag; running from it keeps runs reproducible
kinit you@FNAL.GOV && klist                                               # >= min_ticket_minutes (60) left
export MU2EDAQ_DOTFILES_INVENTORY=$PWD/../mu2edaq-cluster-tools/config/mu2e_daq.yaml
bin/mu2edaq-dotfiles-deploy --show-config        # every setting and where it came from
```

The deploy preflight refuses to start (exit 3, no run directory) without a ticket, when the local tag's commit
differs from GitHub's (`E_TAG_MISMATCH`), or when `config/release-signers.fpr` holds no fingerprint (`E_TRUST`).
Settings: `config/fleet.yaml`, `~/.config/mu2edaq/bootstrap/{fleet.yaml,.env}`, `<repo>/.env` (template
`.env.example`), `MU2EDAQ_DOTFILES_*`; command line wins.

Before a run that touches a host with many accounts (mu2e-mgr-01: 21), read 1.12: mgr-01 throttles new ssh
connections from the shared gateway, and the tools pace their connections and use the root path first there.

Selection (both tools): `--hosts`, `--groups`, `--host-class`, `--accounts` / `--all-accounts`, `--targets
ACCT@HOST`, `--exclude-*`; terms are globs, `{02..16}` ranges and `{a,b}` alternations, and every term must match
something (typos are exit 64, never a silently wider run). Deploy needs explicit accounts.
`--local` (this host, the current account, no ssh) accepts only an account of `config/accounts.yaml` and never
root (exit 64; as root use `--local-accounts`).

### 1.2 Baseline report (gate G1, S-09) [operator]

```sh
bin/mu2edaq-dotfiles-report --all-accounts --out reports/baseline
less reports/baseline/report.txt                 # counts, versions, group x account matrix, top issues with hints
open reports/baseline/report.html                # self-contained page (macOS; xdg-open on Linux)
bin/mu2edaq-dotfiles-report --from-dir reports/baseline --json | jq '.summary'   # offline, re-evaluated rules
```

Review for G1: the domain map (`report.json` `domains`), targets that need the root path (`I_ROOT_PATH_USED`, on
classes that try login first; mgr and mc1-worker use root first, 1.12),
blockers (`E_HOME_NOT_OWNED`: root-owned homes on MC-1 are fixed with the Ansible `fix_home_ownership`; `E_*` in
general), automation that commits as a group account (decide per account, OD-8: a `[user]` in that account's
`~/.gitconfig.local`, or `GIT_AUTHOR_*`/`GIT_COMMITTER_*` set by the automation), and hand-edited legacy files
(`W_LEGACY_FILES`; the install backs them up and lists them for adoption into `~/.mu2edaq/local/`).
The report computes the home domains with deploy's own code (`domains.build_domains`, contract 1.4), so the map is
the one deploy will act on. An account that `config/accounts.yaml` expects on a host's class is collected through
its own login even when the probe account's view says it is absent: a probe account's word never takes an expected
account out.

The report is read-only on every host (H-16); `reports/` is git-ignored because it holds host names and access
posture. Exit codes: 0 clean, 1 warnings, 2 errors, 3 incomplete coverage, 64 usage (`--fail-on never|warn|error`
moves the threshold). Matrix symbols: `x` error, `N` denied, `~` jump host down, `d` drift, `u` update or install
pending, `.` ok, `-` absent.

After each wave, compare against the previous report:

```sh
bin/mu2edaq-dotfiles-report --all-accounts --hosts 'mu2e-mc1-worker-{02..16}' \
    --compare reports/baseline/report.json --out reports/W1
```

### 1.3 Plan [operator]

```sh
bin/mu2edaq-dotfiles-deploy plan --hosts 'mu2e-mc1-worker-{02..16}' --all-accounts
```

Read-only: preflight, discovery (one probe session per host: as root on mgr and mc1-worker, which run every
account through `runuser` in that one session, login as mu2edaq or mu2eshift only after root was denied; as mu2edaq
or mu2eshift on the other classes; 1.12), home domains (all MC-2 hosts and mu2egateway01 share mu2e-mgr-01's home: one
domain per account, primary mgr-01; the MC-1 workers share `mu2e-mc1-worker-17.fnal.gov:/nfshome`: one domain per
account over the selected workers, primary mu2e-mc1-worker-17 when it is selected; DESIGN A.2), and the plan table.
Blocked targets and why: home not owned or not writable, `nologin` shell, git missing, no access path,
`E_DOWNGRADE` (installed newer: use rollback), `E_LOCK_STALE` (deploy never breaks a lock: look first),
`E_LOCK_HELD` (held after 3 re-checks 15 s apart). An account without a home is `absent` (`I_NO_HOME`), or `skipped`
(`E_HOME_MISSING`) where `config/accounts.yaml` expects it on that host class; nothing is created. Absent accounts
are `absent`, or `skipped` where `config/accounts.yaml` expects them on that host class; such an expected account is
taken out as absent only on its own view or the root path, never on a probe account's login session (otherwise it is
blocked, `E_UNREACHABLE`).

### 1.4 Sandbox (S-01..S-08) [operator]

```sh
bin/mu2edaq-dotfiles-deploy sandbox --targets mu2eshift@mu2e-mgr-01
bin/mu2edaq-dotfiles-deploy show-run <run-id>
```

Each target gets a throwaway home: the release is installed there (`--no-packages`), verified, and logged into
(`bash -l -i`, `sh -l`, `tcsh -l` where installed, `bash -c true`, 20 s each, with the update check off); then it is
uninstalled. The sha256 of the real home's managed paths before and after must be equal (`real_home.unchanged`;
otherwise `E_SANDBOX_LEAK`).

**How G2 is judged (contract 1.7).** Before the install the same four commands run with an *empty* throwaway home
(the baseline: only the host's system rc files, never the account's own or legacy ones). Each command runs
`sandbox_samples` times (5) in both homes. For each command:

| Field | Meaning |
|---|---|
| `median_ms`, `p95_ms` | nearest rank over the installed samples: the ceil(p/100 x n)-th smallest (n = 5: the 3rd and the 5th) |
| `baseline_median_ms`, `baseline_p95_ms` | the same over the empty-home samples |
| `added_ms_p95` | `p95_ms - baseline_median_ms`: what our environment adds, erring on the large side |
| `stdout_head`, `stderr_head` | the first 512 bytes of the first sample, redacted (principals, secrets, any run of 24+ token characters) |

- **Login time:** `added_ms_p95` of `bash -l -i` and of `tcsh -l` (where installed) must be below
  `sandbox_login_budget_ms` (250). Over it, the target stays `passed` with the warning `W_LOGIN_BUDGET` (exit 1), and
  the detail starts with "over the G2 login budget". Rerun the target before concluding: a busy host on one run is
  not a defect of the release. G2 needs no `W_LOGIN_BUDGET` on S-01..S-08.
- **Silence:** `sh -l` and `bash -c true` must print 0 bytes on stdout and on stderr in the installed home; any
  byte fails the target (`E_RC_SYNTAX`, the detail names the command and the byte counts). `bash -l -i` without a
  terminal prints bash's own job-control lines on stderr; compare its `stderr_head` with the baseline's: the
  difference is ours.
- **tcsh:** none of the surveyed hosts has tcsh; the result says `tcsh -l: not installed`.

```sh
bin/mu2edaq-dotfiles-deploy sandbox --version v0.9.1 --yes --targets mu2eshift@mu2e-mgr-01 --sandbox-samples 5
bin/mu2edaq-dotfiles-deploy show-run <run-id>      # the table per target and the interactive stderr heads
# added_ms_p95 per target and command, from the JSON form:
bin/mu2edaq-dotfiles-deploy show-run <run-id> --json | python3 -c 'import json, sys
for t in json.load(sys.stdin).get("sandbox", []):
    for s in t["sandbox"]["smoke"]: print(t["target"], s["cmd"], s.get("added_ms_p95"))'
```

The sandbox runs may follow each other directly: since 1.7 the pacing window is shared by every run (1.12), so the
next run waits for the previous runs' connections instead of tripping a host's limit.

The sandbox list: S-01 mgr-01 as mu2eshift, S-02 mu2e-trk-01 (NFS client), S-03 mc1-worker-05 login mode, S-03r
mc1-worker-05 as mu2etem root mode, S-04 mc1-cr-01 (AlmaLinux 10), S-05 mu2egateway01, S-06 mu2edaq04 (test stand),
S-07 g2gateway01, S-08 bundle transport (`--transport bundle`), S-10 `install --dry-run` across the fleet.

### 1.5 Canary and decision (C-01..C-06, gate G3) [operator]

```sh
bin/mu2edaq-dotfiles-deploy canary --version v0.9.0 --targets \
  mu2eextmon@mu2e-mgr-01,mu2eextmon@mu2e-trk-01,mu2eextmon@mu2egateway01,\
mu2etem@mu2e-mc1-worker-16,mu2etem@mu2e-mc1-worker-05,mu2eshift@mu2e-mc1-cr-04     # C-01..C-03, one run
```

A home domain's members are only the **selected** targets that share the home: a canary that names the primary
alone installs and verifies there only. Name member hosts known to mount the home (the baseline report's
`home_stat.fs_source` and inode) next to the primary; run `--dry-run` first and check that every member shows
ROLE `member` and PLAN `verify`, never a second `primary`. Members are verified with the class's access order:
`mc2` and `gateway` are login-only, so a member whose account does not authorize the operator's principal is
blocked `E_AUTH_DENIED` (2026-12-10: mu2eextmon on mu2e-trk-01 and mu2egateway01).

C-02's home is on the MC-1 NFS share (`mu2e-mc1-worker-17.fnal.gov:/nfshome`, DESIGN A.2), so the canary reaches
mu2etem on every MC-1 worker that mounts it, not only on mu2e-mc1-worker-16.

`canary` installs and verifies, writes `canary.json`, prints the checklist below and asks `go`, `no-go` or
`rollback` on the terminal; without a terminal it exits **5** (paused). With failures it exits 2 at once and stays
paused, so a rollback is still possible. Continue later:

```sh
bin/mu2edaq-dotfiles-deploy canary --resume <run-id> --decision go         # exit 0
bin/mu2edaq-dotfiles-deploy canary --resume <run-id> --decision no-go      # exit 4, installs stay, nothing more
bin/mu2edaq-dotfiles-deploy canary --resume <run-id> --decision rollback   # runs rollback --run <run-id> --yes
```

The checklist (DESIGN C.6), done by a person on a real terminal of the canary account:

1. Login prints no errors and shows the banner and version.
2. `PATH` contains `~/bin` and `~/.local/bin`; `manpath` contains the user man directories and
   `~/.mu2edaq/current/man`; `man mu2edaq-dotfiles` shows the installed release's page.
3. `klist` shows the group ticket in a private cache (`FILE:/tmp/krb5cc_<uid>_mu2e_*`).
4. `mu2e-whoami` shows your identity, and `git var GIT_AUTHOR_IDENT` is yours.
5. `mu2e-identity <other>` and then `mu2e-identity --clear` behave as expected.
6. `ssh-selector --version` works, and `ssh -G mu2e-trk-01` shows the expected options.
7. `mu2edaq-dotfiles status` and `mu2edaq-dotfiles verify` are clean.
8. `sh -l` and `tcsh -l` start (where tcsh is installed).
9. A new tmux window and a VNC terminal start.
10. `scp` prints nothing extra.
11. After the signed `v0.9.1`, the next login offers the update, and accepting it works (C-06).

C-05 is the rollback drill: run `rollback --run <canary run>` on purpose, check that the accounts are back on their
previous state (`status`, `verify`, a login), then install again. **G3 needs the user's explicit approval after the
pause**, plus 24 h without problems; the user also re-confirms D22/D23 (OD-16: `KRB_PURGE_SHARED=always` purges the
shared cache in VNC xterms too).

### 1.6 Waves (G4.n) [operator]

| Wave | Targets |
|---|---|
| W1 | MC-1 workers 02-16 |
| W2 | workers 01, 17 and 18, plus g2gateway01 |
| W3 | MC-2 subsystem accounts |
| W4 | mu2edaq, mu2eshift and mu2ecr01-06, **outside data taking**, then F-VNC (restart a spare VNC display) |
| W5 | consoles |
| W6 | mu2egateway01-03 |
| W7 | test stands |

The waves are host lists, but homes are shared (DESIGN A.2): W1 installs once per account into the MC-1 `/nfshome`
homes, which workers 01, 17 and 18 see as well where they mount it, so W2 mostly verifies; mu2egateway01 mounts
mu2e-mgr-01's `/home`, so W4 already reaches its mu2edaq and mu2eshift and W6 verifies them there.

Each wave, in this order:

```sh
bin/mu2edaq-dotfiles-deploy install --dry-run --wave W1 --hosts 'mu2e-mc1-worker-{02..16}' --all-accounts
bin/mu2edaq-dotfiles-deploy install --wave W1 --version v0.9.0 --hosts 'mu2e-mc1-worker-{02..16}' --all-accounts
bin/mu2edaq-dotfiles-report --all-accounts --hosts 'mu2e-mc1-worker-{02..16}' \
    --compare reports/baseline/report.json --out reports/W1
```

Gate G4.n: every reachable target at the release, no errors, any drift already documented, no login complaints
after one hour. An interrupted run continues with `install --resume <run-id>` (same targets and release).

The default drift policy of the fleet is `abort` (`config/fleet.yaml`): a target whose managed files were edited
since the last install is blocked, not overwritten. Look at it (`mu2edaq-dotfiles diff` on the account), move the
local change to `~/.mu2edaq/local/`, then rerun that target, or pass `--on-drift backup` (back up, then replace).

### 1.7 Print mode and ingest [operator]

When the ssh fan-out must run from a shell other than the tool's (another host, another ticket):

```sh
bin/mu2edaq-dotfiles-deploy install --print-commands --wave W3 --accounts mu2etrk,mu2ecalo --hosts mu2e-mgr-01
#   ! bash runs/20261209T101500Z-install-W3-1a2b/commands.sh        (exit 5: waiting for the operator)
bash runs/20261209T101500Z-install-W3-1a2b/commands.sh             # in the shell that holds the ticket
bin/mu2edaq-dotfiles-deploy ingest runs/20261209T101500Z-install-W3-1a2b
```

Each round of sessions becomes one `commands.sh` (sessions through one jump host under one `xargs -P <per_jump>`,
every session first taking one of the round's total-cap slots (`--parallel`, `limits.total`), so the groups side
by side never exceed it; a watchdog per
session, the exit status written last; a round never runs twice). `ingest` re-runs the deploy logic and answers the recorded rounds from their outputs, so it decides
exactly as a direct run would; when the next round is needed it prints the next `! bash` line. Without a ticket on
the tool's side the ticket check moves into `commands.sh`. `commands.sh` paces new connections per host as the
direct mode does (1.12; whole seconds, `runs/<id>/rate/<host>`, shared by every round of the run) and retries a
refusal on a host that accepted a session before (`out/<i>.throttled`).

### 1.8 Rollback of a run [operator]

```sh
bin/mu2edaq-dotfiles-deploy show-run <run-id>
bin/mu2edaq-dotfiles-deploy rollback --run <run-id> --dry-run
bin/mu2edaq-dotfiles-deploy rollback --run <run-id> --yes
```

The journal is walked backwards (only `step=install, outcome=installed` records). Per target, in the access mode
the install used: `install --version <previous tag> --allow-downgrade --on-drift backup` if it had a release; else
`uninstall --restore <the backup set this install wrote>` (or `--restore latest` when the set is unknown). A
target that had a development install before is `E_ROLLBACK_MANUAL`: on the account run
`mu2edaq-dotfiles rollback --to <release-id>`. If an earlier, interrupted first install split the legacy files
over two backup sets, `uninstall --restore latest` on the account restores all of them.

Rollback acts with the source run's settings (its `meta.json` snapshot; only options given on the rollback's own
command line, and `runs_dir`, override them) and gives each target the transport its install used (the source run's
`tasks.json`); an explicit `--transport git|bundle` wins. An install step journaled as `E_OUTCOME_UNKNOWN` (1.11) is
undone too. A `--local`/`--local-accounts` run is rolled back, resumed (`--resume`) or ingested only on the host
that ran it, and for `--local` only as the uid that ran it (exit 3 otherwise); `--allow-other-host` overrides that
for a home both hosts share.

### 1.9 Uninstall [operator]

```sh
bin/mu2edaq-dotfiles-deploy uninstall --restore latest --targets mu2eextmon@mu2e-mgr-01
```

Per home domain, the account's own `mu2edaq-dotfiles uninstall --restore latest`; a home without backups is
uninstalled without a restore.

### 1.10 Emergency: switch the managed environment off [operator] [anywhere]

```sh
bin/mu2edaq-dotfiles-deploy disable --hosts mu2e-mgr-01 --accounts mu2eshift          # ~/.mu2edaq/disable
bin/mu2edaq-dotfiles-deploy disable --host-only --hosts mu2e-trk-01 --accounts mu2etrk # disable.<shorthost> only
bin/mu2edaq-dotfiles-deploy enable --hosts mu2e-mgr-01 --accounts mu2eshift
```

`disable` needs no discovery and no release (it must work when GitHub does not). It uses one root session per host
whose class has a root path (`runuser`, no rc file read; on mu2e-mgr-01 that covers every MC-2 host through the NFS
home), else one login session per account with the remote command
`exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 /bin/sh -s`, which puts the bash stub into safe mode before anything
else runs and parses in tcsh as well. New shells then start in safe mode; running shells are not affected. By hand,
for one account:

```sh
ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'      # [anywhere] safe-mode bash
touch ~/.mu2edaq/disable                                                        # [account] then, in that shell
```

### 1.11 Reading a run [operator]

`bin/mu2edaq-dotfiles-deploy show-run <run-id>` (or `--json`), `runs/<run-id>/result.json`, and
`runs/<run-id>/journal.jsonl` (one JSON object per line: `run preflight session discovery plan confirm step decision
end`).

| Exit | Meaning |
|---|---|
| 0 | every target at the target version, or the operation done everywhere |
| 1 | some targets blocked, skipped or with a warning code |
| 2 | failures (2 even if others were blocked) |
| 3 | precondition failed, before a run directory exists; also any error that ends the tool (a run directory that cannot be created or read: `E_PRECONDITION`; an internal error: `E_INTERNAL`), never 1 |
| 4 | aborted: declined, interrupted, canary `no-go` |
| 5 | waiting for the operator: `! bash` line printed, or canary paused |
| 64 | usage |

Target statuses: `in-scope blocked skipped absent current installed would-install failed verified passed
uninstalled rolled-back disabled enabled would-rollback would-disable would-enable`.

A session that ended without its frame counts as never started (`blocked`) only when ssh never got there: reach
`auth_denied`, `dns`, `refused`, `unreachable`, `jump_down`, `throttled` (1.12), or a connect or banner timeout. Any other loss (a local
timeout, an ssh error after the payload was sent) may have run the account script: the target is `failed`, and for
install, uninstall and rollback the code is `E_OUTCOME_UNKNOWN`. `bin/mu2edaq-dotfiles-deploy verify` shows the real
state; `rollback --run` undoes such an install. The remote account script is bounded by `account_timeout =
kind_timeout - (10 + 2 x connect_timeout + 30)` (at least 10 s), so it stops before the local limit. With the defaults (verify 180 s, connect 15 s) a verify or status account gets 110 s (1.7: it was 10 s with verify 60).

Deploy-local codes (in `result.json` and the journal only):

| Code | Reading | Fix |
|---|---|---|
| `E_DOWNGRADE` | the installed version is newer than the target | use `rollback`, or `--version` the newer tag |
| `E_LOCK_HELD` | `install.lock` stayed held through the re-checks | someone is installing; wait, look at `mu2edaq-dotfiles status` on the account, rerun the target |
| `E_SANDBOX_LEAK` | the sandbox changed the real home | stop; compare the home with its backup; report it (a defect) |
| `E_ROLLBACK_MANUAL` | the previous install was a development tree | `mu2edaq-dotfiles rollback --to <id>` on the account |
| `E_SWITCH_FAILED` | `disable`/`enable` failed on that account | the out-of-band line of 1.10, by hand |
| `E_NOT_PROCESSED` | the run ended before this target was reached | `install --resume <run-id>` |
| `E_PRECONDITION` | a preflight check failed | the detail names it (ticket, tag, trust list) |
| `E_PAYLOAD` | the payload did not run (reserved code 105, undecodable) | rerun; if it persists, look at the account's rc files consuming stdin |
| `E_NETWORK` | the target could not fetch the release | `--transport bundle` for that host |
| `E_DOMAIN_MIXED_SSH_CLASS` | the home domain's hosts map to different ssh classes (the detail names them): one install would write one `~/.ssh` for all; no session was opened | give those hosts one ssh class in `config/host-classes.yaml` (a rule's `ssh_class`), `python3 tools/render-config.py`, release, rerun |
| `E_TICKET` | no Kerberos ticket, or too short | `kinit` |
| `E_CHECKOUT` | the checkout does not hold the tag, or is unusable | `git fetch --tags`, `--checkout DIR` |
| `E_CONFIG`, `E_INVENTORY`, `E_SSH_CONFIG` | settings, inventory or the per-run ssh configuration are invalid | `--show-config`; `MU2EDAQ_DOTFILES_INVENTORY`; a runs directory without spaces |
| `E_REPLAY` | `ingest` found recorded outputs that do not match the run | do not edit run directories; start a new run |
| `E_OUTCOME_UNKNOWN` | the session of an install, uninstall or rollback ended after its payload was sent but before its frame: the step may have run | `bin/mu2edaq-dotfiles-deploy verify` on the target; rerun it, or `rollback --run <run-id>` (which undoes it) |
| `E_INTERNAL` | the tool itself failed (exit 3, one line; `MU2EDAQ_DOTFILES_DEBUG=1` adds the traceback) | rerun with `MU2EDAQ_DOTFILES_DEBUG=1` and report it (a defect) |
| `W_VERSION` | installed version differs, not older | informational; `install` brings it to the target |
| `W_LOGIN_BUDGET` | sandbox: an interactive smoke login (`bash -l -i`, `tcsh -l`) added `sandbox_login_budget_ms` or more over the empty-home baseline (p95 against the baseline median) | `show-run <run-id>` for the samples and heads; rerun the target; if it holds, profile the login (`MU2EDAQ_DOTFILES_TRACE=1`) before G2 |

### 1.12 Connection pacing, throttling and root mode on multi-account hosts [operator]

**The fact.** mu2e-mgr-01 limits the rate of *new* ssh connections per source address. On 2026-12-09 (10:37 CST) a
login-mode `mu2edaq-dotfiles-report --hosts mu2e-mgr-01` (21 accounts, through mu2egateway01) opened about four
connections within seconds (the probe and three account sessions); every later connection was refused on the
gateway-to-mgr-01 leg for about 50-60 s, after which a single ssh worked again. The client saw `channel 0: open
failed: connect failed: Connection refused` or `Connection closed by UNKNOWN port 65535`; 16 accounts were reported
`E_UNREACHABLE` ("refused") and the run exited 3. The throttled source is the **gateway's** address, so a burst
blocks every user's new connections into mgr-01 for that minute, not only the tool's.

**Root first on multi-account hosts** (user decision 2026-12-09, INTERFACES 17.1). `config/fleet.yaml` orders
`[root, login]` for `mgr` and `mc1-worker`. In root mode one session per host and step runs every selected account
through `runuser -u ACCOUNT -- env -i ...` (no rc file read; each account's files are written by that account), so
the report, discovery, pre-state, install and verify cost one connection to mgr-01 per step instead of 21. Login is
the fallback, tried only when root is denied (`auth_denied`, or the reserved 103 no `runuser` / 104 not uid 0), so
a host whose root login is not authorised for you still works through the accounts' own `~/.k5login`. `--access
root` forces root for a whole selection; `--access login` is still possible, and paced:

```sh
bin/mu2edaq-dotfiles-report --hosts mu2e-mgr-01 --out reports/mgr01            # root first: 1 connection
bin/mu2edaq-dotfiles-deploy install --hosts mu2e-mgr-01 --all-accounts --version v0.9.1   # 1 per step
bin/mu2edaq-dotfiles-report --access login --hosts mu2e-mgr-01 -v               # 21 connections, paced (~7 min)
```

**Pacing.** Both tools start at most `connect_rate_per_host` (3) new connections per target host per
`connect_rate_window_s` (60 s), counting every round of the run (the discovery probe and the sessions after it) and
every retry; a held session waits in its host's queue while other hosts go on. The caps (`--parallel`,
`--per-jump`, `--per-host`) still apply on top. The tools cannot see other users' connections through the same
gateway, so the default stays below the observed limit; slow down further with `--connect-rate-per-host 2
--connect-rate-window-s 90` when the gateway is busy. `--connect-rate-per-host 0` turns pacing off (do not, for
mgr-01).

**Throttled sessions.** A refusal (or a dead forward through the jump host's ControlMaster) from a host that
accepted a connection earlier in the run is classified `throttled`, not `refused`: the session is retried after
`throttle_backoff_s` (65 s, longer than mgr-01's window) at most `throttle_retries` (2) times, then the target is
unreachable (`E_UNREACHABLE`, reach `throttled`). A host that refuses from its first connection is reported
`refused` at once. Throttling never triggers the root fallback (only `auth_denied` does). Where to see it:

- report: info `I_THROTTLED` on each target with a throttled attempt (`access[].reach = "throttled"`), a run
  warning with the count, `-v` prints every hold and retry;
- deploy: journal `session` records `throttled` (count) and `throttles` (each retried attempt with its backoff),
  `end.throttled`, `result.json` `summary.throttled_sessions`, and a summary line on stderr; holds and retries are
  printed on stderr as they happen.

Settings (`limits.*` in `config/fleet.yaml`, `MU2EDAQ_DOTFILES_*`, or the command line of both tools):

| Setting | Default | Option | Environment |
|---|---|---|---|
| `connect_rate_per_host` | 3 | `--connect-rate-per-host N` | `MU2EDAQ_DOTFILES_CONNECT_RATE_PER_HOST` |
| `connect_rate_window_s` | 60 | `--connect-rate-window-s S` | `MU2EDAQ_DOTFILES_CONNECT_RATE_WINDOW_S` |
| `throttle_backoff_s` | 65 | `--throttle-backoff-s S` | `MU2EDAQ_DOTFILES_THROTTLE_BACKOFF_S` |
| `throttle_retries` | 2 | `--throttle-retries N` | `MU2EDAQ_DOTFILES_THROTTLE_RETRIES` |

If a run was throttled anyway: wait a minute (the window), rerun only the unreachable targets (`--targets` or
`--hosts`), in root mode where the class allows it.

**Across runs, jump hosts and connect timeouts (contract 1.7).** On 2026-12-09 seven sandbox runs followed each other
within 75 s; each paced only its own connections, and the window counted target hosts only, never the jump host a
session reaches first. Then the direct probe of g2gateway01 (S-07) ended after 33 s with ssh exit 255 and nothing on
stderr. That probe had attached to the ControlMaster the previous runs' ProxyJump hops (as mu2edaq) had left on
g2gateway01 (same `ControlPath`), and a ControlMaster client prints nothing when its master dies. Now:

- every run of either tool on this account shares one window, kept in `~/.cache/mu2edaq-bootstrap/pacing-state.json`
  (starts and the last accepted connection per host; claimed under a lock, so concurrent runs count each other).
  Delete the file to forget the history; `--pacing-state none` paces a run on its own;
- a session through a jump host counts as a new connection to the jump host as well, unless a live ControlMaster
  carries it (the tools ask the control socket; `commands.sh` runs `ssh -O check`); the hold message names the jump
  host;
- direct sessions never use a ControlMaster (`-o ControlPath=none`), so a failed probe records ssh's own message,
  and the discovery detail carries it (`the host did not answer (timeout: ssh: connect to host ... Connection timed
  out)`); an ssh exit 255 without any message is said as such;
- a connect timeout of ssh itself on a host that accepted a connection within `connect_rate_window_s` before the
  attempt (in this run or another) is `throttled` too and retried after the backoff: a limit that drops new
  connections instead of refusing them. For a jumped session the jump host is judged when the hop's own message
  names it. Each retry is judged by its own start, so a host that stays silent past the backoff ends as a timeout.

| Setting | Default | Option | Environment |
|---|---|---|---|
| `pacing_state` | `~/.cache/mu2edaq-bootstrap/pacing-state.json` | `--pacing-state FILE` (`none`: off) | `MU2EDAQ_DOTFILES_PACING_STATE` |
| `sandbox_samples` | 5 | `sandbox --sandbox-samples N` | `MU2EDAQ_DOTFILES_SANDBOX_SAMPLES` |
| `sandbox_login_budget_ms` | 250 | `sandbox --sandbox-login-budget-ms MS` | `MU2EDAQ_DOTFILES_SANDBOX_LOGIN_BUDGET_MS` |

---------------------------------------------------------------------------------------------------------------

## 2. Issue codes and their fixes

`mu2edaq-dotfiles status` (account) and `mu2edaq-dotfiles-report` (fleet) use one table of 50 codes
(`src/mu2edaq_bootstrap/report/rules.py`, DESIGN C.2): `E_` error, `W_` warn, `I_` info. The local status never emits
the fleet-only codes (`E_UNREACHABLE E_AUTH_DENIED E_HOME_MISSING E_TAG_MISMATCH W_KEYTAB_KINIT_FAILED
I_ACCOUNT_ABSENT I_NO_HOME I_ROOT_PATH_USED I_SHARED_HOME I_ACTIVE_SESSIONS I_THROTTLED W_DOMAIN_MIXED_SSH_CLASS`).
Commands in the Fix column run
**[account]** unless they start with `bin/` (**[operator]**).

### Errors

| Code | Reading | Fix |
|---|---|---|
| `E_UNREACHABLE` | host or account not reachable (also: root path without `runuser`, or not uid 0, and no login fallback; or every attempt throttled, reach `throttled`) | check the host (`ssh -v`), the jump host and `--jump-user`; rerun with `--hosts HOST`; throttled: wait a minute, rerun in root mode (1.12) |
| `E_AUTH_DENIED` | every access mode was denied | valid ticket; your principal in the account's `~/.k5login`; `--access root` where the class allows it |
| `E_HOME_MISSING` | the home does not exist where the account is expected (the staged status describes it and exits 4; no other issue is reported for the target) | create it with the right owner (Ansible `fix_home_ownership`, or `mkhomedir_helper ACCOUNT`); deploy skips the target until then |
| `E_HOME_NOT_OWNED` | the home is not owned by the account (when the account cannot even enter it, e.g. `root:root 0750`, the status says only this and `E_HOME_NOT_WRITABLE`, `home_stat.enterable` false, exit 4) | `chown ACCOUNT: HOME` (Ansible `fix_home_ownership`); until then only the root path works |
| `E_HOME_NOT_WRITABLE` | the account cannot write its home | mode, read-only mount, full filesystem (`df -h HOME`) |
| `E_SHELL_INVALID` | missing or `nologin` login shell | a valid shell (`/bin/bash`) in passwd/LDAP |
| `E_GIT_MISSING` | git is not installed | `dnf install git` (install, update and the update check need it) |
| `E_CLONE_BROKEN` | `~/.mu2edaq/bootstrap` is not a usable clone, or (first install) its work tree is not clean | move it aside (`mv ~/.mu2edaq/bootstrap ~/.mu2edaq/bootstrap.broken.$(date -u +%Y%m%dT%H%M%SZ)`) and reinstall (`bin/mu2edaq-dotfiles-deploy install --targets ACCOUNT@HOST`) |
| `E_TAG_MISMATCH` | the installed or cloned commit differs from the release tag's commit | do not trust this install: `mu2edaq-dotfiles verify`, then reinstall from the verified tag; investigate how the commit got there |
| `E_MANIFEST_CORRUPT` | MANIFEST missing, unreadable, malformed, or not matching `INSTALLED.json` | `~/.mu2edaq/current/bin/mu2edaq-dotfiles repair` (never the clone's tool, 3.1) |
| `E_RC_SYNTAX` | a login file or a `local/` drop-in has a syntax error | `mu2edaq-dotfiles doctor` names it; fix the file under `~/.mu2edaq/local/`, or `mu2edaq-dotfiles repair` for a managed one |
| `E_LOCK_STALE` | an install or check lock was left by an interrupted run | `mu2edaq-dotfiles repair` (a new install breaks a stale lock; deploy never does) |
| `E_TOOL_BROKEN` | a tool or package is present but fails or is too old, or the staged status failed | `mu2edaq-dotfiles doctor`; `mu2edaq-dotfiles install --packages-only`, or fix what the detail names |
| `E_INSTALL_FAILED` | `current` dangles, or a `releases/*.tmp` was left with a free lock | `mu2edaq-dotfiles repair`, or `mu2edaq-dotfiles rollback` |
| `E_TRUST` | a `rejected:*` update candidate, a signed install without pinned signers, or an unpinned signer | do not install; see 3.4; reinstall with `--trust-fingerprint` only after checking the key out of band |

### Warnings

| Code | Reading | Fix |
|---|---|---|
| `W_NOT_INSTALLED` | not installed | `bin/mu2edaq-dotfiles-deploy install --targets ACCOUNT@HOST --version vX.Y.Z` |
| `W_UPDATE_AVAILABLE` | a newer release exists (never for `dev-*`) | the next wave, or accept the login prompt |
| `W_DRIFT` | managed files differ from the MANIFEST (also package drift) | `mu2edaq-dotfiles diff`; move the change to `~/.mu2edaq/local/`; `mu2edaq-dotfiles repair` |
| `W_LEGACY_BLOCK` | a `# >>> mu2edaq-controlroom >>>` block is still in a login file | move it to `~/.mu2edaq/local/env.sh` (install does this) |
| `W_LEGACY_FILES` | hand-edited legacy files, stale helpers (`~/bin/get_krb_*`, `set_git_env.sh`), or pristine legacy files left on an installed home (`~/.aliases`) | review, move wanted content to `~/.mu2edaq/local/`; originals are in `~/.mu2edaq/backups/` |
| `W_KEYTAB_MISSING` | the group keytab is missing (group accounts only) | install `~/.krb5/ACCOUNT.keytab` (0600) or set `KRB_FALLBACK_KEYTAB`; the group kinit is skipped until then |
| `W_KEYTAB_PERMS` | a keytab readable by others or not owned by the account | `chmod 600`, owner the account |
| `W_KEYTAB_PRINCIPAL_UNKNOWN` | a keytab holds principals not in `config/kerberos-principals.yaml` | find where the keytab came from; only group principals belong there |
| `W_KEYTAB_KINIT_FAILED` | `kinit -k` with the group keytab failed (opt-in check) | compare the key version (`klist -k`) with the KDC; refresh the keytab from Vault |
| `W_K5LOGIN_MISSING` | `~/.k5login` is missing (group accounts only) | create it (owner the account, 0644 or stricter) with the operators' principals |
| `W_K5LOGIN_PERMS` | `~/.k5login` foreign-owned or group/other-writable | `chmod 644`, owner the account |
| `W_K5LOGIN_MALFORMED` | malformed or duplicate lines | one `principal@REALM` per line, no duplicates |
| `W_SSH_PERMS` | `~/.ssh`, its config or private keys have unsafe permissions | `chmod 700 ~/.ssh`, `chmod 600 ~/.ssh/config ~/.ssh/id_*` (not `.pub`) |
| `W_SSH_CONFIG_PARSE` | `ssh -G` rejects `~/.ssh/config` | check `~/.ssh/config.local`; `mu2edaq-dotfiles repair` |
| `W_SSH_EXPECTATION` | ssh does not resolve as `config/ssh-expectations.yaml` says | `ssh -G -T DEST true </dev/null`; look for overrides in `~/.ssh/config.local` (they win, by design) |
| `W_SSH_SELECTOR` | ssh-selector or its inventory is missing (where cluster-tools is released) | `mu2edaq-dotfiles install --packages-only` |
| `W_TOOL_MISSING` | a required tool, or a released package, is missing | `mu2edaq-dotfiles install --packages-only`, or the OS package |
| `W_SECRET_IN_DOTFILE` | secret-looking exports in login files, or a `secrets.env` wider than 0600 | move them to `~/.mu2edaq/secrets.env` (0600) or Vault, remove them from the file, **rotate the secret** |
| `W_SHARED_VAULT_TOKEN` | a shared `~/.vault-token` exists | remove it; `mu2e-vault-login` keeps the token in the shell only |
| `W_VAULT_UNREACHABLE` | OpenBao on mu2e-mgr-01:8200 not reachable; the report's detail ends with the reason from curl's exit status (host record `vault.reason`, `vault.curl_rc`) | by reason: `refused` (7) or `timeout` (28): port 8200/tcp on mu2e-mgr-01 is not open to this host, fix firewalld on mu2e-mgr-01 or the network ACL between them (a REJECT gives refused, a DROP timeout); `tls` (35, 51, 53, 54, 58, 59, 60, 64, 66, 77, 80, 82, 83, 90, 91): this host does not trust the server certificate, install the issuing CA (`/etc/pki/ca-trust/source/anchors/`, `update-ca-trust`); `dns` (6): the host's resolver; `other:<rc>`: curl(1) EXIT CODES. Check from the host with `curl -sv https://mu2e-mgr-01.fnal.gov:8200/v1/sys/health`; without a reason (an older collector): is openbao up, is port 8200 reachable |
| `W_UPDATE_CHECK_FAILING` | the background update check fails (`error:*` in `state/latest`) | GitHub reachability, then `mu2edaq-dotfiles update --check`; `error:no-pinned`: 3.4 |
| `W_BACKUPS_LARGE` | `~/.mu2edaq/backups` above 256 MiB or 30 sets | prune old sets after review (never automatic) |
| `W_DOMAIN_MIXED_SSH_CLASS` | the hosts of one home domain map to different ssh classes (detail: `<host> <class>, ...`); deploy refuses the domain (`E_DOMAIN_MIXED_SSH_CLASS`) | give those hosts one ssh class in `config/host-classes.yaml` (the ssh class follows the home domain: e.g. `mu2egateway*` is `mc2` because mu2egateway01 mounts mgr-01's `/home`), re-render, release |
| `W_HOME_ID_CONFLICT` | the `home-id` marker belongs to another home (copied home) | `rm ~/.mu2edaq/state/home-id`; the next install writes a new one |
| `W_CCACHE_SHARED` | a person's ticket sits in the shared cache, or this shell uses it | `kdestroy` that cache, or `mu2edaq-dotfiles doctor --clean-caches` |
| `W_STALE_CACHES` | expired or empty private caches | `mu2edaq-dotfiles doctor --clean-caches` |
| `W_DISABLED` | a kill switch is set | fix the reason, then `mu2edaq-dotfiles enable [--host]` |
| `W_TCSHRC_SHADOW` | `~/.tcshrc` exists and shadows the managed `~/.cshrc` | move its content to `~/.mu2edaq/local/*.csh`, remove the file |

### Information

| Code | Reading | Fix |
|---|---|---|
| `I_ACCOUNT_ABSENT` | the account does not exist on the host | none, unless `config/accounts.yaml` expects it on this class (the detail says so): then create it |
| `I_NO_HOME` | no home on this host, not expected (a passwd entry without a home, as mu2ecrv and mu2ecr01..06 on mu2e-mc1-worker-05 in the 2026-12-09 baseline) | none; deploy skips the target |
| `I_ROOT_PATH_USED` | login was denied; the root path was used | add your principal to `~/.k5login` if login access is wanted |
| `I_SHARED_HOME` | the home is one domain over several hosts | none; one install per domain |
| `I_K5LOGIN_OPERATOR_ABSENT` | the `--operator-principal` is not in `~/.k5login` | add it if that operator needs login access |
| `I_ACTIVE_SESSIONS` | the account has active sessions | coordinate before installing; running shells keep the old environment |
| `I_THROTTLED` | the host's new-connection rate limit refused a session, which was retried after the backoff | none if collected; prefer `--access root` on multi-account hosts, or slower pacing (1.12) |

---------------------------------------------------------------------------------------------------------------

## 3. Account runbook

### 3.1 A login is broken

Symptoms: errors at login, a shell that exits, scp or otsdaq failing with unexpected output. In order of escalation:

```sh
# 1. [anywhere] a safe-mode bash, whatever the account's login shell (bash or tcsh):
ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'
#    a safe-mode tcsh for a tcsh account:
ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 tcsh -l'

# 2. [account] in that shell: switch the managed environment off for new shells, or go back one release
touch ~/.mu2edaq/disable                  # or: mu2edaq-dotfiles disable   (--host: this host only)
mu2edaq-dotfiles rollback

# 3. [account] restore the managed files and the release (drifted files are backed up first)
~/.mu2edaq/current/bin/mu2edaq-dotfiles repair
#    current missing or dangling: the same tool of an installed release (ls ~/.mu2edaq/releases)
~/.mu2edaq/releases/<release-id>/bin/mu2edaq-dotfiles repair

# 4. [account] when fixed
mu2edaq-dotfiles enable && exec bash -l
```

Why the first line works: bash started by sshd for a command reads `~/.bashrc`, and the `.bashrc` stub goes to safe
mode when its command string contains `MU2EDAQ_DOTFILES_DISABLE=1`; tcsh runs the command even when its `.cshrc`
fails; `env(1)` then starts the login shell with the variable in its environment, so every stub takes safe mode.
The older form `'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'` is "Command not found" in a tcsh login shell: do not
use it. From the operator side, `bin/mu2edaq-dotfiles-deploy disable` does the same through the root path (1.10).

Run `repair` from an installed release, never from the clone `~/.mu2edaq/bootstrap`: the clone's work tree is not
verified code (a release is `git archive` of a verified commit and integrity-checked at every login). When repair
has to re-create a missing clone, it checks out only the installed commit, and only after the installed release's
verifier accepted the installed tag; otherwise the clone is left without a checkout (exit 6, or 4 for an
environment failure such as a timeout).

Safe mode is announced in interactive shells by one line,
`mu2edaq-dotfiles: SAFE MODE (<reason>): system defaults only; run mu2edaq-dotfiles doctor`, reason one of `env`,
`cmdline`, `file` (`~/.mu2edaq/disable`), `host-file` (`disable.<shorthost>`), `no-runtime` (`current` missing or
dangling), `no-bashrc`. It gives the system defaults plus `~/.local/bin` first and `~/bin`,
`~/.mu2edaq/current/bin` last in `PATH`; nothing else.

**tcsh specifics.** tcsh cannot contain an error: an error in any csh file (a fragment, a `~/.mu2edaq/local/*.csh`
file, an `eval`) skips the rest of the csh startup, the tail included; the shell itself works. `echo $_mu2edaq_frag`
names the file that failed. After such an aborted startup `source ~/.cshrc` does nothing until
`unset _mu2edaq_rc`; starting a new shell is the normal remedy. A non-interactive tcsh stays silent and still runs
its command.

### 3.2 Reading the login output

- **Banner** (login shells; `BANNER=login|always|never`):
  `mu2edaq-dotfiles v0.9.0 | mu2eshift@mu2e-mgr-01 | person anorman (krb5-login) | krb5 mu2eshift/... | vault off`.
- **Integrity.** The first login shell in a terminal session that sees drift prints the full list and
  `Restore: mu2edaq-dotfiles repair (local copies are backed up) / local changes belong in ~/.mu2edaq/local/`;
  afterwards one line `N managed file(s) differ from release v0.9.0 (mu2edaq-dotfiles verify)`.
  `manifest missing: run mu2edaq-dotfiles repair` for a missing or corrupt MANIFEST.
- **Locks.** `install in progress by <who>@<host>` (integrity and prompt skipped); `previous install interrupted;
  run mu2edaq-dotfiles repair`.
- **Updates.** `vX is available (signature verified): mu2edaq-dotfiles update --to vX`, the `[y/N]` prompt, or
  `vX is available, but the clone ~/.mu2edaq/bootstrap is missing: run mu2edaq-dotfiles repair`.
- **Security.** `SECURITY: release tag vX was rejected (<reason>) and is not offered; tell the DAQ experts` (login
  shells): see 3.4.
- **Session warnings** (one line each, from `mu2edaq-session`): `group kinit of P failed (...)`, `no group ticket:
  <why>`, `no Vault token: <why>` (only with `VAULT_LOGIN=on`).
- **Helper output refused** (tcsh): `mu2edaq-dotfiles: <helper> printed something that is not csh code; ignored`.

### 3.3 The update prompt and the snooze [account]

At an interactive login, after everything else, the tail may ask
`mu2edaq-dotfiles: install v0.9.1 now? (signature verified) [y/N]` (15 s). `y` runs
`~/.mu2edaq/current/bin/mu2edaq-dotfiles update --to v0.9.1 --from-prompt`: the **installed** release fetches,
verifies and installs the new one; start a new shell afterwards. Anything else, a timeout or Ctrl-C snoozes that
version (and older ones) for 24 h in `~/.mu2edaq/state/update-snooze`; a newer version asks again. The prompt only
appears on a real terminal (not in emacs, not with `TERM=dumb`), with the clone present and the install lock free.

```sh
mu2edaq-dotfiles update --check                  # what would be installed, verified now
mu2edaq-dotfiles update --to v0.9.1              # install it without waiting for a login
echo 'MU2EDAQ_DOTFILES_UPDATE_MODE=notify' >> ~/.mu2edaq/dotfiles.env   # notice only, never ask (off: nothing)
MU2EDAQ_DOTFILES_NO_PROMPT=1 bash -i             # one shell without the prompt (scripted sessions)
rm ~/.mu2edaq/state/update-snooze                # ask again at the next login
~/.mu2edaq/current/libexec/mu2edaq-update-check --force && cat ~/.mu2edaq/state/latest
```

### 3.4 `state/latest`: rejected candidates and failing checks [account]

`~/.mu2edaq/state/latest` is `<status> <tag> <tagobj> <commit> <epoch> <host>`.

- `ok-verified` / `ok-unverified` / `none`: normal (`ok-unverified` = the install lock was busy; no prompt).
- `rejected:<reason>`: the newest candidate **failed a trust rule**; nothing is offered and login shells print the
  SECURITY line. Reasons: `unsigned` (no OpenPGP signature: someone pushed an unsigned `v` tag), `unpinned`
  (signed by a key this account does not pin: a missed key rotation, or a foreign key), `bad-sig`, `err-sig`,
  `no-pubkey`, `expired-key`, `revoked-key`, `expired-sig`, `verify-failed`, `no-validsig` (signature problems),
  `version-mismatch` (`VERSION` differs from the tag), `name-mismatch`, `not-a-commit`, `bad-tag-object`,
  `no-version`. Action: tell the DAQ experts; an expert checks the tag from a clean operator checkout with
  `runtime/libexec/mu2edaq-verify-tag . vX.Y.Z --pinned config/release-signers.fpr --home "$(mktemp -d)"`. An
  unsigned or wrongly signed tag on GitHub is deleted and replaced by a correctly signed release; never "fix" an
  account by passing an unverified `--trust-fingerprint`.
- `error:<reason>`: the check itself could not run (retried every 4 h, no prompt, `W_UPDATE_CHECK_FAILING`):
  `ls-remote`, `fetch`, `timeout` (GitHub unreachable, or a GnuPG lock left on an NFS home by a gpg killed on
  another host: it clears when a check runs on that host), `no-clone` (`mu2edaq-dotfiles repair` re-clones),
  `no-git`, `no-gpg`, `bad-remote` (`UPDATE_REMOTE`), `state`, `verify`.
- **`error:no-pinned`**: `~/.mu2edaq/state/trust-pinned/signers.fpr` is missing or empty, so nothing can be
  verified. Causes: a development install (it never pins), a deleted state directory, an install killed between its
  `current` swap and its trust step, an install whose release carried no trust list. Clear it with a signed install
  that pins, after checking the fingerprint out of band. The installed version works too: an identical reinstall is
  a no-op (no new release, no backup; a history line only when none names the release yet) that still pins a
  missing or empty list (contract 1.5, BS-004):

  ```sh
  # [account] FPR checked against config/release-signers.fpr of your own checkout
  mu2edaq-dotfiles install --version vX.Y.Z --trust-fingerprint "$FPR"     # the installed vX.Y.Z, or a newer one
  ~/.mu2edaq/current/libexec/mu2edaq-update-check --force && cat ~/.mu2edaq/state/latest
  ```

  The pin follows the rule of every activation (INTERFACES 11): the release's own `trust/` list becomes the pinned
  list only because the tag verified with a signer `--trust-fingerprint` pinned. Without the flag nothing in the home
  vouches for a signer, and the install stops with exit 6 "no pinned release signers", changing nothing. The
  reinstall replaces the manual copy of `~/.mu2edaq/current/trust/` that this section described before 1.5: it
  re-verifies the tag against the fingerprint you checked instead of trusting the files in the home.

### 3.5 Local changes: where they go [account]

Never edit the managed files (`~/.bashrc`, `~/.bash_profile`, `~/.bash_logout`, `~/.profile`, `~/.cshrc`,
`~/.login`, `~/.logout`, `~/.gitconfig`, `~/.ssh/config`): the integrity check reports the change, `repair` and
the next update replace it (with a backup).

| File | Read | Use for |
|---|---|---|
| `~/.mu2edaq/local/env.sh` (`.csh`) | every shell, ENV phase | environment variables everyone needs, also `ssh host cmd`. Builtins only and silent: its output is discarded in non-interactive shells; no `$(...)`, no commands that fork or block |
| `~/.mu2edaq/local/interactive.sh` (`.csh`) | interactive shells, after all fragments, before the tail | aliases, `PS1`, `SSH_SELECTOR_CONFIG`, anything for people at a terminal |
| `~/.mu2edaq/local/functions.d/*.sh` (`.csh`) | interactive shells | define-only function files (a person runs theirs by name) |
| `~/.mu2edaq/local/logout.sh` (`.csh`) | logout | cleanup; never `kdestroy` (other shells and tmux use the cache) |
| `~/.gitconfig.local` | every git | local git settings and `safe.directory` |
| `~/.ssh/config.local` | every ssh, before the managed configuration | local ssh options; read first, so it wins |

Each `local/*.sh` may have a `.bash` twin used under bash. In all of them `exit`/`logout` are ignored with a
warning, a `set -e`/`-u` is reverted and a `cd` is undone (sh/bash; tcsh cannot contain errors, 3.1).

**Never turn on `set -e` or `set -u` in a local file, and never use `${VAR?}`.** The drivers revert the options only
after the file returns, so a failure *inside* that file is not contained: a nounset error or `${VAR?}` ends the
command list of every script that sources `~/.bashrc` or `~/.profile` (`bash -c '. ~/.bashrc; cmd'`, otsdaq
scripts), and an errexit failure ends dash and bash 3.2. No in-process form can contain it (contract 1.4, INTERFACES
4). `mu2edaq-dotfiles doctor` names every local drop-in that turns on `set -e`/`-u`, `set -o errexit`/`nounset` or
uses `${VAR?}`; move such code into a script the drop-in runs, or test the variable with `${VAR:-}`.

**git.** Write local settings with `git config --file ~/.gitconfig.local ...`, never `git config --global`
(that edits the managed `~/.gitconfig`, which then shows as drift and is replaced by the next update):

```sh
git config --file ~/.gitconfig.local --add safe.directory /path/to/checkout
git config --file ~/.gitconfig.local core.editor vim
```

The first install moved the `safe.directory` entries of a legacy `~/.gitconfig` there already, and dropped its
`[user]` block (the identity is per shell, 3.6).

**ssh.** `~/.ssh/config.local` is read first and wins for every option it sets. It cannot add keywords to
`IgnoreUnknown` (ssh keeps the first `IgnoreUnknown` it reads); ask for an addition to the managed line instead.
`mu2edaq-dotfiles status` reports an override that changes a checked route as `W_SSH_EXPECTATION`, by design.

**Knobs for this account** go into `~/.mu2edaq/dotfiles.env` (`man dotfiles.env`), one
`MU2EDAQ_DOTFILES_<KNOB>=value` per line in column 1, no quotes; start a new shell afterwards.
`mu2edaq-dotfiles doctor` lists the lines the login shells ignore.

```sh
MU2EDAQ_DOTFILES_SKIP=60-prompt               # skip fragments by name (space-separated)
MU2EDAQ_DOTFILES_TRACE=1                      # per-fragment timing on stderr (interactive shells)
```

`mu2edaq-dotfiles doctor --timing` prints the per-fragment timing of an interactive shell.
csh limits: a non-interactive tcsh never reads `dotfiles.env` (no fork-free way to read a file in csh), and list
knobs (`PATH_PREPEND`, `PATH_APPEND`, `MANPATH_PREPEND`) with blanks in an entry are not supported in csh.

### 3.6 Identity, Kerberos and Vault [account]

```sh
mu2e-whoami                     # person, source, tty; git author/committer; cache and principal; Vault; version
mu2e-identity anorman           # git author/committer and ssh key of anorman for THIS shell (bound to this tty)
mu2e-identity anorman --krb     # the same after kinit anorman@FNAL.GOV into a new private cache (password)
mu2e-identity --clear
mu2e-vault-login                # Vault token for this shell: kinit the person into a temporary cache, SPNEGO login
mu2e-krb IDENTITY               # a service identity's ticket from Vault (needs mu2edaq-kerberos >= 1.3.0)
mu2e-krb --list | --back | --group
```

- **`person none` after `ssh -K`** on a host with `default_ccache_name = KEYRING:persistent:%{uid}` (mu2e-mc1-worker-17,
  -18; `echo $KRB5CCNAME` is empty, `klist` shows `Ticket cache: KEYRING:persistent:<uid>:<uid>`): since 0.9.3 the
  person is captured from that cache when its krbtgt ticket is *forwarded* (`klist -f` shows `f` in the flags) and
  (only if `KRB_COLLECTION_WINDOW` > 0) started within that many seconds, in a login shell with `SSH_CONNECTION` set.
  No person usually means the login did not forward credentials (plain `ssh` without `-K`/`GSSAPIDelegateCredentials`),
  a window is set and the ticket is older, or `KRB_COLLECTION_PERSON=off`. The forwarded ticket is destroyed in the
  collection (also under `KRB_PURGE_SHARED=never`). Two people logging in to one account within the window can see
  the earlier shell capture the later person (INTERFACES §10); set `MU2EDAQ_DOTFILES_KRB_COLLECTION_PERSON=off` in
  `~/.mu2edaq/dotfiles.env` to disable.
- At login the person comes from the delegated ticket of the ssh login (`krb5-login`); that ticket is destroyed and
  the group keytab's ticket goes into a private cache `FILE:/tmp/krb5cc_<uid>_mu2e_*` that survives logout (tmux,
  nohup). `klist` shows it. Private caches accumulate; `mu2edaq-dotfiles doctor --clean-caches` removes the
  account's expired ones. The group cache is never destroyed at logout (D18).
- **A person's own TGT ends with the login** (contract 1.4). The `--krb` cache of `mu2e-identity <you> --krb` is
  destroyed when the login shell of that terminal exits (`~/.bash_logout`, `~/.logout`: `mu2edaq-identity identity
  --logout`, silent); a nested shell's exit leaves it. Otherwise every later user of the account could read it. A
  `--krb` ticket made in a shell that runs no logout file (a VNC xterm started without `-ls`) survives its shell:
  `mu2edaq-dotfiles status` counts it in `W_STALE_CACHES` once no process names it, and
  `mu2edaq-dotfiles doctor --clean-caches` removes it (Linux).
- **Bound to the terminal session, not only to its name.** The person, the `--krb` cache, the previous cache and the
  Vault token are bound to the tty and, since 1.4, to its session (`MU2EDAQ_TTY_SESSION`, from `/proc`). devpts
  reuses the lowest free `/dev/pts` number, so a tmux pane, a screen window or a VNC xterm that inherits an old
  environment can get the same name as the terminal that set the identity; the session tells them apart and the new
  shell drops the identity, `MU2EDAQ_KRB_PREV` and the token. Without `/proc` (macOS), and for markers written by an
  older release, the tty name alone decides until the next login.
- **A Vault token goes with its identity.** `mu2e-identity --clear`, and `mu2e-identity <other>` for another
  person, drop a token that `mu2e-vault-login` or the login obtained (`MU2EDAQ_VAULT_TTY` set); a token you exported
  yourself stays.
- **`mu2e-krb --back` refuses** when the previous cache belongs to another terminal (`MU2EDAQ_KRB_TTY`), and when it
  holds a person's ticket that is not this shell's identity; it then changes nothing.
- `KRB_TIMEOUT` (default 5 s) bounds each `kinit` (a KDC round trip); the calls that only read or remove a cache or
  read a keytab (`klist`, `klist -k`, `kdestroy`) are bounded by at most 2 s, so a hung sssd-kcm costs a login about
  2 s, not seconds per call.
- The managed `~/.gitconfig` sets `user.useConfigOnly=true` and no identity: `git commit` needs the four
  `GIT_AUTHOR_*`/`GIT_COMMITTER_*` variables (set by the login capture or `mu2e-identity`), and the `git c` alias
  refuses without them (`run "mu2e-identity <you>"`). Automation that commits as the group account: OD-8 (G1).
- **mu2e-krb needs mu2edaq-kerberos >= 1.3.0** installed for the account (`get-kerberos-ticket --version`).
  v1.3.0 is **held** until the OpenBao setup and the keytab migration (docs/OPENBAO.md); until then `mu2e-krb`
  refuses with one line and changes nothing.
- **`mu2e-vault-login` replaces the shared `~/.vault-token`**: the token lives only in that shell's environment
  (`VAULT_TOKEN`, `BAO_TOKEN`), bound to its tty. Remove an old `~/.vault-token` (`W_SHARED_VAULT_TOKEN`).
- `VAULT_ADDR`/`BAO_ADDR` point at the Mu2e OpenBao in every interactive shell where they are unset. mu2edaq-kerberos
  ranks the environment above an identity set's pin, so for **NOvA** pass `--addr https://ssivault.fnal.gov:8200`,
  or run `env -u VAULT_ADDR -u BAO_ADDR get-kerberos-ticket --org nova ...`.
- Defaults to be re-confirmed at the G3 pause (OD-16): `KRB_PURGE_SHARED=always` (the shared cache is purged at
  every interactive start that inherits it, VNC xterms included), `KRB_GROUP_KINIT=login`, `IDENTITY_BIND=tty`.
  Each can be changed per account in `dotfiles.env`.

### 3.7 Secrets [account]

`~/.mu2edaq/secrets.env` (0600) holds the secrets the account's interactive shells export, until they live in Vault
(`man secrets.env`). It is parsed, never sourced; values never appear in any report. The first install moved
literal `export *KEY*=...`/`*TOKEN*`/`*SECRET*`/`*PASSWORD*` lines of a legacy `.profile`/`.bashrc` there. A script
loads them with `eval "$(~/.mu2edaq/current/libexec/mu2edaq-secrets --sh)"`. A secret found in a login file
(`W_SECRET_IN_DOTFILE`) must be moved **and rotated**.

### 3.8 Commands the environment provides [account]

`ll l rgrep ccgrep hgrep srcgrep less(-S) daq-status start-daq stop-daq restart_ots`, `sshx`/`nodes` (ssh-selector),
`setup_online`/`setup-online` (bash only; sh and tcsh print "bash only"), `reset` (also clears the scrollback),
`envreset` (a fresh login shell in an empty environment; sh/bash), `ejc` (a person's function: vi keys, vim, pager,
`mu2e-identity edcallaghan`), and on mu2e-dcs-01 `crv-poe crv-cmd crv-roc1 crv-roc2`. `~/.aliases` is no longer
read (backed up and left in place; `W_LEGACY_FILES`).

### 3.9 Dry run, repair, rollback, uninstall [account]

```sh
mu2edaq-dotfiles install --version vX.Y.Z --dry-run --json | less   # verify and smoke-test only
mu2edaq-dotfiles diff                                               # what differs from the release
mu2edaq-dotfiles repair                                             # managed files, dangling current, missing clone
mu2edaq-dotfiles rollback                                           # the release before (pinned signers unchanged)
mu2edaq-dotfiles rollback --to v0.9.0-20261210T090000Z              # a named release (ls ~/.mu2edaq/releases)
mu2edaq-dotfiles uninstall --restore latest                         # back to the legacy files
```

---------------------------------------------------------------------------------------------------------------

## 4. Releases and keys

### 4.1 Cutting a signed release [operator, release manager]

Releases are strict, annotated, GPG-signed tags `vX.Y.Z` whose commit's `VERSION` file is `X.Y.Z` (decisions D20,
D21). This repository is excluded from the suite tagger `mu2edaq-tag-release.sh`, and `t`-style tags are never
release candidates.

```sh
# on main, clean tree
$EDITOR VERSION CHANGELOG.md                      # VERSION: 0.9.0 (exactly, one line); CHANGELOG: the release section
python3 tools/render-config.py --check && python3 tools/render-tracker.py --check
venv/bin/pytest && tests/container/run.sh alma9 && tests/container/run.sh alma10
git commit -m "Release 0.9.0" -- VERSION CHANGELOG.md
git tag -s -u B94450DBD9531A10F22952440C158B13A02A4BF4 -m "mu2edaq-bootstrap v0.9.0" v0.9.0
runtime/libexec/mu2edaq-verify-tag . v0.9.0 --pinned config/release-signers.fpr --home "$(mktemp -d)"
#   ok B94450DBD9531A10F22952440C158B13A02A4BF4
git push origin main v0.9.0                       # CI's tag-version job checks VERSION == tag
```

`git tag -s` makes an annotated, signed tag; `-u` selects the release key explicitly (a developer's default key is
not pinned, and the tag would be rejected as `unpinned`). Verify with the repository's own verifier before pushing:
it applies exactly the rules every account applies. Never move or re-push a published tag; fix forward with a new
patch release. A release that needs a newer installer than the installed one must say so in its CHANGELOG entry
(deploy installs run the installed release's tool, OD-2).

### 4.2 Key rotation and expiry

The release key `B94450DBD9531A10F22952440C158B13A02A4BF4` (RSA-4096) expires on **2030-04-09**; check with
`gpg --show-keys keys/release-signers.asc`. Rotation keeps every account verifiable:

1. Release N, signed by the current key A, adds key B: append B's fingerprint to `config/release-signers.fpr` and
   B's public key to `keys/release-signers.asc`.
2. Each account that installs release N re-pins A+B (the candidate's list is adopted after a verified install whose
   signer was pinned). Wait until every account is on N (report: no `W_UPDATE_AVAILABLE` for N).
3. Release N+1 is signed by B; a later release, signed by B, removes A from both files.

Extending the expiry of the same key needs no rotation: ship the refreshed public key in `keys/release-signers.asc`
in a release signed before the old expiry. `mu2edaq-dotfiles doctor` notes a pinned key (its primary key or a signing
subkey) that expires within 30 days or has expired, reading the pinned armored keys with `gpg --show-keys` in a
throwaway GnuPG home: `pinned release key FPR expires in N day(s): install a release that ships the refreshed key
before then`. It is a doctor note only (DESIGN B.15): no status issue code, nothing at login, and the report does
not show it. An account whose pinned key expired, or that missed step 2, sees
`rejected:expired-key` or `rejected:unpinned`. Recover it out of band, after checking the fingerprint through a
second channel:

```sh
# [account]
git -C ~/.mu2edaq/bootstrap fetch origin tag vX.Y.Z
mu2edaq-dotfiles install --version vX.Y.Z --trust-fingerprint NEWFPR
```

(`bin/mu2edaq-dotfiles-deploy install` passes the checkout's list as `--trust-fingerprint` on every account, which
does the same fleet-wide.) The signer list is the union of the pinned list and every `--trust-fingerprint`.

### 4.3 A bad release

Stop the waves and `rollback --run` the affected runs (1.8). Accounts that took the update from the login prompt
have no deploy run: run `mu2edaq-dotfiles rollback` on each of them (the deploy tool refuses to install an older
version, `E_DOWNGRADE`). Then publish a fixed patch release (a newer tag) and deploy it as usual; never move or
re-push the bad tag, and never delete tags from the accounts' clones.

---------------------------------------------------------------------------------------------------------------

## 5. Tracker workflow

`docs/rollout/tracker.yaml` is the single source of the project's phases, streams, gates, test IDs, compatibility
matrix, user actions and deviations. Two files are generated from it:
`docs/rollout/ROLLOUT-TRACKER.html` (self-contained page) and `docs/rollout/compat-matrix.md`.

```sh
# [operator] on the branch that changes a status
$EDITOR docs/rollout/tracker.yaml
python3 tools/render-tracker.py                  # writes both outputs (--validate: schema only)
python3 tools/render-tracker.py --check          # CI fails when the outputs are stale
git add docs/rollout/tracker.yaml docs/rollout/ROLLOUT-TRACKER.html docs/rollout/compat-matrix.md
git commit -m "tracker: <what changed>"
```

Commit the three files together. The merge captain updates stream, phase, gate and test statuses (with the ledger
commit ids) at each merge and re-renders; the published tracker artifact is refreshed from the HTML.

---------------------------------------------------------------------------------------------------------------

## 6. Known limits

- Everything so far is hermetic (shims, fake fleet, throwaway keys); the live checks S-01..S-10 and the canaries are
  still to run. The first real signed tag must be verified on a canary before the prompt is relied on.
- The first install of an account runs the candidate's own tooling (there is no installed anchor yet); it must be
  the release commit byte for byte (a dirty clone is refused), and trust rests on `--trust-fingerprint` from the
  deploy checkout.
- Login cost with a real KDC sits at or above the 150 ms budget at the slow end (tcsh login first); the session
  helper's forks and the tail's hashing dominate (stream X measurement, DESIGN B.13).
- An expired release key that is still pinned stays a trust rejection (`rejected:expired-key`, the SECURITY line at
  login) until a release with the refreshed key is installed through `--trust-fingerprint`; doctor warns 30 days
  ahead (4.2, DESIGN B.15).
- Local drop-ins that turn on `set -e`/`-u` or use `${VAR?}` cannot be contained (3.5); doctor names them.
- Without `/proc` (macOS) the terminal binding uses the tty name alone; the 2 s bound of the cache-only Kerberos
  calls needs GNU `timeout(1)` (EL has it).
- Deploy: after an `E_OUTCOME_UNKNOWN` session it does not re-read the target's state (run `deploy verify`); an
  install that exits 4 for an environment failure of the verifier is reported as `E_INSTALL_FAILED`, not `E_TRUST`.
- A deploy dry run stages deploy's payload tree, which carries no `man/` (INTERFACES 1.5): its release lists no man
  pages; real installs take `man/` from the verified commit.
- macOS only: `df_timeout`'s fallback (no `timeout(1)`) signals only the command, not its children.
- Pacing counts only the tool's own connections; mu2e-mgr-01's limit counts every connection from the shared
  gateway, so another user's burst can still throttle a run (1.12). The first connection to a host is never
  retried: a host whose very first session is refused (by the limit or otherwise) is reported `refused`.
