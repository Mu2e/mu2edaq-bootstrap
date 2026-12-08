# mu2edaq-bootstrap runtime/lib/frag.csh (stream A2): source the fragment $_mu2edaq_drv_f, the
# csh twin of core.sh df_frag_pick. Documented in init/csh.csh.in; kept short (hot path).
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
