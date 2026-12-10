# shellcheck shell=sh
# mu2edaq-bootstrap runtime/lib/krb.sh: Kerberos cache, person and identity helpers (stream A3).
#
# Sourced by runtime/libexec/mu2edaq-session and runtime/libexec/mu2edaq-identity, after
# lib/common.sh (df_timeout, df_rt) and lib/emit.sh (df_emit_*), and after df_load_config (the
# MU2EDAQ_DOTFILES_* knobs). Never sourced by a login shell. POSIX sh.
# Contract: docs/INTERFACES.md sections 6 and 10; DESIGN B.6 and B.7.
#
# Every external command started here runs under df_timeout, reads /dev/null and has file
# descriptor 3 closed: the helpers write their eval code to fd 3, and a child that kept it
# open would make the caller's  eval "$(helper)"  wait for that child.
#
# Functions (status 0 on success)
#   df_cc_class CCNAME UID       Print shared, delegated, ours or other (INTERFACES 10):
#                                  shared     "", FILE:/tmp/krb5cc_<uid>, /tmp/krb5cc_<uid>, KCM:,
#                                             KCM:<uid>, KEYRING:persistent:<uid>
#                                  delegated  FILE:/tmp/krb5cc_<uid>_ + exactly 6 of [A-Za-z0-9]
#                                             (sshd), or KCM:<uid>:* when SSH_CONNECTION is set
#                                  ours       FILE:/tmp/krb5cc_<uid>_mu2e_*
#                                  other      anything else
#   df_cc_principal CCNAME       Print the default principal of the cache (MIT "Default principal:"
#                                or Heimdal "Principal:"), or nothing with status 1 (124 when
#                                klist got no answer). klist runs under df_timeout
#                                df_krb_cache_to with KRB5CCNAME=CCNAME, or with
#                                KRB5CCNAME unset when CCNAME is empty: MIT krb5 takes an empty
#                                KRB5CCNAME for a FILE cache named "", not for the default.
#   df_cc_collection_ticket CCNAME UID
#                                Status 0 and df_cc_coll_principal set when the shared cache CCNAME
#                                is a KEYRING/KCM collection whose primary cache holds a krbtgt
#                                ticket with the FORWARDED flag (klist -f, flags field has f) that
#                                started within KRB_COLLECTION_WINDOW seconds if that is > 0 (default
#                                0: no age check): the ticket sshd delegated to this login (1.7 (krb
#                                collections)). The principal is not judged here (df_is_person).
#   df_is_person PRINCIPAL       Status 0 if PRINCIPAL is <name>@<KRB_REALM> where <name> matches
#                                [A-Za-z0-9_][A-Za-z0-9._-]* (so it has no "/") and is not a group
#                                account listed in generated/accounts.tsv. Fails closed (status 1,
#                                "no person") when accounts.tsv cannot be read.
#   df_keytab_for ACCOUNT        Print two lines, the keytab and the principal of the group kinit,
#                                or fail with status 1 and print nothing:
#                                  keytab: KRB_KEYTAB_DIR/<name>.keytab, where <name> is the
#                                    accounts.tsv keytab column of ACCOUNT ("-" or no row: ACCOUNT);
#                                    else KRB_FALLBACK_KEYTAB (relative to KRB_KEYTAB_DIR unless
#                                    absolute; the value "none" disables the fallback);
#                                  principal: KRB_PRINCIPAL if set, else the last word of the
#                                    first "klist -k" line that ends in @KRB_REALM (bounded).
#                                The reason of a failure is left in _df_kt_why (one line).
#   df_new_private_cc UID        Print FILE:/tmp/krb5cc_<uid>_mu2e_<16 hex> for a name that does
#                                not exist yet (8 bytes of /dev/urandom). The cache file itself is
#                                created by kinit (MIT: mode 0600, O_EXCL).
#   df_with_cc CCNAME CMD...     Run CMD in a subshell with KRB5CCNAME=CCNAME exported, or with
#                                KRB5CCNAME unset when CCNAME is empty. Returns CMD's status.
#   df_valid_name NAME           Status 0 if NAME matches [A-Za-z0-9_][A-Za-z0-9._-]* and has at
#                                most 64 characters (user, identity, account and secret names;
#                                the rule of mu2edaq-kerberos).
#   df_valid_token TOKEN         Status 0 if TOKEN looks like an OpenBao/Vault token:
#                                [A-Za-z0-9][A-Za-z0-9._+/=-]*, at most 8192 characters (the
#                                TOKEN_RE of mu2edaq-kerberos). Such a value is safe inside single
#                                quotes in sh and csh and inside a curl config string.
#   df_person_lookup USER        Set df_person_name and df_person_email from generated/people.tsv
#                                (user name email); defaults <user> and <user>@fnal.gov. A field
#                                with a character csh cannot quote (' ! \ ` $; the renderer refuses
#                                them, so only a hand-edited table has one) is ignored in every
#                                shell and named in df_person_bad ("name", "email" or both): the
#                                identity is the same in sh and csh, and none of the four GIT_*
#                                variables can be dropped by lib/emit.sh.
#   df_ssh_key_for USER          Print the first existing $HOME/.ssh/id_<user>_ed25519,
#                                id_<user>_rsa, id_<user> (regular files); status 1 if none.
#   df_identity_emit USER SRC TTY
#                                Emit (lib/emit.sh) MU2EDAQ_PERSON=USER, MU2EDAQ_PERSON_SRC=SRC,
#                                MU2EDAQ_PERSON_TTY=TTY, GIT_AUTHOR_NAME/EMAIL and
#                                GIT_COMMITTER_NAME/EMAIL (people.tsv), and GIT_SSH_COMMAND=
#                                "ssh -i <key> -o IdentitiesOnly=yes" when df_ssh_key_for finds a
#                                key. Without a key an inherited GIT_SSH_COMMAND is unset only if
#                                it belongs to an earlier identity (MU2EDAQ_PERSON_TTY is set).
#                                The four GIT_AUTHOR_*/GIT_COMMITTER_* variables are always
#                                exported together: the managed .gitconfig sets
#                                user.useConfigOnly, so a missing one fails every commit (A6).
#                                Any other value that cannot be emitted (csh) is unset instead,
#                                so no variable of an earlier identity survives. One note when
#                                df_person_lookup ignored a people.tsv field. Status 1 for a bad
#                                USER.
#   df_vault_spnego CCNAME URL SECS
#                                Kerberos (SPNEGO) login to OpenBao with the ticket in CCNAME:
#                                curl -q -s --fail --negotiate -u : --delegation none
#                                --connect-timeout 1 --max-time SECS -X POST URL, under df_timeout
#                                SECS. On success the client token is in df_vault_token (checked
#                                with df_valid_token); on failure df_vault_why says why (one
#                                line, never the token). The token never appears in an argv and
#                                is never written to a file (~/.vault-token included).
#   df_krb_timeout               Set df_krb_to to the KRB_TIMEOUT knob (a positive integer; 5 when
#                                unset or invalid; kinit, a KDC round trip), df_krb_cache_to to
#                                the bound of the cache- and keytab-only calls (klist, klist -k,
#                                kdestroy: KRB_TIMEOUT, at most 2 s) and df_vault_to to
#                                VAULT_TIMEOUT (default 3).
#   df_tty_session               Set df_tty_sess to this process's terminal session,
#                                "<sid>.<start>": the session id and the start time (clock ticks
#                                since boot) of its leader, from /proc (builtins only); empty
#                                where /proc is missing (macOS). A pseudo-terminal NUMBER is
#                                reused as soon as its session ends (devpts hands out the lowest
#                                free index), so the tty name alone does not identify a terminal:
#                                the markers MU2EDAQ_{PERSON,VAULT,KRB}_TTY are paired with
#                                MU2EDAQ_TTY_SESSION (contract 1.4).
#   df_bind_stale                Status 0 when MU2EDAQ_TTY_SESSION names another terminal session
#                                than this one (both known): every tty marker in the environment
#                                then belongs to an earlier terminal that had the same name.
#   df_emit_bind_session         Emit MU2EDAQ_TTY_SESSION=df_tty_sess when it is known and differs
#                                from the environment; called wherever a tty marker is emitted.
#   df_pid_is_session_leader PID Status 0 when PID leads its terminal session (its /proc session id
#                                is PID), or when that cannot be told (no /proc).
#
# Variables
#   df_person_vars   the person-bound variables (INTERFACES 10) plus MU2EDAQ_IDENTITY_CC, the
#                    cache "mu2e-identity <user> --krb" made (A3 extension); tty-bound together.
#   df_vault_vars    VAULT_TOKEN BAO_TOKEN MU2EDAQ_VAULT_TTY.
#
# Internal: _df_keytab_resolve ACCOUNT sets _df_kt_path, _df_kt_princ and _df_kt_why;
# _df_csh_unquotable VALUE tests for the characters lib/emit.sh drops in csh.

_df_krb_nl='
'
_df_krb_tab=$(printf '\t')
# shellcheck disable=SC2034 # read by the sourcing helpers
df_person_vars='MU2EDAQ_PERSON MU2EDAQ_PERSON_SRC MU2EDAQ_PERSON_TTY GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL GIT_SSH_COMMAND MU2EDAQ_IDENTITY_CC'
# shellcheck disable=SC2034 # read by the sourcing helpers
df_vault_vars='VAULT_TOKEN BAO_TOKEN MU2EDAQ_VAULT_TTY'

df_tty_session() {
  df_tty_sess=
  [ -r /proc/self/stat ] || return 1
  IFS= read -r _df_ts_l </proc/self/stat || return 1
  _df_ts_l=${_df_ts_l##*) }
  # shellcheck disable=SC2086 # the fields after the command name: a state letter and numbers
  set -- $_df_ts_l
  _df_ts_sid=${4:-}
  case $_df_ts_sid in '' | *[!0-9]*) return 1 ;; esac
  _df_ts_st=
  if [ -r "/proc/$_df_ts_sid/stat" ] && IFS= read -r _df_ts_l <"/proc/$_df_ts_sid/stat"; then
    _df_ts_l=${_df_ts_l##*) }
    # shellcheck disable=SC2086
    set -- $_df_ts_l
    _df_ts_st=${20:-}
    case $_df_ts_st in *[!0-9]*) _df_ts_st= ;; esac
  fi
  df_tty_sess=$_df_ts_sid${_df_ts_st:+.$_df_ts_st}
  return 0
}

df_bind_stale() {
  [ -n "${df_tty_sess+x}" ] || df_tty_session || :
  [ -n "${MU2EDAQ_TTY_SESSION:-}" ] && [ -n "$df_tty_sess" ] && [ "$MU2EDAQ_TTY_SESSION" != "$df_tty_sess" ]
}

df_emit_bind_session() {
  [ -n "${df_tty_sess+x}" ] || df_tty_session || :
  [ -n "$df_tty_sess" ] || return 0
  [ "${MU2EDAQ_TTY_SESSION:-}" = "$df_tty_sess" ] && return 0
  df_emit_export MU2EDAQ_TTY_SESSION "$df_tty_sess"
  MU2EDAQ_TTY_SESSION=$df_tty_sess
}

df_pid_is_session_leader() {
  case ${1:-} in '' | *[!0-9]*) return 1 ;; esac
  [ -r "/proc/$1/stat" ] || return 0
  IFS= read -r _df_sl_l <"/proc/$1/stat" || return 0
  _df_sl_l=${_df_sl_l##*) }
  # shellcheck disable=SC2086
  set -- "$1" $_df_sl_l
  [ "${5:-}" = "$1" ]
}

df_krb_timeout() {
  df_krb_to=${MU2EDAQ_DOTFILES_KRB_TIMEOUT:-5}
  case $df_krb_to in '' | *[!0-9]* | 0) df_krb_to=5 ;; esac
  # Calls that only touch a credential cache or a keytab (klist, klist -k, kdestroy) need no
  # KDC: at most 2 s, so a hung sssd-kcm costs a login seconds, not KRB_TIMEOUT per call.
  df_krb_cache_to=$df_krb_to
  [ "$df_krb_cache_to" -le 2 ] || df_krb_cache_to=2
  df_vault_to=${MU2EDAQ_DOTFILES_VAULT_TIMEOUT:-3}
  case $df_vault_to in '' | *[!0-9]* | 0) df_vault_to=3 ;; esac
  return 0
}

# _df_krb_gendir: set _df_krb_gen to the release's generated/ directory (status 1 if unknown).
_df_krb_gendir() {
  if [ -z "${_df_krb_gen:-}" ]; then
    if [ -n "${_mu2edaq_rt:-}" ]; then
      _df_krb_gen=$_mu2edaq_rt/generated
    elif _df_krb_gen=$(df_rt 2>/dev/null); then
      _df_krb_gen=$_df_krb_gen/generated
    else
      _df_krb_gen=
    fi
  fi
  [ -n "$_df_krb_gen" ]
}

df_valid_name() {
  case ${1:-} in '' | [!A-Za-z0-9_]* | *[!A-Za-z0-9._-]*) return 1 ;; esac
  [ ${#1} -le 64 ]
}

df_valid_token() {
  case ${1:-} in '' | [!A-Za-z0-9]* | *[!A-Za-z0-9._+/=-]*) return 1 ;; esac
  [ ${#1} -le 8192 ]
}

df_with_cc() {
  (
    if [ -n "${1:-}" ]; then
      KRB5CCNAME=$1
      export KRB5CCNAME
    else
      unset KRB5CCNAME
    fi
    shift
    "$@"
  )
}

df_cc_class() {
  _df_cl_cc=${1-}
  _df_cl_uid=${2-}
  case $_df_cl_uid in *[!0-9]*) _df_cl_uid= ;; esac
  if [ -z "$_df_cl_cc" ] || [ "$_df_cl_cc" = KCM: ]; then
    printf 'shared\n'
    return 0
  fi
  if [ -n "$_df_cl_uid" ]; then
    case $_df_cl_cc in
      "FILE:/tmp/krb5cc_$_df_cl_uid" | "/tmp/krb5cc_$_df_cl_uid" | "KCM:$_df_cl_uid" | \
        "KEYRING:persistent:$_df_cl_uid")
        printf 'shared\n'
        return 0
        ;;
      "FILE:/tmp/krb5cc_${_df_cl_uid}_mu2e_"*)
        printf 'ours\n'
        return 0
        ;;
      "FILE:/tmp/krb5cc_${_df_cl_uid}_"??????*)
        # sshd's per-login cache: OpenSSH's template krb5cc_<uid>_XXXXXXXXXX, of which glibc's
        # mkstemp fills only the last 6 (FILE:/tmp/krb5cc_51937_XXXX43y1Bv on EL9/EL10), so
        # 6 to 16 characters from [A-Za-z0-9] (1.7 (krb); 1.0-1.7 required exactly 6).
        case ${_df_cl_cc#"FILE:/tmp/krb5cc_${_df_cl_uid}_"} in
          *[!A-Za-z0-9]* | ?????????????????*) ;;
          *)
            printf 'delegated\n'
            return 0
            ;;
        esac
        ;;
      "KCM:$_df_cl_uid:"?*)
        if [ -n "${SSH_CONNECTION:-}" ]; then
          printf 'delegated\n'
          return 0
        fi
        ;;
    esac
  fi
  printf 'other\n'
  return 0
}

df_cc_principal() {
  df_krb_timeout
  _df_cp_rc=0
  _df_cp_out=$(df_with_cc "${1-}" df_timeout "$df_krb_cache_to" klist </dev/null 2>/dev/null 3>&-) ||
    _df_cp_rc=$?
  # A cache that did not answer (a hung KCM) is status 124, so the caller can leave it alone.
  [ "$_df_cp_rc" -ne 124 ] || return 124
  case $_df_cp_out in
    *"Default principal: "*) _df_cp_p=${_df_cp_out#*Default principal: } ;;
    *"Principal: "*) _df_cp_p=${_df_cp_out#*Principal: } ;;
    *) return 1 ;;
  esac
  _df_cp_p=${_df_cp_p%%"$_df_krb_nl"*}
  while :; do
    case $_df_cp_p in *[[:space:]]) _df_cp_p=${_df_cp_p%?} ;; *) break ;; esac
  done
  case $_df_cp_p in '' | *[[:space:]]*) return 1 ;; esac
  printf '%s\n' "$_df_cp_p"
}

# _df_cc_klist_epoch DATE TIME: set _df_ke_epoch to the epoch seconds of a klist time stamp, MIT's
# "MM/DD/YY HH:MM:SS" or "MM/DD/YYYY HH:MM:SS" (local time; a two-digit year below 70 is 20YY).
# GNU date -d (EL9, EL10) on the ISO form, else BSD date -j -f (macOS); both bounded. Status 1
# when the stamp is not in that form or neither date understands it.
_df_cc_klist_epoch() {
  _df_ke_epoch=
  case ${1:-} in
    [0-9][0-9]/[0-9][0-9]/[0-9][0-9][0-9][0-9]) _df_ke_y=${1##*/} ;;
    [0-9][0-9]/[0-9][0-9]/[0-9][0-9])
      _df_ke_y=${1##*/}
      case $_df_ke_y in [0-6]?) _df_ke_y=20$_df_ke_y ;; *) _df_ke_y=19$_df_ke_y ;; esac
      ;;
    *) return 1 ;;
  esac
  case ${2:-} in [0-9][0-9]:[0-9][0-9]:[0-9][0-9]) ;; *) return 1 ;; esac
  _df_ke_m=${1%%/*}
  _df_ke_d=${1#*/}
  _df_ke_d=${_df_ke_d%%/*}
  _df_ke_iso="$_df_ke_y-$_df_ke_m-$_df_ke_d $2"
  _df_ke_e=$(df_timeout 2 date -d "$_df_ke_iso" +%s </dev/null 2>/dev/null 3>&-) || _df_ke_e=
  case $_df_ke_e in '' | *[!0-9]*)
    _df_ke_e=$(df_timeout 2 date -j -f '%Y-%m-%d %H:%M:%S' "$_df_ke_iso" +%s </dev/null 2>/dev/null 3>&-) || _df_ke_e=
    ;;
  esac
  case $_df_ke_e in '' | *[!0-9]*) return 1 ;; esac
  _df_ke_epoch=$_df_ke_e
  return 0
}

# df_cc_collection_ticket CCNAME UID: the person capture of INTERFACES 10 (1.7 (krb collections)).
# Status 0 and df_cc_coll_principal set when CCNAME (a shared cache) is a collection cache whose
# primary cache holds a krbtgt ticket that sshd just delegated; status 1 otherwise. It does not
# judge the principal (df_is_person does). A collection cache is KRB5CCNAME empty with the default
# cache (the "Ticket cache:" line of klist) KEYRING: or KCM:, or KRB5CCNAME KEYRING:persistent:<uid>[:...],
# KCM:<uid>[:...] or KCM:. One klist -f under LC_ALL=C, bounded by df_krb_cache_to. Conditions:
#   - the krbtgt/<realm>@<realm> line is followed by a MIT "Flags:" field containing f (forwarded;
#     a person's own kinit has no f: the flag tells sshd's delegation apart);
#   - with KRB_COLLECTION_WINDOW > 0 only: its "Valid starting" time is at most that many seconds
#     before now and at most 60 s after it. Default 0 (no age check): a forwarded TGT keeps the start
#     time of the client's first forward (macOS reuses it; live mu2e-mc1-worker-17, 2026-12-10: 21 min
#     old on a fresh login), so the age does not tell this login's ticket from an earlier one.
# The caller has already checked SSH_CONNECTION, --login, IDENTITY_AUTO and the knob.
# df_cc_coll_principal is an output, read by the calling helper.
# shellcheck disable=SC2034
df_cc_collection_ticket() {
  df_cc_coll_principal=
  _df_cc_cc=${1-}
  _df_cc_uid=${2-}
  case $_df_cc_uid in '' | *[!0-9]*) return 1 ;; esac
  case $_df_cc_cc in
    '' | KCM: | "KCM:$_df_cc_uid" | "KCM:$_df_cc_uid:"* | "KEYRING:persistent:$_df_cc_uid" | \
      "KEYRING:persistent:$_df_cc_uid:"*) ;;
    *) return 1 ;;
  esac
  df_krb_timeout
  _df_cc_win=${MU2EDAQ_DOTFILES_KRB_COLLECTION_WINDOW:-0}
  case $_df_cc_win in '' | *[!0-9]*) _df_cc_win=0 ;; esac
  _df_cc_realm=${MU2EDAQ_DOTFILES_KRB_REALM:-FNAL.GOV}
  _df_cc_out=$(
    LC_ALL=C
    export LC_ALL
    df_with_cc "$_df_cc_cc" df_timeout "$df_krb_cache_to" klist -f </dev/null 2>/dev/null 3>&-
  ) || return 1
  _df_cc_name=
  _df_cc_p=
  _df_cc_in=0
  _df_cc_got=0
  _df_cc_d=
  _df_cc_t=
  _df_cc_fl=
  _df_cc_rest=$_df_cc_out$_df_krb_nl
  while [ -n "$_df_cc_rest" ]; do
    _df_cc_l=${_df_cc_rest%%"$_df_krb_nl"*}
    _df_cc_rest=${_df_cc_rest#*"$_df_krb_nl"}
    while :; do
      case $_df_cc_l in *[[:space:]]) _df_cc_l=${_df_cc_l%?} ;; *) break ;; esac
    done
    case $_df_cc_l in
      "Ticket cache: "*) _df_cc_name=${_df_cc_l#Ticket cache: } ;;
      "Default principal: "*) _df_cc_p=${_df_cc_l#Default principal: } ;;
      [0-9][0-9]/[0-9][0-9]/*"krbtgt/$_df_cc_realm@$_df_cc_realm")
        if [ "$_df_cc_got" = 0 ]; then
          _df_cc_in=1
          _df_cc_d=${_df_cc_l%%[[:space:]]*}
          _df_cc_t=${_df_cc_l#"$_df_cc_d"}
          _df_cc_t=${_df_cc_t#"${_df_cc_t%%[![:space:]]*}"}
          _df_cc_t=${_df_cc_t%%[[:space:]]*}
        fi
        ;;
      [0-9][0-9]/[0-9][0-9]/*) _df_cc_in=0 ;;
      *"Flags: "*)
        if [ "$_df_cc_in" = 1 ]; then
          _df_cc_fl=${_df_cc_l#*Flags: }
          _df_cc_got=1
          _df_cc_in=0
        fi
        ;;
    esac
  done
  [ "$_df_cc_got" = 1 ] && [ -n "$_df_cc_p" ] || return 1
  case $_df_cc_cc in
    '') case $_df_cc_name in KEYRING:* | KCM:*) ;; *) return 1 ;; esac ;;
  esac
  case $_df_cc_fl in *f*) ;; *) return 1 ;; esac
  if [ "$_df_cc_win" -gt 0 ]; then
    _df_cc_klist_epoch "$_df_cc_d" "$_df_cc_t" || return 1
    _df_cc_now=$(df_now) || return 1
    _df_cc_age=$((_df_cc_now - _df_ke_epoch))
    [ "$_df_cc_age" -ge -60 ] && [ "$_df_cc_age" -le "$_df_cc_win" ] || return 1
  fi
  df_cc_coll_principal=$_df_cc_p
  return 0
}

# _df_is_group_account NAME: status 0 if NAME is listed in generated/accounts.tsv, 1 if not,
# 2 if the table cannot be read.
_df_is_group_account() {
  _df_krb_gendir || return 2
  [ -f "$_df_krb_gen/accounts.tsv" ] && [ -r "$_df_krb_gen/accounts.tsv" ] || return 2
  while IFS=$_df_krb_tab read -r _df_ga_a _df_ga_rest; do
    if [ "$_df_ga_a" = "$1" ]; then
      return 0
    fi
  done <"$_df_krb_gen/accounts.tsv"
  return 1
}

df_is_person() {
  _df_ip_realm=${MU2EDAQ_DOTFILES_KRB_REALM:-FNAL.GOV}
  case ${1:-} in *"@$_df_ip_realm") ;; *) return 1 ;; esac
  _df_ip_name=${1%"@$_df_ip_realm"}
  df_valid_name "$_df_ip_name" || return 1
  _df_is_group_account "$_df_ip_name"
  [ $? -eq 1 ]
}

_df_keytab_resolve() {
  _df_kt_path=
  _df_kt_princ=
  _df_kt_why=
  df_krb_timeout
  if ! df_valid_name "${1:-}"; then
    _df_kt_why="invalid account name '${1:-}'"
    return 1
  fi
  _df_kt_name=$1
  if _df_krb_gendir && [ -r "$_df_krb_gen/accounts.tsv" ]; then
    while IFS=$_df_krb_tab read -r _df_kt_a _df_kt_kind _df_kt_col _df_kt_rest; do
      [ "$_df_kt_a" = "$1" ] || continue
      case $_df_kt_col in '' | -) ;; *) df_valid_name "$_df_kt_col" && _df_kt_name=$_df_kt_col ;; esac
      break
    done <"$_df_krb_gen/accounts.tsv"
  fi
  _df_kt_dir=${MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR:-${HOME:-}/.krb5}
  _df_kt_try=$_df_kt_dir/$_df_kt_name.keytab
  if [ -f "$_df_kt_try" ] && [ -r "$_df_kt_try" ]; then
    _df_kt_path=$_df_kt_try
  else
    _df_kt_fb=${MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB:-mu2edaq.keytab}
    case $_df_kt_fb in
      none)
        _df_kt_why="no keytab $_df_kt_try (fallback disabled)"
        return 1
        ;;
      /*) ;;
      *) _df_kt_fb=$_df_kt_dir/$_df_kt_fb ;;
    esac
    if [ -f "$_df_kt_fb" ] && [ -r "$_df_kt_fb" ]; then
      _df_kt_path=$_df_kt_fb
    elif [ "$_df_kt_fb" = "$_df_kt_try" ]; then
      _df_kt_why="no keytab $_df_kt_try"
      return 1
    else
      _df_kt_why="no keytab $_df_kt_try or $_df_kt_fb"
      return 1
    fi
  fi
  _df_kt_princ=${MU2EDAQ_DOTFILES_KRB_PRINCIPAL:-}
  if [ -z "$_df_kt_princ" ]; then
    _df_kt_realm=${MU2EDAQ_DOTFILES_KRB_REALM:-FNAL.GOV}
    _df_kt_out=$(df_timeout "$df_krb_cache_to" klist -k "$_df_kt_path" </dev/null 2>/dev/null 3>&-) || :
    # Line by line without a here-document (bash 3.2 backs those with files in /tmp).
    _df_kt_rest=$_df_kt_out$_df_krb_nl
    while [ -n "$_df_kt_rest" ]; do
      _df_kt_l=${_df_kt_rest%%"$_df_krb_nl"*}
      _df_kt_rest=${_df_kt_rest#*"$_df_krb_nl"}
      while :; do
        case $_df_kt_l in *[[:space:]]) _df_kt_l=${_df_kt_l%?} ;; *) break ;; esac
      done
      case $_df_kt_l in
        *"@$_df_kt_realm")
          _df_kt_princ=${_df_kt_l##*[[:space:]]}
          break
          ;;
      esac
    done
    if [ -z "$_df_kt_princ" ]; then
      _df_kt_why="no principal @$_df_kt_realm in keytab $_df_kt_path"
      return 1
    fi
  fi
  return 0
}

df_keytab_for() {
  _df_keytab_resolve "${1:-}" || return 1
  printf '%s\n%s\n' "$_df_kt_path" "$_df_kt_princ"
}

df_new_private_cc() {
  case ${1:-} in '' | *[!0-9]*) return 1 ;; esac
  _df_nc_i=0
  while [ "$_df_nc_i" -lt 8 ]; do
    _df_nc_i=$((_df_nc_i + 1))
    _df_nc_raw=$(od -An -tx1 -N8 /dev/urandom 2>/dev/null) || _df_nc_raw=
    _df_nc_h=
    for _df_nc_b in $_df_nc_raw; do
      _df_nc_h=$_df_nc_h$_df_nc_b
    done
    case $_df_nc_h in *[!0-9a-f]*) _df_nc_h= ;; esac
    if [ ${#_df_nc_h} -ne 16 ]; then
      # No usable /dev/urandom: pid, time and the attempt number. Weak, but the name is
      # only a default: kinit creates the file with O_EXCL and refuses one that exists.
      _df_nc_t=$(date +%s 2>/dev/null) || _df_nc_t=0
      case $_df_nc_t in '' | *[!0-9]*) _df_nc_t=0 ;; esac
      _df_nc_h=$(printf '%06x%02x%08x' "$$" "$_df_nc_i" "$_df_nc_t" 2>/dev/null) || _df_nc_h=
      _df_nc_h=$(printf '%.16s' "$_df_nc_h")
      case $_df_nc_h in *[!0-9a-f]*) continue ;; esac
      [ ${#_df_nc_h} -eq 16 ] || continue
    fi
    _df_nc_p=/tmp/krb5cc_$1_mu2e_$_df_nc_h
    if [ ! -e "$_df_nc_p" ] && [ ! -L "$_df_nc_p" ]; then
      printf 'FILE:%s\n' "$_df_nc_p"
      return 0
    fi
  done
  return 1
}

# _df_csh_unquotable VALUE: status 0 if VALUE has a character lib/emit.sh cannot quote for csh.
_df_csh_unquotable() {
  case ${1-} in *"'"* | *'!'* | *\\* | *'`'* | *'$'*) return 0 ;; esac
  return 1
}

df_person_lookup() {
  df_person_name=${1:-}
  df_person_email=${1:-}@fnal.gov
  df_person_bad=
  _df_krb_gendir || return 0
  [ -f "$_df_krb_gen/people.tsv" ] && [ -r "$_df_krb_gen/people.tsv" ] || return 0
  while IFS=$_df_krb_tab read -r _df_pl_u _df_pl_n _df_pl_e _df_pl_rest; do
    [ "$_df_pl_u" = "$1" ] || continue
    case $_df_pl_n in
      '' | -) ;;
      *) if _df_csh_unquotable "$_df_pl_n"; then df_person_bad=name; else df_person_name=$_df_pl_n; fi ;;
    esac
    case $_df_pl_e in
      '' | -) ;;
      *)
        if _df_csh_unquotable "$_df_pl_e"; then
          df_person_bad=${df_person_bad:+$df_person_bad and }email
        else
          df_person_email=$_df_pl_e
        fi
        ;;
    esac
    break
  done <"$_df_krb_gen/people.tsv"
  return 0
}

df_ssh_key_for() {
  [ -n "${HOME:-}" ] && df_valid_name "${1:-}" || return 1
  for _df_sk_k in "id_${1}_ed25519" "id_${1}_rsa" "id_${1}"; do
    if [ -f "$HOME/.ssh/$_df_sk_k" ]; then
      printf '%s\n' "$HOME/.ssh/$_df_sk_k"
      return 0
    fi
  done
  return 1
}

# _df_emit_or_unset NAME VALUE: export NAME, or unset it when the value cannot be emitted.
_df_emit_or_unset() {
  df_emit_export "$1" "$2" || df_emit_unset "$1"
}

df_identity_emit() {
  df_valid_name "${1:-}" || return 1
  _df_ie_ours=${MU2EDAQ_PERSON_TTY:+1}
  df_person_lookup "$1"
  if [ -n "$df_person_bad" ]; then
    df_emit_note "people.tsv entry of $1: $df_person_bad ignored (a character csh cannot quote); default used"
  fi
  _df_emit_or_unset MU2EDAQ_PERSON "$1"
  _df_emit_or_unset MU2EDAQ_PERSON_SRC "${2:-}"
  _df_emit_or_unset MU2EDAQ_PERSON_TTY "${3:-}"
  df_emit_bind_session
  _df_emit_or_unset GIT_AUTHOR_NAME "$df_person_name"
  _df_emit_or_unset GIT_AUTHOR_EMAIL "$df_person_email"
  _df_emit_or_unset GIT_COMMITTER_NAME "$df_person_name"
  _df_emit_or_unset GIT_COMMITTER_EMAIL "$df_person_email"
  _df_ie_key=
  if _df_ie_key=$(df_ssh_key_for "$1"); then
    case $_df_ie_key in
      *[!A-Za-z0-9._/@+-]*)
        # git runs GIT_SSH_COMMAND through the shell: only plain paths are used.
        df_emit_note "GIT_SSH_COMMAND not set: the path of $_df_ie_key needs quoting"
        _df_ie_key=
        ;;
    esac
  fi
  if [ -n "$_df_ie_key" ]; then
    _df_emit_or_unset GIT_SSH_COMMAND "ssh -i $_df_ie_key -o IdentitiesOnly=yes"
  elif [ -n "$_df_ie_ours" ] && [ -n "${GIT_SSH_COMMAND+x}" ]; then
    df_emit_unset GIT_SSH_COMMAND
  fi
  return 0
}

# _df_vault_token_from JSON: set df_vault_token from the "client_token" member of a login
# answer (no fork: the token is never handed to another program).
_df_vault_token_from() {
  _df_vt_j=$1
  case $_df_vt_j in *'"client_token"'*) ;; *) return 1 ;; esac
  _df_vt_j=${_df_vt_j#*\"client_token\"}
  _df_vt_j=${_df_vt_j#"${_df_vt_j%%[![:space:]]*}"}
  case $_df_vt_j in :*) _df_vt_j=${_df_vt_j#:} ;; *) return 1 ;; esac
  _df_vt_j=${_df_vt_j#"${_df_vt_j%%[![:space:]]*}"}
  case $_df_vt_j in \"*\"*) _df_vt_j=${_df_vt_j#\"} ;; *) return 1 ;; esac
  _df_vt_j=${_df_vt_j%%\"*}
  df_valid_token "$_df_vt_j" || return 1
  df_vault_token=$_df_vt_j
  return 0
}

# df_vault_token and df_vault_why are outputs, read by the calling helper.
# shellcheck disable=SC2034
df_vault_spnego() {
  df_vault_token=
  df_vault_why=
  _df_vs_to=${3:-3}
  case $_df_vs_to in '' | *[!0-9]* | 0) _df_vs_to=3 ;; esac
  case ${2:-} in
    http://?* | https://?*) ;;
    *)
      df_vault_why="the Vault URL '${2:-}' is not http(s)"
      return 1
      ;;
  esac
  if ! command -v curl >/dev/null 2>&1; then
    df_vault_why='curl is not installed'
    return 1
  fi
  _df_vs_out=$(df_with_cc "${1-}" df_timeout "$_df_vs_to" curl -q -s --fail --negotiate -u : \
    --delegation none --connect-timeout 1 --max-time "$_df_vs_to" -X POST "$2" \
    </dev/null 2>/dev/null 3>&-)
  _df_vs_rc=$?
  if [ "$_df_vs_rc" -ne 0 ]; then
    case $_df_vs_rc in
      124) df_vault_why="no answer from $2 within $_df_vs_to s" ;;
      6) df_vault_why="cannot resolve the host of $2" ;;
      7) df_vault_why="cannot connect to $2" ;;
      22) df_vault_why="$2 refused the login (HTTP error: no valid Kerberos ticket, or not authorised)" ;;
      28) df_vault_why="$2 did not answer within $_df_vs_to s" ;;
      35 | 51 | 53 | 54 | 58 | 59 | 60 | 66 | 77 | 80 | 83 | 90 | 91)
        df_vault_why="TLS error talking to $2 (curl exit $_df_vs_rc)" ;;
      *) df_vault_why="curl exit $_df_vs_rc for $2" ;;
    esac
    return 1
  fi
  if ! _df_vault_token_from "$_df_vs_out"; then
    df_vault_why="no usable client_token in the answer from $2"
    return 1
  fi
  return 0
}
