# shellcheck shell=sh
# functions.d/ejc.sh (stream A1; DESIGN B.5, D17): Ed Callaghan's working environment, moved here
# from the legacy .bashrc. Defining only: it runs when someone types "ejc", in that shell only.
#  - vi editing mode; under bash also Ctrl-H types "~" (bind is guarded by BASH_VERSION);
#  - git identity edcallaghan through mu2e-identity (config/people.yaml). The old alias
#    "git -c user.name=... -c user.email=..." no longer works: the GIT_AUTHOR_* and
#    GIT_COMMITTER_* variables of the login identity override -c user.*;
#  - git's pager "less -RS" as GIT_PAGER, vim with ~mu2etrk/.ejc/vimrc, EDITOR and VISUAL vim
#    (the legacy "visual" was a typo), ISEJC=TRUE, and no "less -S" alias.
ejc() {
  set -o vi
  # shellcheck disable=SC3028
  if [ -n "${BASH_VERSION:-}" ]; then
    bind -s '"\C-h": "~"'
  fi
  mu2e-identity edcallaghan
  alias vim='vim -u ~mu2etrk/.ejc/vimrc'
  EDITOR=vim
  VISUAL=vim
  GIT_PAGER='less -RS'
  ISEJC=TRUE
  export EDITOR VISUAL GIT_PAGER ISEJC
  unalias less 2>/dev/null
  return 0
}
