# shellcheck shell=sh
# sh.d/60-prompt (stream A1; INTERFACES section 4; INTERACTIVE phase): the POSIX prompt, the plain
# equivalent of the bash prompt of 60-prompt.bash: [user@host: dir]: . The user and the base name
# of the working directory are expanded at each prompt. PS1 is not exported, and PROMPT_COMMAND is
# never touched. Driver variable: _mu2edaq_host (short host name, may be empty).
# shellcheck disable=SC2016  # expanded when the prompt is shown, not here
case ${_mu2edaq_host:-} in
  '' | *[!A-Za-z0-9_-]*) PS1='[${USER:-${LOGNAME:-}}: ${PWD##*/}]: ' ;;
  *) PS1='[${USER:-${LOGNAME:-}}@'"$_mu2edaq_host"': ${PWD##*/}]: ' ;;
esac
