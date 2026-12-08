# 10-path (ENV phase, every csh; builtins only). docs/INTERFACES.md section 4, DESIGN B.5.
# The csh twin of sh.d/10-path.sh (core.sh df_path_prepend, df_path_append, df_path_dedup):
#  - the directories of MU2EDAQ_DOTFILES_PATH_PREPEND (default ~/.local/bin) go first, in order;
#  - the system path keeps its order;
#  - then MU2EDAQ_DOTFILES_PATH_APPEND (default ~/bin) and ~/.mu2edaq/current/bin;
#  - a directory already on the path stays where it is; relative and empty knob entries are
#    ignored; repeated entries are removed, keeping the first. Idempotent.
# The knob lists are split on ":" and white space with noglob set for those statements only, so
# a knob entry with a blank is not supported. Membership is tested against the ":"-joined list
# _mu2edaq_p_j with =~, which is exact for entries without * ? [ or :, and word by word (:q
# compares) for the others. The path is assigned once, and only if it changed (set path
# rehashes every directory).
if ($?path) then
  set _mu2edaq_p_pre=()
  set _mu2edaq_p_app=()
  set _mu2edaq_p_ng=$?noglob
  set noglob
  if ($?MU2EDAQ_DOTFILES_PATH_PREPEND) then
    set _mu2edaq_p_pre=(${MU2EDAQ_DOTFILES_PATH_PREPEND:as/:/ /})
  endif
  if ($?MU2EDAQ_DOTFILES_PATH_APPEND) then
    set _mu2edaq_p_app=(${MU2EDAQ_DOTFILES_PATH_APPEND:as/:/ /})
  endif
  if ($_mu2edaq_p_ng == 0) unset noglob
  if ($?HOME) then
    set _mu2edaq_p_app=($_mu2edaq_p_app:q ${HOME:q}/.mu2edaq/current/bin)
  endif
  set _mu2edaq_p_out=()
  set _mu2edaq_p_j=":"
  foreach _mu2edaq_p_d ($path:q)
    set _mu2edaq_p_hit=0
    switch ($_mu2edaq_p_d:q)
      case *[*?[:]*:
        foreach _mu2edaq_p_e ($_mu2edaq_p_out:q)
          if ($_mu2edaq_p_e:q == $_mu2edaq_p_d:q) set _mu2edaq_p_hit=1
        end
        breaksw
      default:
        if ($_mu2edaq_p_j:q =~ *:${_mu2edaq_p_d:q}:*) set _mu2edaq_p_hit=1
        breaksw
    endsw
    if ($_mu2edaq_p_hit == 0) then
      set _mu2edaq_p_out=($_mu2edaq_p_out:q $_mu2edaq_p_d:q)
      set _mu2edaq_p_j=${_mu2edaq_p_j:q}${_mu2edaq_p_d:q}:
    endif
  end
  set _mu2edaq_p_new=()
  foreach _mu2edaq_p_d ($_mu2edaq_p_pre:q)
    set _mu2edaq_p_hit=1
    switch ($_mu2edaq_p_d:q)
      case *[*?[:]*:
        set _mu2edaq_p_hit=0
        foreach _mu2edaq_p_e ($_mu2edaq_p_out:q $_mu2edaq_p_new:q)
          if ($_mu2edaq_p_e:q == $_mu2edaq_p_d:q) set _mu2edaq_p_hit=1
        end
        breaksw
      case /*:
        set _mu2edaq_p_hit=0
        if ($_mu2edaq_p_j:q =~ *:${_mu2edaq_p_d:q}:*) set _mu2edaq_p_hit=1
        breaksw
    endsw
    if ($_mu2edaq_p_hit == 0) then
      switch ($_mu2edaq_p_d:q)
        case /*:
          set _mu2edaq_p_new=($_mu2edaq_p_new:q $_mu2edaq_p_d:q)
          set _mu2edaq_p_j=${_mu2edaq_p_j:q}${_mu2edaq_p_d:q}:
          breaksw
      endsw
    endif
  end
  set _mu2edaq_p_out=($_mu2edaq_p_new:q $_mu2edaq_p_out:q)
  foreach _mu2edaq_p_d ($_mu2edaq_p_app:q)
    set _mu2edaq_p_hit=1
    switch ($_mu2edaq_p_d:q)
      case *[*?[:]*:
        set _mu2edaq_p_hit=0
        foreach _mu2edaq_p_e ($_mu2edaq_p_out:q)
          if ($_mu2edaq_p_e:q == $_mu2edaq_p_d:q) set _mu2edaq_p_hit=1
        end
        breaksw
      case /*:
        set _mu2edaq_p_hit=0
        if ($_mu2edaq_p_j:q =~ *:${_mu2edaq_p_d:q}:*) set _mu2edaq_p_hit=1
        breaksw
    endsw
    if ($_mu2edaq_p_hit == 0) then
      switch ($_mu2edaq_p_d:q)
        case /*:
          set _mu2edaq_p_out=($_mu2edaq_p_out:q $_mu2edaq_p_d:q)
          set _mu2edaq_p_j=${_mu2edaq_p_j:q}${_mu2edaq_p_d:q}:
          breaksw
      endsw
    endif
  end
  set _mu2edaq_p_chg=0
  if ($#_mu2edaq_p_out != $#path) then
    set _mu2edaq_p_chg=1
  else
    @ _mu2edaq_p_i = 1
    while ($_mu2edaq_p_i <= $#path)
      if ($path[$_mu2edaq_p_i]:q != $_mu2edaq_p_out[$_mu2edaq_p_i]:q) set _mu2edaq_p_chg=1
      @ _mu2edaq_p_i++
    end
  endif
  if ($_mu2edaq_p_chg == 1) set path=($_mu2edaq_p_out:q)
  unset _mu2edaq_p_*
endif
