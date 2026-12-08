# 30-identity (INTERACTIVE phase). docs/INTERFACES.md sections 4 and 7; DESIGN B.7.
# The identity and credential commands as aliases (csh has no functions). Each passes its
# arguments with the history form \!* to mu2edaq-identity --csh and evals the code it prints:
#   mu2e-identity <user> [--krb] | --clear     per-shell git identity and ssh key, bound to the tty
#   mu2e-krb <identity> | --group | --back | --list
#   mu2e-vault-login                            recover a missing or expired Vault token
#   mu2e-whoami                                 report (on stderr) who this shell acts as
# They call the helper through ~/.mu2edaq/current, so a shell that is days old survives release
# GC. The helper may prompt for a password on /dev/tty (mu2e-identity --krb), so it is not
# wrapped in a timeout.
alias mu2e-identity 'eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh identity \!*`"'
alias mu2e-krb 'eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh krb \!*`"'
alias mu2e-vault-login 'eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh vault-login \!*`"'
alias mu2e-whoami 'eval "`~/.mu2edaq/current/libexec/mu2edaq-identity --csh whoami \!*`"'
