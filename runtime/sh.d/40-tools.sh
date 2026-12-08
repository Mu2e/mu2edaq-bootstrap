# shellcheck shell=sh
# sh.d/40-tools (stream A1; INTERFACES section 4; INTERACTIVE phase).
#  - VAULT_ADDR and BAO_ADDR are set only when unset (or empty): one that is unset takes the
#    other's value, and when both are unset they take the VAULT_ADDR knob (default
#    https://mu2e-mgr-01.fnal.gov:8200, the Mu2e OpenBao). Exported. An inherited value always wins.
#    mu2edaq-kerberos 1.3.0 ranks the environment above an organization's pin (CLI > env > .env >
#    identity-set file > vault.yaml), so in these shells "vault-client --org nova" and
#    "get-kerberos-ticket --org nova" go to this address, not to the NOvA pin (ssivault). That is
#    the intended default on the Mu2e DAQ accounts; for NOvA pass the address explicitly
#    (--addr https://ssivault.fnal.gov:8200) or drop the variables for one command
#    (env -u VAULT_ADDR -u BAO_ADDR get-kerberos-ticket --org nova ...).
#  - SSH_SELECTOR_CONFIG = the first existing of ~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml,
#    ~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml and ~/config/mu2e_daq.yaml, unless it
#    is already set; left unset when none exists (ssh-selector then searches by itself).
#  - The aliases sshx and nodes run ssh-selector (mu2edaq-cluster-tools), which reads
#    SSH_SELECTOR_CONFIG.
# shellcheck disable=SC2154  # MU2EDAQ_DOTFILES_VAULT_ADDR: df_cfg_load all (lib/core.sh)
_mu2edaq_va=${VAULT_ADDR:-${BAO_ADDR:-${MU2EDAQ_DOTFILES_VAULT_ADDR:-}}}
if [ -n "$_mu2edaq_va" ]; then
  if [ -z "${VAULT_ADDR:-}" ]; then
    VAULT_ADDR=$_mu2edaq_va
    export VAULT_ADDR
  fi
  if [ -z "${BAO_ADDR:-}" ]; then
    BAO_ADDR=$_mu2edaq_va
    export BAO_ADDR
  fi
fi
unset _mu2edaq_va
if [ -z "${SSH_SELECTOR_CONFIG:-}" ]; then
  for _mu2edaq_sc in "$HOME/.config/mu2edaq/cluster-tools/mu2e_daq.yaml" \
    "$HOME/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml" "$HOME/config/mu2e_daq.yaml"; do
    if [ -f "$_mu2edaq_sc" ]; then
      SSH_SELECTOR_CONFIG=$_mu2edaq_sc
      export SSH_SELECTOR_CONFIG
      break
    fi
  done
  unset _mu2edaq_sc
fi
alias sshx='ssh-selector'
alias nodes='ssh-selector'
