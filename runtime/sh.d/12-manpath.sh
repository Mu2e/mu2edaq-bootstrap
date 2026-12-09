# shellcheck shell=sh
# sh.d/12-manpath (stream A1; INTERFACES section 4, ENV phase: every shell, builtins only).
# The directories are MANPATH_PREPEND (default ~/.local/share/man:~/man), then
# ~/.mu2edaq/current/man, the man pages of the installed release (contract 1.5), as 10-path
# appends ~/.mu2edaq/current/bin. Unset or empty MANPATH becomes those directories plus a
# trailing ":", which keeps man-db's own search path. Otherwise the missing ones are prepended,
# in that order, and the rest is kept verbatim. Relative and empty entries are ignored
# (df_path_prepend). Exported. Idempotent.
# shellcheck disable=SC2154  # the knobs come from df_cfg_load env (lib/core.sh)
if [ -z "${MANPATH:-}" ]; then
  MANPATH=
  df_path_prepend MANPATH "$MU2EDAQ_DOTFILES_MANPATH_PREPEND" "$HOME/.mu2edaq/current/man"
  MANPATH=$MANPATH:
else
  df_path_prepend MANPATH "$MU2EDAQ_DOTFILES_MANPATH_PREPEND" "$HOME/.mu2edaq/current/man"
fi
export MANPATH
