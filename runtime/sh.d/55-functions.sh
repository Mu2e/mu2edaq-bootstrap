# shellcheck shell=sh
# sh.d/55-functions (stream A1; INTERFACES section 4, D17; INTERACTIVE phase).
# reset and envreset (from the legacy .bashrc), then functions.d/*.sh of the release, then
# ~/.mu2edaq/local/functions.d/*.sh (a NN.bash twin replaces NN.sh under bash; MU2EDAQ_DOTFILES_SKIP
# names apply). Files in functions.d only define functions: a person runs theirs by name (ejc).
# Driver variable: _mu2edaq_rt (release directory).

# reset: reset the terminal, then clear the scrollback buffer too.
reset() {
  command reset "$@"
  printf '\033[3J'
}

# envreset: replace this shell with a fresh login shell in an empty environment.
envreset() {
  exec env -i HOME="$HOME" SHELL="${SHELL:-/bin/bash}" TERM="${TERM:-dumb}" ${DISPLAY+"DISPLAY=$DISPLAY"} \
    "${SHELL:-/bin/bash}" --login
}

# shellcheck disable=SC2154
for _mu2edaq_fd in "$_mu2edaq_rt"/functions.d/*.sh "$HOME"/.mu2edaq/local/functions.d/*.sh; do
  if df_frag_pick "$_mu2edaq_fd"; then
    # shellcheck source=/dev/null
    command . "$_df_frag" || :
  fi
done
unset _mu2edaq_fd
