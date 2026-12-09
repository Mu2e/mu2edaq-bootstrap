# 20-session (INTERACTIVE phase). docs/INTERFACES.md sections 4, 7 and 10; DESIGN B.6.
# Once per process (the shell variable _mu2edaq_session_done, which children do not inherit):
# the Kerberos, identity and Vault critical section runs in the mu2edaq-session helper, which
# prints csh code; --login in login shells. The helper ignores HUP, INT, QUIT and TSTP, bounds
# every call and never prompts. stdin stays the terminal, because the helper binds the identity
# to the output of tty(1). The code goes through lib/evalcode.csh: if the helper crashes or
# prints anything but csh statements, nothing is evaluated and the environment stays as it was
# (DESIGN B.11). Interrupts are ignored (onintr -) from the backquote until the code is evaluated:
# a Ctrl-C would abandon the backquote after the helper's Kerberos work is done, and the shell
# would keep the destroyed cache (as the sh driver's INT trap prevents there).
if (! $?_mu2edaq_session_done) then
  set _mu2edaq_session_done=1
  if ($?_mu2edaq_rt) then
    if (-x "$_mu2edaq_rt/libexec/mu2edaq-session") then
      if (-r "$_mu2edaq_rt/lib/evalcode.csh") then
        set _mu2edaq_ev_who=mu2edaq-session
        onintr -
        if ($?loginsh) then
          set _mu2edaq_ev_o=("`'$_mu2edaq_rt/libexec/mu2edaq-session' --csh --login`")
        else
          set _mu2edaq_ev_o=("`'$_mu2edaq_rt/libexec/mu2edaq-session' --csh`")
        endif
        source "$_mu2edaq_rt/lib/evalcode.csh"
        onintr
      endif
    endif
  endif
endif
