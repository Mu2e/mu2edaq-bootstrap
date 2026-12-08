# 20-session (INTERACTIVE phase). docs/INTERFACES.md sections 4, 7 and 10; DESIGN B.6.
# Once per process (the shell variable _mu2edaq_session_done, which children do not inherit):
# the Kerberos, identity and Vault critical section runs in the mu2edaq-session helper, which
# prints csh code to eval; --login in login shells. The helper ignores HUP, INT, QUIT and TSTP,
# bounds every call and never prompts. stdin stays the terminal, because the helper binds the
# identity to the output of tty(1).
if (! $?_mu2edaq_session_done) then
  set _mu2edaq_session_done=1
  if ($?_mu2edaq_rt) then
    if (-x "$_mu2edaq_rt/libexec/mu2edaq-session") then
      if ($?loginsh) then
        eval "`'$_mu2edaq_rt/libexec/mu2edaq-session' --csh --login`"
      else
        eval "`'$_mu2edaq_rt/libexec/mu2edaq-session' --csh`"
      endif
    endif
  endif
endif
