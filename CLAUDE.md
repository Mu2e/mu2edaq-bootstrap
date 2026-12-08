# CLAUDE.md — mu2edaq-bootstrap

## 1. Project overview
Managed, signed, hash-manifested login environment (bash, sh, csh/tcsh at parity) for the Mu2e DAQ
group accounts on the DAQ cluster, plus Python operator tools that deploy it to one account or the whole
fleet (`mu2edaq-dotfiles-deploy`) and report its state (`mu2edaq-dotfiles-report`). Production
infrastructure: a broken rc file locks shifters out, so correctness beats features.

**Read first:** `docs/INTERFACES.md` (binding contract — wins over everything else),
`docs/DESIGN.md` (rationale and detailed design), `docs/REQUIREMENTS.md` (the user's requirements).

## 2. Setup and running
```
./bootstrap.sh                      # operator side: creates ./venv with PyYAML + pytest (stream F; until then:)
python3 -m venv venv && venv/bin/pip install -e '.[dev]'
venv/bin/pytest                     # hermetic tests (macOS bash 3.2 subset)
tests/container/run.sh alma9        # full shell tests in AlmaLinux 9 (and alma10)
```
Per account on a DAQ host: `~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version vX.Y.Z`.

## 3. Architecture
- `home/` frozen stubs (stub API 1) → `~/.mu2edaq/current/init/*` drivers → numbered fragments in
  `runtime/sh.d` and `runtime/csh.d` (ENV phase 00-19 in every shell, builtins only; INTERACTIVE 20-89).
- `runtime/libexec/*` helpers (POSIX sh) do everything that forks or can block, bounded by timeouts;
  they print `eval`-able code for `--sh`/`--csh`.
- `runtime/bin/mu2edaq-dotfiles` installs immutable releases under `~/.mu2edaq/releases/`, swaps the
  `current` symlink atomically, writes the sha256 MANIFEST, verifies GPG-signed `vX.Y.Z` tags.
- `config/*.yaml` is rendered at release time into `runtime/generated/` (`tools/render-config.py`).
- `src/mu2edaq_bootstrap/` operator tools (Python 3.9, stdlib + PyYAML), ssh fan-out with POSIX payloads.

## 4. Configuration schema
Knobs `MU2EDAQ_DOTFILES_<KNOB>`: environment > `~/.mu2edaq/dotfiles.env` > `config/defaults.yaml`
(rendered) > built-in. Full table: `docs/INTERFACES.md` §5. Fleet tools: CLI > env > `.env` > YAML
(`config/fleet.yaml`) > defaults.

## 5. Testing
pytest drives real shells (bash, sh, dash, tcsh) in temporary HOMEs with recording shims for kinit/klist/
kdestroy/curl/gpg/bao/ssh (`tests/fakes/bin`). Non-interactive shells must print nothing and touch nothing.
Run the container suite before any release. Live tests (`tests/live`) only with `MU2EDAQ_LIVE=1`.

## Rules for contributors (humans and agents)
- Stay inside the paths your stream owns (`docs/INTERFACES.md` §1); request others via `docs/rollout/handoff/`.
- Never commit secrets, person principals, `.k5login` contents or keytabs (public repo).
- Never `git add -A`; add explicit paths.
- Non-interactive paths: builtins only, zero output, no stdin consumption.
