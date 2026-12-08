# mu2edaq-bootstrap runtime/lib/knobs.csh: built-in defaults of the ENV-phase knobs (stream A2).
#
# The last level of the knob resolution (docs/INTERFACES.md section 5): environment >
# ~/.mu2edaq/dotfiles.env > generated/{env,config}.csh > built-in. Sourced by init/csh.csh after
# generated/env.csh in every shell; fills the knobs that are still unset or empty (the generated
# files may be missing, DESIGN B.11). lib/knobs-interactive.csh holds the other knobs (the csh
# twins of core.sh "df_cfg_load env" and "all"). Shell variables, never setenv. The values mirror
# core.sh _df_cfg_builtin and config/defaults.yaml (tests/shell/test_A2_knobs.py).
if ($?HOME) then
  set _mu2edaq_kb_home=$HOME:q
else
  set _mu2edaq_kb_home=""
endif
if (! $?MU2EDAQ_DOTFILES_PATH_PREPEND) set MU2EDAQ_DOTFILES_PATH_PREPEND=""
if ($%MU2EDAQ_DOTFILES_PATH_PREPEND == 0) set MU2EDAQ_DOTFILES_PATH_PREPEND="${_mu2edaq_kb_home}/.local/bin"
if (! $?MU2EDAQ_DOTFILES_PATH_APPEND) set MU2EDAQ_DOTFILES_PATH_APPEND=""
if ($%MU2EDAQ_DOTFILES_PATH_APPEND == 0) set MU2EDAQ_DOTFILES_PATH_APPEND="${_mu2edaq_kb_home}/bin"
if (! $?MU2EDAQ_DOTFILES_MANPATH_PREPEND) set MU2EDAQ_DOTFILES_MANPATH_PREPEND=""
if ($%MU2EDAQ_DOTFILES_MANPATH_PREPEND == 0) set MU2EDAQ_DOTFILES_MANPATH_PREPEND="${_mu2edaq_kb_home}/.local/share/man:${_mu2edaq_kb_home}/man"
if (! $?MU2EDAQ_DOTFILES_SKIP) set MU2EDAQ_DOTFILES_SKIP=""
if (! $?MU2EDAQ_DOTFILES_TRACE) set MU2EDAQ_DOTFILES_TRACE=""
if ($%MU2EDAQ_DOTFILES_TRACE == 0) set MU2EDAQ_DOTFILES_TRACE="0"
unset _mu2edaq_kb_home
