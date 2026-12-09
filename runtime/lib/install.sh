# shellcheck shell=sh
# shellcheck disable=SC2034,SC2154,SC2088  # shared df_*/opt_* globals (A4 libs + CLI); messages show a literal ~
# mu2edaq-bootstrap runtime/lib/install.sh: install sequence and lifecycle commands of
# mu2edaq-dotfiles (stream A4).
#
# Sourced by runtime/bin/mu2edaq-dotfiles only, after lib/common.sh (A0); never by a login
# shell. POSIX sh (dash, bash --posix). Contract: docs/INTERFACES.md sections 2 (layout), 3
# (stubs), 8 (commands, exit codes, install sequence), 9 (formats), 11 (trust), 12 (adoption)
# and 13 (ssh fragments).
#
# Exit codes: 0 ok, 1 drift or warnings, 2 usage, 3 lock busy, 4 precondition failed,
# 5 network, 6 trust/verification failed, 7 smoke test failed (nothing was activated).
#
# Install sequence (abort before step 8 leaves the account unchanged):
#   1 lock  2 resolve+verify tag  3 stage releases/<id>.tmp  4 render @ID@/@RT@/@HOME@, ssh fragments
#   5 MANIFEST + INSTALLED.*  6 smoke tests on this host  7 rename, back up, adopt
#   8 stubs/.gitconfig/.ssh/config atomically  9 swap current  10 trust, history, home-id, GC,
#   packages.
#
# Decisions taken here (see docs/rollout/handoff/A4.md):
#   - Content is staged from "git archive <verified commit>" (runtime home ssh keys config man
#     VERSION), never from a working tree, for tag installs; a tree (--source DIR without
#     --version) is a dev install. runtime/ becomes the top of the release, man/ its man/.
#   - The drivers carry only the release id (@ID@) and find the release as
#     $HOME/.mu2edaq/releases/<id>, so a home reached through another path on another host works
#     (contract 1.4). During the smoke tests releases/<id> is a temporary symlink to <id>.tmp, so
#     an @RT@ (the final path) resolves to the staged tree; it is removed before the rename. The
#     scratch HOME of the smoke tests has its own releases/<id> link to the stage.
#   - The smoke tests run in a scratch HOME (mktemp -d) holding the staged stubs and a
#     .mu2edaq/current link to the staged release, with env -i, stdin /dev/null and a timeout.
#   - Same version and commit installed with clean integrity: nothing is staged ("changed":
#     false), so a reinstall creates no release and no backup; the packages step still runs.
#   - --on-drift applies to managed files that were changed after an install. Files that were
#     never managed (legacy) are always backed up and replaced; their content is adopted.
#   - DF_TEST_KILL_AT=<checkpoint> makes the process SIGKILL itself at that checkpoint (tests of
#     interrupted installs). Checkpoints: lock verify stage render manifest smoke rename backup
#     adopt stubs stubs-mid swap swap-mid trust history homeid gc packages end.

df_prog=mu2edaq-dotfiles
df_nl='
'
df_tab=$(printf '\t')
df_stub_header='# Managed by mu2edaq-bootstrap (stub API 1). Do not edit: put changes in ~/.mu2edaq/local/'
# Repo/release home/ name : path relative to $HOME (INTERFACES 2, 9.2).
df_stub_map='bashrc:.bashrc bash_profile:.bash_profile bash_logout:.bash_logout profile:.profile cshrc:.cshrc login:.login logout:.logout gitconfig:.gitconfig ssh_config:.ssh/config'
# Legacy files classified through generated/legacy-fingerprints.tsv (INTERFACES 12).
df_legacy_names='.bashrc .bash_profile .bash_logout .aliases .profile'
df_installed_keys='VERSION COMMIT RELEASE_ID INSTALLED_AT INSTALLED_BY ACCOUNT HOST_CLASS STUB_API SIGNER_FPR DEPLOY_RUN'
if [ -x /bin/false ]; then df_false=/bin/false; else df_false=/usr/bin/false; fi

# Run-wide state (reset by df_state_reset).
df_state_reset() {
  df_json=0
  df_exit=0
  df_warnings=
  df_notes=
  df_error=
  df_tmp=
  df_lock_held=0
  df_smoke_link=
  df_stage_cleanup=
  df_result_fn=
  df_no_network=0
  case ${MU2EDAQ_DOTFILES_NO_NETWORK:-} in '' | 0) ;; *) df_no_network=1 ;; esac
}
df_state_reset

# ---------------------------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------------------------
df_say() { printf '%s: %s\n' "$df_prog" "$*" >&2; }
df_vsay() {
  [ -n "${DF_VERBOSE:-}" ] || return 0
  df_say "$@"
}
df_warn() {
  printf '%s: warning: %s\n' "$df_prog" "$*" >&2
  df_warnings=$df_warnings$*$df_nl
  [ "$df_exit" -ne 0 ] || df_exit=1
  return 0
}
df_note() {
  df_notes=$df_notes$*$df_nl
  df_say "$*"
}
# df_die CODE MSG: report, print the command's JSON result (--json) on fd 3, exit CODE. Never
# call it inside $(...).
df_die() {
  _df_dc=$1
  shift
  df_error=$*
  printf '%s: error: %s\n' "$df_prog" "$*" >&2
  if [ "$df_json" = 1 ] && [ -n "$df_result_fn" ]; then
    "$df_result_fn" "$_df_dc" >&3 2>/dev/null || :
  fi
  exit "$_df_dc"
}

# df_checkpoint NAME: test hook (DF_TEST_KILL_AT). SIGKILL leaves no chance for traps, like a
# power cut or "kill -9" would.
df_checkpoint() {
  [ "${DF_TEST_KILL_AT:-}" = "$1" ] || return 0
  kill -KILL $$
  sleep 5
}

df_cleanup() {
  if [ -n "$df_smoke_link" ] && [ -L "$df_smoke_link" ]; then rm -f "$df_smoke_link"; fi
  df_smoke_link=
  if [ -n "$df_stage_cleanup" ] && [ -d "$df_stage_cleanup" ]; then rm -rf "$df_stage_cleanup"; fi
  df_stage_cleanup=
  if [ -n "$df_tmp" ] && [ -d "$df_tmp" ]; then rm -rf "$df_tmp"; fi
  df_tmp=
  if [ "$df_lock_held" = 1 ]; then
    df_lock_release install >/dev/null 2>&1 || :
    df_lock_held=0
  fi
  return 0
}

df_traps() {
  trap 'df_cleanup' EXIT
  trap 'df_cleanup; trap - EXIT; exit 129' HUP
  trap 'df_cleanup; trap - EXIT; exit 130' INT
  trap 'df_cleanup; trap - EXIT; exit 143' TERM
}

# df_critical on|off: steps 7 to 9 are not interrupted by HUP, INT, QUIT or TERM (a dropped ssh
# session or "timeout -k" must not leave half-written stubs); KILL still works.
df_critical() {
  if [ "$1" = on ]; then
    trap '' HUP INT QUIT TERM
  else
    trap 'df_cleanup; trap - EXIT; exit 129' HUP
    trap 'df_cleanup; trap - EXIT; exit 130' INT
    trap - QUIT
    trap 'df_cleanup; trap - EXIT; exit 143' TERM
  fi
}

# ---------------------------------------------------------------------------------------------
# JSON helpers (strings always through df_json_str, lib/common.sh)
# ---------------------------------------------------------------------------------------------
# df_jsn VALUE: JSON string, or null for an empty VALUE.
df_jsn() {
  if [ -n "${1-}" ]; then df_json_str "$1"; else printf 'null\n'; fi
}
df_jbool() {
  if [ "${1:-0}" = 1 ]; then printf 'true\n'; else printf 'false\n'; fi
}
df_jnum() {
  case ${1:-} in '' | *[!0-9]*) printf 'null\n' ;; *) printf '%s\n' "$1" ;; esac
}
# df_jarr LIST: JSON array of the non-empty lines of LIST.
df_jarr() {
  _df_ja_out=
  _df_ja_rest=${1-}
  while [ -n "$_df_ja_rest" ]; do
    _df_ja_item=${_df_ja_rest%%"$df_nl"*}
    case $_df_ja_rest in
      *"$df_nl"*) _df_ja_rest=${_df_ja_rest#*"$df_nl"} ;;
      *) _df_ja_rest= ;;
    esac
    [ -n "$_df_ja_item" ] || continue
    _df_ja_out=$_df_ja_out${_df_ja_out:+,}$(df_json_str "$_df_ja_item")
  done
  printf '[%s]\n' "$_df_ja_out"
}

# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------
df_iso_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# df_utc_of EPOCH: compact UTC of an epoch (GNU date -d @E, BSD date -r E).
df_utc_of() {
  date -u -d "@$1" +%Y%m%dT%H%M%SZ 2>/dev/null || date -u -r "$1" +%Y%m%dT%H%M%SZ 2>/dev/null
}

# df_is_utc S: status 0 for a compact UTC stamp YYYYMMDDTHHMMSSZ.
df_is_utc() {
  case ${1:-} in
    [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) return 0 ;;
  esac
  return 1
}

# df_str_ge A B: status 0 if string A sorts at or after B (LC_ALL=C byte order).
df_str_ge() {
  [ "$(printf '%s\n%s\n' "$1" "$2" | LC_ALL=C sort | head -n 1)" = "$2" ]
}

# df_safe_path REL: status 0 if REL uses only the INTERFACES 0 charset and has no "..".
df_safe_path() {
  case ${1:-} in
    '' | /* | *[!A-Za-z0-9._/@+-]* | ..* | */../* | */..) return 1 ;;
  esac
  return 0
}

df_is_fpr() {
  case ${1:-} in *[!0-9A-F]* | '') return 1 ;; esac
  [ "${#1}" -eq 40 ]
}

# df_fpr_list FILE: the 40-hex fingerprints in FILE (comments and blanks skipped), upper case.
df_fpr_list() {
  [ -r "$1" ] || return 0
  while IFS= read -r _df_fl_l || [ -n "$_df_fl_l" ]; do
    _df_fl_l=${_df_fl_l%%#*}
    _df_fl_l=$(printf '%s' "$_df_fl_l" | tr -d ' \t\r' | tr 'abcdef' 'ABCDEF')
    df_is_fpr "$_df_fl_l" && printf '%s\n' "$_df_fl_l"
  done <"$1"
  return 0
}

df_sed_escape() {
  printf '%s\n' "$1" | sed -e 's/[\\|&]/\\&/g'
}

# df_render SRC DEST MODE: copy SRC to DEST replacing @ID@ (the release id), @RT@ (the absolute
# release directory) and @HOME@ (df_render_id, df_render_rt, df_render_home). The drivers use @ID@
# only; @RT@ and @HOME@ stay for other templates.
df_render() {
  sed -e "s|@ID@|${df_render_id_e:-}|g" -e "s|@RT@|$df_render_rt_e|g" \
    -e "s|@HOME@|$df_render_home_e|g" <"$1" >"$2" &&
    chmod "$3" "$2"
}

# df_git ARGS: git with an isolated configuration (DESIGN B.10), no prompts, no hooks, no
# optional locks (so read-only commands never rewrite the index).
_df_git_env() {
  unset DISPLAY GIT_SSH_COMMAND GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
    GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_NAMESPACE GIT_COMMON_DIR GIT_CEILING_DIRECTORIES
  GIT_CONFIG_GLOBAL=/dev/null
  GIT_CONFIG_NOSYSTEM=1
  GIT_TERMINAL_PROMPT=0
  GIT_ASKPASS=$df_false
  SSH_ASKPASS=$df_false
  GIT_OPTIONAL_LOCKS=0
  export GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM GIT_TERMINAL_PROMPT GIT_ASKPASS SSH_ASKPASS \
    GIT_OPTIONAL_LOCKS
}
df_git() {
  (
    _df_git_env
    exec git -c core.hooksPath=/dev/null -c advice.detachedHead=false "$@"
  )
}
# df_git_net SECS ARGS: the same, bounded by df_timeout (network operations).
df_git_net() {
  _df_gn_s=$1
  shift
  (
    _df_git_env
    df_timeout "$_df_gn_s" git -c core.hooksPath=/dev/null -c advice.detachedHead=false "$@"
  )
}

# df_swap_link TARGET LINK: point LINK at TARGET with one rename(2) of a new symlink (GNU
# "mv -T", BSD "mv -h"). Status 1 if LINK is a real directory or no atomic rename is available.
df_swap_link() {
  if [ -d "$2" ] && [ ! -L "$2" ]; then return 1; fi
  _df_sl_tmp=$2.tmp.$$
  rm -f "$_df_sl_tmp"
  ln -s "$1" "$_df_sl_tmp" || return 1
  if mv -T "$_df_sl_tmp" "$2" 2>/dev/null || mv -h "$_df_sl_tmp" "$2" 2>/dev/null; then
    [ "$(readlink "$2" 2>/dev/null)" = "$1" ] && return 0
  fi
  rm -f "$_df_sl_tmp"
  return 1
}

# df_hash_tool: pick sha256sum or shasum once (df_sha256 does the same per file).
df_hash_tool() {
  if command -v sha256sum >/dev/null 2>&1; then
    df_hasher=sha256sum
  elif command -v shasum >/dev/null 2>&1; then
    df_hasher='shasum -a 256'
  else
    return 1
  fi
}

# df_hash_list DIR LISTFILE: "<sha256>  <rel>" for every rel path in LISTFILE (relative to
# DIR, INTERFACES 0 charset) that is a readable file. Missing files are left out.
df_hash_list() {
  [ -s "$2" ] || return 0
  # shellcheck disable=SC2086  # df_hasher is "sha256sum" or "shasum -a 256"
  (cd "$1" && xargs $df_hasher <"$2" 2>/dev/null) |
    awk 'length($1) == 64 { sub(/^\*/, "", $2); print $1 "  " $2 }'
  return 0
}

# ---------------------------------------------------------------------------------------------
# Home, account, host
# ---------------------------------------------------------------------------------------------
# df_setup_home DIR|"" [describe]: validate the target home and set df_h (physical path) and
# the layout variables. With --home DIR different from the real $HOME, HOME itself is redirected
# (and the XDG and tool variables that could point into the real home are unset), so nothing this
# process starts can touch the real home.
# A home that is not a directory, or that the account cannot enter (the MC-1 provisioning bug:
# root:root 0750), is a precondition failure (exit 4, nothing created) for every command, except
# with "describe" (status only, INTERFACES 9.4): then df_home_missing=1 (not a directory; df_h is
# the path as given) or df_home_noenter=1 (df_h is the physical parent plus the last component), so
# status can describe the home instead of dying.
df_setup_home() {
  df_real_home=${HOME:-}
  df_home_given=0
  df_home_missing=0
  df_home_noenter=0
  if [ -n "${1:-}" ]; then
    df_home_given=1
    _df_sh_h=$1
  else
    _df_sh_h=${HOME:-}
  fi
  [ -n "$_df_sh_h" ] || df_die 4 "HOME is not set"
  case $_df_sh_h in /*) ;; *) df_die 2 "--home must be an absolute path: $_df_sh_h" ;; esac
  if [ -d "$_df_sh_h" ]; then
    if df_h=$(cd -P "$_df_sh_h" 2>/dev/null && pwd -P); then
      :
    elif [ "${2:-}" = describe ]; then
      df_home_noenter=1
      _df_sh_n=${_df_sh_h%/}
      _df_sh_p=${_df_sh_n%/*}
      df_h=$(cd -P "${_df_sh_p:-/}" 2>/dev/null && pwd -P) || df_h=
      if [ -n "$df_h" ]; then df_h=${df_h%/}/${_df_sh_n##*/}; else df_h=$_df_sh_n; fi
    else
      df_die 4 "cannot enter $_df_sh_h"
    fi
  elif [ "${2:-}" = describe ]; then
    df_home_missing=1
    df_h=$_df_sh_h
  else
    df_die 4 "home directory does not exist: $_df_sh_h"
  fi
  case $df_h in
    *[!A-Za-z0-9._/@+-]*) df_die 4 "home path has characters outside [A-Za-z0-9._/@+-]: $df_h" ;;
  esac
  df_real_home_p=
  if [ -n "$df_real_home" ] && [ -d "$df_real_home" ]; then
    df_real_home_p=$(cd -P "$df_real_home" 2>/dev/null && pwd -P) || df_real_home_p=
  fi
  df_is_real_home=0
  [ "$df_h" = "$df_real_home_p" ] && df_is_real_home=1
  { [ "$df_home_missing" = 1 ] || [ "$df_home_noenter" = 1 ]; } && [ "$_df_sh_h" = "$df_real_home" ] &&
    df_is_real_home=1
  if [ "$df_home_given" = 1 ] && [ "$df_is_real_home" = 0 ]; then
    unset XDG_CONFIG_HOME XDG_CACHE_HOME XDG_DATA_HOME XDG_STATE_HOME GNUPGHOME PYTHONUSERBASE \
      ZDOTDIR UV_CACHE_DIR UV_TOOL_DIR UV_TOOL_BIN_DIR UV_PYTHON_INSTALL_DIR CARGO_HOME \
      RUSTUP_HOME GH_CONFIG_DIR VAULT_CONFIG_PATH KRB5_CONFIG_DIR
  fi
  HOME=$df_h
  export HOME
  DF_HOME=$df_h
  DF_STATE_DIR=$df_h/.mu2edaq/state
  df_mu=$df_h/.mu2edaq
  df_state=$df_mu/state
  df_rel=$df_mu/releases
  df_cur=$df_mu/current
  df_bk=$df_mu/backups
  df_localdir=$df_mu/local
  df_clone_def=$df_mu/bootstrap
}

df_setup_identity() {
  df_account=$(id -un 2>/dev/null) || df_account=
  [ -n "$df_account" ] || df_account=${USER:-${LOGNAME:-${df_h##*/}}}
  case $df_account in *[!A-Za-z0-9._-]* | '') df_account=unknown ;; esac
  df_uid=$(id -u 2>/dev/null) || df_uid=
  df_short=$(df_short_host) || df_short=unknown
  case $df_short in *[!A-Za-z0-9._-]* | '') df_short=unknown ;; esac
  df_person=${MU2EDAQ_PERSON:-}
  case $df_person in [a-z]*) ;; *) df_person= ;; esac
  case $df_person in *[!a-z0-9._-]*) df_person= ;; esac
  df_who=${df_person:-unknown}
}

# df_mkdir_mode DIR MODE: create DIR with MODE (0700, 0750 or 0755). An existing DIR is never
# widened: it only loses the group/other bits that MODE does not have (shifter-tools already
# uses ~/.mu2edaq, and a stricter mode chosen by the account stays).
df_mkdir_mode() {
  if [ ! -d "$1" ]; then
    mkdir -p "$1" && chmod "$2" "$1"
    return
  fi
  case $2 in
    700) chmod go-rwx "$1" 2>/dev/null || : ;;
    750) chmod g-w,o-rwx "$1" 2>/dev/null || : ;;
    *) chmod go-w "$1" 2>/dev/null || : ;;
  esac
  return 0
}

df_tmp_make() {
  [ -n "$df_tmp" ] && [ -d "$df_tmp" ] && return 0
  df_tmp=$(mktemp -d "${TMPDIR:-/tmp}/mu2edaq-dotfiles.XXXXXX" 2>/dev/null) ||
    df_die 4 "cannot create a temporary directory in ${TMPDIR:-/tmp}"
}

# df_confirm QUESTION: --yes, else ask on the terminal; status 0 to proceed.
df_confirm() {
  [ "${opt_yes:-0}" = 1 ] && return 0
  if [ -t 0 ] && [ -t 2 ]; then
    printf '%s: %s [y/N] ' "$df_prog" "$1" >&2
    _df_cf_a=
    read -r _df_cf_a || _df_cf_a=
    case $_df_cf_a in y | Y | yes | YES) return 0 ;; esac
    df_die 1 "not confirmed"
  fi
  df_die 2 "$1: add --yes when not running on a terminal"
}

# ---------------------------------------------------------------------------------------------
# Installed state
# ---------------------------------------------------------------------------------------------
# df_installed_read FILE: set df_iv_<KEY> from an INSTALLED.sh (parsed, never sourced).
df_installed_read() {
  for _df_ir_k in $df_installed_keys; do eval "df_iv_$_df_ir_k="; done
  [ -r "${1:-}" ] || return 1
  while IFS= read -r _df_ir_l || [ -n "$_df_ir_l" ]; do
    case $_df_ir_l in
      MU2EDAQ_DF_*=\'*\')
        _df_ir_k=${_df_ir_l%%=*}
        _df_ir_k=${_df_ir_k#MU2EDAQ_DF_}
        _df_ir_v=${_df_ir_l#*=\'}
        _df_ir_v=${_df_ir_v%\'}
        case " $df_installed_keys " in *" $_df_ir_k "*) eval "df_iv_$_df_ir_k=\$_df_ir_v" ;; esac
        ;;
    esac
  done <"$1"
  return 0
}

# df_current_state: df_cur_id, df_cur_dir (physical), df_cur_ok (1: MANIFEST and INSTALLED.sh
# present), df_cur_dangling (1: current exists as a link but does not resolve).
df_current_state() {
  df_cur_id=
  df_cur_dir=
  df_cur_ok=0
  df_cur_dangling=0
  if [ -L "$df_cur" ] || [ -e "$df_cur" ]; then
    if [ -d "$df_cur" ]; then
      df_cur_dir=$(cd -P "$df_cur" 2>/dev/null && pwd -P) || df_cur_dir=
      df_cur_id=${df_cur_dir##*/}
      if [ -f "$df_cur_dir/MANIFEST" ] && [ -f "$df_cur_dir/INSTALLED.sh" ]; then df_cur_ok=1; fi
    else
      df_cur_dangling=1
    fi
  fi
}

# df_release_complete DIR: status 0 if DIR looks like an activated release.
df_release_complete() {
  [ -d "$1" ] && [ ! -L "$1" ] && [ -f "$1/MANIFEST" ] && [ -f "$1/INSTALLED.sh" ]
}

# df_manifest_hash MANIFEST REL: print the hash MANIFEST lists for REL.
df_manifest_hash() {
  [ -r "$1" ] || return 1
  awk -v p="$2" '$2 == p { print $1; found = 1; exit } END { exit !found }' "$1"
}

# ---------------------------------------------------------------------------------------------
# Host class and ssh fragments (INTERFACES 13)
# ---------------------------------------------------------------------------------------------
# df_host_class TSV SHORTHOST [CLASS]: set df_hc_class and df_hc_ssh. Without CLASS the first
# pattern matching SHORTHOST wins. With CLASS, the first row of that class whose pattern matches
# SHORTHOST gives the ssh class (a rule can carry its own: mu2egateway* is class gateway, ssh class
# mc2), else the first row of that class (which carries ssh_class[CLASS], render-config.py).
df_host_class() {
  df_hc_class=
  df_hc_ssh=
  _df_hc_fs=
  [ -r "$1" ] || return 1
  while IFS=$df_tab read -r _df_hc_p _df_hc_c _df_hc_s _df_hc_rest || [ -n "$_df_hc_p" ]; do
    [ -n "$_df_hc_p" ] || continue
    if [ -n "${3:-}" ]; then
      [ "$_df_hc_c" = "$3" ] || continue
      [ -n "$_df_hc_fs" ] || _df_hc_fs=${_df_hc_s:--}
    fi
    # shellcheck disable=SC2254  # the TSV holds glob patterns on purpose
    case $2 in $_df_hc_p) ;; *) continue ;; esac
    df_hc_class=$_df_hc_c
    df_hc_ssh=${_df_hc_s:-$_df_hc_c}
    [ "$df_hc_ssh" = - ] && df_hc_ssh=$_df_hc_c
    return 0
  done <"$1"
  [ -n "$_df_hc_fs" ] || return 1
  df_hc_class=$3
  df_hc_ssh=$_df_hc_fs
  [ "$df_hc_ssh" = - ] && df_hc_ssh=$3
  return 0
}

# df_ssh_fragments TSV SSHCLASS: print the fragment names (one per line) of SSHCLASS. Status 1
# when the table is missing, 2 when it has no row for SSHCLASS.
df_ssh_fragments() {
  [ -r "$1" ] || return 1
  while IFS=$df_tab read -r _df_sf_c _df_sf_l _df_sf_rest || [ -n "$_df_sf_c" ]; do
    [ "$_df_sf_c" = "$2" ] || continue
    [ "$_df_sf_l" = - ] && return 0
    printf '%s\n' "$_df_sf_l" | tr ',' '\n' | sed -e 's/[[:space:]]//g' -e 's/\.conf$//' | sed '/^$/d'
    return 0
  done <"$1"
  return 2
}

# df_ssh_expect CONFIG TSV CLASS...: check "ssh -G -T -F CONFIG <dest> true" against the rows of
# generated/ssh-expectations.tsv (A6: "sshclass<TAB>dest<TAB>keyword<TAB>value") whose class is
# one of CLASS..., running ssh -G once per dest. A6 hand-off 1.2: yes/no also match true/false;
# "proxyjump none" means neither a proxyjump nor a proxycommand line; a keyword that ssh -G does
# not print is unknown to this OpenSSH build and is skipped. -T and the trailing command keep
# OpenSSH >= 9.9 from writing "Pseudo-terminal will not be allocated ..." on stderr.
# Sets df_sx_dests (dests checked, one per line), df_sx_checked (rows compared; skipped keywords
# are not counted) and df_sx_failed (rows; every row of a dest whose ssh -G failed counts as
# checked and failed) and df_sx_fail, lines "dest<TAB>keyword<TAB>expected<TAB>actual" (keyword
# "ssh-G" for an ssh -G that exited non-zero or wrote to stderr: actual is "exit N: <first stderr
# line>"). Status 1 without ssh or TSV.
df_ssh_expect() {
  df_sx_dests=
  df_sx_checked=0
  df_sx_failed=0
  df_sx_fail=
  _df_sx_cfg=$1
  _df_sx_tsv=$2
  shift 2
  [ -r "$_df_sx_tsv" ] || return 1
  command -v ssh >/dev/null 2>&1 || return 1
  _df_sx_rows=$df_tmp/sshx.rows
  # A dest becomes an ssh argument: it must start with a letter or digit (never an option).
  LC_ALL=C awk -F '\t' -v classes=" $* " 'NF >= 4 && $1 != "" && index(classes, " " $1 " ") &&
    $2 ~ /^[A-Za-z0-9][A-Za-z0-9._@-]*$/ && $3 ~ /^[a-z]+$/ { print $2 "\t" $3 "\t" $4 }' \
    "$_df_sx_tsv" >"$_df_sx_rows" || return 1
  df_sx_dests=$(awk -F '\t' '!seen[$1]++ { print $1 }' "$_df_sx_rows")
  for _df_sx_d in $df_sx_dests; do
    _df_sx_rc=0
    df_timeout 15 ssh -G -T -F "$_df_sx_cfg" "$_df_sx_d" true </dev/null >"$df_tmp/sshx.out" \
      2>"$df_tmp/sshx.err" 3>&- || _df_sx_rc=$?
    if [ "$_df_sx_rc" -ne 0 ] || [ -s "$df_tmp/sshx.err" ]; then
      _df_sx_n=$(awk -F '\t' -v d="$_df_sx_d" '$1 == d { n++ } END { print n + 0 }' "$_df_sx_rows")
      df_sx_checked=$((df_sx_checked + _df_sx_n))
      df_sx_failed=$((df_sx_failed + _df_sx_n))
      _df_sx_e=$(head -n 1 "$df_tmp/sshx.err" 2>/dev/null | tr '\t' ' ')
      df_sx_fail="$df_sx_fail$_df_sx_d${df_tab}ssh-G${df_tab}exit 0, empty stderr${df_tab}exit $_df_sx_rc${_df_sx_e:+: $_df_sx_e}$df_nl"
      continue
    fi
    # One line per failing row ("F<TAB>dest<TAB>keyword<TAB>expected<TAB>actual"), then
    # "N<TAB><rows compared>".
    _df_sx_res=$(LC_ALL=C awk -v d="$_df_sx_d" '
      FILENAME == ARGV[1] {
        sp = index($0, " ")
        if (sp == 0) { k = $0; v = "" } else { k = substr($0, 1, sp - 1); v = substr($0, sp + 1) }
        if (!(k in got)) got[k] = v
        next
      }
      {
        split($0, f, "\t")
        if (f[1] != d) next
        key = f[2]; want = f[3]
        if (key == "proxyjump") {
          n++
          have = ("proxyjump" in got) ? got["proxyjump"] : "none"
          if (want == "none" && ("proxycommand" in got)) print "F\t" d "\t" key "\t" want "\tproxycommand " got["proxycommand"]
          else if (have != want) print "F\t" d "\t" key "\t" want "\t" have
          next
        }
        if (!(key in got)) next
        n++
        have = got[key]
        if (have == "true") have = "yes"
        else if (have == "false") have = "no"
        if (have != want) print "F\t" d "\t" key "\t" want "\t" got[key]
      }
      END { print "N\t" n + 0 }' "$df_tmp/sshx.out" "$_df_sx_rows")
    _df_sx_n=$(printf '%s\n' "$_df_sx_res" | awk -F '\t' '$1 == "N" { print $2 }')
    df_sx_checked=$((df_sx_checked + ${_df_sx_n:-0}))
    _df_sx_bad=$(printf '%s\n' "$_df_sx_res" | awk '/^F\t/ { print substr($0, 3) }')
    if [ -n "$_df_sx_bad" ]; then
      df_sx_fail=$df_sx_fail$_df_sx_bad$df_nl
      df_sx_failed=$((df_sx_failed + $(printf '%s\n' "$_df_sx_bad" | wc -l)))
    fi
  done
  return 0
}

# ---------------------------------------------------------------------------------------------
# Step 2: source and trust
# ---------------------------------------------------------------------------------------------
# df_candidates CLONE [ABOVE]: the strict vX.Y.Z tags of CLONE that are annotated (a lightweight
# tag can never verify) and newer than ABOVE (a strict tag; empty: all), newest first, at most
# 3: the candidates mu2edaq-update-check considers, so a stray tag cannot hide the newest
# valid release.
df_candidates() {
  _df_cd_all=
  for _df_cd_t in $(df_git -C "$1" tag -l 'v*' 2>/dev/null); do
    df_is_strict_vtag "$_df_cd_t" || continue
    if [ -n "${2:-}" ] && [ "$(df_vercmp "$_df_cd_t" "$2")" != 1 ]; then continue; fi
    [ "$(df_git -C "$1" cat-file -t "refs/tags/$_df_cd_t" 2>/dev/null)" = tag ] || continue
    _df_cd_all="$_df_cd_all${_df_cd_t#v}$df_nl"
  done
  printf '%s' "$_df_cd_all" | LC_ALL=C sort -t . -k1,1nr -k2,2nr -k3,3nr | head -n 3 | sed 's/^/v/'
}

# df_pick_verified CLONE [ABOVE]: df_version = the first candidate (df_candidates) that
# verifies (df_verify_try; df_signer, df_commit, df_tagobj set). Status 1 without a candidate;
# when none verifies, the newest candidate's failure in df_vf_err and its status (6 or 4).
df_pick_verified() {
  df_version=
  _df_pv_first=
  _df_pv_err=
  for _df_pv_t in $(df_candidates "$1" "${2:-}"); do
    _df_pv_rc=0
    df_verify_try "$1" "$_df_pv_t" || _df_pv_rc=$?
    if [ "$_df_pv_rc" -eq 0 ]; then
      df_version=$_df_pv_t
      return 0
    fi
    df_say "skipping $_df_pv_t: $df_vf_err"
    if [ -z "$_df_pv_first" ]; then
      _df_pv_first=$_df_pv_rc
      _df_pv_err=$df_vf_err
    fi
  done
  [ -n "$_df_pv_first" ] || return 1
  df_vf_err=$_df_pv_err
  return "$_df_pv_first"
}

# df_build_pinned: write $df_tmp/pinned.fpr (INTERFACES 11): state/trust-pinned plus every
# --trust-fingerprint. Nothing else: a signed (--version) install verifies the tag in a clone,
# which holds the candidate, so a list read from it (--source DIR/config/release-signers.fpr)
# would let the candidate choose its own trust (INTERFACES 17.1 OD-1). A first install needs
# --trust-fingerprint; deploy passes its checkout's list that way. Sets df_pinned_from.
df_build_pinned() {
  df_pinned=$df_tmp/pinned.fpr
  : >"$df_pinned"
  df_pinned_from=
  if [ -r "$df_state/trust-pinned/signers.fpr" ]; then
    df_fpr_list "$df_state/trust-pinned/signers.fpr" >>"$df_pinned"
    df_pinned_from=state/trust-pinned
  fi
  if [ -n "${opt_fprs:-}" ]; then
    printf '%s' "$opt_fprs" >>"$df_pinned"
    df_pinned_from=${df_pinned_from:+$df_pinned_from+}--trust-fingerprint
  fi
  sort -u "$df_pinned" -o "$df_pinned"
  [ -s "$df_pinned" ]
}

# df_verify_try CLONE TAG: verify TAG with the verifier of the running runtime
# ($RT/libexec/mu2edaq-verify-tag, A5). On success sets df_signer, df_commit and df_tagobj to
# what the verifier verified (the install archives exactly that commit: a concurrent "update"
# or deploy transport may force-fetch the tag ref meanwhile) and returns 0. Otherwise sets
# df_vf_err and returns 6 for a trust failure or 4 for an environment failure (timeout, no gpg,
# clone, pinned list, tag or commit: contract 1.4, OD-4).
df_verify_try() {
  _df_vf_clone=$1
  _df_vf_tag=$2
  df_vf_err=
  _df_vf_bin=$df_rt/libexec/mu2edaq-verify-tag
  if [ ! -f "$_df_vf_bin" ]; then
    df_vf_err="verifier missing: $_df_vf_bin"
    return 4
  fi
  if ! command -v gpg >/dev/null 2>&1; then
    df_vf_err="gpg is missing: signed tags cannot be verified"
    return 4
  fi
  if ! df_build_pinned; then
    df_vf_err="no pinned release signers: a first install needs --trust-fingerprint FPR"
    return 6
  fi
  set -- "$_df_vf_clone" "$_df_vf_tag" --pinned "$df_pinned"
  for _df_vf_k in "$df_cur/trust/release-signers.asc" "$df_state/trust-pinned/release-signers.asc"; do
    [ -r "$_df_vf_k" ] && set -- "$@" --keys "$_df_vf_k"
  done
  if df_git -C "$_df_vf_clone" cat-file -e "$_df_vf_tag^{commit}:keys/release-signers.asc" 2>/dev/null; then
    df_git -C "$_df_vf_clone" show "$_df_vf_tag^{commit}:keys/release-signers.asc" \
      >"$df_tmp/candidate-signers.asc" 2>/dev/null &&
      set -- "$@" --keys "$df_tmp/candidate-signers.asc"
  fi
  df_say "verifying $_df_vf_tag"
  _df_vf_home=$df_h
  if [ "${opt_dry_run:-0}" = 1 ]; then
    # Dry runs write nothing into the home: the verifier's keyring lives in the temp dir.
    _df_vf_home=$df_tmp/verify-home
    mkdir -p "$_df_vf_home/.mu2edaq"
  fi
  _df_vf_rc=0
  # env: an assignment in front of a shell function (df_timeout) need not reach its children.
  _df_vf_out=$(df_timeout 180 env HOME="$_df_vf_home" /bin/sh "$_df_vf_bin" "$@" </dev/null 3>&-) ||
    _df_vf_rc=$?
  _df_vf_line=${_df_vf_out%%"$df_nl"*}
  case $_df_vf_rc:$_df_vf_line in
    0:'ok '*)
      IFS=' ' read -r _df_vf_f _df_vf_o _df_vf_c _df_vf_x <<EOF
${_df_vf_line#ok }
EOF
      df_signer=$(printf '%s' "$_df_vf_f" | tr 'abcdef' 'ABCDEF')
      if ! df_is_fpr "$df_signer"; then
        df_vf_err="verifier printed no fingerprint: $_df_vf_line"
        return 6
      fi
      if ! grep -qx "$df_signer" "$df_pinned"; then
        df_vf_err="signer $df_signer is not pinned"
        return 6
      fi
      if ! printf '%s\n' "$_df_vf_o" | grep -Eqx '[0-9a-f]{40}([0-9a-f]{24})?' ||
        ! printf '%s\n' "$_df_vf_c" | grep -Eqx '[0-9a-f]{40}([0-9a-f]{24})?'; then
        df_vf_err="verifier did not name the verified tag object and commit: $_df_vf_line"
        return 6
      fi
      df_tagobj=$_df_vf_o
      df_commit=$_df_vf_c
      ;;
    6:'reject '*)
      df_vf_err="tag $_df_vf_tag rejected: ${_df_vf_line#reject }"
      return 6
      ;;
    4:'reject '*)
      df_vf_err="cannot verify $_df_vf_tag: ${_df_vf_line#reject } (an environment failure, not a rejection)"
      return 4
      ;;
    124:*)
      df_vf_err="verification of $_df_vf_tag timed out after 180 s"
      return 4
      ;;
    *)
      df_vf_err="verification of $_df_vf_tag failed (verifier exit $_df_vf_rc): ${_df_vf_line:-no output}"
      return 6
      ;;
  esac
  df_verified=1
  df_say "$_df_vf_tag verified (signer $df_signer)"
  return 0
}

# df_verify CLONE TAG: df_verify_try or die with its status (6 trust, 4 environment).
df_verify() {
  _df_vy_rc=0
  df_verify_try "$1" "$2" || _df_vy_rc=$?
  [ "$_df_vy_rc" -eq 0 ] || df_die "$_df_vy_rc" "$df_vf_err"
}

# df_verify_unmoved CLONE TAG: after the release was taken from df_commit, refs/tags/TAG must
# still name the verified tag object; a tag that moved during the verification (another
# process force-fetched a replaced tag) stops the install (exit 6).
df_verify_unmoved() {
  _df_vu=$(df_git -C "$1" rev-parse -q --verify "refs/tags/$2" 2>/dev/null) || _df_vu=
  [ "$_df_vu" = "$df_tagobj" ] ||
    df_die 6 "refs/tags/$2 changed during the verification (${df_tagobj:-?} -> ${_df_vu:-none}): nothing installed"
}

# df_extract_commit CLONE COMMIT DEST: unpack the release paths of COMMIT into DEST.
df_extract_commit() {
  mkdir -p "$3" || return 1
  set -- "$1" "$2" "$3"
  _df_ex_paths=
  for _df_ex_p in $(df_git -C "$1" ls-tree --name-only "$2" 2>/dev/null); do
    case $_df_ex_p in runtime | home | ssh | keys | config | man | VERSION) _df_ex_paths="$_df_ex_paths $_df_ex_p" ;; esac
  done
  case $_df_ex_paths in *runtime*) ;; *) return 1 ;; esac
  # shellcheck disable=SC2086  # a word list of fixed names
  df_git -C "$1" archive --format=tar "$2" -- $_df_ex_paths >"$df_tmp/src.tar" 2>/dev/null || return 1
  tar -xf "$df_tmp/src.tar" -C "$3" || return 1
  rm -f "$df_tmp/src.tar"
}

# df_tree_hash DIR: 7 hex digits identifying a plain tree (no git): sha256 of its file list
# with hashes.
df_tree_hash() {
  (cd "$1" && find runtime home ssh -type f 2>/dev/null | LC_ALL=C sort) >"$df_tmp/tree.list"
  df_hash_list "$1" "$df_tmp/tree.list" >"$df_tmp/tree.sums"
  _df_th=$(df_sha256 "$df_tmp/tree.sums") || _df_th=0000000
  printf '%s\n' "$_df_th" | cut -c1-7
}

# df_resolve_source: step 2. Sets df_src, df_version, df_commit, df_signer, df_verified,
# df_id_prefix, df_clone (empty for a plain tree).
df_resolve_source() {
  df_src=
  df_version=
  df_commit=
  df_signer=
  df_verified=0
  df_clone=
  if [ -n "${opt_source:-}" ] && [ -z "${opt_version:-}" ]; then
    # A tree: a dev install (or a dry run of a staged payload).
    [ -d "$opt_source/runtime" ] || df_die 4 "--source $opt_source has no runtime/ directory"
    if [ "${opt_dry_run:-0}" != 1 ]; then
      [ "${opt_allow_dev:-0}" = 1 ] ||
        df_die 6 "--source without --version is an unsigned dev install: add --allow-unsigned-dev"
      if [ "$df_is_real_home" = 1 ] && [ "${opt_yes:-0}" != 1 ]; then
        df_die 2 "refusing an unsigned dev install into the real HOME ($df_h) without --yes"
      fi
    fi
    _df_rs_sha=
    if command -v git >/dev/null 2>&1 &&
      _df_rs_head=$(df_git -C "$opt_source" rev-parse -q --verify HEAD 2>/dev/null); then
      _df_rs_sha=$(printf '%s' "$_df_rs_head" | cut -c1-7)
      df_commit=$_df_rs_head
    else
      _df_rs_sha=$(df_tree_hash "$opt_source")
    fi
    df_src=$opt_source
    df_version=dev-$_df_rs_sha
    df_id_prefix=$df_version
    return 0
  fi
  command -v git >/dev/null 2>&1 || df_die 4 "git is missing"
  if [ -n "${opt_source:-}" ]; then
    df_clone=$opt_source
  else
    df_clone=$df_clone_def
  fi
  df_git -C "$df_clone" rev-parse -q --git-dir >/dev/null 2>&1 ||
    df_die 4 "no git clone at $df_clone (clone missing: run mu2edaq-dotfiles repair, or use --source)"
  df_picked=0
  if [ -n "${opt_version:-}" ]; then
    df_version=$opt_version
  else
    # No --version: the newest annotated release tag that verifies (not merely the highest name).
    _df_rs_rc=0
    df_pick_verified "$df_clone" || _df_rs_rc=$?
    case $_df_rs_rc in
      0) df_picked=1 ;;
      1) df_die 4 "no annotated vX.Y.Z tag in $df_clone" ;;
      *) df_die "$_df_rs_rc" "$df_vf_err" ;;
    esac
  fi
  if ! df_git -C "$df_clone" rev-parse -q --verify "refs/tags/$df_version" >/dev/null 2>&1; then
    if [ "$df_no_network" = 1 ]; then
      df_die 4 "tag $df_version is not in $df_clone (and --no-network)"
    fi
    df_say "fetching $df_version"
    df_git_net 120 -C "$df_clone" fetch -q --no-recurse-submodules origin \
      "+refs/tags/$df_version:refs/tags/$df_version" </dev/null 3>&- ||
      df_die 5 "cannot fetch $df_version from the clone's origin"
  fi
  df_installed_read "$df_cur/INSTALLED.sh" || :
  if df_is_strict_vtag "${df_iv_VERSION:-}" && [ "${opt_allow_downgrade:-0}" != 1 ] &&
    [ "$(df_vercmp "$df_version" "$df_iv_VERSION")" = -1 ]; then
    df_die 4 "refusing a downgrade from $df_iv_VERSION to $df_version (use rollback, or --allow-downgrade)"
  fi
  [ "$df_picked" = 1 ] || df_verify "$df_clone" "$df_version"
  df_extract_commit "$df_clone" "$df_commit" "$df_tmp/src" || df_die 4 "cannot unpack $df_version from $df_clone"
  df_verify_unmoved "$df_clone" "$df_version"
  df_src=$df_tmp/src
  _df_rs_v=$(cat "$df_src/VERSION" 2>/dev/null) || _df_rs_v=
  _df_rs_v=${_df_rs_v%%[[:space:]]*}
  [ "v$_df_rs_v" = "$df_version" ] || df_die 6 "VERSION file ($_df_rs_v) does not match $df_version"
  df_id_prefix=$df_version
}

# ---------------------------------------------------------------------------------------------
# Steps 3 to 5: stage, render, MANIFEST, INSTALLED.*
# ---------------------------------------------------------------------------------------------
# df_new_release_id: df_id = <prefix>-<UTC> that exists neither as a release nor as a stage.
df_new_release_id() {
  _df_ni_n=0
  while :; do
    df_now_utc=$(df_utc)
    df_id=$df_id_prefix-$df_now_utc
    if [ ! -e "$df_stage_root/$df_id" ] && [ ! -e "$df_stage_root/$df_id.tmp" ] &&
      [ ! -L "$df_stage_root/$df_id" ]; then
      # INSTALLED_AT is the moment of the release id: YYYYMMDDTHHMMSSZ -> YYYY-MM-DDTHH:MM:SSZ.
      df_now_iso=$(printf '%s\n' "$df_now_utc" |
        sed 's/^\(....\)\(..\)\(..\)T\(..\)\(..\)\(..\)Z$/\1-\2-\3T\4:\5:\6Z/')
      return 0
    fi
    _df_ni_n=$((_df_ni_n + 1))
    [ "$_df_ni_n" -lt 4 ] || df_die 4 "cannot find a free release id under $df_stage_root"
    sleep 1
  done
}

_df_is_junk() {
  case ${1##*/} in
    .DS_Store | __pycache__ | .git | .gitkeep | .gitignore | .#* | *~ | *.pyc | *.pyo | *.swp | *.swo | *.orig | *.rej) return 0 ;;
  esac
  return 1
}

# df_stage_dir SRCDIR DEST LABEL: copy the files under SRCDIR into DEST (created if needed) with
# one tar pipeline; files keep only their executable bit (0755 or 0644), directories are 0755.
# Editor debris is skipped; a path outside the INTERFACES 0 charset or a symlink stops the
# install (LABEL names SRCDIR in the message). Sets df_stage_n to the number of files copied
# (0: nothing to copy, not an error here).
df_stage_dir() {
  mkdir -p "$2" || return 1
  (cd "$1" && find . \( -name .git -o -name __pycache__ \) -prune -o \( -type f -o -type l \) -print) |
    sed 's|^\./||' | LC_ALL=C sort >"$df_tmp/stage.all" || return 1
  : >"$df_tmp/stage.list"
  df_stage_n=0
  while IFS= read -r _df_sr_rel; do
    _df_is_junk "$_df_sr_rel" && continue
    df_safe_path "$_df_sr_rel" || df_die 4 "release path outside the INTERFACES 0 charset: $3/$_df_sr_rel"
    [ -L "$1/$_df_sr_rel" ] && df_die 4 "symlinks are not allowed in a release: $3/$_df_sr_rel"
    printf '%s\n' "$_df_sr_rel" >>"$df_tmp/stage.list"
    df_stage_n=$((df_stage_n + 1))
  done <"$df_tmp/stage.all"
  [ "$df_stage_n" -gt 0 ] || return 0
  (cd "$1" && tar -cf - -T "$df_tmp/stage.list") | (cd "$2" && tar -xf -) || return 1
  (cd "$2" && find . -type d -exec chmod 755 {} + && find . -type f -exec chmod 644 {} +) || return 1
  (cd "$1" && find . -type f -perm -u+x) | sed 's|^\./||' >"$df_tmp/stage.exec"
  while IFS= read -r _df_sr_rel; do
    [ -f "$2/$_df_sr_rel" ] && printf '%s\n' "$_df_sr_rel"
  done <"$df_tmp/stage.exec" >"$df_tmp/stage.x"
  if [ -s "$df_tmp/stage.x" ]; then
    (cd "$2" && xargs chmod 755 <"$df_tmp/stage.x") || return 1
  fi
  return 0
}

# df_stage_runtime SRC STAGE: SRC/runtime becomes the top of the release STAGE (init/ lib/ sh.d/
# ... bin/ generated/); a release without runtime files is refused.
df_stage_runtime() {
  df_stage_dir "$1/runtime" "$2" runtime || return 1
  [ "$df_stage_n" -gt 0 ]
}

# df_stage_man SRC STAGE: the man pages, SRC/man/man[1-9]/*, become STAGE/man (contract 1.5): the
# release carries its own documentation, which 12-manpath puts on MANPATH as
# $HOME/.mu2edaq/current/man, and the MANIFEST covers it like every other release file. A
# source without man/ (a release before 1.5, a deploy payload tree) stages none.
df_stage_man() {
  [ -d "$1/man" ] || return 0
  df_stage_dir "$1/man" "$2/man" man || return 1
  [ "$df_stage_n" -gt 0 ] || rmdir "$2/man" 2>/dev/null || :
  return 0
}

# df_stage_build: steps 3 and 4 into $df_stage (rendered with the final path $df_final).
df_stage_build() {
  mkdir -p "$df_stage_root" && chmod 755 "$df_stage_root" 2>/dev/null
  df_new_release_id
  df_final=$df_stage_root/$df_id
  df_stage=$df_stage_root/$df_id.tmp
  df_stage_cleanup=$df_stage
  mkdir "$df_stage" || df_die 4 "cannot create $df_stage"
  chmod 755 "$df_stage"
  df_checkpoint stage
  df_stage_runtime "$df_src" "$df_stage" || df_die 4 "cannot copy runtime/ into $df_stage"
  [ -d "$df_stage/lib" ] || df_die 4 "the release has no lib/ directory"
  df_stage_man "$df_src" "$df_stage" || df_die 4 "cannot copy man/ into $df_stage"
  # 4. render @ID@, @RT@ and @HOME@.
  df_render_id_e=$(df_sed_escape "$df_id")
  df_render_rt_e=$(df_sed_escape "$df_final")
  df_render_home_e=$(df_sed_escape "$df_h")
  df_checkpoint render
  for _df_sb_f in "$df_stage"/init/*.in; do
    [ -f "$_df_sb_f" ] || continue
    _df_sb_out=${_df_sb_f%.in}
    [ -e "$_df_sb_out" ] && df_die 4 "both ${_df_sb_f##*/} and ${_df_sb_out##*/} exist in init/"
    _df_sb_mode=644
    [ -x "$_df_sb_f" ] && _df_sb_mode=755
    df_render "$_df_sb_f" "$_df_sb_out" "$_df_sb_mode" || df_die 4 "cannot render ${_df_sb_f##*/}"
    rm -f "$_df_sb_f"
  done
  mkdir -p "$df_stage/home"
  df_stubs_present=
  for _df_sb_p in $df_stub_map; do
    _df_sb_n=${_df_sb_p%%:*}
    _df_sb_src=$df_src/home/$_df_sb_n
    [ -f "$_df_sb_src" ] || _df_sb_src=$df_src/home/$_df_sb_n.in
    [ -f "$_df_sb_src" ] || continue
    df_render "$_df_sb_src" "$df_stage/home/$_df_sb_n" 644 || df_die 4 "cannot render home/$_df_sb_n"
    df_stubs_present="$df_stubs_present $_df_sb_p"
  done
  [ -n "$df_stubs_present" ] || df_warn "the release has no home/ stubs"
  if [ -r "$df_src/config/release-signers.fpr" ] || [ -r "$df_src/keys/release-signers.asc" ]; then
    mkdir -p "$df_stage/trust"
    [ -r "$df_src/config/release-signers.fpr" ] &&
      { cp "$df_src/config/release-signers.fpr" "$df_stage/trust/signers.fpr" && chmod 644 "$df_stage/trust/signers.fpr"; }
    [ -r "$df_src/keys/release-signers.asc" ] &&
      { cp "$df_src/keys/release-signers.asc" "$df_stage/trust/release-signers.asc" && chmod 644 "$df_stage/trust/release-signers.asc"; }
  fi
  # ssh fragments for this host's ssh class.
  _df_sb_tsv=$df_stage/generated/hostclass.tsv
  if [ -n "${opt_host_class:-}" ]; then
    df_host_class "$_df_sb_tsv" "$df_short" "$opt_host_class" ||
      df_die 2 "--host-class $opt_host_class is not a class of generated/hostclass.tsv"
  elif ! df_host_class "$_df_sb_tsv" "$df_short"; then
    df_hc_class=
    df_hc_ssh=
    df_warn "no host class for $df_short (generated/hostclass.tsv missing or without a match)"
  fi
  df_host_class_v=$df_hc_class
  df_ssh_class=$df_hc_ssh
  df_ssh_frags=
  if [ -n "$df_ssh_class" ]; then
    _df_sb_rc=0
    df_ssh_frags=$(df_ssh_fragments "$df_stage/generated/ssh-classes.tsv" "$df_ssh_class") || _df_sb_rc=$?
    case $_df_sb_rc in
      1) df_warn "generated/ssh-classes.tsv is missing: no ssh fragments installed" ;;
      2) df_warn "generated/ssh-classes.tsv has no row for ssh class $df_ssh_class: no ssh fragments installed" ;;
    esac
  fi
  if [ -n "$df_ssh_frags" ]; then
    mkdir -p "$df_stage/ssh"
    : >"$df_stage/ssh/config"
    for _df_sb_fr in $df_ssh_frags; do
      df_safe_path "$_df_sb_fr" || df_die 4 "bad ssh fragment name: $_df_sb_fr"
      [ -f "$df_src/ssh/config.d/$_df_sb_fr.conf" ] ||
        df_die 4 "ssh fragment ssh/config.d/$_df_sb_fr.conf is missing from the release"
      cat "$df_src/ssh/config.d/$_df_sb_fr.conf" >>"$df_stage/ssh/config" || df_die 4 "cannot write ssh/config"
    done
    chmod 644 "$df_stage/ssh/config"
  fi
}

# df_write_installed: INSTALLED.sh, INSTALLED.csh (both covered by MANIFEST), then MANIFEST,
# then INSTALLED.json with manifest_sha256 (INTERFACES 9.1, 9.2).
df_write_installed() {
  df_iv_VERSION=$df_version
  df_iv_COMMIT=$df_commit
  df_iv_RELEASE_ID=$df_id
  df_iv_INSTALLED_AT=$df_now_iso
  df_iv_INSTALLED_BY=$df_who@$df_short
  df_iv_ACCOUNT=$df_account
  df_iv_HOST_CLASS=$df_host_class_v
  df_iv_STUB_API=1
  df_iv_SIGNER_FPR=$df_signer
  df_iv_DEPLOY_RUN=${opt_deploy_run:-}
  : >"$df_stage/INSTALLED.sh"
  : >"$df_stage/INSTALLED.csh"
  for _df_wi_k in $df_installed_keys; do
    eval "_df_wi_v=\$df_iv_$_df_wi_k"
    case $_df_wi_v in *"'"* | *"$df_nl"*) df_die 4 "INSTALLED value for $_df_wi_k has a quote or newline" ;; esac
    printf "MU2EDAQ_DF_%s='%s'\n" "$_df_wi_k" "$_df_wi_v" >>"$df_stage/INSTALLED.sh"
    printf "set MU2EDAQ_DF_%s='%s'\n" "$_df_wi_k" "$_df_wi_v" >>"$df_stage/INSTALLED.csh"
  done
  chmod 644 "$df_stage/INSTALLED.sh" "$df_stage/INSTALLED.csh"
  df_checkpoint manifest
  df_write_manifest "$df_stage" "$df_id" || df_die 4 "cannot write MANIFEST"
  _df_wi_ms=$(df_sha256 "$df_stage/MANIFEST") || df_die 4 "cannot hash MANIFEST"
  {
    printf '{"schema":"mu2edaq-dotfiles/installed/1"'
    for _df_wi_k in $df_installed_keys; do
      eval "_df_wi_v=\$df_iv_$_df_wi_k"
      _df_wi_lk=$(printf '%s' "$_df_wi_k" | tr 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' 'abcdefghijklmnopqrstuvwxyz')
      # Empty values are JSON null (INTERFACES 9.2: SIGNER_FPR, DEPLOY_RUN; COMMIT is empty only
      # for a dev install from a plain tree, which has no commit).
      case $_df_wi_k in
        SIGNER_FPR | DEPLOY_RUN | COMMIT) printf ',"%s":%s' "$_df_wi_lk" "$(df_jsn "$_df_wi_v")" ;;
        *) printf ',"%s":%s' "$_df_wi_lk" "$(df_json_str "$_df_wi_v")" ;;
      esac
    done
    printf ',"manifest_sha256":%s}\n' "$(df_json_str "$_df_wi_ms")"
  } >"$df_stage/INSTALLED.json" || df_die 4 "cannot write INSTALLED.json"
  chmod 644 "$df_stage/INSTALLED.json"
}

# df_write_manifest DIR ID: DIR/MANIFEST covering the stubs (as the release's home/ holds them)
# and every regular file of DIR except MANIFEST and INSTALLED.json, sorted by path (LC_ALL=C).
df_write_manifest() {
  _df_wm_dir=$1
  _df_wm_pre=.mu2edaq/releases/$2
  (cd "$_df_wm_dir" && find . -type f ! -path ./MANIFEST ! -path ./INSTALLED.json) |
    sed 's|^\./||' | LC_ALL=C sort >"$df_tmp/manifest.list" || return 1
  while IFS= read -r _df_wm_rel; do
    df_safe_path "$_df_wm_rel" || df_die 4 "release path outside the INTERFACES 0 charset: $_df_wm_rel"
  done <"$df_tmp/manifest.list"
  df_hash_list "$_df_wm_dir" "$df_tmp/manifest.list" |
    awk -v pre="$_df_wm_pre" '{ printf "%s\t%s\n", pre "/" $2, $1 }' >"$df_tmp/manifest.rows" || return 1
  for _df_wm_p in $df_stub_map; do
    _df_wm_n=${_df_wm_p%%:*}
    _df_wm_d=${_df_wm_p#*:}
    [ -f "$_df_wm_dir/home/$_df_wm_n" ] || continue
    _df_wm_h=$(df_sha256 "$_df_wm_dir/home/$_df_wm_n") || return 1
    printf '%s\t%s\n' "$_df_wm_d" "$_df_wm_h" >>"$df_tmp/manifest.rows"
  done
  [ "$(wc -l <"$df_tmp/manifest.rows")" -ge "$(wc -l <"$df_tmp/manifest.list")" ] || return 1
  LC_ALL=C sort "$df_tmp/manifest.rows" | awk -F '\t' '{ printf "%s  %s\n", $2, $1 }' \
    >"$_df_wm_dir/MANIFEST" || return 1
  chmod 644 "$_df_wm_dir/MANIFEST"
}

# ---------------------------------------------------------------------------------------------
# Step 6: smoke tests on this host
# ---------------------------------------------------------------------------------------------
# df_dialect REL FILE: sh, bash, csh or nothing for a file of a release.
df_dialect() {
  case $1 in
    home/bashrc | home/bash_profile | home/bash_logout | home/profile) echo sh ;;
    home/cshrc | home/login | home/logout) echo csh ;;
    home/* | generated/*.tsv | generated/*.txt | generated/README | trust/* | ssh/* | man/* | MANIFEST | INSTALLED.json) ;;
    libexec/mu2edaq-tail | *.bash) echo bash ;;
    *.sh) echo sh ;;
    *.csh) echo csh ;;
    libexec/* | bin/*)
      _df_dl_l=
      IFS= read -r _df_dl_l <"$2" 2>/dev/null || :
      case $_df_dl_l in
        '#!'*bash*) echo bash ;;
        '#!/bin/sh'* | '#!/usr/bin/env sh'*) echo sh ;;
      esac
      ;;
  esac
}

_df_smoke_fail() {
  df_smoke_fail=$df_smoke_fail$1$df_tab$2$df_nl
}

# _df_smoke_syntax LABEL FILE ARGV...: one parse check (no execution, no timeout needed).
_df_smoke_syntax() {
  _df_sy_label=$1
  _df_sy_rel=$2
  shift 2
  df_smoke_n=$((df_smoke_n + 1))
  if ! "$@" >"$df_sm/out/syn.out" 2>"$df_sm/out/syn.err" </dev/null 3>&-; then
    _df_sy_e=$(head -n 1 "$df_sm/out/syn.err" 2>/dev/null)
    _df_smoke_fail "$_df_sy_label $_df_sy_rel" "${_df_sy_e:-syntax check failed}"
  fi
}

# _df_smoke_exec LABEL EXPECT STDIN ARGV...: run a non-interactive shell in the scratch HOME
# (env -i, bounded). EXPECT is the exact stdout wanted ("" = none); stderr must stay empty.
_df_smoke_exec() {
  _df_se_label=$1
  _df_se_expect=$2
  _df_se_in=$3
  shift 3
  df_smoke_n=$((df_smoke_n + 1))
  _df_se_o=$df_sm/out/$df_smoke_n.out
  _df_se_e=$df_sm/out/$df_smoke_n.err
  _df_se_rc=0
  if [ -n "$_df_se_in" ]; then
    printf '%s\n' "$_df_se_in" | df_timeout 30 env -i HOME="$df_sm/home" USER="$df_account" \
      LOGNAME="$df_account" PATH="$PATH" TERM=dumb SHELL=/bin/sh "$@" >"$_df_se_o" 2>"$_df_se_e" 3>&- ||
      _df_se_rc=$?
  else
    df_timeout 30 env -i HOME="$df_sm/home" USER="$df_account" LOGNAME="$df_account" PATH="$PATH" \
      TERM=dumb SHELL=/bin/sh "$@" </dev/null >"$_df_se_o" 2>"$_df_se_e" 3>&- || _df_se_rc=$?
  fi
  _df_se_got=
  if [ -n "$_df_se_expect" ]; then
    _df_se_got=$(cat "$_df_se_o" 2>/dev/null)
  elif [ -s "$_df_se_o" ]; then
    _df_se_got=$(head -n 1 "$_df_se_o")
    [ -n "$_df_se_got" ] || _df_se_got='(blank output)'
  fi
  if [ "$_df_se_rc" -eq 124 ]; then
    _df_smoke_fail "$_df_se_label" "timed out (30 s)"
  elif [ "$_df_se_rc" -ne 0 ]; then
    _df_se_x=$(head -n 1 "$_df_se_e" 2>/dev/null)
    _df_smoke_fail "$_df_se_label" "exit $_df_se_rc${_df_se_x:+: $_df_se_x}"
  elif [ -s "$_df_se_e" ]; then
    _df_smoke_fail "$_df_se_label" "stderr: $(head -n 1 "$_df_se_e")"
  elif [ "$_df_se_got" != "$_df_se_expect" ]; then
    _df_smoke_fail "$_df_se_label" "unexpected stdout: $(printf '%s' "$_df_se_got" | head -n 1)"
  fi
}

# df_smoke RT: INTERFACES 8 step 6 against the release reachable at RT (the final path, which
# is a temporary symlink to the stage while this runs). Sets df_smoke_n and df_smoke_fail.
df_smoke() {
  _df_sm_rt=$1
  df_smoke_n=0
  df_smoke_fail=
  df_sm=$df_tmp/smoke
  rm -rf "$df_sm"
  mkdir -p "$df_sm/home/.mu2edaq/local" "$df_sm/home/.mu2edaq/state" "$df_sm/home/.mu2edaq/releases" \
    "$df_sm/out" || return 1
  # The drivers find their release as $HOME/.mu2edaq/releases/<id>: the scratch HOME gets the
  # same layout as an account, current -> releases/<id> -> the staged release.
  ln -s "$_df_sm_rt" "$df_sm/home/.mu2edaq/releases/${_df_sm_rt##*/}" || return 1
  ln -s "releases/${_df_sm_rt##*/}" "$df_sm/home/.mu2edaq/current" || return 1
  for _df_sm_p in $df_stub_map; do
    _df_sm_n=${_df_sm_p%%:*}
    _df_sm_d=${_df_sm_p#*:}
    [ -f "$_df_sm_rt/home/$_df_sm_n" ] || continue
    case $_df_sm_d in */*) mkdir -p "$df_sm/home/${_df_sm_d%/*}" && chmod 700 "$df_sm/home/${_df_sm_d%/*}" ;; esac
    cp "$_df_sm_rt/home/$_df_sm_n" "$df_sm/home/$_df_sm_d"
  done
  _df_sm_bash=$(command -v bash 2>/dev/null) || _df_sm_bash=
  _df_sm_dash=$(command -v dash 2>/dev/null) || _df_sm_dash=
  _df_sm_tcsh=$(command -v tcsh 2>/dev/null) || _df_sm_tcsh=
  # When /bin/sh is bash (EL, macOS), "bash -n" already parses what "sh -n" would.
  _df_sm_shbash=$(/bin/sh -c 'printf %s "${BASH_VERSION:-}"' 2>/dev/null) || _df_sm_shbash=
  # 1. Syntax of every shell file of the release and of the stubs.
  (cd "$_df_sm_rt" && find . -type f) | sed 's|^\./||' | LC_ALL=C sort >"$df_tmp/smoke.list"
  while IFS= read -r _df_sm_rel; do
    _df_sm_f=$_df_sm_rt/$_df_sm_rel
    case $(df_dialect "$_df_sm_rel" "$_df_sm_f") in
      sh)
        if [ -z "$_df_sm_shbash" ] || [ -z "$_df_sm_bash" ]; then
          _df_smoke_syntax "sh -n" "$_df_sm_rel" /bin/sh -n "$_df_sm_f"
        fi
        [ -z "$_df_sm_dash" ] || _df_smoke_syntax "dash -n" "$_df_sm_rel" "$_df_sm_dash" -n "$_df_sm_f"
        [ -z "$_df_sm_bash" ] || _df_smoke_syntax "bash -n" "$_df_sm_rel" "$_df_sm_bash" -n "$_df_sm_f"
        ;;
      bash)
        [ -z "$_df_sm_bash" ] || _df_smoke_syntax "bash -n" "$_df_sm_rel" "$_df_sm_bash" -n "$_df_sm_f"
        ;;
      csh)
        [ -z "$_df_sm_tcsh" ] || _df_smoke_syntax "tcsh -n" "$_df_sm_rel" "$_df_sm_tcsh" -f -n "$_df_sm_f"
        ;;
    esac
  done <"$df_tmp/smoke.list"
  # 2. Zero-output non-interactive runs, through the stubs and through the drivers directly.
  _df_sm_hh=$df_sm/home
  # shellcheck disable=SC2016  # $HOME / $home expand in the child shells
  {
    if [ -n "$_df_sm_bash" ] && [ -f "$_df_sm_hh/.bashrc" ]; then
      _df_smoke_exec "bash . ~/.bashrc" "" "" "$_df_sm_bash" -c '. "$HOME/.bashrc"'
      _df_smoke_exec "bash . ~/.bashrc; cat (stdin kept)" "mu2edaq-smoke-stdin" "mu2edaq-smoke-stdin" \
        "$_df_sm_bash" -c '. "$HOME/.bashrc"; cat'
    fi
    if [ -n "$_df_sm_bash" ] && [ -f "$_df_sm_hh/.bash_profile" ]; then
      _df_smoke_exec "bash . ~/.bash_profile" "" "" "$_df_sm_bash" -c '. "$HOME/.bash_profile"'
    fi
    if [ -f "$_df_sm_hh/.profile" ]; then
      _df_smoke_exec "sh . ~/.profile" "" "" /bin/sh -c '. "$HOME/.profile"'
      _df_smoke_exec "sh . ~/.profile; cat (stdin kept)" "mu2edaq-smoke-stdin" "mu2edaq-smoke-stdin" \
        /bin/sh -c '. "$HOME/.profile"; cat'
      [ -z "$_df_sm_dash" ] || _df_smoke_exec "dash . ~/.profile" "" "" "$_df_sm_dash" -c '. "$HOME/.profile"'
      [ -z "$_df_sm_bash" ] || _df_smoke_exec "bash --posix . ~/.profile" "" "" "$_df_sm_bash" --posix -c '. "$HOME/.profile"'
    fi
    if [ -n "$_df_sm_tcsh" ] && [ -f "$_df_sm_hh/.cshrc" ]; then
      _df_smoke_exec "tcsh source ~/.cshrc" "" "" "$_df_sm_tcsh" -f -c 'source "$home/.cshrc"'
    fi
    if [ -n "$_df_sm_bash" ] && [ -f "$_df_sm_rt/init/bash.sh" ]; then
      _df_smoke_exec "bash . init/bash.sh" "" "" "$_df_sm_bash" -c '. "$HOME/.mu2edaq/current/init/bash.sh"'
    fi
    if [ -f "$_df_sm_rt/init/sh.sh" ]; then
      _df_smoke_exec "sh . init/sh.sh" "" "" /bin/sh -c '. "$HOME/.mu2edaq/current/init/sh.sh"'
      [ -z "$_df_sm_dash" ] ||
        _df_smoke_exec "dash . init/sh.sh" "" "" "$_df_sm_dash" -c '. "$HOME/.mu2edaq/current/init/sh.sh"'
    fi
    if [ -n "$_df_sm_tcsh" ] && [ -f "$_df_sm_rt/init/csh.csh" ]; then
      _df_smoke_exec "tcsh source init/csh.csh" "" "" "$_df_sm_tcsh" -f -c 'source "$home/.mu2edaq/current/init/csh.csh"'
    fi
  }
  # 3. ssh: the managed ~/.ssh/config as ssh reads it (the stub without its Include lines, then
  # the release's ssh/config, i.e. the selected fragments), never ~/.ssh/config: current still
  # points to the old release here. Every dest of this class in generated/ssh-expectations.tsv
  # must give exit 0, an empty stderr and the expected values (A6 hand-off 1.2); without rows
  # for the class, localhost must give exit 0 and an empty stderr.
  if [ -f "$_df_sm_rt/ssh/config" ] || [ -f "$_df_sm_rt/home/ssh_config" ]; then
    if command -v ssh >/dev/null 2>&1; then
      _df_sm_cfg=$df_sm/ssh_config.smoke
      : >"$_df_sm_cfg"
      if [ -f "$_df_sm_rt/home/ssh_config" ]; then
        grep -v -i '^[[:space:]]*include[[:space:]]' "$_df_sm_rt/home/ssh_config" >>"$_df_sm_cfg"
      fi
      [ -f "$_df_sm_rt/ssh/config" ] && cat "$_df_sm_rt/ssh/config" >>"$_df_sm_cfg"
      # The expectations describe the fragments: without them (no ssh-classes.tsv row, a
      # tolerated case) only the parse is checked. Rows are keyed by the ssh class only
      # (INTERFACES 13): a host class can share its name with another ssh class (gateway).
      # shellcheck disable=SC2086  # one word, dropped when empty
      if [ -f "$_df_sm_rt/ssh/config" ] &&
        df_ssh_expect "$_df_sm_cfg" "$_df_sm_rt/generated/ssh-expectations.tsv" $df_ssh_class &&
        [ -n "$df_sx_dests" ]; then
        df_smoke_n=$((df_smoke_n + $(printf '%s\n' "$df_sx_dests" | wc -l)))
        _df_sm_rest=$df_sx_fail
        while [ -n "$_df_sm_rest" ]; do
          _df_sm_l=${_df_sm_rest%%"$df_nl"*}
          _df_sm_rest=${_df_sm_rest#*"$df_nl"}
          _df_sm_dest=${_df_sm_l%%"$df_tab"*}
          _df_sm_x=${_df_sm_l#*"$df_tab"}
          _df_sm_k=${_df_sm_x%%"$df_tab"*}
          _df_sm_x=${_df_sm_x#*"$df_tab"}
          if [ "$_df_sm_k" = ssh-G ]; then
            _df_smoke_fail "ssh -G $_df_sm_dest" "${_df_sm_x#*"$df_tab"}"
          else
            _df_smoke_fail "ssh -G $_df_sm_dest" "$_df_sm_k: expected ${_df_sm_x%%"$df_tab"*}, got ${_df_sm_x#*"$df_tab"}"
          fi
        done
      else
        df_smoke_n=$((df_smoke_n + 1))
        _df_sm_rc=0
        df_timeout 15 ssh -G -T -F "$_df_sm_cfg" localhost true </dev/null >/dev/null \
          2>"$df_sm/out/ssh.err" 3>&- || _df_sm_rc=$?
        if [ "$_df_sm_rc" -ne 0 ] || [ -s "$df_sm/out/ssh.err" ]; then
          _df_smoke_fail "ssh -G localhost" "exit $_df_sm_rc: $(head -n 1 "$df_sm/out/ssh.err" 2>/dev/null)"
        fi
      fi
    else
      df_note "ssh is not installed: the ssh configuration was not smoke-tested"
    fi
  fi
  [ -z "$df_smoke_fail" ]
}

# ---------------------------------------------------------------------------------------------
# Step 7: drift, legacy, backups, adoption
# ---------------------------------------------------------------------------------------------
# df_legacy_class FILE NAME GENDIR: pristine | hand-edited | unknown | stub.
df_legacy_class() {
  df_lc_source=
  _df_lc_first=
  IFS= read -r _df_lc_first <"$1" 2>/dev/null || :
  if [ "$_df_lc_first" = "$df_stub_header" ]; then
    echo stub
    return 0
  fi
  case " $df_legacy_names " in
    *" $2 "*) ;;
    *)
      echo hand-edited
      return 0
      ;;
  esac
  _df_lc_tsv=$3/legacy-fingerprints.tsv
  if [ ! -r "$_df_lc_tsv" ]; then
    echo unknown
    return 0
  fi
  _df_lc_sum=$(df_sha256 "$1") || {
    echo unknown
    return 0
  }
  if awk -F '\t' -v h="$_df_lc_sum" -v f="$2" '$1 == h && $2 == f { found = 1; exit } END { exit !found }' \
    "$_df_lc_tsv"; then
    echo pristine
  else
    echo hand-edited
  fi
}

# df_classify: compare every managed path with the staged release and the current MANIFEST.
# df_plan lines: "<action><TAB><dest><TAB><class>" with action new|same|managed|drift|legacy.
df_classify() {
  df_plan=
  df_drift=
  df_legacy_list=
  df_review=
  df_current_state
  _df_cl_man=
  [ "$df_cur_ok" = 1 ] && _df_cl_man=$df_cur_dir/MANIFEST
  for _df_cl_p in $df_stubs_present; do
    _df_cl_n=${_df_cl_p%%:*}
    _df_cl_d=${_df_cl_p#*:}
    _df_cl_f=$df_h/$_df_cl_d
    _df_cl_new=$df_stage/home/$_df_cl_n
    _df_cl_class=-
    if [ ! -e "$_df_cl_f" ] && [ ! -L "$_df_cl_f" ]; then
      _df_cl_a=new
    elif [ -d "$_df_cl_f" ] && [ ! -L "$_df_cl_f" ]; then
      df_die 4 "~/$_df_cl_d is a directory; move it away first"
    elif [ ! -L "$_df_cl_f" ] && cmp -s "$_df_cl_f" "$_df_cl_new"; then
      _df_cl_a=same
    elif [ -n "$_df_cl_man" ] && _df_cl_h=$(df_manifest_hash "$_df_cl_man" "$_df_cl_d"); then
      if [ ! -L "$_df_cl_f" ] && [ "$(df_sha256 "$_df_cl_f" 2>/dev/null)" = "$_df_cl_h" ]; then
        _df_cl_a=managed
      else
        _df_cl_a=drift
        df_drift=$df_drift$_df_cl_d$df_nl
      fi
    else
      _df_cl_a=legacy
      _df_cl_class=$(df_legacy_class "$_df_cl_f" "$_df_cl_d" "$df_stage/generated")
      df_legacy_list=$df_legacy_list$_df_cl_d$df_tab$_df_cl_class$df_nl
      case $_df_cl_class in hand-edited | unknown) df_review=$df_review$_df_cl_d$df_nl ;; esac
    fi
    df_plan=$df_plan$_df_cl_a$df_tab$_df_cl_d$df_tab$_df_cl_class$df_nl
  done
  # Retired legacy files that the release does not replace: backed up on a first install only.
  if [ "$df_cur_ok" != 1 ] && [ -f "$df_h/.aliases" ]; then
    _df_cl_class=$(df_legacy_class "$df_h/.aliases" .aliases "$df_stage/generated")
    df_legacy_list=$df_legacy_list.aliases$df_tab$_df_cl_class$df_nl
    df_plan=${df_plan}retired$df_tab.aliases$df_tab$_df_cl_class$df_nl
    case $_df_cl_class in hand-edited | unknown) df_review=$df_review.aliases$df_nl ;; esac
  fi
}

# df_backup_begin ACTION: create backups/<UTC>/ (0700) once per run; sets df_bk_dir/df_bk_id.
df_backup_begin() {
  [ -n "${df_bk_dir:-}" ] && return 0
  df_mkdir_mode "$df_bk" 700 || df_die 4 "cannot create $df_bk"
  _df_bb_n=0
  while :; do
    df_bk_id=$(df_utc)
    df_bk_dir=$df_bk/$df_bk_id
    mkdir "$df_bk_dir" 2>/dev/null && break
    _df_bb_n=$((_df_bb_n + 1))
    [ "$_df_bb_n" -lt 4 ] || df_die 4 "cannot create a backup directory in $df_bk"
    sleep 1
  done
  chmod 700 "$df_bk_dir"
  {
    printf '# mu2edaq-dotfiles backup index (not restored by uninstall --restore)\n'
    printf 'created=%s\naction=%s\nrelease=%s\n' "$(df_iso_now)" "$1" "${df_id:--}"
  } >"$df_bk_dir/.mu2edaq-backup"
  chmod 600 "$df_bk_dir/.mu2edaq-backup"
}

# df_backup_file REL REASON CLASS: copy ~/REL into the backup (symlinks stay symlinks).
df_backup_file() {
  _df_bf_src=$df_h/$1
  [ -e "$_df_bf_src" ] || [ -L "$_df_bf_src" ] || return 0
  case $1 in */*) df_mkdir_mode "$df_bk_dir/${1%/*}" 700 || return 1 ;; esac
  if [ -L "$_df_bf_src" ]; then
    ln -s "$(readlink "$_df_bf_src")" "$df_bk_dir/$1" || return 1
  else
    cp -p "$_df_bf_src" "$df_bk_dir/$1" || return 1
  fi
  printf 'file=%s %s %s\n' "$2" "${3:--}" "$1" >>"$df_bk_dir/.mu2edaq-backup"
  df_backed=$df_backed$1$df_tab$2$df_tab${3:--}$df_nl
}

# _df_literal_value V: if V starts with a literal shell value, print it in dotenv form and
# return 0 (quoted '...' or "..." without $ ` \ inside, or a bare word without them). The value
# must be what sh would set: "#" starts a comment only at the start of a word (Pa#ss is one
# word), a word ends at a blank or ";", and anything sh would expand or split differently (a
# leading ~, a quoted part glued to more word characters) is not adopted.
_df_literal_value() {
  _df_lv_v=$1
  case $_df_lv_v in
    \'*)
      _df_lv_i=${_df_lv_v#\'}
      case $_df_lv_i in *\'*) ;; *) return 1 ;; esac
      _df_lv_val=${_df_lv_i%%\'*}
      _df_lv_rest=${_df_lv_i#*\'}
      _df_lv_out="'$_df_lv_val'"
      ;;
    \"*)
      _df_lv_i=${_df_lv_v#\"}
      case $_df_lv_i in *\"*) ;; *) return 1 ;; esac
      _df_lv_val=${_df_lv_i%%\"*}
      _df_lv_rest=${_df_lv_i#*\"}
      case $_df_lv_val in *[\$\`\\]*) return 1 ;; esac
      _df_lv_out="\"$_df_lv_val\""
      ;;
    *)
      _df_lv_val=${_df_lv_v%%[[:space:];]*}
      _df_lv_rest=${_df_lv_v#"$_df_lv_val"}
      case $_df_lv_val in *[\$\`\\\"\'\(\)\<\>\|\&]* | '~'*) return 1 ;; esac
      _df_lv_out=$_df_lv_val
      ;;
  esac
  [ -n "$_df_lv_val" ] || return 1
  case $_df_lv_rest in '' | [[:space:]]* | ';'*) ;; *) return 1 ;; esac
  printf '%s\n' "$_df_lv_out"
}

# df_adopt_secrets FILE LABEL: append the literal *KEY*/*TOKEN*/*SECRET*/*PASSWORD* exports of
# FILE to df_secret_lines; names go to df_adopted / df_secret_skipped. Values are never printed.
df_adopt_secrets() {
  [ -r "$1" ] || return 0
  while IFS= read -r _df_as_l || [ -n "$_df_as_l" ]; do
    _df_as_s=$_df_as_l
    while :; do case $_df_as_s in [[:space:]]*) _df_as_s=${_df_as_s#?} ;; *) break ;; esac; done
    case $_df_as_s in export[[:space:]]*) ;; *) continue ;; esac
    _df_as_s=${_df_as_s#export}
    while :; do case $_df_as_s in [[:space:]]*) _df_as_s=${_df_as_s#?} ;; *) break ;; esac; done
    case $_df_as_s in [A-Za-z_]*=*) ;; *) continue ;; esac
    _df_as_n=${_df_as_s%%=*}
    case $_df_as_n in *[!A-Za-z0-9_]*) continue ;; esac
    case $_df_as_n in *KEY* | *TOKEN* | *SECRET* | *PASSWORD*) ;; *) continue ;; esac
    case "$df_nl$df_adopted" in *"$df_nl$_df_as_n$df_nl"*) continue ;; esac
    if [ -f "$df_secrets_file" ] && grep -Eq "^[[:space:]]*(export[[:space:]]+)?$_df_as_n=" "$df_secrets_file"; then
      df_secret_present=$df_secret_present$_df_as_n$df_nl
      continue
    fi
    if _df_as_v=$(_df_literal_value "${_df_as_s#*=}"); then
      df_secret_lines=$df_secret_lines$_df_as_n=$_df_as_v$df_nl
      df_adopted=$df_adopted$_df_as_n$df_nl
    else
      df_secret_skipped=$df_secret_skipped$_df_as_n$df_nl
    fi
  done <"$1"
}

# df_adopt_block FILE: the "# >>> mu2edaq-controlroom >>>" block of FILE (markers included)
# into df_block_text, once.
df_adopt_block() {
  [ -n "$df_block_text" ] && return 0
  [ -r "$1" ] || return 0
  _df_ab_in=0
  _df_ab_txt=
  while IFS= read -r _df_ab_l || [ -n "$_df_ab_l" ]; do
    if [ "$_df_ab_in" = 0 ]; then
      case $_df_ab_l in '# >>> mu2edaq-controlroom >>>'*) _df_ab_in=1 ;; *) continue ;; esac
    fi
    _df_ab_txt=$_df_ab_txt$_df_ab_l$df_nl
    case $_df_ab_l in
      '# <<< mu2edaq-controlroom <<<'*)
        df_block_text=$_df_ab_txt
        df_block_from=$2
        return 0
        ;;
    esac
  done <"$1"
  [ "$_df_ab_in" = 0 ] || df_note "~/$2 has an unterminated mu2edaq-controlroom block; left for review"
  return 0
}

# df_adopt_gitconfig FILE [dry]: a legacy ~/.gitconfig (A6 hand-off 1.2 item 6). Its
# safe.directory values are appended to ~/.gitconfig.local (git config --add, each value once;
# they keep their global scope through the managed file's include), so a checkout owned by
# another user keeps working. user.name/user.email are dropped (the identity is per shell, D5),
# as are the old gh credential helpers and core.pager (the managed file has the equivalents).
# Every other key is listed by NAME in df_git_review (URL credentials stripped from the name;
# values are never printed). With "dry", nothing is written. Sets df_git_safe_added.
df_adopt_gitconfig() {
  [ -f "$1" ] || return 0
  if ! command -v git >/dev/null 2>&1; then
    df_note "git is missing: ~/.gitconfig settings were not carried over (see the backup)"
    return 0
  fi
  _df_ag_vals=$(df_git config --file "$1" --get-all safe.directory 2>/dev/null) || _df_ag_vals=
  _df_ag_local=$df_h/.gitconfig.local
  _df_ag_new=$df_tmp/gitconfig.local.new
  rm -f "$_df_ag_new"
  if [ -f "$_df_ag_local" ]; then
    cp "$_df_ag_local" "$_df_ag_new" || return 1
  else
    : >"$_df_ag_new" || return 1
  fi
  _df_ag_have=$(df_git config --file "$_df_ag_new" --get-all safe.directory 2>/dev/null) || _df_ag_have=
  _df_ag_rest=$_df_ag_vals
  [ -z "$_df_ag_rest" ] || _df_ag_rest=$_df_ag_rest$df_nl
  while [ -n "$_df_ag_rest" ]; do
    _df_ag_v=${_df_ag_rest%%"$df_nl"*}
    _df_ag_rest=${_df_ag_rest#*"$df_nl"}
    [ -n "$_df_ag_v" ] || continue
    case "$df_nl$_df_ag_have$df_nl" in *"$df_nl$_df_ag_v$df_nl"*) continue ;; esac
    df_git config --file "$_df_ag_new" --add safe.directory "$_df_ag_v" || return 1
    _df_ag_have=$_df_ag_have$df_nl$_df_ag_v
    df_git_safe_added=$df_git_safe_added$_df_ag_v$df_nl
  done
  if [ -n "$df_git_safe_added" ] && [ "${2:-}" != dry ]; then
    _df_ag_mode=644
    if [ -f "$_df_ag_local" ]; then
      _df_ag_um=$(stat -c '%a' "$_df_ag_local" 2>/dev/null || stat -f '%Lp' "$_df_ag_local" 2>/dev/null) || _df_ag_um=
      case $_df_ag_um in [0-7][0-7][0-7] | [0-7][0-7][0-7][0-7]) _df_ag_mode=$_df_ag_um ;; esac
    fi
    df_atomic_write "$_df_ag_local" "$_df_ag_mode" <"$_df_ag_new" || df_die 4 "cannot write ~/.gitconfig.local"
    df_say "kept $(printf '%s' "$df_git_safe_added" | wc -l | tr -d ' ') safe.directory value(s) of the old ~/.gitconfig in ~/.gitconfig.local"
  fi
  rm -f "$_df_ag_new"
  # Keys the managed ~/.gitconfig replaces or that must not be carried over; the rest is listed.
  df_git_review=$(df_git config --file "$1" --list --name-only 2>/dev/null | LC_ALL=C awk '
    { k = tolower($0) }
    k == "user.name" || k == "user.email" || k == "user.useconfigonly" || k == "safe.directory" { next }
    k == "core.pager" || k == "push.default" || k == "include.path" { next }
    k == "alias.co" || k == "alias.b" || k == "alias.s" || k == "alias.f" || k == "alias.c" { next }
    k ~ /^credential\..*helper$/ || k == "credential.helper" { next }
    { sub("://[^/@]*@", "://"); if (!seen[$0]++) print }')
  if [ -n "$df_git_review" ]; then
    df_note "~/.gitconfig settings not carried over (in the backup; local ones belong in ~/.gitconfig.local):$(printf '%s' "$df_git_review" | tr '\n' ' ' | sed 's/^/ /')"
  fi
  return 0
}

# df_backup_and_adopt: step 7 after the rename.
df_backup_and_adopt() {
  df_backed=
  df_adopted=
  df_git_safe_added=
  df_git_review=
  df_secret_lines=
  df_secret_skipped=
  df_secret_present=
  df_block_text=
  df_block_from=
  df_block_moved=0
  df_secrets_file=$df_mu/secrets.env
  df_checkpoint backup
  _df_ba_rest=$df_plan
  while [ -n "$_df_ba_rest" ]; do
    _df_ba_line=${_df_ba_rest%%"$df_nl"*}
    _df_ba_rest=${_df_ba_rest#*"$df_nl"}
    _df_ba_a=${_df_ba_line%%"$df_tab"*}
    _df_ba_x=${_df_ba_line#*"$df_tab"}
    _df_ba_d=${_df_ba_x%%"$df_tab"*}
    _df_ba_c=${_df_ba_x#*"$df_tab"}
    case $_df_ba_a in
      legacy | retired)
        df_backup_begin "$df_action"
        df_backup_file "$_df_ba_d" legacy "$_df_ba_c" || df_die 4 "cannot back up ~/$_df_ba_d"
        case $_df_ba_d in
          .profile | .bashrc | .bash_profile)
            df_adopt_secrets "$df_h/$_df_ba_d" "$_df_ba_d"
            df_adopt_block "$df_h/$_df_ba_d" "$_df_ba_d"
            ;;
          .gitconfig) df_adopt_gitconfig "$df_h/.gitconfig" || df_die 4 "cannot carry ~/.gitconfig settings over" ;;
        esac
        ;;
      drift)
        [ "$opt_on_drift" = keep ] && continue
        df_backup_begin "$df_action"
        df_backup_file "$_df_ba_d" drift - || df_die 4 "cannot back up ~/$_df_ba_d"
        # "git config --global --add safe.directory" edits the managed file: keep those values.
        if [ "$_df_ba_d" = .gitconfig ]; then
          df_adopt_gitconfig "$df_h/.gitconfig" || df_die 4 "cannot carry ~/.gitconfig settings over"
        fi
        ;;
    esac
  done
  df_checkpoint adopt
  if [ -n "$df_secret_lines" ]; then
    df_mkdir_mode "$df_mu" 750
    {
      [ -f "$df_secrets_file" ] && cat "$df_secrets_file"
      printf '# adopted from legacy login files by mu2edaq-dotfiles %s on %s\n' "$df_action" "$df_now_iso"
      printf '%s' "$df_secret_lines"
    } | df_atomic_write "$df_secrets_file" 600 || df_die 4 "cannot write $df_secrets_file"
    df_say "moved $(printf '%s' "$df_adopted" | wc -l | tr -d ' ') secret export(s) to ~/.mu2edaq/secrets.env:" \
      "$(printf '%s' "$df_adopted" | tr '\n' ' ')"
  fi
  if [ -n "$df_secret_skipped" ]; then
    df_note "not adopted (not a literal value; review the backup):$(printf '%s' "$df_secret_skipped" | tr '\n' ' ' | sed 's/^/ /')"
  fi
  if [ -n "$df_block_text" ]; then
    df_mkdir_mode "$df_localdir" 750 || df_die 4 "cannot create $df_localdir"
    if [ -f "$df_localdir/env.sh" ] && grep -qF '# >>> mu2edaq-controlroom >>>' "$df_localdir/env.sh"; then
      df_note "the mu2edaq-controlroom block is already in ~/.mu2edaq/local/env.sh"
    else
      _df_ba_mode=644
      {
        [ -f "$df_localdir/env.sh" ] && cat "$df_localdir/env.sh"
        printf '# moved from ~/%s by mu2edaq-dotfiles %s on %s\n%s' "$df_block_from" "$df_action" \
          "$df_now_iso" "$df_block_text"
      } | df_atomic_write "$df_localdir/env.sh" "$_df_ba_mode" || df_die 4 "cannot write ~/.mu2edaq/local/env.sh"
      df_block_moved=1
      df_say "moved the mu2edaq-controlroom block from ~/$df_block_from to ~/.mu2edaq/local/env.sh"
    fi
  fi
}

# ---------------------------------------------------------------------------------------------
# Steps 8 and 9: activation
# ---------------------------------------------------------------------------------------------
# df_write_stubs RELEASE_DIR PLAN: write the managed files of PLAN from RELEASE_DIR/home.
df_write_stubs() {
  _df_ws_rel=$1
  _df_ws_rest=$2
  _df_ws_first=1
  df_kept=
  while [ -n "$_df_ws_rest" ]; do
    _df_ws_line=${_df_ws_rest%%"$df_nl"*}
    _df_ws_rest=${_df_ws_rest#*"$df_nl"}
    _df_ws_a=${_df_ws_line%%"$df_tab"*}
    _df_ws_x=${_df_ws_line#*"$df_tab"}
    _df_ws_d=${_df_ws_x%%"$df_tab"*}
    case $_df_ws_a in
      same | retired) continue ;;
      drift)
        if [ "${opt_on_drift:-backup}" = keep ]; then
          df_kept=$df_kept$_df_ws_d$df_nl
          continue
        fi
        ;;
    esac
    _df_ws_n=
    for _df_ws_p in $df_stub_map; do
      [ "${_df_ws_p#*:}" = "$_df_ws_d" ] && _df_ws_n=${_df_ws_p%%:*}
    done
    if [ -z "$_df_ws_n" ] || [ ! -f "$_df_ws_rel/home/$_df_ws_n" ]; then continue; fi
    _df_ws_mode=644
    case $_df_ws_d in
      .ssh/config)
        _df_ws_mode=600
        if [ ! -d "$df_h/.ssh" ]; then
          mkdir -p "$df_h/.ssh" || df_die 4 "cannot create ~/.ssh"
        fi
        chmod 700 "$df_h/.ssh" || df_die 4 "cannot chmod ~/.ssh"
        ;;
    esac
    df_atomic_write "$df_h/$_df_ws_d" "$_df_ws_mode" <"$_df_ws_rel/home/$_df_ws_n" ||
      df_die 4 "cannot write ~/$_df_ws_d"
    if [ "$_df_ws_first" = 1 ]; then
      _df_ws_first=0
      df_checkpoint stubs-mid
    fi
  done
  # User-owned companions, created empty only if absent (INTERFACES 2).
  if [ -f "$_df_ws_rel/home/gitconfig" ] && [ ! -e "$df_h/.gitconfig.local" ]; then
    : | df_atomic_write "$df_h/.gitconfig.local" 644 || df_warn "cannot create ~/.gitconfig.local"
  fi
  if [ -f "$_df_ws_rel/home/ssh_config" ] && [ -d "$df_h/.ssh" ] && [ ! -e "$df_h/.ssh/config.local" ]; then
    : | df_atomic_write "$df_h/.ssh/config.local" 600 || df_warn "cannot create ~/.ssh/config.local"
  fi
}

# df_swap_current ID: step 9.
df_swap_current() {
  df_swap_link "releases/$1" "$df_cur" || df_die 4 "cannot swap $df_cur to releases/$1"
}

# ---------------------------------------------------------------------------------------------
# Step 10: trust, history, home-id, GC
# ---------------------------------------------------------------------------------------------
df_trust_pin() {
  df_trust_updated=0
  [ -n "$df_signer" ] || return 0
  grep -qx "$df_signer" "$df_pinned" 2>/dev/null || return 0
  if [ ! -r "$1/trust/signers.fpr" ]; then
    df_warn "the release carries no trust/signers.fpr: the pinned signers were not changed"
    return 0
  fi
  if [ -z "$(df_fpr_list "$1/trust/signers.fpr")" ]; then
    df_warn "the release's trust/signers.fpr lists no fingerprint: the pinned signers were not changed"
    return 0
  fi
  df_mkdir_mode "$df_state/trust-pinned" 750 || {
    df_warn "cannot create $df_state/trust-pinned"
    return 0
  }
  if ! df_atomic_write "$df_state/trust-pinned/signers.fpr" 644 <"$1/trust/signers.fpr"; then
    df_warn "cannot write state/trust-pinned/signers.fpr"
    return 0
  fi
  if [ -r "$1/trust/release-signers.asc" ]; then
    df_atomic_write "$df_state/trust-pinned/release-signers.asc" 644 <"$1/trust/release-signers.asc" ||
      df_warn "cannot write state/trust-pinned/release-signers.asc"
  fi
  df_trust_updated=1
}

# df_history ACTION FROM TO: one history.log line (INTERFACES 9.3).
df_history() {
  df_mkdir_mode "$df_state" 750 || return 1
  printf '%s %s %s %s %s@%s %s\n' "$(df_iso_now)" "$1" "${2:--}" "${3:--}" "$df_who" "$df_short" \
    "${opt_deploy_run:--}" >>"$df_state/history.log"
}

df_uuid() {
  if [ -r /proc/sys/kernel/random/uuid ]; then
    cat /proc/sys/kernel/random/uuid
  elif command -v uuidgen >/dev/null 2>&1; then
    uuidgen | tr 'ABCDEF' 'abcdef'
  else
    od -An -tx1 -N16 /dev/urandom | tr -d ' \n' |
      sed 's/^\(........\)\(....\)\(....\)\(....\)\(............\).*/\1-\2-\3-\4-\5/'
    echo
  fi
}

df_home_inode() {
  stat -c %i "$df_h" 2>/dev/null || stat -f %i "$df_h" 2>/dev/null
}

df_home_id_write() {
  [ -f "$df_state/home-id" ] && return 0
  _df_hi_host=$(df_fqdn) || _df_hi_host=$df_short
  {
    printf 'uuid=%s\n' "$(df_uuid)"
    printf 'host=%s\npath=%s\ninode=%s\ncreated=%s\n' "$_df_hi_host" "$df_h" "$(df_home_inode)" "$(df_iso_now)"
  } | df_atomic_write "$df_state/home-id" 644 || df_warn "cannot write state/home-id"
}

# df_gc: keep current, the two most recent other releases and every release younger than 7
# days; remove staging leftovers (*.tmp, symlinks). Release ids carry their UTC; ids in another
# format are never removed.
df_gc() {
  df_gc_removed=
  [ -d "$df_rel" ] || return 0
  df_current_state
  _df_gc_now=$(df_now) || return 0
  _df_gc_cut=$(df_utc_of $((_df_gc_now - 7 * 86400))) || return 0
  for _df_gc_d in "$df_rel"/* "$df_rel"/.[!.]*; do
    [ -e "$_df_gc_d" ] || [ -L "$_df_gc_d" ] || continue
    _df_gc_n=${_df_gc_d##*/}
    if [ -L "$_df_gc_d" ]; then
      rm -f "$_df_gc_d"
      continue
    fi
    case $_df_gc_n in
      *.tmp | *.tmp.*)
        rm -rf "$_df_gc_d"
        df_gc_removed=$df_gc_removed$_df_gc_n$df_nl
        ;;
    esac
  done
  for _df_gc_d in "$df_rel"/*; do
    [ -d "$_df_gc_d" ] || continue
    _df_gc_n=${_df_gc_d##*/}
    _df_gc_t=${_df_gc_n##*-}
    df_is_utc "$_df_gc_t" || continue
    printf '%s %s\n' "$_df_gc_t" "$_df_gc_n"
  done | LC_ALL=C sort -r >"$df_tmp/gc.list"
  _df_gc_kept=0
  while read -r _df_gc_t _df_gc_n; do
    [ "$_df_gc_n" = "$df_cur_id" ] && continue
    if [ "$_df_gc_kept" -lt 2 ]; then
      _df_gc_kept=$((_df_gc_kept + 1))
      continue
    fi
    df_str_ge "$_df_gc_t" "$_df_gc_cut" && continue
    rm -rf "${df_rel:?}/$_df_gc_n"
    df_gc_removed=$df_gc_removed$_df_gc_n$df_nl
  done <"$df_tmp/gc.list"
  return 0
}

# ---------------------------------------------------------------------------------------------
# install / update
# ---------------------------------------------------------------------------------------------
df_install_reset() {
  df_action=${df_action:-install}
  df_changed=0
  df_id=
  df_prev_id=
  df_version=
  df_commit=
  df_signer=
  df_verified=0
  df_host_class_v=
  df_ssh_class=
  df_ssh_frags=
  df_plan=
  df_drift=
  df_kept=
  df_legacy_list=
  df_review=
  df_backed=
  df_bk_dir=
  df_bk_id=
  df_adopted=
  df_secret_skipped=
  df_secret_present=
  df_block_moved=0
  df_git_safe_added=
  df_git_review=
  df_smoke_ran=0
  df_smoke_n=0
  df_smoke_fail=
  df_trust_updated=0
  df_gc_removed=
  df_pinned=
  df_pinned_from=
  df_aborted=
  df_stubs_present=
  df_now_iso=$(df_iso_now)
}

# df_install_result RC: the --json object of install and update.
df_install_result() {
  _df_ir_rc=${1:-$df_exit}
  _df_ir_ok=0
  [ "$_df_ir_rc" -le 1 ] && [ -z "$df_aborted" ] && _df_ir_ok=1
  _df_ir_backed=
  _df_ir_rest=$df_backed
  while [ -n "$_df_ir_rest" ]; do
    _df_ir_line=${_df_ir_rest%%"$df_nl"*}
    _df_ir_rest=${_df_ir_rest#*"$df_nl"}
    _df_ir_p=${_df_ir_line%%"$df_tab"*}
    _df_ir_x=${_df_ir_line#*"$df_tab"}
    _df_ir_backed=$_df_ir_backed${_df_ir_backed:+,}$(printf '{"path":%s,"reason":%s,"class":%s}' \
      "$(df_json_str "$_df_ir_p")" "$(df_json_str "${_df_ir_x%%"$df_tab"*}")" \
      "$(df_jsn "$(printf '%s' "${_df_ir_x#*"$df_tab"}" | sed 's/^-$//')")")
  done
  _df_ir_legacy=
  _df_ir_rest=$df_legacy_list
  while [ -n "$_df_ir_rest" ]; do
    _df_ir_line=${_df_ir_rest%%"$df_nl"*}
    _df_ir_rest=${_df_ir_rest#*"$df_nl"}
    _df_ir_legacy=$_df_ir_legacy${_df_ir_legacy:+,}$(printf '{"path":%s,"class":%s}' \
      "$(df_json_str "${_df_ir_line%%"$df_tab"*}")" "$(df_json_str "${_df_ir_line#*"$df_tab"}")")
  done
  _df_ir_fail=
  _df_ir_rest=$df_smoke_fail
  while [ -n "$_df_ir_rest" ]; do
    _df_ir_line=${_df_ir_rest%%"$df_nl"*}
    _df_ir_rest=${_df_ir_rest#*"$df_nl"}
    _df_ir_fail=$_df_ir_fail${_df_ir_fail:+,}$(printf '{"check":%s,"detail":%s}' \
      "$(df_json_str "${_df_ir_line%%"$df_tab"*}")" "$(df_json_str "${_df_ir_line#*"$df_tab"}")")
  done
  _df_ir_pk=null
  if [ "${df_pkg_ran:-0}" = 1 ]; then
    _df_ir_pk=$(printf '{"ran":true,"ok":%s,"tools":%s,"packages":%s}' "$(df_jbool "$df_pkg_ok")" \
      "$df_pkg_tools_json" "$df_pkg_packages_json")
  fi
  printf '{"schema":"mu2edaq-dotfiles/install/1","command":%s,"ok":%s,"exit_code":%s,"error":%s,' \
    "$(df_json_str "$df_action")" "$(df_jbool "$_df_ir_ok")" "$_df_ir_rc" "$(df_jsn "$df_error")"
  printf '"aborted":%s,"changed":%s,"dry_run":%s,"home":%s,"account":%s,"host":%s,' \
    "$(df_jsn "$df_aborted")" "$(df_jbool "$df_changed")" "$(df_jbool "${opt_dry_run:-0}")" \
    "$(df_jsn "${df_h:-}")" "$(df_jsn "${df_account:-}")" "$(df_jsn "${df_short:-}")"
  printf '"version":%s,"commit":%s,"release_id":%s,"previous_release":%s,"verified":%s,"signer_fpr":%s,' \
    "$(df_jsn "$df_version")" "$(df_jsn "$df_commit")" "$(df_jsn "$df_id")" "$(df_jsn "$df_prev_id")" \
    "$(df_jbool "$df_verified")" "$(df_jsn "$df_signer")"
  printf '"pinned_from":%s,"trust_pinned_updated":%s,"host_class":%s,"ssh_class":%s,"ssh_fragments":%s,' \
    "$(df_jsn "$df_pinned_from")" "$(df_jbool "$df_trust_updated")" "$(df_jsn "$df_host_class_v")" \
    "$(df_jsn "$df_ssh_class")" "$(df_jarr "$df_ssh_frags")"
  printf '"on_drift":%s,"drift":%s,"kept":%s,"backup":%s,"backed_up":[%s],"legacy":[%s],"review":%s,' \
    "$(df_jsn "${opt_on_drift:-}")" "$(df_jarr "$df_drift")" "$(df_jarr "$df_kept")" "$(df_jsn "$df_bk_id")" \
    "$_df_ir_backed" "$_df_ir_legacy" "$(df_jarr "$df_review")"
  printf '"adopted":{"secrets":%s,"secrets_not_adopted":%s,"secrets_already_present":%s,"controlroom_block":%s,' \
    "$(df_jarr "$df_adopted")" "$(df_jarr "$df_secret_skipped")" "$(df_jarr "$df_secret_present")" \
    "$(df_jbool "$df_block_moved")"
  printf '"safe_directory":%s,"gitconfig_review":%s},' "$(df_jarr "$df_git_safe_added")" "$(df_jarr "$df_git_review")"
  printf '"smoke":{"ran":%s,"ok":%s,"checks":%s,"failures":[%s]},' "$(df_jbool "$df_smoke_ran")" \
    "$(df_jbool "$([ -z "$df_smoke_fail" ] && echo 1)")" "${df_smoke_n:-0}" "$_df_ir_fail"
  printf '"gc_removed":%s,"packages":%s,"deploy_run":%s,"warnings":%s,"notes":%s}\n' \
    "$(df_jarr "$df_gc_removed")" "$_df_ir_pk" "$(df_jsn "${opt_deploy_run:-}")" \
    "$(df_jarr "$df_warnings")" "$(df_jarr "$df_notes")"
}

# df_install_text: the human summary of install and update (stdout).
df_install_text() {
  if [ "${opt_dry_run:-0}" = 1 ]; then
    printf 'dry run: %s %s would be installed for %s in %s\n' "$df_version" "($df_id)" "$df_account" "$df_h"
  elif [ "$df_changed" = 0 ]; then
    printf '%s is already installed and intact (%s); nothing to do\n' "$df_version" "$df_id"
  else
    printf 'installed %s (release %s) for %s in %s\n' "$df_version" "$df_id" "$df_account" "$df_h"
  fi
  if [ -n "$df_backed" ]; then
    printf '  backed up to ~/.mu2edaq/backups/%s:%s\n' "$df_bk_id" \
      "$(printf '%s' "$df_backed" | awk -F '\t' '{ printf " %s (%s%s)", $1, $2, ($3 != "-" ? ", " $3 : "") }')"
  fi
  [ -z "$df_adopted" ] || printf '  secrets moved to ~/.mu2edaq/secrets.env (names only):%s\n' \
    "$(printf '%s' "$df_adopted" | tr '\n' ' ' | sed 's/^/ /')"
  [ "$df_block_moved" = 0 ] || printf '  mu2edaq-controlroom block moved to ~/.mu2edaq/local/env.sh\n'
  [ -z "$df_git_safe_added" ] || printf '  safe.directory entries kept in ~/.gitconfig.local:%s\n' \
    "$(printf '%s' "$df_git_safe_added" | tr '\n' ' ' | sed 's/^/ /')"
  [ -z "$df_review" ] || printf '  review (hand-edited legacy content, now in the backup; put changes in ~/.mu2edaq/local/):%s\n' \
    "$(printf '%s' "$df_review" | tr '\n' ' ' | sed 's/^/ /')"
  [ -z "$df_kept" ] || printf '  kept locally modified (now reported as drift):%s\n' "$(printf '%s' "$df_kept" | tr '\n' ' ' | sed 's/^/ /')"
  if [ "${df_pkg_ran:-0}" = 1 ] && [ "$df_pkg_ok" != 1 ]; then
    printf '  packages step: failures (see warnings)\n'
  fi
  if [ "$df_changed" = 1 ] && [ "${opt_dry_run:-0}" != 1 ]; then
    printf '  start a new shell to use it\n'
  fi
}

# df_install_run: the install sequence (INTERFACES 8). The lock is taken here unless the
# caller holds it (df_lock_held=1).
df_install_run() {
  df_install_reset
  df_result_fn=df_install_result
  df_tmp_make
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  [ "${opt_dry_run:-0}" = 1 ] || [ -w "$df_h" ] || df_die 4 "home is not writable: $df_h"
  # A dry check that this system can swap a symlink atomically, before anything changes.
  if ! { mkdir -p "$df_tmp/swapcheck/a" "$df_tmp/swapcheck/b" && ln -s a "$df_tmp/swapcheck/link" &&
    df_swap_link b "$df_tmp/swapcheck/link"; }; then
    df_die 4 "mv can neither -T (GNU) nor -h (BSD): no atomic swap"
  fi
  # 1. Lock (not for a dry run, which writes nothing in the home).
  if [ "${opt_dry_run:-0}" != 1 ] && [ "$df_lock_held" != 1 ]; then
    DF_LOCK_PERSON=$df_person
    DF_LOCK_VERSION=${opt_version:-${opt_source:+dev}}
    DF_LOCK_CMD="$df_prog $df_action"
    df_mkdir_mode "$df_mu" 750 || df_die 4 "cannot create $df_mu"
    _df_in_rc=0
    df_lock_acquire install 0 || _df_in_rc=$?
    case $_df_in_rc in
      0) df_lock_held=1 ;;
      3) df_die 3 "another install holds the lock: $(df_lock_state install)" ;;
      *) df_die 4 "cannot take the install lock in $df_state (status $_df_in_rc)" ;;
    esac
  fi
  df_checkpoint lock
  df_current_state
  df_prev_id=$df_cur_id
  # 2. Resolve and verify.
  df_checkpoint verify
  df_resolve_source
  if [ -n "${opt_host_class:-}" ] &&
    ! df_host_class "$df_src/runtime/generated/hostclass.tsv" "$df_short" "$opt_host_class"; then
    df_die 2 "--host-class $opt_host_class is not a class of generated/hostclass.tsv"
  fi
  # Nothing to do: the same version, commit and host class is current and intact.
  if [ "${opt_dry_run:-0}" != 1 ] && [ "$df_cur_ok" = 1 ] && [ -n "$df_commit" ] &&
    df_installed_read "$df_cur_dir/INSTALLED.sh" && [ "$df_iv_VERSION" = "$df_version" ] &&
    [ "$df_iv_COMMIT" = "$df_commit" ] &&
    { [ -z "${opt_host_class:-}" ] || [ "$opt_host_class" = "$df_iv_HOST_CLASS" ]; } &&
    df_integrity_scan "$df_h" "$df_cur_dir" && [ "$df_int_state" = ok ] && [ -z "$df_int_findings" ]; then
    df_id=$df_cur_id
    df_host_class_v=$df_iv_HOST_CLASS
    df_say "$df_version is already installed and intact"
    # An install killed between the swap and step 10 (HUP, SIGKILL, deploy's timeout -k) reruns
    # as this no-op: finish what it left undone. The trust pin only when it differs (a verified,
    # pinned signer, as after an activation), a history line only when none names this release,
    # home-id only when absent.
    if [ "${df_verified:-0}" = 1 ] && [ -r "$df_cur_dir/trust/signers.fpr" ] &&
      ! cmp -s "$df_cur_dir/trust/signers.fpr" "$df_state/trust-pinned/signers.fpr" 2>/dev/null; then
      df_checkpoint trust
      df_trust_pin "$df_cur_dir"
    fi
    if ! awk -v id="$df_cur_id" '$4 == id { f = 1 } END { exit !f }' "$df_state/history.log" 2>/dev/null; then
      df_history "$df_action" - "$df_cur_id" || df_warn "cannot append to state/history.log"
    fi
    df_home_id_write
    if [ "${opt_no_packages:-0}" != 1 ]; then
      df_checkpoint packages
      df_packages_step "$df_cur_dir/generated"
    fi
    df_checkpoint end
    return 0
  fi
  # 3 to 5. Stage, render, MANIFEST.
  if [ "${opt_dry_run:-0}" = 1 ]; then
    df_stage_root=$df_tmp/releases
  else
    df_stage_root=$df_rel
    df_mkdir_mode "$df_mu" 750 || df_die 4 "cannot create $df_mu"
  fi
  df_stage_build
  df_write_installed
  # 6. Smoke tests, with releases/<id> resolving to the stage.
  df_checkpoint smoke
  if [ "${opt_skip_smoke:-0}" = 1 ]; then
    df_warn "smoke tests skipped (--skip-smoke)"
  else
    ln -s "$df_id.tmp" "$df_final" || df_die 4 "cannot create $df_final"
    df_smoke_link=$df_final
    df_smoke_ran=1
    if ! df_smoke "$df_final"; then
      df_say "smoke tests failed on this host; nothing was activated:"
      printf '%s' "$df_smoke_fail" | sed "s/^/  /; s/$df_tab/: /" >&2
      df_die 7 "smoke tests failed ($(printf '%s' "$df_smoke_fail" | wc -l | tr -d ' ') of $df_smoke_n checks)"
    fi
    rm -f "$df_final"
    df_smoke_link=
    df_say "smoke tests passed ($df_smoke_n checks)"
  fi
  # Plan: drift and legacy (read-only).
  df_classify
  if [ -n "$df_drift" ] && [ "$opt_on_drift" = abort ]; then
    df_aborted=drift
    df_exit=1
    df_say "locally modified managed files (--on-drift abort; nothing changed):$(printf '%s' "$df_drift" | tr '\n' ' ' | sed 's/^/ /')"
    return 0
  fi
  if [ "${opt_dry_run:-0}" = 1 ]; then
    # Report what would change.
    _df_dr_rest=$df_plan
    while [ -n "$_df_dr_rest" ]; do
      _df_dr_l=${_df_dr_rest%%"$df_nl"*}
      _df_dr_rest=${_df_dr_rest#*"$df_nl"}
      case ${_df_dr_l%%"$df_tab"*} in
        legacy | retired | drift)
          _df_dr_x=${_df_dr_l#*"$df_tab"}
          df_backed=$df_backed${_df_dr_x%%"$df_tab"*}$df_tab${_df_dr_l%%"$df_tab"*}$df_tab${_df_dr_x#*"$df_tab"}$df_nl
          ;;
      esac
    done
    df_secrets_file=$df_mu/secrets.env
    df_adopted=
    df_secret_lines=
    df_block_text=
    for _df_dr_f in .profile .bashrc .bash_profile; do
      case "$df_nl$df_legacy_list" in *"$df_nl$_df_dr_f$df_tab"*)
        df_adopt_secrets "$df_h/$_df_dr_f" "$_df_dr_f"
        df_adopt_block "$df_h/$_df_dr_f" "$_df_dr_f"
        ;;
      esac
    done
    case "$df_nl$df_legacy_list" in *"$df_nl.gitconfig$df_tab"*) df_adopt_gitconfig "$df_h/.gitconfig" dry || : ;; esac
    [ -z "$df_block_text" ] || df_block_moved=1
    df_secret_lines=
    return 0
  fi
  # 7. Rename, back up, adopt.
  df_checkpoint rename
  df_critical on
  mv "$df_stage" "$df_final" || df_die 4 "cannot rename $df_stage"
  df_stage_cleanup=
  df_backup_and_adopt
  # 8. Stubs, .gitconfig, .ssh/config.
  df_checkpoint stubs
  df_write_stubs "$df_final" "$df_plan"
  # 9. Swap current.
  df_checkpoint swap
  df_swap_current "$df_id"
  df_changed=1
  df_critical off
  df_checkpoint swap-mid
  df_say "activated $df_version ($df_id)"
  # 10. Trust, history, home-id, GC, packages.
  df_checkpoint trust
  df_trust_pin "$df_final"
  df_checkpoint history
  df_history "$df_action" "$df_prev_id" "$df_id" || df_warn "cannot append to state/history.log"
  df_checkpoint homeid
  df_home_id_write
  df_checkpoint gc
  df_gc
  if [ -n "$df_clone" ] && [ -z "${opt_source:-}" ]; then
    df_clone_checkout
  fi
  [ -z "$df_kept" ] || df_warn "kept locally modified managed files:$(printf '%s' "$df_kept" | tr '\n' ' ' | sed 's/^/ /')"
  if [ "${opt_no_packages:-0}" != 1 ]; then
    df_checkpoint packages
    df_packages_step "$df_final/generated"
  fi
  df_checkpoint end
  return 0
}

# df_clone_checkout: leave ~/.mu2edaq/bootstrap detached at the installed commit
# (INTERFACES 2), unless this very process runs from the clone at another commit.
df_clone_checkout() {
  _df_cc_head=$(df_git -C "$df_clone" rev-parse -q --verify HEAD 2>/dev/null) || _df_cc_head=
  [ "$_df_cc_head" = "$df_commit" ] && return 0
  case $df_rt/ in
    "$(cd -P "$df_clone" 2>/dev/null && pwd -P)"/*)
      df_note "the clone stays at ${_df_cc_head:-?}: this installer runs from it"
      return 0
      ;;
  esac
  df_git -C "$df_clone" checkout -q -f --detach "$df_commit" </dev/null >&2 3>&- ||
    df_warn "cannot check out $df_version in $df_clone"
}

df_cmd_install() {
  df_action='install'
  df_traps
  df_load_config >/dev/null 2>&1 || df_warn "knob configuration not loaded from $df_rt"
  df_setup_identity
  if [ "${opt_packages_only:-0}" = 1 ]; then
    df_install_reset
    df_result_fn=df_install_result
    df_tmp_make
    df_mkdir_mode "$df_mu" 750 || df_die 4 "cannot create $df_mu"
    DF_LOCK_PERSON=$df_person
    DF_LOCK_VERSION=-
    DF_LOCK_CMD="$df_prog install --packages-only"
    _df_ci_rc=0
    df_lock_acquire install 0 || _df_ci_rc=$?
    case $_df_ci_rc in
      0) df_lock_held=1 ;;
      3) df_die 3 "another install holds the lock: $(df_lock_state install)" ;;
      *) df_die 4 "cannot take the install lock (status $_df_ci_rc)" ;;
    esac
    df_current_state
    _df_ci_gen=$df_rt/generated
    [ "$df_cur_ok" = 1 ] && _df_ci_gen=$df_cur_dir/generated
    df_id=$df_cur_id
    df_packages_step "$_df_ci_gen"
  else
    df_install_run
  fi
  if [ "$df_json" = 1 ]; then
    df_install_result "$df_exit" >&3
  else
    df_install_text >&3
  fi
  exit "$df_exit"
}

# ---------------------------------------------------------------------------------------------
# update
# ---------------------------------------------------------------------------------------------
df_update_result() {
  printf '{"schema":"mu2edaq-dotfiles/update-check/1","ok":%s,"exit_code":%s,"error":%s,"installed":%s,"candidate":%s,"available":%s,"verified":%s,"signer_fpr":%s}\n' \
    "$(df_jbool "$([ "${1:-0}" -le 1 ] && echo 1)")" "${1:-0}" "$(df_jsn "$df_error")" \
    "$(df_jsn "${df_up_installed:-}")" "$(df_jsn "${df_up_candidate:-}")" \
    "$(df_jbool "${df_up_available:-0}")" "$(df_jbool "${df_verified:-0}")" "$(df_jsn "${df_signer:-}")"
}

df_cmd_update() {
  df_action='update'
  df_traps
  df_load_config >/dev/null 2>&1 || df_warn "knob configuration not loaded from $df_rt"
  df_setup_identity
  df_install_reset
  # The login prompt (DESIGN B.9) already asked the person: --from-prompt confirms.
  [ "${opt_from_prompt:-0}" = 1 ] && opt_yes=1
  df_result_fn=df_update_result
  [ "${opt_check:-0}" = 1 ] || df_result_fn=df_install_result
  df_tmp_make
  df_up_installed=
  df_up_candidate=
  df_up_available=0
  command -v git >/dev/null 2>&1 || df_die 4 "git is missing"
  df_clone=$df_clone_def
  df_git -C "$df_clone" rev-parse -q --git-dir >/dev/null 2>&1 ||
    df_die 4 "clone missing: run mu2edaq-dotfiles repair"
  df_current_state
  df_installed_read "$df_cur/INSTALLED.sh" || :
  df_up_installed=${df_iv_VERSION:-}
  # install.lock before the fetch: a forced fetch moves tag refs, which another process may be
  # verifying right now (the lock serialises every reader and writer of the clone's tags).
  DF_LOCK_PERSON=$df_person
  DF_LOCK_VERSION=${opt_to:--}
  DF_LOCK_CMD="$df_prog update"
  [ "${opt_check:-0}" = 1 ] && DF_LOCK_CMD="$df_prog update --check"
  _df_cu_rc=0
  df_lock_acquire install 0 || _df_cu_rc=$?
  case $_df_cu_rc in
    0) df_lock_held=1 ;;
    3) df_die 3 "another install holds the lock: $(df_lock_state install)" ;;
    *) df_die 4 "cannot take the install lock (status $_df_cu_rc)" ;;
  esac
  df_say "fetching release tags"
  df_git_net 60 -C "$df_clone" fetch -q --no-recurse-submodules --force origin '+refs/tags/v*:refs/tags/v*' \
    </dev/null 3>&- || df_die 5 "cannot fetch tags from the clone's origin"
  if [ -n "${opt_to:-}" ]; then
    df_git -C "$df_clone" rev-parse -q --verify "refs/tags/$opt_to" >/dev/null 2>&1 ||
      df_die 4 "tag $opt_to does not exist"
    df_up_candidate=$opt_to
  else
    # The newest annotated release tag above the installed one that verifies, as the update
    # check picks it: a stray lightweight or unsigned v-tag no longer blocks every update.
    _df_cu_above=
    df_is_strict_vtag "$df_up_installed" && _df_cu_above=$df_up_installed
    _df_cu_rc=0
    df_pick_verified "$df_clone" "$_df_cu_above" || _df_cu_rc=$?
    case $_df_cu_rc in
      0) df_up_candidate=$df_version ;;
      1)
        if [ -z "$_df_cu_above" ]; then df_die 4 "no annotated vX.Y.Z tag in the clone"; fi
        df_up_candidate=$df_up_installed
        ;;
      *)
        df_up_candidate=$(df_candidates "$df_clone" "$_df_cu_above" | head -n 1)
        df_die "$_df_cu_rc" "$df_vf_err"
        ;;
    esac
  fi
  if df_is_strict_vtag "$df_up_installed"; then
    case $(df_vercmp "$df_up_candidate" "$df_up_installed") in
      1) df_up_available=1 ;;
      -1)
        [ -n "${opt_to:-}" ] && df_die 4 "$opt_to is older than $df_up_installed: use rollback or install --allow-downgrade"
        ;;
    esac
  else
    df_up_available=1
  fi
  if [ "$df_up_available" = 0 ]; then
    if [ "$df_json" = 1 ]; then
      if [ "${opt_check:-0}" = 1 ]; then df_update_result 0 >&3; else df_install_result 0 >&3; fi
    else
      printf 'up to date: %s\n' "${df_up_installed:-none}" >&3
    fi
    exit 0
  fi
  if [ "${opt_check:-0}" = 1 ]; then
    df_verify "$df_clone" "$df_up_candidate"
    if [ "$df_json" = 1 ]; then
      df_update_result 0 >&3
    else
      printf 'update available: %s (installed %s), signature verified (signer %s)\n' \
        "$df_up_candidate" "${df_up_installed:-none}" "$df_signer" >&3
    fi
    exit 0
  fi
  opt_version=$df_up_candidate
  opt_source=
  df_install_run
  if [ "$df_json" = 1 ]; then
    df_install_result "$df_exit" >&3
  else
    df_install_text >&3
  fi
  exit "$df_exit"
}

# ---------------------------------------------------------------------------------------------
# repair, rollback, uninstall, disable, enable
# ---------------------------------------------------------------------------------------------
df_simple_result() {
  printf '{"schema":"mu2edaq-dotfiles/%s/1","ok":%s,"exit_code":%s,"error":%s,"home":%s,"release_id":%s,"previous_release":%s,"backup":%s,"restored":%s,"restored_from":%s,"removed":%s,"warnings":%s}\n' \
    "$df_action" "$(df_jbool "$([ "${1:-0}" -le 1 ] && echo 1)")" "${1:-0}" "$(df_jsn "$df_error")" \
    "$(df_jsn "${df_h:-}")" "$(df_jsn "${df_id:-}")" "$(df_jsn "${df_prev_id:-}")" "$(df_jsn "${df_bk_id:-}")" \
    "$(df_jarr "${df_restored:-}")" "$(df_jarr "${df_restored_from:-}")" "$(df_jarr "${df_removed:-}")" \
    "$(df_jarr "$df_warnings")"
}

df_lock_for() {
  DF_LOCK_PERSON=$df_person
  DF_LOCK_VERSION=-
  DF_LOCK_CMD="$df_prog $1"
  df_mkdir_mode "$df_mu" 750 || df_die 4 "cannot create $df_mu"
  _df_lf_rc=0
  df_lock_acquire install 0 || _df_lf_rc=$?
  case $_df_lf_rc in
    0) df_lock_held=1 ;;
    3) df_die 3 "another install holds the lock: $(df_lock_state install)" ;;
    *) df_die 4 "cannot take the install lock (status $_df_lf_rc)" ;;
  esac
}

# df_newest_release [EXCLUDE]: the newest complete release (by the UTC in its id).
df_newest_release() {
  for _df_nr_d in "$df_rel"/*; do
    df_release_complete "$_df_nr_d" || continue
    _df_nr_n=${_df_nr_d##*/}
    [ "$_df_nr_n" = "${1:-}" ] && continue
    _df_nr_t=${_df_nr_n##*-}
    df_is_utc "$_df_nr_t" || _df_nr_t=00000000T000000Z
    printf '%s %s\n' "$_df_nr_t" "$_df_nr_n"
  done | LC_ALL=C sort -r | head -n 1 | sed 's/^[^ ]* //'
}

# df_restore_managed FROM_DIR: make the managed files match FROM_DIR/home, backing up drifted
# ones (relative to the MANIFEST of the release current points to) first.
df_restore_managed() {
  _df_rm_from=$1
  df_restored=
  df_current_state
  _df_rm_man=
  [ "$df_cur_ok" = 1 ] && _df_rm_man=$df_cur_dir/MANIFEST
  for _df_rm_p in $df_stub_map; do
    _df_rm_n=${_df_rm_p%%:*}
    _df_rm_d=${_df_rm_p#*:}
    [ -f "$_df_rm_from/home/$_df_rm_n" ] || continue
    _df_rm_f=$df_h/$_df_rm_d
    if [ -f "$_df_rm_f" ] && [ ! -L "$_df_rm_f" ] && cmp -s "$_df_rm_f" "$_df_rm_from/home/$_df_rm_n"; then
      continue
    fi
    if [ -e "$_df_rm_f" ] || [ -L "$_df_rm_f" ]; then
      _df_rm_h=
      [ -n "$_df_rm_man" ] && _df_rm_h=$(df_manifest_hash "$_df_rm_man" "$_df_rm_d" 2>/dev/null)
      if [ -L "$_df_rm_f" ] || [ -z "$_df_rm_h" ] || [ "$(df_sha256 "$_df_rm_f" 2>/dev/null)" != "$_df_rm_h" ]; then
        df_backup_begin "$df_action"
        df_backup_file "$_df_rm_d" drift - || df_die 4 "cannot back up ~/$_df_rm_d"
        # "git config --global --add safe.directory" edits the managed file: keep those values.
        if [ "$_df_rm_d" = .gitconfig ]; then
          df_adopt_gitconfig "$_df_rm_f" || df_die 4 "cannot carry ~/.gitconfig settings over"
        fi
      fi
    fi
    _df_rm_mode=644
    if [ "$_df_rm_d" = .ssh/config ]; then
      _df_rm_mode=600
      if ! { mkdir -p "$df_h/.ssh" && chmod 700 "$df_h/.ssh"; }; then df_die 4 "cannot prepare ~/.ssh"; fi
    fi
    df_atomic_write "$_df_rm_f" "$_df_rm_mode" <"$_df_rm_from/home/$_df_rm_n" || df_die 4 "cannot write ~/$_df_rm_d"
    df_restored=$df_restored$_df_rm_d$df_nl
  done
}

df_cmd_repair() {
  df_action='repair'
  df_traps
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_install_reset
  df_result_fn=df_simple_result
  df_restored=
  df_removed=
  df_tmp_make
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  df_confirm "repair the login environment of $df_account in $df_h?"
  df_lock_for repair
  df_current_state
  df_prev_id=$df_cur_id
  if [ "$df_cur_ok" != 1 ]; then
    _df_cr_id=$(df_newest_release)
    [ -n "$_df_cr_id" ] || df_die 4 "nothing is installed in $df_h: run mu2edaq-dotfiles install"
    df_swap_current "$_df_cr_id"
    df_note "current now points to $_df_cr_id"
    df_current_state
  fi
  df_id=$df_cur_id
  df_installed_read "$df_cur_dir/INSTALLED.sh" || :
  df_integrity_scan "$df_h" "$df_cur_dir" || :
  # Release-internal damage cannot be undone from the release itself: reinstall its version
  # from the clone (a new, clean release), if that version is a verified tag.
  _df_cr_inner=$(printf '%s' "$df_int_findings" | grep -E '^(modified|missing) \.mu2edaq/releases/' || :)
  if [ -n "$_df_cr_inner" ] || [ "$df_int_state" != ok ]; then
    if df_is_strict_vtag "${df_iv_VERSION:-}" && [ -d "$df_clone_def" ]; then
      df_note "release $df_cur_id is damaged: reinstalling $df_iv_VERSION from the clone"
      opt_version=$df_iv_VERSION
      opt_source=
      opt_on_drift=backup
      opt_allow_downgrade=1
      opt_no_packages=1
      df_action='repair'
      df_install_run
      df_result_fn=df_simple_result
    else
      df_warn "release $df_cur_id is damaged and cannot be rebuilt here: run mu2edaq-dotfiles install --version V"
    fi
  fi
  # Unexpected files in the scanned release directories would be sourced: move them out.
  df_current_state
  df_integrity_scan "$df_h" "$df_cur_dir" || :
  for _df_cr_u in $(printf '%s' "$df_int_findings" | awk '$1 == "unexpected" && $2 ~ /^\.mu2edaq\/releases\// { print $2 }'); do
    df_backup_begin repair
    case $_df_cr_u in */*) df_mkdir_mode "$df_bk_dir/${_df_cr_u%/*}" 700 ;; esac
    if mv "$df_h/$_df_cr_u" "$df_bk_dir/$_df_cr_u"; then
      printf 'file=unexpected - %s\n' "$_df_cr_u" >>"$df_bk_dir/.mu2edaq-backup"
      df_removed=$df_removed$_df_cr_u$df_nl
    else
      df_warn "cannot move ~/$_df_cr_u out of the release"
    fi
  done
  [ -f "$df_h/.tcshrc" ] && df_warn "~/.tcshrc shadows ~/.cshrc for tcsh: move it to ~/.mu2edaq/local/ by hand"
  df_restore_managed "$df_cur_dir"
  df_id=$df_cur_id
  # The clone (B.11: "clone missing: run repair").
  if ! df_git -C "$df_clone_def" rev-parse -q --git-dir >/dev/null 2>&1; then
    if df_is_strict_vtag "${df_iv_VERSION:-}" && [ "$df_no_network" != 1 ]; then
      df_say "cloning ${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-} into ~/.mu2edaq/bootstrap"
      rm -rf "$df_clone_def.tmp.$$"
      if df_git_net 300 clone -q --no-checkout -- "${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-https://github.com/Mu2e/mu2edaq-bootstrap.git}" \
        "$df_clone_def.tmp.$$" </dev/null 3>&- && mv "$df_clone_def.tmp.$$" "$df_clone_def"; then
        # The work tree is code people are told to run (and a first install runs): check out only
        # the commit the installed verifier accepts for the installed tag, and only if it is the
        # installed commit. Otherwise the clone stays without a checkout.
        _df_rp_rc=0
        _df_rp_installed=${df_iv_COMMIT:-}
        df_verify_try "$df_clone_def" "$df_iv_VERSION" || _df_rp_rc=$?
        if [ "$_df_rp_rc" -eq 0 ] && [ -n "$_df_rp_installed" ] && [ "$df_commit" != "$_df_rp_installed" ]; then
          df_vf_err="$df_iv_VERSION in the new clone is $df_commit, the installed release is $_df_rp_installed"
          _df_rp_rc=6
        fi
        if [ "$_df_rp_rc" -eq 0 ]; then
          df_git -C "$df_clone_def" checkout -q --detach "$df_commit" </dev/null >&2 3>&- ||
            df_warn "cannot check out $df_iv_VERSION in the new clone"
        else
          df_warn "the new clone is left without a checkout: $df_vf_err"
          [ "$df_exit" -ge "$_df_rp_rc" ] || df_exit=$_df_rp_rc
        fi
      else
        rm -rf "$df_clone_def.tmp.$$"
        df_warn "cannot re-create the clone ~/.mu2edaq/bootstrap"
        df_exit=5
      fi
    else
      df_warn "the clone ~/.mu2edaq/bootstrap is missing"
    fi
  fi
  df_history repair "$df_prev_id" "$df_id" || df_warn "cannot append to state/history.log"
  if [ "$df_json" = 1 ]; then
    df_simple_result "$df_exit" >&3
  else
    {
      printf 'repaired %s in %s\n' "${df_id:-?}" "$df_h"
      [ -z "$df_restored" ] || printf '  restored:%s\n' "$(printf '%s' "$df_restored" | tr '\n' ' ' | sed 's/^/ /')"
      [ -z "$df_removed" ] || printf '  moved out of the release:%s\n' "$(printf '%s' "$df_removed" | tr '\n' ' ' | sed 's/^/ /')"
      [ -z "$df_bk_id" ] || printf '  backups in ~/.mu2edaq/backups/%s\n' "$df_bk_id"
    } >&3
  fi
  exit "$df_exit"
}

# df_previous_release: the release current replaced (history.log), else the newest other one.
df_previous_release() {
  _df_pr=
  if [ -r "$df_state/history.log" ]; then
    _df_pr=$(awk -v cur="$df_cur_id" '($2 == "install" || $2 == "update" || $2 == "repair" || $2 == "rollback") &&
      $4 == cur && $3 != "-" && $3 != cur { p = $3 } END { if (p != "") print p }' "$df_state/history.log")
  fi
  if [ -n "$_df_pr" ] && df_release_complete "$df_rel/$_df_pr"; then
    printf '%s\n' "$_df_pr"
    return 0
  fi
  df_newest_release "$df_cur_id"
}

df_cmd_rollback() {
  df_action='rollback'
  df_traps
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_install_reset
  df_result_fn=df_simple_result
  df_restored=
  df_removed=
  df_tmp_make
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  df_current_state
  if [ -n "${opt_to:-}" ]; then
    df_safe_path "$opt_to" || df_die 2 "bad release id: $opt_to"
    _df_rb_t=$opt_to
  else
    _df_rb_t=$(df_previous_release)
  fi
  [ -n "$_df_rb_t" ] || df_die 4 "no earlier release to roll back to"
  df_release_complete "$df_rel/$_df_rb_t" || df_die 4 "release $_df_rb_t does not exist or is incomplete"
  [ "$_df_rb_t" != "$df_cur_id" ] || df_die 4 "$_df_rb_t is already current"
  df_confirm "roll back ${df_cur_id:-nothing} -> $_df_rb_t in $df_h?"
  df_lock_for rollback
  df_prev_id=$df_cur_id
  df_restore_managed "$df_rel/$_df_rb_t"
  df_critical on
  df_swap_current "$_df_rb_t"
  df_critical off
  df_id=$_df_rb_t
  df_history rollback "$df_prev_id" "$df_id" || df_warn "cannot append to state/history.log"
  df_say "rolled back to $df_id (the pinned signers are unchanged)"
  if [ "$df_json" = 1 ]; then
    df_simple_result "$df_exit" >&3
  else
    printf 'rolled back %s -> %s\n' "${df_prev_id:--}" "$df_id" >&3
    [ -z "$df_bk_id" ] || printf '  locally modified files backed up to ~/.mu2edaq/backups/%s\n' "$df_bk_id" >&3
  fi
  exit "$df_exit"
}

# df_restore_plan latest|UTC: write $df_tmp/restore.list, lines "<backup id> <path>", of the
# files uninstall --restore puts back. UTC: every file of that backup. latest: the legacy files
# (what the account had before mu2edaq-dotfiles) over ALL backups, the newest copy of each path
# winning, so an interrupted first install followed by a rerun (which splits the legacy
# originals over two backups) still restores everything; without any legacy entry, the newest
# backup. Status 1 when there is nothing to restore.
df_restore_plan() {
  : >"$df_tmp/restore.list"
  if [ "$1" != latest ]; then
    if ! df_is_utc "$1" || [ ! -d "$df_bk/$1" ]; then return 1; fi
    (cd "$df_bk/$1" && find . \( -type f -o -type l \) ! -name .mu2edaq-backup) | sed 's|^\./||' |
      LC_ALL=C sort | sed "s|^|$1 |" >"$df_tmp/restore.list"
    [ -s "$df_tmp/restore.list" ]
    return
  fi
  _df_rp_newest=
  for _df_rp_d in "$df_bk"/*; do
    _df_rp_n=${_df_rp_d##*/}
    if [ ! -d "$_df_rp_d" ] || ! df_is_utc "$_df_rp_n"; then continue; fi
    _df_rp_newest=$_df_rp_n
    [ -r "$_df_rp_d/.mu2edaq-backup" ] || continue
    sed -n 's/^file=legacy [^ ]* //p' "$_df_rp_d/.mu2edaq-backup" | while IFS= read -r _df_rp_p; do
      if [ -e "$_df_rp_d/$_df_rp_p" ] || [ -L "$_df_rp_d/$_df_rp_p" ]; then
        printf '%s %s\n' "$_df_rp_n" "$_df_rp_p"
      fi
    done
  done >"$df_tmp/restore.all"
  if [ -s "$df_tmp/restore.all" ]; then
    awk '{ last[$2] = $1 } END { for (p in last) print last[p] " " p }' "$df_tmp/restore.all" |
      LC_ALL=C sort -k 2 >"$df_tmp/restore.list"
    return 0
  fi
  [ -n "$_df_rp_newest" ] || return 1
  df_restore_plan "$_df_rp_newest"
}

df_cmd_uninstall() {
  df_action='uninstall'
  df_traps
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_install_reset
  df_result_fn=df_simple_result
  df_restored=
  df_removed=
  df_tmp_make
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  _df_un_from=
  df_restored_from=
  if [ -n "${opt_restore:-}" ]; then
    df_restore_plan "$opt_restore" || df_die 4 "no backup ${opt_restore#latest} to restore in $df_bk"
    _df_un_from=$(awk '{ print $1 }' "$df_tmp/restore.list" | LC_ALL=C sort -u)
    df_restored_from=$_df_un_from$df_nl
  fi
  df_confirm "remove the managed login files of $df_account in $df_h${_df_un_from:+ and restore backups $(printf '%s' "$_df_un_from" | tr '\n' ' ')}?"
  df_lock_for uninstall
  df_current_state
  df_prev_id=$df_cur_id
  _df_un_man=
  [ "$df_cur_ok" = 1 ] && _df_un_man=$df_cur_dir/MANIFEST
  df_critical on
  for _df_un_p in $df_stub_map; do
    _df_un_d=${_df_un_p#*:}
    _df_un_f=$df_h/$_df_un_d
    [ -e "$_df_un_f" ] || [ -L "$_df_un_f" ] || continue
    _df_un_h=
    [ -n "$_df_un_man" ] && _df_un_h=$(df_manifest_hash "$_df_un_man" "$_df_un_d" 2>/dev/null)
    if [ -n "$_df_un_h" ] && [ ! -L "$_df_un_f" ] && [ "$(df_sha256 "$_df_un_f" 2>/dev/null)" = "$_df_un_h" ]; then
      :
    else
      _df_un_first=
      IFS= read -r _df_un_first <"$_df_un_f" 2>/dev/null || :
      if [ -z "$_df_un_h" ] && [ "$_df_un_first" != "$df_stub_header" ]; then
        continue # not ours: never managed, left alone
      fi
      df_backup_begin uninstall
      df_backup_file "$_df_un_d" drift - || df_die 4 "cannot back up ~/$_df_un_d"
    fi
    rm -f "$_df_un_f" || df_die 4 "cannot remove ~/$_df_un_d"
    df_removed=$df_removed$_df_un_d$df_nl
  done
  if [ -L "$df_cur" ]; then
    rm -f "$df_cur" || df_die 4 "cannot remove $df_cur"
  fi
  if [ -d "$df_rel" ]; then
    rm -rf "${df_rel:?}" || df_warn "cannot remove $df_rel completely"
  fi
  if [ -n "$_df_un_from" ]; then
    while read -r _df_un_b _df_un_r; do
      df_safe_path "$_df_un_r" || continue
      _df_un_s=$df_bk/$_df_un_b/$_df_un_r
      _df_un_t=$df_h/$_df_un_r
      if [ -e "$_df_un_t" ] || [ -L "$_df_un_t" ]; then
        if [ -f "$_df_un_t" ] && [ ! -L "$_df_un_t" ] && [ ! -L "$_df_un_s" ] && cmp -s "$_df_un_t" "$_df_un_s"; then
          continue
        fi
        df_backup_begin uninstall
        df_backup_file "$_df_un_r" replaced - || df_die 4 "cannot back up ~/$_df_un_r"
      fi
      case $_df_un_r in
        .ssh/*) mkdir -p "$df_h/.ssh" && chmod 700 "$df_h/.ssh" ;;
        */*) mkdir -p "$df_h/${_df_un_r%/*}" ;;
      esac
      rm -f "$_df_un_t"
      if [ -L "$_df_un_s" ]; then
        ln -s "$(readlink "$_df_un_s")" "$_df_un_t" || df_die 4 "cannot restore ~/$_df_un_r"
      else
        cp -p "$_df_un_s" "$_df_un_t" || df_die 4 "cannot restore ~/$_df_un_r"
      fi
      df_restored=$df_restored$_df_un_r$df_nl
    done <"$df_tmp/restore.list"
  fi
  df_critical off
  df_id=
  df_history uninstall "$df_prev_id" - || df_warn "cannot append to state/history.log"
  if [ "$df_json" = 1 ]; then
    df_simple_result "$df_exit" >&3
  else
    {
      printf 'uninstalled from %s\n' "$df_h"
      [ -z "$df_removed" ] || printf '  removed:%s\n' "$(printf '%s' "$df_removed" | tr '\n' ' ' | sed 's/^/ /')"
      [ -z "$_df_un_from" ] || printf '  restored from ~/.mu2edaq/backups/ (%s):%s\n' \
        "$(printf '%s' "$_df_un_from" | tr '\n' ' ' | sed 's/ $//')" "$(printf '%s' "$df_restored" | tr '\n' ' ' | sed 's/^/ /')"
      [ -z "$df_bk_id" ] || printf '  files that differed were backed up to ~/.mu2edaq/backups/%s\n' "$df_bk_id"
    } >&3
  fi
  exit "$df_exit"
}

# disable / enable: the kill switches of stub API 1. No lock: they must work while an install
# hangs.
df_cmd_switch() {
  df_action=$1
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  _df_sw_f=$df_mu/disable
  [ "${opt_host:-0}" = 1 ] && _df_sw_f=$df_mu/disable.$df_short
  df_mkdir_mode "$df_mu" 750 || df_die 4 "cannot create $df_mu"
  if [ "$1" = disable ]; then
    : >>"$_df_sw_f" || df_die 4 "cannot create $_df_sw_f"
    printf 'disabled: %s exists; new shells start in SAFE MODE\n' "${_df_sw_f#"$df_h"/}" >&3
  else
    rm -f "$_df_sw_f" || df_die 4 "cannot remove $_df_sw_f"
    printf 'enabled: %s removed\n' "${_df_sw_f#"$df_h"/}" >&3
    [ "${opt_host:-0}" = 1 ] || [ ! -e "$df_mu/disable.$df_short" ] ||
      printf '  note: %s still exists (enable --host)\n' ".mu2edaq/disable.$df_short" >&3
  fi
  df_current_state
  df_history "$1" "${df_cur_id:--}" "${df_cur_id:--}" || :
  exit 0
}
