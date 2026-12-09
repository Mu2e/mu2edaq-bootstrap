# shellcheck shell=sh
# shellcheck disable=SC2034,SC2154,SC2088  # shared df_*/opt_* globals (A4 libs + CLI); messages show a literal ~
# mu2edaq-bootstrap runtime/lib/status.sh: status, verify, diff and doctor of mu2edaq-dotfiles
# (stream A4).
#
# Sourced by runtime/bin/mu2edaq-dotfiles after lib/common.sh and lib/install.sh; never by a
# login shell. Contract: docs/INTERFACES.md sections 8, 9.1 (integrity), 9.3 (state files) and
# 9.4 (status --json, schema mu2edaq-dotfiles/status/1). The field list is stream D's
# share/schema/status-v1.json (draft-07) read with D's interpretations
# (docs/rollout/handoff/D.md section 2); how A4 fills each field: docs/rollout/handoff/A4.md.
#
# status is READ-ONLY on the home: it never creates, writes or locks anything there. It runs
# against a never-installed home from a staged tree (14.3 "status" payload, --source DIR).
# Commands it runs, all bounded by df_timeout: stat; findmnt; git with GIT_OPTIONAL_LOCKS=0 (no
# index refresh); ssh -G on ~/.ssh/config (localhost, then each dest of this ssh class in
# generated/ssh-expectations.tsv); klist (-k on keytabs, -s on private caches, the default
# cache); "<tool> --version" (throwaway GNUPGHOME, XDG and gh directories,
# PYTHONDONTWRITEBYTECODE=1); bash -n, sh -n and tcsh -f -n on the login files; the packages'
# read-only status_cmd; and, unless --no-network, one "git ls-remote" and one Vault health
# request.
#
# Issue codes and severities are those of DESIGN C.2. Every issue is
# {"code","severity","detail","hint"}, one per code (the details of a repeated code are joined),
# and never contains a principal or a secret value: .k5login and keytab entries are counted
# (keytabs list known group service principals only), Kerberos caches are only classified, and
# secret-looking exports are counted per file.

# ---------------------------------------------------------------------------------------------
# Integrity (INTERFACES 9.1): shared by install (no-op check), verify, repair and status.
# ---------------------------------------------------------------------------------------------
df_scanned_dirs='sh.d csh.d functions.d host.d account.d init lib libexec bin'

# df_integrity_scan HOME RELEASE_DIR: set df_int_state (ok | not-installed | manifest-missing |
# manifest-corrupt) and df_int_findings, lines "<missing|modified|unexpected> <path>" sorted by
# path. Status 0 only when the MANIFEST could be checked (findings may still exist).
# One integrity rule set (contract 1.4, OD-3): this runs libexec/mu2edaq-integrity of the
# running tree, the scanner of the login TAIL, bounded to 120 s. It checks INSTALLED.json
# manifest_sha256, never opens a file that is not regular (a FIFO is "missing"), reports
# symlinks in the scanned release directories as unexpected and rejects absolute, "." and
# ".." MANIFEST paths. A run that could not hash (no sha256 tool, timeout, crash) returns 1 with
# df_int_state "ok", which status reports as "error".
df_integrity_scan() {
  df_int_state=ok
  df_int_findings=
  _df_is_h=$1
  _df_is_r=$2
  if [ -z "$_df_is_r" ] || [ ! -d "$_df_is_r" ]; then
    df_int_state=not-installed
    return 1
  fi
  _df_is_bin=$df_rt/libexec/mu2edaq-integrity
  [ -f "$_df_is_bin" ] || return 1
  _df_is_rc=0
  _df_is_out=$(df_timeout 120 env DF_RT="$df_rt" /bin/sh "$_df_is_bin" --json --home "$_df_is_h" \
    --release "$_df_is_r" </dev/null 2>/dev/null 3>&-) || _df_is_rc=$?
  # The top-level status is the one followed by "clean" (the files carry a status each).
  _df_is_st=$(printf '%s\n' "$_df_is_out" | sed -n 's/.*"status":"\([a-z-]*\)","clean".*/\1/p' | head -n 1)
  case $_df_is_rc:$_df_is_st in
    0:clean) return 0 ;;
    1:drift) ;;
    4:manifest-missing | 4:manifest-corrupt) df_int_state=$_df_is_st; return 1 ;;
    4:no-release | 4:no-home) df_int_state=not-installed; return 1 ;;
    *) return 1 ;;
  esac
  # The findings: {"status":"...","path":"..."} objects (paths are in the INTERFACES 0 charset,
  # so they need no unescaping).
  df_int_findings=$(printf '%s\n' "$_df_is_out" | sed -e 's/.*"files":\[//' -e 's/\]}[[:space:]]*$//' |
    tr '}' '\n' | sed -n 's/.*"status":"\([a-z]*\)","path":"\([^"]*\)".*/\1 \2/p')
  return 0
}

# ---------------------------------------------------------------------------------------------
# Issues
# ---------------------------------------------------------------------------------------------
df_issue_hint() {
  case $1 in
    E_HOME_MISSING) echo "create the home directory, or fix the passwd entry" ;;
    E_HOME_NOT_OWNED) echo "chown the home to the account (as root), e.g. Ansible fix_home_ownership" ;;
    E_HOME_NOT_WRITABLE) echo "make the home writable by the account" ;;
    E_SHELL_INVALID) echo "give the account a real login shell (bash)" ;;
    E_GIT_MISSING) echo "install git (needed for install and update)" ;;
    E_CLONE_BROKEN) echo "mu2edaq-dotfiles repair (re-creates ~/.mu2edaq/bootstrap)" ;;
    E_MANIFEST_CORRUPT) echo "mu2edaq-dotfiles repair" ;;
    E_RC_SYNTAX) echo "fix the file (bash -n, sh -n or tcsh -n shows the line); local changes belong in ~/.mu2edaq/local/" ;;
    E_LOCK_STALE) echo "an interrupted install or update check left it; the next mu2edaq-dotfiles install or repair breaks it" ;;
    E_TOOL_BROKEN) echo "reinstall the tool or package (mu2edaq-dotfiles install --packages-only)" ;;
    E_INSTALL_FAILED) echo "an install was interrupted: mu2edaq-dotfiles repair fixes current; installing again removes releases/*.tmp" ;;
    E_TRUST) echo "check the release signer against config/release-signers.fpr; reinstall with --trust-fingerprint" ;;
    W_NOT_INSTALLED) echo "mu2edaq-dotfiles install --version vX.Y.Z (or mu2edaq-dotfiles-deploy)" ;;
    W_UPDATE_AVAILABLE) echo "mu2edaq-dotfiles update" ;;
    W_DRIFT) echo "mu2edaq-dotfiles diff, then repair; local changes belong in ~/.mu2edaq/local/" ;;
    W_LEGACY_BLOCK) echo "install adopts the block into ~/.mu2edaq/local/env.sh" ;;
    W_LEGACY_FILES) echo "review the listed files; install backs them up (a leftover can be removed afterwards)" ;;
    W_KEYTAB_MISSING) echo "restore the group keytab into ~/.krb5 (or from Vault)" ;;
    W_KEYTAB_PERMS) echo "chmod 600 the keytab and make the account its owner" ;;
    W_KEYTAB_PRINCIPAL_UNKNOWN) echo "check the keytab against config/kerberos-principals.yaml" ;;
    W_K5LOGIN_MISSING) echo "restore ~/.k5login (people log in with it)" ;;
    W_K5LOGIN_PERMS) echo "chmod 644 ~/.k5login and make the account its owner" ;;
    W_K5LOGIN_MALFORMED) echo "fix the malformed or duplicate ~/.k5login lines (one Kerberos principal per line)" ;;
    W_SSH_PERMS) echo "chmod 700 ~/.ssh; chmod 600 ~/.ssh/config and the private keys" ;;
    W_SSH_CONFIG_PARSE) echo "ssh -G reports errors: mu2edaq-dotfiles repair, check ~/.ssh/config.local" ;;
    W_SSH_EXPECTATION) echo "ssh -G differs from config/ssh-expectations.yaml: check ~/.ssh/config.local" ;;
    W_SSH_SELECTOR) echo "mu2edaq-dotfiles install --packages-only (mu2edaq-cluster-tools)" ;;
    W_TOOL_MISSING) echo "install the tool, or mu2edaq-dotfiles install --packages-only" ;;
    W_SECRET_IN_DOTFILE) echo "move the export into ~/.mu2edaq/secrets.env (0600; install does this)" ;;
    W_SHARED_VAULT_TOKEN) echo "remove ~/.vault-token: tokens belong in the shell environment" ;;
    W_VAULT_UNREACHABLE) echo "check the Vault address and the network" ;;
    W_UPDATE_CHECK_FAILING) echo "check the network to GitHub; mu2edaq-dotfiles doctor" ;;
    W_BACKUPS_LARGE) echo "prune old directories in ~/.mu2edaq/backups/" ;;
    W_HOME_ID_CONFLICT) echo "state/home-id was copied from another home: remove it and reinstall" ;;
    W_CCACHE_SHARED) echo "kdestroy the shared cache; mu2edaq-session keeps people's tickets in private caches" ;;
    W_STALE_CACHES) echo "mu2edaq-dotfiles doctor --clean-caches" ;;
    W_DISABLED) echo "mu2edaq-dotfiles enable (or enable --host)" ;;
    W_TCSHRC_SHADOW) echo "move ~/.tcshrc into ~/.mu2edaq/local/ (tcsh reads it instead of ~/.cshrc)" ;;
    I_K5LOGIN_OPERATOR_ABSENT) echo "the operator's principal is not in ~/.k5login" ;;
    *) echo "" ;;
  esac
}

# df_issue CODE SEVERITY DETAIL: record one issue (tabs and line breaks in DETAIL become spaces).
df_issue() {
  _df_iu_d=$(printf '%s' "$3" | tr '\t\r\n' '   ')
  df_issue_raw=$df_issue_raw$2$df_tab$1$df_tab$_df_iu_d$df_nl
}

# df_issues_finish: one issue per code, in the order of first occurrence, with the distinct
# details joined by "; " (at most 1000 characters). Sets df_issue_lines (lines
# "severity<TAB>code<TAB>detail"), df_issues (the JSON objects joined by commas), df_n_err and
# df_n_warn.
df_issues_finish() {
  df_issue_lines=$(printf '%s' "$df_issue_raw" | LC_ALL=C awk -F '\t' '
    {
      if (!($2 in det)) { n++; ord[n] = $2; sev[$2] = $1; det[$2] = $3 }
      else if ($3 != "" && index("; " det[$2] "; ", "; " $3 "; ") == 0) det[$2] = (det[$2] == "" ? $3 : det[$2] "; " $3)
    }
    END {
      for (i = 1; i <= n; i++) {
        c = ord[i]; t = det[c]
        if (length(t) > 1000) t = substr(t, 1, 997) "..."
        print sev[c] "\t" c "\t" t
      }
    }')
  [ -z "$df_issue_lines" ] || df_issue_lines=$df_issue_lines$df_nl
  df_issues=
  df_n_err=0
  df_n_warn=0
  _df_if_rest=$df_issue_lines
  while [ -n "$_df_if_rest" ]; do
    _df_if_l=${_df_if_rest%%"$df_nl"*}
    _df_if_rest=${_df_if_rest#*"$df_nl"}
    _df_if_s=${_df_if_l%%"$df_tab"*}
    _df_if_x=${_df_if_l#*"$df_tab"}
    _df_if_c=${_df_if_x%%"$df_tab"*}
    _df_if_d=${_df_if_x#*"$df_tab"}
    case $_df_if_s in
      error) df_n_err=$((df_n_err + 1)) ;;
      warn) df_n_warn=$((df_n_warn + 1)) ;;
    esac
    df_issues=$df_issues${df_issues:+,}$(printf '{"code":%s,"severity":%s,"detail":%s,"hint":%s}' \
      "$(df_json_str "$_df_if_c")" "$(df_json_str "$_df_if_s")" "$(df_json_str "$_df_if_d")" \
      "$(df_json_str "$(df_issue_hint "$_df_if_c")")")
  done
}

# df_words LIST [N]: the first N (default 4) lines of LIST on one line, "and K more" after them.
df_words() {
  printf '%s' "$1" | awk -v n="${2:-4}" 'NF { c++; if (c <= n) printf "%s%s", (c > 1 ? ", " : ""), $0 }
    END { if (c > n) printf " and %d more", c - n }'
}

# ---------------------------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------------------------
# df_stat_um PATH: "uid mode" (mode 3-4 octal digits) through GNU or BSD stat.
df_stat_um() {
  stat -c '%u %a' "$1" 2>/dev/null || stat -f '%u %Lp' "$1" 2>/dev/null
}

# df_stat_owner PATH UID: the owner name of PATH, or UID when that uid has no name.
df_stat_owner() {
  _df_so=$(stat -c '%U' "$1" 2>/dev/null) || _df_so=$(stat -f '%Su' "$1" 2>/dev/null) || _df_so=
  case $_df_so in '' | UNKNOWN | *[!A-Za-z0-9._@-]*) _df_so=$2 ;; esac
  printf '%s\n' "$_df_so"
}

# df_mode4 MODE: MODE as 4 octal digits (stat prints 750 for 0750, and 0 for 0000).
df_mode4() {
  case ${#1} in
    1) printf '000%s\n' "$1" ;;
    2) printf '00%s\n' "$1" ;;
    3) printf '0%s\n' "$1" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

# df_mode_bits MODE MASK: status 0 if the octal MODE has any bit of the octal MASK.
df_mode_bits() {
  case ${1:-} in '' | *[!0-7]*) return 1 ;; esac
  [ $((0$1 & 0$2)) -ne 0 ]
}

# df_jtri V: true for 1, false for 0, null for anything else (unknown).
df_jtri() {
  case ${1:-} in
    1) printf 'true\n' ;;
    0) printf 'false\n' ;;
    *) printf 'null\n' ;;
  esac
}

# df_no_userinfo URL: URL without "user:password@" (an origin can carry a token).
df_no_userinfo() {
  printf '%s\n' "$1" | sed 's|://[^/@]*@|://|'
}

# df_tool_path NAME: the NAME a login shell runs: ~/.local/bin first (PATH_PREPEND, where the
# packages step puts its tools), then PATH.
df_tool_path() {
  if [ -f "$df_h/.local/bin/$1" ] && [ -x "$df_h/.local/bin/$1" ]; then
    printf '%s\n' "$df_h/.local/bin/$1"
    return 0
  fi
  df_find_on_path "$1" "$df_h/.local/bin"
}

# df_is_group_account NAME: NAME is in generated/accounts.tsv.
df_is_group_account() {
  [ -r "$df_s_gen/accounts.tsv" ] &&
    awk -F '\t' -v a="$1" '$1 == a { f = 1; exit } END { exit !f }' "$df_s_gen/accounts.tsv"
}

# df_is_person_principal P: P is name@REALM with no instance and name is not a group account
# (INTERFACES 10; any realm).
# df_cc_referenced PATH: status 0 when a live process of this account (or, as root, any process)
# has PATH in its environment (KRB5CCNAME, MU2EDAQ_IDENTITY_CC, MU2EDAQ_KRB_PREV ...). Linux
# /proc only; elsewhere every cache counts as referenced, so nothing is ever called orphaned.
df_cc_referenced() {
  [ -r /proc/self/environ ] || return 0
  _df_cr_hit=$(df_timeout 10 grep -l -a -F -e "$1" /proc/[0-9]*/environ </dev/null 2>/dev/null 3>&- | head -n 1) || :
  [ -n "$_df_cr_hit" ]
}

df_is_person_principal() {
  case ${1:-} in *@*) ;; *) return 1 ;; esac
  case ${1%@*} in '' | */*) return 1 ;; esac
  ! df_is_group_account "${1%@*}"
}

# ---------------------------------------------------------------------------------------------
# Collectors (each sets one JSON fragment df_s_<section>; shapes: share/schema/status-v1.json)
# ---------------------------------------------------------------------------------------------
df_collect_home() {
  _df_ch_um=$(df_stat_um "$df_h") || _df_ch_um=
  _df_ch_uid=
  _df_ch_mode=
  if [ -n "$_df_ch_um" ]; then
    _df_ch_uid=${_df_ch_um%% *}
    _df_ch_mode=$(df_mode4 "${_df_ch_um#* }")
  fi
  _df_ch_owner=
  [ -z "$_df_ch_uid" ] || _df_ch_owner=$(df_stat_owner "$df_h" "$_df_ch_uid")
  _df_ch_own=
  if [ -n "$_df_ch_uid" ] && [ -n "$df_uid" ]; then
    _df_ch_own=0
    [ "$_df_ch_uid" = "$df_uid" ] && _df_ch_own=1
  fi
  _df_ch_w=0
  [ -w "$df_h" ] && _df_ch_w=1
  df_s_inode=$(df_home_inode) || df_s_inode=
  case $df_s_inode in *[!0-9]*) df_s_inode= ;; esac
  # The file system of the home (Linux findmnt; absent on macOS: nulls).
  _df_ch_fs=
  if command -v findmnt >/dev/null 2>&1; then
    _df_ch_fs=$(df_timeout 10 findmnt -no SOURCE,FSTYPE,TARGET -T "$df_h" </dev/null 2>/dev/null 3>&- | head -n 1)
  fi
  set -f
  # shellcheck disable=SC2086  # the three whitespace-separated findmnt columns
  set -- $_df_ch_fs
  set +f
  # enterable: false when the account cannot search the home (df_setup_home could not enter it).
  _df_ch_e=1
  [ "${df_home_noenter:-0}" = 1 ] && _df_ch_e=0 && _df_ch_w=0
  df_s_home_stat=$(printf '{"exists":true,"owner":%s,"owner_uid":%s,"owner_ok":%s,"mode":%s,"writable":%s,"inode":%s,"fs_source":%s,"fs_type":%s,"fs_target":%s,"enterable":%s}' \
    "$(df_jsn "$_df_ch_owner")" "$(df_jnum "$_df_ch_uid")" "$(df_jtri "$_df_ch_own")" "$(df_jsn "$_df_ch_mode")" \
    "$(df_jbool "$_df_ch_w")" "$(df_jnum "$df_s_inode")" "$(df_jsn "${1:-}")" "$(df_jsn "${2:-}")" \
    "$(df_jsn "${3:-}")" "$(df_jbool "$_df_ch_e")")
  [ "$_df_ch_own" != 0 ] ||
    df_issue E_HOME_NOT_OWNED error "the home belongs to ${_df_ch_owner:-uid $_df_ch_uid}, not to the account (uid $df_uid)"
  if [ "$_df_ch_e" = 0 ]; then
    df_issue E_HOME_NOT_WRITABLE error "the account cannot enter the home (mode ${_df_ch_mode:-?}, owner ${_df_ch_owner:-?}): nothing in it can be read or written"
  elif [ "$_df_ch_w" != 1 ]; then
    df_issue E_HOME_NOT_WRITABLE error "the home is not writable by the account"
  fi
  df_collect_home_id
}

# home_id: the parsed state/home-id; null when there is none.
df_collect_home_id() {
  df_s_home_id=null
  _df_hi_f=$df_state/home-id
  [ -e "$_df_hi_f" ] || [ -L "$_df_hi_f" ] || return 0
  _df_hi_u=$(df_marker_get "$_df_hi_f" uuid) || _df_hi_u=
  _df_hi_ho=$(df_marker_get "$_df_hi_f" host) || _df_hi_ho=
  _df_hi_p=$(df_marker_get "$_df_hi_f" path) || _df_hi_p=
  _df_hi_i=$(df_marker_get "$_df_hi_f" inode) || _df_hi_i=
  _df_hi_c=$(df_marker_get "$_df_hi_f" created) || _df_hi_c=
  printf '%s\n' "$_df_hi_u" | grep -Eq '^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$' || _df_hi_u=
  case $_df_hi_i in *[!0-9]*) _df_hi_i= ;; esac
  case $_df_hi_c in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z) ;;
    *) df_is_utc "$_df_hi_c" || _df_hi_c= ;;
  esac
  _df_hi_valid=
  if [ -r "$_df_hi_f" ] && [ -n "$df_s_inode" ]; then
    _df_hi_valid=0
    [ "$_df_hi_p" = "$df_h" ] && [ "$_df_hi_i" = "$df_s_inode" ] && _df_hi_valid=1
  fi
  df_s_home_id=$(printf '{"present":true,"valid":%s,"uuid":%s,"host":%s,"path":%s,"inode":%s,"created":%s}' \
    "$(df_jtri "$_df_hi_valid")" "$(df_jsn "$_df_hi_u")" "$(df_jsn "$_df_hi_ho")" "$(df_jsn "$_df_hi_p")" \
    "$(df_jnum "$_df_hi_i")" "$(df_jsn "$_df_hi_c")")
  [ "$_df_hi_valid" != 0 ] ||
    df_issue W_HOME_ID_CONFLICT warn "state/home-id was written for ${_df_hi_p:-another path} (inode ${_df_hi_i:-?}), not this home"
}

# installed, the INSTALLED.* values, the host class and safe_mode.
df_collect_installed() {
  df_current_state
  df_s_installed=0
  for _df_ci_k in $df_installed_keys; do eval "df_iv_$_df_ci_k="; done
  if [ "$df_cur_ok" = 1 ]; then
    df_s_installed=1
    df_installed_read "$df_cur_dir/INSTALLED.sh" || :
  fi
  df_s_cur=missing
  if [ -L "$df_cur" ] || [ -e "$df_cur" ]; then
    df_s_cur=ok
    [ "$df_cur_dangling" = 1 ] && df_s_cur=dangling
  fi
  # Generated tables: the installed release's, else the staged tree's, else this runtime's.
  df_s_gen=$df_rt/generated
  [ -n "${opt_source:-}" ] && [ -d "$opt_source/runtime/generated" ] && df_s_gen=$opt_source/runtime/generated
  [ "$df_cur_ok" = 1 ] && [ -d "$df_cur_dir/generated" ] && df_s_gen=$df_cur_dir/generated
  # Host class: INSTALLED's, else this host's row of generated/hostclass.tsv; and its ssh class.
  df_s_class=${df_iv_HOST_CLASS:-}
  df_s_sshclass=
  if df_host_class "$df_s_gen/hostclass.tsv" "$df_short" "$df_s_class"; then
    df_s_class=${df_s_class:-$df_hc_class}
    df_s_sshclass=$df_hc_ssh
  fi
  # Safe mode as the stubs would decide it now: the first kill switch of INTERFACES 3 wins.
  df_s_safe_reason=
  case ${MU2EDAQ_DOTFILES_DISABLE:-} in '' | 0) ;; *) df_s_safe_reason='env' ;; esac
  if [ -z "$df_s_safe_reason" ] && [ -e "$df_mu/disable" ]; then df_s_safe_reason='file'; fi
  if [ -z "$df_s_safe_reason" ] && [ -e "$df_mu/disable.$df_short" ]; then df_s_safe_reason='host-file'; fi
  if [ -z "$df_s_safe_reason" ] && [ ! -r "$df_cur/init/bash.sh" ] && [ ! -r "$df_cur/init/sh.sh" ]; then
    df_s_safe_reason=no-runtime
  fi
  # A release installed before contract 1.4 names its directory as the installing host's
  # absolute path; on a host that reaches the home through another path that directory is
  # missing and every login is in safe mode (no-runtime).
  if [ -z "$df_s_safe_reason" ] && [ -r "$df_cur/init/bash.sh" ]; then
    _df_ci_rt=$(sed -n "s/^_mu2edaq_rt='\\(\\/[^']*\\)'\$/\\1/p" "$df_cur/init/bash.sh" 2>/dev/null | head -n 1)
    if [ -n "$_df_ci_rt" ] && [ ! -r "$_df_ci_rt/lib/core.sh" ]; then
      df_s_safe_reason=no-runtime
      df_issue E_INSTALL_FAILED error "init/bash.sh names $_df_ci_rt, which this host cannot see (the home is mounted at another path): reinstall with a release of contract 1.4 or later"
    fi
  fi
  _df_ci_files=
  for _df_ci_f in "$df_mu"/disable "$df_mu"/disable.*; do
    [ -e "$_df_ci_f" ] && _df_ci_files=$_df_ci_files${_df_ci_f#"$df_h"/}$df_nl
  done
  df_s_safe=$(printf '{"active":%s,"reason":%s,"current":%s,"files":%s}' \
    "$(df_jbool "$([ -n "$df_s_safe_reason" ] && echo 1)")" "$(df_jsn "$df_s_safe_reason")" \
    "$(df_json_str "$df_s_cur")" "$(df_jarr "$_df_ci_files")")
  [ -z "$_df_ci_files" ] || df_issue W_DISABLED warn "kill switch present: $(df_words "$_df_ci_files")"
  if [ "$df_s_cur" = dangling ]; then
    df_issue E_INSTALL_FAILED error "~/.mu2edaq/current points to a missing release"
  elif [ "$df_s_installed" = 0 ]; then
    df_issue W_NOT_INSTALLED warn "mu2edaq-dotfiles is not installed in this home"
  fi
}

# integrity: the MANIFEST check of the release current resolves to (also an incomplete one).
df_collect_integrity() {
  df_int_state=not-installed
  df_int_findings=
  _df_cg_st=not-installed
  _df_cg_ms=
  if [ -n "$df_cur_dir" ]; then
    if df_integrity_scan "$df_h" "$df_cur_dir"; then
      _df_cg_st=clean
      [ -z "$df_int_findings" ] || _df_cg_st=drift
    else
      # A scan that stops in state "ok" could not hash (no sha256sum or shasum).
      _df_cg_st=$df_int_state
      [ "$df_int_state" != ok ] || _df_cg_st=error
    fi
    if [ -f "$df_cur_dir/MANIFEST" ] && [ -r "$df_cur_dir/INSTALLED.json" ]; then
      _df_cg_want=$(sed -n 's/.*"manifest_sha256"[[:space:]]*:[[:space:]]*"\([0-9a-f]\{64\}\)".*/\1/p' \
        "$df_cur_dir/INSTALLED.json" | head -n 1)
      _df_cg_have=$(df_sha256 "$df_cur_dir/MANIFEST" 2>/dev/null) || _df_cg_have=
      if [ -n "$_df_cg_want" ] && [ -n "$_df_cg_have" ]; then
        _df_cg_ms=0
        [ "$_df_cg_want" = "$_df_cg_have" ] && _df_cg_ms=1
      fi
    fi
  fi
  _df_cg_mod=$(printf '%s' "$df_int_findings" | awk '$1 == "modified" { print $2 }')
  _df_cg_mis=$(printf '%s' "$df_int_findings" | awk '$1 == "missing" { print $2 }')
  _df_cg_une=$(printf '%s' "$df_int_findings" | awk '$1 == "unexpected" { print $2 }')
  df_s_int_status=$_df_cg_st
  df_s_integrity=$(printf '{"status":%s,"modified":%s,"missing":%s,"unexpected":%s,"manifest_sha256_ok":%s}' \
    "$(df_json_str "$_df_cg_st")" "$(df_jarr "$_df_cg_mod")" "$(df_jarr "$_df_cg_mis")" \
    "$(df_jarr "$_df_cg_une")" "$(df_jtri "$_df_cg_ms")")
  case $_df_cg_st in
    manifest-missing | manifest-corrupt) df_issue E_MANIFEST_CORRUPT error "MANIFEST of the installed release: $_df_cg_st" ;;
    error) df_issue E_TOOL_BROKEN error "the integrity check failed (it needs sha256sum or shasum)" ;;
  esac
  # ~/.tcshrc is reported once, as W_TCSHRC_SHADOW (shells), not as drift.
  _df_cg_drift=$(printf '%s\n' "$df_int_findings" | grep -v '^unexpected \.tcshrc$' | sed '/^$/d')
  if [ -n "$_df_cg_drift" ]; then
    df_issue W_DRIFT warn "$(printf '%s\n' "$_df_cg_drift" | wc -l | tr -d ' ') managed file(s) differ from the MANIFEST: $(df_words "$(printf '%s\n' "$_df_cg_drift" | awk '{ print $2 " (" $1 ")" }')")"
  fi
}

# legacy: unmanaged legacy login files (INTERFACES 12), controlroom blocks, stale helpers.
df_collect_legacy() {
  _df_cl_files=
  _df_cl_blocks=
  _df_cl_edited=
  _df_cl_left=
  for _df_cl_n in $df_legacy_names; do
    _df_cl_f=$df_h/$_df_cl_n
    [ -f "$_df_cl_f" ] || continue
    _df_cl_first=
    IFS= read -r _df_cl_first <"$_df_cl_f" 2>/dev/null || :
    [ "$_df_cl_first" = "$df_stub_header" ] && continue
    # A path of the installed MANIFEST is managed whatever its content (an edit is drift).
    if [ "$df_s_installed" = 1 ] && df_manifest_hash "$df_cur_dir/MANIFEST" "$_df_cl_n" >/dev/null 2>&1; then
      continue
    fi
    # Without legacy-fingerprints.tsv (or a hash tool) a file cannot be shown to be pristine.
    _df_cl_c=$(df_legacy_class "$_df_cl_f" "$_df_cl_n" "$df_s_gen")
    [ "$_df_cl_c" = pristine ] || _df_cl_c=hand-edited
    _df_cl_sum=$(df_sha256 "$_df_cl_f" 2>/dev/null) || _df_cl_sum=
    case $_df_cl_sum in *[!0-9a-f]*) _df_cl_sum= ;; esac
    [ "${#_df_cl_sum}" -eq 64 ] || _df_cl_sum=
    _df_cl_src=
    _df_cl_commit=
    _df_cl_date=
    if [ "$_df_cl_c" = pristine ] && [ -n "$_df_cl_sum" ]; then
      _df_cl_row=$(awk -F '\t' -v h="$_df_cl_sum" -v f="$_df_cl_n" '$1 == h && $2 == f { print; exit }' \
        "$df_s_gen/legacy-fingerprints.tsv" 2>/dev/null)
      _df_cl_src=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $3 }')
      _df_cl_commit=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $5 }')
      _df_cl_date=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $6 }')
      _df_cl_left=$_df_cl_left$_df_cl_n$df_nl
    else
      _df_cl_edited=$_df_cl_edited$_df_cl_n$df_nl
    fi
    _df_cl_blk=0
    if grep -qF '# >>> mu2edaq-controlroom >>>' "$_df_cl_f" 2>/dev/null; then
      _df_cl_blk=1
      _df_cl_blocks=$_df_cl_blocks$_df_cl_n$df_nl
    fi
    _df_cl_files=$_df_cl_files${_df_cl_files:+,}$(printf '{"path":%s,"class":%s,"sha256":%s,"source":%s,"commit":%s,"date":%s,"controlroom_block":%s}' \
      "$(df_json_str "$_df_cl_n")" "$(df_json_str "$_df_cl_c")" "$(df_jsn "$_df_cl_sum")" \
      "$(df_jsn "$_df_cl_src")" "$(df_jsn "$_df_cl_commit")" "$(df_jsn "$_df_cl_date")" "$(df_jbool "$_df_cl_blk")")
  done
  # Helpers retired by shifter-tools v2.0.0.
  _df_cl_helpers=
  for _df_cl_f in "$df_h"/bin/get_krb_* "$df_h/bin/set_git_env.sh"; do
    [ -e "$_df_cl_f" ] || [ -L "$_df_cl_f" ] || continue
    _df_cl_helpers=$_df_cl_helpers${_df_cl_f#"$df_h"/}$df_nl
  done
  df_s_legacy=$(printf '{"files":[%s],"controlroom_block":%s,"helpers":%s,"fingerprints":%s}' "$_df_cl_files" \
    "$(df_jarr "$_df_cl_blocks")" "$(df_jarr "$_df_cl_helpers")" \
    "$(df_jbool "$([ -r "$df_s_gen/legacy-fingerprints.tsv" ] && echo 1)")")
  # Pristine files of a never-installed home are expected (install replaces them); on an
  # installed home they are leftovers (DESIGN B.5: a retired ~/.aliases).
  _df_cl_why=
  [ -z "$_df_cl_edited" ] || _df_cl_why="hand-edited: $(df_words "$_df_cl_edited")"
  if [ "$df_s_installed" = 1 ] && [ -n "$_df_cl_left" ]; then
    _df_cl_why="${_df_cl_why:+$_df_cl_why; }left after the install: $(df_words "$_df_cl_left")"
  fi
  [ -z "$_df_cl_helpers" ] || _df_cl_why="${_df_cl_why:+$_df_cl_why; }stale helpers: $(df_words "$_df_cl_helpers")"
  [ -z "$_df_cl_why" ] || df_issue W_LEGACY_FILES warn "$_df_cl_why"
  [ -z "$_df_cl_blocks" ] || df_issue W_LEGACY_BLOCK warn "mu2edaq-controlroom block in $(df_words "$_df_cl_blocks")"
}

df_collect_clone() {
  _df_co_p=$df_clone_def
  _df_co_present=0
  _df_co_ok=
  _df_co_head=
  _df_co_tag=
  _df_co_detached=
  _df_co_dirty=
  _df_co_origin=
  if [ -e "$_df_co_p" ] || [ -L "$_df_co_p" ]; then
    _df_co_present=1
    if command -v git >/dev/null 2>&1; then
      _df_co_ok=0
      if _df_co_head=$(df_git -C "$_df_co_p" rev-parse -q --verify HEAD 2>/dev/null); then
        _df_co_ok=1
        _df_co_tag=$(df_git -C "$_df_co_p" describe --tags --exact-match HEAD 2>/dev/null) || _df_co_tag=
        df_is_strict_vtag "$_df_co_tag" || _df_co_tag=
        _df_co_detached=0
        df_git -C "$_df_co_p" symbolic-ref -q HEAD >/dev/null 2>&1 || _df_co_detached=1
        _df_co_dirty=0
        [ -z "$(df_git -C "$_df_co_p" status --porcelain --untracked-files=no 2>/dev/null)" ] || _df_co_dirty=1
        _df_co_origin=$(df_git -C "$_df_co_p" config --get remote.origin.url 2>/dev/null) || _df_co_origin=
        [ -z "$_df_co_origin" ] || _df_co_origin=$(df_no_userinfo "$_df_co_origin")
      else
        _df_co_head=
        df_issue E_CLONE_BROKEN error "~/.mu2edaq/bootstrap exists but is not a usable git clone"
      fi
    fi
  fi
  case $_df_co_head in *[!0-9a-f]*) _df_co_head= ;; esac
  df_s_clone=$(printf '{"present":%s,"ok":%s,"head":%s,"tag":%s,"detached":%s,"origin":%s,"path":%s,"dirty":%s}' \
    "$(df_jbool "$_df_co_present")" "$(df_jtri "$_df_co_ok")" "$(df_jsn "$_df_co_head")" "$(df_jsn "$_df_co_tag")" \
    "$(df_jtri "$_df_co_detached")" "$(df_jsn "$_df_co_origin")" "$(df_json_str "$_df_co_p")" \
    "$(df_jtri "$_df_co_dirty")")
}

# update: state/latest and state/update-snooze (INTERFACES 9.3), and the remote unless
# --no-network.
df_collect_update() {
  _df_cu_latest=null
  _df_cu_avail=0
  _df_cu_fail=0
  _df_cu_st=
  _df_cu_tag=
  if [ -r "$df_state/latest" ]; then
    read -r _df_cu_st _df_cu_tag _df_cu_obj _df_cu_com _df_cu_ep _df_cu_host _df_cu_rest <"$df_state/latest" || :
    case ${_df_cu_st:-} in
      none | ok-verified | ok-unverified | rejected:* | error:*)
        for _df_cu_v in _df_cu_tag _df_cu_obj _df_cu_com _df_cu_host; do
          eval "[ \"\${$_df_cu_v:-}\" = - ] && $_df_cu_v="
        done
        _df_cu_latest=$(printf '{"status":%s,"tag":%s,"tag_object":%s,"commit":%s,"checked":%s,"host":%s}' \
          "$(df_json_str "$_df_cu_st")" "$(df_jsn "${_df_cu_tag:-}")" "$(df_jsn "${_df_cu_obj:-}")" \
          "$(df_jsn "${_df_cu_com:-}")" "$(df_jnum "${_df_cu_ep:-}")" "$(df_jsn "${_df_cu_host:-}")")
        case $_df_cu_st in
          ok-verified | ok-unverified)
            if df_is_strict_vtag "${_df_cu_tag:-}" && df_is_strict_vtag "${df_iv_VERSION:-}" &&
              [ "$(df_vercmp "$_df_cu_tag" "$df_iv_VERSION")" = 1 ]; then
              _df_cu_avail=1
            fi
            ;;
          error:*)
            _df_cu_fail=1
            df_issue W_UPDATE_CHECK_FAILING warn "last update check: $_df_cu_st"
            ;;
          rejected:*)
            df_issue E_TRUST error "update candidate ${_df_cu_tag:-?} was rejected (${_df_cu_st#rejected:})"
            ;;
        esac
        ;;
      *) _df_cu_st= ;;
    esac
  fi
  [ "$_df_cu_avail" = 0 ] ||
    df_issue W_UPDATE_AVAILABLE warn "$_df_cu_tag is available (installed $df_iv_VERSION)"
  _df_cu_snooze=null
  if [ -r "$df_state/update-snooze" ]; then
    read -r _df_cu_stag _df_cu_until _df_cu_who _df_cu_rest <"$df_state/update-snooze" || :
    case ${_df_cu_until:-} in
      '' | *[!0-9]*) ;;
      *)
        if [ -n "${_df_cu_stag:-}" ]; then
          _df_cu_snooze=$(printf '{"tag":%s,"until":%s,"who":%s}' "$(df_json_str "$_df_cu_stag")" \
            "$_df_cu_until" "$(df_jsn "${_df_cu_who:-}")")
        fi
        ;;
    esac
  fi
  _df_cu_remote=
  _df_cu_rchk=0
  if [ "$df_no_network" != 1 ] && command -v git >/dev/null 2>&1 && [ -n "${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-}" ]; then
    _df_cu_rchk=1
    # Annotated strict tags only (a "^{}" line), the highest by df_vercmp.
    for _df_cu_t in $(df_git_net 20 ls-remote --tags "$MU2EDAQ_DOTFILES_UPDATE_REMOTE" 'refs/tags/v*' 2>/dev/null </dev/null |
      awk '$2 ~ /\^\{\}$/ { t = $2; sub(/^refs\/tags\//, "", t); sub(/\^\{\}$/, "", t); print t }'); do
      df_is_strict_vtag "$_df_cu_t" || continue
      if [ -z "$_df_cu_remote" ] || [ "$(df_vercmp "$_df_cu_t" "$_df_cu_remote")" = 1 ]; then
        _df_cu_remote=$_df_cu_t
      fi
    done
  fi
  df_s_update=$(printf '{"mode":%s,"available":%s,"check_failing":%s,"latest":%s,"snooze":%s,"remote":%s,"remote_checked":%s,"remote_latest":%s}' \
    "$(df_jsn "${MU2EDAQ_DOTFILES_UPDATE_MODE:-}")" "$(df_jbool "$_df_cu_avail")" "$(df_jbool "$_df_cu_fail")" \
    "$_df_cu_latest" "$_df_cu_snooze" "$(df_jsn "$(df_no_userinfo "${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-}")")" \
    "$(df_jbool "$_df_cu_rchk")" "$(df_jsn "$_df_cu_remote")")
}

df_lock_json() {
  _df_lj=$(df_lock_state "$1" 2>/dev/null) || _df_lj=
  case $_df_lj in
    free | '') printf '{"state":"free","owner":null,"age_s":null}\n' ;;
    *)
      # shellcheck disable=SC2086  # split "state owner age"
      set -- $_df_lj
      printf '{"state":%s,"owner":%s,"age_s":%s}\n' "$(df_json_str "$1")" "$(df_jsn "${2:-}")" "$(df_jnum "${3:-}")"
      ;;
  esac
}

df_collect_lock() {
  _df_ck_i=$(df_lock_json install)
  _df_ck_c=$(df_lock_json check)
  _df_ck_stg=
  for _df_ck_d in "$df_rel"/*.tmp; do
    [ -d "$_df_ck_d" ] || [ -L "$_df_ck_d" ] || continue
    _df_ck_stg=$_df_ck_stg${_df_ck_d#"$df_h"/}$df_nl
  done
  df_s_lock=$(printf '{"install":%s,"check":%s,"staging":%s}' "$_df_ck_i" "$_df_ck_c" "$(df_jarr "$_df_ck_stg")")
  _df_ck_stale=
  case $_df_ck_i in *'"state":"stale"'*) _df_ck_stale=install.lock ;; esac
  case $_df_ck_c in *'"state":"stale"'*) _df_ck_stale="${_df_ck_stale:+$_df_ck_stale and }check.lock" ;; esac
  [ -z "$_df_ck_stale" ] || df_issue E_LOCK_STALE error "$_df_ck_stale is stale"
  if [ -n "$_df_ck_stg" ]; then
    case $_df_ck_i in
      *'"state":"free"'*) df_issue E_INSTALL_FAILED error "release staging left behind: $(df_words "$_df_ck_stg")" ;;
    esac
  fi
}

# backups: the sets in ~/.mu2edaq/backups. W_BACKUPS_LARGE above 256 MiB or 30 sets (the
# thresholds of the report, D.md section 3).
df_collect_backups() {
  _df_cb_n=0
  _df_cb_latest=
  _df_cb_leg=
  for _df_cb_d in "$df_bk"/*; do
    [ -d "$_df_cb_d" ] || continue
    _df_cb_b=${_df_cb_d##*/}
    df_is_utc "$_df_cb_b" || continue
    _df_cb_n=$((_df_cb_n + 1))
    _df_cb_latest=$_df_cb_b
    grep -q '^file=legacy ' "$_df_cb_d/.mu2edaq-backup" 2>/dev/null && _df_cb_leg=$_df_cb_b
  done
  _df_cb_kb=0
  if [ -d "$df_bk" ]; then
    _df_cb_kb=$(du -sk "$df_bk" 2>/dev/null | awk '{ print $1 }')
    case $_df_cb_kb in '' | *[!0-9]*) _df_cb_kb= ;; esac
  fi
  _df_cb_bytes=
  [ -z "$_df_cb_kb" ] || _df_cb_bytes=$((_df_cb_kb * 1024))
  df_s_backups=$(printf '{"count":%s,"bytes":%s,"latest":%s,"legacy_latest":%s}' "$_df_cb_n" \
    "$(df_jnum "$_df_cb_bytes")" "$(df_jsn "$_df_cb_latest")" "$(df_jsn "$_df_cb_leg")")
  if [ "$_df_cb_n" -gt 30 ] || [ "${_df_cb_kb:-0}" -gt 262144 ]; then
    df_issue W_BACKUPS_LARGE warn "~/.mu2edaq/backups holds $_df_cb_n set(s), ${_df_cb_kb:-?} KiB"
  fi
}

# trust: the pinned signers, the release's list and whether the installed signer is pinned.
df_collect_trust() {
  _df_ct_pinned=$(df_fpr_list "$df_state/trust-pinned/signers.fpr")
  _df_ct_rel=
  [ "$df_s_installed" = 1 ] && _df_ct_rel=$(df_fpr_list "$df_cur_dir/trust/signers.fpr")
  _df_ct_fpr=$(printf '%s' "${df_iv_SIGNER_FPR:-}" | tr 'abcdef' 'ABCDEF')
  df_is_fpr "$_df_ct_fpr" || _df_ct_fpr=
  _df_ct_sp=
  if [ -n "$_df_ct_fpr" ]; then
    _df_ct_sp=0
    printf '%s\n' "$_df_ct_pinned" | grep -qx "$_df_ct_fpr" && _df_ct_sp=1
  fi
  if [ "$df_s_installed" = 1 ] && df_is_strict_vtag "${df_iv_VERSION:-}" && [ -z "$_df_ct_pinned" ]; then
    df_issue E_TRUST error "no pinned signer list (state/trust-pinned/signers.fpr) for a signed install"
  elif [ "$_df_ct_sp" = 0 ]; then
    df_issue E_TRUST error "the installed release was signed by $_df_ct_fpr, which is not pinned"
  fi
  df_s_trust=$(printf '{"pinned":%s,"release":%s,"signer_fpr":%s,"signer_pinned":%s,"pinned_present":%s}' \
    "$(df_jarr "$_df_ct_pinned")" "$(df_jarr "$_df_ct_rel")" "$(df_jsn "$_df_ct_fpr")" "$(df_jtri "$_df_ct_sp")" \
    "$(df_jbool "$([ -r "$df_state/trust-pinned/signers.fpr" ] && echo 1)")")
}

# packages: generated/tools.tsv and generated/packages.tsv (INTERFACES 12) as a login shell
# sees them (~/.local/bin first). Also records the gh, bao and ssh-selector facts for later.
df_collect_packages() {
  _df_cp_tools=
  _df_cp_local=$df_h/.local/bin
  _df_cp_missing=
  _df_cp_broken=
  df_s_gh_seen=0
  df_s_bao_seen=0
  df_s_gh_path=
  df_s_gh_v=
  df_s_bao_v=
  if [ -r "$df_s_gen/tools.tsv" ]; then
    while IFS=$df_tab read -r _df_cp_n _df_cp_req _df_cp_min _df_cp_m _df_cp_rest || [ -n "$_df_cp_n" ]; do
      [ -n "$_df_cp_n" ] || continue
      case $_df_cp_n in *[!A-Za-z0-9._+-]*) continue ;; esac
      [ "$_df_cp_min" = - ] && _df_cp_min=
      [ "$_df_cp_req" = 1 ] || _df_cp_req=0
      _df_cp_p=$(df_tool_path "$_df_cp_n") || _df_cp_p=
      _df_cp_managed=0
      case $_df_cp_p in
        "$_df_cp_local/"*) case $(readlink "$_df_cp_p" 2>/dev/null) in "$df_h/.local/opt/"*) _df_cp_managed=1 ;; esac ;;
      esac
      _df_cp_v=
      _df_cp_ok=
      if [ -n "$_df_cp_p" ]; then
        _df_cp_v=$(df_tool_version "$_df_cp_n" "$_df_cp_p")
        _df_cp_ok=1
        if [ -n "$_df_cp_min" ] && { [ -z "$_df_cp_v" ] || ! df_version_ge "$_df_cp_v" "$_df_cp_min"; }; then
          _df_cp_ok=0
        fi
      fi
      case $_df_cp_n in
        gh)
          df_s_gh_seen=1
          df_s_gh_path=$_df_cp_p
          df_s_gh_v=$_df_cp_v
          ;;
        bao)
          df_s_bao_seen=1
          df_s_bao_v=$_df_cp_v
          ;;
      esac
      # git: E_GIT_MISSING comes from the git section.
      if [ "$_df_cp_n" != git ]; then
        [ -n "$_df_cp_p" ] || [ "$_df_cp_req" = 0 ] || _df_cp_missing=$_df_cp_missing$_df_cp_n$df_nl
        [ "$_df_cp_ok" != 0 ] || _df_cp_broken=$_df_cp_broken"$_df_cp_n ${_df_cp_v:-(no version)} < $_df_cp_min"$df_nl
      fi
      _df_cp_tools=$_df_cp_tools${_df_cp_tools:+,}$(printf '{"name":%s,"required":%s,"min_version":%s,"found":%s,"version":%s,"path":%s,"ok":%s,"method":%s,"managed":%s}' \
        "$(df_json_str "$_df_cp_n")" "$(df_jbool "$_df_cp_req")" "$(df_jsn "$_df_cp_min")" \
        "$(df_jbool "$([ -n "$_df_cp_p" ] && echo 1)")" "$(df_jsn "$_df_cp_v")" "$(df_jsn "$_df_cp_p")" \
        "$(df_jtri "$_df_cp_ok")" "$(df_jsn "$_df_cp_m")" "$(df_jbool "$_df_cp_managed")")
    done <"$df_s_gen/tools.tsv"
  fi
  _df_cp_pk=
  _df_cp_drift=
  df_s_sel_expected=0
  df_s_sel_rc=
  if [ -r "$df_s_gen/packages.tsv" ]; then
    while IFS=$df_tab read -r _df_cp_n _df_cp_repo _df_cp_ref _df_cp_i _df_cp_post _df_cp_st || [ -n "$_df_cp_n" ]; do
      [ -n "$_df_cp_n" ] || continue
      case $_df_cp_n in *[!A-Za-z0-9._-]*) continue ;; esac
      [ "$_df_cp_ref" = - ] && _df_cp_ref=
      _df_cp_dir=$df_mu/packages/$_df_cp_n
      _df_cp_present=0
      [ -e "$_df_cp_dir/.git" ] && _df_cp_present=1
      _df_cp_head=
      _df_cp_atref=
      if [ "$_df_cp_present" = 1 ] && command -v git >/dev/null 2>&1; then
        _df_cp_head=$(df_git -C "$_df_cp_dir" rev-parse -q --verify HEAD 2>/dev/null) || _df_cp_head=
        _df_cp_atref=0
        if [ -n "$_df_cp_ref" ]; then
          _df_cp_rc=$(df_git -C "$_df_cp_dir" rev-parse -q --verify "refs/tags/$_df_cp_ref^{commit}" 2>/dev/null) ||
            _df_cp_rc=$(df_git -C "$_df_cp_dir" rev-parse -q --verify "$_df_cp_ref^{commit}" 2>/dev/null) || _df_cp_rc=
          [ -n "$_df_cp_head" ] && [ "$_df_cp_head" = "$_df_cp_rc" ] && _df_cp_atref=1
        fi
      fi
      # status_cmd: read-only by contract; "./cmd" needs the checkout.
      _df_cp_src=
      if [ -n "$_df_cp_st" ] && [ "$_df_cp_st" != - ]; then
        _df_cp_srun=1
        case $_df_cp_st in ./*) [ "$_df_cp_present" = 1 ] || _df_cp_srun=0 ;; esac
        if [ "$_df_cp_srun" = 1 ]; then
          _df_cp_wd=$_df_cp_dir
          [ -d "$_df_cp_wd" ] || _df_cp_wd=$df_h
          _df_cp_src=0
          (cd "$_df_cp_wd" && df_timeout 15 env PATH="$df_h/.local/bin:$df_h/bin:$PATH" \
            PYTHONDONTWRITEBYTECODE=1 /bin/sh -c "$_df_cp_st") </dev/null >/dev/null 2>&1 3>&- || _df_cp_src=$?
        fi
      fi
      # packages/<name>.installed (written by the packages step after install_cmd and
      # post_install succeeded) records the installed commit: a checkout without it is an
      # install that never completed.
      _df_cp_ic=$(df_marker_get "$df_mu/packages/$_df_cp_n.installed" commit 2>/dev/null) || _df_cp_ic=
      if [ -z "$_df_cp_ref" ]; then
        _df_cp_state=not-released
      elif [ "$_df_cp_present" = 0 ] || { [ -z "$_df_cp_ic" ] && [ -n "$_df_cp_atref" ]; }; then
        _df_cp_state=not-installed
        _df_cp_missing=$_df_cp_missing"package $_df_cp_n"$df_nl
      elif [ -z "$_df_cp_atref" ]; then
        _df_cp_state=unknown
      elif [ -n "$_df_cp_src" ] && [ "$_df_cp_src" != 0 ]; then
        _df_cp_state=error
        _df_cp_broken=$_df_cp_broken"package $_df_cp_n (status_cmd exit $_df_cp_src)"$df_nl
      elif [ "$_df_cp_atref" = 1 ] && [ "$_df_cp_ic" = "$_df_cp_head" ]; then
        _df_cp_state=clean
      else
        _df_cp_state=drift
        _df_cp_drift=$_df_cp_drift"$_df_cp_n (not at $_df_cp_ref)"$df_nl
      fi
      if [ "$_df_cp_n" = mu2edaq-cluster-tools ]; then
        [ -z "$_df_cp_ref" ] || df_s_sel_expected=1
        df_s_sel_rc=$_df_cp_src
      fi
      _df_cp_pk=$_df_cp_pk${_df_cp_pk:+,}$(printf '{"name":%s,"ref":%s,"present":%s,"status":%s,"rc":%s,"head":%s,"at_ref":%s,"installed_commit":%s}' \
        "$(df_json_str "$_df_cp_n")" "$(df_jsn "$_df_cp_ref")" "$(df_jbool "$_df_cp_present")" \
        "$(df_json_str "$_df_cp_state")" "$(df_jnum "$_df_cp_src")" "$(df_jsn "$_df_cp_head")" \
        "$(df_jtri "$_df_cp_atref")" "$(df_jsn "$_df_cp_ic")")
    done <"$df_s_gen/packages.tsv"
  fi
  df_s_packages=$(printf '{"tools":[%s],"packages":[%s]}' "$_df_cp_tools" "$_df_cp_pk")
  [ -z "$_df_cp_missing" ] || df_issue W_TOOL_MISSING warn "missing: $(df_words "$_df_cp_missing" 6)"
  [ -z "$_df_cp_broken" ] || df_issue E_TOOL_BROKEN error "$(df_words "$_df_cp_broken" 6)"
  [ -z "$_df_cp_drift" ] || df_issue W_DRIFT warn "package drift: $(df_words "$_df_cp_drift")"
}

# _df_syn SHELL FILE ARGV...: one parse-only check of ~/FILE (no execution; BASH_ENV and ENV
# empty so nothing is sourced first).
_df_syn() {
  _df_sy_sh=$1
  _df_sy_f=$2
  shift 2
  [ -f "$df_h/$_df_sy_f" ] || return 0
  _df_sy_ok=1
  df_timeout 10 env BASH_ENV= ENV= "$@" "$df_h/$_df_sy_f" </dev/null >/dev/null 2>&1 3>&- || _df_sy_ok=0
  df_s_syntax=$df_s_syntax${df_s_syntax:+,}$(printf '{"shell":"%s","file":%s,"ok":%s}' "$_df_sy_sh" \
    "$(df_json_str "$_df_sy_f")" "$(df_jbool "$_df_sy_ok")")
  [ "$_df_sy_ok" = 1 ] || df_s_syntax_bad=$df_s_syntax_bad"$_df_sy_f ($_df_sy_sh -n)"$df_nl
}

# shells: the login shell, the shells present and a parse check of every login file a shell
# reads in this home (stubs or legacy files, and the ~/.mu2edaq/local drop-ins).
df_collect_shells() {
  _df_cs_login=
  if command -v getent >/dev/null 2>&1; then
    _df_cs_login=$(df_timeout 10 getent passwd "$df_account" </dev/null 2>/dev/null 3>&- | awk -F: '{ print $7; exit }')
  fi
  # Unknown (no passwd entry visible) counts as valid: only a known bad shell is reported.
  _df_cs_valid=1
  case $_df_cs_login in
    '') ;;
    */nologin | */false | */true) _df_cs_valid=0 ;;
    *) if [ ! -f "$_df_cs_login" ] || [ ! -x "$_df_cs_login" ]; then _df_cs_valid=0; fi ;;
  esac
  [ "$_df_cs_valid" = 1 ] || df_issue E_SHELL_INVALID error "login shell is $_df_cs_login"
  _df_cs_bash=$(df_find_on_path bash) || _df_cs_bash=
  _df_cs_tcsh=$(df_find_on_path tcsh) || _df_cs_tcsh=
  _df_cs_dash=$(df_find_on_path dash) || _df_cs_dash=
  _df_cs_bv=
  _df_cs_tv=
  [ -z "$_df_cs_bash" ] || _df_cs_bv=$(df_tool_version bash "$_df_cs_bash")
  [ -z "$_df_cs_tcsh" ] || _df_cs_tv=$(df_tool_version tcsh "$_df_cs_tcsh")
  [ -z "$_df_cs_bash" ] || [ -n "$_df_cs_bv" ] || _df_cs_bv=present
  [ -z "$_df_cs_tcsh" ] || [ -n "$_df_cs_tv" ] || _df_cs_tv=present
  df_s_syntax=
  df_s_syntax_bad=
  if [ -n "$_df_cs_bash" ]; then
    for _df_cs_f in .bashrc .bash_profile .bash_login .bash_logout .mu2edaq/local/env.sh \
      .mu2edaq/local/interactive.sh .mu2edaq/local/logout.sh; do
      _df_syn bash "$_df_cs_f" "$_df_cs_bash" -n
    done
    for _df_cs_f in "$df_mu"/local/functions.d/*.sh; do
      [ -f "$_df_cs_f" ] && _df_syn bash "${_df_cs_f#"$df_h"/}" "$_df_cs_bash" -n
    done
  fi
  _df_syn sh .profile /bin/sh -n
  if [ -n "$_df_cs_tcsh" ]; then
    for _df_cs_f in .cshrc .tcshrc .login .logout .mu2edaq/local/env.csh .mu2edaq/local/interactive.csh \
      .mu2edaq/local/logout.csh; do
      _df_syn tcsh "$_df_cs_f" "$_df_cs_tcsh" -f -n
    done
    for _df_cs_f in "$df_mu"/local/functions.d/*.csh; do
      [ -f "$_df_cs_f" ] && _df_syn tcsh "${_df_cs_f#"$df_h"/}" "$_df_cs_tcsh" -f -n
    done
  fi
  [ -z "$df_s_syntax_bad" ] || df_issue E_RC_SYNTAX error "$(df_words "$df_s_syntax_bad")"
  _df_cs_tcshrc=0
  if [ -e "$df_h/.tcshrc" ] || [ -L "$df_h/.tcshrc" ]; then
    _df_cs_tcshrc=1
    df_issue W_TCSHRC_SHADOW warn "~/.tcshrc exists; tcsh reads it instead of ~/.cshrc"
  fi
  df_s_shells=$(printf '{"login":%s,"login_ok":%s,"syntax":[%s],"tcshrc":%s,"available":{"bash":%s,"sh":%s,"dash":%s,"tcsh":%s}}' \
    "$(df_jsn "$_df_cs_login")" "$(df_jbool "$_df_cs_valid")" "$df_s_syntax" "$(df_jbool "$_df_cs_tcshrc")" \
    "$(df_jsn "$_df_cs_bv")" "$(df_jsn "$([ -x /bin/sh ] && echo present)")" \
    "$(df_jsn "$([ -n "$_df_cs_dash" ] && echo present)")" "$(df_jsn "$_df_cs_tv")")
}

# df_krb_default_cc: the system default credential cache (default_ccache_name of the
# /etc/krb5.conf.d snippets, which MIT's includedir reads first, then of krb5.conf; %{uid}
# expanded), else FILE:/tmp/krb5cc_<uid>.
df_krb_default_cc() {
  _df_kd=
  for _df_kd_f in /etc/krb5.conf.d/* "${KRB5_CONFIG:-/etc/krb5.conf}"; do
    if [ ! -f "$_df_kd_f" ] || [ ! -r "$_df_kd_f" ]; then continue; fi
    _df_kd=$(awk '/^[[:space:]]*default_ccache_name[[:space:]]*=/ { sub(/^[^=]*=[[:space:]]*/, ""); sub(/[[:space:]]+$/, ""); print; exit }' \
      "$_df_kd_f" 2>/dev/null)
    [ -z "$_df_kd" ] || break
  done
  [ -n "$_df_kd" ] || _df_kd='FILE:/tmp/krb5cc_%{uid}'
  printf '%s\n' "$_df_kd" | sed -e "s/%{uid}/${df_uid:-0}/g" -e "s/%{euid}/${df_uid:-0}/g" -e 's|%{TEMP}|/tmp|g'
}

# kerberos: counts and flags only. .k5login lines are counted, keytabs list the known group
# service principals (generated/kerberos-principals.txt) and count every other entry, the
# shared cache is only classified (holds a person or not).
df_collect_kerberos() {
  _df_ck_group=0
  df_is_group_account "$df_account" && _df_ck_group=1
  # ~/.k5login
  _df_ck_f=$df_h/.k5login
  _df_ck_present=0
  _df_ck_mode=
  _df_ck_own=
  _df_ck_count=0
  _df_ck_bad=0
  _df_ck_dup=0
  _df_ck_op=
  if [ -f "$_df_ck_f" ]; then
    _df_ck_present=1
    _df_ck_um=$(df_stat_um "$_df_ck_f") || _df_ck_um=
    if [ -n "$_df_ck_um" ]; then
      _df_ck_mode=$(df_mode4 "${_df_ck_um#* }")
      _df_ck_own=0
      [ "${_df_ck_um%% *}" = "$df_uid" ] && _df_ck_own=1
    fi
    _df_ck_count=$(grep -cv '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null) || _df_ck_count=0
    _df_ck_bad=$(grep -v '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null |
      grep -cv '^[^[:space:]@]\{1,\}@[A-Z0-9][A-Z0-9.-]*$') || _df_ck_bad=0
    _df_ck_dup=$(grep -v '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null | LC_ALL=C sort | uniq -d | wc -l | tr -d ' ')
    if [ "$_df_ck_own" = 0 ]; then
      df_issue W_K5LOGIN_PERMS warn "~/.k5login is not owned by the account (mode ${_df_ck_mode:-?})"
    elif df_mode_bits "$_df_ck_mode" 022; then
      df_issue W_K5LOGIN_PERMS warn "~/.k5login mode $_df_ck_mode is group- or world-writable"
    fi
    if [ "${_df_ck_bad:-0}" -gt 0 ] || [ "${_df_ck_dup:-0}" -gt 0 ]; then
      df_issue W_K5LOGIN_MALFORMED warn "${_df_ck_bad:-0} malformed and ${_df_ck_dup:-0} duplicate ~/.k5login line(s)"
    fi
  elif [ "$_df_ck_group" = 1 ]; then
    df_issue W_K5LOGIN_MISSING warn "~/.k5login is missing"
  fi
  # The operator (--operator-principal, from the report) is matched, never printed. Without a
  # .k5login it is simply not listed (W_K5LOGIN_MISSING says why).
  if [ -n "${opt_operator:-}" ]; then
    _df_ck_op=0
    [ "$_df_ck_present" = 1 ] && grep -qxF "$opt_operator" "$_df_ck_f" 2>/dev/null && _df_ck_op=1
    if [ "$_df_ck_op" = 0 ] && [ "$_df_ck_present" = 1 ]; then
      df_issue I_K5LOGIN_OPERATOR_ABSENT info "the operator principal is not listed"
    fi
  fi
  _df_ck_k5=$(printf '{"present":%s,"mode":%s,"owner_ok":%s,"principals_count":%s,"malformed":%s,"duplicates":%s' \
    "$(df_jbool "$_df_ck_present")" "$(df_jsn "$_df_ck_mode")" "$(df_jtri "$_df_ck_own")" \
    "$(df_jnum "${_df_ck_count:-0}")" "$(df_jnum "${_df_ck_bad:-0}")" "$(df_jnum "${_df_ck_dup:-0}")")
  [ -z "$_df_ck_op" ] || _df_ck_k5="$_df_ck_k5,\"operator_listed\":$(df_jbool "$_df_ck_op")"
  _df_ck_k5="$_df_ck_k5}"
  # Keytabs (INTERFACES 10: KRB_KEYTAB_DIR/<account>.keytab, else KRB_FALLBACK_KEYTAB).
  _df_ck_dir=${MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR:-$df_h/.krb5}
  _df_ck_exp=$df_account.keytab
  _df_ck_fb=${MU2EDAQ_DOTFILES_KRB_FALLBACK_KEYTAB:-mu2edaq.keytab}
  _df_ck_kp=0
  [ -f "$_df_ck_dir/$_df_ck_exp" ] && _df_ck_kp=1
  if [ "$_df_ck_kp" = 0 ] && [ "$_df_ck_fb" != none ]; then
    case $_df_ck_fb in /*) [ -f "$_df_ck_fb" ] && _df_ck_kp=1 ;; *) [ -f "$_df_ck_dir/$_df_ck_fb" ] && _df_ck_kp=1 ;; esac
  fi
  [ "$_df_ck_kp" = 1 ] || [ "$_df_ck_group" = 0 ] ||
    df_issue W_KEYTAB_MISSING warn "no $_df_ck_exp (nor the fallback $_df_ck_fb) in $_df_ck_dir"
  _df_ck_known=$df_s_gen/kerberos-principals.txt
  _df_ck_kts=
  _df_ck_perm=
  _df_ck_unk=
  for _df_ck_kt in "$_df_ck_dir"/*.keytab; do
    [ -f "$_df_ck_kt" ] || continue
    _df_ck_n=${_df_ck_kt##*/}
    _df_ck_um=$(df_stat_um "$_df_ck_kt") || _df_ck_um=
    _df_ck_km=
    _df_ck_kown=
    if [ -n "$_df_ck_um" ]; then
      _df_ck_km=$(df_mode4 "${_df_ck_um#* }")
      _df_ck_kown=0
      [ "${_df_ck_um%% *}" = "$df_uid" ] && _df_ck_kown=1
    fi
    if [ "$_df_ck_kown" = 0 ] || df_mode_bits "$_df_ck_km" 077; then
      _df_ck_perm=$_df_ck_perm"$_df_ck_n (${_df_ck_km:-?})"$df_nl
    fi
    # Distinct entries: "K <principal>" for a known group service principal, "U" otherwise
    # (persons and unknown services are counted, never printed).
    _df_ck_cls=
    if command -v klist >/dev/null 2>&1; then
      _df_ck_cls=$(df_timeout 10 klist -k -t "$_df_ck_kt" </dev/null 2>/dev/null 3>&- |
        awk '$NF ~ /@/ && $NF !~ /:/ { print $NF }' | LC_ALL=C sort -u |
        LC_ALL=C awk -v known="$_df_ck_known" '
          BEGIN { while ((getline l < known) > 0) k[l] = 1 }
          { if (($0 in k) && $0 ~ /^[A-Za-z0-9._-]+(\/[A-Za-z0-9._-]+)+@[A-Z0-9.-]+$/) print "K " $0; else print "U" }')
    fi
    _df_ck_pr=$(printf '%s\n' "$_df_ck_cls" | sed -n 's/^K //p')
    _df_ck_u=$(printf '%s\n' "$_df_ck_cls" | grep -c '^U$') || _df_ck_u=0
    [ "$_df_ck_u" -eq 0 ] || _df_ck_unk=$_df_ck_unk"$_df_ck_n: $_df_ck_u"$df_nl
    _df_ck_kts=$_df_ck_kts${_df_ck_kts:+,}$(printf '{"name":%s,"mode":%s,"owner_ok":%s,"principals":%s,"unknown":%s}' \
      "$(df_json_str "$_df_ck_n")" "$(df_jsn "$_df_ck_km")" "$(df_jtri "$_df_ck_kown")" "$(df_jarr "$_df_ck_pr")" \
      "$(df_jnum "$_df_ck_u")")
  done
  [ -z "$_df_ck_perm" ] || df_issue W_KEYTAB_PERMS warn "keytab readable by others or not owned: $(df_words "$_df_ck_perm")"
  [ -z "$_df_ck_unk" ] ||
    df_issue W_KEYTAB_PRINCIPAL_UNKNOWN warn "entries that are not known group principals: $(df_words "$_df_ck_unk")"
  # Credential caches. The shared cache is the default one (KRB5CCNAME ignored); private
  # caches are FILE:<DF_CCACHE_DIR>/krb5cc_<uid>_mu2e_*; stale = klist -s fails (expired or
  # empty), the cache of this process (KRB5CCNAME) excepted.
  _df_ck_def=$(df_krb_default_cc)
  _df_ck_sp=
  _df_ck_sh=
  if command -v klist >/dev/null 2>&1; then
    _df_ck_sp=0
    if _df_ck_out=$( (
      unset KRB5CCNAME
      df_timeout 5 klist
    ) </dev/null 2>/dev/null 3>&-); then
      _df_ck_sp=1
      _df_ck_sh=0
      df_is_person_principal "$(printf '%s\n' "$_df_ck_out" | sed -n 's/^Default principal:[[:space:]]*//p' | head -n 1)" &&
        _df_ck_sh=1
    fi
    _df_ck_out=
  fi
  [ "$_df_ck_sh" != 1 ] || df_issue W_CCACHE_SHARED warn "the shared cache $_df_ck_def holds a person's ticket"
  _df_ck_ccd=${DF_CCACHE_DIR:-/tmp}
  _df_ck_mine=${KRB5CCNAME:-}
  _df_ck_mine=${_df_ck_mine#FILE:}
  _df_ck_priv=0
  df_s_stale=
  for _df_ck_c in "$_df_ck_ccd"/krb5cc_"${df_uid:-x}"_mu2e_*; do
    [ -f "$_df_ck_c" ] || continue
    _df_ck_priv=$((_df_ck_priv + 1))
    [ "$_df_ck_c" = "$_df_ck_mine" ] && continue
    command -v klist >/dev/null 2>&1 || continue
    if ! df_timeout 5 klist -s -c "FILE:$_df_ck_c" </dev/null >/dev/null 2>&1 3>&-; then
      df_s_stale=$df_s_stale$_df_ck_c$df_nl
      continue
    fi
    # A valid cache holding a person's ticket (mu2e-identity <user> --krb) that no live process
    # of the account names any more outlived its shell: anyone using the account could take the
    # ticket. It counts as stale (and --clean-caches removes it).
    _df_ck_pp=$(df_timeout 5 klist -c "FILE:$_df_ck_c" </dev/null 2>/dev/null 3>&- |
      sed -n 's/^Default principal:[[:space:]]*//p' | head -n 1) || _df_ck_pp=
    if df_is_person_principal "$_df_ck_pp" && ! df_cc_referenced "$_df_ck_c"; then
      df_s_stale=$df_s_stale$_df_ck_c$df_nl
    fi
    _df_ck_pp=
  done
  df_s_stale_n=$(printf '%s' "$df_s_stale" | grep -c .) || df_s_stale_n=0
  # doctor --clean-caches reports what is left after cleaning.
  if [ "$df_s_stale_n" -gt 0 ] && { [ "$df_action" != doctor ] || [ "${opt_clean_caches:-0}" != 1 ]; }; then
    df_issue W_STALE_CACHES warn "$df_s_stale_n expired, empty or orphaned (a person's ticket no process uses) private Kerberos cache(s)"
  fi
  df_s_kerberos=$(printf '{"k5login":%s,"keytab":{"dir":%s,"expected":%s,"present":%s,"files":[%s]},"ccache":{"default":%s,"shared_present":%s,"shared_has_person":%s,"private_count":%s,"stale_count":%s}}' \
    "$_df_ck_k5" "$(df_jsn "$_df_ck_dir")" "$(df_jsn "$_df_ck_exp")" "$(df_jbool "$_df_ck_kp")" "$_df_ck_kts" \
    "$(df_jsn "$_df_ck_def")" "$(df_jtri "$_df_ck_sp")" "$(df_jtri "$_df_ck_sh")" "$_df_ck_priv" "$df_s_stale_n")
}

# ssh: ~/.ssh and its config (modes, managed, ssh -G), the private keys, the expectations of
# this ssh class (A6 hand-off 1.2 item 4: against ~/.ssh/config, so config.local counts) and
# ssh-selector.
df_collect_ssh() {
  _df_cs_d=$df_h/.ssh
  _df_cs_dm=
  _df_cs_dok=
  _df_cs_cfg=$_df_cs_d/config
  _df_cs_cm=
  _df_cs_cok=
  _df_cs_man=0
  _df_cs_parse=
  _df_cs_detail=
  _df_cs_keys=0
  _df_cs_kbad=0
  if [ -d "$_df_cs_d" ]; then
    _df_cs_um=$(df_stat_um "$_df_cs_d") || _df_cs_um=
    if [ -n "$_df_cs_um" ]; then
      _df_cs_dm=$(df_mode4 "${_df_cs_um#* }")
      _df_cs_dok=1
      df_mode_bits "$_df_cs_dm" 077 && _df_cs_dok=0
      [ "${_df_cs_um%% *}" = "$df_uid" ] || _df_cs_dok=0
    fi
    for _df_cs_k in "$_df_cs_d"/id_*; do
      [ -f "$_df_cs_k" ] || continue
      case $_df_cs_k in *.pub) continue ;; esac
      _df_cs_keys=$((_df_cs_keys + 1))
      _df_cs_um=$(df_stat_um "$_df_cs_k") || _df_cs_um=
      if [ -z "$_df_cs_um" ] || [ "${_df_cs_um%% *}" != "$df_uid" ] || df_mode_bits "$(df_mode4 "${_df_cs_um#* }")" 077; then
        _df_cs_kbad=$((_df_cs_kbad + 1))
      fi
    done
  fi
  df_sx_checked=0
  df_sx_failed=0
  df_sx_fail=
  if [ -f "$_df_cs_cfg" ]; then
    _df_cs_um=$(df_stat_um "$_df_cs_cfg") || _df_cs_um=
    if [ -n "$_df_cs_um" ]; then
      _df_cs_cm=$(df_mode4 "${_df_cs_um#* }")
      _df_cs_cok=1
      df_mode_bits "$_df_cs_cm" 077 && _df_cs_cok=0
      [ "${_df_cs_um%% *}" = "$df_uid" ] || _df_cs_cok=0
    fi
    _df_cs_first=
    IFS= read -r _df_cs_first <"$_df_cs_cfg" 2>/dev/null || :
    case $_df_cs_first in *'Managed by mu2edaq-bootstrap'*) _df_cs_man=1 ;; esac
    if command -v ssh >/dev/null 2>&1; then
      _df_cs_parse=1
      _df_cs_err=$(df_timeout 15 ssh -G -T -F "$_df_cs_cfg" localhost true </dev/null 2>&1 >/dev/null 3>&-) ||
        _df_cs_parse=0
      [ -z "$_df_cs_err" ] || _df_cs_parse=0
      if [ "$_df_cs_parse" = 0 ]; then
        _df_cs_detail=$(printf '%s\n' "$_df_cs_err" | head -n 1)
        df_issue W_SSH_CONFIG_PARSE warn "ssh -G: ${_df_cs_detail:-failed}"
      elif [ -n "$df_s_sshclass" ]; then
        df_ssh_expect "$_df_cs_cfg" "$df_s_gen/ssh-expectations.tsv" "$df_s_sshclass" || :
      fi
    fi
  fi
  _df_cs_perm=
  [ "$_df_cs_dok" != 0 ] || _df_cs_perm="~/.ssh mode $_df_cs_dm"$df_nl
  [ "$_df_cs_cok" != 0 ] || _df_cs_perm=$_df_cs_perm"~/.ssh/config mode $_df_cs_cm"$df_nl
  [ "$_df_cs_kbad" -eq 0 ] || _df_cs_perm=$_df_cs_perm"$_df_cs_kbad private key(s) readable by others"$df_nl
  [ -z "$_df_cs_perm" ] || df_issue W_SSH_PERMS warn "$(df_words "$_df_cs_perm")"
  # Expectation failures: at most 50 listed (the counts are complete).
  _df_cs_fj=
  _df_cs_rest=$(printf '%s' "$df_sx_fail" | head -n 50)
  [ -z "$_df_cs_rest" ] || _df_cs_rest=$_df_cs_rest$df_nl
  _df_cs_flist=
  while [ -n "$_df_cs_rest" ]; do
    _df_cs_l=${_df_cs_rest%%"$df_nl"*}
    _df_cs_rest=${_df_cs_rest#*"$df_nl"}
    _df_cs_x=${_df_cs_l#*"$df_tab"}
    _df_cs_y=${_df_cs_x#*"$df_tab"}
    _df_cs_fj=$_df_cs_fj${_df_cs_fj:+,}$(printf '{"dest":%s,"key":%s,"expected":%s,"actual":%s}' \
      "$(df_json_str "${_df_cs_l%%"$df_tab"*}")" "$(df_json_str "${_df_cs_x%%"$df_tab"*}")" \
      "$(df_json_str "${_df_cs_y%%"$df_tab"*}")" "$(df_json_str "${_df_cs_y#*"$df_tab"}")")
    _df_cs_flist=$_df_cs_flist"${_df_cs_l%%"$df_tab"*} ${_df_cs_x%%"$df_tab"*}"$df_nl
  done
  [ "$df_sx_failed" -eq 0 ] ||
    df_issue W_SSH_EXPECTATION warn "$df_sx_failed of $df_sx_checked expectation(s) failed: $(df_words "$_df_cs_flist")"
  # ssh-selector (mu2edaq-cluster-tools) and its configuration (INTERFACES 4, 40-tools).
  _df_cs_selp=$(df_tool_path ssh-selector) || _df_cs_selp=
  _df_cs_selc=
  for _df_cs_c in "$df_h/.config/mu2edaq/cluster-tools/mu2e_daq.yaml" \
    "$df_h/.local/share/mu2edaq-cluster-tools/config/mu2e_daq.yaml" "$df_h/config/mu2e_daq.yaml"; do
    if [ -f "$_df_cs_c" ]; then
      _df_cs_selc=$_df_cs_c
      break
    fi
  done
  _df_cs_selok=
  if [ -n "$_df_cs_selp" ]; then
    if [ -n "${df_s_sel_rc:-}" ]; then
      _df_cs_selok=0
      [ "$df_s_sel_rc" = 0 ] && _df_cs_selok=1
    else
      _df_cs_selok=1
      df_tool_isolated 15 "$_df_cs_selp" --version >/dev/null 2>&1 || _df_cs_selok=0
    fi
  fi
  if [ "${df_s_sel_expected:-0}" = 1 ]; then
    if [ -z "$_df_cs_selp" ]; then
      df_issue W_SSH_SELECTOR warn "ssh-selector is not installed"
    elif [ -z "$_df_cs_selc" ]; then
      df_issue W_SSH_SELECTOR warn "no mu2e_daq.yaml for ssh-selector (SSH_SELECTOR_CONFIG)"
    elif [ "$_df_cs_selok" = 0 ]; then
      df_issue W_SSH_SELECTOR warn "ssh-selector fails"
    fi
  fi
  df_s_ssh=$(printf '{"dir_ok":%s,"dir_mode":%s,"config_ok":%s,"config_mode":%s,"config_managed":%s,"config_parse_ok":%s,"keys":%s,"keys_perms_bad":%s,"expectations":{"checked":%s,"failed":%s,"failures":[%s]},"selector":{"present":%s,"config":%s,"ok":%s},"dir_present":%s,"config_present":%s,"detail":%s}' \
    "$(df_jtri "$_df_cs_dok")" "$(df_jsn "$_df_cs_dm")" "$(df_jtri "$_df_cs_cok")" "$(df_jsn "$_df_cs_cm")" \
    "$(df_jbool "$_df_cs_man")" "$(df_jtri "$_df_cs_parse")" "$_df_cs_keys" "$_df_cs_kbad" \
    "$df_sx_checked" "$df_sx_failed" "$_df_cs_fj" \
    "$(df_jbool "$([ -n "$_df_cs_selp" ] && echo 1)")" "$(df_jsn "$_df_cs_selc")" "$(df_jtri "$_df_cs_selok")" \
    "$(df_jbool "$([ -d "$_df_cs_d" ] && echo 1)")" "$(df_jbool "$([ -f "$_df_cs_cfg" ] && echo 1)")" \
    "$(df_jsn "$_df_cs_detail")")
}

# git: never the identity values (no user.name or user.email in the output).
df_collect_git() {
  _df_cg_p=$(df_tool_path git) || _df_cg_p=
  _df_cg_v=
  if [ -n "$_df_cg_p" ]; then
    _df_cg_v=$(df_tool_version git "$_df_cg_p")
    [ -n "$_df_cg_v" ] || _df_cg_v=unknown
  else
    df_issue E_GIT_MISSING error "git is not installed"
  fi
  _df_cg_f=$df_h/.gitconfig
  _df_cg_man=0
  if [ -f "$_df_cg_f" ]; then
    _df_cg_first=
    IFS= read -r _df_cg_first <"$_df_cg_f" 2>/dev/null || :
    case $_df_cg_first in *'Managed by mu2edaq-bootstrap'*) _df_cg_man=1 ;; esac
  fi
  # A personal identity in the shared files: user.name or user.email set.
  _df_cg_user=0
  for _df_cg_x in "$_df_cg_f" "$df_h/.gitconfig.local"; do
    [ -f "$_df_cg_x" ] || continue
    if [ -n "$_df_cg_p" ]; then
      df_git config --file "$_df_cg_x" --get-regexp '^user\.(name|email)$' >/dev/null 2>&1 && _df_cg_user=1
    else
      grep -Eiq '^[[:space:]]*(name|email)[[:space:]]*=' "$_df_cg_x" 2>/dev/null && _df_cg_user=1
    fi
  done
  _df_cg_uco=
  if [ -n "$_df_cg_p" ] && [ -f "$_df_cg_f" ]; then
    _df_cg_rc=0
    _df_cg_val=$(df_git config --file "$_df_cg_f" --includes --bool --get user.useConfigOnly 2>/dev/null) || _df_cg_rc=$?
    case $_df_cg_rc:$_df_cg_val in
      0:true) _df_cg_uco=1 ;;
      0:false | 1:*) _df_cg_uco=0 ;;
    esac
  fi
  # gh: the tools table's result when gh is listed there.
  if [ "${df_s_gh_seen:-0}" != 1 ]; then
    df_s_gh_path=$(df_tool_path gh) || df_s_gh_path=
    df_s_gh_v=
    [ -z "$df_s_gh_path" ] || df_s_gh_v=$(df_tool_version gh "$df_s_gh_path")
  fi
  _df_cg_hy=0
  [ -f "${GH_CONFIG_DIR:-${XDG_CONFIG_HOME:-$df_h/.config}/gh}/hosts.yml" ] && _df_cg_hy=1
  df_s_git=$(printf '{"version":%s,"gitconfig_managed":%s,"user_block":%s,"use_config_only":%s,"gh":{"present":%s,"version":%s,"hosts_yml":%s}}' \
    "$(df_jsn "$_df_cg_v")" "$(df_jbool "$_df_cg_man")" "$(df_jbool "$_df_cg_user")" "$(df_jtri "$_df_cg_uco")" \
    "$(df_jbool "$([ -n "$df_s_gh_path" ] && echo 1)")" "$(df_jsn "$df_s_gh_v")" "$(df_jbool "$_df_cg_hy")")
}

# vault: never a token value.
df_collect_vault() {
  _df_cv_addr=$(df_no_userinfo "${MU2EDAQ_DOTFILES_VAULT_ADDR:-}")
  _df_cv_file=0
  if [ -e "$df_h/.vault-token" ] || [ -L "$df_h/.vault-token" ]; then
    _df_cv_file=1
    df_issue W_SHARED_VAULT_TOKEN warn "~/.vault-token exists (shared by every login of the account)"
  fi
  _df_cv_reach=
  if [ "$df_no_network" != 1 ] && [ -n "$_df_cv_addr" ] && command -v curl >/dev/null 2>&1; then
    _df_cv_code=$(df_timeout 10 curl -s -o /dev/null -w '%{http_code}' --connect-timeout 3 \
      --max-time "${MU2EDAQ_DOTFILES_VAULT_TIMEOUT:-3}" "$_df_cv_addr/v1/sys/health" </dev/null 2>/dev/null 3>&-) ||
      _df_cv_code=000
    case $_df_cv_code in
      000 | '') _df_cv_reach=0 ;;
      *) _df_cv_reach=1 ;;
    esac
    [ "$_df_cv_reach" = 1 ] || df_issue W_VAULT_UNREACHABLE warn "no answer from $_df_cv_addr"
  fi
  if [ "${df_s_bao_seen:-0}" != 1 ]; then
    df_s_bao_v=
    _df_cv_bao=$(df_tool_path bao) && df_s_bao_v=$(df_tool_version bao "$_df_cv_bao")
  fi
  df_s_vault=$(printf '{"addr":%s,"reachable":%s,"token_file":%s,"bao":%s,"login":%s,"secrets":%s}' \
    "$(df_jsn "$_df_cv_addr")" "$(df_jtri "$_df_cv_reach")" "$(df_jbool "$_df_cv_file")" "$(df_jsn "$df_s_bao_v")" \
    "$(df_jsn "${MU2EDAQ_DOTFILES_VAULT_LOGIN:-}")" "$(df_jsn "${MU2EDAQ_DOTFILES_VAULT_SECRETS:-}")")
}

# secrets_scan: counts of secret-looking exports per login file, and secrets.env's mode and key
# count. Never a name or a value.
df_collect_secrets() {
  _df_cx_files=
  _df_cx_total=0
  _df_cx_scanned=0
  for _df_cx_n in .profile .bashrc .bash_profile .bash_login .aliases .zshrc .cshrc .tcshrc .login \
    .mu2edaq/local/env.sh .mu2edaq/local/interactive.sh .mu2edaq/local/env.csh .mu2edaq/local/interactive.csh; do
    _df_cx_f=$df_h/$_df_cx_n
    [ -f "$_df_cx_f" ] || continue
    _df_cx_scanned=$((_df_cx_scanned + 1))
    _df_cx_c=$(grep -cE '^[[:space:]]*((export[[:space:]]+)?[A-Za-z_0-9]*(KEY|TOKEN|SECRET|PASSWORD)[A-Za-z_0-9]*=|setenv[[:space:]]+[A-Za-z_0-9]*(KEY|TOKEN|SECRET|PASSWORD)[A-Za-z_0-9]*[[:space:]])' \
      "$_df_cx_f" 2>/dev/null) || _df_cx_c=0
    [ "${_df_cx_c:-0}" -gt 0 ] || continue
    _df_cx_total=$((_df_cx_total + _df_cx_c))
    _df_cx_files=$_df_cx_files${_df_cx_files:+,}$(printf '{"path":%s,"count":%s}' "$(df_json_str "$_df_cx_n")" "$_df_cx_c")
  done
  [ "$_df_cx_total" -eq 0 ] || df_issue W_SECRET_IN_DOTFILE warn "$_df_cx_total secret-like export(s) in login files"
  _df_cx_se=${MU2EDAQ_DOTFILES_SECRETS_FILE:-$df_mu/secrets.env}
  _df_cx_sp=0
  _df_cx_sm=
  _df_cx_sok=
  _df_cx_sc=0
  if [ -f "$_df_cx_se" ]; then
    _df_cx_sp=1
    _df_cx_um=$(df_stat_um "$_df_cx_se") || _df_cx_um=
    if [ -n "$_df_cx_um" ]; then
      _df_cx_sm=$(df_mode4 "${_df_cx_um#* }")
      _df_cx_sok=1
      df_mode_bits "$_df_cx_sm" 077 && _df_cx_sok=0
    fi
    _df_cx_sc=$(grep -cE '^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_]*=' "$_df_cx_se" 2>/dev/null) || _df_cx_sc=0
    [ "$_df_cx_sok" != 0 ] || df_issue W_SECRET_IN_DOTFILE warn "~/.mu2edaq/secrets.env has mode $_df_cx_sm (expected 0600)"
  fi
  df_s_secrets=$(printf '{"files_scanned":%s,"findings":%s,"files":[%s],"secrets_env":{"present":%s,"mode":%s,"mode_ok":%s,"keys":%s}}' \
    "$_df_cx_scanned" "$_df_cx_total" "$_df_cx_files" "$(df_jbool "$_df_cx_sp")" "$(df_jsn "$_df_cx_sm")" \
    "$(df_jtri "$_df_cx_sok")" "$(df_jnum "$_df_cx_sc")")
}

# df_status_collect: run every collector (read-only).
df_status_collect() {
  df_issue_raw=
  df_issue_lines=
  df_issues=
  df_n_err=0
  df_n_warn=0
  df_s_collected=$(df_iso_now)
  df_s_fqdn=$(df_fqdn) || df_s_fqdn=$df_short
  df_collect_home
  df_collect_installed
  df_collect_integrity
  df_collect_legacy
  df_collect_clone
  df_collect_update
  df_collect_lock
  df_collect_backups
  df_collect_trust
  df_collect_packages
  df_collect_shells
  df_collect_kerberos
  df_collect_ssh
  df_collect_git
  df_collect_vault
  df_collect_secrets
  df_status_finish
}

# df_status_collect_unusable: the document of a home that does not exist (df_home_missing=1) or that
# the account cannot enter (df_home_noenter=1, the MC-1 provisioning bug root:root 0750), INTERFACES
# 9.4. A missing home: home_stat.exists false and its other fields null, no issue (it is
# E_HOME_MISSING or I_NO_HOME, which need the fleet view). A home that cannot be entered:
# home_stat from stat and findmnt of the directory itself (owner, mode, inode, file system; the
# parent must be searchable), writable and enterable false, and only the home issues
# (E_HOME_NOT_OWNED, E_HOME_NOT_WRITABLE). Either way the collectors that only test files in the
# home run and find nothing (installed false, integrity not-installed, empty legacy, clone, locks,
# backups, trust and secrets), as do the passwd and PATH facts of shells and git; nothing runs
# against the home and no network is used: packages, kerberos and ssh are reported empty, not
# probed, and the Vault request is skipped. Exit 4 (the home is unusable, INTERFACES 8).
df_status_collect_unusable() {
  df_issue_raw=
  df_issue_lines=
  df_issues=
  df_n_err=0
  df_n_warn=0
  df_no_network=1
  df_s_collected=$(df_iso_now)
  df_s_fqdn=$(df_fqdn) || df_s_fqdn=$df_short
  _df_cn_keep=
  if [ "${df_home_missing:-0}" = 1 ]; then
    df_s_inode=
    df_s_home_stat='{"exists":false,"owner":null,"owner_uid":null,"owner_ok":null,"mode":null,"writable":null,"inode":null,"fs_source":null,"fs_type":null,"fs_target":null,"enterable":null}'
    df_s_home_id=null
  else
    df_collect_home
    _df_cn_keep=$df_issue_raw
  fi
  df_collect_installed
  df_collect_integrity
  df_collect_legacy
  df_collect_clone
  df_collect_update
  df_collect_lock
  df_collect_backups
  df_collect_trust
  df_s_packages='{"tools":[],"packages":[]}'
  df_collect_shells
  _df_cn_op=
  [ -z "${opt_operator:-}" ] || _df_cn_op=',"operator_listed":false'
  df_s_kerberos=$(printf '{"k5login":{"present":false,"mode":null,"owner_ok":null,"principals_count":0,"malformed":0,"duplicates":0%s},"keytab":{"dir":%s,"expected":%s,"present":false,"files":[]},"ccache":{"default":null,"shared_present":null,"shared_has_person":null,"private_count":0,"stale_count":0}}' \
    "$_df_cn_op" "$(df_jsn "${MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR:-$df_h/.krb5}")" "$(df_jsn "$df_account.keytab")")
  df_s_ssh='{"dir_ok":null,"dir_mode":null,"config_ok":null,"config_mode":null,"config_managed":false,"config_parse_ok":null,"keys":0,"keys_perms_bad":0,"expectations":{"checked":0,"failed":0,"failures":[]},"selector":{"present":false,"config":null,"ok":null},"dir_present":false,"config_present":false,"detail":null}'
  df_collect_git
  df_collect_vault
  df_collect_secrets
  df_issue_raw=$_df_cn_keep
  df_status_finish
  df_s_exit=4
}

# df_status_finish: merge the issues and set the exit code (1 with a warning or an error).
df_status_finish() {
  df_issues_finish
  df_s_exit=0
  [ $((df_n_err + df_n_warn)) -eq 0 ] || df_s_exit=1
}

df_status_json() {
  printf '{"schema":"mu2edaq-dotfiles/status/1","collected_at":%s,"host":%s,"short":%s,"account":%s,"uid":%s,"home":%s,' \
    "$(df_json_str "$df_s_collected")" "$(df_jsn "$df_s_fqdn")" "$(df_jsn "$df_short")" "$(df_jsn "$df_account")" \
    "$(df_jnum "$df_uid")" "$(df_json_str "$df_h")"
  printf '"home_stat":%s,"home_id":%s,"installed":%s,"version":%s,"commit":%s,"release_id":%s,"installed_at":%s,' \
    "$df_s_home_stat" "$df_s_home_id" "$(df_jbool "$df_s_installed")" "$(df_jsn "${df_iv_VERSION:-}")" \
    "$(df_jsn "${df_iv_COMMIT:-}")" "$(df_jsn "${df_iv_RELEASE_ID:-}")" "$(df_jsn "${df_iv_INSTALLED_AT:-}")"
  printf '"installed_by":%s,"host_class":%s,"stub_api":%s,"safe_mode":%s,"integrity":%s,"legacy":%s,' \
    "$(df_jsn "${df_iv_INSTALLED_BY:-}")" "$(df_jsn "$df_s_class")" "$(df_jsn "${df_iv_STUB_API:-}")" \
    "$df_s_safe" "$df_s_integrity" "$df_s_legacy"
  printf '"clone":%s,"update":%s,"lock":%s,"backups":%s,"trust":%s,"packages":%s,"shells":%s,' \
    "$df_s_clone" "$df_s_update" "$df_s_lock" "$df_s_backups" "$df_s_trust" "$df_s_packages" "$df_s_shells"
  printf '"kerberos":%s,"ssh":%s,"git":%s,"vault":%s,"secrets_scan":%s,"issues":[%s],"exit_code":%s}\n' \
    "$df_s_kerberos" "$df_s_ssh" "$df_s_git" "$df_s_vault" "$df_s_secrets" "$df_issues" "$df_s_exit"
}

df_status_text() {
  if [ "${df_home_missing:-0}" = 1 ]; then
    printf 'mu2edaq-dotfiles is not installed for %s@%s: the home directory %s does not exist\n' \
      "$df_account" "$df_short" "$df_h"
    printf '  install, update and repair refuse (exit 4) until the home exists with the right owner\n'
    return 0
  fi
  if [ "${df_home_noenter:-0}" = 1 ]; then
    printf 'mu2edaq-dotfiles cannot look into the home of %s@%s: the account cannot enter %s\n' \
      "$df_account" "$df_short" "$df_h"
    printf '%s' "$df_issue_lines" | awk -F '\t' '{ printf "  %-5s %s: %s\n", $1, $2, $3 }'
    printf '  install, update and repair refuse (exit 4) until the home is the account'"'"'s\n'
    return 0
  fi
  if [ "$df_s_installed" = 1 ]; then
    printf 'mu2edaq-dotfiles %s (release %s) for %s@%s, installed %s by %s\n' "$df_iv_VERSION" \
      "$df_iv_RELEASE_ID" "$df_account" "$df_short" "$df_iv_INSTALLED_AT" "$df_iv_INSTALLED_BY"
  else
    printf 'mu2edaq-dotfiles is not installed for %s@%s (home %s)\n' "$df_account" "$df_short" "$df_h"
  fi
  [ -z "$df_s_safe_reason" ] || printf '  SAFE MODE: %s\n' "$df_s_safe_reason"
  printf '  integrity: %s%s\n' "$df_s_int_status" "$([ -n "$df_int_findings" ] && printf ', %s finding(s)' "$(printf '%s\n' "$df_int_findings" | wc -l | tr -d ' ')")"
  if [ -n "$df_issue_lines" ]; then
    printf '%s' "$df_issue_lines" | awk -F '\t' '{ printf "  %-5s %s: %s\n", $1, $2, $3 }'
  else
    printf '  no issues\n'
  fi
}

# ---------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------
df_cmd_status() {
  df_action='status'
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_tmp_make
  trap 'df_cleanup' EXIT
  df_hash_tool || :
  if [ "${df_home_missing:-0}" = 1 ] || [ "${df_home_noenter:-0}" = 1 ]; then
    df_status_collect_unusable
  else
    df_status_collect
  fi
  if [ "$df_json" = 1 ]; then
    df_status_json >&3
  else
    df_status_text >&3
  fi
  exit "$df_s_exit"
}

df_cmd_verify() {
  df_action='verify'
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_tmp_make
  trap 'df_cleanup' EXIT
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  df_current_state
  _df_cv_rc=0
  if [ "$df_cur_ok" != 1 ] && [ "$df_cur_dangling" = 0 ] && [ -z "$df_cur_dir" ]; then
    df_int_state=not-installed
    df_int_findings=
    _df_cv_rc=4
  else
    df_integrity_scan "$df_h" "$df_cur_dir" || :
    if [ "$df_int_state" != ok ] || [ -n "$df_int_findings" ]; then _df_cv_rc=1; fi
  fi
  if [ "$df_json" = 1 ]; then
    printf '{"schema":"mu2edaq-dotfiles/verify/1","home":%s,"release_id":%s,"state":%s,"clean":%s,"modified":%s,"missing":%s,"unexpected":%s,"exit_code":%s}\n' \
      "$(df_json_str "$df_h")" "$(df_jsn "$df_cur_id")" "$(df_json_str "$df_int_state")" \
      "$(df_jbool "$([ "$_df_cv_rc" = 0 ] && echo 1)")" \
      "$(df_jarr "$(printf '%s' "$df_int_findings" | awk '$1 == "modified" { print $2 }')")" \
      "$(df_jarr "$(printf '%s' "$df_int_findings" | awk '$1 == "missing" { print $2 }')")" \
      "$(df_jarr "$(printf '%s' "$df_int_findings" | awk '$1 == "unexpected" { print $2 }')")" "$_df_cv_rc" >&3
  else
    case $df_int_state in
      not-installed) printf 'not installed in %s\n' "$df_h" >&2 ;;
      ok) [ -n "$df_int_findings" ] && printf '%s\n' "$df_int_findings" >&3 ;;
      *) printf '%s: run mu2edaq-dotfiles repair\n' "$df_int_state" >&3 ;;
    esac
  fi
  exit "$_df_cv_rc"
}

df_cmd_diff() {
  df_action='diff'
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_tmp_make
  trap 'df_cleanup' EXIT
  df_hash_tool || df_die 4 "neither sha256sum nor shasum is available"
  df_current_state
  [ "$df_cur_ok" = 1 ] || df_die 4 "not installed (or current is broken): nothing to compare"
  df_integrity_scan "$df_h" "$df_cur_dir" || df_die 1 "MANIFEST: $df_int_state (run repair)"
  _df_cd_want=
  if [ -n "${opt_path:-}" ]; then
    _df_cd_want=${opt_path#"$df_h"/}
    # shellcheck disable=SC2088  # a literal "~/" typed by the user
    case $_df_cd_want in '~/'*) _df_cd_want=${_df_cd_want#??} ;; esac
  fi
  _df_cd_rc=0
  for _df_cd_l in $(printf '%s' "$df_int_findings" | awk '{ print $1 ":" $2 }'); do
    _df_cd_k=${_df_cd_l%%:*}
    _df_cd_p=${_df_cd_l#*:}
    [ -z "$_df_cd_want" ] || [ "$_df_cd_p" = "$_df_cd_want" ] || continue
    _df_cd_rc=1
    _df_cd_ref=
    for _df_cd_s in $df_stub_map; do
      [ "${_df_cd_s#*:}" = "$_df_cd_p" ] && _df_cd_ref=$df_cur_dir/home/${_df_cd_s%%:*}
    done
    case $_df_cd_k in
      unexpected) printf 'unexpected file: ~/%s\n' "$_df_cd_p" >&3 ;;
      missing) printf 'missing: ~/%s\n' "$_df_cd_p" >&3 ;;
      modified)
        if [ -n "$_df_cd_ref" ] && [ -f "$_df_cd_ref" ]; then
          diff -u "$_df_cd_ref" "$df_h/$_df_cd_p" >&3 2>&1 || :
        else
          printf 'modified: ~/%s (no reference copy; repair reinstalls the release)\n' "$_df_cd_p" >&3
        fi
        ;;
    esac
  done
  exit "$_df_cd_rc"
}

# df_pinned_key_expiry: notes (one line each, newline-terminated) for every pinned release key
# whose primary key or a signing subkey expires within 30 days or has expired (DESIGN B.15:
# "doctor warns 30 days ahead"): after that day a release signed by it is rejected
# (expired-key) and updates stop with a SECURITY notice at every login, unless a release with
# the refreshed key was installed before. The armored keys of state/trust-pinned (else the
# installed release's trust/) are read with gpg --show-keys in a throwaway GNUPGHOME: nothing is
# imported, the account's keyring is not touched.
df_pinned_key_expiry() {
  _df_pk_fpr=$df_state/trust-pinned/signers.fpr
  [ -r "$_df_pk_fpr" ] || return 0
  _df_pk_asc=
  for _df_pk_f in "$df_state/trust-pinned/release-signers.asc" "$df_cur/trust/release-signers.asc"; do
    if [ -r "$_df_pk_f" ]; then
      _df_pk_asc=$_df_pk_f
      break
    fi
  done
  if [ -z "$_df_pk_asc" ] || ! command -v gpg >/dev/null 2>&1; then return 0; fi
  _df_pk_home=${df_tmp:-${TMPDIR:-/tmp}}/gnupg-show.$$
  mkdir -p "$_df_pk_home" && chmod 700 "$_df_pk_home" || return 0
  _df_pk_now=$(df_now) || return 0
  df_timeout 20 env GNUPGHOME="$_df_pk_home" gpg --batch --no-tty --no-autostart --with-colons \
    --show-keys "$_df_pk_asc" </dev/null 2>/dev/null 3>&- |
    awk -F: -v now="$_df_pk_now" -v pinned="$(df_fpr_list "$_df_pk_fpr" | tr '\n' ' ')" '
      BEGIN { n = split(pinned, p, " "); for (i = 1; i <= n; i++) pin[p[i]] = 1 }
      $1 == "pub" { ex = $7; want = 1; cur = ""; next }
      $1 == "fpr" && want { cur = $10; want = 0; if (ex != "") e[cur] = ex; next }
      $1 == "sub" && cur != "" && $12 ~ /s/ && $7 != "" { if (!(cur in e) || $7 < e[cur]) e[cur] = $7 }
      END {
        for (f in e) {
          if (!(f in pin)) continue
          d = int((e[f] - now) / 86400)
          if (e[f] <= now) printf "pinned release key %s has EXPIRED: releases it signed are rejected (expired-key); install a release with the refreshed key (mu2edaq-dotfiles install --trust-fingerprint, DESIGN B.15)\n", f
          else if (d <= 30) printf "pinned release key %s expires in %d day(s): install a release that ships the refreshed key before then\n", f, d
        }
      }'
  rm -rf "$_df_pk_home"
}

# doctor: status (no network unless --vault) plus diagnostics for people at a terminal.
df_cmd_doctor() {
  df_action='doctor'
  df_load_config >/dev/null 2>&1 || :
  df_setup_identity
  df_tmp_make
  trap 'df_cleanup' EXIT
  df_hash_tool || :
  [ "${opt_vault:-0}" = 1 ] || df_no_network=1
  df_status_collect
  _df_dd_notes=
  # dotfiles.env lines that the login shells ignore (INTERFACES 9.6, A0 hand-off 1.5).
  if [ -r "$df_mu/dotfiles.env" ]; then
    _df_dd_n=0
    while IFS= read -r _df_dd_l || [ -n "$_df_dd_l" ]; do
      _df_dd_n=$((_df_dd_n + 1))
      case $_df_dd_l in '' | '#'*) continue ;; esac
      _df_dd_ok=0
      case $_df_dd_l in
        MU2EDAQ_DOTFILES_DISABLE=*) ;;
        MU2EDAQ_DOTFILES_?*=*)
          _df_dd_k=${_df_dd_l%%=*}
          _df_dd_v=${_df_dd_l#*=}
          _df_dd_v=${_df_dd_v%%#*}
          case $_df_dd_k in *[!A-Z0-9_]*) ;; *)
            _df_dd_v=$(printf '%s' "$_df_dd_v" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
            case $_df_dd_v in *[!A-Za-z0-9\ _./:@%+=,~-]*) ;; *) _df_dd_ok=1 ;; esac
            ;;
          esac
          ;;
      esac
      [ "$_df_dd_ok" = 1 ] || _df_dd_notes=$_df_dd_notes"dotfiles.env line $_df_dd_n is ignored by the login shells"$df_nl
    done <"$df_mu/dotfiles.env"
  fi
  for _df_dd_f in "$df_h"/bin/get_krb_* "$df_h/bin/set_git_env.sh"; do
    [ -e "$_df_dd_f" ] && _df_dd_notes=$_df_dd_notes"legacy helper ${_df_dd_f#"$df_h"/} (retired by shifter-tools v2.0.0)"$df_nl
  done
  [ -f "$df_h/.config/gh/hosts.yml" ] &&
    _df_dd_notes=$_df_dd_notes"~/.config/gh/hosts.yml is shared by every person using this account"$df_nl
  [ -x "$df_rt/libexec/mu2edaq-tail" ] || [ "$df_s_installed" = 0 ] ||
    _df_dd_notes=$_df_dd_notes"libexec/mu2edaq-tail is missing from the running tree"$df_nl
  _df_dd_x=$(df_pinned_key_expiry)
  [ -z "$_df_dd_x" ] || _df_dd_notes=$_df_dd_notes$_df_dd_x$df_nl
  # Local drop-ins that turn on errexit or nounset, or use ${VAR?}: the driver turns the options
  # off again only after the file returns, so a failure inside that same file is not contained
  # (bash ends the command list that sourced ~/.bashrc on a nounset error; dash exits on an
  # errexit failure inside a dot script; INTERFACES 4, contract 1.4).
  for _df_dd_f in "$df_mu"/local/env.sh "$df_mu"/local/env.bash "$df_mu"/local/interactive.sh \
    "$df_mu"/local/interactive.bash "$df_mu"/local/logout.sh "$df_mu"/local/functions.d/*.sh \
    "$df_mu"/local/functions.d/*.bash; do
    if [ ! -f "$_df_dd_f" ] || [ ! -r "$_df_dd_f" ]; then continue; fi
    _df_dd_x=$(grep -n -E '^[^#]*(\<set[[:space:]]+-[A-Za-z]*[eu]|\<set[[:space:]]+-o[[:space:]]+(errexit|nounset)|\$\{[A-Za-z_][A-Za-z0-9_]*:?\?)' \
      "$_df_dd_f" 2>/dev/null | cut -d: -f1 | tr '\n' ' ') || _df_dd_x=
    [ -z "$_df_dd_x" ] ||
      _df_dd_notes=$_df_dd_notes"${_df_dd_f#"$df_h"/} (line ${_df_dd_x% }) turns on set -e/-u or uses \${VAR?}: a failure inside it can end a script or shell that sources ~/.bashrc or ~/.profile (not contained by the login driver)"$df_nl
  done
  # Expired or empty private Kerberos caches (found by the kerberos section); --clean-caches
  # removes the ones the account owns.
  _df_dd_cleaned=0
  if [ "${opt_clean_caches:-0}" = 1 ]; then
    _df_dd_rest=$df_s_stale
    while [ -n "$_df_dd_rest" ]; do
      _df_dd_c=${_df_dd_rest%%"$df_nl"*}
      _df_dd_rest=${_df_dd_rest#*"$df_nl"}
      _df_dd_um=$(df_stat_um "$_df_dd_c") || _df_dd_um=
      if [ "${_df_dd_um%% *}" = "$df_uid" ] && rm -f "$_df_dd_c"; then
        _df_dd_cleaned=$((_df_dd_cleaned + 1))
      fi
    done
    if [ "$df_s_stale_n" -gt "$_df_dd_cleaned" ]; then
      df_issue W_STALE_CACHES warn "$((df_s_stale_n - _df_dd_cleaned)) expired or empty private Kerberos cache(s) left (not owned by the account)"
    fi
  fi
  # This shell itself on the shared cache.
  case ${KRB5CCNAME:-} in
    '' | "FILE:/tmp/krb5cc_${df_uid:-x}" | "/tmp/krb5cc_${df_uid:-x}")
      if [ -t 0 ]; then df_issue W_CCACHE_SHARED warn "this shell uses the shared cache"; fi
      ;;
  esac
  df_status_finish
  # --timing: one interactive bash with per-fragment tracing; Kerberos, prompts and the
  # update check are switched off so the run has no side effects.
  _df_dd_timing=
  if [ "${opt_timing:-0}" = 1 ]; then
    if command -v bash >/dev/null 2>&1 && [ -r "$df_h/.bashrc" ]; then
      _df_dd_timing=$(df_timeout 30 env MU2EDAQ_DOTFILES_TRACE=1 MU2EDAQ_DOTFILES_KRB=off \
        MU2EDAQ_DOTFILES_UPDATE_MODE=off MU2EDAQ_DOTFILES_VAULT_LOGIN=off MU2EDAQ_DOTFILES_NO_PROMPT=1 \
        MU2EDAQ_DOTFILES_NO_NETWORK=1 bash -i -c 'exit 0' </dev/null 2>&1 >/dev/null 3>&- |
        grep 'mu2edaq-dotfiles: trace' | sed 's/^mu2edaq-dotfiles: trace *//') || :
    else
      _df_dd_notes=$_df_dd_notes"--timing needs bash and ~/.bashrc"$df_nl
    fi
  fi
  if [ "$df_json" = 1 ]; then
    printf '{"schema":"mu2edaq-dotfiles/doctor/1","home":%s,"installed":%s,"version":%s,"issues":[%s],"notes":%s,"caches":{"expired":%s,"cleaned":%s},"timing":%s,"exit_code":%s}\n' \
      "$(df_json_str "$df_h")" "$(df_jbool "$df_s_installed")" "$(df_jsn "${df_iv_VERSION:-}")" "$df_issues" \
      "$(df_jarr "$_df_dd_notes")" "$df_s_stale_n" "$_df_dd_cleaned" "$(df_jarr "$_df_dd_timing")" "$df_s_exit" >&3
  else
    {
      df_status_text
      [ -z "$_df_dd_notes" ] || printf '%s' "$_df_dd_notes" | sed 's/^/  note: /'
      [ "${opt_clean_caches:-0}" != 1 ] || printf '  removed %s expired private Kerberos cache(s)\n' "$_df_dd_cleaned"
      [ -z "$_df_dd_timing" ] || printf '%s\n' "$_df_dd_timing" | sed 's/^/  trace: /'
      printf "Recovery: ssh -t ACCOUNT@HOST 'exec /usr/bin/env MU2EDAQ_DOTFILES_DISABLE=1 bash -l'; mu2edaq-dotfiles disable|rollback|repair\n"
    } >&3
  fi
  exit "$df_s_exit"
}
