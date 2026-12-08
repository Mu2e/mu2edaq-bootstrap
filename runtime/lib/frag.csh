# mu2edaq-bootstrap runtime/lib/frag.csh: source one fragment for the csh drivers (stream A2).
#
# The csh twin of core.sh df_frag_pick plus the source. Argument: the shell variable
# _mu2edaq_drv_f, the file to source. Used by init/csh.csh and init/login.csh for csh.d/NN-*.csh
# and ~/.mu2edaq/local/{env,interactive}.csh.
#  - The file is sourced only if it is a readable regular file (an unmatched glob comes through
#    literally, because the drivers set nonomatch) and its name is not listed in
#    MU2EDAQ_DOTFILES_SKIP. The name is the base name without .csh: 50-aliases, or env and
#    interactive for the local files, as in sh.
#  - _mu2edaq_frag names the file while it runs. tcsh cannot contain an error: it unwinds every
#    enclosing "source" up to the startup reader (the rest of ~/.cshrc and ~/.login are skipped),
#    so the drivers only unset _mu2edaq_frag when they finish, and a value that is still set at
#    the prompt names the file that failed.
#  - MU2EDAQ_DOTFILES_TRACE=1 in an interactive shell ($?prompt and a terminal on stdin):
#    "mu2edaq-dotfiles: trace <name>" on stderr after the fragment ran. csh has no sub-second
#    clock, so no time is printed (as for shells other than bash 5 in core.sh df_trace).
# tcsh, builtins only.
if (-f "$_mu2edaq_drv_f") then
  if (-r "$_mu2edaq_drv_f") then
    set _mu2edaq_drv_n=$_mu2edaq_drv_f:t:r:q
    set _mu2edaq_drv_skip=0
    if ($?MU2EDAQ_DOTFILES_SKIP) then
      foreach _mu2edaq_drv_s ($MU2EDAQ_DOTFILES_SKIP:x)
        if ($_mu2edaq_drv_s:q == $_mu2edaq_drv_n:q) set _mu2edaq_drv_skip=1
      end
    endif
    if ($_mu2edaq_drv_skip == 0) then
      set _mu2edaq_frag=$_mu2edaq_drv_f:q
      source "$_mu2edaq_drv_f"
      if ($?prompt) then
        if (-t 0) then
          if ($?MU2EDAQ_DOTFILES_TRACE) then
            switch ($MU2EDAQ_DOTFILES_TRACE:q)
              case 1:
                echo "mu2edaq-dotfiles: trace $_mu2edaq_drv_n" >> /dev/stderr
                breaksw
            endsw
          endif
        endif
      endif
    endif
  endif
endif
