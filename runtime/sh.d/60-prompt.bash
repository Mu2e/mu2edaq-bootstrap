# shellcheck shell=bash
# sh.d/60-prompt.bash (stream A1; INTERFACES section 4; INTERACTIVE phase): the bash prompt of the
# legacy .bashrc, [user@host: dir]: with user@host in blue and the directory in green (\[ \] keep
# readline's width right). PS1 is not exported (other shells cannot read these escapes), and
# PROMPT_COMMAND is never touched.
PS1='[\[\e[34m\]\u@\h\[\e[0m\]: \[\e[32m\]\W\[\e[0m\]]: '
