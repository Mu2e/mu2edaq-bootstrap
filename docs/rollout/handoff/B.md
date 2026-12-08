# Stream B (fleet core): hand-off

Branch `feat/fleet-core`. Owned paths only: `src/mu2edaq_bootstrap/{__init__,settings,inventory,accounts,selectors,versions,sshcmd,classify,payload,executor,access}.py`,
`bin/mu2edaq-dotfiles-{deploy,report}`, `tests/unit/test_B_*.py`, `tests/fixtures/B/*`, this file.

## Delivered

The 14.2 API is implemented with the contract's names and signatures. Every extension is additive (a keyword or
field with a default) and is listed under "Captain" below.

| Test ID | File | What it proves |
|---|---|---|
| H-01 | `test_B_settings.py` | each of CLI > env > `.env` > YAML > default wins exactly where it should; `sources`/`origins` recorded; parsing, errors name their origin; repo `config/fleet.yaml` fully understood |
| H-02 | `test_B_inventory.py` | 75 entries -> 69 hosts, union of groups, conflicts warned; overrides add g2gateway01/02 (71 hosts) |
| H-03 | `test_B_inventory.py` + `fixtures/B/host_table_golden.tsv` | hand-written golden table: class, jump, jump user, groups of all 71 hosts |
| H-04 | `test_B_versions.py` | strict annotated `vX.Y.Z` only (prereleases, t-tags, lightweight, `V`, Unicode digits, trailing newline rejected); numeric sort; fake `git` on PATH; isolation env; timeout kills the process group |
| H-05 | `test_B_sshcmd.py` | ssh_config content and modes; argv shapes; option injection refused; `ssh -G` evaluation; live loopback: `-F` reaches the jump hop |
| H-06 | `test_B_classify.py` + `fixtures/B/classify_corpus.yaml` | 57-case corpus of OpenSSH 8.7/9.9/10.x messages (every `REACH` value; 13 jump-failure, 8 auth-denied cases); only `auth_denied` permits root fallback |
| H-07 | `test_B_payload.py` | payload under `/bin/sh`, dash, `bash --posix`, reached through bash (`BASH_ENV`) and tcsh (`.cshrc`) with noisy rc files, login and root mode (fake runuser); exact bodies; stray output and foreign nonces discarded; cleanup on TERM/HUP/INT; all-or-nothing under head truncation; generated code shellcheck-clean; real `runuser` as root (marker `container`) |
| H-09 | `test_B_executor.py` | caps never exceeded over 300-task fleets (instrumented fakes); barriers prove each cap is reachable and never passed; timeout and Ctrl-C kill whole process groups |
| H-20 | `test_B_imports.py` | Python 3.9 grammar (`ast feature_version=(3, 9)`), static and runtime imports are stdlib + PyYAML only |

The suite also covers accounts, selectors and the launchers (`test_B_accounts.py`, `test_B_selectors.py`,
`test_B_access.py`, `test_B_launchers.py`).

Results (2026-12-08):
- macOS (Python 3.12, bash 3.2, dash, tcsh 6.21, OpenSSH 10.5): 422 passed, 2 skipped. The skips are coreutils
  `timeout` (absent) and the root-only test.
- `almalinux9-dev` (AlmaLinux 9.8, Python 3.9.25, bash 5.1, OpenSSH 9.9, `--network none`), as root: 405 passed,
  3 skipped (no shellcheck in the image).
- The same image as the unprivileged user: 404 passed, 4 skipped.

## Requests

### Captain: `docs/INTERFACES.md` section 14

1. **14.3 framing.** Each frame now carries a stderr section:
   `__MU2EDAQ_BEGIN__ n a`, stdout, `__MU2EDAQ_STDERR__ n a`, stderr, `__MU2EDAQ_END__ n a rc=N`.
   - A newline precedes BEGIN, and one framing newline follows each captured stream. `parse_output` removes the
     framing newlines, so `body` and `stderr` are byte-exact.
   - JSON on stdout therefore never mixes with logs on stderr.
   - Frames without a STDERR section still parse, with `stderr=""`.
2. **14.3 reserved per-account exit codes:**

   | Code | Meaning |
   |---|---|
   | 100 | account absent (no `getent passwd` entry) |
   | 101 | login mode: logged in as another account |
   | 103 | `runuser` missing |
   | 104 | root mode without uid 0 |
   | 105 | payload setup failed |

   Payload exit status: 0 when all frames were printed, 3 when setup failed (frames are still printed), 4 when the
   program could not be decoded (no frames). It is never 255. An account with no frame did not run.
3. **14.3 transport.** The program is sent base64-encoded inside one here-document
   (`_mdq_code=$(... base64 -d <<'__MU2EDAQ_CODE_<nonce>__' ...) || exit 4; eval "$_mdq_code"`), so it runs completely
   or not at all.
   - Why: legacy rc files can consume stdin (for example an `ssh` without `-n` in `.bashrc`). Measured with dash on the
     unwrapped program, 13 of 373 head truncations ran account-script fragments outside the wrapper (as root in root
     mode) and 2 hung.
   - With the wrapper, 0 of 274 truncations per shell did (dash, `bash --posix`, sh).
   - `payload.decode_payload()` returns the readable program, for example for `--print-commands`.
4. **14.3 root mode environment.** The `env -i` list is a superset of the contract: it adds `LC_ALL=C` and
   `MU2EDAQ_PAYLOAD_{DIR,TREE,KIND,MODE,ACCOUNT}`. Login mode uses the same `env -i` list, so both modes give the
   account script the same environment.
5. **14.2 additive API.** These extensions should be recorded:
   - `load_inventory(..., *, jump_users=None)`.
   - `Host.port=None`; `Inventory.overrides`, `.warnings` and `.hints`, plus `Inventory.get()` and `.jumps`.
   - `build_payload(..., script=None, share_dir=None, account_timeout=None)`; `AccountResult(account, rc, body,
     stderr, complete)`; `decode_payload`, `new_nonce`, `remote_script`.
   - `run_tasks(..., *, on_start=None, on_done=None, cancel=None)`.
   - `Task(key, argv, stdin, host, jump, domain, timeout, fn, meta)`; `TaskResult(task, rc, stdout, stderr,
     timed_out, cancelled, started, elapsed, error)` with `.reach`; `Interrupted(KeyboardInterrupt).results`;
     `Limits.from_settings`.
   - `classify.JumpLedger` (port of `annotate_reach`) and `may_fall_back_to_root`.
   - `settings.Option`, `FLEET_DEFAULTS`, `standard_paths` and `describe` (for `--show-config`).
   - `selectors.add_arguments` and `Target.key`; `versions.parse_ls_remote` and `latest`.
   - `access.may_fall_back`, `login_user` and `jump_login`.
6. **14.3 / 13 ssh_config.** The per-run config adds `ControlMaster no`, `RequestTTY no` and `LogLevel INFO` to the
   listed options.
   - `LogLevel INFO` is required: OpenSSH reports a dead jump hop only as `Connection closed by UNKNOWN port 65535`,
     which it logs through `logdie()` at INFO. `LogLevel ERROR` erases the jump/target distinction (verified on
     10.5 and 9.9).
   - `ControlPath` is written as an absolute path. The directory may be at most 45 characters on macOS and 49 on
     Linux (`sun_path`); a longer one is refused.
7. `Limits` refuses `per_jump > 8` (DESIGN C.1), so the cap holds for both tools.

### Stream C (deploy): how to consume B

- **Settings.**
  - Build with `yaml_paths, dotenv_paths = settings.standard_paths(repo, Path.home(), config=ns.config,
    env_file=ns.env_file)`, then `load_settings(ns, FLEET_DEFAULTS, os.environ, dotenv_paths, yaml_paths)`.
  - Every settings-managed argparse option needs `default=None` (otherwise "not given" cannot be detected).
  - The argparse dests are the `FLEET_DEFAULTS` names: `--parallel` -> `parallel`, `--per-jump` -> `per_jump`,
    `--connect-timeout` -> `connect_timeout`, `--command-timeout` -> `command_timeout`, `--jump-user` -> `jump_user`.
  - `--show-config` is `print(settings.describe(s))`.
  - Do not add option names that collide with login knobs (`trace`, `disable`, `skip`, `banner`, `krb*`, `vault*`,
    `update*`, ...): they share the `MU2EDAQ_DOTFILES_` prefix and operators run the tools from managed accounts.
- **Inventory.**
  - `find_inventory(ns.inventory, os.environ, repo)`, then `load_inventory(path, [repo/"config/inventory-overrides.yaml",
    *ns.inventory_override], repo/"config/host-classes.yaml", jump_users=s.jump_users)`.
  - Without `jump_users`, every `Host.jump_user` is `None`.
  - Print `inv.warnings`.
- **Selection.**
  - Call `selectors.add_arguments(parser)`, then `select(inv, accounts, ns)`.
  - Accounts must be explicit (`--accounts`, `--all-accounts` or `--targets`); otherwise `SelectionError`, which maps
    to exit 64.
  - An empty list is a valid result; C decides what to do with it.
- **Access.**
  - `access_order(host, s)` returns `("login", "root")` etc., or `()` meaning "no access path" (block the target).
  - Try the next mode only if `access.may_fall_back(reach)`.
  - `login_user(mode, acct)`; `jump_login(host, s)` applies `--jump-user`.
- **ssh.**
  - `write_ssh_config(run_dir, inv, s)` once per run. The run-directory path must not contain spaces or shell
    metacharacters, because OpenSSH pastes `-F <path>` unquoted into the jump's ProxyCommand.
  - Then `ssh_argv(cfg, host, login_user(mode, acct), jump_login(host, s))`.
- **Payload scripts** (`share/remote/<kind>.sh`, owned by C). Each script:
  - is POSIX sh, run once per account with `cwd=/` and stdin `/dev/null`;
  - gets `PATH=/usr/bin:/bin`, `LC_ALL=C`, and `HOME/USER/LOGNAME/SHELL` from `getent`;
  - gets `$MU2EDAQ_PAYLOAD_TREE` (the unpacked `tree_tar`, or empty), `$MU2EDAQ_PAYLOAD_DIR`, `_KIND`, `_MODE`,
    `_ACCOUNT`, and the arguments `"$@"` (`build_payload(args=...)`);
  - must print JSON on stdout and logs on stderr, and must not use exit codes 100-105;
  - should call staged tools as `/bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" ...` rather than
    executing them directly, because the tree lives under `/tmp`, which some hosts mount `noexec`.
  - `account_timeout=` adds a remote `timeout -k 10` (exit 124), so a hung remote install cannot hold
    `install.lock` after the operator's ssh died.
- **Execution.**
  - Build one `Task(key, argv, stdin=payload, host=fqdn, jump=host.jump, domain=<domain id or None>,
    timeout=<per kind>)` per session.
  - Call `run_tasks(tasks, Limits.from_settings(s), s.verify_timeout, on_done=journal_append)`.
  - Catch `Interrupted` (it carries `.results`) to journal and exit 4.
  - Use `result.reach`, then `parse_output(result.stdout, nonce)`.
  - Jump attribution: `ledger.observe(host.jump, jump_user, reach)` for each result, and `ledger.attribute(...)`
    before reporting `jump_down`.
- **Per-jump cap.** Only sessions *through* a jump count against `per_jump`. To count direct sessions to a gateway as
  well, set `Task.jump` to that gateway's FQDN for them.
- **Versions.** `versions.remote_releases(s.repo_url)` and `versions.latest(...)`; compare `release.commit` with the
  local tag's commit (`E_TAG_MISMATCH`).

### Stream D (report)

Use the API exactly as C does. For the report, default to `--all-accounts` when no account option is given (the
selector itself refuses an implicit "all").
- Matrix symbols: `jump_down` -> `~`, `auth_denied` -> `N`.
- Frames with reserved codes: 100 -> `-` (absent, `I_ACCOUNT_ABSENT`), 103/104 -> `E_UNREACHABLE` on the root path,
  105 -> payload error.

### Stream E (test harness)

- B tests use only the markers `shell` and `container` from section 15. Please register them in `pytest.ini`.
  They are applied as `pytestmark = shell` (payload) and `container` (real `runuser` test).
- `container` tests must run as **root** in `tests/container/run.sh` (the real-`runuser` test skips otherwise).
- Please add `dash` (EPEL) to the alma9/alma10 images, so H-07's dash cases run in CI.
- B tests insert `<repo>/src` into `sys.path` themselves, so no `pythonpath` setting is needed.
- Runtime: about 55 s on macOS. The payload truncation sweep takes about 10 s and the executor about 10 s.

### Stream F (docs and man pages)

- Man pages for `bin/mu2edaq-dotfiles-deploy` and `bin/mu2edaq-dotfiles-report` (`man/**`). Launcher behaviour:
  `<repo>/venv/bin/python` if present, else `python3`; `PYTHONPATH=<repo>/src` prepended; symlinks resolved; exit 3
  without Python >= 3.9 + PyYAML.
- API man pages for the core modules: the settings precedence and `MU2EDAQ_DOTFILES_*` names (`FLEET_DEFAULTS`), and
  the selector term grammar (documented in `selectors.py`).
- The rest of the core API lives in the module docstrings.

### Stream T (tracker)

Mark H-01..H-07, H-09 and H-20 as implemented on `feat/fleet-core`, with the counts above.

## Open issues

1. **Unverified message formats.** Message formats from a live sshd were not captured: running a loopback sshd here
   was not permitted. These cases follow the OpenSSH source formats (`channels.c`, `mux.c`, `sshconnect2.c`):
   - jump auth denied;
   - target auth denied through a jump;
   - `channel 0: open failed`;
   - `Stdio forwarding request failed`;
   - OpenSSH 8.7's `kex_exchange_identification` lines.

   Confirm them during S-03/S-07. Messages from OpenSSH 9.9 and 10.5 against loopback were captured.
2. **ControlMaster warm-up.** With `ControlMaster auto`, the first wave of sessions through a gateway can open up to
   `per_jump` separate connections before the master exists. That stays within `MaxStartups` at `per_jump <= 8`.
3. **Modules not yet written.** `bin/` launchers fail with `No module named mu2edaq_bootstrap.deploy` /
   `.report.cli` until streams C and D land those modules.
4. **Remote test hooks.** `MU2EDAQ_PAYLOAD_PATH` and `MU2EDAQ_PAYLOAD_TMPDIR` are read from the remote session's
   environment. Only root's own rc files (root mode) or the account's own rc files (login mode) could set them, so no
   privilege boundary is crossed.
