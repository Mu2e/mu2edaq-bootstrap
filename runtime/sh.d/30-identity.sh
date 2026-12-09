# shellcheck shell=sh
# sh.d/30-identity (stream A1; INTERFACES sections 4 and 7, DESIGN B.7; INTERACTIVE phase).
# The identity commands, run through ~/.mu2edaq/current so that shells days old survive a
# release switch and the GC:
#   mu2e-identity [<user> [--krb] | --clear]    mu2edaq-identity --sh identity ...  (eval)
#   mu2e-krb <id> | --group | --back | --list   mu2edaq-identity --sh krb ...       (eval)
#   mu2e-vault-login                            mu2edaq-identity --sh vault-login   (eval)
#   mu2e-whoami                                 mu2edaq-identity --sh whoami        (printed)
# The helper's code is evaluated whatever its exit status, as the csh aliases do: its stdout is
# only eval-able code (INTERFACES section 7), printed at its very end, and a subcommand that fails
# after it changed something (a cache it destroyed must not stay in KRB5CCNAME) prints the code
# that matches. The helper's status is returned (else eval's). POSIX sh cannot name a function
# mu2e-identity (dash: "Bad function name"; bash --posix: "not a valid identifier"), so this file
# defines _mu2edaq_id and aliases. Under bash the twin 30-identity.bash defines real functions
# (setup-online.sh tests them with "declare -F mu2e-identity").

# _mu2edaq_id SUBCOMMAND [ARG...]: eval "$(mu2edaq-identity --sh SUBCOMMAND ARG...)", returning
# the helper's exit status when it failed, else eval's.
_mu2edaq_id() {
  # The code can carry VAULT_TOKEN/BAO_TOKEN: no set -x/-v trace of it (restored afterwards).
  _mu2edaq_idx=
  case $- in *x*) _mu2edaq_idx=x; set +x ;; esac
  case $- in *v*) _mu2edaq_idx=${_mu2edaq_idx}v; set +v ;; esac
  _mu2edaq_idc=$("$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh "$@")
  _mu2edaq_ids=$?
  eval "$_mu2edaq_idc"
  _mu2edaq_ide=$?
  if [ "$_mu2edaq_ids" -eq 0 ]; then
    _mu2edaq_ids=$_mu2edaq_ide
  fi
  set -- "$_mu2edaq_ids" "$_mu2edaq_idx"
  unset _mu2edaq_idc _mu2edaq_ids _mu2edaq_ide _mu2edaq_idx
  case $2 in *v*) set -v ;; esac
  case $2 in *x*) set -x ;; esac
  return "$1"
}
alias mu2e-identity='_mu2edaq_id identity'
alias mu2e-krb='_mu2edaq_id krb'
alias mu2e-vault-login='_mu2edaq_id vault-login'
alias mu2e-whoami='"$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh whoami'
