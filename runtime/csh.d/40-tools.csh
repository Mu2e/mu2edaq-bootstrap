# 40-tools (INTERACTIVE phase). docs/INTERFACES.md section 4.
#  - VAULT_ADDR and BAO_ADDR from the knob MU2EDAQ_DOTFILES_VAULT_ADDR, each only if it is unset
#    or empty (exported).
#  - SSH_SELECTOR_CONFIG: the first existing of ~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml,
#    ~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml and ~/config/mu2e_daq.yaml
#    (exported; unchanged when none exists).
#  - sshx and nodes run ssh-selector, which reads SSH_SELECTOR_CONFIG.
if ($?MU2EDAQ_DOTFILES_VAULT_ADDR) then
  if ($%MU2EDAQ_DOTFILES_VAULT_ADDR != 0) then
    if ($?VAULT_ADDR) then
      if ($%VAULT_ADDR == 0) setenv VAULT_ADDR $MU2EDAQ_DOTFILES_VAULT_ADDR:q
    else
      setenv VAULT_ADDR $MU2EDAQ_DOTFILES_VAULT_ADDR:q
    endif
    if ($?BAO_ADDR) then
      if ($%BAO_ADDR == 0) setenv BAO_ADDR $MU2EDAQ_DOTFILES_VAULT_ADDR:q
    else
      setenv BAO_ADDR $MU2EDAQ_DOTFILES_VAULT_ADDR:q
    endif
  endif
endif
if ($?home) then
  foreach _mu2edaq_tl_c (~/.config/mu2edaq/cluster-tools/mu2e_daq.yaml ~/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml ~/config/mu2e_daq.yaml)
    if (-f "$_mu2edaq_tl_c") then
      setenv SSH_SELECTOR_CONFIG "$_mu2edaq_tl_c"
      break
    endif
  end
  unset _mu2edaq_tl_c
endif
alias sshx ssh-selector
alias nodes ssh-selector
