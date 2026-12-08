# mu2edaq-bootstrap runtime/lib/ejc.csh: the body of the csh "ejc" command (stream A2).
#
# Sourced only when a person types "ejc" (functions.d/ejc.csh); never at login, never globbed.
# The csh twin of the legacy ejc() function, with the fixes of DESIGN B.5:
#  - vi editing mode, and Ctrl-H inserts "~" (bash "set -o vi" and bind; bindkey in tcsh);
#  - vim reads ~mu2etrk/.ejc/vimrc;
#  - EDITOR and VISUAL are vim (the legacy "visual" was a typo);
#  - the git pager is "less -RS" through GIT_PAGER, for this shell only;
#  - the less alias of 50-aliases is removed;
#  - the git identity comes from mu2e-identity edcallaghan (the helper, bound to this tty):
#    GIT_AUTHOR_* in the environment override "git -c user.*", so the old git alias no longer
#    worked. It runs last, because it talks to the helper.
bindkey -v
bindkey -s '^H' '~'
alias vim 'vim -u ~mu2etrk/.ejc/vimrc'
setenv EDITOR vim
setenv VISUAL vim
setenv ISEJC TRUE
setenv GIT_PAGER 'less -RS'
unalias less
if (-x ~/.mu2edaq/current/libexec/mu2edaq-identity) then
  eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh identity edcallaghan`"
endif
