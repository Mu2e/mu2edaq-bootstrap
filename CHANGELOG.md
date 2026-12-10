# Changelog

All notable changes to mu2edaq-bootstrap. Versions are strict, annotated, GPG-signed tags `vX.Y.Z` whose `VERSION`
file equals the tag (decisions D20, D21); see `docs/OPERATIONS.md` section 4 for cutting a release.

## [0.9.3] - 2026-12-10

Contract 1.7. Person capture on hosts whose sshd delivers forwarded tickets into a shared KEYRING/KCM collection
(mu2e-mc1-worker-17/18, AlmaLinux 10.3, `default_ccache_name = KEYRING:persistent:%{uid}`), next to the per-login FILE
caches of the other hosts: mixed host environments are supported (user decision 2026-12-10).

Contract 1.7 (krb collections). The login runtime changes in one place, `mu2edaq-session`; the operator tools are
unchanged.

### Person capture from a shared KEYRING/KCM collection (contract 1.7 (krb collections))

- **Fixed: on hosts whose `krb5.conf` has `default_ccache_name = KEYRING:persistent:%{uid}` (mu2e-mc1-worker-17 and
  -18, AlmaLinux 10.3) the banner said `person none` after `ssh -K`.** There is no per-login FILE cache there:
  `KRB5CCNAME` is unset, the default cache is the persistent keyring (`Ticket cache: KEYRING:persistent:51937:51937`),
  `df_cc_class` says `shared`, and the default `KRB_PURGE_SHARED=always` purged it without reading the principal.
  The group ticket was right; the person was lost. The other MC-1 hosts (workers 01..16 on AlmaLinux 9.9, cr-04 on
  AlmaLinux 10.3, no `default_ccache_name`) use sshd's per-login FILE cache and were fine since 0.9.2.
- **Rule.** In a login shell with `SSH_CONNECTION` set, `IDENTITY_AUTO=on` and `KRB_COLLECTION_PERSON=ssh-login`
  (new, default), a shared KEYRING/KCM collection cache whose primary krbtgt ticket belongs to a person, carries the
  FORWARDED flag (`klist -f`, `f`; a person's own `kinit` has none) is treated like the `delegated` row (with
  `KRB_COLLECTION_WINDOW` > 0, new, default 0, also only if it started at most that many seconds ago; the live
  forwarded TGT on worker-17 was 21 min old on a fresh login, so no age check by default): the person is captured, Vault login
  if on, the cache destroyed, a private cache and the group kinit. The cache is destroyed also under
  `KRB_PURGE_SHARED=never`, with a note. Every other case keeps the shared behaviour and captures nobody. A plain
  `FILE:/tmp/krb5cc_<uid>` is not a collection. Non-interactive shells are untouched.
- Residual risk, documented in INTERFACES §10 and DESIGN A.2: two people logging in to the same account on one host
  within the window; the tty binding and `KRB_COLLECTION_PERSON=off` limit and remove it.
- Tests: 21 decision-table rows (`keyring-*`, `kcm-*`; the capture rows fail on 0.9.2), `df_cc_collection_ticket`
  cases in both klist year formats; the fake klist grew `-f`, MIT time stamps, KEYRING/KCM collections and
  `SHIM_KRB5_DEFAULT_CC`.

## [0.9.2] - 2026-12-10

Contract 1.7. Fixes the capture of the person from a forwarded login ticket (found on canary C-03); the rest of the
runtime is unchanged from 0.9.1. Canary accounts on 0.9.0/0.9.1 are offered it at login.

### Person capture from the forwarded login ticket (contract 1.7 (krb))

- **Fixed: no person was ever captured from a forwarded (`ssh -K`) login ticket, and that ticket was not destroyed.**
  sshd names its per-login cache from OpenSSH's template `krb5cc_<uid>_XXXXXXXXXX`, of which glibc's `mkstemp` fills
  only the last six characters: `FILE:/tmp/krb5cc_51937_XXXX43y1Bv` (seen on mu2e-mc1-cr-04, AlmaLinux 10.3; EL9 is
  the same). `df_cc_class` required exactly 6 characters after `krb5cc_<uid>_`, so the cache was `other`: the banner
  said `person none`, `mu2e-whoami` showed no person, and the person's TGT stayed in sshd's cache (readable by every
  user of the account) until sshd removed it at logout. A `delegated` cache is now `FILE:/tmp/krb5cc_<uid>_` plus 6
  to 16 characters from `[A-Za-z0-9]`; the person is captured, the ticket destroyed, and the group ticket made in a
  new private cache, as D13/D22 intended. Decision-table row `delegated-sshd-name-person-login` (fails on 0.9.1 in
  bash, dash and tcsh) and classifier cases for the real name.

## [0.9.1] - 2026-12-10

Contract 1.7. The login runtime, stubs, ssh fragments and signer keys are unchanged from 0.9.0; this release carries
the operator-side changes of the live checks (sandbox measurement, persistent pacing, the verify timeout) and is the
release of the canary update drill (C-06): canary accounts on v0.9.0 are offered it at login.

### Verify timeout (contract 1.7 (verify timeout))

- `timeouts.verify` defaults to 180 s (was 60): the remote per-account limit of verify and status sessions was the
  10 s floor, which slow hosts and CI runners exceeded (frame exit 124, "status: empty status output",
  `E_TOOL_BROKEN`). It is now 110 s with the default connect timeout. The e2e test prints the failing targets'
  journal records when verify fails.

### Contract 1.7: sandbox measurement and persistent pacing

Follows the first live G2 sandbox runs (2026-12-09 22:41-22:43 UTC, `mu2edaq-dotfiles-deploy sandbox --version v0.9.0`,
one run per target, back to back): seven targets passed with the real home unchanged, but every smoke command was
timed once with no baseline, so the "added" login time of gate G2 was unknown, and the 254-266 bytes on the stderr
of `bash -l -i` were counted, not recorded. S-07 (mu2edaq@g2gateway01) was blocked `E_UNREACHABLE` after 33 s with
ssh exit 255 and an empty stderr, right after S-03 and S-03r had used g2gateway01 as their jump host.

#### Sandbox (`share/remote/sandbox.sh`, `mu2edaq-bootstrap/sandbox/2`; deploy `sandbox`, `show-run`)

- **Baseline:** before the install the same smoke commands run with an **empty** throwaway home (system rc files
  only, same `env -i` environment and 20 s bound); the account's own and legacy rc files never run.
- **Samples:** `sandbox_samples` (default 5, 1-20) timed runs per command, empty home and installed; no further
  sample once a command's samples took 20 s together.
- **Metrics** per command (step record `sandbox.smoke[]`): `samples`, `samples_ms`, `median_ms`, `p95_ms` (nearest
  rank: the ceil(p/100 x n)-th smallest sample), `baseline_median_ms`, `baseline_p95_ms`, and
  `added_ms_p95 = p95_ms - baseline_median_ms`.
- **G2 budget:** the interactive commands (`bash -l -i`, `tcsh -l` when installed) need `added_ms_p95` below
  `sandbox_login_budget_ms` (default 250). Over it, the target stays `passed` with the new deploy-local warning
  code **`W_LOGIN_BUDGET`** (exit 1) and the detail starts with "over the G2 login budget"; `sandbox.budget`
  records `{limit_ms ok over unknown}`. Output of a non-interactive shell (`sh -l`, `bash -c true`) in the
  installed home, on stdout or stderr, is still a failure (exit 7, `E_RC_SYNTAX`), now with the command named.
- **Output heads:** the first 512 bytes of stdout and stderr of the first sample of every command (installed and
  baseline) are kept as text, redacted (the report's redactor plus every run of 24 or more token characters);
  `show-run` prints the table and the stderr heads of the interactive commands (control characters escaped).
- A shell that is not installed is reported as such (`tcsh -l: not installed`), not left out.
- Settings `sandbox_samples` / `sandbox_login_budget_ms`: YAML `sandbox.samples` / `sandbox.login_budget_ms`,
  environment `MU2EDAQ_DOTFILES_SANDBOX_SAMPLES` / `MU2EDAQ_DOTFILES_SANDBOX_LOGIN_BUDGET_MS`, options
  `--sandbox-samples N` / `--sandbox-login-budget-ms MS` of `sandbox`.

#### Connections (both fleet tools)

- **Why S-07's stderr was empty:** the per-run ssh configuration gives the jump hosts `ControlMaster auto` and
  `ControlPersist 120`, and a *direct* session to a jump host matches that block with the same `ControlPath` (`%C`)
  as the ProxyJump hop `ssh -l mu2edaq -F cfg -W ... g2gateway01.fnal.gov` of the previous runs, so the probe
  attached to (or became) that master. A ControlMaster client logs nothing at `LogLevel INFO` when its master dies
  ("Control master terminated unexpectedly" is `debug2`), and a `ControlPersist` master detaches with its stderr
  on `/dev/null`. Reproduced against a local sshd: a mux client whose master's connection the server drops exits
  255 with 0 bytes on stderr; the same session with `-o ControlPath=none` prints `Connection to ... closed by
  remote host.` g2gateway01 has one address, and a timed-out new connection prints `ssh: connect to host ...: Operation
  timed out` after one `ConnectTimeout`. **Every direct session now runs with `-o ControlPath=none`**; the hops of
  jumped sessions still share one master per (jump host, jump user). Discovery details now carry ssh's last
  message (`timeout: ssh: connect to host ... Connection timed out`, or "ssh exited 255 without a message").
- **Persistent pacing window:** the per-host window of new connections is kept in
  `~/.cache/mu2edaq-bootstrap/pacing-state.json` (setting `pacing_state`, YAML `limits.pacing_state`, environment
  `MU2EDAQ_DOTFILES_PACING_STATE`, option `--pacing-state FILE` of both tools; `none` turns it off), shared by every
  run of deploy and the report of the operator's account: a start is claimed under an `flock` and the file is
  replaced atomically, so back-to-back and concurrent runs together keep `connect_rate_per_host` per
  `connect_rate_window_s`. `--print-commands` seeds `commands.sh` with it (`rate/<host>.seed`, `rate/<host>.seen`)
  and `ingest` adds the script's starts back. A file that cannot be used never fails a run.
- **Jump hosts counted:** a session through a jump host counts as a new connection to the jump host too, unless a
  live ControlMaster carries the hop (`ssh -G` gives its `ControlPath`, a socket `connect()` tells whether a master
  listens; `commands.sh` asks `ssh -O check`).
- **Connect timeouts:** a connect or banner timeout of ssh itself (never the tool's own session timeout) on a host
  that accepted a connection within `connect_rate_window_s` before the attempt (this run or, through the state,
  another) is `throttled` and retried as a refusal is (a per-source limit that drops instead of refusing). The
  failing host is the jump host when the hop's own ssh names it (`ssh: connect to host <jump> port 22: ...`).
  Journal `throttles[]` entries add `host`; ssh exit 255 with an empty stderr stays `error`.
- Tests: `tests/unit/test_S_{sandbox_measure,sandbox_script,pacing_17}.py`,
  `tests/fleet/test_S_sandbox_pacing_fleet.py`; the fake fleet's `rate_limit` has `style: drop`.

## [0.9.0] - 2026-12-09

First release of the managed login environment, contract 1.6 (`docs/INTERFACES.md` section 16, including the
decisions of section 17.1), tagged at gate G0 after CI on GitHub and the full hermetic suite on almalinux:9,
almalinux:10 and macOS passed. It is the release candidate below (contract 1.5, prepared at 419df89) plus the three
1.6 changes of the first live checks: connection pacing, the lock races, and the baseline report fixes.

### Since the release candidate: contract 1.6

Contract 1.6 (`docs/INTERFACES.md` sections 14 and 16, decision of 17.1 dated 2026-12-09). Fixes the defect of the
first live report (2026-12-09 10:37 CST): `mu2edaq-dotfiles-report --hosts mu2e-mgr-01` (21 accounts, login mode,
through mu2egateway01) opened a probe and three account sessions within seconds; mgr-01's per-source rate limit on
new connections then refused every connection from the shared gateway for 50-60 s, 16 accounts were reported
`E_UNREACHABLE` ("refused") and the run exited 3.

### Fleet tools (`mu2edaq-dotfiles-deploy`, `mu2edaq-dotfiles-report`)

- **Pacing of new ssh connections per target host**, independent of the concurrency caps: at most
  `connect_rate_per_host` (3) new connections per `connect_rate_window_s` (60 s) to one host, over every round of a
  run (the discovery probe and the sessions after it share one window) and every retry; a held host waits while
  other hosts proceed. Sliding window in the executor (`executor.Pacing`, `executor.Pacer`, clock injectable);
  `--print-commands` applies the same window in `commands.sh` (whole seconds, `runs/<id>/rate/<host>`).
- **Throttle-aware classification and retry**: a `refused` (or, through a jump host's ControlMaster, a dead
  forward, `jump_down`) on a host that accepted a connection earlier in the run, or while another session to it
  was running, is `throttled`: retried after `throttle_backoff_s` (65 s), at most `throttle_retries` (2) times,
  then unreachable with reach `throttled`. A host that refuses from its first connection is still `refused`, at
  once. Throttling never triggers the root fallback.
- Recorded: report info code **`I_THROTTLED`** (49 codes; DESIGN C.2, both schemas), reach `throttled` in the
  report's `access` attempts and `reach` (`fleet-report-v1.json`), a run warning with the count, `-v` progress
  lines; deploy journal `session.throttled` / `session.throttles`, `end.throttled`, `result.json`
  `summary.throttled_sessions`, stderr notes.
- New settings in `FLEET_DEFAULTS`, YAML `limits.*`, environment `MU2EDAQ_DOTFILES_{CONNECT_RATE_PER_HOST,
  CONNECT_RATE_WINDOW_S,THROTTLE_BACKOFF_S,THROTTLE_RETRIES}`, options `--connect-rate-per-host`,
  `--connect-rate-window-s`, `--throttle-backoff-s`, `--throttle-retries` on both tools.
- **Root first on multi-account hosts** (user decision 2026-12-09): `config/fleet.yaml` `access_order` is
  `[root, login]` for `mgr` and `mc1-worker`; login is the fallback after `auth_denied` (or the reserved 103/104 on
  the root path). Deploy now runs the root sessions of one step and host as **one** session for all their
  accounts (`runuser` per account, each account's files written by that account); the report already did, and now
  also falls back to login after 103/104. A 21-account host costs one connection per step.
- Tests: fake fleet `rate_limit` per host (`count`, `window`, `style: channel|mux`) refusing with OpenSSH's
  messages; `tests/unit/test_P_{pacing,commands,root_batch}.py`, `tests/fleet/test_P_pacing_fleet.py`.

### Fixed: lock races (contract 1.6 (lock))

- Lock races (contract 1.6 (lock), `docs/INTERFACES.md` §9.5; CI run 48350991281): waiters no longer claim the
  fresh lock directory of the process that has just created it (contenders retrying in step could all withdraw
  from it, round after round, until their wait ran out); a directory without an owner file is claimed after
  `DF_LOCK_GRACE` seconds (default 5) and reported `stale unknown` after that; a stale lock is broken each time it is
  found, not once per call; a breaker judges each owner file again after moving it and puts a live one back; our
  own owner file is rewritten rather than adopted; the host name is resolved once per process. Stress harness
  `tests/fixtures/A0/lock_stress.py`, regression tests `tests/shell/test_R_lock_race.py`.

### Baseline report fixes (contract 1.6 (report), branch `fix/report-s09b`)

Defects of the read-only baseline report (S-09, 2026-12-09).

- **A home that does not exist is no longer `E_TOOL_BROKEN`.** On mu2e-mc1-worker-05 (root via `runuser`) mu2ecrv
  and mu2ecr01..06 have passwd entries and no home; `mu2edaq-dotfiles status` died with exit 4 and no output for
  every command. `status` (text and `--json`) now describes the missing home: a valid status/1 document with
  `home_stat.exists` false, nothing found, no issues, exit 4 (INTERFACES 8 "home unusable"); read-only, nothing on
  stderr. Every other command still refuses with exit 4 and creates nothing. The report gives such a target
  `I_NO_HOME` where `config/accounts.yaml` does not expect the account on the host class (mu2ecrv on mc1-worker)
  and `E_HOME_MISSING` where it does, and nothing else; deploy's plan, sandbox and install already skip it (now
  pinned by a fleet test).
- **The report says why Vault is unreachable.** The `network` check's probe of `/v1/sys/health` keeps curl's exit
  status: host facts `vault.curl_rc` and `vault.reason` (`dns`, `refused`, `timeout`, `tls`, `http:<code>`,
  `other:<rc>`), in the host record (`fleet-report-v1.json` `vault.reason`, `vault.curl_rc`) and the HTML host
  table; `W_VAULT_UNREACHABLE`'s detail ends with the reason and its hint names the fix: the port on the server
  (firewalld or a network ACL) for refused and timeout, the host's CA trust for tls, its resolver for dns. Same
  probe, same time bounds, still silent.
- Docs: MC-1 homes are NFS-shared (`/home` on mu2e-mc1-worker-05 is nfs4 from mu2e-mc1-worker-17:/nfshome), and
  mu2egateway01 and mu2e-trk-01 mount mu2e-mgr-01's `/home` (DESIGN A.2, C.4, C.7; OPERATIONS 1.3, 1.5, 1.6).
- Tests: the fake curl prints `-w`/`--write-out` (`SHIM_CURL_HTTP_CODE`, the URL map's 4th column); status on a
  missing home (sh, dash, bash --posix), the other commands' refusal, the report on the fake fleet with this tree's
  real status, collect.sh's reasons, rules and host records.
- **A home the account cannot enter** (the MC-1 provisioning bug, `root:root 0750`) is described by `status` too:
  owner, mode and file system from `stat`, `home_stat.enterable` false (new optional field), only
  `E_HOME_NOT_OWNED` / `E_HOME_NOT_WRITABLE`, exit 4; the report gives those codes instead of `E_TOOL_BROKEN`.
  Modes print with 4 digits (`0000` was `0`).
- **The ssh class follows the home domain** (captain decision 2026-12-09): `mu2egateway*` (host class `gateway`)
  get ssh class `mc2`, because mu2egateway01 mounts mu2e-mgr-01's `/home`; `mu2edaq-gateway*` keep `gateway`. A
  host-class rule may carry its own `ssh_class` (render-config checks it); the install smoke test checks the ssh
  class's expectation rows only (it also took the host class's, which would have failed every mu2egateway
  install).
- **Guard:** deploy refuses a home domain whose hosts map to different ssh classes (`E_DOMAIN_MIXED_SSH_CLASS`, no
  session), and the report flags it (`W_DOMAIN_MIXED_SSH_CLASS`, warn; 50 codes).

### The release candidate (contract 1.5, 419df89)

First release candidate of the managed login environment, contract 1.5 (`docs/INTERFACES.md` section 16,
including the decisions of section 17.1).

### Login runtime (DAQ accounts; POSIX sh, tcsh, one bash helper; no Python)

- Stub API 1, frozen for 1.x: `.bashrc .bash_profile .bash_logout .profile .cshrc .login .logout`, builtins only,
  with a re-entry guard and kill switches (`MU2EDAQ_DOTFILES_DISABLE` in the environment or in bash's command
  string, `~/.mu2edaq/disable`, `disable.<shorthost>`, a dangling `current`) that select safe mode.
- One driver for bash and POSIX sh (bash and sh flavours) and one for tcsh; ENV phase `00-19` in every shell,
  fork-free and silent; INTERACTIVE phase `20-89`; the tail last. Guards against `exit`, `set -e -u -f`, `cd` and
  Ctrl-C in fragments and local drop-ins (sh/bash); tcsh output of helpers evaluated only through
  `lib/evalcode.csh`.
- Fragments `10-path 12-manpath 14-env 20-session 30-identity 40-tools 50-aliases 55-functions 60-prompt
  70-secrets 80-host 85-account` with sh/bash/csh parity; host and account drop-ins; `~/.mu2edaq/local/`.
- `mu2edaq-session`: the Kerberos decision table (D22, D23): person captured from the delegated login ticket, which
  is destroyed; the group keytab's ticket in a private cache that survives logout; identity and Vault token bound
  to the tty; optional SPNEGO Vault login (off).
- `mu2e-identity`, `mu2e-krb`, `mu2e-vault-login`, `mu2e-whoami` (`mu2edaq-identity`); per-shell git identity with
  `user.useConfigOnly` (D5).
- `mu2edaq-secrets` (environment > Vault > `~/.mu2edaq/secrets.env`, parsed, never sourced), `mu2edaq-dotenv`.
- `mu2edaq-tail`: banner, lock state, integrity (full list once per terminal session), update notice, detached
  update check, `[y/N]` update prompt with snooze.
- Managed `~/.gitconfig` (gh credential helper `gh-credential`) and `~/.ssh/config` built from `ssh/config.d`
  fragments per ssh class, reproducing the live mu2e-mgr-01 options; 191 `ssh -G` expectations.

### Installer and trust (`mu2edaq-dotfiles`, POSIX sh)

- `install update status verify diff repair rollback uninstall disable enable doctor version`, exit codes 0-7,
  `--json` documents (`share/schema/{status,installed}-v1.json`).
- Immutable releases under `~/.mu2edaq/releases/`, atomic `current` swap, sha256 MANIFEST, smoke tests on the
  target host before activation, backups and adoption of legacy files (secrets, controlroom block,
  `safe.directory`), retention GC, supporting tools (gh 2.104.0, bao 2.6.6, uv 0.13.13, pinned by sha256) and
  packages (mu2edaq-cluster-tools `t01.01.01`, mu2edaq-shifter-tools `t01.02.00`).
- `mu2edaq-verify-tag`: strict annotated signed tags, `VERSION` = tag, every signing key pinned, private GnuPG
  home, isolated git. `mu2edaq-update-check` pre-verifies candidates in the background.

### Fleet tools (operator side, Python 3.9 + PyYAML)

- `mu2edaq-dotfiles-deploy`: plan, install/update per home domain, verify, sandbox, canary with pause and decision,
  rollback of a run, uninstall, emergency disable/enable through the root path or the out-of-band login, print
  mode with `ingest`, run directories with an append-only journal; exit 5 "waiting for the operator".
- `mu2edaq-dotfiles-report`: read-only collection with a staged status, 48 issue codes with fixes, home domains,
  group x account matrix, `--compare`, `--from-dir`, redacted text/JSON/HTML.
- Shared settings (`config/fleet.yaml`, `.env`, `MU2EDAQ_DOTFILES_*`, CLI) with `--show-config`.

### Documentation and build

- README, INSTALL, ARCHITECTURE, OPERATIONS (runbooks, every issue code), TESTING, OPENBAO; 42 man pages (16
  commands, 18 file formats, 7 library pages, the overview `mu2edaq-bootstrap(7)`), lint-clean with mandoc and
  groff.
- `bootstrap.sh` (`./venv`, `pip install -e '.[dev]'`), `requirements.txt`, `requirements-dev.txt`, `.env.example`,
  thin `CMakeLists.txt` (install of the operator tree and man pages; ctest runs pytest by layer, shellcheck,
  mandoc, groff and the render checks).

### Fixed during integration (stream X; each its own commit)

- Security: deploy installs now run the **installed** release's tooling against the candidate where a release
  exists (OD-2); a first install refuses a clone whose work tree is not clean (`E_CLONE_BROKEN`); the
  `--source` fallback to the candidate clone's signer list is removed, so a first install needs
  `--trust-fingerprint` (OD-1); deploy's git runs no hook, fsmonitor or `ext::` of the clone.
- "Read-only" probes (`gh --version`) wrote `~/.local/state/gh/device-id` into the homes they inspected: every
  third-party version probe now runs in a private scratch HOME.
- The out-of-band recovery line is `exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l` (the older prefix form
  is "Command not found" in tcsh login shells).
- `INSTALLED.json` `commit` may be null only for `dev-*` installs (OD-7); the report's `report.*` settings joined
  the shared table (OD-10); the report and `status` agree on `W_K5LOGIN_MISSING`, `W_KEYTAB_MISSING`,
  `W_SSH_SELECTOR` and `.tcshrc` (OD-11); an install that exits 1 without drift is no longer reported as drift.
- Test robustness on Debian/Ubuntu and under load (readiness markers instead of fixed delays; OD-13: a SIGINT in
  the payload's first moments is delayed, not lost).

### Fixed in the review (stream R-FIX, contract 1.4; each finding has a regression test)

- Drivers carry only the release id and find the release under `$HOME` at run time: an NFS client that mounts the
  home elsewhere no longer runs every login in safe mode (tcsh silently bare). `status` flags an older release whose
  absolute path this host cannot see.
- Trust: the installer archives exactly the commit the verifier named (`ok <fpr> <tag object> <commit>`) and stops
  (exit 6) when the tag moved meanwhile; `update` takes the install lock before it fetches; `install` without
  `--version` and `update` without `--to` take the newest annotated tag that verifies (a stray tag no longer blocks
  them); `repair` checks a re-created clone out only at the verified installed commit; a no-op reinstall finishes
  the trust pin, history line and `home-id` an interrupted install left undone; adoption takes a secret exactly as
  sh sets it.
- Exit codes (OD-4): a verification that fails for an environment reason (timeout, gpg, clone, pinned list, tag,
  commit) exits 4; only a trust failure exits 6.
- One integrity rule set (OD-3), implemented once in `mu2edaq-integrity` and run by `status`, `verify`, `repair` and
  the install no-op check; linear in the MANIFEST size.
- Kerberos and identity: markers bound to the terminal session (`MU2EDAQ_TTY_SESSION`; tmux, screen and VNC on a
  reused `/dev/pts` number); `MU2EDAQ_KRB_PREV` and `mu2e-krb --back` refuse another terminal's cache; a Vault token
  goes with its identity; a person's `--krb` TGT is destroyed when the login shell of its terminal exits (never the
  group cache); stale person caches counted and cleaned by `doctor --clean-caches`.
- Login path: `onintr -` around the csh helper calls; `set -x`/`-v` off around evals that carry secrets; a hung
  sssd-kcm costs about 2 s, not `2 x KRB_TIMEOUT` (cache-only Kerberos calls bounded by `min(KRB_TIMEOUT, 2)`);
  fewer forks in the session helper and the tail (interactive logins 22-33 ms cheaper in AlmaLinux 9 and 10); no
  update prompt whose "no" cannot be recorded; ownerless lock directories are claimed.
- `doctor` notes a pinned release key that expires within 30 days or has expired, and names local drop-ins that turn
  on `set -e`/`-u` or use `${VAR?}` (a failure inside them cannot be contained; INTERFACES 4).
- Fleet tools: the report's home domains are deploy's `build_domains` (OD-9); an expected account is never taken out
  as absent on a probe account's word; a session lost after its payload started is `E_OUTCOME_UNKNOWN` (rollback
  undoes it); internal errors exit 3 (`E_INTERNAL`); `--local` only for managed accounts and never root; runs of the
  local modes stay on their host and uid (`--allow-other-host`); rollback uses the source run's settings and
  transports; `commands.sh` keeps the total session cap; the report counts direct sessions to a gateway against its
  `per_jump` cap.

### Release preparation (contract 1.5; findings BS-001 to BS-005 of the mega-review)

- **Releases ship the man pages** (BS-003, captain's decision): `man/` is part of the installer's `git archive` of
  the verified commit and becomes `releases/<id>/man/`, covered by the MANIFEST; `12-manpath` (sh and csh) puts
  `~/.mu2edaq/current/man` on `MANPATH` after `~/.local/share/man` and `~/man`, so `man mu2edaq-dotfiles` works in
  every managed shell. The integrity check at login now hashes these 42 pages as well: about +8 ms per interactive
  login shell in AlmaLinux 9 (local disk; DESIGN B.13), nothing for non-interactive shells.
- An identical reinstall with `--trust-fingerprint` re-pins a missing or empty `state/trust-pinned` and so clears
  `error:no-pinned` (BS-004; the no-op path of 1.4 already did it, now stated in the contract and pinned by
  regression tests; the manual copy in `docs/OPERATIONS.md` 3.4 is gone).
- The `.bashrc` stub comment names the recovery line that tcsh login shells parse,
  `ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'` (BS-001).
- doctor's 30-day release-key expiry note is verified and stays a note: no issue code; an expired key that is still
  pinned stays a trust rejection (BS-005, DESIGN B.15).
- `tests/helpers/README.md` names the container user `dfbuild` (BS-002); DESIGN and the user documentation
  describe the review fixes (RFIX section 4).

### Known open items

Live sandboxes, canaries and waves; D-6 (a)/(b) (deploy's pre-state through the report's account script, report-raw
records in deploy runs; optional); mu2edaq-kerberos v1.3.0 held (`mu2e-krb` refuses until then); D22/D23 and OD-8 to
be decided by the user at G3 and G1. See `docs/OPERATIONS.md` section 6.
