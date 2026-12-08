# shellcheck shell=sh
# sh.d/50-aliases (stream A1; INTERFACES section 4; INTERACTIVE phase): the legacy aliases of the
# shifter accounts (mu2edaq-shifter-tools login/aliases). sshx and nodes are in 40-tools; the
# crv-* aliases of mu2e-dcs-01 are in host.d/mu2e-dcs-01.sh. ~/.aliases is no longer read.
alias ll='ls -l --color=auto'
alias l='ll'
alias rgrep='grep -R'
alias ccgrep="grep -R --include='*.cc'"
alias hgrep="grep -R --include='*.h'"
alias srcgrep="grep -R --include='*.cc' --include='*.h'"
alias less='less -S'
# setup-online.sh must be sourced (it cds and defines the ots environment), and it is bash.
# shellcheck disable=SC3028
if [ -n "${BASH_VERSION:-}" ]; then
  alias setup_online='source "$HOME/bin/setup-online.sh"'
  alias setup-online='source "$HOME/bin/setup-online.sh"'
else
  alias setup_online='echo "setup_online: bash only" >&2; false'
  alias setup-online='echo "setup-online: bash only" >&2; false'
fi
alias daq-status='daq-status.sh'
alias start-daq='start-daq.sh'
alias stop-daq='stop-daq.sh'
alias restart_ots='~/ots_ops/daq-operations/restart_ots.sh'
