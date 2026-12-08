# Test fixture of stream A4: stand-in for A1's sh.d/10-path.sh (ENV phase, builtins only).
df_path_prepend PATH "$MU2EDAQ_DOTFILES_PATH_PREPEND"
df_path_append PATH "$MU2EDAQ_DOTFILES_PATH_APPEND" "$HOME/.mu2edaq/current/bin"
df_path_dedup PATH
export PATH
