# shellcheck shell=sh
# sh.d/80-host (stream A1; INTERFACES section 4; INTERACTIVE phase).
# generated/hostgroups.sh gives the host groups of this host (config/hosts.yaml); then
# host.d/group-<group>.sh for each group, in order, then host.d/<short host>.sh (for example
# mu2e-dcs-01: crv-poe, crv-cmd, crv-roc1, crv-roc2). A .bash twin replaces a .sh file under bash;
# MU2EDAQ_DOTFILES_SKIP names apply. The host is passed explicitly: dash does not set HOSTNAME.
# Driver variables: _mu2edaq_rt (release directory), _mu2edaq_host (short host name, may be empty).
# shellcheck disable=SC2154
if [ -n "${_mu2edaq_host:-}" ]; then
  if [ -f "$_mu2edaq_rt/generated/hostgroups.sh" ] && [ -r "$_mu2edaq_rt/generated/hostgroups.sh" ]; then
    # shellcheck source=../generated/hostgroups.sh
    command . "$_mu2edaq_rt/generated/hostgroups.sh" || :
    if command -v _mu2edaq_hostgroups >/dev/null 2>&1; then
      _mu2edaq_hostgroups "$_mu2edaq_host"
      _mu2edaq_hg_rest=${_mu2edaq_groups:-}
      while [ -n "$_mu2edaq_hg_rest" ]; do
        _mu2edaq_hg=${_mu2edaq_hg_rest%% *}
        case $_mu2edaq_hg_rest in
          *' '*) _mu2edaq_hg_rest=${_mu2edaq_hg_rest#* } ;;
          *) _mu2edaq_hg_rest= ;;
        esac
        if [ -n "$_mu2edaq_hg" ] && df_frag_pick "$_mu2edaq_rt/host.d/group-$_mu2edaq_hg.sh"; then
          # shellcheck source=/dev/null
          command . "$_df_frag" || :
        fi
      done
      unset -f _mu2edaq_hostgroups
      unset _mu2edaq_groups _mu2edaq_hg _mu2edaq_hg_rest
    fi
  fi
  if df_frag_pick "$_mu2edaq_rt/host.d/$_mu2edaq_host.sh"; then
    # shellcheck source=/dev/null
    command . "$_df_frag" || :
  fi
fi
