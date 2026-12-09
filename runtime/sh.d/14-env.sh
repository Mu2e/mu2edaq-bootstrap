# shellcheck shell=sh
# sh.d/14-env (stream A1; INTERFACES section 4, ENV phase: every shell, builtins only).
#  - PAGER=less unless PAGER is already set. EDITOR is left alone.
#  - ENV=~/.mu2edaq/current/init/shrc.sh: the start file of interactive non-login sh.
#  - CETPKG_J (parallel build jobs, as in the legacy .bashrc), unless it is already set and not
#    empty (a person's own value, or the parent shell's, wins; csh 14-env does the same) = the
#    number of online CPUs, counted from /sys/devices/system/cpu/online ("0-63", "0-3,8-11",
#    "0") with read and arithmetic, nothing forked. When the file is missing (macOS) or does not
#    parse, CETPKG_J is not touched.
if [ -z "${PAGER:-}" ]; then
  PAGER=less
  export PAGER
fi
ENV=$HOME/.mu2edaq/current/init/shrc.sh
export ENV
if [ -z "${CETPKG_J:-}" ] && [ -f /sys/devices/system/cpu/online ] && [ -r /sys/devices/system/cpu/online ]; then
  _mu2edaq_cpu_list=
  read -r _mu2edaq_cpu_list </sys/devices/system/cpu/online || :
  _mu2edaq_cpu_n=0
  _mu2edaq_cpu_rest=${_mu2edaq_cpu_list:+$_mu2edaq_cpu_list,}
  while [ -n "$_mu2edaq_cpu_rest" ]; do
    _mu2edaq_cpu_r=${_mu2edaq_cpu_rest%%,*}
    _mu2edaq_cpu_rest=${_mu2edaq_cpu_rest#*,}
    case $_mu2edaq_cpu_r in
      *-*)
        _mu2edaq_cpu_a=${_mu2edaq_cpu_r%-*}
        _mu2edaq_cpu_b=${_mu2edaq_cpu_r#*-}
        ;;
      *)
        _mu2edaq_cpu_a=$_mu2edaq_cpu_r
        _mu2edaq_cpu_b=$_mu2edaq_cpu_r
        ;;
    esac
    # Plain decimals only: no sign, no leading zero (arithmetic would read 010 as octal).
    case $_mu2edaq_cpu_a:$_mu2edaq_cpu_b in
      *[!0-9:]* | :* | *: | 0[0-9]* | *:0[0-9]*)
        _mu2edaq_cpu_n=0
        break
        ;;
    esac
    if [ "$_mu2edaq_cpu_b" -lt "$_mu2edaq_cpu_a" ]; then
      _mu2edaq_cpu_n=0
      break
    fi
    _mu2edaq_cpu_n=$((_mu2edaq_cpu_n + _mu2edaq_cpu_b - _mu2edaq_cpu_a + 1))
  done
  if [ "$_mu2edaq_cpu_n" -gt 0 ]; then
    CETPKG_J=$_mu2edaq_cpu_n
    export CETPKG_J
  fi
  unset _mu2edaq_cpu_list _mu2edaq_cpu_n _mu2edaq_cpu_rest _mu2edaq_cpu_r _mu2edaq_cpu_a _mu2edaq_cpu_b
fi
