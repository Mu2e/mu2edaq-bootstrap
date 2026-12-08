# 80-host (INTERACTIVE phase). docs/INTERFACES.md section 4; DESIGN B.5.
# generated/hostgroups.csh sets the word list _mu2edaq_groups from the short host name $HOST:ar;
# then host.d/group-<g>.csh is sourced for each group, then host.d/<short host>.csh (for example
# host.d/mu2e-dcs-01.csh: the CRV aliases). Missing files are skipped. The short name is
# "$HOST:ar": tcsh 6.21 strips only the last domain in $HOST:ar:q.
if ($?_mu2edaq_rt) then
  if ($?HOST) then
    set _mu2edaq_groups=()
    if (-r "$_mu2edaq_rt/generated/hostgroups.csh") source "$_mu2edaq_rt/generated/hostgroups.csh"
    foreach _mu2edaq_hs_g ($_mu2edaq_groups:q)
      if (-r "$_mu2edaq_rt/host.d/group-$_mu2edaq_hs_g.csh") then
        source "$_mu2edaq_rt/host.d/group-$_mu2edaq_hs_g.csh"
      endif
    end
    set _mu2edaq_hs_h="$HOST:ar"
    if ($%_mu2edaq_hs_h != 0) then
      if (-r "$_mu2edaq_rt/host.d/$_mu2edaq_hs_h.csh") source "$_mu2edaq_rt/host.d/$_mu2edaq_hs_h.csh"
    endif
    unset _mu2edaq_hs_* _mu2edaq_groups
  endif
endif
