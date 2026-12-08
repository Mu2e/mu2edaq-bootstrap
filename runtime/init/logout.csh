# mu2edaq-bootstrap init/logout.csh: the csh/tcsh logout driver (stream A2), sourced by ~/.logout.
#
# Contract: docs/INTERFACES.md section 3. It sources only ~/.mu2edaq/local/logout.csh, when that
# is a readable regular file. It never runs kdestroy (D18): the private Kerberos caches outlive
# the login for tmux and nohup; "mu2edaq-dotfiles doctor --clean-caches" removes stale ones.
# tcsh, builtins only.
if ($?home) then
  if (-f "$home/.mu2edaq/local/logout.csh") then
    if (-r "$home/.mu2edaq/local/logout.csh") source "$home/.mu2edaq/local/logout.csh"
  endif
endif
