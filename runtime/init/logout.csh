# mu2edaq-bootstrap init/logout.csh: the csh/tcsh logout driver (stream A2), sourced by ~/.logout.
#
# Contract: docs/INTERFACES.md section 3. It sources ~/.mu2edaq/local/logout.csh, when that is a
# readable regular file. The group cache outlives the login for tmux and nohup (D18); "mu2edaq-
# dotfiles doctor --clean-caches" removes stale caches. A person's TGT from "mu2e-identity <user>
# --krb" (MU2EDAQ_IDENTITY_CC) must not outlive the login: the identity helper destroys it when it
# is bound to this terminal and this shell leads the terminal session (contract 1.4). tcsh.
if ($?home) then
  if (-f "$home/.mu2edaq/local/logout.csh") then
    if (-r "$home/.mu2edaq/local/logout.csh") source "$home/.mu2edaq/local/logout.csh"
  endif
  if ($?MU2EDAQ_IDENTITY_CC) then
    if (-x "$home/.mu2edaq/current/libexec/mu2edaq-identity") then
      "$home/.mu2edaq/current/libexec/mu2edaq-identity" --csh identity --logout $$ >& /dev/null
    endif
  endif
endif
