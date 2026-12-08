# shellcheck shell=sh
# mu2edaq-bootstrap init/shrc.sh: the $ENV file of interactive sh (stream A1). init/sh.sh and
# sh.d/14-env export ENV=$HOME/.mu2edaq/current/init/shrc.sh. Interactive sh reads it: dash -i,
# sh -i on EL (bash, before it enters posix mode), bash --posix -i of bash 4 and later. An
# interactive login sh reads it after ~/.profile, in the same process: then it does nothing.
# Contract: docs/INTERFACES.md sections 3 and 4.
#
# The same re-entry guard and kill switches as the ~/.profile stub; then init/sh.sh as a
# non-login shell. POSIX sh, builtins only. No "return" here: dash reads $ENV outside any
# function or dot script.
if [ -z "${_mu2edaq_rc:-}" ] && [ -z "${_mu2edaq_sh_done:-}" ] && [ -n "${HOME:-}" ]; then
  case $- in
    *i*)
      _mu2edaq_rc=1
      _mu2edaq_safe=
      case ${MU2EDAQ_DOTFILES_DISABLE:-} in '' | 0) ;; *) _mu2edaq_safe='env' ;; esac
      if [ -z "$_mu2edaq_safe" ]; then
        # shellcheck disable=SC3028
        case ${BASH_EXECUTION_STRING:-} in *MU2EDAQ_DOTFILES_DISABLE=1*) _mu2edaq_safe='cmdline' ;; esac
      fi
      if [ -z "$_mu2edaq_safe" ] && [ -e "$HOME/.mu2edaq/disable" ]; then
        _mu2edaq_safe='file'
      fi
      # shellcheck disable=SC3028
      _mu2edaq_h=${HOSTNAME:-}
      if [ -z "$_mu2edaq_h" ] && [ -r /proc/sys/kernel/hostname ]; then
        read -r _mu2edaq_h </proc/sys/kernel/hostname || _mu2edaq_h=
      fi
      _mu2edaq_h=${_mu2edaq_h%%.*}
      if [ -z "$_mu2edaq_safe" ] && [ -n "$_mu2edaq_h" ] && [ -e "$HOME/.mu2edaq/disable.$_mu2edaq_h" ]; then
        _mu2edaq_safe='host-file'
      fi
      if [ -z "$_mu2edaq_safe" ]; then
        if [ ! -f "$HOME/.mu2edaq/current/init/sh.sh" ] || [ ! -r "$HOME/.mu2edaq/current/init/sh.sh" ]; then
          _mu2edaq_safe='no-runtime'
        fi
      fi
      if [ -n "$_mu2edaq_safe" ]; then
        case :${PATH:-}: in *":$HOME/.local/bin:"*) ;; *) PATH=$HOME/.local/bin${PATH:+:$PATH} ;; esac
        for _mu2edaq_d in "$HOME/bin" "$HOME/.mu2edaq/current/bin"; do
          case :${PATH:-}: in *":$_mu2edaq_d:"*) ;; *) PATH=${PATH:+$PATH:}$_mu2edaq_d ;; esac
        done
        export PATH
        printf 'mu2edaq-dotfiles: SAFE MODE (%s): system defaults only; run mu2edaq-dotfiles doctor\n' \
          "$_mu2edaq_safe" >&2
      else
        _mu2edaq_login=0
        # shellcheck source=/dev/null
        command . "$HOME/.mu2edaq/current/init/sh.sh" || :
      fi
      unset _mu2edaq_rc _mu2edaq_safe _mu2edaq_h _mu2edaq_d _mu2edaq_login
      ;;
  esac
fi
