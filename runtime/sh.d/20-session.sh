# shellcheck shell=sh
# sh.d/20-session (stream A1; INTERFACES sections 4, 7 and 10; INTERACTIVE phase).
# Once per process: eval the code that libexec/mu2edaq-session (stream A3) prints for
# "--sh [--login]": the Kerberos, identity and Vault critical section. Skipped silently when the
# helper is not installed. Its code is evaluated only when it exits 0, so a helper that crashed
# or was killed leaves the environment as it was (DESIGN B.11). The driver traps SIGINT while
# this runs, so a Ctrl-C cannot discard what the helper (which ignores HUP, INT, QUIT and TSTP)
# has already done. The helper's code holds tokens: set -x and -v are off while it runs and is
# evaluated, and come back afterwards (secrets are handled by name only, never printed).
# Driver variables: _mu2edaq_rt (release directory), _mu2edaq_lg (1 in login shells).
# shellcheck disable=SC2154
if [ -z "${_mu2edaq_session_done:-}" ]; then
  _mu2edaq_session_done=1
  if [ -f "$_mu2edaq_rt/libexec/mu2edaq-session" ] && [ -x "$_mu2edaq_rt/libexec/mu2edaq-session" ]; then
    # The code carries VAULT_TOKEN/BAO_TOKEN: never traced, also under a caller's set -x or -v.
    _mu2edaq_sxv=
    case $- in *x*) _mu2edaq_sxv=x; set +x ;; esac
    case $- in *v*) _mu2edaq_sxv=${_mu2edaq_sxv}v; set +v ;; esac
    if [ "${_mu2edaq_lg:-0}" = 1 ]; then
      _mu2edaq_code=$("$_mu2edaq_rt/libexec/mu2edaq-session" --sh --login) && eval "$_mu2edaq_code"
    else
      _mu2edaq_code=$("$_mu2edaq_rt/libexec/mu2edaq-session" --sh) && eval "$_mu2edaq_code"
    fi
    unset _mu2edaq_code
    case $_mu2edaq_sxv in *v*) set -v ;; esac
    case $_mu2edaq_sxv in *x*) set -x ;; esac
    unset _mu2edaq_sxv
  fi
fi
