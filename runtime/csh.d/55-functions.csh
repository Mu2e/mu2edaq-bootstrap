# 55-functions (INTERACTIVE phase). docs/INTERFACES.md section 4; D17.
# Define-only: the release's functions.d/*.csh, then ~/.mu2edaq/local/functions.d/*.csh. In csh
# a "function" is an alias whose body lives in a file that is sourced only when a person types
# the name (functions.d/ejc.csh defines ejc; the body is lib/ejc.csh, which is never globbed).
# reset and envreset are sh/bash only (INTERFACES 4): csh keeps the system reset.
# The globs are expanded with nonomatch set and noglob unset; both are restored before any file
# is sourced.
if ($?_mu2edaq_rt) then
  set _mu2edaq_fn_nm=$?nonomatch
  set _mu2edaq_fn_ng=$?noglob
  set nonomatch
  unset noglob
  set _mu2edaq_fn_l=("$_mu2edaq_rt"/functions.d/*.csh)
  if ($?home) then
    set _mu2edaq_fn_l=($_mu2edaq_fn_l:q "$home"/.mu2edaq/local/functions.d/*.csh)
  endif
  if ($_mu2edaq_fn_ng == 1) set noglob
  if ($_mu2edaq_fn_nm == 0) unset nonomatch
  foreach _mu2edaq_fn_f ($_mu2edaq_fn_l:q)
    if (-f "$_mu2edaq_fn_f") then
      if (-r "$_mu2edaq_fn_f") source "$_mu2edaq_fn_f"
    endif
  end
  unset _mu2edaq_fn_*
endif
