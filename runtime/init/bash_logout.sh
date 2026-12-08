# shellcheck shell=sh
# mu2edaq-bootstrap init/bash_logout.sh (stream A1): sourced by the ~/.bash_logout stub when a
# bash login shell exits. It only sources ~/.mu2edaq/local/logout.sh, the user's own logout
# drop-in. It never destroys Kerberos caches (D18): a group ticket in a private cache must
# outlive the ssh session for tmux and nohup children; mu2edaq-dotfiles doctor --clean-caches
# removes stale ones. Contract: docs/INTERFACES.md section 3. POSIX sh, builtins only.
if [ -n "${HOME:-}" ] && [ -f "$HOME/.mu2edaq/local/logout.sh" ] && [ -r "$HOME/.mu2edaq/local/logout.sh" ]; then
  # shellcheck source=/dev/null
  command . "$HOME/.mu2edaq/local/logout.sh" || :
fi
