# 12-manpath (ENV phase, every csh; builtins only). docs/INTERFACES.md section 4.
# The csh twin of sh.d/12-manpath.sh:
#  - the directories are MU2EDAQ_DOTFILES_MANPATH_PREPEND (default ~/.local/share/man:~/man), then
#    ~/.mu2edaq/current/man, the man pages of the installed release (contract 1.5), as 10-path
#    appends ~/.mu2edaq/current/bin; relative and empty entries are ignored;
#  - MANPATH unset or empty: MANPATH = those directories + ":" (the trailing colon keeps the
#    man-db defaults);
#  - otherwise the directories MANPATH lacks are prepended, in that order, and the rest of
#    MANPATH is kept verbatim (leading, trailing and lone ":" included).
# Exported (setenv). Idempotent. Variable references are always braced, because "$VAR:" is read
# as a modifier ("Bad : modifier"), and always :q-quoted, because a "$VAR" holding a newline
# aborts tcsh. For the membership test both lists are split on ":" and white space with noglob
# set, so a knob entry that contains a blank is not supported.
if ($?MU2EDAQ_DOTFILES_MANPATH_PREPEND) then
  set _mu2edaq_mp_has=0
  if ($?MANPATH) then
    if ($%MANPATH != 0) set _mu2edaq_mp_has=1
  endif
  set _mu2edaq_mp_ng=$?noglob
  set noglob
  set _mu2edaq_mp_pre=(${MU2EDAQ_DOTFILES_MANPATH_PREPEND:as/:/ /})
  set _mu2edaq_mp_cur=()
  if ($_mu2edaq_mp_has == 1) then
    set _mu2edaq_mp_cur=(${MANPATH:as/:/ /})
  endif
  if ($_mu2edaq_mp_ng == 0) unset noglob
  if ($?HOME) then
    set _mu2edaq_mp_pre=($_mu2edaq_mp_pre:q ${HOME:q}/.mu2edaq/current/man)
  endif
  set _mu2edaq_mp_new=()
  foreach _mu2edaq_mp_d ($_mu2edaq_mp_pre:q)
    switch ($_mu2edaq_mp_d:q)
      case /*:
        set _mu2edaq_mp_hit=0
        foreach _mu2edaq_mp_e ($_mu2edaq_mp_cur:q $_mu2edaq_mp_new:q)
          if ($_mu2edaq_mp_e:q == $_mu2edaq_mp_d:q) set _mu2edaq_mp_hit=1
        end
        if ($_mu2edaq_mp_hit == 0) set _mu2edaq_mp_new=($_mu2edaq_mp_new:q $_mu2edaq_mp_d:q)
        breaksw
    endsw
  end
  set _mu2edaq_mp_j=""
  foreach _mu2edaq_mp_d ($_mu2edaq_mp_new:q)
    set _mu2edaq_mp_j=${_mu2edaq_mp_j:q}${_mu2edaq_mp_d:q}:
  end
  if ($_mu2edaq_mp_has == 0) then
    if ($%_mu2edaq_mp_j == 0) set _mu2edaq_mp_j=":"
    setenv MANPATH ${_mu2edaq_mp_j:q}
  else if ($#_mu2edaq_mp_new != 0) then
    setenv MANPATH ${_mu2edaq_mp_j:q}${MANPATH:q}
  endif
  unset _mu2edaq_mp_*
endif
