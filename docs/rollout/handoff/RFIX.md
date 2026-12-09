# Hand-off: stream R-FIX (review findings and the remaining contract items)

Branch `fix/review` (worktree `wt/bootstrap-fixes`), from the merged main `a1c4f9e`. Not pushed, merged or tagged.
Scope: the 31 confirmed findings of the adversarial review, the contract items assigned to the fix pass (INTERFACES
17.1: OD-3, OD-4, OD-9 with D-6, OD-14), the login-cost savings the performance reviewer confirmed (DESIGN B.13),
and the contract text (INTERFACES 1.4). Every fix has a regression test that fails on `a1c4f9e` and passes on this
branch (checked by stashing the fix and re-running the test; tests that need `/proc` or GNU `timeout(1)` were checked
in the alma9 image). Commits are one per finding, or per tightly related group where the same lines change.

## 1. Findings: what was fixed

| Finding | Fix | Commit | Regression test |
|---|---|---|---|
| shell-runtime-1, installer-trust-3 | The drivers carry only the release id (`@ID@`) and build `$HOME/.mu2edaq/releases/<id>` (csh `$home`) at run time, so an NFS client that mounts the export at another path finds the release. csh driver: safe-mode PATH and one SAFE MODE (no-runtime) line when `lib/frag.csh` is missing. Smoke-test scratch HOME has the account layout. `status` flags a release of contract <= 1.3 whose absolute path this host cannot see (`no-runtime`, `E_INSTALL_FAILED`) | aca2d39 | tests/shell/test_R_home_path.py |
| shell-runtime-2 | `onintr -` before the backquote of 20-session.csh and 70-secrets.csh, `onintr` after evalcode.csh (tested on a pty: login, non-login, secrets, Ctrl-C at the prompt afterwards, re-sourcing ~/.cshrc at the prompt) | c1440b7 | tests/shell/test_R_csh_interrupt.py |
| shell-runtime-3 | Not containable in-process (section 3). doctor names local drop-ins that turn on `set -e`/`-u`, `set -o errexit|nounset` or use `${VAR?}`; INTERFACES 4 states the limit | 27f9723 | tests/shell/test_R_doctor.py |
| shell-runtime-4 | 20-session.sh, 70-secrets.sh and `_mu2edaq_id` switch `-x`/`-v` off around the helper call and the eval, and back on | 5e08409 | tests/shell/test_R_xtrace.py |
| krb-identity-secrets-1 | Every tty marker is paired with `MU2EDAQ_TTY_SESSION` (`<sid>.<leader start time>` from `/proc`, builtins only); a marker of another session on the same tty name unbinds (session, identity, krb --group, whoami) | 59c0cee | tests/shell/test_R_krb_binding.py |
| krb-identity-secrets-2 | `MU2EDAQ_KRB_PREV` unset unless `MU2EDAQ_KRB_TTY` is this terminal; `krb --back` refuses another terminal's PREV and a PREV holding a person who is not this shell's bound identity | 59c0cee | same |
| krb-identity-secrets-3 | `identity --clear` and `identity <other>` drop a token marked with `MU2EDAQ_VAULT_TTY`; an unmarked token stays | 59c0cee | same |
| krb-identity-secrets-4 | `identity --logout PID` destroys the bound `--krb` cache when PID leads its terminal session; init/bash_logout.sh and init/logout.csh call it (only when `MU2EDAQ_IDENTITY_CC` is set, no output). status counts a valid person-holding private cache that no live process names (`/proc/*/environ`) as stale, so `doctor --clean-caches` removes it | 59c0cee | same (pty logout in bash and tcsh; nested login shell keeps the cache) |
| installer-trust-2 (+ OD-4) | Verifier answers `ok <fpr> <tag object> <commit>`; the installer archives exactly that commit and refuses (exit 6) when the ref moved during verification; `update` takes install.lock before its fetch; the update check records the verified objects | e5b46b4 (+ 273ff64 for the X test) | tests/shell/test_R_install_trust.py |
| installer-trust-4 | A bare word ends at a blank or `;` (`#` inside is data); a quoted part glued to more characters and a leading `~` are not adopted; values read back through mu2edaq-secrets equal what bash exports | 995edd3 | tests/shell/test_R_install_adopt.py |
| installer-trust-5 | repair verifies the re-cloned installed tag with the installed verifier and checks out only the verified installed commit; otherwise no checkout (exit 6/4). Recovery text names `~/.mu2edaq/current/bin` (or `releases/<id>/bin`), not the clone | ff5e4da | tests/shell/test_R_install_trust.py |
| installer-trust-6 | The no-op path pins the trust list (when the verified signer is pinned and the list differs), adds a missing history line, writes a missing home-id | a45d349 | same |
| installer-trust-7 | An ownerless lock directory is claimed through `_df_lock_claim` (the only-owner check settles contention); `df_lock_state` unchanged | a1bcf74 | tests/shell/test_A0_common.py::test_lock_lost_mkdir_reply_is_claimed |
| installer-trust-8 | `install` without `--version` and `update` without `--to` take the newest annotated strict tag that verifies (at most 3 candidates; above the installed one for update) | 59d7f74 | tests/shell/test_R_install_trust.py |
| installer-trust-9 | doctor notes a pinned key (primary or signing subkey) that expires within 30 days or has expired (`gpg --show-keys` in a throwaway GNUPGHOME). No status issue code (section 3) | 27f9723 | tests/shell/test_R_doctor.py |
| fleet-tools-2 | A frameless session is "not reached" only for auth_denied/dns/refused/unreachable/jump_down or a connect timeout; otherwise `failed`, for install/uninstall/rollback `E_OUTCOME_UNKNOWN` (rollback undoes such an install step). Remote limit `kind_timeout - (10 + 2 x connect_timeout + 30)` | e83b0cc | tests/fleet/test_R_lost_session.py |
| fleet-tools-3 | Rollback overlays the source run's settings snapshot (explicit CLI options and runs_dir win) and reuses each target's transport from the source run's tasks.json | cced5bc | tests/fleet/test_R_rollback_settings.py |
| fleet-tools-4 | Local runs record their uid; rollback/--resume/ingest refuse on another host or uid (exit 3) unless `--allow-other-host` | 36089a0 | tests/fleet/test_R_local_modes.py |
| fleet-tools-5 | For an account accounts.yaml expects on the host's class, absence is trusted only from its own view or the root path: the report logs in as it, deploy blocks it (`_absence_trusted`) | f302904 | tests/unit/test_R_probe_trust.py |
| fleet-tools-6 | `--local` refuses root and accounts outside config/accounts.yaml (exit 64) | 36089a0 | tests/fleet/test_R_local_modes.py |
| fleet-tools-7 | commands.sh takes one of `total` round-wide slot directories per session | 97569f0 | tests/unit/test_R_print_caps.py |
| fleet-tools-8 | The report counts a direct session to a selection's jump host against its per_jump cap (deploy's cap_jump rule) | 9be5fd6 | tests/unit/test_R_report_caps.py |
| fleet-tools-9 | RunError/OSError are exit 3 (`E_PRECONDITION`), any other exception exit 3 (`E_INTERNAL`); one line, the JSON error document; `MU2EDAQ_DOTFILES_DEBUG=1` adds the traceback | 0deaf32 | tests/fleet/test_R_deploy_errors.py |
| performance-failure-modes-1 | The klist is skipped where its answer is unused (shared cache, PURGE_SHARED != person); `df_cc_principal` returns 124 on timeout and such a cache is not destroyed; cache-only calls bounded by `min(KRB_TIMEOUT, 2)` | 3a0ae5a | tests/shell/test_R_session_cost.py (EL: needs timeout(1)) |
| performance-failure-modes-2 | The MANIFEST loop prints and is captured once (linear); part of the OD-3 rewrite | 74ac5b7 | tests/shell/test_R_integrity.py::test_the_manifest_check_is_linear |
| performance-failure-modes-3 | df_timeout reads /proc/uptime for its start/end time; df_load_config skips $(df_rt) when DF_RT is set | e664f13 | tests/shell/test_R_forks.py (EL) |
| performance-failure-modes-4 | `id -u` unbounded (geteuid); `id -un` only in the group kinit | 06d45b0 | tests/shell/test_R_session_cost.py |
| performance-failure-modes-5 | The tail passes its host name to the lock code, uses `printf '%(%s)T'` on bash >= 4.2, cleans banner fields in place | a228e18 | tests/shell/test_R_tail.py (EL pid count) |
| performance-failure-modes-6 | A provisional snooze is written before asking; when it cannot be written the shell gets the notice, not the prompt; "y" removes it; a failed snooze is reported as such | a228e18 | tests/shell/test_R_tail.py |
| performance-failure-modes-7 | The measurement account carries a one-line 0600 secrets.env (`--no-secrets` leaves it out) | 7a8e489 | tests/integration/test_R_measure_rig.py |

Follow-ups inside the branch: f632fda (EL ShellCheck 0.10 SC2015 in the new doctor code; a comment that tripped
test_A3_lint's destroy-order check), 273ff64 (the X update-cycle test's tampered verifier speaks the 1.4 answer form).

## 2. Contract items (INTERFACES 17.1)

| Item | Done | Commit |
|---|---|---|
| OD-3 | One rule set implemented once: `df_integrity_scan` runs `libexec/mu2edaq-integrity --json` (120 s bound) of the running tree. Stricter side of each point: manifest_sha256 check, non-regular files missing and never opened, symlinks in scanned release dirs unexpected, absolute/`.`/`..`/`//` paths corrupt. One shared corpus (test_R_integrity.py) checks every case through `mu2edaq-integrity` and `verify`. Harness: `layout.write_manifest` updates INSTALLED.json's manifest_sha256; A4 fixture releases ship the scanner | 74ac5b7 |
| OD-4 | Verifier, `df_verify_tag`, install and update exit 4 for environment reasons, 6 only for trust reasons | e5b46b4 |
| OD-9, D-6 | The report's `compute_domains` runs deploy's `domains.build_domains` (section 13 class order); report ids keep their form, so the golden outputs are unchanged. **Not done:** D-6 (a) deploy's pre-state through share/report/collect.sh, (b) report-raw records in deploy run directories (not needed for one implementation; a larger change of C's account scripts) | fb1081c |
| OD-14 | A3's hand-off section 1.2 and the session helper's header and `--help` state A1's rule (the `.profile` flag) | d7e9400 |

## 3. Not fixed, or fixed partly, and why

1. **shell-runtime-3, containment.** No in-process form contains it: `command . f || :`, `{ . f; } || :`,
   `eval ". f" || :` and `if . f; then :; fi` were tried; bash 5 already ignores errexit inside a `||` list, bash 3.2
   and dash exit, and nounset/`${VAR?}` end bash's command list in every form. Scanning the local files at every start
   (non-interactive shells included) and skipping them would silently change their meaning. Done instead: doctor's
   note and the contract text; `test_the_containment_limit_is_real` pins the limit, so a shell that someday contains
   it is noticed. The tail does not print the note at login (login cost); F should document it.
2. **installer-trust-9, second half.** An expired key that is still pinned is still a trust rejection
   (`rejected:expired-key`, the SECURITY notice). Reclassifying it as a maintenance error is a design decision
   (DESIGN B.15) for the captain. No issue code was added for "key expires soon": DESIGN C.2 has none, and the tests
   pin the code set to C.2 (section 4).
3. **fleet-tools-2, re-read.** After an unknown outcome deploy does not run an extra status round to learn the
   state; the target is `failed E_OUTCOME_UNKNOWN`, its pre-state is journaled and rollback undoes it. `deploy verify`
   shows the real state.
4. **fleet-tools-5, foreign facts.** Only absence of an expected account is no longer taken from a probe account's
   session. Home path, inode and filesystem of other accounts (used for domains) still come from the probe's foreign
   view in login mode; member verification after an install catches a wrong grouping (DESIGN C.1), and a forged view
   can at worst make deploy install on another member of the same account.
5. **krb-identity-secrets-1, without /proc.** On macOS (development only) and for markers written by a release of
   contract <= 1.3 (no `MU2EDAQ_TTY_SESSION`), the tty name alone still decides. The first login after the update
   writes the session.
6. **krb-identity-secrets-4, non-login shells.** A `--krb` TGT made in an interactive non-login shell (a VNC xterm
   started without -ls) is not destroyed at its exit (no logout file runs; an EXIT trap would override users'
   traps). It is then a valid person cache that no process names: status reports it in `W_STALE_CACHES` and
   `doctor --clean-caches` removes it (Linux /proc).
7. **performance-failure-modes-5, HOSTNAME.** The tail still runs hostname(1) once: the tests fake the host through
   the hostname shim, and bash's HOSTNAME would bypass it. One fork (about 1 ms) left on the table.
8. **performance-failure-modes-1 (c) under macOS.** The 2 s bound of cache-only calls is real only with GNU
   timeout(1); macOS's fallback timer cannot end a child that keeps the pipe open (known, X defect 4).
9. **deploy exit 4 of install.** An install that exits 4 for an environment failure of the verifier is reported by
   deploy's account script as `E_INSTALL_FAILED` ("install exited 4"), not `E_TRUST`. Mapping 4 to a dedicated code is
   left to C.

## 4. Requests

**For stream F (README.md, INSTALL.md, CHANGELOG.md, docs/OPERATIONS.md, docs/TESTING.md, man/\*\*):**
- Recovery path: `~/.mu2edaq/current/bin/mu2edaq-dotfiles repair`, or `~/.mu2edaq/releases/<id>/bin/...` when
  current is broken; not the clone's tool (installer-trust-5).
- `mu2edaq-dotfiles(1)`: exit 4 for an environment failure of the verification (OD-4); `install` without `--version`
  and `update` without `--to` pick the newest annotated tag that verifies; repair's verified checkout; doctor's new
  notes (key expiry, local files with set -e/-u).
- `mu2edaq-verify-tag(1)`: answer `ok <fpr> <tag object> <commit>`, exit 4 for environment reasons.
- `mu2e-identity`/user docs: `identity --logout` at logout; a Vault token goes with its identity; `mu2e-krb --back`
  refusals; the terminal-session binding (tmux/screen/VNC on a reused /dev/pts number).
- Local drop-ins: a failure inside a file that turns on `set -e`/`-u` or uses `${VAR?}` can end scripts that source
  `~/.bashrc`/`~/.profile`; the drivers cannot contain it.
- `KRB_TIMEOUT`: kinit only; cache-only calls at most 2 s.
- `mu2edaq-dotfiles-deploy(1)`: `--allow-other-host`; `--local` only for managed accounts, never root; new
  deploy-local codes `E_OUTCOME_UNKNOWN`, `E_INTERNAL`; internal errors exit 3; rollback uses the source run's
  settings and transports.
- `mu2edaq-dotfiles-report(1)`: domains are deploy's; an expected account is collected through its own login.
- docs/TESTING.md: `tests/fixtures/X/measure_login.py` measures with a secrets.env (`--no-secrets`); new
  `tests/*/test_R_*.py` files; `layout.write_manifest` keeps manifest_sha256 current.
- CHANGELOG: contract 1.4 (INTERFACES 16).

**For the captain (docs/DESIGN.md, not edited by R-FIX):**
- B.11 step 3: the recovery command (installed release, not the clone).
- B.13: a hung KCM costs about 2 s (one bounded kdestroy) in the default configuration; the measured figures of
  section 5 below.
- B.15: the 30-day expiry warning is a doctor note; decide whether a C.2 code (e.g. `W_TRUST_KEY_EXPIRING`) and the
  reclassification of `expired-key` on a pinned key are wanted (both need C.2, the schemas and the rules table).
- D18 / B.6 / B.7: the logout destroys a person's `--krb` TGT (never the group cache); binding by terminal session.
- C.1: the report's domains are `build_domains`; local-mode runs are pinned to their host (`--allow-other-host`);
  the session-outcome rule and `E_OUTCOME_UNKNOWN`.
- C.2: an absence vouched for only by a probe account is not trusted for expected accounts.

## 5. Login cost (DESIGN B.13)

`python3 tests/fixtures/X/measure_login.py --runs 21 --json` inside the test images (`docker run --rm --init
--network none -v <tree>:/src:ro mu2edaq-bootstrap-test:<image>`, copied to /tmp/w, user dfbuild), the same
measurement tool for both trees (with a one-line secrets.env, perf-7). "Before" = `a1c4f9e`, "after" = this branch
(`1c2fb33`). Added = managed minus the baseline home; median of 21; aarch64 containers on Apple silicon (Docker
Desktop); the DAQ hosts are x86_64. Kerberos calls go to the shims (no KDC).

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

Interactive shells are 22-33 ms cheaper; non-interactive shells are unchanged within the run-to-run spread (X:
5-8 ms). With a real KDC (B.13: 25-60 ms for the group kinit of a login shell) a bash login now lands at about
110-145 ms and a tcsh login at about 125-160 ms: inside the 150 ms budget except tcsh with a slow KDC. Raw JSON:
the measurement files are not committed (scratch); the tool reproduces them.

## 6. Test status

Final runs on `1c2fb33` (the branch head before this file), 2026-12-09:

| Run | Command | Result |
|---|---|---|
| macOS 26, Python 3.12.1, bash 3.2.57, tcsh 6.21 | `python3 -m pytest -q -rs` | 3657 passed, 43 skipped, 0 failed (47:44, run while the containers ran) |
| AlmaLinux 9.9, Python 3.9.25, bash 5.1.8, tcsh 6.22.03 | `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9 -q -rs` | 3693 passed, 23 skipped, 0 failed (16:33) |
| AlmaLinux 10, Python 3.12, bash 5.2.26, tcsh 6.24.10 | `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma10 -q -rs` | 3693 passed, 23 skipped, 0 failed (16:13) |
| ShellCheck 0.11.0 (macOS) and 0.10.0 (alma9, alma10) | `python3 tests/helpers/shellfiles.py --shellcheck runtime home share/remote tests/fakes tests/container` | clean: 72 files (sh 69, bash 3) |
| tcsh 6.21, 6.22.03, 6.24.10 | `tcsh -n` over the 28 files of `shellfiles.py --dialect csh runtime home` | clean |
| renderer | `python3 tools/render-config.py --check` | `runtime/generated` up to date (17 files) |
| tracker | `python3 tools/render-tracker.py --check` | exit 0 |

Skips are the platform facts X listed (EL `/etc/profile` stops `dash -l` before `~/.profile`; no checkbashisms;
no shasum on EL; gpg cannot be hidden from the base PATH on EL; root-only payload test; sibling checkouts; macOS bash
3.2, no `/proc` and no `timeout(1)`), plus the new tests that need `/proc` or GNU `timeout(1)` (terminal sessions,
hung-KCM bounds, pid counts), which run in both EL images.

## 7. Open issues

1. Live checks (S-01..S-08, canaries) remain; everything here is hermetic.
2. D-6 (a)/(b) (section 2).
3. Sections 3 and 4: the design questions for the captain and the documentation for F.
4. GitHub CI was not run (no push).
