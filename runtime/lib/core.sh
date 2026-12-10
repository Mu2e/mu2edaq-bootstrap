# shellcheck shell=sh
# mu2edaq-bootstrap runtime/lib/core.sh: in-shell helpers for the login drivers (stream A0).
#
# Sourced, never executed, by init/bash.sh, init/sh.sh and init/shrc.sh before any fragment,
# and by lib/common.sh in helper processes. Contract: docs/INTERFACES.md sections 0, 4, 5, 6.
#
# Rules (tests/shell/test_A0_core.py enforces them):
#  - POSIX sh and BUILTINS ONLY: no command substitution, no subshell, no external command.
#    Login shells source this file in every invocation, including scp, sftp and otsdaq.
#  - Sourcing only defines functions: it prints nothing, reads nothing and returns 0.
#  - Safe under bash 3.2 to 5.2, dash and bash --posix, also with set -u (and set -e) active.
#  - Every function returns 0 on success. Temporaries are named _df_* and are unset before
#    returning. What stays behind: the knob variables, _df_frag (df_frag_pick) and
#    _df_trace_prev (df_trace).
#
# Functions
#  df_path_prepend VAR DIR...  Prepend each DIR that VAR (a colon list such as PATH) lacks,
#                              keeping the order of the arguments: "df_path_prepend PATH /a /b"
#                              gives /a:/b:$PATH. A DIR argument may itself be a colon list
#                              (pass a knob value as is). Relative and empty entries are
#                              ignored: they would put the working directory on PATH.
#                              Directories already present stay where they are, and the rest
#                              of VAR is kept verbatim, including empty elements such as the
#                              trailing ":" of MANPATH that keeps man-db's defaults. An empty
#                              VAR becomes the new list with no trailing ":" (12-manpath adds it).
#                              VAR is not exported here.
#  df_path_append VAR DIR...   Same, appending at the end: $VAR:/a:/b.
#  df_path_dedup VAR           Remove repeated elements, keeping the first occurrence of each
#                              (an empty element counts as one element).
#  df_cfg_load env|all         Resolve the knobs MU2EDAQ_DOTFILES_* (INTERFACES 5) as shell
#                              variables, never exported. A knob that is already set to a
#                              non-empty value wins (the real environment, or an earlier
#                              df_cfg_load in this shell); then ~/.mu2edaq/dotfiles.env; then
#                              $_mu2edaq_rt/generated/env.sh ("env") or env.sh + config.sh
#                              ("all"); then the built-in defaults below. An empty value counts
#                              as unset at every level. "env" resolves the ENV-phase knobs
#                              PATH_PREPEND PATH_APPEND MANPATH_PREPEND SKIP TRACE (plus any
#                              knob dotfiles.env sets); "all" resolves every knob.
#                              The caller sets _mu2edaq_rt to the release directory first;
#                              without it the generated files are skipped. "env" also restarts
#                              the df_trace clock.
#  df_frag_pick FILE           Return 0 if fragment FILE should be sourced, and set _df_frag
#                              to the file to source: the NN-name.bash twin of NN-name.sh when
#                              running under bash (not in posix mode) and the twin is a
#                              readable regular file, else FILE itself if it is one. Return 1
#                              (and set _df_frag empty) when the fragment name, FILE's base
#                              name without .sh/.bash, is listed in MU2EDAQ_DOTFILES_SKIP, or
#                              when nothing readable is found (an unmatched glob, for example).
#                              Usage:  df_frag_pick "$f" || continue; . "$_df_frag"
#  df_trace LABEL              If MU2EDAQ_DOTFILES_TRACE=1 and the shell is interactive, write
#                              "mu2edaq-dotfiles: trace <ms since previous trace> ms  LABEL" to
#                              stderr. The time needs $EPOCHREALTIME (bash 5); other shells
#                              print the label only. Otherwise silent.
#
# dotfiles.env grammar (INTERFACES 9.6) as applied here; mu2edaq-dotenv and doctor must agree:
#  - Lines are read raw ("read -r"); the last line may lack its newline.
#  - Only lines that start in column 1 with MU2EDAQ_DOTFILES_<KNOB>= count, where <KNOB> is
#    [A-Z0-9_]+. Every other line (comment, blank, "export X=...", indented) is ignored.
#  - In the value, "#" starts a comment ("#" is not a value character); then leading and
#    trailing white space, including the CR of a CRLF file, is removed.
#  - The value must then consist of [A-Za-z0-9 _./:@%+=,~-] only, else the line is ignored.
#  - A leading "~/" becomes "$HOME/". Nothing else is expanded and no quotes are removed.
#  - MU2EDAQ_DOTFILES_DISABLE is ignored here: it is honoured from the environment only.
#  - If a knob appears on several lines, the last valid line wins. An empty value counts as
#    unset, so the generated and built-in defaults then apply.

# _df_isname NAME: status 0 if NAME is a valid shell variable name.
_df_isname() {
  case ${1:-} in
    '' | [0-9]* | *[!A-Za-z0-9_]*) return 1 ;;
  esac
  return 0
}

# _df_path_add MODE VAR DIR...: shared body of df_path_prepend (MODE=pre) and df_path_append.
_df_path_add() {
  _df_pm=$1
  _df_pv=$2
  shift 2
  _df_pcur=
  eval "_df_pcur=\${$_df_pv:-}"
  _df_pnew=
  for _df_parg do
    _df_prest=$_df_parg
    while [ -n "$_df_prest" ]; do
      case $_df_prest in
        *:*)
          _df_pd=${_df_prest%%:*}
          _df_prest=${_df_prest#*:}
          ;;
        *)
          _df_pd=$_df_prest
          _df_prest=
          ;;
      esac
      case $_df_pd in /*) ;; *) continue ;; esac
      case ":$_df_pcur:" in *":$_df_pd:"*) continue ;; esac
      case ":$_df_pnew:" in *":$_df_pd:"*) continue ;; esac
      _df_pnew=${_df_pnew:+$_df_pnew:}$_df_pd
    done
  done
  if [ -n "$_df_pnew" ]; then
    if [ "$_df_pm" = pre ]; then
      eval "$_df_pv=\$_df_pnew\${_df_pcur:+:\$_df_pcur}"
    else
      eval "$_df_pv=\${_df_pcur:+\$_df_pcur:}\$_df_pnew"
    fi
  fi
  unset _df_pm _df_pv _df_pcur _df_pnew _df_parg _df_prest _df_pd
  return 0
}

df_path_prepend() {
  _df_isname "${1:-}" || return 1
  _df_path_add pre "$@"
}

df_path_append() {
  _df_isname "${1:-}" || return 1
  _df_path_add post "$@"
}

df_path_dedup() {
  _df_isname "${1:-}" || return 1
  eval "_df_drest=\${$1:-}"
  if [ -n "$_df_drest" ]; then
    # The sentinel ":" makes the loop see a trailing empty element ("a:b:" -> a, b, "").
    _df_drest=$_df_drest:
    _df_dout=
    _df_dfirst=1
    _df_dseen=:
    while [ -n "$_df_drest" ]; do
      _df_dd=${_df_drest%%:*}
      _df_drest=${_df_drest#*:}
      case $_df_dseen in *":$_df_dd:"*) continue ;; esac
      _df_dseen=$_df_dseen$_df_dd:
      if [ -n "$_df_dfirst" ]; then
        _df_dout=$_df_dd
        _df_dfirst=
      else
        _df_dout=$_df_dout:$_df_dd
      fi
    done
    eval "$1=\$_df_dout"
  fi
  unset _df_drest _df_dout _df_dfirst _df_dseen _df_dd
  return 0
}

# _df_cfg_dotenv: apply ~/.mu2edaq/dotfiles.env (grammar in the header).
_df_cfg_dotenv() {
  [ -n "${HOME:-}" ] || return 0
  _df_ef=$HOME/.mu2edaq/dotfiles.env
  if [ -f "$_df_ef" ] && [ -r "$_df_ef" ]; then
    _df_eown=' '
    _df_el=
    while IFS= read -r _df_el || [ -n "$_df_el" ]; do
      case $_df_el in
        MU2EDAQ_DOTFILES_DISABLE=* | MU2EDAQ_DOTFILES_=*) continue ;;
        MU2EDAQ_DOTFILES_?*=*) ;;
        *) continue ;;
      esac
      _df_ek=${_df_el%%=*}
      case $_df_ek in *[!A-Z0-9_]*) continue ;; esac
      _df_ev=${_df_el#*=}
      _df_ev=${_df_ev%%#*}
      while :; do
        case $_df_ev in [[:space:]]*) _df_ev=${_df_ev#?} ;; *) break ;; esac
      done
      while :; do
        case $_df_ev in *[[:space:]]) _df_ev=${_df_ev%?} ;; *) break ;; esac
      done
      case $_df_ev in *[!A-Za-z0-9\ _./:@%+=,~-]*) continue ;; esac
      # A literal "~/" prefix (no tilde expansion intended here).
      # shellcheck disable=SC2088
      case $_df_ev in '~/'*) _df_ev=$HOME/${_df_ev#??} ;; esac
      case $_df_eown in
        *" $_df_ek "*) ;;
        *)
          # First line for this knob: it applies only if the knob is still unset or empty.
          eval "_df_ecur=\${$_df_ek:-}"
          [ -z "$_df_ecur" ] || continue
          _df_eown="$_df_eown$_df_ek "
          ;;
      esac
      eval "$_df_ek=\$_df_ev"
    done 2>/dev/null <"$_df_ef"
  fi
  unset _df_ef _df_eown _df_el _df_ek _df_ev _df_ecur
  return 0
}

# _df_cfg_builtin env|all: the built-in defaults, applied to knobs that are still unset or
# empty. They mirror config/defaults.yaml; tests/shell/test_A0_core.py checks that they agree.
# The knobs are read by the drivers and fragments, not here.
# shellcheck disable=SC2034
_df_cfg_builtin() {
  _df_bh=${HOME:-}
  [ -n "${MU2EDAQ_DOTFILES_PATH_PREPEND:-}" ] || MU2EDAQ_DOTFILES_PATH_PREPEND=$_df_bh/.local/bin
  [ -n "${MU2EDAQ_DOTFILES_PATH_APPEND:-}" ] || MU2EDAQ_DOTFILES_PATH_APPEND=$_df_bh/bin
  [ -n "${MU2EDAQ_DOTFILES_MANPATH_PREPEND:-}" ] ||
    MU2EDAQ_DOTFILES_MANPATH_PREPEND=$_df_bh/.local/share/man:$_df_bh/man
  [ -n "${MU2EDAQ_DOTFILES_SKIP:-}" ] || MU2EDAQ_DOTFILES_SKIP=
  [ -n "${MU2EDAQ_DOTFILES_TRACE:-}" ] || MU2EDAQ_DOTFILES_TRACE=0
  if [ "${1:-}" = all ]; then
    [ -n "${MU2EDAQ_DOTFILES_BANNER:-}" ] || MU2EDAQ_DOTFILES_BANNER=login
    [ -n "${MU2EDAQ_DOTFILES_KRB:-}" ] || MU2EDAQ_DOTFILES_KRB=on
    [ -n "${MU2EDAQ_DOTFILES_KRB_GROUP_KINIT:-}" ] || MU2EDAQ_DOTFILES_KRB_GROUP_KINIT=login
    [ -n "${MU2EDAQ_DOTFILES_KRB_PURGE_SHARED:-}" ] || MU2EDAQ_DOTFILES_KRB_PURGE_SHARED=always
    [ -n "${MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR:-}" ] || MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR=$_df_bh/.krb5
    [ -n "${MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB:-}" ] ||
      MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB=mu2edaq.keytab
    [ -n "${MU2EDAQ_DOTFILES_KRB_PRINCIPAL:-}" ] || MU2EDAQ_DOTFILES_KRB_PRINCIPAL=
    [ -n "${MU2EDAQ_DOTFILES_KRB_REALM:-}" ] || MU2EDAQ_DOTFILES_KRB_REALM=FNAL.GOV
    [ -n "${MU2EDAQ_DOTFILES_KRB_TIMEOUT:-}" ] || MU2EDAQ_DOTFILES_KRB_TIMEOUT=5
    [ -n "${MU2EDAQ_DOTFILES_KRB_COLLECTION_PERSON:-}" ] || MU2EDAQ_DOTFILES_KRB_COLLECTION_PERSON=ssh-login
    [ -n "${MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW:-}" ] || MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW=120
    [ -n "${MU2EDAQ_DOTFILES_IDENTITY_AUTO:-}" ] || MU2EDAQ_DOTFILES_IDENTITY_AUTO=on
    [ -n "${MU2EDAQ_DOTFILES_IDENTITY_BIND:-}" ] || MU2EDAQ_DOTFILES_IDENTITY_BIND='tty'
    [ -n "${MU2EDAQ_DOTFILES_VAULT_ADDR:-}" ] ||
      MU2EDAQ_DOTFILES_VAULT_ADDR=https://mu2e-mgr-01.fnal.gov:8200
    [ -n "${MU2EDAQ_DOTFILES_VAULT_KV_MOUNT:-}" ] || MU2EDAQ_DOTFILES_VAULT_KV_MOUNT=mu2edaq
    [ -n "${MU2EDAQ_DOTFILES_VAULT_AUTH_PATH:-}" ] ||
      MU2EDAQ_DOTFILES_VAULT_AUTH_PATH=auth/kerberos/login
    [ -n "${MU2EDAQ_DOTFILES_VAULT_LOGIN:-}" ] || MU2EDAQ_DOTFILES_VAULT_LOGIN=off
    [ -n "${MU2EDAQ_DOTFILES_VAULT_SECRETS:-}" ] || MU2EDAQ_DOTFILES_VAULT_SECRETS=off
    [ -n "${MU2EDAQ_DOTFILES_VAULT_TIMEOUT:-}" ] || MU2EDAQ_DOTFILES_VAULT_TIMEOUT=3
    [ -n "${MU2EDAQ_DOTFILES_UPDATE_MODE:-}" ] || MU2EDAQ_DOTFILES_UPDATE_MODE=prompt
    [ -n "${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-}" ] ||
      MU2EDAQ_DOTFILES_UPDATE_REMOTE=https://github.com/Mu2e/mu2edaq-bootstrap.git
    [ -n "${MU2EDAQ_DOTFILES_UPDATE_INTERVAL_H:-}" ] || MU2EDAQ_DOTFILES_UPDATE_INTERVAL_H=24
    [ -n "${MU2EDAQ_DOTFILES_UPDATE_RETRY_H:-}" ] || MU2EDAQ_DOTFILES_UPDATE_RETRY_H=4
    [ -n "${MU2EDAQ_DOTFILES_PROMPT_TIMEOUT:-}" ] || MU2EDAQ_DOTFILES_PROMPT_TIMEOUT=15
    [ -n "${MU2EDAQ_DOTFILES_SNOOZE_H:-}" ] || MU2EDAQ_DOTFILES_SNOOZE_H=24
    [ -n "${MU2EDAQ_DOTFILES_INTEGRITY:-}" ] || MU2EDAQ_DOTFILES_INTEGRITY=on
    [ -n "${MU2EDAQ_DOTFILES_SECRETS_FILE:-}" ] ||
      MU2EDAQ_DOTFILES_SECRETS_FILE=$_df_bh/.mu2edaq/secrets.env
  fi
  unset _df_bh
  return 0
}

df_cfg_load() {
  case ${1:-} in
    env)
      _df_cmode='env'
      _df_trace_mark
      ;;
    all) _df_cmode='all' ;;
    *) return 2 ;;
  esac
  _df_cfg_dotenv
  if [ -n "${_mu2edaq_rt:-}" ]; then
    _df_cgen=$_mu2edaq_rt/generated
    if [ -f "$_df_cgen/env.sh" ] && [ -r "$_df_cgen/env.sh" ]; then
      # shellcheck source=/dev/null
      . "$_df_cgen/env.sh"
    fi
    if [ "$_df_cmode" = all ] && [ -f "$_df_cgen/config.sh" ] && [ -r "$_df_cgen/config.sh" ]; then
      # shellcheck source=/dev/null
      . "$_df_cgen/config.sh"
    fi
  fi
  _df_cfg_builtin "$_df_cmode"
  _df_clabel="df_cfg_load $_df_cmode"
  unset _df_cmode _df_cgen
  df_trace "$_df_clabel"
  unset _df_clabel
  return 0
}

df_frag_pick() {
  _df_frag=
  _df_ff=${1:-}
  if [ -n "$_df_ff" ]; then
    _df_fn=${_df_ff##*/}
    _df_fn=${_df_fn%.sh}
    _df_fn=${_df_fn%.bash}
    case " ${MU2EDAQ_DOTFILES_SKIP:-} " in
      *" $_df_fn "*) _df_ff= ;;
    esac
  fi
  if [ -n "$_df_ff" ]; then
    # Prefer NN-name.bash under bash, but not in posix mode: that is the sh driver's path
    # (EL's /bin/sh is bash) and bash-only syntax may not parse there.
    # shellcheck disable=SC3028  # BASH_VERSION and SHELLOPTS exist in bash only; tested at run time
    if [ -n "${BASH_VERSION:-}" ]; then
      case :${SHELLOPTS:-}: in
        *:posix:*) ;;
        *)
          case $_df_ff in
            *.sh)
              if [ -f "${_df_ff%.sh}.bash" ] && [ -r "${_df_ff%.sh}.bash" ]; then
                _df_frag=${_df_ff%.sh}.bash
              fi
              ;;
          esac
          ;;
      esac
    fi
    if [ -z "$_df_frag" ] && [ -f "$_df_ff" ] && [ -r "$_df_ff" ]; then
      _df_frag=$_df_ff
    fi
  fi
  unset _df_ff _df_fn
  [ -n "$_df_frag" ]
}

# _df_trace_mark: set _df_trace_prev to now in microseconds (bash 5 $EPOCHREALTIME), else "".
_df_trace_mark() {
  # shellcheck disable=SC3028  # EPOCHREALTIME is bash 5 only; empty elsewhere
  _df_trace_prev=${EPOCHREALTIME:-}
  case $_df_trace_prev in
    *[.,]*) _df_trace_prev=${_df_trace_prev%%[.,]*}${_df_trace_prev#*[.,]} ;;
    *) _df_trace_prev= ;;
  esac
  case $_df_trace_prev in '' | 0* | *[!0-9]*) _df_trace_prev= ;; esac
  return 0
}

df_trace() {
  case ${MU2EDAQ_DOTFILES_TRACE:-0} in 1) ;; *) return 0 ;; esac
  case $- in *i*) ;; *) return 0 ;; esac
  _df_tprev=${_df_trace_prev:-}
  case $_df_tprev in '' | 0* | *[!0-9]*) _df_tprev= ;; esac
  _df_trace_mark
  if [ -n "$_df_trace_prev" ] && [ -n "$_df_tprev" ]; then
    _df_tus=$((_df_trace_prev - _df_tprev))
    [ "$_df_tus" -ge 0 ] || _df_tus=0
    printf 'mu2edaq-dotfiles: trace %6d.%03d ms  %s\n' \
      "$((_df_tus / 1000))" "$((_df_tus % 1000))" "${1:-}" >&2
  else
    printf 'mu2edaq-dotfiles: trace %s\n' "${1:-}" >&2
  fi
  unset _df_tprev _df_tus
  return 0
}
