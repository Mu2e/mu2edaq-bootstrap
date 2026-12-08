# shellcheck shell=sh
# sh.d/12-manpath (stream A1; INTERFACES section 4, ENV phase: every shell, builtins only).
# Unset or empty MANPATH becomes MANPATH_PREPEND (default ~/.local/share/man:~/man) plus a
# trailing ":", which keeps man-db's own search path. Otherwise the missing directories are
# prepended and the rest is kept verbatim. Exported. Idempotent.
# shellcheck disable=SC2154  # the knobs come from df_cfg_load env (lib/core.sh)
if [ -z "${MANPATH:-}" ]; then MANPATH="$MU2EDAQ_DOTFILES_MANPATH_PREPEND:"; else df_path_prepend MANPATH "$MU2EDAQ_DOTFILES_MANPATH_PREPEND"; fi; export MANPATH
