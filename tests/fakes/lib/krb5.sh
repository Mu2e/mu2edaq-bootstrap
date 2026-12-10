# shellcheck shell=sh
# The krb_* variables set here are outputs read by the sourcing shims (kinit, klist, kdestroy).
# shellcheck disable=SC2034
# Fake Kerberos state shared by the kinit, klist and kdestroy shims (sourced; POSIX sh).
# Owner: stream E. Format and behaviour: tests/fakes/README.md.
#
# Credential caches: FILE: caches (and plain absolute paths) are materialised, as text files
#   fake-krb5-ccache 1
#   principal <name@REALM>
#   issued <epoch>
#   expires <epoch>
#   flags <letters>           optional, the MIT ticket flags klist -f prints (default FRIA;
#                             f marks a forwarded ticket, the one sshd delegates)
# KEYRING:persistent:<uid>[:<sub>] and KCM:[<uid>[:<sub>]] are collections reduced to their primary
# cache, one file in the same format below $SHIM_KRB5_ROOT/collection/ (krb_coll_file); without
# SHIM_KRB5_ROOT, or when no file exists, they are empty. Other cache types (MEMORY:, API:,
# DIR:) are accepted and always empty. $SHIM_KRB5_DEFAULT_CC names the default cache for an
# unset KRB5CCNAME (krb5.conf default_ccache_name).
# When $SHIM_KRB5_ROOT is set, cache paths /tmp/krb5cc* are relocated below it
# (/tmp/krb5cc_1000 -> $SHIM_KRB5_ROOT/tmp/krb5cc_1000), so tests never touch the real /tmp.
# The fake ssh sets it to the host sandbox, which gives every fleet host its own /tmp.
#
# Keytabs: text files, one principal per line, optionally preceded by a KVNO; '#' comments.
# Keytab paths are used as given (they live in homes, which are real or sandbox paths).

# krb_default_uid: print the uid used for the default cache name. The real id is called
# directly, so a klist never shows up as an extra "id" record in $SHIM_LOG.
krb_default_uid() {
  if [ -n "${FAKE_FLEET_UID:-}" ]; then
    printf '%s\n' "$FAKE_FLEET_UID"
  elif [ -n "${SHIM_ID_UID:-}" ]; then
    printf '%s\n' "$SHIM_ID_UID"
  elif shim_find_real id; then
    "${_shim_real:?}" -u
  else
    printf '0\n'
  fi
}

# krb_map PATH: print a cache PATH, with $SHIM_KRB5_ROOT prepended for /tmp/krb5cc* names.
krb_map() {
  case $1 in
    /tmp/krb5cc*) printf '%s%s\n' "${SHIM_KRB5_ROOT:-}" "$1" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

# krb_coll_file TYPE UID: print the file that holds the primary cache of a KEYRING or KCM
# collection ($SHIM_KRB5_ROOT/collection/<TYPE>_<UID>), or nothing without $SHIM_KRB5_ROOT.
krb_coll_file() {
  [ -n "${SHIM_KRB5_ROOT:-}" ] || return 0
  printf '%s/collection/%s_%s\n' "$SHIM_KRB5_ROOT" "$1" "$2"
}

# krb_resolve_cc NAME: set krb_cc_name (display name), krb_cc_type and krb_cc_file (empty for
# cache types that are not materialised). An empty NAME means $KRB5CCNAME, then
# $SHIM_KRB5_DEFAULT_CC (the default_ccache_name of krb5.conf, e.g. KEYRING:persistent:<uid>),
# then FILE:/tmp/krb5cc_<uid>. A KEYRING:persistent:<uid>[:<sub>] or KCM:[<uid>[:<sub>]] cache
# is the collection's primary cache (one file per collection, see krb_coll_file); klist shows
# KEYRING:persistent:<uid> as KEYRING:persistent:<uid>:<uid>, as MIT does.
krb_resolve_cc() {
  krb_cc_name=$1
  if [ -z "$krb_cc_name" ]; then
    krb_cc_name=${KRB5CCNAME:-}
  fi
  if [ -z "$krb_cc_name" ]; then
    krb_cc_name=${SHIM_KRB5_DEFAULT_CC:-FILE:/tmp/krb5cc_$(krb_default_uid)}
  fi
  krb_cc_file=
  case $krb_cc_name in
    FILE:*) krb_cc_type=FILE; krb_cc_file=$(krb_map "${krb_cc_name#FILE:}") ;;
    KEYRING:persistent:*)
      krb_cc_type=KEYRING
      _krb_u=${krb_cc_name#KEYRING:persistent:}
      case $_krb_u in *:*) ;; *) krb_cc_name=$krb_cc_name:$_krb_u ;; esac
      _krb_u=${_krb_u%%:*}
      case $_krb_u in '' | *[!0-9]*) ;; *) krb_cc_file=$(krb_coll_file KEYRING "$_krb_u") ;; esac
      ;;
    KCM:*)
      krb_cc_type=KCM
      _krb_u=${krb_cc_name#KCM:}
      _krb_u=${_krb_u%%:*}
      if [ -z "$_krb_u" ]; then
        _krb_u=$(krb_default_uid)
        krb_cc_name=KCM:$_krb_u
      fi
      case $_krb_u in '' | *[!0-9]*) ;; *) krb_cc_file=$(krb_coll_file KCM "$_krb_u") ;; esac
      ;;
    MEMORY:*|API:*|DIR:*|MSLSA:*) krb_cc_type=${krb_cc_name%%:*} ;;
    *:*) krb_cc_type=${krb_cc_name%%:*} ;;
    *) krb_cc_type=FILE; krb_cc_file=$(krb_map "$krb_cc_name"); krb_cc_name=FILE:$krb_cc_name ;;
  esac
}

# krb_read_cc: read $krb_cc_file into krb_principal, krb_issued, krb_expires. Returns 1 when the
# cache does not exist or holds no principal.
krb_read_cc() {
  krb_principal='' krb_issued='' krb_expires='' krb_flags=FRIA
  if [ -z "$krb_cc_file" ] || [ ! -f "$krb_cc_file" ]; then
    return 1
  fi
  while IFS=' ' read -r _krb_k _krb_v; do
    case $_krb_k in
      principal) krb_principal=$_krb_v ;;
      issued) krb_issued=$_krb_v ;;
      expires) krb_expires=$_krb_v ;;
      flags) krb_flags=$_krb_v ;;
      *) ;;
    esac
  done <"$krb_cc_file"
  [ -n "$krb_principal" ]
}

# krb_write_cc PRINCIPAL LIFETIME_S: write $krb_cc_file (mode 0600, parent created).
krb_write_cc() {
  _krb_now=$(date +%s)
  mkdir -p "${krb_cc_file%/*}" 2>/dev/null || :
  (
    umask 077
    printf 'fake-krb5-ccache 1\nprincipal %s\nissued %s\nexpires %s\n' \
      "$1" "$_krb_now" "$((_krb_now + $2))" >"$krb_cc_file"
  )
}

# krb_keytab_file NAME: print the keytab file for NAME (FILE:/x, WRFILE:/x or /x).
krb_keytab_file() {
  case $1 in
    FILE:*) printf '%s\n' "${1#FILE:}" ;;
    WRFILE:*) printf '%s\n' "${1#WRFILE:}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

# krb_keytab_entries FILE: print "KVNO PRINCIPAL" for every entry of a fake keytab.
krb_keytab_entries() {
  while read -r _krb_a _krb_b _krb_rest; do
    case $_krb_a in
      ''|'#'*) continue ;;
    esac
    case $_krb_a in
      *[!0-9]*) printf '1 %s\n' "$_krb_a" ;;
      *) [ -n "$_krb_b" ] && printf '%s %s\n' "$_krb_a" "$_krb_b" ;;
    esac
  done <"$1"
}

# krb_fmt_time EPOCH: print the time as MIT klist does (MM/DD/YY HH:MM:SS, local time;
# MM/DD/YYYY with SHIM_KLIST_YEAR4=1, the 4-digit variant).
krb_fmt_time() {
  _krb_yf=%y
  [ "${SHIM_KLIST_YEAR4:-}" != 1 ] || _krb_yf=%Y
  date -d "@$1" "+%m/%d/$_krb_yf %H:%M:%S" 2>/dev/null || date -r "$1" "+%m/%d/$_krb_yf %H:%M:%S" 2>/dev/null || printf '%s\n' "$1"
}
