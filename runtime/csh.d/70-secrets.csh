# 70-secrets (INTERACTIVE phase). docs/INTERFACES.md sections 4, 7 and 9.7; DESIGN B.8.
# If MU2EDAQ_SECRETS_LOADED is unset (a parent shell did not load them already) and either the
# secrets file (knob MU2EDAQ_DOTFILES_SECRETS_FILE) exists or MU2EDAQ_DOTFILES_VAULT_SECRETS is
# on: eval the csh code of mu2edaq-secrets (through lib/evalcode.csh), which parses secrets.env
# (never sources it), reads Vault when enabled and exports MU2EDAQ_SECRETS_LOADED=1. Values csh
# cannot quote are dropped by the helper, with a note naming the variable. Interrupts are
# ignored around the helper and the eval, as in 20-session.csh.
if (! $?MU2EDAQ_SECRETS_LOADED) then
  set _mu2edaq_sec_go=0
  if ($?MU2EDAQ_DOTFILES_SECRETS_FILE) then
    if ($%MU2EDAQ_DOTFILES_SECRETS_FILE != 0) then
      if (-e $MU2EDAQ_DOTFILES_SECRETS_FILE:q) set _mu2edaq_sec_go=1
    endif
  endif
  if ($?MU2EDAQ_DOTFILES_VAULT_SECRETS) then
    switch ($MU2EDAQ_DOTFILES_VAULT_SECRETS:q)
      case on:
        set _mu2edaq_sec_go=1
        breaksw
    endsw
  endif
  if ($_mu2edaq_sec_go == 1) then
    if ($?_mu2edaq_rt) then
      if (-x "$_mu2edaq_rt/libexec/mu2edaq-secrets") then
        if (-r "$_mu2edaq_rt/lib/evalcode.csh") then
          set _mu2edaq_ev_who=mu2edaq-secrets
          onintr -
          set _mu2edaq_ev_o=("`'$_mu2edaq_rt/libexec/mu2edaq-secrets' --csh < /dev/null`")
          source "$_mu2edaq_rt/lib/evalcode.csh"
          onintr
        endif
      endif
    endif
  endif
  unset _mu2edaq_sec_go
endif
