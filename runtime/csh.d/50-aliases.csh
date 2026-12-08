# 50-aliases (INTERACTIVE phase). docs/INTERFACES.md section 4; DESIGN B.5.
# The legacy aliases of the shift accounts (the retired ~/.aliases, from mu2edaq-shifter-tools
# login/aliases), in csh form. setup_online and setup-online source a bash script, so under
# csh they only say so (on stderr). sshx and nodes are in 40-tools; the CRV aliases of
# mu2e-dcs-01 are in host.d/mu2e-dcs-01.csh.
alias ll 'ls -l --color=auto'
alias l ll
alias rgrep 'grep -R'
alias ccgrep "grep -R --include='*.cc'"
alias hgrep "grep -R --include='*.h'"
alias srcgrep "grep -R --include='*.cc' --include='*.h'"
alias less 'less -S'
alias setup_online 'echo "setup_online: bash only (setup-online.sh must be sourced by bash)" >> /dev/stderr'
alias setup-online 'echo "setup-online: bash only (setup-online.sh must be sourced by bash)" >> /dev/stderr'
alias daq-status daq-status.sh
alias start-daq start-daq.sh
alias stop-daq stop-daq.sh
alias restart_ots '~/ots_ops/daq-operations/restart_ots.sh'
