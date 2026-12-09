# shellcheck shell=sh
# Common code of the recording shims in tests/fakes/bin (sourced; POSIX sh).
# Contract: tests/fakes/README.md and docs/INTERFACES.md section 15. Owner: stream E.
#
# The sourcing shim sets SHIM_NAME (command name) and SHIM_UNAME (its upper-case form) and the
# directory it lives in (_shim_here) first. Every shim then:
#   1. appends one JSON line to $SHIM_LOG (when set):
#        {"event":"call","cmd":NAME,"argv":[ARGS...],"env":{"KRB5CCNAME":..,"HOME":..,"USER":..,
#         "FAKE_FLEET_HOST":..,"FAKE_FLEET_USER":..},"pid":N,"ppid":N,"t":EPOCH}
#      argv excludes argv[0]; unset variables are null; $SHIM_RECORD_ENV adds variable names;
#   2. sleeps $SHIM_<NAME>_SLEEP seconds when set;
#   3. canned mode: if any of SHIM_<NAME>_RC, SHIM_<NAME>_STDOUT_FILE, SHIM_<NAME>_STDERR_FILE is
#      set, prints those files and exits with RC (default 0), skipping the default behaviour;
#   4. SHIM_<NAME>_PASSTHROUGH=1 executes the real command (first on PATH outside this directory);
#   5. otherwise runs its default behaviour.

_shim_here=${_shim_here:-.}
SHIM_BIN=$(cd "$_shim_here" 2>/dev/null && pwd -P) || SHIM_BIN=$_shim_here
SHIM_LIBDIR=${SHIM_BIN%/*}/lib
SHIM_PYTHON=${SHIM_PYTHON:-python3}

# shim_get VAR SUFFIX: VAR = value of SHIM_<NAME>_<SUFFIX> (empty when unset).
shim_get() {
  eval "$1=\${SHIM_${SHIM_UNAME}_$2:-}"
}

# shim_die RC MESSAGE: message on stderr, exit RC.
shim_die() {
  _shim_rc=$1
  shift
  printf '%s\n' "$*" >&2
  exit "$_shim_rc"
}

# shim_record ARGS...: append the call record to $SHIM_LOG. Never fails the shim.
shim_record() {
  [ -n "${SHIM_LOG:-}" ] || return 0
  LC_ALL=C awk -v shim_name="$SHIM_NAME" -v shim_pid="$$" -v shim_ppid="$PPID" \
    -v shim_vars="KRB5CCNAME HOME USER FAKE_FLEET_HOST FAKE_FLEET_USER ${SHIM_RECORD_ENV:-}" -- '
function esc(s,    out, i, n, c) {
  out = ""
  n = length(s)
  for (i = 1; i <= n; i++) {
    c = substr(s, i, 1)
    if (c == "\\") out = out "\\\\"
    else if (c == "\"") out = out "\\\""
    else if (c == "\n") out = out "\\n"
    else if (c == "\t") out = out "\\t"
    else if (c == "\r") out = out "\\r"
    else if (c in ctl) out = out sprintf("\\u%04x", ctl[c])
    else out = out c
  }
  return out
}
BEGIN {
  for (i = 1; i < 32; i++) ctl[sprintf("%c", i)] = i
  line = "{\"event\":\"call\",\"cmd\":\"" esc(shim_name) "\",\"argv\":["
  for (i = 1; i < ARGC; i++) line = line (i > 1 ? "," : "") "\"" esc(ARGV[i]) "\""
  line = line "],\"env\":{"
  n = split(shim_vars, names, " ")
  sep = ""
  for (i = 1; i <= n; i++) {
    if (names[i] == "" || (names[i] in seen)) continue
    seen[names[i]] = 1
    val = (names[i] in ENVIRON) ? "\"" esc(ENVIRON[names[i]]) "\"" : "null"
    line = line sep "\"" esc(names[i]) "\":" val
    sep = ","
  }
  srand()
  t = srand()
  line = line "},\"pid\":" shim_pid ",\"ppid\":" shim_ppid ",\"t\":" t "}"
  logf = ENVIRON["SHIM_LOG"]
  print line >> logf
  exit 0
}' "$@" 2>/dev/null || :
}

# shim_sleep: honour SHIM_<NAME>_SLEEP.
shim_sleep() {
  shim_get _shim_v SLEEP
  if [ -n "$_shim_v" ]; then
    sleep "$_shim_v" || :
  fi
}

# shim_canned: honour SHIM_<NAME>_{RC,STDOUT_FILE,STDERR_FILE}; exits when any is set.
shim_canned() {
  shim_get _shim_c_rc RC
  shim_get _shim_c_out STDOUT_FILE
  shim_get _shim_c_err STDERR_FILE
  if [ -n "$_shim_c_rc$_shim_c_out$_shim_c_err" ]; then
    if [ -n "$_shim_c_out" ]; then cat -- "$_shim_c_out" || :; fi
    if [ -n "$_shim_c_err" ]; then cat -- "$_shim_c_err" >&2 || :; fi
    exit "${_shim_c_rc:-0}"
  fi
}

# shim_find_real NAME: set _shim_real to the first executable NAME on PATH (then $SHIM_REAL_PATH, a
# colon list for tools outside the system directories such as Homebrew's gpg on a fake fleet host whose
# PATH is /usr/bin:/bin, then /usr/bin, /bin, /usr/sbin, /sbin) that is not in this shim directory.
# Returns 1 when there is none.
shim_find_real() {
  _shim_real=
  _shim_oifs=$IFS
  IFS=:
  set -f
  for _shim_d in $PATH ${SHIM_REAL_PATH:-} /usr/bin /bin /usr/sbin /sbin; do
    [ -n "$_shim_d" ] || continue
    # -ef (same file) is supported by the test builtin of dash, bash, ksh and busybox.
    # shellcheck disable=SC3013
    if [ "$_shim_d" = "$SHIM_BIN" ] || [ "$_shim_d" = "$_shim_here" ] || [ "$_shim_d" -ef "$SHIM_BIN" ]; then
      continue
    fi
    if [ -f "$_shim_d/$1" ] && [ -x "$_shim_d/$1" ]; then
      _shim_real=$_shim_d/$1
      break
    fi
  done
  set +f
  IFS=$_shim_oifs
  [ -n "$_shim_real" ]
}

# shim_exec_real NAME ARGS...: exec the real command, or exit 127 when there is none.
shim_exec_real() {
  _shim_n=$1
  shift
  if shim_find_real "$_shim_n"; then
    exec "$_shim_real" "$@"
  fi
  shim_die 127 "$_shim_n: not found (fake shim has no real command to pass through to)"
}

# shim_passthrough ARGS...: honour SHIM_<NAME>_PASSTHROUGH=1.
shim_passthrough() {
  shim_get _shim_v PASSTHROUGH
  if [ "$_shim_v" = 1 ]; then
    shim_exec_real "$SHIM_NAME" "$@"
  fi
}

# shim_begin ARGS...: the standard prologue (record, sleep, canned, passthrough).
shim_begin() {
  shim_record "$@"
  shim_sleep
  shim_canned
  shim_passthrough "$@"
}

# shim_in_fleet: true when running "on" a fake fleet host (set by the fake ssh / runuser, or by
# a test that emulates running locally on a fleet host).
shim_in_fleet() {
  [ -n "${FAKE_FLEET:-}" ] && [ -n "${FAKE_FLEET_HOST:-}" ]
}

# shim_fleet COMMAND ARGS...: hand over to the Python fleet backend.
shim_fleet() {
  exec "$SHIM_PYTHON" "$SHIM_LIBDIR/fakefleet.py" "$@"
}
