# shellcheck shell=sh
# mu2edaq-bootstrap runtime/lib/trust.sh: release-tag trust and update-state helpers (stream A5).
#
# Sourced by runtime/libexec/{mu2edaq-verify-tag,mu2edaq-update-check,mu2edaq-tail} and by
# runtime/bin/mu2edaq-dotfiles (A4), always AFTER lib/common.sh (df_timeout, df_log, df_now,
# df_is_strict_vtag, df_vercmp, df_atomic_write). Never sourced by login shells: these functions
# fork and may block, always bounded by df_timeout (gpg never runs at login, INTERFACES 11).
# Sourcing only defines functions and two constants. Contract: docs/INTERFACES.md sections 6, 9.3
# and 11; DESIGN B.9, B.10 and B.15. POSIX sh (dash, bash --posix, bash 3.2 to 5.2).
# Public functions are prefixed df_; temporaries are named _df_tr* / _df_vt*.
#
# Variables read (all optional):
#   DF_HOME           home whose ~/.mu2edaq/gnupg is used (default $HOME), as in lib/common.sh.
#   DF_TRUST_TIMEOUT  seconds allowed to each local git or gpg call (default 20).
#
# Functions
#   df_gnupg_init       Prepare the private GnuPG home $DF_HOME/.mu2edaq/gnupg (INTERFACES 2, 11)
#                       and export GNUPGHOME: directory 0700; gpg.conf with exactly batch, no-tty,
#                       no-autostart, no-auto-key-retrieve and trust-model always; a common.conf
#                       that does not enable use-keyboxd (GnuPG 2.4 on EL10, DESIGN B.12); and a
#                       trustdb.gpg, created once (with trust-model always gpg never creates it,
#                       and importing a revocation certificate then fails with "Fatal: can't open
#                       trustdb.gpg" and skips the rest of the file). Files are rewritten only when
#                       their content differs. Status 1 if the directory cannot be prepared.
#   df_git SECS ARG...  Run git isolated as in DESIGN B.10 and bounded by df_timeout SECS:
#                       GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
#                       GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false LC_ALL=C; DISPLAY,
#                       GIT_SSH_COMMAND and the repository-redirecting GIT_* variables unset;
#                       hooks, fsmonitor, the ext:: transport, auto gc and credential helpers
#                       off; ssh in BatchMode; stdin /dev/null. Status: git's, 124 on timeout.
#   df_pinned_fprs FILE Print the fingerprints of a pinned list (config/release-signers.fpr and
#                       state/trust-pinned/signers.fpr format: one fingerprint of 40 or 64 hex
#                       digits per line, blanks inside allowed, "#" starts a comment), upper case,
#                       one per line. Other lines are ignored. Status 1 if FILE is unreadable or
#                       holds no fingerprint.
#   df_verify_tag CLONE TAG PINNED_FPR_FILE [KEYFILE...]
#                       Apply INTERFACES 11 rules 1-5 to refs/tags/TAG of the git clone CLONE.
#                       KEYFILEs (the installed trust/release-signers.asc, ...) and the tagged
#                       commit's keys/release-signers.asc are imported into the private keyring
#                       first; trust comes only from PINNED_FPR_FILE, never from the candidate.
#                       Prints "ok <primary-key fingerprint> <tag object> <commit>" and returns
#                       0: the caller installs exactly that commit (a concurrent fetch may move
#                       the ref after this returns; contract 1.4). Otherwise prints
#                       "reject <reason>" and returns 6 for a trust reason, 4 for an
#                       environment reason (df_trust_reason_is_env; OD-4). Reasons, in the
#                       order they are checked:
#                         not-strict-tag no-clone no-git no-gpg no-pinned no-tag lightweight
#                         bad-tag-object name-mismatch not-a-commit no-commit no-version
#                         version-mismatch unsigned gnupg-init revoked-key expired-key
#                         expired-sig bad-sig no-pubkey err-sig verify-failed no-validsig
#                         unpinned, and timeout from any step.
#                       Left for the caller: _df_vt_why (the reason), _df_vt_detail (a one-line
#                       explanation), and on success _df_vt_fpr (the fingerprint),
#                       _df_vt_tagobj and _df_vt_commit (the verified objects).
#   df_trust_reason_is_env REASON
#                       Status 0 if a reject reason describes the environment (a timeout, a
#                       missing tool, clone or pinned list) rather than the tag itself; the update
#                       check records those as error:<reason>, the others as rejected:<reason>.
#   df_installed_value RELEASE_DIR KEY
#                       Print MU2EDAQ_DF_<KEY> from RELEASE_DIR/INSTALLED.sh (INTERFACES 9.2),
#                       which is read, never sourced. Status 1 if the file or the key is absent.
#   df_latest_read FILE Parse state/latest (INTERFACES 9.3: <status> <tag|-> <tagobj|-> <commit|->
#                       <checked-epoch> <checking-shorthost>) into _df_latest_status,
#                       _df_latest_tag, _df_latest_obj, _df_latest_commit, _df_latest_epoch and
#                       _df_latest_host. Status 1 (variables empty) if FILE is not a readable
#                       regular file or is malformed.
#   df_check_due FILE INTERVAL_H RETRY_H [NOW]
#                       Status 0 if an update check is due (DESIGN B.9 step 5): FILE (state/latest)
#                       is absent or malformed, or its checked-epoch is at least RETRY_H hours old
#                       after an error:* result, or INTERVAL_H hours old after any other result,
#                       or lies more than 300 s in the future (clock skew between NFS clients
#                       must not postpone checks). Epochs come from the file content, never from
#                       mtimes. Invalid hour values fall back to 24 and 4.
#   df_snoozed FILE TAG [NOW]
#                       Status 0 if state/update-snooze (<tag> <until-epoch> <who>@<shorthost>)
#                       snoozes TAG: NOW is before until-epoch and TAG is not newer than the
#                       snoozed tag (a newer candidate ignores the snooze, DESIGN B.9).

_df_tr_nl='
'
_df_tr_gpg_conf='# Managed by mu2edaq-bootstrap (runtime/lib/trust.sh). Rewritten before each use.
batch
no-tty
no-autostart
no-auto-key-retrieve
trust-model always
'
_df_tr_common_conf='# Managed by mu2edaq-bootstrap (runtime/lib/trust.sh): keyboxd stays off.
'

# _df_tr_secs: set _df_tr_t to the per-call timeout (DF_TRUST_TIMEOUT, default 20 s).
_df_tr_secs() {
  case ${DF_TRUST_TIMEOUT:-} in
    '' | *[!0-9]* | 0 | ??????*) _df_tr_t=20 ;;
    *) _df_tr_t=$DF_TRUST_TIMEOUT ;;
  esac
  return 0
}

# _df_tr_is_oid STRING: status 0 for a full SHA-1 or SHA-256 object name (lower-case hex).
_df_tr_is_oid() {
  case ${1:-} in '' | *[!0-9a-f]*) return 1 ;; esac
  [ ${#1} -eq 40 ] || [ ${#1} -eq 64 ]
}

# _df_tr_epoch VALUE: status 0 if VALUE is a plausible epoch or count (1-12 digits); sets
# _df_tr_num to it without leading zeros (shell arithmetic would read those as octal).
_df_tr_epoch() {
  case ${1:-} in '' | *[!0-9]* | ?????????????*) return 1 ;; esac
  _df_tr_num=$1
  while :; do
    case $_df_tr_num in 0?*) _df_tr_num=${_df_tr_num#0} ;; *) break ;; esac
  done
  return 0
}

df_git() {
  case ${1:-} in '' | *[!0-9]*) return 125 ;; esac
  _df_tr_gs=$1
  shift
  (
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
      GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_NAMESPACE GIT_CEILING_DIRECTORIES \
      GIT_DISCOVERY_ACROSS_FILESYSTEM GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT \
      GIT_SSH GIT_SSH_COMMAND GIT_SSH_VARIANT GIT_PROXY_COMMAND GIT_TEMPLATE_DIR \
      GIT_REDIRECT_STDOUT GIT_REDIRECT_STDERR GIT_QUARANTINE_PATH DISPLAY
    GIT_CONFIG_GLOBAL=/dev/null
    GIT_CONFIG_NOSYSTEM=1
    GIT_TERMINAL_PROMPT=0
    GIT_ASKPASS=/bin/false
    SSH_ASKPASS=/bin/false
    GIT_OPTIONAL_LOCKS=0
    LC_ALL=C
    export GIT_CONFIG_GLOBAL GIT_CONFIG_NOSYSTEM GIT_TERMINAL_PROMPT GIT_ASKPASS SSH_ASKPASS \
      GIT_OPTIONAL_LOCKS LC_ALL
    df_timeout "$_df_tr_gs" git -c core.hooksPath=/dev/null -c core.fsmonitor=false \
      -c protocol.ext.allow=never -c gc.auto=0 -c maintenance.auto=false \
      -c credential.helper= -c 'core.sshCommand=ssh -o BatchMode=yes' "$@" </dev/null
  )
}

# _df_tr_put FILE CONTENT: make FILE (mode 0600) hold exactly CONTENT; it is rewritten only if
# it differs, so a shared NFS home is not written on every use.
_df_tr_put() {
  if [ -f "$1" ] && [ -r "$1" ] && [ ! -L "$1" ]; then
    # Command substitution drops the trailing newline that CONTENT ends with.
    _df_tr_cur=$(cat "$1" 2>/dev/null) && [ "$_df_tr_cur$_df_tr_nl" = "$2" ] && {
      chmod 600 "$1" 2>/dev/null
      return 0
    }
  fi
  printf '%s' "$2" | df_atomic_write "$1" 600
}

df_gnupg_init() {
  _df_tr_gh=${DF_HOME:-${HOME:-}}
  case $_df_tr_gh in /*) ;; *) return 1 ;; esac
  _df_tr_gd=$_df_tr_gh/.mu2edaq/gnupg
  if [ ! -d "$_df_tr_gd" ]; then
    if [ ! -d "$_df_tr_gh/.mu2edaq" ]; then
      (umask 027 && mkdir -p "$_df_tr_gh/.mu2edaq") 2>/dev/null || return 1
    fi
    (umask 077 && mkdir "$_df_tr_gd") 2>/dev/null || [ -d "$_df_tr_gd" ] || return 1
  fi
  chmod 700 "$_df_tr_gd" 2>/dev/null || return 1
  _df_tr_put "$_df_tr_gd/gpg.conf" "$_df_tr_gpg_conf" || return 1
  _df_tr_put "$_df_tr_gd/common.conf" "$_df_tr_common_conf" || return 1
  GNUPGHOME=$_df_tr_gd
  export GNUPGHOME
  if [ ! -f "$_df_tr_gd/trustdb.gpg" ]; then
    _df_tr_secs
    df_timeout "$_df_tr_t" gpg --batch --no-tty --trust-model pgp --list-keys \
      </dev/null >/dev/null 2>&1
    [ -f "$_df_tr_gd/trustdb.gpg" ] || return 1
  fi
  unset _df_tr_gh _df_tr_gd _df_tr_cur
  return 0
}

df_pinned_fprs() {
  _df_tr_pf=${1:-}
  [ -n "$_df_tr_pf" ] && [ -f "$_df_tr_pf" ] && [ -r "$_df_tr_pf" ] || return 1
  _df_tr_pall=
  while IFS= read -r _df_tr_pl || [ -n "$_df_tr_pl" ]; do
    _df_tr_pl=${_df_tr_pl%%#*}
    # Remove every blank (spaces as gpg prints them, tabs, the CR of a CRLF file).
    while :; do
      case $_df_tr_pl in
        *[[:space:]]*) _df_tr_pl=${_df_tr_pl%%[[:space:]]*}${_df_tr_pl#*[[:space:]]} ;;
        *) break ;;
      esac
    done
    case $_df_tr_pl in '' | *[!0-9A-Fa-f]*) continue ;; esac
    case ${#_df_tr_pl} in 40 | 64) ;; *) continue ;; esac
    _df_tr_pall=$_df_tr_pall$_df_tr_pl$_df_tr_nl
  done <"$_df_tr_pf" 2>/dev/null
  if [ -z "$_df_tr_pall" ]; then
    unset _df_tr_pf _df_tr_pall _df_tr_pl
    return 1
  fi
  printf '%s' "$_df_tr_pall" | tr 'abcdef' 'ABCDEF'
  unset _df_tr_pf _df_tr_pall _df_tr_pl
  return 0
}

df_trust_reason_is_env() {
  case ${1:-} in
    timeout | no-clone | no-git | no-gpg | no-pinned | no-tag | no-commit | gnupg-init | no-lib | usage)
      return 0 ;;
  esac
  return 1
}

# _df_vt_git ARG...: git in the clone, bounded; stdout in _df_vt_out, status in _df_vt_st.
# A timeout sets _df_vt_why=timeout.
_df_vt_git() {
  _df_vt_out=$(df_git "$_df_vt_t" -C "$_df_vt_clone" "$@" 2>/dev/null)
  _df_vt_st=$?
  if [ "$_df_vt_st" -eq 124 ]; then
    _df_vt_why=timeout
    _df_vt_detail="git $1 timed out after ${_df_vt_t}s"
  fi
  return "$_df_vt_st"
}

# _df_vt_import FILE: import the armored keys of FILE into the private keyring (bounded).
# Only key material is imported; trust comes from the pinned list.
_df_vt_import() {
  df_timeout "$_df_vt_t" gpg --batch --no-tty --quiet --import "$1" </dev/null >/dev/null 2>&1
  if [ $? -eq 124 ]; then
    _df_vt_why=timeout
    _df_vt_detail="gpg --import of $1 timed out after ${_df_vt_t}s"
    return 1
  fi
  return 0
}

# _df_vt_check [KEYFILE...]: the body of df_verify_tag. On rejection it sets _df_vt_why (and
# _df_vt_detail) and returns 1; on success it sets _df_vt_fpr.
_df_vt_check() {
  _df_tr_secs
  _df_vt_t=$_df_tr_t
  # Rule 1: the ref name.
  if ! df_is_strict_vtag "$_df_vt_tag"; then
    _df_vt_why=not-strict-tag
    _df_vt_detail="'$_df_vt_tag' is not a strict vX.Y.Z tag name"
    return 1
  fi
  if [ -z "$_df_vt_clone" ] || [ ! -d "$_df_vt_clone" ]; then
    _df_vt_why=no-clone
    _df_vt_detail="clone '$_df_vt_clone' is not a directory"
    return 1
  fi
  if ! command -v git >/dev/null 2>&1; then
    _df_vt_why=no-git
    _df_vt_detail="git is not installed"
    return 1
  fi
  if ! command -v gpg >/dev/null 2>&1; then
    _df_vt_why=no-gpg
    _df_vt_detail="gpg is not installed"
    return 1
  fi
  if ! _df_vt_pins=$(df_pinned_fprs "$_df_vt_pin"); then
    _df_vt_why=no-pinned
    _df_vt_detail="pinned list '$_df_vt_pin' is unreadable or holds no fingerprint"
    return 1
  fi
  # Rule 2: an annotated tag whose tag header equals the ref name.
  _df_vt_git rev-parse -q --verify "refs/tags/$_df_vt_tag"
  [ -z "$_df_vt_why" ] || return 1
  if ! _df_tr_is_oid "$_df_vt_out"; then
    _df_vt_why=no-tag
    _df_vt_detail="refs/tags/$_df_vt_tag does not exist in the clone"
    return 1
  fi
  _df_vt_oid=$_df_vt_out
  _df_vt_git cat-file -t "$_df_vt_oid"
  [ -z "$_df_vt_why" ] || return 1
  if [ "$_df_vt_out" != tag ]; then
    _df_vt_why=lightweight
    _df_vt_detail="refs/tags/$_df_vt_tag points to a ${_df_vt_out:-missing object}, not an annotated tag"
    return 1
  fi
  _df_vt_git cat-file -s "$_df_vt_oid"
  [ -z "$_df_vt_why" ] || return 1
  case $_df_vt_out in
    '' | *[!0-9]* | ????????*)
      _df_vt_why=bad-tag-object
      _df_vt_detail="the tag object is unreadable or larger than 9999999 bytes"
      return 1 ;;
  esac
  _df_vt_git cat-file tag "$_df_vt_oid"
  [ -z "$_df_vt_why" ] || return 1
  if [ "$_df_vt_st" -ne 0 ]; then
    _df_vt_why=bad-tag-object
    _df_vt_detail="git cat-file tag failed"
    return 1
  fi
  _df_vt_obj=
  _df_vt_otype=
  _df_vt_tname=
  _df_vt_sig=
  _df_vt_hdr=1
  while IFS= read -r _df_vt_l; do
    if [ -n "$_df_vt_hdr" ]; then
      # Headers end at the first empty line; the first occurrence of each counts (as in git).
      case $_df_vt_l in
        '') _df_vt_hdr= ;;
        'object '*) [ -n "$_df_vt_obj" ] || _df_vt_obj=${_df_vt_l#object } ;;
        'type '*) [ -n "$_df_vt_otype" ] || _df_vt_otype=${_df_vt_l#type } ;;
        'tag '*) [ -n "$_df_vt_tname" ] || _df_vt_tname=${_df_vt_l#tag } ;;
      esac
      continue
    fi
    # git takes the LAST line that starts a signature as the start of the signature.
    case $_df_vt_l in
      '-----BEGIN PGP SIGNATURE-----' | '-----BEGIN PGP MESSAGE-----') _df_vt_sig=openpgp ;;
      '-----BEGIN SSH SIGNATURE-----'* | '-----BEGIN SIGNED MESSAGE-----'*) _df_vt_sig=other ;;
      '-----BEGIN PGP SIGNATURE-----'* | '-----BEGIN PGP MESSAGE-----'*) _df_vt_sig=other ;;
    esac
  done <<EOF
$_df_vt_out
EOF
  if [ "$_df_vt_tname" != "$_df_vt_tag" ]; then
    _df_vt_why=name-mismatch
    _df_vt_detail="the tag object is named '$_df_vt_tname', the ref is '$_df_vt_tag'"
    return 1
  fi
  if [ "$_df_vt_otype" != commit ] || ! _df_tr_is_oid "$_df_vt_obj"; then
    _df_vt_why=not-a-commit
    _df_vt_detail="the tag points to a ${_df_vt_otype:-malformed object}, not a commit"
    return 1
  fi
  # Rule 3: VERSION of the tagged commit equals the tag without its v.
  _df_vt_git cat-file -e "$_df_vt_obj^{commit}"
  [ -z "$_df_vt_why" ] || return 1
  if [ "$_df_vt_st" -ne 0 ]; then
    _df_vt_why=no-commit
    _df_vt_detail="the tagged commit $_df_vt_obj is not in the clone"
    return 1
  fi
  _df_vt_git cat-file -s "$_df_vt_obj:VERSION"
  [ -z "$_df_vt_why" ] || return 1
  case $_df_vt_out in
    '' | *[!0-9]*)
      _df_vt_why=no-version
      _df_vt_detail="the tagged commit has no VERSION file"
      return 1 ;;
  esac
  if [ "$_df_vt_out" -gt 64 ]; then
    _df_vt_why=version-mismatch
    _df_vt_detail="VERSION of the tagged commit is $_df_vt_out bytes long"
    return 1
  fi
  _df_vt_git cat-file blob "$_df_vt_obj:VERSION"
  [ -z "$_df_vt_why" ] || return 1
  # Command substitution removed the trailing newline(s); nothing else is tolerated.
  if [ "$_df_vt_out" != "${_df_vt_tag#v}" ]; then
    _df_vt_why=version-mismatch
    _df_vt_detail="VERSION of the tagged commit is '$_df_vt_out', the tag is $_df_vt_tag"
    return 1
  fi
  # Rule 4: an OpenPGP signature that gpg verifies with the private keyring.
  if [ "$_df_vt_sig" != openpgp ]; then
    _df_vt_why=unsigned
    if [ -n "$_df_vt_sig" ]; then
      _df_vt_detail="the tag carries no OpenPGP signature (another signature format)"
    else
      _df_vt_detail="the tag carries no signature"
    fi
    return 1
  fi
  if ! df_gnupg_init; then
    _df_vt_why=gnupg-init
    _df_vt_detail="cannot prepare the GnuPG home ${DF_HOME:-${HOME:-}}/.mu2edaq/gnupg"
    return 1
  fi
  _df_vt_nkeys=0
  for _df_vt_k do
    [ -n "$_df_vt_k" ] || continue
    if [ -f "$_df_vt_k" ] && [ -r "$_df_vt_k" ]; then
      _df_vt_import "$_df_vt_k" || return 1
      _df_vt_nkeys=$((_df_vt_nkeys + 1))
    else
      df_log warn "key file $_df_vt_k is not readable; skipped"
    fi
  done
  _df_vt_git cat-file -e "$_df_vt_obj:keys/release-signers.asc"
  [ -z "$_df_vt_why" ] || return 1
  if [ "$_df_vt_st" -eq 0 ]; then
    _df_vt_tmp=$(mktemp -d "${TMPDIR:-/tmp}/mu2edaq-verify.XXXXXX" 2>/dev/null) || _df_vt_tmp=
    if [ -n "$_df_vt_tmp" ]; then
      df_git "$_df_vt_t" -C "$_df_vt_clone" cat-file blob "$_df_vt_obj:keys/release-signers.asc" \
        >"$_df_vt_tmp/candidate.asc" 2>/dev/null
      case $? in
        0)
          _df_vt_import "$_df_vt_tmp/candidate.asc" || return 1
          _df_vt_nkeys=$((_df_vt_nkeys + 1))
          ;;
        124)
          _df_vt_why=timeout
          _df_vt_detail="reading the candidate's keys/release-signers.asc timed out"
          return 1 ;;
      esac
    fi
  fi
  if [ "$_df_vt_nkeys" -eq 0 ]; then
    df_log warn "no key file was imported; only keys already in $GNUPGHOME can verify"
  fi
  # git verify-tag --raw prints gpg's status lines on stderr. gpg is called by name (PATH), the
  # signature format is forced to OpenPGP and the trust level is left to the pinned list.
  _df_vt_status=$(df_git "$_df_vt_t" -C "$_df_vt_clone" -c gpg.format=openpgp -c gpg.program=gpg \
    -c gpg.openpgp.program=gpg -c gpg.minTrustLevel=undefined verify-tag --raw "$_df_vt_oid" \
    2>&1 >/dev/null)
  _df_vt_vrc=$?
  if [ "$_df_vt_vrc" -eq 124 ]; then
    _df_vt_why=timeout
    _df_vt_detail="git verify-tag timed out after ${_df_vt_t}s"
    return 1
  fi
  _df_vt_nvalid=0
  _df_vt_flags=' '
  _df_vt_unpinned=
  case $- in *f*) _df_vt_noglob=1 ;; *) _df_vt_noglob= ;; esac
  set -f
  if [ -n "${IFS+x}" ]; then _df_vt_ifs=$IFS; _df_vt_ifsset=1; else _df_vt_ifsset=; fi
  while IFS= read -r _df_vt_l; do
    case $_df_vt_l in '[GNUPG:] '*) ;; *) continue ;; esac
    IFS=' '
    # shellcheck disable=SC2086 # split the status line into its fields (globbing is off)
    set -- ${_df_vt_l#'[GNUPG:] '}
    if [ -n "$_df_vt_ifsset" ]; then IFS=$_df_vt_ifs; else unset IFS; fi
    case ${1:-} in
      REVKEYSIG | EXPKEYSIG | EXPSIG | BADSIG | ERRSIG | NO_PUBKEY)
        _df_vt_flags="$_df_vt_flags$1 " ;;
      VALIDSIG)
        _df_vt_nvalid=$((_df_vt_nvalid + 1))
        # The primary-key fingerprint is the last field (rule 5).
        eval "_df_vt_last=\${$#}"
        case $_df_vt_last in '' | *[!0-9A-F]*) _df_vt_last=invalid ;; esac
        case ${#_df_vt_last} in 40 | 64) ;; *) _df_vt_last=invalid ;; esac
        case "$_df_tr_nl$_df_vt_pins$_df_tr_nl" in
          *"$_df_tr_nl$_df_vt_last$_df_tr_nl"*) [ -n "$_df_vt_fpr" ] || _df_vt_fpr=$_df_vt_last ;;
          *) _df_vt_unpinned="${_df_vt_unpinned:+$_df_vt_unpinned }$_df_vt_last" ;;
        esac
        ;;
    esac
  done <<EOF
$_df_vt_status
EOF
  if [ -n "$_df_vt_ifsset" ]; then IFS=$_df_vt_ifs; else unset IFS; fi
  [ -n "$_df_vt_noglob" ] || set +f
  case $_df_vt_flags in
    *' REVKEYSIG '*) _df_vt_why=revoked-key _df_vt_detail="the signing key is revoked" ;;
    *' EXPKEYSIG '*) _df_vt_why=expired-key _df_vt_detail="the signing key has expired" ;;
    *' EXPSIG '*) _df_vt_why=expired-sig _df_vt_detail="the signature has expired" ;;
    *' BADSIG '*) _df_vt_why=bad-sig _df_vt_detail="the signature does not match the tag" ;;
    *' NO_PUBKEY '*) _df_vt_why=no-pubkey _df_vt_detail="the signing key is in no key file" ;;
    *' ERRSIG '*) _df_vt_why=err-sig _df_vt_detail="gpg could not check the signature" ;;
  esac
  if [ -z "$_df_vt_why" ] && [ "$_df_vt_vrc" -ne 0 ]; then
    _df_vt_why=verify-failed
    _df_vt_detail="git verify-tag exited $_df_vt_vrc"
  fi
  if [ -z "$_df_vt_why" ] && [ "$_df_vt_nvalid" -eq 0 ]; then
    _df_vt_why=no-validsig
    _df_vt_detail="gpg reported no VALIDSIG"
  fi
  if [ -z "$_df_vt_why" ] && [ -n "$_df_vt_unpinned" ]; then
    _df_vt_why=unpinned
    _df_vt_detail="signed by $_df_vt_unpinned, which is not in the pinned list $_df_vt_pin"
  fi
  [ -z "$_df_vt_why" ] && [ -n "$_df_vt_fpr" ]
}

df_verify_tag() {
  _df_vt_clone=${1:-}
  _df_vt_tag=${2:-}
  _df_vt_pin=${3:-}
  if [ $# -ge 3 ]; then shift 3; else shift $#; fi
  _df_vt_why=
  _df_vt_detail=
  _df_vt_fpr=
  _df_vt_tagobj=
  _df_vt_commit=
  _df_vt_tmp=
  _df_vt_check "$@" || :
  [ -z "$_df_vt_tmp" ] || rm -rf "$_df_vt_tmp"
  if [ -z "$_df_vt_why" ] && [ -n "$_df_vt_fpr" ]; then
    _df_vt_tagobj=${_df_vt_oid:-}
    _df_vt_commit=${_df_vt_obj:-}
    if ! _df_tr_is_oid "$_df_vt_tagobj" || ! _df_tr_is_oid "$_df_vt_commit"; then
      _df_vt_why=verify-failed
      _df_vt_detail="the verified tag object or commit is unknown"
    fi
  fi
  unset _df_vt_t _df_vt_out _df_vt_st _df_vt_pins _df_vt_oid _df_vt_obj _df_vt_otype \
    _df_vt_tname _df_vt_sig _df_vt_hdr _df_vt_l _df_vt_k _df_vt_nkeys _df_vt_tmp _df_vt_status \
    _df_vt_vrc _df_vt_nvalid _df_vt_flags _df_vt_unpinned _df_vt_noglob _df_vt_ifs _df_vt_ifsset \
    _df_vt_last _df_vt_clone _df_vt_pin _df_vt_tag
  # Left for the caller: _df_vt_why and _df_vt_detail (empty on success), _df_vt_fpr,
  # _df_vt_tagobj and _df_vt_commit.
  if [ -z "$_df_vt_why" ] && [ -n "$_df_vt_fpr" ]; then
    printf 'ok %s %s %s\n' "$_df_vt_fpr" "$_df_vt_tagobj" "$_df_vt_commit"
    return 0
  fi
  _df_vt_fpr=
  _df_vt_tagobj=
  _df_vt_commit=
  [ -n "$_df_vt_why" ] || _df_vt_why=verify-failed
  printf 'reject %s\n' "$_df_vt_why"
  # OD-4: exit 6 is a security finding; an environment reason (timeout, a missing tool, clone,
  # pinned list, tag or commit) is a precondition failure.
  if df_trust_reason_is_env "$_df_vt_why"; then
    return 4
  fi
  return 6
}

df_installed_value() {
  _df_tr_if=${1:-}/INSTALLED.sh
  case ${2:-} in '' | *[!A-Z0-9_]*) return 1 ;; esac
  [ -f "$_df_tr_if" ] && [ -r "$_df_tr_if" ] || return 1
  while IFS= read -r _df_tr_il || [ -n "$_df_tr_il" ]; do
    case $_df_tr_il in
      "MU2EDAQ_DF_$2="*)
        _df_tr_iv=${_df_tr_il#*=}
        case $_df_tr_iv in
          \'*\') _df_tr_iv=${_df_tr_iv#\'}; _df_tr_iv=${_df_tr_iv%\'} ;;
        esac
        printf '%s\n' "$_df_tr_iv"
        unset _df_tr_if _df_tr_il _df_tr_iv
        return 0 ;;
    esac
  done <"$_df_tr_if" 2>/dev/null
  unset _df_tr_if _df_tr_il _df_tr_iv
  return 1
}

df_latest_read() {
  _df_latest_status=
  _df_latest_tag=
  _df_latest_obj=
  _df_latest_commit=
  _df_latest_epoch=
  _df_latest_host=
  [ -n "${1:-}" ] && [ -f "$1" ] && [ -r "$1" ] || return 1
  _df_tr_lx=
  IFS=' ' read -r _df_latest_status _df_latest_tag _df_latest_obj _df_latest_commit \
    _df_latest_epoch _df_latest_host _df_tr_lx <"$1" 2>/dev/null || :
  _df_tr_ok=1
  case $_df_latest_status in
    none | ok-verified | ok-unverified | rejected:?* | error:?*) ;;
    *) _df_tr_ok= ;;
  esac
  case $_df_latest_tag in
    -) ;;
    *) df_is_strict_vtag "$_df_latest_tag" || _df_tr_ok= ;;
  esac
  for _df_tr_lo in "$_df_latest_obj" "$_df_latest_commit"; do
    [ "$_df_tr_lo" = - ] || _df_tr_is_oid "$_df_tr_lo" || _df_tr_ok=
  done
  if _df_tr_epoch "$_df_latest_epoch"; then
    _df_latest_epoch=$_df_tr_num
  else
    _df_tr_ok=
  fi
  [ -n "$_df_latest_host" ] || _df_tr_ok=
  [ -z "$_df_tr_lx" ] || _df_tr_ok=
  if [ -z "$_df_tr_ok" ]; then
    _df_latest_status=
    _df_latest_tag=
    _df_latest_obj=
    _df_latest_commit=
    _df_latest_epoch=
    _df_latest_host=
    unset _df_tr_lx _df_tr_ok _df_tr_lo
    return 1
  fi
  unset _df_tr_lx _df_tr_ok _df_tr_lo
  return 0
}

df_check_due() {
  _df_tr_iv=${2:-}
  _df_tr_rv=${3:-}
  case $_df_tr_iv in '' | *[!0-9]* | ???????*) _df_tr_iv=24 ;; esac
  case $_df_tr_rv in '' | *[!0-9]* | ???????*) _df_tr_rv=4 ;; esac
  if _df_tr_epoch "${4:-}"; then
    _df_tr_now=$_df_tr_num
  else
    _df_tr_now=$(df_now) || return 0
  fi
  df_latest_read "${1:-}" || return 0
  case $_df_latest_status in
    error:*) _df_tr_lim=$((_df_tr_rv * 3600)) ;;
    *) _df_tr_lim=$((_df_tr_iv * 3600)) ;;
  esac
  [ "$_df_latest_epoch" -le $((_df_tr_now + 300)) ] || return 0
  [ $((_df_tr_now - _df_latest_epoch)) -ge "$_df_tr_lim" ]
}

df_snoozed() {
  [ -n "${1:-}" ] && [ -f "$1" ] && [ -r "$1" ] || return 1
  _df_tr_st=
  _df_tr_su=
  IFS=' ' read -r _df_tr_st _df_tr_su _df_tr_sw <"$1" 2>/dev/null || :
  df_is_strict_vtag "$_df_tr_st" && df_is_strict_vtag "${2:-}" || return 1
  _df_tr_epoch "$_df_tr_su" || return 1
  _df_tr_su=$_df_tr_num
  if _df_tr_epoch "${3:-}"; then
    _df_tr_now=$_df_tr_num
  else
    _df_tr_now=$(df_now) || return 1
  fi
  [ "$_df_tr_now" -lt "$_df_tr_su" ] || return 1
  _df_tr_c=$(df_vercmp "$2" "$_df_tr_st") || return 1
  [ "$_df_tr_c" != 1 ]
}
