# shellcheck shell=sh
# sh.d/10-path (stream A1; INTERFACES section 4, ENV phase: every shell, builtins only).
# PATH = PATH_PREPEND (default ~/.local/bin), the system path, PATH_APPEND (default ~/bin), then
# ~/.mu2edaq/current/bin: the order of the live accounts (DESIGN B.5). Entries already present
# stay where they are; duplicates go, the first occurrence wins. Idempotent. uv's
# ~/.local/bin/env is not sourced: all it does is add ~/.local/bin.
# shellcheck disable=SC2154  # the knobs come from df_cfg_load env (lib/core.sh)
df_path_prepend PATH "$MU2EDAQ_DOTFILES_PATH_PREPEND"; df_path_append PATH "$MU2EDAQ_DOTFILES_PATH_APPEND" "$HOME/.mu2edaq/current/bin"; df_path_dedup PATH
export PATH
