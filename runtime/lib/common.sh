# shellcheck shell=sh
# mu2edaq-bootstrap runtime/lib/common.sh: shared functions for helper processes (stream A0).
#
# Sourced by runtime/libexec/* and runtime/bin/* (POSIX sh). Never sourced by login shells:
# these functions may fork and may block (always bounded). Contract: docs/INTERFACES.md
# sections 0, 5, 6 and 9.5. All functions are prefixed df_ and return 0 on success.
#
# Variables read (all optional):
#   DF_RT          release directory; overrides the one derived from $0 (df_rt).
#   DF_HOME        home directory whose ~/.mu2edaq/state holds the locks (default $HOME);
#                  for "mu2edaq-dotfiles install --home DIR".
#   DF_STATE_DIR   the state directory itself (default $DF_HOME/.mu2edaq/state).
#   DF_LOCK_PERSON, DF_LOCK_VERSION, DF_LOCK_CMD
#                  recorded in the lock owner file (defaults: $MU2EDAQ_PERSON, "-", $0).
#   DF_LOCK_GRACE  seconds a lock directory without an owner file belongs to its creator
#                  (default 5); after that it is claimed, and df_lock_state calls it stale.
#   DF_VERBOSE     non-empty: df_log also prints non-error messages.
#   DF_TIMEOUT_FALLBACK  non-empty: df_timeout uses its shell timer even where timeout(1)
#                  exists (tests and diagnostics).
#
# Functions
#   df_load_config            Resolve every knob (INTERFACES 5) into shell variables, with the
#                             same precedence as the login shell: environment > dotfiles.env >
#                             generated/{env,config}.sh > built-in. Sets _mu2edaq_rt and uses
#                             lib/core.sh df_cfg_load, so there is one implementation.
#   df_rt                     Print the physical release directory of the running helper:
#                             $DF_RT, else the parent of the directory holding $0
#                             (<rt>/libexec/x or <rt>/bin/x), symlinks resolved.
#   df_now                    Print the epoch (integer seconds).
#   df_utc                    Print the compact UTC time YYYYMMDDTHHMMSSZ.
#   df_short_host, df_fqdn    Print the short host name / the fully qualified name (best
#                             effort: hostname, then "hostname -f" bounded to 2 s, else short).
#   df_lock_acquire NAME WAIT Take state/NAME.lock (INTERFACES 9.5), waiting up to WAIT seconds
#                             (0: one attempt; a directory without an owner file is watched
#                             up to DF_LOCK_GRACE seconds first, then claimed). Status 0
#                             acquired, 3 busy, 2 usage, 4 cannot create the state directory
#                             or record ownership.
#   df_lock_release NAME      Release a lock this process holds. Status 1 if it is not ours.
#   df_lock_state NAME        Print "free", "held <owner> <age_s>" or "stale <owner> <age_s>".
#                             <owner> is <person-or-account>@<host>:<pid>, or "unknown" for a
#                             directory without an owner file (stale once older than
#                             DF_LOCK_GRACE); <age_s> is "-" if unknown.
#                             Read-only: this is what login code may use.
#   df_atomic_write DEST MODE Write stdin to DEST: temp file in DEST's directory (created 0600),
#                             chmod MODE, then rename over DEST. DEST must not be a directory.
#   df_sha256 FILE            Print the hex SHA-256 of FILE (sha256sum, else shasum -a 256).
#   df_vercmp A B             Print -1, 0 or 1 comparing strict vX.Y.Z tags numerically.
#                             Status 2 (nothing printed) if either is not a strict tag.
#   df_is_strict_vtag TAG     Status 0 if TAG matches ^v[0-9]+\.[0-9]+\.[0-9]+$.
#   df_json_str STRING        Print STRING as a JSON string literal, including the quotes.
#   df_log LEVEL MSG...       Write "<prog>: LEVEL: MSG" to stderr if DF_VERBOSE is set or
#                             LEVEL is error.
#   df_timeout SECS CMD...    Run the external command CMD bounded to SECS (an integer; 0
#                             means no limit, as in timeout(1)): "timeout -k 2" where
#                             available, else a background kill timer (TERM, KILL 2 s later).
#                             Status: CMD's own status, or 124 if it timed out; 125 on usage
#                             errors. stdin, stdout and stderr are passed through. In the
#                             fallback, CMD runs as an asynchronous child: it ignores SIGINT
#                             and SIGQUIT, and only CMD itself (not its children) is signalled.
#                             CMD does not inherit the caller's file descriptors 8 and 9.

_df_nl='
'

df_rt() {
  if [ -n "${DF_RT:-}" ]; then
    printf '%s\n' "$DF_RT"
    return 0
  fi
  _df_r0=$0
  case $_df_r0 in
    */*) ;;
    *) _df_r0=$(command -v "$_df_r0" 2>/dev/null) || return 1 ;;
  esac
  case $_df_r0 in */*) ;; *) return 1 ;; esac
  _df_r0=$(cd -P "${_df_r0%/*}/.." 2>/dev/null && pwd -P) || return 1
  [ -n "$_df_r0" ] || return 1
  printf '%s\n' "$_df_r0"
}

df_load_config() {
  # A helper that set DF_RT already (session, tail) needs no subshell to find the release.
  if [ -n "${DF_RT:-}" ]; then _df_lc_rt=$DF_RT; else _df_lc_rt=$(df_rt) || return 1; fi
  [ -r "$_df_lc_rt/lib/core.sh" ] || return 1
  # shellcheck source=/dev/null
  . "$_df_lc_rt/lib/core.sh" || return 1
  _mu2edaq_rt=$_df_lc_rt
  unset _df_lc_rt
  df_cfg_load all
}

df_now() {
  _df_n=$(date +%s 2>/dev/null) || return 1
  case $_df_n in '' | *[!0-9]*) return 1 ;; esac
  printf '%s\n' "$_df_n"
}

df_utc() {
  date -u +%Y%m%dT%H%M%SZ
}

df_short_host() {
  _df_h=$(hostname 2>/dev/null) || _df_h=
  [ -n "$_df_h" ] || _df_h=$(uname -n 2>/dev/null) || _df_h=
  _df_h=${_df_h%%.*}
  [ -n "$_df_h" ] || return 1
  printf '%s\n' "$_df_h"
}

df_fqdn() {
  _df_h=$(hostname 2>/dev/null) || _df_h=
  [ -n "$_df_h" ] || _df_h=$(uname -n 2>/dev/null) || _df_h=
  case $_df_h in
    *.*) ;;
    *)
      _df_f=$(df_timeout 2 hostname -f 2>/dev/null </dev/null) || _df_f=
      case $_df_f in *.*) _df_h=${_df_f%%"$_df_nl"*} ;; esac
      ;;
  esac
  [ -n "$_df_h" ] || return 1
  printf '%s\n' "$_df_h"
}

df_log() {
  _df_lv=${1:-info}
  [ $# -gt 0 ] && shift
  case $_df_lv in
    error) ;;
    *) [ -n "${DF_VERBOSE:-}" ] || return 0 ;;
  esac
  printf '%s: %s: %s\n' "${0##*/}" "$_df_lv" "$*" >&2
  return 0
}

# --------------------------------------------------------------------------------------------
# Locks (INTERFACES 9.5; contract 1.6 (lock))
#   Acquire: mkdir state/NAME.lock, then put the owner file state/NAME.lock/owner.<host>.<pid>
#   (lines host= pid= started= person= version= cmd=) in place: it is written to a temporary
#   file in state/ and renamed into the directory, so it is never seen half written. The owner
#   then lists the directory: it holds the lock only if its file is the only owner file; if
#   another one is there too it withdraws its own (rm, rmdir) and retries.
#   Our own owner file already in the directory: the reply to an earlier attempt was lost (NFS)
#   or this process holds the lock; the file is rewritten (so a dead predecessor with our pid
#   is not adopted with its old content) and the only-owner check decides.
#   Ownerless directory: only its creator writes into a fresh one (it does so right after its
#   mkdir), so nobody else claims a lock directory until it has been ownerless for
#   DF_LOCK_GRACE seconds (default 5): by its mtime, or by our own clock while we watch it,
#   also with WAIT 0. Then it was abandoned (a lost mkdir reply, or a creator that died before
#   its owner file) and is claimed; the only-owner check settles contention. Before 1.6 every
#   waiter claimed a fresh directory at once, so all contenders could put their files into it
#   and all withdraw, round after round (the 419df89 CI failure).
#   Stale: every owner file is either on this host with a dead pid, or older than the limit
#   (1800 s for "install", 600 s for "check", 1800 s otherwise). df_lock_state reports a
#   directory without an owner file as held while it is younger than the grace, then stale.
#   Break, each time a stale lock is seen (before 1.6: once per call, so a waiter never broke
#   a lock whose holder died after its first break): mv each owner file judged stale to the
#   private directory state/NAME.lock.stale.<host>.<pid>, judge the moved file again there (a
#   live owner's fresh file with the same name goes back at once), rm -rf the private
#   directory, rmdir the lock directory (only a breaker that moved a file out), then retry.
#   Moving owner files rather than the directory means two breakers cannot remove a lock that
#   a third process has just taken: rename(2) of a vanished owner file fails, and rmdir(2)
#   only removes an empty directory, whose creator then simply retries.
# --------------------------------------------------------------------------------------------

# _df_lock_hook STEP: a no-op called before each step of the lock protocol that touches the
# lock directory. The concurrency tests (tests/fixtures/A0/lock_stress.py,
# tests/shell/test_R_lock_race.py) redefine it after sourcing this file to inject delays.
_df_lock_hook() { :; }

_df_lock_paths() {
  case ${1:-} in '' | *[!A-Za-z0-9_-]*) return 2 ;; esac
  if [ -n "${DF_STATE_DIR:-}" ]; then
    _df_lsd=$DF_STATE_DIR
  else
    _df_lsd=${DF_HOME:-${HOME:-}}
    [ -n "$_df_lsd" ] || return 4
    _df_lsd=$_df_lsd/.mu2edaq/state
  fi
  _df_ld=$_df_lsd/$1.lock
  # A caller that resolved the short host already (the TAIL) passes it in _df_short_host_cache.
  # Otherwise it is resolved once per process: acquire and release must name the same owner
  # file even if the host name changes in between (a laptop changing networks).
  if [ -n "${_df_short_host_cache:-}" ]; then
    _df_lhost=$_df_short_host_cache
  elif [ -n "${_df_lock_host:-}" ]; then
    _df_lhost=$_df_lock_host
  else
    _df_lhost=$(df_short_host) || _df_lhost=
  fi
  case $_df_lhost in '' | *[!A-Za-z0-9_-]*) _df_lhost=unknown ;; esac
  _df_lock_host=$_df_lhost
  _df_lme=$_df_lhost.$$
  case $1 in
    install) _df_llimit=1800 ;;
    check) _df_llimit=600 ;;
    *) _df_llimit=1800 ;;
  esac
  case ${DF_LOCK_GRACE:-} in '' | *[!0-9]*) _df_lgrace=5 ;; *) _df_lgrace=$DF_LOCK_GRACE ;; esac
  return 0
}

_df_mtime() {
  _df_m=$(stat -c %Y "$1" 2>/dev/null) || _df_m=$(stat -f %m "$1" 2>/dev/null) || _df_m=
  case $_df_m in '' | *[!0-9]*) return 1 ;; esac
  printf '%s\n' "$_df_m"
}

_df_pid_alive() {
  case ${1:-} in '' | *[!0-9]*) return 1 ;; esac
  kill -0 "$1" 2>/dev/null && return 0
  # kill -0 also fails with EPERM for another user's live process: ask ps.
  ps -p "$1" >/dev/null 2>&1
}

# _df_lock_owners: set _df_lo_list to "/<file>/<file>/" for the owner files in the lock
# directory (pathname expansion is forced on for the glob) and _df_lo_n to their count.
_df_lock_owners() {
  _df_lo_list=/
  _df_lo_n=0
  case $- in *f*) _df_lo_noglob=1 ;; *) _df_lo_noglob= ;; esac
  set +f
  for _df_lo_p in "$_df_ld"/owner.*; do
    [ -f "$_df_lo_p" ] || continue
    _df_lo_list=$_df_lo_list${_df_lo_p##*/}/
    _df_lo_n=$((_df_lo_n + 1))
  done
  [ -z "$_df_lo_noglob" ] || set -f
  unset _df_lo_p _df_lo_noglob
  return 0
}

# _df_lock_judge PATH BASENAME NOW: judge one owner file (BASENAME is owner.<host>.<pid>; PATH
# is where it is now). Sets _df_lj_host, _df_lj_pid, _df_lj_person, _df_lj_age ("-" if
# unknown) and _df_lj_stale (1 if its host is this host and its pid is dead, or it is older
# than the limit; empty otherwise). A missing or malformed started= (or 0, written when date
# failed) falls back to the file's mtime, so a fresh lock is never taken for an ancient one.
_df_lock_judge() {
  _df_lj_pid=${2##*.}
  _df_lj_host=${2#owner.}
  _df_lj_host=${_df_lj_host%.*}
  _df_lj_started=
  _df_lj_person=
  while IFS= read -r _df_lj_l || [ -n "$_df_lj_l" ]; do
    case $_df_lj_l in
      started=*) _df_lj_started=${_df_lj_l#started=} ;;
      person=*) _df_lj_person=${_df_lj_l#person=} ;;
    esac
  done 2>/dev/null <"$1"
  case $_df_lj_started in '' | 0* | *[!0-9]*)
    _df_lj_started=$(_df_mtime "$1") || _df_lj_started= ;;
  esac
  _df_lj_age=-
  if [ -n "$_df_lj_started" ] && [ -n "${3:-}" ]; then
    _df_lj_age=$(($3 - _df_lj_started))
    [ "$_df_lj_age" -ge 0 ] || _df_lj_age=0
  fi
  _df_lj_stale=
  if [ "$_df_lj_host" = "$_df_lhost" ] && ! _df_pid_alive "$_df_lj_pid"; then
    _df_lj_stale=1
  elif [ "$_df_lj_age" != - ] && [ "$_df_lj_age" -gt "$_df_llimit" ]; then
    _df_lj_stale=1
  fi
  return 0
}

# _df_lock_inspect: classify the lock at $_df_ld. Sets _df_li_state (free|held|stale),
# _df_li_owner, _df_li_age and _df_li_files (the owner list seen, as in _df_lock_owners).
_df_lock_inspect() {
  _df_li_state=free
  _df_li_owner=-
  _df_li_age=-
  _df_li_files=/
  [ -d "$_df_ld" ] || return 0
  _df_li_now=$(df_now) || _df_li_now=
  _df_lock_owners
  _df_li_files=$_df_lo_list
  if [ "$_df_lo_n" -eq 0 ]; then
    # No owner file: its creator writes one right after its mkdir, so a directory that has
    # been ownerless for longer than the grace period was abandoned.
    _df_li_owner=unknown
    _df_li_m=$(_df_mtime "$_df_ld") || _df_li_m=
    _df_li_state=held
    if [ -n "$_df_li_m" ] && [ -n "$_df_li_now" ]; then
      _df_li_age=$((_df_li_now - _df_li_m))
      [ "$_df_li_age" -ge 0 ] || _df_li_age=0
      [ "$_df_li_age" -le "$_df_lgrace" ] || _df_li_state=stale
    fi
    return 0
  fi
  _df_li_allstale=1
  _df_li_first=1
  _df_li_rest=${_df_lo_list#/}
  while [ -n "$_df_li_rest" ]; do
    _df_li_b=${_df_li_rest%%/*}
    _df_li_rest=${_df_li_rest#*/}
    _df_lock_judge "$_df_ld/$_df_li_b" "$_df_li_b" "$_df_li_now"
    [ -n "$_df_lj_stale" ] || _df_li_allstale=
    if [ -n "$_df_li_first" ]; then
      _df_li_first=
      case $_df_lj_person in '' | - | *[!A-Za-z0-9._-]*) _df_lj_person=${USER:-${LOGNAME:-unknown}} ;; esac
      _df_li_owner=$_df_lj_person@$_df_lj_host:$_df_lj_pid
      _df_li_age=$_df_lj_age
    fi
  done
  if [ -n "$_df_li_allstale" ]; then _df_li_state=stale; else _df_li_state=held; fi
  return 0
}

_df_oneline() {
  _df_o=${1%%"$_df_nl"*}
  printf '%s' "${_df_o:--}"
}

# _df_lock_claim: put our owner file into the lock directory (or replace our own one there).
# Status 0 if we hold the lock afterwards; otherwise our owner file is withdrawn again.
_df_lock_claim() {
  _df_lw_tmp=$_df_lsd/.owner.$_df_lme.tmp
  _df_lw_now=$(df_now) || _df_lw_now=0
  if ! printf 'host=%s\npid=%s\nstarted=%s\nperson=%s\nversion=%s\ncmd=%s\n' \
    "$_df_lhost" "$$" "$_df_lw_now" \
    "$(_df_oneline "${DF_LOCK_PERSON:-${MU2EDAQ_PERSON:-}}")" \
    "$(_df_oneline "${DF_LOCK_VERSION:-}")" \
    "$(_df_oneline "${DF_LOCK_CMD:-$0}")" >"$_df_lw_tmp" 2>/dev/null; then
    rm -f "$_df_lw_tmp"
    return 1
  fi
  _df_lock_hook claim
  if ! mv -f "$_df_lw_tmp" "$_df_ld/owner.$_df_lme" 2>/dev/null; then
    rm -f "$_df_lw_tmp"
    return 1
  fi
  _df_lock_owned
}

# _df_lock_owned: status 0 if our owner file is the only one in the lock directory (one
# listing, so the two facts are seen together). If another owner file is there too, ours is
# withdrawn (and an emptied directory removed).
_df_lock_owned() {
  _df_lock_hook owned
  _df_lock_owners
  [ "$_df_lo_list" = "/owner.$_df_lme/" ] && return 0
  case $_df_lo_list in */"owner.$_df_lme"/*) ;; *) return 1 ;; esac
  _df_lock_hook withdraw
  rm -f "$_df_ld/owner.$_df_lme"
  rmdir "$_df_ld" 2>/dev/null
  return 1
}

# _df_lock_break: break the lock _df_lock_inspect found stale (owner files in _df_li_files).
# Only a breaker that moved a file out removes the directory: one whose files were all gone
# already (another breaker was first) could otherwise remove the fresh, still empty directory
# of the next mkdir winner, which would then have to start over.
_df_lock_break() {
  _df_lb_stale=$_df_ld.stale.$_df_lme
  _df_lb_moved=
  rm -rf "$_df_lb_stale"
  if [ "$_df_li_files" != / ]; then
    mkdir "$_df_lb_stale" 2>/dev/null || return 1
    _df_lb_rest=${_df_li_files#/}
    while [ -n "$_df_lb_rest" ]; do
      _df_lb_b=${_df_lb_rest%%/*}
      _df_lb_rest=${_df_lb_rest#*/}
      _df_lock_hook break
      # Gone already: another breaker took it, or its owner released it.
      mv "$_df_ld/$_df_lb_b" "$_df_lb_stale/$_df_lb_b" 2>/dev/null || continue
      _df_lb_moved=1
      # Judge the file we now hold privately. A file with the same name that is not stale is
      # a live owner's (its process re-acquired, or a new process with the dead one's pid on
      # its host) and goes back at once; then the lock is not ours to break.
      _df_lock_judge "$_df_lb_stale/$_df_lb_b" "$_df_lb_b" "$_df_li_now"
      if [ -z "$_df_lj_stale" ]; then
        mv "$_df_lb_stale/$_df_lb_b" "$_df_ld/$_df_lb_b" 2>/dev/null ||
          { mkdir "$_df_ld" 2>/dev/null && mv "$_df_lb_stale/$_df_lb_b" "$_df_ld/$_df_lb_b" 2>/dev/null; }
        rm -rf "$_df_lb_stale"
        return 1
      fi
    done
    rm -rf "$_df_lb_stale"
  else
    _df_lb_moved=1 # an abandoned directory without an owner file
  fi
  [ -n "$_df_lb_moved" ] || return 1
  _df_lock_hook break-rmdir
  rmdir "$_df_ld" 2>/dev/null
  return 0
}

df_lock_acquire() {
  case ${2:-0} in '' | *[!0-9]*) return 2 ;; esac
  _df_la_wait=${2:-0}
  _df_lock_paths "${1:-}" || return $?
  if [ ! -d "$_df_lsd" ]; then
    (umask 027 && mkdir -p "$_df_lsd") 2>/dev/null || return 4
  fi
  _df_la_t0=$(df_now) || return 4
  _df_la_retries=0
  _df_la_seen= # our clock when we started watching an ownerless lock directory
  while :; do
    _df_la_now=
    _df_lock_hook mkdir
    if mkdir "$_df_ld" 2>/dev/null; then
      _df_la_seen=
      _df_lock_claim && return 0
      _df_la_state=retry
    else
      _df_lock_hook list
      _df_lock_owners
      case $_df_lo_list in
        */"owner.$_df_lme"/*)
          # Our owner file is already there: the reply to an earlier attempt was lost (NFS),
          # or this process holds the lock. Rewrite it; it is ours if it is the only one.
          _df_la_seen=
          _df_lock_claim && return 0
          _df_la_state=retry
          ;;
        *)
          _df_lock_hook inspect
          _df_lock_inspect
          _df_la_state=$_df_li_state
          if [ "$_df_la_state" = free ]; then
            _df_la_seen=
            _df_la_state=retry # released between our mkdir and the inspection
          elif [ "$_df_li_files" = / ]; then
            # Ownerless: claim it once it is older than the grace by its mtime (inspect said
            # stale) or we have watched it ownerless for the grace; until then it belongs to
            # its creator, who is about to write its owner file.
            _df_la_now=$(df_now) || return 4
            [ -n "$_df_la_seen" ] || _df_la_seen=$_df_la_now
            if [ "$_df_la_state" = stale ] || [ $((_df_la_now - _df_la_seen)) -ge "$_df_lgrace" ]; then
              _df_la_seen=
              _df_lock_claim && return 0
              _df_la_state=retry
            else
              _df_la_state=ownerless
            fi
          else
            _df_la_seen=
            if [ "$_df_la_state" = stale ]; then
              _df_lock_break
              _df_la_state=retry
            fi
          fi
          ;;
      esac
    fi
    if [ "$_df_la_state" = retry ]; then
      _df_la_retries=$((_df_la_retries + 1))
      [ "$_df_la_retries" -gt 5 ] || continue
      # mkdir keeps failing with no lock in the way: the state directory is unusable.
      [ -d "$_df_ld" ] || [ -w "$_df_lsd" ] || return 4
    fi
    [ -n "$_df_la_now" ] || { _df_la_now=$(df_now) || return 4; }
    # An ownerless directory is watched for the grace period even after WAIT (bounded: then
    # it is claimed), so a lost mkdir reply is recovered also with WAIT 0.
    if [ "$_df_la_state" != ownerless ]; then
      [ $((_df_la_now - _df_la_t0)) -lt "$_df_la_wait" ] || return 3
    fi
    sleep 1
  done
}

df_lock_release() {
  _df_lock_paths "${1:-}" || return $?
  [ -f "$_df_ld/owner.$_df_lme" ] || return 1
  _df_lock_hook release
  rm -f "$_df_ld/owner.$_df_lme" || return 1
  rmdir "$_df_ld" 2>/dev/null
  return 0
}

df_lock_state() {
  _df_lock_paths "${1:-}" || return $?
  _df_lock_inspect
  if [ "$_df_li_state" = free ]; then
    printf 'free\n'
  else
    printf '%s %s %s\n' "$_df_li_state" "$_df_li_owner" "$_df_li_age"
  fi
  return 0
}

# --------------------------------------------------------------------------------------------
# Files, hashes, versions, JSON
# --------------------------------------------------------------------------------------------
df_atomic_write() {
  _df_aw_dest=${1:-}
  _df_aw_mode=${2:-}
  [ -n "$_df_aw_dest" ] || return 2
  case $_df_aw_mode in '' | *[!0-7]*) return 2 ;; esac
  [ -d "$_df_aw_dest" ] && return 1
  case $_df_aw_dest in
    */*) _df_aw_dir=${_df_aw_dest%/*} ;;
    *) _df_aw_dir=. ;;
  esac
  [ -n "$_df_aw_dir" ] || _df_aw_dir=/
  [ -d "$_df_aw_dir" ] || return 1
  _df_aw_base=${_df_aw_dest##*/}
  if _df_aw_tmp=$(mktemp "$_df_aw_dir/.$_df_aw_base.XXXXXX" 2>/dev/null); then
    :
  else
    # No mktemp: an exclusive create (noclobber) of a pid-based name, mode 0600.
    _df_aw_tmp=$_df_aw_dir/.$_df_aw_base.$$.tmp
    (umask 077 && set -C && : >"$_df_aw_tmp") 2>/dev/null || return 1
  fi
  if cat >"$_df_aw_tmp" && chmod "$_df_aw_mode" "$_df_aw_tmp" &&
    mv -f "$_df_aw_tmp" "$_df_aw_dest"; then
    return 0
  fi
  rm -f "$_df_aw_tmp"
  return 1
}

df_sha256() {
  [ -f "${1:-}" ] && [ -r "$1" ] || return 1
  # Hash stdin, so that file names with backslashes or newlines cannot change the output.
  if command -v sha256sum >/dev/null 2>&1; then
    _df_sum=$(sha256sum <"$1" 2>/dev/null) || return 1
  elif command -v shasum >/dev/null 2>&1; then
    _df_sum=$(shasum -a 256 <"$1" 2>/dev/null) || return 1
  else
    return 1
  fi
  _df_sum=${_df_sum%%[!0-9a-f]*}
  [ ${#_df_sum} -eq 64 ] || return 1
  printf '%s\n' "$_df_sum"
}

df_is_strict_vtag() {
  _df_t=${1:-}
  case $_df_t in v?*) _df_t=${_df_t#v} ;; *) return 1 ;; esac
  case $_df_t in *.*.*) ;; *) return 1 ;; esac
  _df_t1=${_df_t%%.*}
  _df_t=${_df_t#*.}
  _df_t2=${_df_t%%.*}
  _df_t3=${_df_t#*.}
  for _df_tp in "$_df_t1" "$_df_t2" "$_df_t3"; do
    case $_df_tp in '' | *[!0-9]*) return 1 ;; esac
  done
  return 0
}

# _df_numcmp A B: compare two digit strings of any length without arithmetic (so leading
# zeros never mean octal). Sets _df_nc to -1, 0 or 1.
_df_numcmp() {
  _df_na=$1
  _df_nb=$2
  while :; do case $_df_na in 0?*) _df_na=${_df_na#0} ;; *) break ;; esac; done
  while :; do case $_df_nb in 0?*) _df_nb=${_df_nb#0} ;; *) break ;; esac; done
  _df_nc=0
  if [ ${#_df_na} -ne ${#_df_nb} ]; then
    if [ ${#_df_na} -lt ${#_df_nb} ]; then _df_nc=-1; else _df_nc=1; fi
    return 0
  fi
  while [ -n "$_df_na" ]; do
    _df_da=${_df_na%"${_df_na#?}"}
    _df_db=${_df_nb%"${_df_nb#?}"}
    if [ "$_df_da" != "$_df_db" ]; then
      if [ "$_df_da" -lt "$_df_db" ]; then _df_nc=-1; else _df_nc=1; fi
      return 0
    fi
    _df_na=${_df_na#?}
    _df_nb=${_df_nb#?}
  done
  return 0
}

df_vercmp() {
  df_is_strict_vtag "${1:-}" && df_is_strict_vtag "${2:-}" || return 2
  _df_va=${1#v}.
  _df_vb=${2#v}.
  _df_nc=0
  while [ -n "$_df_va" ] && [ "$_df_nc" = 0 ]; do
    _df_numcmp "${_df_va%%.*}" "${_df_vb%%.*}"
    _df_va=${_df_va#*.}
    _df_vb=${_df_vb#*.}
  done
  printf '%s\n' "$_df_nc"
  return 0
}

df_json_str() {
  _df_js=${1-}
  printf '"'
  while [ -n "$_df_js" ]; do
    # Longest prefix without a character that needs escaping, printed in one go.
    _df_jp=${_df_js%%[\"\\[:cntrl:]]*}
    if [ -n "$_df_jp" ]; then
      printf '%s' "$_df_jp"
      _df_js=${_df_js#"$_df_jp"}
      continue
    fi
    _df_jr=${_df_js#?}
    _df_jc=${_df_js%"$_df_jr"}
    _df_js=$_df_jr
    case $_df_jc in
      '"') printf '\\"' ;;
      \\) printf '%s' "\\\\" ;;
      "$_df_nl") printf '\\n' ;;
      *)
        # Other control characters as \u00XX ("'c" is the character's code, POSIX printf).
        # DEL and C1 controls are legal in JSON; they are escaped too, which is still valid.
        printf '\\u%04x' "'$_df_jc"
        ;;
    esac
  done
  printf '"\n'
}

# --------------------------------------------------------------------------------------------
# df_timeout
# --------------------------------------------------------------------------------------------
df_timeout() {
  case ${1:-} in '' | *[!0-9]*) return 125 ;; esac
  _df_to_s=$1
  shift
  [ $# -gt 0 ] || return 125
  if [ "$_df_to_s" -eq 0 ]; then
    "$@"
    return
  fi
  # Both paths reap the command inside a throwaway subshell whose stderr is /dev/null: the
  # shell that waits for a process killed by a signal reports it ("Killed", "Terminated"),
  # and bash in posix mode prints that report later, at an unrelated point. The command's
  # own stderr travels on fd 8, which exists only in the subshell and is closed for CMD.
  _df_to_rc=0
  if [ -z "${DF_TIMEOUT_FALLBACK:-}" ] && command -v timeout >/dev/null 2>&1; then
    # The start time matters only to classify a rare exit 137 below: read it with builtins from
    # /proc/uptime (monotonic, no fork) where there is one; df_now (two subshells and a date)
    # only elsewhere. Every bounded call of a login paid about 1.5 ms for it before.
    _df_to_t0=
    if [ -r /proc/uptime ] && read -r _df_to_t0 _df_to_x </proc/uptime 2>/dev/null; then
      _df_to_t0=${_df_to_t0%%.*}
      _df_to_clk=uptime
    else
      _df_to_t0=$(df_now) || _df_to_t0=
      _df_to_clk=epoch
    fi
    # "exit $?" stops the subshell from exec'ing timeout(1) in its own place.
    # The reaping command carries NO redirection: when timeout(1) escalates to KILL it signals
    # its whole process group, itself included, and dash prints "Killed" from waitforjob while
    # the simple command's own redirections are still in force; with "2>&8" on it the report
    # reached the caller's stderr. A small sh hop moves CMD's stderr to fd 8 just before the
    # exec instead, so the report goes to this subshell's /dev/null.
    (
      timeout -k 2 "$_df_to_s" /bin/sh -c 'exec 2>&8 8>&- && exec "$@"' df_timeout "$@"
      exit $?
    ) 8>&2 2>/dev/null || _df_to_rc=$?
    if [ "$_df_to_rc" -eq 137 ] && [ -n "$_df_to_t0" ]; then
      # timeout(1) exits 128+9 when it had to escalate to KILL. Report that as a timeout
      # if the limit really passed (a command can also die of SIGKILL by itself).
      _df_to_t1=
      if [ "$_df_to_clk" = uptime ] && read -r _df_to_t1 _df_to_x </proc/uptime 2>/dev/null; then
        _df_to_t1=${_df_to_t1%%.*}
      else
        _df_to_t1=$(df_now) || _df_to_t1=$_df_to_t0
      fi
      case $_df_to_t1 in '' | *[!0-9]*) _df_to_t1=$_df_to_t0 ;; esac
      [ $((_df_to_t1 - _df_to_t0)) -lt "$_df_to_s" ] || _df_to_rc=124
    fi
    return "$_df_to_rc"
  fi
  (
    # Fallback. An asynchronous list gets /dev/null as stdin before its own redirections
    # are applied (dash), so the caller's stdin travels on fd 9, which exists only inside
    # the braces and is closed again for the command.
    { "$@" <&9 9<&- 2>&8 8>&- & } 9<&0
    _df_to_cpid=$!
    # The watchdog exits 1 if and only if it fired (sent TERM). Killed before its trap is
    # in place it exits 143, and through the trap it exits 0 or, during the 2 s grace, 1.
    # The trap kills "$!", the sleep in progress: the shell sets $! inside the statement
    # that forks, before a pending trap can run, so no TERM can leave the sleep orphaned
    # (a variable assigned after the fork could). ": &" first makes sure $! never names
    # the parent's command. fd 8 is closed so that the watchdog holds no caller pipe.
    # The trap uses KILL, not TERM: a TERM that reaches the freshly forked sleep before it
    # has reset the inherited trap handler and exec'd is swallowed as a pending trap flag,
    # which exec then discards, leaving the sleep orphaned. KILL cannot be caught.
    (
      _df_to_fired=0
      : &
      trap 'kill -KILL "$!" 2>/dev/null; exit "$_df_to_fired"' TERM
      sleep "$_df_to_s" &
      wait "$!"
      _df_to_fired=1
      kill -TERM "$_df_to_cpid" 2>/dev/null || exit 0
      sleep 2 &
      wait "$!"
      kill -KILL "$_df_to_cpid" 2>/dev/null
      exit 1
    ) </dev/null >/dev/null 2>&1 8>&- &
    _df_to_wpid=$!
    _df_to_rc=0
    wait "$_df_to_cpid" || _df_to_rc=$?
    kill -TERM "$_df_to_wpid" 2>/dev/null || :
    _df_to_wrc=0
    wait "$_df_to_wpid" || _df_to_wrc=$?
    [ "$_df_to_wrc" -ne 1 ] || exit 124
    exit "$_df_to_rc"
  ) 8>&2 2>/dev/null || _df_to_rc=$?
  return "$_df_to_rc"
}
