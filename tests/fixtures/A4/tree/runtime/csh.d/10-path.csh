# Test fixture of stream A4: stand-in for A2's csh.d/10-path.csh (ENV phase, builtins only).
if ( -d "$home/bin" ) then
  set _mu2edaq_seen=0
  foreach _mu2edaq_d ( $path )
    if ( "$_mu2edaq_d" == "$home/bin" ) set _mu2edaq_seen=1
  end
  if ( $_mu2edaq_seen == 0 ) set path = ( $path "$home/bin" )
  unset _mu2edaq_seen _mu2edaq_d
endif
