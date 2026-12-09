# shellcheck shell=bash
# sh.d/30-identity.bash: the bash twin of 30-identity.sh (stream A1; INTERFACES sections 4 and 7,
# DESIGN B.7). The same commands as real functions, so that "declare -F mu2e-identity" (used by
# shifter-tools setup-online.sh) and "type" see them. Keep in step with 30-identity.sh.

# A function cannot be defined under the name of an alias (left by an earlier sh-mode sourcing).
unalias mu2e-identity mu2e-krb mu2e-vault-login mu2e-whoami 2>/dev/null

# _mu2edaq_id SUBCOMMAND [ARG...]: eval "$(mu2edaq-identity --sh SUBCOMMAND ARG...)" whatever the
# helper's exit status (see 30-identity.sh), returning the helper's status when it failed, else
# eval's.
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
mu2e-identity() { _mu2edaq_id identity "$@"; }
mu2e-krb() { _mu2edaq_id krb "$@"; }
mu2e-vault-login() { _mu2edaq_id vault-login "$@"; }
mu2e-whoami() { "$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh whoami "$@"; }
