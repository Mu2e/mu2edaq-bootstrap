# 85-account (INTERACTIVE phase). docs/INTERFACES.md section 4.
# account.d/<account>.csh for this account ($user, which tcsh keeps in step with USER), if the
# release has one. A name with a "/" is ignored.
if ($?_mu2edaq_rt) then
  if ($?user) then
    switch ($user:q)
      case */*:
      case "":
        breaksw
      default:
        if (-r "$_mu2edaq_rt/account.d/$user.csh") source "$_mu2edaq_rt/account.d/$user.csh"
        breaksw
    endsw
  endif
endif
