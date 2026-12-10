# Recording shims and the fake fleet (`tests/fakes/`)

Owner: stream E. Binding contract: `docs/INTERFACES.md` section 15. Self-tests:
`tests/unit/test_E_shims.py` and `tests/unit/test_E_fleet.py` (they double as examples).

The shims stand in for the commands that must never reach the real world in hermetic tests:
`kinit klist kdestroy curl gpg bao ssh getent findmnt runuser hostname id`, plus `stat`
(an extension, see below), and one hook that records nothing: `env` (fake fleet hosts only, see
"env (login mode)"). They are POSIX sh scripts in `bin/`, sharing `lib/shim.sh` and
`lib/krb5.sh`; the fleet emulation behind `ssh`, `runuser`, `getent`, `findmnt`, `stat` and
`id` is Python (`lib/fakefleet.py`, Python 3.9, standard library plus PyYAML). Nothing here runs
on a DAQ host; the "Python only in `src/` and `tools/`" rule of INTERFACES section 0 is about
product code.

Put them first on PATH with the `shim_env` fixture (or `helpers.shims.shim_environment()`):

```python
def test_session_kinit(installed_home, shim_env, shim_calls):
    r = run_shell("bash", installed_home, "true", env=shim_env)
    assert r.out == "" and shim_calls() == []           # non-interactive: no calls at all
```

## Common behaviour (every shim)

1. **Record.** When `SHIM_LOG` is set, append one JSON line:
   ```json
   {"event":"call","cmd":"kinit","argv":["-k","-t","/h/.krb5/mu2eshift.keytab","p@FNAL.GOV"],
    "env":{"KRB5CCNAME":"FILE:/tmp/krb5cc_55438_mu2e_0123","HOME":"/h","USER":"mu2eshift",
           "FAKE_FLEET_HOST":null,"FAKE_FLEET_USER":null},"pid":123,"ppid":100,"t":1796757766}
   ```
   `argv` excludes argv[0]. Unset variables are `null`. `SHIM_RECORD_ENV="A B"` records more
   variables. The record is written before anything else (also before a sleep), so a call that
   is killed by a timeout is still visible. Read the log with the `shim_calls` fixture or
   `helpers.shims.read_shim_log(path, cmd=None, events=("call",))`.
2. **Sleep.** `SHIM_<NAME>_SLEEP=N` sleeps N seconds first (a KDC or Vault that hangs).
3. **Canned mode.** If any of `SHIM_<NAME>_RC`, `SHIM_<NAME>_STDOUT_FILE`, `SHIM_<NAME>_STDERR_FILE`
   is set, the shim prints those files and exits with RC (default 0), skipping its default
   behaviour. (`curl` writes the stdout file to `-o FILE` when given, and prints its `-w` format.)
4. **Pass-through.** `SHIM_<NAME>_PASSTHROUGH=1` records the call and then runs the real command
   (first one on PATH outside `tests/fakes/bin`, then in the colon list `SHIM_REAL_PATH`, then the
   system directories); exit 127 when there is none. `SHIM_REAL_PATH` reaches tools such as Homebrew's
   gpg from a fake fleet host, whose account scripts run with `PATH=/usr/bin:/bin`.
5. Otherwise the default behaviour below.

`<NAME>` is the command name in upper case: `SHIM_KINIT_RC`, `SHIM_SSH_STDERR_FILE`, ...

## Default behaviour

| Shim | Default |
|---|---|
| `kinit` | `-k [-t KT] [PRINC]`: the fake keytab must exist (`kinit: Key table file '…' not found while getting initial credentials`, rc 1) and list PRINC (`Keytab contains no suitable keys for …`, rc 1); without PRINC the first entry is used. Password mode accepts anything, or compares one stdin line with `SHIM_KINIT_PASSWORD`. Writes a FILE cache (`-c`, else `$KRB5CCNAME`, else `FILE:/tmp/krb5cc_<uid>`) valid for `SHIM_KINIT_LIFETIME` s (default 86400; negative = already expired). Other cache types (`KCM:`, `KEYRING:`, `MEMORY:` …) are accepted and stay empty |
| `klist` | No cache: `klist: No credentials cache found (filename: /tmp/krb5cc_<uid>)`, rc 1. With one: MIT-style listing (`Ticket cache:`, `Default principal:`, `krbtgt/REALM@REALM`). `-s`: silent, rc 0 only if unexpired. `-l`: principal and cache name. `-f`: adds MIT's `\trenew until …, Flags: <letters>` line under the krbtgt line; the letters are the cache file's `flags` (default `FRIA`; `f` = forwarded, as sshd's delegated ticket). Times print as MIT does, `MM/DD/YY HH:MM:SS` local (`SHIM_KLIST_YEAR4=1`: `MM/DD/YYYY`). `KEYRING:persistent:<uid>[:<sub>]` and `KCM:[<uid>[:<sub>]]` are collections reduced to their primary cache, a file `$SHIM_KRB5_ROOT/collection/<KEYRING\|KCM>_<uid>` in the cache format (`fake-krb5-ccache 1`, `principal`, `issued`, `expires`, optional `flags`); klist shows `KEYRING:persistent:<uid>` as `KEYRING:persistent:<uid>:<uid>`; no file = empty (as before). `SHIM_KRB5_DEFAULT_CC` is the default cache of an unset `KRB5CCNAME` (krb5.conf `default_ccache_name`, e.g. `KEYRING:persistent:<uid>`); `kdestroy` removes the collection file `-k [-t] [-e] [KT]`: lists a fake keytab (`KVNO Principal` table; entries end in `@REALM`). `-V`: version |
| `kdestroy` | Removes the FILE cache (`-c`, else `$KRB5CCNAME`, else the default). No cache: `kdestroy: No credentials cache found while destroying cache` on stderr, rc 0 (as MIT). `-A` is accepted (assert on argv to forbid it) |
| `curl` | rc 7 `Failed to connect to HOST port PORT` (silent with `-s` unless `-S`): no network in tests. `SHIM_CURL_URL_MAP`: lines `glob<TAB>body-file<TAB>rc[<TAB>http-code]` (body `-` = none), first matching URL wins, body to stdout or `-o`. Canned mode chooses the exit status with `SHIM_CURL_RC` (6 dns, 7 refused, 28 timeout, 60 certificate, ...). `-w`/`--write-out` is printed last on stdout as curl does, `%{http_code}` replaced by the map's 4th column or `SHIM_CURL_HTTP_CODE` (canned), default `200` with rc 0, else `000`. `file://` URLs and `--version` use the real curl. Stdin given as `-` to `-K`/`--config`, `-d @-`, `-T -` is consumed; `SHIM_CURL_STDIN_FILE` keeps a copy (prove a token went through stdin, not argv) |
| `gpg` | `--version` prints a GnuPG 2.3 banner; everything else fails closed (rc 2). Use `SHIM_GPG_PASSTHROUGH=1` for real verification while still recording |
| `bao` | `version` prints `OpenBao v2.6.6 …`. `kv get [-mount=M] [-field=F] [-format=json] PATH` reads `$SHIM_BAO_KV_DIR/M/PATH/F` (one file per field) and needs `BAO_TOKEN` or `VAULT_TOKEN` (else 403, rc 2). Anything else, or kv without `SHIM_BAO_KV_DIR`: `connection refused`, rc 2 |
| `ssh` | With `$FAKE_FLEET`: the fleet emulation below. Without: `ssh: Could not resolve hostname H: Name or service not known`, rc 255. `-G`, `-V`, `-Q` always run the real ssh |
| `getent` | On a fleet host: from the topology. Otherwise the real getent, or a `pwd`/`grp`/`socket` emulation where there is none (macOS) |
| `findmnt` | On a fleet host: from the topology. Otherwise the real findmnt (rc 127 where there is none) |
| `stat` | *Extension.* On a fleet host: GNU `stat -c/--format/--printf/-t/-f` emulated in Python (also on macOS), with fleet owners and inodes. Otherwise the real stat, unchanged |
| `runuser` | On a fleet host as root: switches the fake identity (below). Otherwise `runuser: may not be used by non-root users`, rc 1 |
| `hostname` | Fleet host's FQDN, else `SHIM_HOSTNAME_FQDN`, else the real hostname. Plain `hostname` prints the FQDN (as on the DAQ hosts); `-s`, `-f`, `-d`, `-i`. A shell's own `$HOSTNAME` (bash) and `$HOST` (tcsh) come from the kernel, not from this shim |
| `id` | Fleet account (`FAKE_FLEET_UID/USER/GID/GROUP`), else `SHIM_ID_UID`/`SHIM_ID_USER`/`SHIM_ID_GID`/`SHIM_ID_GROUP` when either of the first two is set (missing parts from the real id), else the real id. `-u -g -G -n`, a user operand |

**Fake Kerberos files.** A cache is a text file (`fake-krb5-ccache 1`, `principal P`,
`issued E`, `expires E`), mode 0600. A keytab is a text file with one principal per line,
optionally preceded by a KVNO, `#` comments allowed. `SHIM_KRB5_ROOT=DIR` relocates cache paths
`/tmp/krb5cc*` to `DIR/tmp/krb5cc*`, so a test never writes to the real `/tmp`; set it together
with `SHIM_ID_UID` for session-helper tests. Keytab paths are never relocated.

## The fake fleet (`FAKE_FLEET`)

`FAKE_FLEET` names a YAML topology; `FAKE_FLEET_ROOT` (or the file's `root:` key, default
`<file dir>/fleet-root`) is the sandbox. The `fake_fleet` fixture writes the topology into
`tmp_path` and returns `shim_env` plus both variables; `fake_fleet()` with no argument uses
`fleet-example.yaml` (MC-2 NFS domain, MC-1 behind g2gateway01, a root-owned home, hosts that
are down in different ways).

### Topology schema

```yaml
root: fleet-root             # optional sandbox root, relative to this file; FAKE_FLEET_ROOT wins
defaults:                    # optional; merged under every host (host keys win; accounts and env
  shell: /bin/bash           #   are merged by name)
  accounts: {mu2edaq: {uid: 51937}, mu2eshift: {uid: 55438}}
hosts:
  mu2e-mgr-01.fnal.gov:      # key: FQDN. The short name and aliases also resolve.
    aliases: [mgr01]         # extra names
    ip: 10.226.1.10          # default: derived from the name (10.226.x.y)
    class: mgr               # informational; not interpreted (tests may read it)
    os: AlmaLinux 9.9        # informational
    reach: ok                # ok | dns | refused | timeout | unreachable | auth_denied
    via: []                  # if set: only reachable through one of these jumps,
                             #   "host" (any jump user) or "user@host"; direct = timeout
    logins: [mu2eshift, root]  # accounts sshd accepts; default: every account except root
    connect_delay: 0         # seconds before the connection outcome (success or failure)
    rate_limit:              # optional: a per-source new-connection rate limit (contract 1.6)
      count: 3               #   refuse when this many connections from one source (the previous hop,
      window: 60             #   or the client) arrived within window seconds; every attempt counts
      style: channel         #   channel | mux | drop: what a refused leg prints (see ssh below)
    hang: false              # true: connects, then never runs the command (killed by timeout)
    env: {}                  # extra environment for remote commands on this host
    path: /usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin   # remote PATH (fakes are always first)
    shell: /bin/bash         # default login shell of the host's accounts
    root_fs: {source: /dev/mapper/almalinux-root, fstype: xfs}   # the "/" filesystem
    fs:                      # default filesystem of the accounts' homes
      source: /dev/mapper/almalinux-home   # findmnt SOURCE; "server:/export" means NFS
      fstype: xfs                          # findmnt FSTYPE (nfs/nfs4 also means NFS)
      target: /home                        # mount point; default: dirname(home)
    accounts:
      mu2eshift:             # null or {} for all defaults; root always exists (uid 0, /root)
        uid: 55438           # default: stable value derived from the name (root: 0)
        gid: 55438           # default: uid
        group: mu2eshift     # default: account name
        gecos: ""
        home: /home/mu2eshift    # default: /home/<name> (/root for root)
        shell: /bin/bash     # /sbin/nologin or /bin/false: "This account is currently not available."
        home_exists: true    # false: getent lists it, but the directory is never created
        mode: "0700"         # mode the home directory gets when created
        owner: null          # stat reports this owner for the home itself (e.g. root)
        store: null          # explicit backing-store name (see below)
        fs: {source: ..., fstype: ..., target: ..., inode: 1342177408}   # per-home override;
                             # inode: what stat %i reports for the home itself
```

Unknown keys are errors (typos fail loudly). `inode` belongs in an account's `fs`, never in a
host-wide `fs` (every home would report the same inode).

### Sandbox and NFS model

Every host has `ROOT/hosts/<fqdn>/fs/`, standing for its root filesystem (its `/tmp` is
`.../fs/tmp`). A home on a local filesystem is `ROOT/hosts/<fqdn>/fs/<home>`. A home on NFS
(`source: server:/export`) resolves to the **server's** directory for that path, so the server and
all its clients share one real directory (one inode, writes visible everywhere: an NFS home
domain). `store: NAME` forces `ROOT/stores/NAME/<home>`; `fs.inode` and `owner` make two
different directories *look* alike or a home look root-owned, for the "mistaken grouping" and
"home not owned" cases. `helpers.fleet.sandbox_home(fleet_file, host, account)` returns a home's
directory (creating the host sandbox), so a test can seed or inspect it.

Paths seen by remote commands are sandbox paths: `$HOME`, `getent passwd` homes, `findmnt TARGET`.
Ownership through `stat` is mapped to the fleet (files of the test user inside a home belong to
that home's account). Not emulated: `ls -l` owners, `~user` expansion, `whoami`, `/etc/os-release`
and other files read directly (use `env:` per host if a payload needs a test hook).

### ssh

The fake ssh parses the OpenSSH command line (options before and after the destination,
`-l`, `-p`, `-J`, `-o User=/ProxyJump=/Hostname=`, `ssh://` URIs). When a real ssh client exists
it resolves user, hostname and ProxyJump with `ssh -G` using the caller's `-F` (default
`$HOME/.ssh/config` if present, else `/dev/null`), so Host blocks of the operator's generated
config apply; a bad config fails like ssh does. Jump hops without a user are resolved the same
way. `ProxyCommand` is not supported.

Each hop, then the target, must exist, have `reach: ok`, satisfy `via` and accept the login.
Failures print exactly what OpenSSH prints, rc 255:

| Failure | First hop (direct) | Behind a working jump |
|---|---|---|
| unknown host / `dns` | `ssh: Could not resolve hostname H: Name or service not known` | `channel 0: open failed: connect failed: Name or service not known` + `stdio forwarding failed` |
| `refused` / `timeout` / `unreachable` (or `via` not met) | `ssh: connect to host H port 22: Connection refused` / `Connection timed out` / `No route to host` | `channel 0: open failed: connect failed: <reason>` + `stdio forwarding failed` |
| `auth_denied` or not in `logins` | `U@H: Permission denied (publickey,gssapi-keyex,gssapi-with-mic).` | same |

A host with `rate_limit` refuses a connection when `count` connections from the same source (the
previous hop, or the client for a direct connection) arrived within the last `window` seconds,
refused attempts included (as iptables `recent --update` counts); the state is shared by every fake
ssh process (`ROOT/ratelimit/<host>@<source>`). The refusal reads like `refused` above (direct:
`ssh: connect to host H port 22: Connection refused`; behind a jump: the `channel 0: open failed`
lines), or with `style: mux` like a refusal seen through the jump host's ControlMaster:
`Stdio forwarding request failed: Session open refused by peer` + `Connection closed by UNKNOWN
port 65535`, or with `style: drop` (contract 1.7: a limit that drops instead of refusing) like a connect
timeout on the leg that hit it (direct: `ssh: connect to host H port 22: Connection timed out`, plus
`Connection closed by UNKNOWN port 65535` when H is a jump hop; behind a jump: `channel 0: open failed:
connect failed: Connection timed out` + `stdio forwarding failed` + `Connection closed by UNKNOWN port 65535`).
Its exit record has `result: throttled`.

`Connection closed by UNKNOWN port 65535` follows when a jump hop itself fails, and when the
target cannot be reached behind a jump; not after a direct failure or a target's
`Permission denied`. On success the command runs locally as `<login shell> -c "<command words joined by
spaces>"` (no command: a login shell reading stdin), exactly as sshd would, so `bash` reads
`~/.bashrc` on hosts whose bash honours sshd (EL, Debian, macOS builds) and `tcsh` reads
`~/.cshrc`: payloads meet noisy rc files as in production. The environment is sshd-like and
fresh: `HOME` (sandbox), `USER`, `LOGNAME`, `SHELL`, `PATH` (fakes first), `TMPDIR` (host
`/tmp`), `SSH_CLIENT`, `SSH_CONNECTION`, `TERM` only with `-t`, the fleet context
(`FAKE_FLEET*`, `SHIM_KRB5_ROOT` = host sandbox, so `/tmp/krb5cc_*` is per host), every
`SHIM_*`/`FAKE_*` variable of the caller, and the host's `env:`. No `KRB5CCNAME`: delegation
is not emulated. stdin, stdout and stderr are relayed through the fake ssh process, so killing
it frees the caller at once, as with the real client (on Linux the remote command also gets
SIGHUP). `exec /bin/sh -s` with a payload on stdin works. The exit status is the command's
(255 if it died from a signal). `-n` gives the command `/dev/null`; `-N` connects and exits 0;
`-O check|exit` succeed; `-W` is unsupported; `-q` is ignored.

Besides the `call` record, the fake ssh appends an `exit` record to `SHIM_LOG`:
`{"event":"exit","cmd":"ssh","pid":…,"rc":…,"result":"ok|dns|refused|timeout|unreachable|auth_denied|throttled|nologin|config_error|no_shell","host":…,"user":…,"jumps":["u@h"],"failed_at":…,"secs":…}`;
`pid` matches the call record, so tests can measure concurrency per jump host.
`shim_calls("ssh", events=("exit",))` reads them.

### runuser (root path)

On a fleet host where the current fake user is root: `runuser -u U [--] CMD...`,
`runuser [-l|-] U [-c CMD]` and `runuser U -c CMD` switch `HOME`, `USER`, `LOGNAME`, `SHELL` and the
fake identity to U and run the command (login form: fresh environment, cwd = home). Because the
remote protocol runs `runuser -u <acct> -- env -i HOME=… PATH=/usr/bin:/bin /bin/sh <script>`
(INTERFACES 14.3), an `env -i` command keeps the fakes first on its PATH (or gets one) and keeps
the fleet context variables, so the script still talks to the fake fleet.

### env (login mode)

`bin/env` is a hook, not a recording shim (`helpers.shims.HOOK_NAMES`). On a fake fleet host
(`FAKE_FLEET` and `FAKE_FLEET_HOST` set) it applies the fake runuser's rewrite to `env -i NAME=VALUE...
CMD` (the fakes first on PATH, the `FAKE_*`/`SHIM_*` context kept; applying it twice changes nothing)
and execs the system env. A login-mode payload runs its account scripts as `env -i HOME=… PATH=/usr/bin:/bin
/bin/sh <script>` (INTERFACES 14.3); with the fakes first on the payload's PATH (`MU2EDAQ_PAYLOAD_PATH`)
the script keeps talking to the fake fleet, in login mode as in root mode. Elsewhere the hook is the
system `env`, unchanged. (This replaces stream C's `tests/fixtures/C/bin/env` workaround; C-5, D-7.)

### Running "on" a host without ssh

`helpers.fleet.on_host_env(fleet_file, host, account)` returns the variables the fake ssh would
set (`FAKE_FLEET_HOST/USER/UID/GID/GROUP/IP`, `SHIM_KRB5_ROOT`, `HOME`, `TMPDIR`), for tests of
`--local` modes that run on a fleet host directly.
