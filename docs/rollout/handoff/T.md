# Stream T hand-off requests

Stream T owns `docs/rollout/{tracker.yaml,ROLLOUT-TRACKER.html,compat-matrix.md}`, `tools/render-tracker.py`,
`tools/gen-legacy-fingerprints.py`, `share/legacy-fingerprints.json` and `tests/unit/test_T_*.py`.
Everything below needs a change outside those paths, or a decision from the merge captain.

## T-1 (to A0): render the fingerprints into `runtime/generated/` for the POSIX installer

Install is pure POSIX sh (D24, INTERFACES §0), so A4 should not parse JSON at install time.
Please have `tools/render-config.py` render `share/legacy-fingerprints.json` to
`runtime/generated/legacy-fingerprints.tsv`, one line per entry, sorted with `LC_ALL=C`:

```
<sha256>\t<installed_as>\t<source>\t<path>\t<commit>\t<date>
```

The installed_as column comes second so that `awk -F'\t' -v h="$sum" -v f=.bashrc '$1==h && $2==f'` is enough.
The JSON is a flat object keyed by lower-case sha256 hex. Each value has exactly the string keys
`source path commit date installed_as`. The schema check is `gen-legacy-fingerprints.py --validate`
(function `validate()`).

## T-2 (to A4, D): consumer contract for `share/legacy-fingerprints.json`

- Purpose: during adoption (install step 7, INTERFACES §12.3) and in the report's `legacy` field, classify each
  replaced `~/.bashrc`, `.bash_profile`, `.bash_logout`, `.aliases` and `.profile` as
  **pristine legacy** (its sha256 is in the table and `installed_as` matches the file name) or **hand-edited**
  (not in the table). Hand-edited files are listed for manual review. Both kinds are backed up.
- Sources: 29 entries.
  - mu2edaq-shifter-tools `login/{bashrc,bash_profile,bash_logout,aliases,profile}`: 19 versions, 2026-06-30 to 2026-10-28.
  - Bootstrap `dotFiles/{.bashrc,.bash_profile}`: 10 versions, 2022-04-06 to 2024-04-29.
- `login/profile` is included even though the task named only four files. It existed only in the first shifter-tools
  commit (b5c84d4), and install-login.sh installed it as `~/.profile`. Drop it from `SOURCES` if you do not want it.
- Expected on the live accounts: per DESIGN A.2, `~mu2eshift/.profile` (LITELLM_API_KEY, `. "$HOME/.local/bin/env"`)
  is not in the table, so it is hand-edited. The live `.bashrc` with the `less -RS` ejc pager may match
  the 2026-10-28 template (1b0cf3c, which carried the live edits back into `login/`).

## T-3 (to E): CI and pytest collection

- Add these to CI (both are fast and need no network):
  - `python3 tools/render-tracker.py --check`: exit 1 if the HTML or markdown is stale; exit 2 if `tracker.yaml` is invalid.
  - `python3 tools/gen-legacy-fingerprints.py --validate`: a schema check that needs no source repos.
- The `--check` mode of the fingerprint generator needs the sibling repos, so keep it out of CI. The test
  `test_committed_json_matches_live_history` skips itself when the siblings are absent.
- T's tests are in `tests/unit/test_T_*.py`. They need only pytest, PyYAML and git, and they use no markers.
  Make sure `pytest.ini` collects `tests/unit`.

## T-4 (to F): man pages and docs

- Please write `man/man1/render-tracker.1` and `man/man1/gen-legacy-fingerprints.1`. The content is in the module docstrings and in `--help`.
  - **render-tracker.py**: `[--tracker F] [--html F] [--md F] [--check | --validate | --stdout html|md] [--version]`.
    Environment: `MU2EDAQ_TRACKER_YAML`, `MU2EDAQ_TRACKER_HTML`, `MU2EDAQ_TRACKER_MD`. Exit codes: 0 ok, 1 stale, 2 usage or invalid tracker.
  - **gen-legacy-fingerprints.py**: `[--shifter-tools-repo DIR] [--bootstrap-repo DIR] [-o FILE] [--check | --stdout | --validate [FILE]] [--version]`.
    Environment: `MU2EDAQ_SHIFTER_TOOLS_REPO`, `MU2EDAQ_BOOTSTRAP_REPO`, `MU2EDAQ_FINGERPRINTS`. Exit codes: 0 ok, 1 stale, 2 repo or schema error.
    It is read-only on the source repos: it runs only `git log`, `git ls-tree` and `git cat-file`, with `GIT_OPTIONAL_LOCKS=0`.
- In `docs/OPERATIONS.md`, add the tracker workflow: edit `tracker.yaml`, run `tools/render-tracker.py`, and commit all three files together.

## T-5 (to captain): decisions and confirmations

1. **Stream scopes.** The tracker takes the scopes of G2, I, J and M from DESIGN C.3. The plan's P2 table does not define them.
   - G2: shifter-tools v2.0.0 removals after G3.
   - I: the trigger-cluster switch.
   - J: the batch-queues switch.
   - M: superproject integration.

   Please confirm these or correct them. The rows carry a `note` until then.
2. **Who updates statuses.** Only T owns `tracker.yaml`. Proposal: at each merge, the captain updates the stream,
   phase, gate and test statuses and adds the ledger shas in the same change, then re-renders. Otherwise, delegate each update to T.
3. **Ownership overlap.** INTERFACES §1 gives T all of `docs/rollout/*`. Every stream also writes `docs/rollout/handoff/<stream>.md`.
   Please narrow T's row to the files listed at the top of this document.
4. **Compatibility-matrix rows.** Each host class's `kinds` comes from `config/accounts.yaml` `expected_on` plus the test plan.
   The `mc1-console` row ([shifter, console]) and the `teststand` row ([expert, hwtest]) are provisional until the G1 baseline lists the accounts actually present.
   The only cell override is `mgr/*/tcsh -l = n/a`, since tcsh is absent on mgr-01. Every other cell stays `pending` until a run records a result.
5. **Tracker artifact.** P1 step 4 says "Publish the tracker artifact (private)". T did not publish it, because this stream may only write files.
   The page is `docs/rollout/ROLLOUT-TRACKER.html`. It is self-contained, so it can be published as is.
