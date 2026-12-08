# 14-env (ENV phase, every csh). docs/INTERFACES.md section 4.
#  - PAGER=less if it is unset or empty (exported). EDITOR is untouched.
#  - The ENV variable (init/shrc.sh) concerns sh only and is not set here.
#  - CETPKG_J, the number of build jobs, if it is unset or empty: csh cannot read
#    /sys/devices/system/cpu/online without a fork, so it is set in interactive shells only
#    ($?prompt and a terminal on stdin; the one fork the contract allows in the ENV phase), from
#    getconf _NPROCESSORS_ONLN, and 1 when getconf is missing or prints anything but a positive
#    integer (as the legacy .bashrc). Non-interactive shells inherit it or go without.
if ($?PAGER) then
  if ($%PAGER == 0) setenv PAGER less
else
  setenv PAGER less
endif
set _mu2edaq_env_set=0
if ($?prompt) then
  if (-t 0) set _mu2edaq_env_set=1
endif
if ($_mu2edaq_env_set == 1) then
  if ($?CETPKG_J) then
    if ($%CETPKG_J != 0) set _mu2edaq_env_set=0
  endif
  if ($_mu2edaq_env_set == 1) then
    set _mu2edaq_env_j=""
    if (-x /usr/bin/getconf) then
      set _mu2edaq_env_j=`/usr/bin/getconf _NPROCESSORS_ONLN`
    else if (-x /bin/getconf) then
      set _mu2edaq_env_j=`/bin/getconf _NPROCESSORS_ONLN`
    endif
    if ($#_mu2edaq_env_j != 1) set _mu2edaq_env_j=1
    switch ($_mu2edaq_env_j:q)
      case *[^0123456789]*:
      case 0*:
      case "":
        setenv CETPKG_J 1
        breaksw
      default:
        setenv CETPKG_J $_mu2edaq_env_j:q
        breaksw
    endsw
  endif
endif
unset _mu2edaq_env_*
