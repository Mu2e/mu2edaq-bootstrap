# Test harness (`tests/helpers/`, `tests/conftest.py`, `pytest.ini`)

Owner: stream E. Binding contract: `docs/INTERFACES.md` section 15. Every helper is proven by
`tests/unit/test_E_*.py`. Python 3.9, standard library plus PyYAML; pytest 6.2 (EL9) or later.

```sh
venv/bin/pytest                       # hermetic suite; on macOS bash 3.2 subset (needs_bash5 skipped)
venv/bin/pytest -m "not slow"         # what the macOS CI smoke job runs
MU2EDAQ_TEST_BASH=/opt/homebrew/bin/bash venv/bin/pytest   # use a bash >= 4 on macOS
tests/container/run.sh alma9 -q       # full suite in AlmaLinux 9 (bash 5.1, tcsh, dash); alma10 likewise
MU2EDAQ_LIVE=1 venv/bin/pytest tests/live    # live tests only on explicit request
```

## Fixtures (`tests/conftest.py`)

| Fixture | Value |
|---|---|
| `repo_root` | repository root (session) |
| `tmp_home` | empty `tmp_path/home/mu2etest` |
| `installed_home` | `make_installed_home(tmp_path, repo_root)`; same path as `tmp_home` |
| `shim_env` | `{"PATH": "<tests/fakes/bin>:/usr/bin:/bin:/usr/sbin:/sbin", "SHIM_LOG": <empty file>, "SHIM_PYTHON": <this python>}`; pass as `env=` |
| `shim_calls` | `shim_calls(cmd=None, events=("call",))` -> records of the shim_env log |
| `fake_fleet` | `fake_fleet(topology=None)` -> shim_env + `FAKE_FLEET`, `FAKE_FLEET_ROOT` (None: `tests/fakes/fleet-example.yaml`) |
| `bash_kind` | `ShellKind("bash")` with `.path` / `.version`; skips a `needs_bash5` test on bash < 4 |
| `in_container` | True inside `tests/container/run.sh` (session) |
| `container_only` | skips the test outside the container |

Markers (strict): `shell csh pty slow container live needs_bash5`. `live` tests (and anything under
`tests/live/`) are skipped unless `MU2EDAQ_LIVE=1`; `container` tests unless `MU2EDAQ_TEST_CONTAINER`
is set (the test image sets it); `needs_bash5` tests when the harness bash is older than 4.
conftest puts `tests/` and `src/` on `sys.path`: import `from helpers.layout import ...` and
`import mu2edaq_bootstrap` without installing.

## `helpers.layout`

**`make_installed_home(tmp_path, repo_root, account="mu2etest", release_id="test") -> Path`**
builds `tmp_path/home/<account>` as an installed account, without the installer (A4):
`releases/<id>/` from `runtime/` (whatever exists), `init/*.in` rendered (`@RT@` = release dir,
`@HOME@` = home) to `init/*`, the `home/` stubs rendered and written as dotfiles
(`.ssh` 0700, `.ssh/config` 0600) and kept in the release's `home/`, `ssh/config` from the
`ssh/config.d` fragments of ssh class `mc2`, `trust/`, `INSTALLED.{sh,csh,json}`, `MANIFEST`
(INTERFACES 9.1) and the relative `current` symlink. A second call with another `release_id`
installs a second release and swaps `current`; existing home content is kept. Paths outside the
section 0 charset raise ValueError. To test a broken install, break the result afterwards
(delete a fragment, edit a stub, point `current` elsewhere) and use `write_manifest` /
`check_manifest` as needed.

**`run_shell(kind, home, cmd=None, interactive=False, login=False, env=None, stdin=b"", timeout=10)`**
`-> Result(rc, out, err, secs)`. Kinds: `bash`, `sh` (`/bin/sh`), `posix` (`bash --posix`), `dash`,
`tcsh`. The child gets exactly HOME, USER/LOGNAME (= basename of home), PATH (`BASE_PATH`),
TERM=dumb, then `env` (a None value removes a variable); on macOS also
`BASH_SILENCE_DEPRECATION_WARNING=1`. cwd = home, its own session (no controlling terminal),
`stdin` then EOF. bash is `$MU2EDAQ_TEST_BASH`, else the first bash >= 4 on PATH, else `/bin/bash`.
tcsh login shells are started the way login(1) and sshd do it, with argv[0] `-tcsh`
(`tcsh -l` cannot be combined with other flags); interactive tcsh reads `cmd` as its first input
line (tcsh never sets `$prompt` with `-c`). Interactive runs drop the job-control warnings
shells print without a terminal (`strip_jobctl_noise`), nothing else. On timeout the process group
is killed and `ShellTimeout` (an AssertionError with `.result`) is raised; it tells apart "still
running" and "exited, but a child holds stdout/stderr open" (which would hang `ssh host cmd`).
A missing shell skips the test, unless the kind is listed in `$MU2EDAQ_TEST_REQUIRE_SHELLS`
(the container sets it), where it raises `ShellUnavailable`.

**`run_pty(kind, home, script, env=None, timeout=20, *, login=False) -> Transcript`** drives an
interactive shell on a real pseudo-terminal (its controlling tty, 24x200, TERM=xterm unless `env`
says otherwise). `script` items are `(expect_regex, send)` or `(expect_regex, send, step_timeout)`;
`expect` None means "do not wait", `send` None means "send nothing"; sends are verbatim
(`"\n"`, `"\x03"` Ctrl-C, `"\x04"` Ctrl-D). Matching runs on the cleaned text (ANSI stripped,
CR LF -> LF) after the previous match. After the script the shell must exit. The Transcript is
the cleaned text with `.raw`, `.rc`, `.secs`; `PtyTimeout` (AssertionError, `.transcript`) on a
step timeout or an early exit. `login=True` is an additive extension of section 15. Send a
marker command and expect its *output* before sending control characters (`READY-$((1))`
style: the echoed input never matches), and let a foreground job print a marker before you
interrupt it.

Also: `find_bash()`, `shell_path(kind)`, `shell_env()`, `shell_argv()`, `strip_ansi()`,
`write_manifest(home, release_dir)`, `read_manifest(path)`, `check_manifest(home)` (reference
integrity check: `missing` / `modified` / `unexpected`, usable as an oracle), `current_release(home)`,
`select_ssh_fragments(repo_root, ssh_class)`, `render_bytes()`, `sha256_file()`.

## `helpers.shims` and `helpers.fleet`

`FAKES_BIN`, `SHIM_NAMES`, `shim_environment(log)`, `read_shim_log(path, cmd, events)`,
`clear_shim_log(path)`. `EXAMPLE_FLEET`, `write_fleet(path, topology)`, `fleet_env(file)`,
`load_fleet(file)`, `sandbox_home(file, host, account)`, `on_host_env(file, host, account)`,
`fakefleet()` (the backend module). Behaviour and the topology schema: `tests/fakes/README.md`.

## Shell lint helper

`python3 tests/helpers/shellfiles.py [--dialect sh|bash|csh] [--shellcheck] PATH...` lists shell
files with the dialect INTERFACES section 0 assigns them (`*.sh`, the sh stubs and `#!/bin/sh`
scripts are POSIX sh, `*.bash` and `mu2edaq-tail` bash, `*.csh` and the csh stubs tcsh) and, with
`--shellcheck`, runs `shellcheck -x -s <dialect>` on the sh and bash ones (csh is skipped; A2
checks it with `tcsh -n`). CI runs it over `runtime/ home/ share/remote/ tests/fakes/ tests/container/`.

## Containers

`tests/container/run.sh {alma9|alma10} [pytest args]` builds `Dockerfile.<target>` (layer cache),
mounts the repository read-only at `/src`, copies it to `/work` (without `venv/`, `.git` and
caches; `/work` becomes a throwaway git repository with one snapshot commit), and runs
`python3 -m pytest` there as the unprivileged user `dfbuild` (uid 1000, created by
`Dockerfile.alma9`/`Dockerfile.alma10`; not `mu2etest`, which the fixtures use as the account
name of their temporary homes) with a real home, with `--network none`. It exits with pytest's status. Environment: `MU2EDAQ_DOCKER` (docker binary),
`MU2EDAQ_TEST_NO_BUILD=1` (reuse the image), `MU2EDAQ_TEST_NETWORK` (default `none`),
`MU2EDAQ_TEST_PLATFORM` (e.g. `linux/amd64`), `MU2EDAQ_TEST_IMAGE` (image name),
`MU2EDAQ_TEST_CA_FILE` (PEM of extra root CAs for a TLS-inspecting proxy, trusted only while
the image installs packages). Behind the Fermilab Zscaler proxy, for example:

```sh
security find-certificate -a -c Zscaler -p /Library/Keychains/System.keychain > ~/extra-ca.pem
MU2EDAQ_TEST_CA_FILE=~/extra-ca.pem tests/container/run.sh alma9 -q
```

Inside the image, `MU2EDAQ_TEST_CONTAINER` is `alma9`/`alma10` (enables `container` tests) and
`MU2EDAQ_TEST_REQUIRE_SHELLS` lists the installed shells (a missing one fails, never skips).
