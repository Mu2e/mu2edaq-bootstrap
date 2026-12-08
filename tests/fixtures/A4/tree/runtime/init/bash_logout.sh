# Test fixture of stream A4: stand-in for A1's init/bash_logout.sh. Never kdestroy.
if [ -r "$HOME/.mu2edaq/local/logout.sh" ]; then
  # shellcheck source=/dev/null
  . "$HOME/.mu2edaq/local/logout.sh"
fi
