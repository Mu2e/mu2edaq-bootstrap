# Hand-off: stream X (end-to-end integration)

Branch `feat/integration` (worktree `wt/bootstrap-integration`), from main `095da23`, which holds every Phase-2
stream (contract 1.2). Stream X owns `tests/integration/*` and `tests/fixtures/X/*` and was authorised to fix
defects in any file; `docs/INTERFACES.md` and `docs/DESIGN.md` were not touched (K2 edits them in parallel; the
changes the fixes need are in section 3).

While X worked, main moved to `4f4a91a`: contract 1.3 (K2) and the captain's decisions of INTERFACES 17.1, which
assign OD-1, OD-2 (required), OD-7, OD-10, OD-11 and OD-13 to X. All six are implemented on this branch (defects
21-27). The branch was NOT rebased or merged (no merge from this stream): main touched only `docs/DESIGN.md`,
`docs/INTERFACES.md`, the tracker and `tests/unit/test_T_tracker.py`, none of which this branch changes, and
`git merge-tree --write-tree HEAD main` is conflict-free (section 5 runs the unit tests and every test that reads
the contract documents on that merged tree as well).

## 1. What was delivered

| Path | What |
|---|---|
| `tests/integration/test_X_runtime_e2e.py` (45 tests) | A REAL dev install of this tree (`runtime/bin/mu2edaq-dotfiles install --source <repo> --home <tmp> --allow-unsigned-dev --yes --no-packages --json`) driven as sshd, scp, a person at a terminal and the tools do, with the shims for kinit/klist/kdestroy/curl/gpg/bao. Zero output and stdin intact in 13 non-interactive modes (bash via sshd, sourced rc files, login shells, sh with ENV, `bash --posix`, dash, tcsh, an scp-like session) and no shim call; PATH, MANPATH, PAGER, ENV, aliases, functions, the real session and the banner in interactive login and non-login bash, sh, dash and tcsh; the legacy bash prompt; the real `mu2edaq-session` behind the bash and tcsh drivers (delegated person ticket: capture, kdestroy, group kinit into a private cache, login and non-login; D22 purge of a shared cache holding a person; D23 unbinding of an identity from another tty, an inherited cache of ours never destroyed); `mu2e-identity <user>` / `--clear` / `mu2e-whoami` in bash and tcsh; git under the managed `.gitconfig` (useConfigOnly refuses, `git c` refuses, both commit with the `mu2e-identity` person); secrets.env in bash and tcsh (interactive only, never printed); adoption of a legacy home (a `LITELLM_API_KEY`-style export lands in secrets.env 0600 and is never printed, the controlroom block in `local/env.sh`, `safe.directory` in `.gitconfig.local`, originals in the backup); the tail banner and integrity (full list in a login shell, then one line; a hand edit reported as `modified`); bash/tcsh parity of the installed environment with the real helpers; `ssh -G` of every `config/ssh-expectations.yaml` row through the INSTALLED `~/.ssh/config` of each ssh class (exit 0, empty stderr, values for the installed class); `status --json` against `status-v1.json` (read-only even with a gh that writes on its first run) and `INSTALLED.json` against `installed-v1.json`; kill switches and safe mode (file, environment, the env(1) out-of-band form under bash and tcsh login shells, a dangling `current`); doctor and verify |
| `tests/integration/test_X_update_cycle.py` (4 tests, slow) | Throwaway GPG keys only (A5's `Keyring`, never the release key). A bare `file://` remote with annotated tags `v0.9.0`/`v0.9.1` signed by key A (VERSION matches; v0.9.1 rotates in key B). v0.9.0 installed through deploy's git-transport account script (`share/remote/lib.sh` + `install.sh`) with `trust=A`; `mu2edaq-update-check` reports `ok-verified v0.9.1`; a login prompt on a pty answered `y` updates to v0.9.1 and integrity is clean; trust-pinned becomes A+B; an unsigned annotated v0.9.2 gives `SECURITY: ... rejected (unsigned)` and no prompt, a lightweight v0.9.3 is never a candidate, `update --to` refuses both (exit 6); `rollback` returns to v0.9.0 and keeps trust-pinned (A+B); `N` snoozes v0.9.1 and the next login does not ask. Security (deliverable 8): a candidate whose `mu2edaq-verify-tag` always answers `ok <A>` is rejected (exit 6, `E_TRUST`, "unsigned") when v0.9.0 is installed, with a control proving the candidate's own tooling accepts it; a dangling `current` and a reinstall after uninstall. OD-2: a leftover clone with a modified verifier, an untracked file and a planted `post-checkout` hook is refused for a first install (exit 4, `E_CLONE_BROKEN`, no hook run, nothing installed); after `checkout -f` the first install succeeds; once a release is installed a dirty clone no longer matters (the release's tooling verifies, the release is `git archive` of the commit) |
| `tests/integration/test_X_fleet_e2e.py` (5 tests, slow) | Deploy (C) and report (D) on the fake fleet with a release repository of THIS tree signed by a throwaway key, so every remote session runs the real installer, status, verify, rollback and uninstall: plan (NFS server + clients = one home domain per account), install (one install per home, clients verified, INSTALLED.json valid, journal post-states in D's shapes), verify, the report (installed version, update available `u`, drift `d` after a hand edit, raw status documents valid against the schema, the report's domains agree with deploy's), update then `rollback --run`, `--print-commands` + `commands.sh` + `ingest`, `uninstall --restore latest` and a missing set (C-4), and one `--config` with both tools' keys without a warning, deploy's `--show-config` listing `report.*` (C-6/D-5, OD-10) |
| `tests/fixtures/X/x_helpers.py` | The rig: temporary account (`mu2eshift`, the real uid, fake host `mu2e-mgr-01`), Kerberos root (`SHIM_KRB5_ROOT`), offline knobs (`UPDATE_MODE=off`, `NO_NETWORK=1`); wrappers in `~/.local/bin` that exec the shims (macOS login shells run `path_helper`, which moves every PATH entry behind `/usr/bin`; `10-path` puts `~/.local/bin` first again before `20-session`); pty capture; release repositories from this tree on A5's key fixtures |
| `tests/fixtures/X/bin/gh` | A gh that, like gh >= 2.80, writes `$XDG_STATE_HOME/gh/device-id` on any run; the read-only tests of the probe, the report's account script and status put it first on PATH |
| `tests/fixtures/X/measure_login.py` | The B.13 measurement of section 4 (`python3 tests/fixtures/X/measure_login.py [--runs N] [--json]`) |
| `tests/fakes/bin/env` | Harness hook (C-5/D-7): on a fake fleet host it keeps the fakes and `FAKE_*`/`SHIM_*` through `env -i` in login mode; elsewhere the system env. C's `tests/fixtures/C/bin/env` + `envwrap.py` workaround is removed |
| `SHIM_REAL_PATH` (`tests/fakes/lib/shim.sh`) | Pass-through also searches this colon list, so a fake fleet host (PATH `/usr/bin:/bin`) reaches Homebrew's gpg |

Hardened tests (deliverable 5): `test_A0_common.py::test_timeout_fallback_leaves_no_orphaned_timer` (orphan and
pipe checks kept, a load-tolerant per-call bound; see defect 4), `test_B_payload.py::test_signal_removes_the_work_directory`
(readiness: "started" captured and `sleep 30` exec'd in the payload's process group, no fixed delay),
`test_C_domains_fleet.py::test_nfs_domain_and_a_mistaken_grouping_that_is_split` (the race was in the fixture's
`last_run()`, defect 6).

## 2. Defects found

Every fix is its own commit; the commit message says what was broken and why.

| # | Where | What was broken | Fix | Commit |
|---|---|---|---|---|
| 1 | `share/remote/probe.sh`, `share/report/collect.sh`, `runtime/lib/{status,packages}.sh` | "Read-only" version probes ran `gh --version` (and status ran `ssh-selector --version`) with the account's HOME/XDG: gh >= 2.80 writes `~/.local/state/gh/device-id` on its first run, so the probe and the report wrote into every home they inspected (CI run 48218456379: 5 failures incl. D's H-16 in root mode). `df_tool_version` also fell back to the fixed shared path `/tmp/tool-version` | Every third-party version probe runs with HOME, XDG_*, GNUPGHOME and GH_CONFIG_DIR in a private scratch directory removed on exit (`_mdq_isolated`, collect.sh `isolated`, `df_tool_isolated`); tests strict with `tests/fixtures/X/bin/gh`. Follow-up: two `[ A ] && [ B ] \|\| C` lists rewritten as `if` (SC2015 on EL's ShellCheck 0.10) | c7252e0, 5970217 |
| 2 | `share/schema/installed-v1.json` | A dev install from a plain tree writes `commit: null` (A4 3.11); the schema required a string (A4 R11) | `commit` is a string or null; narrowed to `dev-*` versions by #24 | a88bccd |
| 3 | `src/mu2edaq_bootstrap/settings.py` | Deploy warned about the report's `report.*` keys and the report treated deploy's keys as unknown (C-6/D-5): no tool-specific key could go into the shared fleet YAML | One unknown-key rule in settings.py: a key is unknown only when no table reads it. The table layout was reworked by #25 (captain's OD-10) | 5956d49 |
| 4 | `runtime/lib/common.sh` `df_timeout` fallback (macOS only) | Reproduced 1 in 480 calls under load: a TERM that reaches the watchdog after bash checked its pending traps but before `wait` blocks is acted on only when the timer ends, so the caller waits the full timer (the A0 test failed at 37 s). The call stays bounded by its own SECS, nothing is orphaned, no pipe is held; EL uses GNU timeout | Test only, as the task asked (e8185f5): orphan and pipe-EOF checks, at most two calls may wait for the timer. The window itself is not removable in sh without a retry from outside; left as is (open issue 3) | e8185f5 |
| 5 | `tests/unit/test_B_payload.py` | A fixed 0.3 s delay before signalling: under load the signal reached a child between fork and exec, the pending-trap flag was discarded by exec and the child ran its full 30 s (A2 R12) | Readiness marker: "started" captured and `sleep 30` exec'd in the process group. The payload's behaviour is correct: such a signal delays its exit until that child ends, then the EXIT trap cleans up | e2e7a53 |
| 6 | `tests/fixtures/C/cfleet.py` | `last_run()` sorted run directories by name; run ids are `<UTC seconds>-<command>-<hex>`, so a plan and an install started within one second sort "install" before "plan": the domains test then read the plan run (once in a full alma9 run; not reproducible at 8-12x load, where nothing finishes within a second) | `deploy()` records the run it created; `last_run()` returns it | 79a58cb |
| 7 | `share/remote/install.sh`, `runtime/lib/install.sh` (SECURITY, A4 R7; OD-2) | Deploy's git transport ran the CANDIDATE's own installer, whose verifier and `lib/install.sh` are part of the release being verified: a tampered release with a `mu2edaq-verify-tag` that always says `ok <pinned fpr>` vouched for itself on every account that already had a trusted release; deploy also passed its `--trust-fingerprint` list to existing installs. The installer's first-install fallback read the pinned list from `--source DIR` even when DIR is the account's own clone (the candidate) | When a complete release exists (current, else the newest complete release), ITS `bin/mu2edaq-dotfiles install --source ~/.mu2edaq/bootstrap --version V` verifies and installs; `--trust-fingerprint` only for an account without a pinned list; `df_build_pinned` never reads the clone's list; session JSON `"installer": installed\|candidate`. The installer side was completed by #21 (OD-1) | beb5176 |
| 8 | `share/remote/install.sh` (my own regression in beb5176) | The first version refused an account with a pinned list but no release ("run repair"); uninstall keeps `state/`, so an uninstalled account could never be reinstalled by deploy (found by the fleet e2e test) | No complete release = first-install semantics (the clone's tooling, the kept pinned list) | 5818cd2 |
| 9 | `tests/fakes` (C-5/D-7) | Login-mode payloads lost `FAKE_FLEET_*` and the fakes under `env -i`; C needed a private workaround, D could not test its login-mode existence probe | `tests/fakes/bin/env` hook; runuser's rewrite made idempotent; C's workaround removed | a60ea0f |
| 10 | `tests/fakes/lib/shim.sh` | Pass-through could not reach a gpg outside the system directories from a fake fleet host, so no fleet test could run the real installer | `SHIM_REAL_PATH` | 61ce361 |
| 11 | `src/mu2edaq_bootstrap/deploy.py` | Every install that exited 1 was reported "installed; integrity reports drift" (W_DRIFT) and the run exited 1, although exit 1 means "drift or warnings" and the post-state integrity was clean (seen on the real tree: a required tool missing) | Drift from the post-state and the installed verify only; warnings go into the detail | e85093f |
| 12 | `src/mu2edaq_bootstrap/report/rules.py` (A4 R12, A4 2.4) | The report disagreed with status on the same home: W_K5LOGIN_MISSING/W_KEYTAB_MISSING for every account (status: group accounts only), `.tcshrc` as W_DRIFT next to W_TCSHRC_SHADOW (status: shadow only), repeated status codes kept only the first detail | Both Kerberos codes need an account of `config/accounts.yaml`; `.tcshrc` out of W_DRIFT; status details merged per code ("; "). Follow-up: a missing `.k5login` of a non-group account fell through to the existing-file checks (I_K5LOGIN_OPERATOR_ABSENT), found in review | 33cbdfa, 2f1f1f5 |
| 13 | `runtime/bin/mu2edaq-dotfiles`, `runtime/lib/status.sh` (C-3) | `--help` and doctor printed the recovery command `MU2EDAQ_DOTFILES_DISABLE=1 exec bash -l`, "Command not found" in a tcsh login shell | `exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l` (tested through a tcsh login shell) | 961948e |
| 14 | `tests/shell/test_A1_interactive.py` | Assumed `sh` is bash; dash on Ubuntu | Keyed on what /bin/sh is | 1c44b5e |
| 15 | `tests/shell/test_A1_timing.py` | Baseline `.bashrc` returned 1 without `/etc/bashrc` (Debian) | `if ...; then ...; fi` | 9af72d6 |
| 16 | `tests/shell/test_A5_tail.py` | Waited for `PS$ `; Debian's `/etc/bash.bashrc` sets PS1 (21 timeouts) | Wait for a marker's output instead | 4097849 |
| 17 | `tests/shell/test_A6_ssh.py` | Debian's OpenSSH accepts a group-writable config of the user's private group | Detects it and skips with that reason; the first probe used `-F` directly, which ssh never permission-checks, so it skipped on EL and macOS too: it now goes through an Include | 0085100, cd92d49 |
| 18 | `tests/fixtures/C/stubtree` | The stub's `fqdn()` used `socket.getfqdn()` (DNS): 120 s timeout on the macOS runner | `gethostname()` | f842d05 |
| 19 | `.github/workflows/ci.yml` | Ubuntu jobs ran the shell suite on a non-target platform, at the edge of their 20-minute timeout | Ubuntu runs `tests/unit` (3.9, 3.12); EL containers run everything incl. integration; macOS smoke timeout 35 min; actions stay SHA-pinned (now tested) | 5b95860 |
| 20 | `tests/fixtures/A4/tree/home/bashrc` | `shellcheck -x` could not follow `/etc/bashrc` on Debian/Ubuntu (SC1091 info): test_A4_lint failed there (tests/unit, which the ubuntu job now runs) | `# shellcheck source=/dev/null`, as the real stub has | a2c69ad |
| 21 | `runtime/lib/install.sh` `df_build_pinned` (SECURITY, OD-1) | #7 removed the `--source DIR/config/release-signers.fpr` fallback only for DIR = `~/.mu2edaq/bootstrap`; `install --source <any clone> --version V` on an account without a pinned list still let the candidate's clone choose the list that verified it. `df_build_pinned` is reached only on the signed path, where `--source` is always the candidate clone | The fallback is gone: the pinned list is `state/trust-pinned` plus every `--trust-fingerprint`; a first install without either is exit 6 "no pinned release signers" (captain OD-1). Deploy always passes its checkout's list as `--trust-fingerprint`, so no deploy flow changes; `test_A4_install::test_tag_install_from_source_repository` pins the refusal and the install with the flag | aaba977 |
| 22 | `share/remote/lib.sh` `_mdq_git` | Deploy's git isolated the account's `~/.gitconfig` but not the clone's own `.git/`: the transport's `checkout --detach` of an existing clone ran its hooks (`post-checkout`), a configured `core.fsmonitor` command would run, `ext::` was allowed; all before the candidate is verified | `-c core.hooksPath=/dev/null -c core.fsmonitor=false -c protocol.ext.allow=never`, as `df_git` does for the verifier (INTERFACES 11). Not a privilege boundary (whoever writes the home can edit its stubs), defence in depth | 1d81bf6 |
| 23 | `share/remote/install.sh` (SECURITY, OD-2) | A first install runs the clone's own tool; the transport checks HEAD = release commit, but `checkout --detach` without `-f` keeps local changes to files both commits share, and untracked files: the tool, verifier and libraries that ran were the work tree's (a modified `mu2edaq-verify-tag` in a leftover clone vouched for the candidate) | Candidate path only: `git status --porcelain --untracked-files=all` must be empty, else exit 4, `E_CLONE_BROKEN` ("the work tree of ~/.mu2edaq/bootstrap has N locally changed or untracked path(s) ..."), the clone left as it is for the operator (captain OD-2). With a release installed nothing changes (installed tooling; the release is `git archive` of the verified commit). The test fails without the fix (exit 0 instead of 4) | 494b139 |
| 24 | `share/schema/installed-v1.json` (OD-7) | #2 accepted `commit: null` for every version, so a `vX.Y.Z` INSTALLED.json without a commit validated | `if version ^v then commit is a string`: null only for `dev-*` (captain OD-7); `test_D_schema` pins both sides | 0fb27dd |
| 25 | `src/mu2edaq_bootstrap/settings.py`, `report/cli.py` (OD-10) | #3 gave each tool its own table (`DEPLOY_OPTIONS`, `REPORT_OPTIONS`, `TOOL_OPTIONS`); the captain chose option (a): the report's two options belong to `FLEET_DEFAULTS` | `report_checks` (`report.checks`, `MU2EDAQ_DOTFILES_REPORT_CHECKS`) and `report_fail_on` (`report.fail_on`, `..._REPORT_FAIL_ON`) are in `FLEET_DEFAULTS`; `REPORT_OPTIONS`/`TOOL_OPTIONS` removed (never in a contract); `DEPLOY_OPTIONS` stays deploy's own (INTERFACES 14.4) and the unknown-key rule still knows its keys, so the report never warns about them. Deploy's `--show-config` now lists `report.*` (fleet e2e test) | 7594425, 96f5e1d |
| 26 | `src/mu2edaq_bootstrap/report/rules.py` (OD-11) | #12 aligned two of the three conditions of OD-11; the third was left: status raises `W_SSH_SELECTOR` only when `generated/packages.tsv` releases `mu2edaq-cluster-tools`, the report raised it from `ssh.selector` alone | The report derives it only when the status's package list holds `mu2edaq-cluster-tools` with a `ref`; a `W_SSH_SELECTOR` that status itself reports is kept | 1e454ab |
| 27 | `tests/unit/test_B_payload.py` (OD-13) | Captain: "reproduce, and fix B if the loss is real" | Not a defect of B: a SIGINT that the account script's process does not act on (the A2 R12 race leaves it pending in a child between fork and exec, where exec discards it) is delayed until the payload's foreground child returns, then the payload exits 130 through its trap, prints no frame and removes its work directory (sh, posix, dash). Pinned deterministically with a child that ignores the signal. The delay is bounded by the account script's run time and `account_timeout`; remote runs never receive the operator's SIGINT | 931dab7 (test only) |

Not changed, reported: `home/bashrc` still names the old recovery form in a comment (frozen stub, bash-only
comment); the packages' own `status_cmd` (`ssh-selector --version`, `install-commands.sh --status`) runs with
the real HOME (read-only by those packages' contract; they need the home to report on it).

## 3. Requests (contract changes for K2 and the captain)

Status against main `4f4a91a` (contract 1.3 with the decisions of 17.1). "Text" means the contract still
describes the 1.2 behaviour, or "implemented: ..." of an open decision, and should now describe what this branch
does.

| # | To | Request | Status in 1.3 |
|---|---|---|---|
| X-1 | K2 (INTERFACES 3, 8 usage) | The out-of-band switch is `ssh -t acct@host 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'` (C-3; tools fixed in 961948e). | Done in 1.3 (3, 16) |
| X-2 | K2 (INTERFACES 11, 14.3) | Deploy's install session: with a complete release in the home (`current`, else the newest complete release), `<release>/bin/mu2edaq-dotfiles install --source ~/.mu2edaq/bootstrap --version V ...` verifies and installs (installed verifier, `state/trust-pinned`); `--trust-fingerprint` only for an account without a pinned list; without any release, first-install semantics with the clone's tool, which needs a clean work tree (else exit 4, `E_CLONE_BROKEN`). Session JSON key `installer` (`installed`/`candidate`). Deploy's git runs no hook, fsmonitor or `ext::` of the clone. | Decided (OD-2); text of 11 and 14.3 still "which runtime runs it: 17 OD-2" |
| X-3 | K2 (INTERFACES 9.2) | `INSTALLED.json` `commit` is `null` only for a `dev-*` install from a plain tree; the schema accepts exactly that (a88bccd, 0fb27dd). | Decided (OD-7); 9.2 still says "does not accept that null yet" |
| X-4 | K2 (INTERFACES 14.2, 14.4, 14.5) | `FLEET_DEFAULTS` holds `report_checks`/`report_fail_on`; `settings.DEPLOY_OPTIONS` is deploy's table (`deploy.DEPLOY_DEFAULTS = FLEET_DEFAULTS + DEPLOY_OPTIONS`); one unknown-key rule: a key read by `FLEET_DEFAULTS` or `DEPLOY_OPTIONS` never warns in either tool. | Decided (OD-10); 14.5 still "B's FLEET_DEFAULTS plus report_checks ..." |
| X-5 | K2 (INTERFACES 15) | Harness: `tests/fakes/bin/env` (a hook, not a recording shim; `helpers.shims.HOOK_NAMES`) and `SHIM_REAL_PATH`; C's workaround is gone. | Text: 15 still names C's workaround as the known limit |
| X-6 | K2 (DESIGN C.1) | Deploy: an install that exits 1 without drift is "installed" with its warnings in the detail, not W_DRIFT. | Open |
| X-7 | K2 (DESIGN C.2 / D.md) | Report: W_K5LOGIN_MISSING and W_KEYTAB_MISSING only for the accounts of `config/accounts.yaml`; W_SSH_SELECTOR only where `mu2edaq-cluster-tools` is released; `~/.tcshrc` is W_TCSHRC_SHADOW, never W_DRIFT; repeated status codes merge their details. | Decided (OD-11); 9.4 still "implemented: ..." |
| X-8 | K2 (INTERFACES 6, `df_timeout`) | Fallback note: a TERM in bash's pending-trap window makes the caller wait the full SECS (bounded; macOS only). | Open |
| X-9 | captain | `tests/fixtures/A4/a4_schema.py` still names D's old worktree path as a fallback; harmless now that the schemas are in `share/schema`. | Open (cosmetic) |
| X-10 | K2 (INTERFACES 11 "Which list is pinned") | Drop "As implemented, a first install without either takes DIR/config/release-signers.fpr of --source DIR": removed in aaba977 (OD-1); a first install without `--trust-fingerprint` (and without a kept pinned list) is exit 6. | Decided (OD-1); text still describes the fallback |
| X-11 | K2 (INTERFACES 14.3 or B) | OD-13 result: a SIGINT in the payload's first moments is delayed, not lost (931dab7); no change to B. | Decided (OD-13); record the result |

## 4. Measurements (DESIGN B.13)

`python3 tests/fixtures/X/measure_login.py --runs 21` on the final tree (`96f5e1d`; EL: inside the test images,
`docker run --rm --network none -v <repo>:/src:ro mu2edaq-bootstrap-test:alma9 ...`, which copies the tree to /work
and runs the same command). A REAL dev install of this tree with the real helpers; the Kerberos calls go to the
shims (no KDC). Median of 21; "added" = managed minus the same invocation in a home whose only login file is a
`.bashrc` that sources `/etc/bashrc`, as the legacy one did. The containers are aarch64 (Apple silicon, Docker
Desktop, 10 CPUs); the DAQ hosts are x86_64. The macOS host had a load average of 8-13 from other work.

| Invocation | alma9 (bash 5.1.8, tcsh 6.22) | alma10 (bash 5.2.26, tcsh 6.24) | macOS 26 (bash 3.2, tcsh 6.21) |
|---|---|---|---|
| bash login, interactive (pty) | +99.3 ms (118.0 total) | +101.9 ms (119.0) | +513.7 ms (530.8) |
| bash non-login, interactive | +79.3 ms (92.4) | +76.3 ms (89.8) | +353.1 ms (363.1) |
| tcsh login, interactive | +118.4 ms (141.8) | +125.9 ms (150.0) | +554.5 ms (594.3) |
| tcsh non-login, interactive | +85.0 ms (105.8) | +94.7 ms (115.2) | +380.1 ms (408.7) |
| `bash -c true` as sshd starts it | +2.8 ms | +2.7 ms | +5.8 ms |
| `bash -l -c true` | +2.8 ms | +3.1 ms | +5.2 ms |
| `sh -l -c true` | +2.1 ms | +3.0 ms | +2.4 ms |
| `tcsh -c true` | +5.9 ms | +5.7 ms | +9.5 ms |

(The earlier run of the same tool on `cd92d49` gave bash login +101.0/+104.5 ms and tcsh login +126.0/+122.8 ms in
alma9/alma10: the run-to-run spread is about 5-8 ms; nothing on the login path changed since.)

Per-fragment trace of a bash login in alma9 (`MU2EDAQ_DOTFILES_TRACE=1`, bash 5 `$EPOCHREALTIME`, median of 9):
ENV phase 2.0 ms (`10-path` 1.3 ms), `20-session` 48.9 ms (the real `mu2edaq-session` against the shims),
the other interactive fragments 2.5 ms together; the tail (banner `klist`, integrity over the release, update
notice) is the remaining ~47 ms of the 101 ms.

Against B.13: interactive bash login +99/+102 ms and tcsh login +118/+126 ms are under 150 ms with the shims.
Production adds the KDC round trip of the group kinit in login shells (B.13: 25-60 ms), so a bash login lands at
about 125-160 ms and a tcsh login at about 145-185 ms (added cost; totals 20-25 ms more): at or over the
budget with a slow KDC. The session helper
(about 49 ms here, all forks: `id`, `tty`, `klist`, `kdestroy`, `klist -k`, `kinit` under `df_timeout`) and the
tail (about 47 ms) dominate; the fragments themselves cost about 5 ms. Non-interactive shells: 2-3 ms in bash/sh
(the fork-free ENV path, as A1 measured in-shell), about 5 ms in tcsh (A2: 4.5 ms; tcsh parses every line) -
not "about 0", but fork-free and silent. macOS (no `timeout(1)`: every `df_timeout` forks a watchdog subshell;
slow fork; a loaded host) is 4-5 times slower and is a development platform only.

## 5. Test status

Final runs on `96f5e1d` (the branch head before this hand-off file was committed), 2026-12-09:

| Run | Command | Result |
|---|---|---|
| macOS 26, Python 3.12.1, bash 3.2.57, tcsh 6.21 | `python3 -m pytest -q -rs` | 3573 passed, 33 skipped, 0 failed (44 min, run while the containers ran) |
| AlmaLinux 9.9, Python 3.9.25, bash 5.1.8 | `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9` | 3599 passed, 23 skipped, 0 failed (14:51) |
| AlmaLinux 10.3, Python 3.12.16, bash 5.2.26 | `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma10` | 3599 passed, 23 skipped, 0 failed (14:26) |
| Ubuntu 24.04.5 (`/bin/sh` = dash), Python 3.12.3, as user `runner` | the whole suite in an `ubuntu:24.04` image with bash, dash, tcsh, openssh-client, git, gnupg, shellcheck (stand-in for the GitHub runner; CI itself now runs only `tests/unit` there) | 3606 passed, 16 skipped, 0 failed (12:21) |
| Trial merge with main `4f4a91a` (contract 1.3; `git merge-tree`, temporary worktree, not a ref) | `python3 -m pytest tests/unit tests/shell/test_A2_lint.py tests/shell/test_A2_parity.py tests/shell/test_A4_schema.py` (every test that reads `docs/INTERFACES.md`, `docs/DESIGN.md` or the tracker) | 1338 passed, 14 skipped, 0 failed |
| macOS, integration only, before the last test edit | `python3 -m pytest tests/integration` | 55 passed, 1 skipped (11:40) |
| shellcheck 0.11.0 | `python3 tests/helpers/shellfiles.py --shellcheck runtime home share/remote tests/fakes tests/container` (the CI command) | clean: 72 files (sh 69, bash 3) |
| tcsh 6.21 | `tcsh -n` over the 28 csh files `shellfiles.py --dialect csh` lists | clean |
| renderer | `python3 tools/render-config.py --check` | `runtime/generated` up to date (17 files) |

Skips are platform facts, each with its reason: EL `/etc/profile` stops `dash -l` before `~/.profile` (14); no
`checkbashisms` (4); no `shasum` on EL (2); gpg cannot be hidden from the base PATH on EL/Ubuntu (1); root-only
payload test (1); sibling checkouts for the fingerprint cross-check (1); macOS bash 3.2 (`--posix -i` reads
`~/.bashrc`, bash >= 4/5 features), no `/proc` and no `timeout(1)`; Ubuntu: Debian OpenSSH's group-modes patch,
no mandoc, container-only tests. GitHub CI was not re-run (no push from this stream).

## 6. Open issues

1. Live checks remain (S-01..S-08, the canaries): everything here is hermetic (shims, fake fleet, throwaway keys).
2. The first install of an account necessarily runs the candidate's own tooling (no installed anchor; OD-2 keeps
   it so). Since #23 that tool is at least the release commit byte for byte (a dirty clone is refused), and trust
   rests on `--trust-fingerprint` from the deploy checkout (or the pinned list an uninstall kept). Deploy does not
   verify the tag signature on the operator side before staging; doing so would close the first-install gap
   (a tag signed by a pinned key whose commit carries a tampered verifier would then be caught before any account
   runs it).
3. `df_timeout` fallback window (defect 4): bounded by SECS; only where `timeout(1)` is missing (macOS).
4. The ubuntu CI job no longer runs the shell suite (by design, section 2 #19); the Ubuntu-specific test fixes
   keep the whole suite green there anyway (`ubuntu:24.04` container, section 5).
5. Login cost (section 4): with a real KDC the login shells sit at or above the 150 ms budget at the slow end
   (tcsh first). The session helper's forks and the tail's integrity hashing are the places to win time.
6. D-6 / OD-9 (assigned to the Phase-3b fix pass, not X): deploy's pre-state does not use the report's account
   script, deploy runs write no `report-raw/1` records, and the two domain-key implementations still differ (C:
   marker first, fs key with the home's basename; D: `(server, inode, full path)`). They agree on MC-2 and MC-1 as
   they are (the fleet test checks the NFS case). OD-3 (one integrity rule set) and OD-4 (exit 4 for environment
   reasons of the verifier) are 3b work too; nothing on this branch depends on them.
7. Optional A3 R9 (A3's `tty` shim as a harness shim) not adopted: the integration tests run on real ptys.
8. GitHub CI itself was not re-run (no push from this stream); the CI changes were reasoned from run 48218456379
   and reproduced in the containers of section 5.
9. The contract text of section 3 (X-2..X-5, X-7, X-10, X-11) still describes the 1.2 behaviour or the
   "implemented:" side of decided open items; K2 owns it.
