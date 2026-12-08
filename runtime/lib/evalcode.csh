# mu2edaq-bootstrap runtime/lib/evalcode.csh: eval the csh code a helper printed (stream A2).
#
# Used at startup by init/csh.csh (mu2edaq-dotenv), csh.d/20-session and csh.d/70-secrets.
# Arguments, as shell variables:
#   _mu2edaq_ev_o    the helper's output as a word list, one word per line:
#                    set _mu2edaq_ev_o=("`helper --csh`")
#   _mu2edaq_ev_who  the helper's name, for the warning.
# INTERFACES 7: with --csh a helper prints only eval-able code, one statement per line, each
# ending in ";" (lib/emit.sh). Output that breaks that rule -- the truncated last line of a
# helper that was killed, or stray text -- is not evaluated at all, and the shell gets one
# warning on stderr: the environment stays unchanged, as DESIGN B.11 requires when
# mu2edaq-session fails. An eval error could not be contained, because tcsh would unwind the
# rest of the startup. Empty lines are ignored. tcsh, builtins only.
if ($?_mu2edaq_ev_o) then
  set _mu2edaq_ev_ok=1
  foreach _mu2edaq_ev_l ($_mu2edaq_ev_o:q)
    switch ($_mu2edaq_ev_l:q)
      case "":
      case *\;:
        breaksw
      default:
        set _mu2edaq_ev_ok=0
        breaksw
    endsw
  end
  if ($_mu2edaq_ev_ok == 1) then
    eval "$_mu2edaq_ev_o"
  else
    if (! $?_mu2edaq_ev_who) set _mu2edaq_ev_who=helper
    echo "mu2edaq-dotfiles: $_mu2edaq_ev_who printed something that is not csh code; ignored" >> /dev/stderr
  endif
endif
unset _mu2edaq_ev_*
