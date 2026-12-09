# shellcheck shell=sh
# mu2edaq-bootstrap init/bash_logout.sh (stream A1): sourced by the ~/.bash_logout stub when a
# bash login shell exits. It sources ~/.mu2edaq/local/logout.sh, the user's own logout drop-in.
# The group ticket in a private cache must outlive the ssh session for tmux and nohup children
# (D18); mu2edaq-dotfiles doctor --clean-caches removes stale caches. A person's TGT from
# "mu2e-identity <user> --krb" (MU2EDAQ_IDENTITY_CC) must not outlive the login, though: every
# later user of the account could use it. When one is set, the identity helper destroys it if
# it is bound to this terminal and this shell leads the terminal session (contract 1.4; nothing
# is printed, the group cache is never touched). Contract: docs/INTERFACES.md section 3. POSIX sh.
if [ -n "${HOME:-}" ] && [ -f "$HOME/.mu2edaq/local/logout.sh" ] && [ -r "$HOME/.mu2edaq/local/logout.sh" ]; then
  # shellcheck source=/dev/null
  command . "$HOME/.mu2edaq/local/logout.sh" || :
fi
if [ -n "${MU2EDAQ_IDENTITY_CC:-}" ] && [ -n "${HOME:-}" ] &&
  [ -x "$HOME/.mu2edaq/current/libexec/mu2edaq-identity" ]; then
  "$HOME/.mu2edaq/current/libexec/mu2edaq-identity" --sh identity --logout "$$" >/dev/null 2>&1 || :
fi
