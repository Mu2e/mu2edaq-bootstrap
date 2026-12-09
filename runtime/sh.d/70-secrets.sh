# shellcheck shell=sh
# sh.d/70-secrets (stream A1; INTERFACES sections 4, 7 and 9.7, DESIGN B.8; INTERACTIVE phase).
# When MU2EDAQ_SECRETS_LOADED is unset and either the secrets file exists (SECRETS_FILE knob,
# default ~/.mu2edaq/secrets.env) or VAULT_SECRETS=on: eval the code that libexec/mu2edaq-secrets
# (stream A3) prints for --sh. It exports MU2EDAQ_SECRETS_LOADED=1, so child shells inherit the
# secrets instead of loading them again. The code is evaluated only when the helper exits 0;
# skipped silently when the helper is not installed.
# shellcheck disable=SC2154  # knobs: df_cfg_load all; _mu2edaq_rt: the driver
if [ -z "${MU2EDAQ_SECRETS_LOADED:-}" ] && [ -f "$_mu2edaq_rt/libexec/mu2edaq-secrets" ] &&
  [ -x "$_mu2edaq_rt/libexec/mu2edaq-secrets" ]; then
  if [ -e "${MU2EDAQ_DOTFILES_SECRETS_FILE:-$HOME/.mu2edaq/secrets.env}" ] ||
    [ "${MU2EDAQ_DOTFILES_VAULT_SECRETS:-off}" = on ]; then
    # The code carries secret values: never traced, also under a caller's set -x or -v.
    _mu2edaq_sxv=
    case $- in *x*) _mu2edaq_sxv=x; set +x ;; esac
    case $- in *v*) _mu2edaq_sxv=${_mu2edaq_sxv}v; set +v ;; esac
    _mu2edaq_code=$("$_mu2edaq_rt/libexec/mu2edaq-secrets" --sh) && eval "$_mu2edaq_code"
    unset _mu2edaq_code
    case $_mu2edaq_sxv in *v*) set -v ;; esac
    case $_mu2edaq_sxv in *x*) set -x ;; esac
    unset _mu2edaq_sxv
  fi
fi
