# shellcheck shell=sh
# sh.d/85-account (stream A1; INTERFACES section 4; INTERACTIVE phase): account.d/<account>.sh
# for the group account this shell runs as ($USER, else $LOGNAME, else the account the release
# was installed for). A .bash twin replaces the .sh file under bash; MU2EDAQ_DOTFILES_SKIP names
# apply. Driver variable: _mu2edaq_rt (release directory).
# shellcheck disable=SC2154
_mu2edaq_acct=${USER:-${LOGNAME:-${MU2EDAQ_DF_ACCOUNT:-}}}
case $_mu2edaq_acct in
  '' | .* | *[!A-Za-z0-9._-]*) ;;
  *)
    if df_frag_pick "$_mu2edaq_rt/account.d/$_mu2edaq_acct.sh"; then
      # shellcheck source=/dev/null
      command . "$_df_frag" || :
    fi
    ;;
esac
unset _mu2edaq_acct
