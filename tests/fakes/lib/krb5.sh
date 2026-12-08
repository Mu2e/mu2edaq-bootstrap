# shellcheck shell=sh
# The krb_* variables set here are outputs read by the sourcing shims (kinit, klist, kdestroy).
# shellcheck disable=SC2034
# Fake Kerberos state shared by the kinit, klist and kdestroy shims (sourced; POSIX sh).
# Owner: stream E. Format and behaviour: tests/fakes/README.md.
#
# Credential caches: only FILE: caches (and plain absolute paths) are materialised, as text files
#   fake-krb5-ccache 1
#   principal <name@REALM>
#   issued <epoch>
#   expires <epoch>
# Other cache types (KCM:, KEYRING:, MEMORY:, API:, DIR:) are accepted and always empty.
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

# krb_resolve_cc NAME: set krb_cc_name (display name), krb_cc_type and krb_cc_file (empty for
# cache types that are not materialised). An empty NAME means $KRB5CCNAME, then the default.
krb_resolve_cc() {
  krb_cc_name=$1
  if [ -z "$krb_cc_name" ]; then
    krb_cc_name=${KRB5CCNAME:-}
  fi
  if [ -z "$krb_cc_name" ]; then
    krb_cc_name=FILE:/tmp/krb5cc_$(krb_default_uid)
  fi
  krb_cc_file=
  case $krb_cc_name in
    FILE:*) krb_cc_type=FILE; krb_cc_file=$(krb_map "${krb_cc_name#FILE:}") ;;
    KCM:*|KEYRING:*|MEMORY:*|API:*|DIR:*|MSLSA:*) krb_cc_type=${krb_cc_name%%:*} ;;
    *:*) krb_cc_type=${krb_cc_name%%:*} ;;
    *) krb_cc_type=FILE; krb_cc_file=$(krb_map "$krb_cc_name"); krb_cc_name=FILE:$krb_cc_name ;;
  esac
}

# krb_read_cc: read $krb_cc_file into krb_principal, krb_issued, krb_expires. Returns 1 when the
# cache does not exist or holds no principal.
krb_read_cc() {
  krb_principal='' krb_issued='' krb_expires=''
  if [ -z "$krb_cc_file" ] || [ ! -f "$krb_cc_file" ]; then
    return 1
  fi
  while IFS=' ' read -r _krb_k _krb_v; do
    case $_krb_k in
      principal) krb_principal=$_krb_v ;;
      issued) krb_issued=$_krb_v ;;
      expires) krb_expires=$_krb_v ;;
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

# krb_fmt_time EPOCH: print the time as klist does (MM/DD/YYYY HH:MM:SS, local time).
krb_fmt_time() {
  date -d "@$1" '+%m/%d/%Y %H:%M:%S' 2>/dev/null || date -r "$1" '+%m/%d/%Y %H:%M:%S' 2>/dev/null || printf '%s\n' "$1"
}
