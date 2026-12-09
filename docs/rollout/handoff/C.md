# Stream C (deploy tool): hand-off

Branch `feat/deploy` (from main 993f36f). Owned paths only: `src/mu2edaq_bootstrap/{discovery,domains,journal,printer,deploy}.py`,
`share/remote/*`, `config/{fleet,inventory-overrides}.yaml` (unchanged: the main versions already carry everything
deploy reads), `tests/fleet/test_C_*.py`, `tests/unit/test_C_*.py`, `tests/fixtures/C/*`, this file.

## 1. Delivered

| Path | What |
|---|---|
| `src/mu2edaq_bootstrap/deploy.py` | `main()` (entry point `mu2edaq-dotfiles-deploy`, launcher `bin/mu2edaq-dotfiles-deploy`): every subcommand of DESIGN C.1 (`plan` default, `install`, `update`, `verify`, `sandbox`, `canary`, `rollback --run`, `uninstall`, `disable`, `enable`, `ingest`, `show-run`), every C.1 option with `default=None`, `--show-config`, preflight, plan, per-domain execution, rollback, canary pause, the loose status reader `StatusView` |
| `discovery.py` | Kerberos preflight (`klist -s`, then the krbtgt expiry from MIT, ISO or Heimdal `klist` output); the probe attempt chain; probe parsing |
| `domains.py` | home domains: keys, union-find, primary, `Domain.split` |
| `journal.py` | run directories, run ids, `journal.jsonl` with replay numbering, atomic private JSON files |
| `printer.py` | `SessionSpec`/`Session`; `DirectRunner` (B's executor) and `PrintRunner` (`commands.sh`, then `ingest` replays the recorded rounds) |
| `share/remote/lib.sh` | account-script library prepended to every script but `status.sh`: JSON emitters, bounded git and timeouts, the release transport, the kill switch |
| `share/remote/{probe,status,install,sandbox,verify,uninstall,disable,enable}.sh` | the account scripts (14.3 payload kinds); POSIX sh, JSON on stdout, logs on stderr, never 100-105 |
| `tests/fixtures/C/stubtree/` | a stand-in release tree whose `runtime/bin/mu2edaq-dotfiles` is a contract-following stub (INTERFACES 8; status in the 9.4 / D-schema shapes) |
| `tests/fixtures/C/cfleet.py` | release repository (reproducible commits and tags), fake-fleet topology, inventory, ticket, and the deploy tool run against them |
| `tests/fixtures/C/bin/{env,timed-shell}`, `envwrap.py` | the login-mode `env -i` wrapper (see C-5) and a login shell that timestamps sessions (concurrency) |

Test IDs:

| ID | Files | What it proves |
|---|---|---|
| H-08 | `test_C_domains.py` (16), `test_C_domains_fleet.py` (2) | NFS server and clients form one domain with the server primary; short server names resolve to the inventory FQDN; without the server, best class then name; local homes are separate; domains are per account; a valid marker unifies with fs keys; a copied or malformed `home-id` is flagged `W_HOME_ID_CONFLICT` and not used; two valid markers never merge; order independence; on the fleet a mistaken grouping (same inode, separate homes) is caught by member verification, split and installed separately |
| H-09 (deploy part) | `test_C_concurrency.py` (2) | `--parallel`, `--per-jump`, `--per-host` never exceeded, measured from session start/end stamps and the fake ssh `exit` records, in direct and in print mode; the per-jump and per-host caps are also reached (the test is not vacuous) |
| H-10 | `test_C_converge.py` (3) | install converges (clone at the tag, HEAD = release commit); a second run is a no-op (`current`, no install session); journal and `plan.json` contents; `plan` changes nothing |
| H-11 | `test_C_access.py` (2), `test_C_discovery.py` (10) | root only after `auth_denied` (and reserved 103/104), never after a timeout or a dead jump, never for a class without root in `access_order`; `--access login` never uses root; the attempt chain at unit level |
| H-12 | `test_C_drift.py` (4) | `abort` blocks the drifted home before any install session and installs the others; `backup` moves the drifted file to `backups/<UTC>`; `keep` leaves it and reports drift; the policy from the environment |
| H-13 | `test_C_rollback.py` (4), `test_C_deploy_cli.py::test_rollback_plan_*` | the journal walked in reverse; `install --version <before> --allow-downgrade --on-drift backup` in the access mode the install used; `uninstall --restore <set>` where legacy files were displaced; dry run changes nothing; canary go, no-go and rollback |
| H-14 | `test_C_print.py` (2), `test_C_printer.py` (3) | `--print-commands` + `bash commands.sh` + `ingest`, round by round, give the same journal (normalised), results and homes as direct mode; `commands.sh` groups sessions per jump host under `xargs -P`; without a ticket the check moves into `commands.sh` |
| H-20 (C part) | `test_C_deploy_cli.py` | Python 3.9 grammar (`ast` `feature_version=(3, 9)`) and stdlib + PyYAML imports for the five C modules, also in a fresh interpreter |
| H-21 (C part) | `test_C_remote_scripts.py` (19) | shellcheck (default severity) of `share/remote/*.sh`; JSON helpers round-trip under sh, dash and `bash --posix`; reserved 100-105 never used; usage errors; probe read-only |
| modes | `test_C_modes.py` (14) | `verify` read-only and catching a broken rc on a member host; `sandbox` leaves the real home byte-identical; `--dry-run` changes nothing; preflight failures exit 3 before a run exists; `disable`/`enable` through the root path and the out-of-band login (also for a tcsh login shell); `uninstall --restore latest` passed through, restoring the legacy files rather than a newer drift backup; `update` skips homes without an install; plan blockers; a held lock retried then blocked; a failing install; `--local`/`--local-accounts` |

## 2. Design decisions and interpretations

1. **Exit codes.** C.1's codes plus one: 0 every target at the target version (or the operation done everywhere), 1
   blocked, skipped or a warning code, 2 failures, 3 precondition, 4 aborted (declined, interrupted, canary
   `no-go`), **5 waiting for the operator** (`--print-commands` printed its `! bash` line; `canary` paused for a
   decision), 64 usage. A run with a failure is 2 even if others are blocked.
2. **Target statuses** (`result.json`, `show-run`): `in-scope`, `blocked`, `skipped`, `absent`, `current`,
   `installed`, `would-install`, `failed`, `verified`, `passed`, `uninstalled`, `rolled-back`, `disabled`,
   `enabled`, `would-rollback`, `would-disable`, `would-enable`. A missing account or home is `absent` (info), or
   `skipped` where `config/accounts.yaml` `expected_on` covers the host's class (DESIGN C.1 step 3).
3. **Codes.** C.2 codes where one fits. Deploy-local codes (results and journal only, never in a status or report
   document): `E_DOWNGRADE` (installed newer than the target: use rollback), `E_LOCK_HELD` (still held after the
   retries), `E_SANDBOX_LEAK`, `E_ROLLBACK_MANUAL` (previous install was a dev tree), `E_SWITCH_FAILED`,
   `E_NOT_PROCESSED`, `E_PRECONDITION`, `E_PAYLOAD`, `E_NETWORK`, `E_TICKET`, `E_CHECKOUT`, `E_CONFIG`,
   `E_INVENTORY`, `E_SSH_CONFIG`, `E_REPLAY`, `W_VERSION` (installed version differs, not older).
4. **Settings.** B's `FLEET_DEFAULTS` plus four deploy-only options (`DEPLOY_OPTIONS`): `checkout` (release source,
   default this repository), `runs_dir` (default `<repo>/runs`, git-ignored), `lock_retries` (3) and
   `lock_retry_delay` (15 s); environment `MU2EDAQ_DOTFILES_{CHECKOUT,RUNS_DIR,LOCK_RETRIES,LOCK_RETRY_DELAY}`, no
   collision with the login knobs of INTERFACES 5 (tested). They stay out of the shared `config/fleet.yaml`.
   `meta.json` stores a snapshot of every setting, so `--resume`, `ingest` and `rollback` act with the settings of
   the original run.
5. **Run directory** `<runs_dir>/<UTC>-<command>[-<wave>]-<4 hex>/` (mode 0700, files 0600); the id is also the
   `--deploy-run` recorded in `INSTALLED.*` and `history.log`. Files: `meta.json` (schema
   `mu2edaq-bootstrap/run-meta/1`), `plan.json` (`mu2edaq-bootstrap/plan/1`), `journal.jsonl`, `ssh_config`,
   `tree.tar.gz` (+ `tree-bundle.tar.gz`), `rounds/NNN-name/{tasks.json,out/<i>.{stdout,stderr,rc,secs,timedout}}`,
   `commands.sh` (print mode), `result.json` (`mu2edaq-bootstrap/deploy-result/1`, also the `--json` output),
   `canary.json`. `show-run --json` prints `mu2edaq-bootstrap/show-run/1`.
6. **Journal** (`journal.jsonl`, append-only; `seq`, `t`, `event`): `run`, `preflight`, `session` (one per
   session, in spec order after the round), `discovery` (one per host), `plan`, `confirm`, `step`, `decision`,
   `end`. A `step` has `step` (`pre-state install member-verify split verify sandbox uninstall rollback disable
   enable`), `target host account domain label outcome code detail access`,
   `attempts[{mode reach rc frame_rc}]`, and `before`/`after` states `{installed version release_id drift legacy
   backups home_id}` (`after.backup`: the backup set the install wrote). Rollback reads only `step` records with
   `step=install, outcome=installed`.
7. **Preflight.** `klist -s` and at least `min_ticket_minutes`; with `--print-commands` a missing ticket is a
   warning and `commands.sh` checks again before any ssh. The release: `versions.remote_releases(repo_url)`
   (strict tags), the requested or latest tag, and the local checkout's tag must name the same commit
   (`E_TAG_MISMATCH`). Trust: the checkout's `config/release-signers.fpr` (40-hex lines, at least one; `E_TRUST`),
   each passed as `--trust-fingerprint`. Payload tree: `git archive <tag> VERSION runtime home ssh config keys`,
   deterministic gzip; the bundle tree adds `bundle/mu2edaq-bootstrap.bundle` with every strict tag.
   `--transport auto` uses the bundle for a host whose probe could not `git ls-remote` the repository
   (`url_reachable: false`).
8. **Discovery** (one round per attempt kind): login as each `probe_accounts` account, then root, then login as
   each remaining account, each later attempt only after `auth_denied` (or reserved 103/104 on the root path).
   The probe (`mu2edaq-bootstrap/probe/1`) reports host facts (os, kernel, SELinux, Puppet, tool versions, default
   ccache, `/tmp` noexec, repository reachability) and per account `getent`, home, `stat`, `findmnt -T` after the
   stat (automount), sessions, processes; only the account's own view reads inside its home (`home-id`, installed
   version, lock, kill switches, clone, legacy rc files). Existence is checked before any login as that account.
9. **Home domains.** Keys `marker:<uuid>` (a `home-id` whose inode and path match), and
   `fs:<owner>:<inode>:<basename of the home>`; owner = the NFS server (resolved to its inventory FQDN) or the host
   for a local home. Every key unifies; two different valid markers never merge. The path's last component is
   used, not the full path, because a client may mount the export elsewhere. Primary: the NFS server if it is a
   member, else class rank in the INTERFACES 13 order (`mgr mc2 mc1-worker mc1-console gateway mc1-gateway
   teststand`), then name; when the primary's pre-state session fails, the next candidate takes over.
10. **Per-domain execution** (DESIGN C.1 step 4; `per_domain` = 1 for mutating sessions). (a) Pre-state: the
    staged status on the primary: `update` skips homes without an install (`W_NOT_INSTALLED`); not writable,
    stale lock, newer install (`E_DOWNGRADE`) and drift with `--on-drift abort` block; a held lock is re-checked
    `lock_retries` times `lock_retry_delay` apart, then `E_LOCK_HELD`; at the target version without drift:
    `current`, nothing sent. (b) `install.sh` in the access mode that answered the pre-state. (c) The same session
    returns the post-state status and the installed `verify --json`. (d) `verify.sh` on every other member: same
    `home-id` and `release_id` as the primary, else the member is split into its own domain and installed (at most
    3 split rounds, then `W_HOME_ID_CONFLICT`); non-interactive shells must exit 0 with zero bytes (`E_RC_SYNTAX`).
11. **Status consumption.** `StatusView` reads the 9.4 top level and D's inner shapes
    (`share/schema/status-v1.json`): `lock.install.state`, `backups {count, bytes, latest}`, `integrity.status`
    and lists, `legacy.files[].path`, `home_id.uuid`, `home_stat.writable`, `safe_mode.active`; flatter shapes are
    still accepted. `status` runs as `/bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" status --json
    [--no-network]` **without `--source`**: the staged tool takes its generated tables from its own tree (A4's
    `df_rt`), which is what `--source <tree>` selects, and INTERFACES 8 (1.1) does not list `--source` for status.
    Once D-2 lands, adding `--source "$MU2EDAQ_PAYLOAD_TREE"` changes nothing.
12. **Account scripts.** Arguments are `key=value` words (unknown ones: exit 2). Exit statuses are the tool's
    0-7 or 124 (`_mdq_tool_rc` maps anything else, reserved codes included, to 4). Each prints one JSON object:
    `install-session/1`, `verify-session/1`, `uninstall-session/1`, `sandbox/1`, `switch/1`, `probe/1`
    (`mu2edaq-bootstrap/...`); the tools' own JSON is embedded as strings. `status.sh` stays self-contained and
    prints the tool's document unchanged, so the report can build it with `payload.remote_script("status")`.
    - `install.sh`: git runs with no system or global config, no prompts, bounded; a `~/.mu2edaq/bootstrap` that
      is not a work tree is moved aside to `bootstrap.broken.<UTC>`, never deleted; only the tag is fetched;
      `checkout --detach`; HEAD must equal the release commit (exit 6, `E_TAG_MISMATCH`); then the clone's
      `mu2edaq-dotfiles install --version V --yes --json --on-drift P --deploy-run ID [--host-class C]
      [--allow-downgrade] --trust-fingerprint F...`. `dry_run=1` runs the staged `install --dry-run --json --yes
      --source <tree> --allow-unsigned-dev --no-network` and clones nothing.
    - `sandbox.sh`: sha256 of the real home's managed paths, transport into `SBX/.mu2edaq/bootstrap`,
      `HOME=SBX install --home SBX ... --no-packages`, `verify --home SBX`, smoke logins (`env -i HOME=SBX
      KRB5CCNAME=FILE:SBX/krb5cc MU2EDAQ_DOTFILES_NO_NETWORK=1`, 20 s each: `bash -l -i`, `sh -l`, `tcsh -l`
      where installed, `bash -c true`; rc, ms and byte counts), `HOME=SBX uninstall --yes`, then the sha256 again
      (`real_home.unchanged`). Uninstall gets `HOME=SBX` rather than `--home`, which INTERFACES 8 does not list.
    - `verify.sh`: staged status, installed `verify --json`, and the non-interactive shells as sshd and scp start
      them (`bash -c true` with `SSH_CLIENT` set, `bash -l -c true`, `sh -l -c true`, `tcsh -c true`).
13. **Uninstall and rollback.** `uninstall --restore latest` is passed through to the tool: "latest" is the
    tool's definition (A4: the legacy files over all backup sets, newest copy of each path), not one set, and the
    newest set can hold drifted managed stubs from an `--on-drift backup` install. A home whose status shows
    `backups.count = 0` is uninstalled without a restore. A named set is refused before any session only when the
    status proves it absent; otherwise the tool checks it before changing anything. Rollback: per target, newest
    record first: `install --version <before>` when the target had a release tag before, else `uninstall
    --restore <the set this run's install wrote>`, or `--restore latest` when legacy files were displaced but the
    set id is unknown; a dev-tree install before is `E_ROLLBACK_MANUAL` (`mu2edaq-dotfiles rollback --to <id>`).
14. **disable / enable.** No discovery and no release (an emergency must not depend on GitHub). One root session
    per host where the class has a root path (`runuser`, no rc file read) for every selected account; else, or
    when root is refused, one login session per account whose remote command is `exec /usr/bin/env
    MU2EDAQ_DOTFILES_DISABLE=1 /bin/sh -s`: the substring triggers the bash stub's `BASH_EXECUTION_STRING` switch
    (INTERFACES 3), and the `env(1)` form parses in every login shell (the POSIX prefix form
    `MU2EDAQ_DOTFILES_DISABLE=1 exec ...` is `Command not found` in tcsh, so the payload never ran for tcsh
    accounts; verified, and tested on the fleet). `--host-only` writes `disable.<shorthost>`. The switch uses only
    `mkdir`, a redirection and `rm`, and appends to `history.log` when `state/` exists.
15. **canary**: install and verify, write `canary.json`, print the C.6 checklist, then read a decision on a tty
    or exit 5 (`paused`); with failures it exits 2 at once, still paused, so `rollback` stays possible.
    `canary --resume ID --decision go|no-go|rollback` continues (exit 0, 4, or the rollback's); `rollback` runs
    `rollback --run ID --yes`.
16. **--print-commands / ingest.** Every round becomes `commands.sh` (sessions through one jump host under one
    `xargs -P <per_jump>`, direct ones under the rest of the total cap, `mkdir` slots for `per_host`, a watchdog
    per session, the exit status written last, a round never run twice). `ingest` re-runs the deploy logic from
    the start, answering recorded rounds from their outputs, so its decisions equal direct mode's (H-14).

## 3. Requests to other owners

| # | To | Request |
|---|---|---|
| C-1 | captain | DESIGN C.1 / INTERFACES 14: record deploy exit **5** (waiting for the operator: print mode, paused canary) and the target status vocabulary of section 2.2. |
| C-2 | captain | INTERFACES 14: record the run directory and journal formats (section 2.5, 2.6) and the account-script schemas (section 2.12) as the deploy's interface; `bin/` and F's man page refer to them. |
| C-3 | captain, A1, A2, A4 | INTERFACES 3 documents the out-of-band switch as `ssh -t acct@host 'MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l'`, and A4's usage text repeats it. That line fails for a **tcsh login shell** (`MU2EDAQ_DOTFILES_DISABLE=1: Command not found.`). Use `ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'`: the same substring still triggers the bash stub's `BASH_EXECUTION_STRING` check, and every login shell parses it. Deploy already uses this form. |
| C-4 | A4 | Deploy relies on: `install --json` key `backup` (the set written, or null); `status --json` in D's shapes (`lock.install.state`, `backups.count/latest`); `uninstall --restore latest\|UTC` checking the restore before it changes anything (exit 4) and printing its text on stdout (no `--json` in INTERFACES 8); `verify --json`; `--deploy-run`; `--host-class`; `--allow-downgrade`; `install --dry-run --source <tree> --allow-unsigned-dev --no-network --yes`. At 5ae5b8b your branch provides each of these. Its status prints `integrity.state` where D's schema names the key `status`; deploy also reads the `modified`/`missing`/`unexpected` lists, so its drift detection does not depend on the name, but D's schema does. |
| C-5 | E | The fake fleet's login mode loses `FAKE_FLEET_*` and the fakes under the payload's `env -i ... PATH=/usr/bin:/bin` (same as D-7). C works around it with `tests/fixtures/C/bin/env` + `envwrap.py`, put first on `MU2EDAQ_PAYLOAD_PATH` by `cfleet.py`, reusing `fakefleet.rewrite_env_command`. A harness-level hook would let C and D drop their workarounds. |
| C-6 | B (D-5) | Shared settings: deploy warns `unknown key 'report.checks'` if D's `report.*` keys are put into `fleet.yaml`, and the report would warn about deploy's `checkout`/`runs_dir`/`lock_*` keys. One rule for both tools belongs in `settings.py` (for example `load_settings(..., foreign=("report",))`, or both option sets in `FLEET_DEFAULTS`). Until then nobody puts tool-specific keys into the shared file (neither tool does). |
| C-7 | F | Man page `man/man1/mu2edaq-dotfiles-deploy.1`: subcommands, options, exit codes (incl. 5), deploy-only settings (section 2.4), run directory and journal (2.5, 2.6), the recovery paths (2.14, C-3 form). `docs/OPERATIONS.md`: wave workflow (`--dry-run`, `install --wave Wn`, report, gate), print mode (`! bash ...`, then `ingest RUN_DIR`), canary decisions, rollback drill (C-05). |
| C-8 | T | Mark H-08, H-10, H-11, H-12, H-13, H-14 implemented on `feat/deploy`, plus the deploy parts of H-09, H-20 and H-21 (counts in section 4). |

### D-6 (optional input from D): what integrating D's pieces would change

This branch does not depend on D's files; D is merged separately.
- (a) **Pre-state through `share/report/collect.sh`.** `_op_install` and `_op_uninstall` would build their `status`
  items with `build_payload(..., script=<collect.sh>)`, which needs a per-kind script override in
  `printer.Payloads` (today it maps a kind to `share/remote/<kind>.sh`), and parse the frame with
  `report.collect.parse_body` before `StatusView.parse`. Gain: one status view for both tools, plus host facts
  in the pre-state. Cost: `deploy.py` imports `mu2edaq_bootstrap.report.collect`.
- (b) **Report-readable runs.** `_finish` could write `runs/<id>/raw/<target>.json` with `report.model.target_to_raw`
  from the last status each target returned (post-state, member verify), plus `raw/_run.json`, so
  `mu2edaq-dotfiles-report --from-dir runs/<id>` aggregates a deploy run.
- (c) **Domain keys** differ today: D keys on `(server, inode, full home path)` and uses the marker only without an
  fs key; C keys on the marker first and `(owner, inode, basename)`, unified. Class ranks also differ (D: `mgr mc2
  mc1-gateway gateway mc1-worker mc1-console teststand`; C: the INTERFACES 13 order). All of these agree on MC-2
  and MC-1 as they are (same `/home` path on server and clients, no mixed-class shared homes). To make them agree
  in every case, one implementation should serve both (`domains.build_domains`, or D's `compute_domains`); the
  captain should pick one.

## 4. Test status (2026-12-08, at 96ee711)

C tests: `python3 -m pytest -q tests/fleet/test_C_*.py tests/unit/test_C_*.py` (130 tests). Whole suite:
`python3 -m pytest -q`. The macOS runs shared the host with five other streams' suites (load average 12-21), so
the times are long.

| Platform | C tests | Whole suite |
|---|---|---|
| macOS 26.7 (bash 3.2.57, dash, tcsh 6.21, Python 3.12.1, pytest 9.0.2, OpenSSH 10.5p1, shellcheck 0.11.0) | 130 passed (412 s) | 1224 passed, 12 skipped (551 s; = main's 1094 as D.md measured it, + the 130 C tests; the 12 skips are main's: bash >= 5 `$EPOCHREALTIME`, checkbashisms, coreutils `timeout`, root `runuser`, 7 container-only, bash >= 4) |
| `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9` (AlmaLinux 9.9 aarch64, Python 3.9.25, bash 5.1.8, tcsh 6.22.03, dash, shellcheck, user dfbuild, no network) | 130 passed (143 s) | not run (C tests only) |
| `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma10` (AlmaLinux 10.3 aarch64, Python 3.12.16, bash 5.2.26, tcsh 6.24.10, dash, shellcheck, user dfbuild, no network) | 130 passed (143 s) | not run (C tests only) |

Static checks: `shellcheck` (default severity) clean on `share/remote/*.sh` and the fixture scripts
(`tests/fixtures/C/bin/{env,timed-shell}`, the stub's launcher); `sh -n`, `dash -n` and `bash --posix -n` on the
same 12 files (36 of 36 clean); `tcsh -n` on the fixture `cshrc`, `login`, `logout`. Stream C writes no product csh
file. Python 3.9: the five modules pass the `ast` `feature_version=(3, 9)` test, and the whole C suite passes
under Python 3.9.25 in alma9.

At the start of the resumed session the branch (383eefd) gave 114 passed, 1 failed on macOS: H-14's direct and
printed fleets built their release repositories in different seconds, so their commit ids differed (fixed in
a96ea1d). The resumed session also found and fixed the status-shape and restore issues (575d9a4) and the tcsh
out-of-band command (96ee711); each has tests.

## 5. Open issues

1. **No real `mu2edaq-dotfiles` yet.** Every end-to-end test stages the stub (`tests/fixtures/C/stubtree`). The
   first run against A4's tool (S-01, sandbox) is the real conformance test; C-4 lists what deploy relies on.
2. **Live behaviour unverified**, as for B: OpenSSH messages through a real jump host, `runuser` on EL9/EL10,
   automount timing in the probe, `klist` formats on the operator hosts (MIT and Heimdal are parsed). S-01..S-08.
3. **Rollback restores the set its own install wrote.** If an earlier, interrupted first install had already split
   the legacy originals over two sets, `--restore <set>` restores only this run's set, and the rest stays in
   `~/.mu2edaq/backups/` (`mu2edaq-dotfiles uninstall --restore latest` on the host restores all of them).
4. **Lock state from the probe** is C's own (`{state, owners, age_s}` read directly); a held lock older than
   1800 s blocks at plan time (`E_LOCK_STALE`) instead of letting the install break it (INTERFACES 9.5). That is
   deliberately conservative: an operator looks at a stale lock first.
5. **Container architecture.** The alma9/alma10 runs used linux/arm64 images (Apple Silicon host); the DAQ hosts are
   x86_64. Nothing in C depends on the architecture, but an amd64 run (`MU2EDAQ_TEST_PLATFORM=linux/amd64`) or CI on
   x86_64 would close that gap in the compatibility matrix.
