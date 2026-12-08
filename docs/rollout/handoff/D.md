# Stream D (report tool and schemas): hand-off

Branch `feat/report` (from main 993f36f). Owned paths only: `src/mu2edaq_bootstrap/report/*`, `share/report/*`,
`share/schema/*`, `tests/unit/test_D_*.py`, `tests/fleet/test_D_*.py`, `tests/fixtures/D/*`, this file.

## 1. Delivered

| Path | What |
|---|---|
| `share/schema/status-v1.json` | draft-07 schema of `mu2edaq-dotfiles status --json` (INTERFACES 9.4); the binding field list for A4 |
| `share/schema/fleet-report-v1.json` | the report document `mu2edaq-dotfiles/fleet-report/1` (DESIGN C.2) |
| `share/schema/installed-v1.json` | `INSTALLED.json` (INTERFACES 9.2, contract 1.1) |
| `src/mu2edaq_bootstrap/report/cli.py` | `main()`; `python -m mu2edaq_bootstrap.report.cli` (what `bin/mu2edaq-dotfiles-report` runs) |
| `report/collect.py` | staging, session plan (probe, login, root fallback), executor, frame parsing |
| `report/model.py` | Issue, Attempt, HostInfo, Target, RunInfo; raw records `mu2edaq-dotfiles/report-raw/1` |
| `report/rules.py` | the rules table: all 48 codes of DESIGN C.2 with severity, check and hint; `evaluate()` |
| `report/aggregate.py` | home domains, matrix, summary, `--compare`, exit code, the report document |
| `report/redact.py` | whitelists and text scrubbing applied to every output (H-17) |
| `report/render_{text,json,html}.py` | the three outputs |
| `share/report/collect.sh` | the account script sent in B's payload (POSIX sh, read-only) |
| `share/report/report.{css,js}` | inlined into the HTML |

Test IDs:

| ID | Files | What it proves |
|---|---|---|
| H-15 | `test_D_schema.py`, `test_D_rules.py`, `test_D_report.py` | the status schema's top level equals the 9.4 list (parsed from INTERFACES.md), k5login keys equal the 9.4 bullet, issue codes and severities equal the C.2 table (parsed from DESIGN.md) and the rules table; one case per derivable code; golden issues of the run1 fixtures; golden text of `--from-dir` and of `--compare`; the JSON validates against `fleet-report-v1.json`; the HTML parses, is balanced, has no loading element, no URL attribute, no `://` at all, a CSP `default-src 'none'`, both themes, and every target and matrix row without script |
| H-16 | `test_D_fleet.py::test_h16_*`, `test_D_lint.py::test_account_script_output_and_read_only` | a root-mode and a login-mode run leave every mtime, size, mode and content of every fake host sandbox unchanged (seeded homes, NFS homes, locks, releases); no payload directory is left; the operator HOME is untouched; the account script alone changes nothing |
| H-17 | `test_D_redact.py`, `test_D_report.py::test_h17_*`, `test_D_fleet.py::test_h17_*` | person principals (with and without instance), e-mail addresses, Vault/GitHub/API tokens and plain secrets, made up at run time and planted in `.k5login`, `.profile`, `~/.vault-token`, `secrets.env`, `.gitconfig`, a leaking status (every section, issues, extra keys), the account script's stderr, raw-record errors and facts, and the `--operator-principal` value never appear on stdout, stderr, `report.{json,txt,html}` or `raw/`; the group principal survives |
| H-20 (D part) | `test_D_lint.py` | Python 3.9 grammar, imports stdlib + PyYAML only (static, and a runtime probe that also works on 3.9) |
| H-21 (D part) | `test_D_lint.py` | shellcheck (default severity), `sh -n`, `dash -n`, `bash --posix -n` of `collect.sh` and the stub |

Also: `--from-dir` (raw records and bare status documents, unreadable files), raw round trip, `--compare`, exit codes
0/1/2/3 under each `--fail-on`, the settings layers (CLI > env > YAML), usage errors (64), `--local` on a fleet host,
the jump-down attribution, reserved frame codes, the launcher.

## 2. Interpretations of INTERFACES 9.4 (`share/schema/status-v1.json`)

The schema is the "full field list" 9.4 delegates to D. What 9.4 states is enforced literally; everything else is
an interpretation, listed here so A4 and the captain can confirm or correct it.

**Enforced from 9.4.** Schema id `mu2edaq-dotfiles/status/1`; all 34 top-level keys required, in contract order, and
no other top-level key (`additionalProperties: false`); `kerberos.k5login` has exactly `present mode owner_ok
principals_count malformed duplicates` (required) plus `operator_listed` (optional: only with
`--operator-principal`) and nothing else; `kerberos.keytab` holds group service principals only; issues are exactly
`{code, severity, detail, hint}`.

**Interpretations.**
1. *Issue codes.* 9.4 says the codes come from "DESIGN §B.3"; B.3 is the stub sketch, the table is in **C.2**. The
   enum is the 48 codes of C.2, and the severity must match the code's row (E error, W warn, I info), enforced with
   `if/then`.
2. *Closed sections.* `kerberos` (and `k5login`, `keytab`, its `files[]`, `ccache`), `git` (+`gh`), `vault`,
   `secrets_scan` (+`files[]`, `secrets_env`) and `issues[]` have `additionalProperties: false`: these are where a
   principal, an identity or a secret could leak. Every other section accepts extra diagnostic keys.
3. *Group service principal* = `primary/instance[/...]@REALM` with an upper-case realm (at least one `/`): a person
   principal (`name@REALM`, INTERFACES 10) can never validate there. Keytab entries that are not known group
   principals (`generated/kerberos-principals.txt`) are only counted in `files[].unknown`.
4. *Types and nullability.* Booleans are `true/false`; unknown values are `null` rather than absent. Times: ISO
   `YYYY-MM-DDTHH:MM:SSZ` (`collected_at`, `installed_at`), compact UTC for `backups.latest`, either for
   `home_id.created`; epochs are integers. Modes are octal strings of 3 or 4 digits (`"0750"`). `version` is
   `vX.Y.Z` or `dev-<sha7>`; `commit` 40 (or 64) lower-case hex; fingerprints 40 (or 64) hex. `stub_api` may be a
   string (as in INSTALLED.json) or an integer. `host_class` is one of the seven classes of 13, or null.
5. *Section contents* (field: meaning):
   - `host` FQDN (`df_fqdn`), `short` short name, `uid` integer, `home` absolute path.
   - `home_stat`: `exists owner owner_uid owner_ok mode writable inode fs_source fs_type fs_target` (stat of the home
     plus `findmnt -no SOURCE,FSTYPE,TARGET -T HOME`; `fs_source` `server:/export` for NFS). Required: all but
     `owner_uid`. The report builds home domains from `inode`, `fs_*` and `home`.
   - `home_id`: the parsed `state/home-id` (`present valid uuid host path inode created`), `valid` = its path and
     inode match this home; `null` or `present:false` when absent.
   - `installed`: `current` resolves to a release with INSTALLED.json. `version commit release_id installed_at
     installed_by stub_api` are INSTALLED.json's (null when not installed). `host_class` is INSTALLED.json's when
     installed, else the class of this host from the staged `generated/hostclass.tsv`.
   - `safe_mode`: `active`, `reason` (`env cmdline file host-file no-runtime` or null, the kill-switch order of
     section 3) and `current` (`ok missing dangling`).
   - `integrity`: `status` (`clean drift not-installed manifest-missing manifest-corrupt skipped error`),
     `modified missing unexpected` (paths relative to HOME, as `mu2edaq-integrity` prints them),
     `manifest_sha256_ok` (INSTALLED.json `manifest_sha256` vs MANIFEST).
   - `legacy`: `files[]` = the `legacy.files` of section 12 (`path class sha256` plus `source commit date` for
     pristine files; `class` is `pristine` or `hand-edited`), `controlroom_block` (files holding
     `# >>> mu2edaq-controlroom >>>`), optional `helpers` (stale `~/bin/get_krb_*`, `set_git_env.sh`).
   - `clone`: `present ok head tag` (+ `detached origin`) of `~/.mu2edaq/bootstrap`.
   - `update`: `available` (state/latest names a newer verified or unverified tag), `check_failing` (status
     `error:*`), `latest` (the parsed 9.3 `latest` line: `status tag tag_object commit checked host`), optional
     `mode` and `snooze`.
   - `lock`: `install` and `check` as `{state free|held|stale, owner, age_s}` (`df_lock_state`), `staging` (release
     directories `releases/*.tmp` left behind).
   - `backups`: `count bytes latest`. `trust`: `pinned` (state/trust-pinned), `signer_fpr`, `signer_pinned`,
     optional `release`.
   - `packages`: `tools[]` (`name required found version ok`, optional `min_version path`) and `packages[]`
     (`name ref present status`, status `clean drift not-installed not-released error unknown`).
   - `shells`: `login login_ok syntax[] tcshrc` (+ `available`); `syntax[]` = `{shell bash|sh|tcsh, file, ok}`.
   - `kerberos.ccache`: `default shared_present shared_has_person private_count stale_count`.
   - `ssh`: `dir_ok config_ok config_managed config_parse_ok keys keys_perms_bad expectations selector` (+ modes);
     `expectations` = `{checked failed failures[{dest key expected actual}]}` from config/ssh-expectations.yaml;
     `selector` = `{present config}` (`config` = the SSH_SELECTOR_CONFIG file of fragment 40-tools).
   - `git`: `version` (null = git missing) `gitconfig_managed user_block use_config_only gh{present version
     hosts_yml}`; never `user.name`/`user.email`.
   - `vault`: `addr reachable token_file` (+ `bao login secrets`); never a token; `reachable` is null with
     `--no-network`.
   - `secrets_scan`: counts only: `files_scanned findings files[{path count}] secrets_env{present mode keys}` (+
     `mode_ok`). No variable names, no values.
   - `exit_code`: the status command's own exit code (0..7, section 8).

## 3. Report design decisions

- **Account script, not `share/remote/status.sh`.** The report sends its own account script
  (`share/report/collect.sh`) under payload kind `status` (`build_payload(..., script=...)`): it prints host facts,
  account existence and the staged status. C's `share/remote/*` does not exist in this branch; the invocation is
  exactly 14.3's: `/bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" status --json --source
  "$MU2EDAQ_PAYLOAD_TREE" --no-network [--operator-principal P]`.
- **Staged tree** (`--source`, default this checkout): `VERSION runtime/ home/ ssh/ config/ keys/ share/` without
  `share/report` and `share/schema`; regular files only, deterministic gzip tar (owner root, mtime 0, modes
  0644/0755), at most 32 MiB.
- **Network.** Status always runs `--no-network` (one GitHub and Vault check per account would be ~1500 requests
  per fleet run). With the `network` check, the account script of one account per host probes Vault health
  (`curl .../v1/sys/health`, the address from the *staged* tree's `generated/config.sh` only; never this
  checkout's, so a test tree cannot reach production) and GitHub (`git ls-remote` of `repo_url`, isolated git
  config). The operator side resolves the releases once (`versions.remote_releases(repo_url)`), unless
  `--skip-release-check`.
- **Session plan** (same access rules as deploy). Per host, modes from `access_order`; the next mode only after
  `auth_denied`. Login mode with several accounts first runs one probe session as a `probe_accounts` account: it
  collects that account (if selected) and lists which of the others exist (`getent`), so absent accounts cost no
  failed login (DESIGN C.1 discovery); a host the probe cannot reach is not tried again. Then one session per
  existing account; denied ones move together to one root session. Root mode: one session runs every account
  through `runuser` and reports absent accounts itself (exit 100). `JumpLedger` re-attributes `jump_down` through a
  proven hop to `refused`.
- **Reserved frame codes** (B.md): 100 absent (`-`, `I_ACCOUNT_ABSENT`); 101, 103, 104: `E_UNREACHABLE` ("root path:
  runuser is not installed", ...); 105 payload setup failed, 124 the account script timed out on the host, no
  frame, a cut frame, invalid or wrong-schema status output: the host was reached, so `E_TOOL_BROKEN` with the
  reason (and the target counts as incomplete coverage).
- **Missing status keys** are a run warning, not an issue (one contract slip in A4 must not turn every target red);
  a non-object or a different `schema` value means the target was not collected.
- **Issues.** The status's own issues are kept (severity normalised to the table, the table's hint when empty,
  unknown codes dropped with a run warning); the report also derives every code from the fields, the status's
  detail winning for a code both produce. Choices worth confirming:
  - `I_ACCOUNT_ABSENT` stays info even where `expected_on` lists the class (C.2 fixes the severity); the detail says
    "config/accounts.yaml expects it on <class> hosts".
  - Home missing: `E_HOME_MISSING` where the account is expected on the class, else `I_NO_HOME` (matrix `-`).
  - `E_INSTALL_FAILED`: `current` dangling, or `releases/*.tmp` left with a free install lock.
  - `E_TRUST`: a `rejected:*` update candidate, a strict-tag install without pinned signers, or a signer that is not
    pinned.
  - `E_TAG_MISMATCH`: the installed commit, or the clone's HEAD, differs from the repository's commit for that tag.
  - `W_UPDATE_AVAILABLE`: the repository's latest tag is newer than the installed strict tag (without a repository
    answer: `update.available` of the status); never for `dev-*` installs.
  - `W_LEGACY_FILES`: any hand-edited legacy file, stale helpers, or pristine legacy files still present on an
    installed home. Pristine files of a never-installed home are expected and raise nothing.
  - `W_DRIFT` also covers package drift (`packages[].status = drift`). `W_TOOL_MISSING` also covers a released
    package that is not installed; `E_TOOL_BROKEN` a tool that is found but fails or is too old, or a package
    whose status failed.
  - `W_K5LOGIN_PERMS`: owner not ok or group/other-writable; `W_K5LOGIN_MALFORMED`: malformed or duplicate lines;
    `W_KEYTAB_PERMS`: any group/other bit or a foreign owner.
  - `W_SECRET_IN_DOTFILE` also covers a `secrets.env` wider than 0600.
  - `W_BACKUPS_LARGE`: more than 256 MiB or more than 30 backup sets (`rules.BACKUPS_LARGE_*`).
  - `W_VAULT_UNREACHABLE` comes from the status (`vault.reachable: false`) or, with the `network` check, from the
    host's Vault probe (then on every collected target of that host).
  - `I_SHARED_HOME` on every member of a multi-host domain; `W_HOME_ID_CONFLICT` for an invalid marker or one
    valid marker seen in two domains (a copied home).
  - `I_ACTIVE_SESSIONS` from `who` on the host (account script).
- **Checks.** `all` = `dotfiles home packages shells kerberos ssh git vault secrets network`; opt-ins
  `keytab-kinit` (`kinit -k -t ~/.krb5/<account>.keytab` (else `mu2edaq.keytab`) into `KRB5CCNAME=MEMORY:`, bounded
  10 s) and `ssh-probe` (BatchMode connections with `StrictHostKeyChecking=yes UpdateHostKeys=no ControlMaster=no
  ControlPath=none`, so nothing is written, to each `--ssh-probe-dest`; failures are `W_SSH_EXPECTATION`).
  Coverage, root path, broken tools and active sessions are `core` and always reported. A disabled check also
  removes its section from the target records.
- **Home domains.** Key `(home server, inode, home path)` per account, home server = the NFS server (resolved to the
  inventory FQDN) or the host itself, so mgr-01 (XFS) and its NFS clients (same file id) form one domain; a target
  without an inode joins its valid marker's domain. `kind` marker/nfs/local/unknown; `primary` the NFS server if
  it is a member, else best class rank (`mgr mc2 mc1-gateway gateway mc1-worker mc1-console teststand`), then
  name; `consistent` = one version, one release id, one marker.
- **Matrix symbols.** `-` absent or `I_NO_HOME`; not collected: `~` jump down, `N` denied, `x` otherwise;
  collected: `x` any error, `d` drift, `u` update available **or not installed** (an install is pending), `.`
  otherwise (warnings that are neither do not change the symbol). A cell shows the worst of its targets
  (`x N ~ d u . -`); a blank cell had no selected target. Text columns are the accounts without their common
  prefix (`mu2e`), printed vertically.
- **Exit codes.** `--fail-on never`: 0. Otherwise 3 when coverage is incomplete (a selected target neither
  collected nor known absent), else 2 with errors, else 1 with warnings (`--fail-on warn`, the default), else 0.
  Usage and configuration errors: 64 (bad options, selection terms that match nothing, settings files, the
  inventory, limits such as `--per-jump 9`, unknown modes in `access_order`; all found before any session
  starts). An internal error or Ctrl-C before a report exists: 3 (never 1, which means warnings); Ctrl-C during
  collection still writes the partial report (exit 3).
- **Settings.** Deploy's table (`settings.FLEET_DEFAULTS`) plus `report_checks` (YAML `report.checks`, env
  `MU2EDAQ_DOTFILES_REPORT_CHECKS`) and `report_fail_on` (`report.fail_on`, `MU2EDAQ_DOTFILES_REPORT_FAIL_ON`); the
  `REPORT_` prefix keeps them clear of the login knobs. `--out`, `--source`, `--operator-principal`, `--run-id`
  and `--ssh-probe-dest` are command line only. `SOURCE_DATE_EPOCH` fixes the run timestamps (golden tests).
- **Outputs.** Text on stdout (`--json`: the document). `--out DIR` (created 0700, files 0600, written
  atomically): `report.{json,txt,html}` and `raw/` (one raw record per target plus `_run.json`, redacted); raw
  records of targets that are not in the run are removed from `raw/` (nothing else is touched).
- **`--from-dir DIR`** reads `DIR/raw/*.json` (or `DIR/*.json`): raw records (`report-raw/1`), the run file
  (`report-run/1`: repository releases and inventory of the collecting run) and bare `status/1` documents;
  anything else is skipped with a run warning; selection options are refused (64). Rules are re-evaluated, so old
  raw data gets new rules.
- **`--compare PREV.json`** must be a `fleet-report/1` document; per target key: version, symbol, new and resolved
  issue codes; added and removed keys; in `summary.changes` (the top level stays the 8 keys of C.2).
- **`--local`**: this host (`hostname -f`, looked up in the inventory if one is found), the payload through
  `/bin/sh -s` without ssh; the current account in login mode, or as root the selected accounts in root mode.
- **Redaction** (`redact.py`): status whitelists as in section 2 item 2, then every string of every output: person
  principals -> `<principal>` (group principals and `<managed account>/<instance>@REALM` survive), e-mail addresses
  -> `<email>` unless the local part is a managed account (`account@host` keys survive), `NAME=value` and JSON
  `"NAME": "value"` for names containing KEY (not KEYTAB), TOKEN, SECRET, PASSWORD, PASSWD, CREDENTIAL, token
  shapes (`hvs.`/`hvb.`/`s.` Vault, `gh?_`, `github_pat_`, `sk-`, `xox?-`, AWS key ids, JWTs, PEM private keys),
  and the `--operator-principal` value. Hex digests, fingerprints, hosts and paths are left alone. The operator
  principal is passed to the hosts as a payload argument (visible in `ps` on the host while status runs) and is
  never written to any output.
- **HTML.** URL schemes are stripped from displayed values (`github.com/...`), so the file contains no `://`;
  CSP `default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'`; the theme choice is kept in a
  cookie, with `localStorage` as the fallback for local files (cookies do not work there).

## 4. Requests to other owners

| # | To | Request |
|---|---|---|
| D-1 | captain | INTERFACES 9.4: the issue codes are in DESIGN **C.2**, not "DESIGN §B.3". |
| D-2 | captain, A4 | INTERFACES 8 lists `status [--json] [--home DIR] [--no-network] [--operator-principal P]`, but 14.3 runs `status --json --source <staged>`. Please add `--source DIR` to the status line of 8 (status from a staged tree inspects the account's install). The report passes `--source`, `--no-network` and, when asked, `--operator-principal`. |
| D-3 | A4 | Implement `status --json` to `share/schema/status-v1.json` (interpretations in section 2; please confirm or tell D). Status must stay read-only (H-16 runs it), print nothing but the document on stdout, and never print a principal other than group principals (H-17). A quick conformance check: run the stub's test pattern (`tests/unit/test_D_schema.py::test_stub_status_output_validates`) against the real status, or `mu2edaq-dotfiles-report --local --out DIR` and look at the run warnings ("status lacks key(s) ..."). |
| D-4 | A4, E | INTERFACES 9.2: empty `SIGNER_FPR`/`DEPLOY_RUN` are JSON `null`. `tests/helpers/layout.py:write_installed` writes `""`; `installed-v1.json` rejects that. Please write null (D's test maps `""` to null until then). |
| D-5 | captain, B, C | Settings: the report adds `report_checks` / `report_fail_on` (YAML `report.checks`, `report.fail_on`). If those keys are put into `config/fleet.yaml`, deploy's `load_settings` warns "unknown key report.*". Either add the two options to `FLEET_DEFAULTS` (B), or let deploy ignore the `report` subtree (C). D did not edit `config/fleet.yaml`. |
| D-6 | C | Reuse: (a) deploy's pre-state step (C.1 4a) can send `share/report/collect.sh` with `script=` and read it with `report.collect.parse_body`, so both tools see the same status; (b) `ingest`/journal could write `report-raw/1` records (`report.model.target_to_raw`) so `mu2edaq-dotfiles-report --from-dir runs/<id>` aggregates a deploy run; (c) deploy's `domains.py` and the report's domain keys should agree (section 3); the report's implementation is `report.aggregate.compute_domains`. |
| D-7 | E | The fake fleet's login mode cannot reach account scripts: the payload runs them under `env -i ... PATH=/usr/bin:/bin`, which drops `FAKE_FLEET_*` and the fakes, so `getent`, `id` and `hostname` there are the real ones (on macOS `getent` is missing). D's existence probe is therefore covered by unit tests with a fake session function, and the end-to-end login tests use one account per host. A harness hook that survives `env -i` (for example a fake `env` in front of `/usr/bin` on fleet hosts) would let the probe run end to end. |
| D-8 | F | Man page `man/man1/mu2edaq-dotfiles-report.1`: the options of `--help`, the modes, the exit codes, the settings (`MU2EDAQ_DOTFILES_REPORT_CHECKS`, `MU2EDAQ_DOTFILES_REPORT_FAIL_ON`, deploy's table), `SOURCE_DATE_EPOCH`, the outputs and their schemas. API man page for `mu2edaq_bootstrap.report` (module docstrings) and the three schemas. `docs/OPERATIONS.md`: the baseline workflow (S-09: `mu2edaq-dotfiles-report --out reports/baseline`, then `--from-dir`/`--compare` for each wave). |
| D-9 | T | Mark H-15, H-16 and H-17 implemented on `feat/report` (counts in section 5); stream D done. |
| D-10 | captain | INTERFACES 14/9: consider recording the report's raw formats (`mu2edaq-dotfiles/report-raw/1`, `mu2edaq-dotfiles/report-run/1`, `report.model`) and the account script protocol (`@@facts`, `@@exists`, `@@status rc=N`, `@@end`, `share/report/collect.sh`). |

## 5. Test status (2026-12-08, at 50d1edb)

D tests: `python3 -m pytest tests/unit/test_D_*.py tests/fleet/test_D_*.py` (about 40 s on macOS, 12 s in the
containers). Whole suite: `python3 -m pytest -q`.

| Platform | D tests | Whole suite |
|---|---|---|
| macOS (bash 3.2.57, dash, tcsh 6.21, Python 3.12.1, pytest 9.0.2, shellcheck 0.11) | 180 passed | 1274 passed, 12 skipped (all pre-existing: bash 5 timing, checkbashisms, coreutils timeout, root runuser, 7 container-only, bash >= 4) |
| `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma9` (AlmaLinux 9.9, Python 3.9.25, bash 5.1.8, tcsh 6.22, dash, user dfbuild, no network) | 180 passed | 1298 passed, 4 skipped (pre-existing: shasum, checkbashisms, root runuser, sibling checkouts) |
| `MU2EDAQ_TEST_NO_BUILD=1 tests/container/run.sh alma10` (AlmaLinux 10.3, Python 3.12.16, bash 5.2.26, tcsh 6.24, dash, user dfbuild, no network) | 180 passed | 1298 passed, 4 skipped (the same) |

Before this branch the whole suite was 1094 passed, 12 skipped on macOS. `shellcheck -s sh` (default severity) is
clean for `share/report/collect.sh` and the stub; `tests/helpers/shellfiles.py --shellcheck share/report
tests/fixtures/D/stub-tree` agrees. No csh file was written.

Golden files: `MU2EDAQ_UPDATE_GOLDEN=1 python3 -m pytest tests/unit/test_D_rules.py tests/unit/test_D_report.py`
rewrites `tests/fixtures/D/golden/*`; `python3 tests/fixtures/D/make_fixtures.py` regenerates the offline runs
(`tests/fixtures/D/offline/`; `runs/` is git-ignored), and a test checks the committed ones are current.

## 6. Open issues

1. **No real status yet.** Every end-to-end test stages the contract-following stub
   (`tests/fixtures/D/stub-tree`). The first run against A4's status is the real conformance test (D-3).
2. **Login-mode existence probe** is not exercised end to end on the fake fleet (D-7); live S-09 will.
3. **Opt-ins not exercised against real services:** `keytab-kinit` (MIT/Heimdal `kinit` with a `MEMORY:` cache; the
   fake kinit accepts it) and `ssh-probe` (needs `--ssh-probe-dest`; nothing is probed without one, with a run
   warning). Message formats of failing probes are mapped by substring on the host side.
4. **Host-level Vault probe** needs `generated/config.sh` with `MU2EDAQ_DOTFILES_VAULT_ADDR` in the staged tree;
   a tree without it gets no Vault probe (by design, section 3).
5. **The operator principal travels as a payload argument** (`ps` on the host shows it while status runs). If that
   matters, it could travel in the staged tree instead (same exposure under `/tmp/mu2edaq-*`, mode 0755).
6. **`--local`** on a host that is not in the inventory gets its class from `config/host-classes.yaml` and no
   groups (matrix row `(no group)`).
