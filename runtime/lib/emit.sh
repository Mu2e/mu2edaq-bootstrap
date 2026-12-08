# shellcheck shell=sh
# mu2edaq-bootstrap runtime/lib/emit.sh: build shell code for the caller to eval (stream A0).
#
# Sourced by the helpers that print "--sh" / "--csh" code (mu2edaq-session, -identity,
# -secrets, -dotenv). POSIX sh, builtins only. Contract: docs/INTERFACES.md sections 6 and 7.
#
# Every statement is one line ending in ";", because tcsh consumes the code as
#   eval "`helper --csh`"
# which joins the lines into one. The sh side consumes it as  eval "$(helper --sh)".
#
# Functions (status 0 when the statement was emitted)
#   df_emit_init sh|csh [FD]   Select the dialect, and the file descriptor the code is
#                              written to (default 1). A helper that moved its stdout away,
#                              as in "exec 3>&1 1>&2", calls  df_emit_init sh 3. Status 2 on
#                              bad arguments. Before any df_emit_init the dialect is sh, fd 1.
#   df_emit_export NAME VALUE  sh: export NAME='VALUE';   csh: setenv NAME 'VALUE';
#   df_emit_var NAME VALUE     A shell variable that is not exported.
#                              sh: NAME='VALUE';   csh: set NAME='VALUE';
#   df_emit_unset NAME         sh: unset NAME;   csh: unsetenv NAME; unset NAME;
#                              (csh keeps environment and shell variables apart; both go.)
#   df_emit_note MSG...        Write "<prog>: MSG" to stderr, never to the code stream.
#
# Quoting. Values are always single-quoted. In sh a ' inside a value becomes '\'' and every
# value can be represented, newlines included. tcsh cannot quote some characters reliably,
# so for csh a value containing ' ! \ ` $ or a newline is dropped: nothing is emitted for
# that variable, a note names the variable (never the value, which may be a secret) and the
# status is 1. NAME must match [A-Za-z_][A-Za-z0-9_]*; anything else is refused the same way,
# since the code is eval'ed.

_df_emit_mode='sh'
_df_emit_fd=1

df_emit_init() {
  case ${1:-} in
    sh | csh) ;;
    *) return 2 ;;
  esac
  case ${2:-1} in
    '' | *[!0-9]*) return 2 ;;
  esac
  _df_emit_mode=$1
  _df_emit_fd=${2:-1}
  return 0
}

df_emit_note() {
  printf '%s: %s\n' "${0##*/}" "$*" >&2
  return 0
}

# _df_emit_name NAME: status 0 if NAME may be emitted; otherwise a note and status 1.
_df_emit_name() {
  case ${1:-} in
    '' | [0-9]* | *[!A-Za-z0-9_]*)
      df_emit_note "refusing to emit invalid variable name '${1:-}'"
      return 1
      ;;
  esac
  return 0
}

# _df_emit_csh_ok NAME VALUE: status 0 if VALUE can be single-quoted for tcsh.
_df_emit_csh_ok() {
  case ${2-} in
    *"'"* | *'!'* | *\\* | *'`'* | *'$'* | *'
'*)
      df_emit_note "$1 not set: its value contains a character csh cannot quote (' ! \\ \` \$ or newline)"
      return 1
      ;;
  esac
  return 0
}

# _df_emit_sq VALUE: set _df_eq to VALUE with each ' replaced by '\'' (sh only).
_df_emit_sq() {
  _df_eq=
  _df_er=${1-}
  while :; do
    case $_df_er in
      *"'"*)
        _df_eq=$_df_eq${_df_er%%"'"*}"'\\''"
        _df_er=${_df_er#*"'"}
        ;;
      *)
        _df_eq=$_df_eq$_df_er
        break
        ;;
    esac
  done
  unset _df_er
}

df_emit_export() {
  _df_emit_name "${1:-}" || return 1
  if [ "$_df_emit_mode" = csh ]; then
    _df_emit_csh_ok "$1" "${2-}" || return 1
    printf "setenv %s '%s';\n" "$1" "${2-}" >&"$_df_emit_fd"
  else
    _df_emit_sq "${2-}"
    printf "export %s='%s';\n" "$1" "$_df_eq" >&"$_df_emit_fd"
    unset _df_eq
  fi
  return 0
}

df_emit_var() {
  _df_emit_name "${1:-}" || return 1
  if [ "$_df_emit_mode" = csh ]; then
    _df_emit_csh_ok "$1" "${2-}" || return 1
    printf "set %s='%s';\n" "$1" "${2-}" >&"$_df_emit_fd"
  else
    _df_emit_sq "${2-}"
    printf "%s='%s';\n" "$1" "$_df_eq" >&"$_df_emit_fd"
    unset _df_eq
  fi
  return 0
}

df_emit_unset() {
  _df_emit_name "${1:-}" || return 1
  if [ "$_df_emit_mode" = csh ]; then
    printf 'unsetenv %s; unset %s;\n' "$1" "$1" >&"$_df_emit_fd"
  else
    printf 'unset %s;\n' "$1" >&"$_df_emit_fd"
  fi
  return 0
}
