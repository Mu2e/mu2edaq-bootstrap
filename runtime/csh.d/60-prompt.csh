# 60-prompt (INTERACTIVE phase). docs/INTERFACES.md section 4.
# The bash prompt [user@host: dir]: in tcsh form: %n user, %m host up to the first dot,
# %c the last component of the working directory (~ for the home). The colour escapes sit
# inside %{ %} so tcsh does not count them in the prompt width: user@host blue, dir green.
# Set only where a prompt exists already ($?prompt is how csh code tells interactive shells).
# precmd, cwdcmd and the other special aliases are never touched.
if ($?prompt) then
  set prompt='[%{\033[34m%}%n@%m%{\033[0m%}: %{\033[32m%}%c%{\033[0m%}]: '
endif
