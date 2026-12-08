# shellcheck shell=sh
# shellcheck disable=SC2034,SC2154,SC2088  # shared df_*/opt_* globals (A4 libs + CLI); messages show a literal ~
# mu2edaq-bootstrap runtime/lib/status.sh: status, verify, diff and doctor of mu2edaq-dotfiles
# (stream A4).
#
# Sourced by runtime/bin/mu2edaq-dotfiles after lib/common.sh and lib/install.sh; never by a
# login shell. Contract: docs/INTERFACES.md sections 8, 9.1 (integrity), 9.3 (state files) and
# 9.4 (status --json, schema mu2edaq-dotfiles/status/1).
#
# status is READ-ONLY on the home: it never creates, writes or locks anything there. It runs
# against a never-installed home from a staged tree (14.3 "status" payload). Commands it runs:
# git with GIT_OPTIONAL_LOCKS=0 (no index refresh), ssh -G, klist -k/-s, "<tool> --version" with
# a throwaway GNUPGHOME and PYTHONDONTWRITEBYTECODE=1, the packages' read-only status_cmd, and,
# unless --no-network, one "git ls-remote" and one Vault health request (both bounded).
#
# Issue codes and severities are those of DESIGN C.2; every issue is
# {"code","severity","detail","hint"} and never contains a principal or a secret value.

# ---------------------------------------------------------------------------------------------
# Integrity (INTERFACES 9.1): shared by install (no-op check), verify, repair and status.
# ---------------------------------------------------------------------------------------------
df_scanned_dirs='sh.d csh.d functions.d host.d account.d init lib libexec bin'

# df_integrity_scan HOME RELEASE_DIR: set df_int_state (ok | not-installed | manifest-missing |
# manifest-corrupt) and df_int_findings, lines "<missing|modified|unexpected> <path>" sorted by
# path. Status 0 only when the MANIFEST could be checked (findings may still exist).
df_integrity_scan() {
  df_int_state=ok
  df_int_findings=
  _df_is_h=$1
  _df_is_r=$2
  if [ -z "$_df_is_r" ] || [ ! -d "$_df_is_r" ]; then
    df_int_state=not-installed
    return 1
  fi
  _df_is_m=$_df_is_r/MANIFEST
  if [ ! -f "$_df_is_m" ]; then
    df_int_state=manifest-missing
    return 1
  fi
  if ! LC_ALL=C awk '$0 !~ /^[0-9a-f]{64}  [A-Za-z0-9._\/@+-]+$/ { bad = 1; exit } END { exit bad }' \
    "$_df_is_m" 2>/dev/null; then
    df_int_state=manifest-corrupt
    return 1
  fi
  if [ -r "$_df_is_r/INSTALLED.json" ]; then
    _df_is_want=$(sed -n 's/.*"manifest_sha256"[[:space:]]*:[[:space:]]*"\([0-9a-f]\{64\}\)".*/\1/p' \
      "$_df_is_r/INSTALLED.json" | head -n 1)
    if [ -n "$_df_is_want" ] && [ "$_df_is_want" != "$(df_sha256 "$_df_is_m")" ]; then
      df_int_state=manifest-corrupt
      return 1
    fi
  fi
  _df_is_t=${df_tmp:-${TMPDIR:-/tmp}}
  _df_is_list=$_df_is_t/int.list.$$
  _df_is_sums=$_df_is_t/int.sums.$$
  awk '{ print $2 }' "$_df_is_m" >"$_df_is_list"
  [ -n "${df_hasher:-}" ] || df_hash_tool || return 1
  df_hash_list "$_df_is_h" "$_df_is_list" >"$_df_is_sums"
  _df_is_pre=.mu2edaq/releases/${_df_is_r##*/}
  for _df_is_sub in $df_scanned_dirs; do
    [ -d "$_df_is_r/$_df_is_sub" ] || continue
    (cd "$_df_is_r" && find "$_df_is_sub" -type f) 2>/dev/null | sed "s|^|$_df_is_pre/|"
  done >"$_df_is_list.scan"
  df_int_findings=$(
    {
      LC_ALL=C awk 'FILENAME == ARGV[1] { got[$2] = $1; next }
        FILENAME == ARGV[2] { listed[$2] = 1; if (!($2 in got)) print $2 "\tmissing"; else if (got[$2] != $1) print $2 "\tmodified"; next }
        { if (!($0 in listed)) print $0 "\tunexpected" }' "$_df_is_sums" "$_df_is_m" "$_df_is_list.scan"
      if [ -e "$_df_is_h/.tcshrc" ] || [ -L "$_df_is_h/.tcshrc" ]; then printf '.tcshrc\tunexpected\n'; fi
    } | LC_ALL=C sort | awk -F '\t' '{ print $2 " " $1 }'
  )
  rm -f "$_df_is_list" "$_df_is_sums" "$_df_is_list.scan"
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
    E_LOCK_STALE) echo "a previous install was interrupted: mu2edaq-dotfiles repair" ;;
    E_TOOL_BROKEN) echo "reinstall the tool (mu2edaq-dotfiles install --packages-only)" ;;
    E_TRUST) echo "the installed release's signer is not pinned: reinstall with --trust-fingerprint" ;;
    W_NOT_INSTALLED) echo "mu2edaq-dotfiles install --version vX.Y.Z (or mu2edaq-dotfiles-deploy)" ;;
    W_UPDATE_AVAILABLE) echo "mu2edaq-dotfiles update" ;;
    W_DRIFT) echo "mu2edaq-dotfiles diff, then repair; local changes belong in ~/.mu2edaq/local/" ;;
    W_LEGACY_BLOCK) echo "install adopts the block into ~/.mu2edaq/local/env.sh" ;;
    W_LEGACY_FILES) echo "review the listed files; install backs them up" ;;
    W_KEYTAB_MISSING) echo "restore the group keytab into ~/.krb5 (or from Vault)" ;;
    W_KEYTAB_PERMS) echo "chmod 600 the keytab" ;;
    W_KEYTAB_PRINCIPAL_UNKNOWN) echo "check the keytab against config/kerberos-principals.yaml" ;;
    W_K5LOGIN_MISSING) echo "restore ~/.k5login (people log in with it)" ;;
    W_K5LOGIN_PERMS) echo "chmod 644 ~/.k5login and make the account its owner" ;;
    W_K5LOGIN_MALFORMED) echo "fix the malformed ~/.k5login lines (principal@REALM per line)" ;;
    W_SSH_PERMS) echo "chmod 700 ~/.ssh; chmod 600 ~/.ssh/config" ;;
    W_SSH_CONFIG_PARSE) echo "ssh -G reports errors: mu2edaq-dotfiles repair, check ~/.ssh/config.local" ;;
    W_SSH_EXPECTATION) echo "ssh -G differs from config/ssh-expectations.yaml" ;;
    W_SSH_SELECTOR) echo "mu2edaq-dotfiles install --packages-only (mu2edaq-cluster-tools)" ;;
    W_TOOL_MISSING) echo "install the tool, or mu2edaq-dotfiles install --packages-only" ;;
    W_SECRET_IN_DOTFILE) echo "move the export into ~/.mu2edaq/secrets.env (install does this)" ;;
    W_SHARED_VAULT_TOKEN) echo "remove ~/.vault-token: tokens belong in the shell environment" ;;
    W_VAULT_UNREACHABLE) echo "check the Vault address and the network" ;;
    W_UPDATE_CHECK_FAILING) echo "check the network to GitHub; mu2edaq-dotfiles doctor" ;;
    W_BACKUPS_LARGE) echo "prune old directories in ~/.mu2edaq/backups/" ;;
    W_HOME_ID_CONFLICT) echo "state/home-id was copied from another home: remove it and reinstall" ;;
    W_CCACHE_SHARED) echo "the shell uses the shared Kerberos cache" ;;
    W_STALE_CACHES) echo "mu2edaq-dotfiles doctor --clean-caches" ;;
    W_DISABLED) echo "mu2edaq-dotfiles enable (or enable --host)" ;;
    W_TCSHRC_SHADOW) echo "move ~/.tcshrc into ~/.mu2edaq/local/ (tcsh reads it instead of ~/.cshrc)" ;;
    I_K5LOGIN_OPERATOR_ABSENT) echo "the operator's principal is not in ~/.k5login" ;;
    *) echo "" ;;
  esac
}

# df_issue CODE SEVERITY DETAIL: append one issue (df_issues: JSON objects joined by commas).
df_issue() {
  df_issues=$df_issues${df_issues:+,}$(printf '{"code":%s,"severity":%s,"detail":%s,"hint":%s}' \
    "$(df_json_str "$1")" "$(df_json_str "$2")" "$(df_json_str "$3")" "$(df_json_str "$(df_issue_hint "$1")")")
  df_issue_lines=$df_issue_lines$2$df_tab$1$df_tab$3$df_nl
  case $2 in
    error) df_n_err=$((df_n_err + 1)) ;;
    warn) df_n_warn=$((df_n_warn + 1)) ;;
  esac
}

# ---------------------------------------------------------------------------------------------
# Collectors (each sets one JSON fragment df_s_<field>)
# ---------------------------------------------------------------------------------------------
# df_stat_um PATH: "uid mode" (mode 3-4 octal digits) through GNU or BSD stat.
df_stat_um() {
  stat -c '%u %a' "$1" 2>/dev/null || stat -f '%u %Lp' "$1" 2>/dev/null
}

df_mode4() {
  case ${#1} in
    3) printf '0%s\n' "$1" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

df_collect_home() {
  _df_ch_um=$(df_stat_um "$df_h") || _df_ch_um=
  _df_ch_uid=${_df_ch_um%% *}
  _df_ch_mode=${_df_ch_um#* }
  [ -n "$_df_ch_um" ] || {
    _df_ch_uid=
    _df_ch_mode=
  }
  _df_ch_own=0
  [ -n "$_df_ch_uid" ] && [ "$_df_ch_uid" = "$df_uid" ] && _df_ch_own=1
  _df_ch_w=0
  [ -w "$df_h" ] && _df_ch_w=1
  df_s_home_stat=$(printf '{"exists":true,"owner_uid":%s,"owner_ok":%s,"mode":%s,"writable":%s,"inode":%s}' \
    "$(df_jnum "$_df_ch_uid")" "$(df_jbool "$_df_ch_own")" "$(df_jsn "$(df_mode4 "$_df_ch_mode")")" \
    "$(df_jbool "$_df_ch_w")" "$(df_jnum "$(df_home_inode)")")
  [ "$_df_ch_own" = 1 ] || [ -z "$_df_ch_uid" ] ||
    df_issue E_HOME_NOT_OWNED error "home owner uid $_df_ch_uid is not the account's uid ${df_uid:-?}"
  [ "$_df_ch_w" = 1 ] || df_issue E_HOME_NOT_WRITABLE error "the home is not writable"
  # home-id
  df_s_home_id=null
  if [ -r "$df_state/home-id" ]; then
    _df_ch_u=$(df_marker_get "$df_state/home-id" uuid) || _df_ch_u=
    _df_ch_ho=$(df_marker_get "$df_state/home-id" host) || _df_ch_ho=
    _df_ch_p=$(df_marker_get "$df_state/home-id" path) || _df_ch_p=
    _df_ch_i=$(df_marker_get "$df_state/home-id" inode) || _df_ch_i=
    _df_ch_c=$(df_marker_get "$df_state/home-id" created) || _df_ch_c=
    _df_ch_valid=0
    [ "$_df_ch_p" = "$df_h" ] && [ "$_df_ch_i" = "$(df_home_inode)" ] && _df_ch_valid=1
    df_s_home_id=$(printf '{"uuid":%s,"host":%s,"path":%s,"inode":%s,"created":%s,"valid":%s}' \
      "$(df_jsn "$_df_ch_u")" "$(df_jsn "$_df_ch_ho")" "$(df_jsn "$_df_ch_p")" "$(df_jnum "$_df_ch_i")" \
      "$(df_jsn "$_df_ch_c")" "$(df_jbool "$_df_ch_valid")")
    [ "$_df_ch_valid" = 1 ] ||
      df_issue W_HOME_ID_CONFLICT warn "state/home-id names path/inode of another home"
  fi
}

df_collect_installed() {
  df_current_state
  df_s_installed=0
  for _df_ci_k in $df_installed_keys; do eval "df_iv_$_df_ci_k="; done
  if [ "$df_cur_ok" = 1 ]; then
    df_s_installed=1
    df_installed_read "$df_cur_dir/INSTALLED.sh" || :
  fi
  # Generated tables: the installed release's, else this tree's (staged status).
  df_s_gen=$df_rt/generated
  [ -n "${opt_source:-}" ] && [ -d "$opt_source/runtime/generated" ] && df_s_gen=$opt_source/runtime/generated
  [ "$df_cur_ok" = 1 ] && [ -d "$df_cur_dir/generated" ] && df_s_gen=$df_cur_dir/generated
  # safe mode as the stubs would decide it (INTERFACES 3).
  df_s_safe_reason=
  case ${MU2EDAQ_DOTFILES_DISABLE:-} in '' | 0) ;; *) df_s_safe_reason='env' ;; esac
  [ -e "$df_mu/disable" ] && df_s_safe_reason='file'
  [ -e "$df_mu/disable.$df_short" ] && df_s_safe_reason='host-file'
  if [ -z "$df_s_safe_reason" ] && [ ! -r "$df_cur/init/bash.sh" ] && [ ! -r "$df_cur/init/sh.sh" ]; then
    df_s_safe_reason=no-runtime
  fi
  _df_ci_files=
  for _df_ci_f in "$df_mu"/disable "$df_mu"/disable.*; do
    [ -e "$_df_ci_f" ] && _df_ci_files=$_df_ci_files${_df_ci_f#"$df_h"/}$df_nl
  done
  df_s_safe=$(printf '{"active":%s,"reason":%s,"files":%s}' "$(df_jbool "$([ -n "$df_s_safe_reason" ] && echo 1)")" \
    "$(df_jsn "$df_s_safe_reason")" "$(df_jarr "$_df_ci_files")")
  [ -z "$_df_ci_files" ] || df_issue W_DISABLED warn "kill switch present: $(printf '%s' "$_df_ci_files" | tr '\n' ' ')"
  if [ "$df_s_installed" = 0 ]; then
    if [ "$df_cur_dangling" = 1 ] || { [ -n "$df_cur_dir" ] && [ "$df_cur_ok" = 0 ]; }; then
      df_issue E_MANIFEST_CORRUPT error "~/.mu2edaq/current does not lead to a complete release"
    else
      df_issue W_NOT_INSTALLED warn "mu2edaq-dotfiles is not installed in this home"
    fi
  fi
}

df_collect_integrity() {
  _df_cg_checked=0
  df_int_state=not-installed
  df_int_findings=
  if [ "$df_s_installed" = 1 ]; then
    df_integrity_scan "$df_h" "$df_cur_dir" && _df_cg_checked=1
  fi
  _df_cg_mod=$(printf '%s' "$df_int_findings" | awk '$1 == "modified" { print $2 }')
  _df_cg_mis=$(printf '%s' "$df_int_findings" | awk '$1 == "missing" { print $2 }')
  _df_cg_une=$(printf '%s' "$df_int_findings" | awk '$1 == "unexpected" { print $2 }')
  _df_cg_clean=0
  [ "$_df_cg_checked" = 1 ] && [ -z "$df_int_findings" ] && _df_cg_clean=1
  df_s_integrity=$(printf '{"checked":%s,"state":%s,"clean":%s,"modified":%s,"missing":%s,"unexpected":%s}' \
    "$(df_jbool "$_df_cg_checked")" "$(df_json_str "$df_int_state")" "$(df_jbool "$_df_cg_clean")" \
    "$(df_jarr "$_df_cg_mod")" "$(df_jarr "$_df_cg_mis")" "$(df_jarr "$_df_cg_une")")
  case $df_int_state in
    manifest-missing | manifest-corrupt) df_issue E_MANIFEST_CORRUPT error "MANIFEST: $df_int_state" ;;
  esac
  if [ -n "$df_int_findings" ]; then
    _df_cg_n=$(printf '%s\n' "$df_int_findings" | grep -cv '^unexpected \.tcshrc$')
    [ "$_df_cg_n" -eq 0 ] || df_issue W_DRIFT warn "$_df_cg_n managed file(s) differ from the MANIFEST"
  fi
  if [ -e "$df_h/.tcshrc" ] || [ -L "$df_h/.tcshrc" ]; then
    df_issue W_TCSHRC_SHADOW warn "~/.tcshrc exists; tcsh reads it instead of ~/.cshrc"
  fi
}

df_collect_legacy() {
  _df_cl_files=
  _df_cl_blocks=
  for _df_cl_n in $df_legacy_names; do
    _df_cl_f=$df_h/$_df_cl_n
    [ -f "$_df_cl_f" ] || continue
    _df_cl_first=
    IFS= read -r _df_cl_first <"$_df_cl_f" 2>/dev/null || :
    [ "$_df_cl_first" = "$df_stub_header" ] && continue
    _df_cl_c=$(df_legacy_class "$_df_cl_f" "$_df_cl_n" "$df_s_gen")
    _df_cl_sum=$(df_sha256 "$_df_cl_f" 2>/dev/null) || _df_cl_sum=
    _df_cl_src=
    _df_cl_commit=
    _df_cl_date=
    if [ "$_df_cl_c" = pristine ] && [ -n "$_df_cl_sum" ]; then
      _df_cl_row=$(awk -F '\t' -v h="$_df_cl_sum" -v f="$_df_cl_n" '$1 == h && $2 == f { print; exit }' \
        "$df_s_gen/legacy-fingerprints.tsv" 2>/dev/null)
      _df_cl_src=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $3 }')
      _df_cl_commit=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $5 }')
      _df_cl_date=$(printf '%s' "$_df_cl_row" | awk -F '\t' '{ print $6 }')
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
  df_s_legacy=$(printf '{"files":[%s],"controlroom_block":%s,"fingerprints":%s}' "$_df_cl_files" \
    "$(df_jarr "$_df_cl_blocks")" "$(df_jbool "$([ -r "$df_s_gen/legacy-fingerprints.tsv" ] && echo 1)")")
  [ -z "$_df_cl_files" ] || df_issue W_LEGACY_FILES warn "unmanaged legacy login files are present"
  [ -z "$_df_cl_blocks" ] ||
    df_issue W_LEGACY_BLOCK warn "mu2edaq-controlroom block in $(printf '%s' "$_df_cl_blocks" | tr '\n' ' ')"
}

df_collect_clone() {
  _df_co_p=$df_clone_def
  _df_co_present=0
  _df_co_ok=0
  _df_co_head=
  _df_co_tag=
  _df_co_detached=0
  _df_co_dirty=0
  _df_co_origin=
  if [ -e "$_df_co_p" ]; then
    _df_co_present=1
    if command -v git >/dev/null 2>&1 && _df_co_head=$(df_git -C "$_df_co_p" rev-parse -q --verify HEAD 2>/dev/null); then
      _df_co_ok=1
      _df_co_tag=$(df_git -C "$_df_co_p" describe --tags --exact-match HEAD 2>/dev/null) || _df_co_tag=
      df_git -C "$_df_co_p" symbolic-ref -q HEAD >/dev/null 2>&1 || _df_co_detached=1
      [ -z "$(df_git -C "$_df_co_p" status --porcelain --untracked-files=no 2>/dev/null)" ] || _df_co_dirty=1
      _df_co_origin=$(df_git -C "$_df_co_p" config --get remote.origin.url 2>/dev/null) || _df_co_origin=
    else
      df_issue E_CLONE_BROKEN error "~/.mu2edaq/bootstrap exists but is not a usable git clone"
    fi
  fi
  df_s_clone=$(printf '{"path":%s,"present":%s,"ok":%s,"head":%s,"tag":%s,"detached":%s,"dirty":%s,"origin":%s}' \
    "$(df_json_str "$_df_co_p")" "$(df_jbool "$_df_co_present")" "$(df_jbool "$_df_co_ok")" \
    "$(df_jsn "$_df_co_head")" "$(df_jsn "$_df_co_tag")" "$(df_jbool "$_df_co_detached")" \
    "$(df_jbool "$_df_co_dirty")" "$(df_jsn "$_df_co_origin")")
}

df_collect_update() {
  _df_cu_latest=null
  _df_cu_avail=0
  if [ -r "$df_state/latest" ]; then
    read -r _df_cu_st _df_cu_tag _df_cu_obj _df_cu_com _df_cu_ep _df_cu_host _df_cu_rest <"$df_state/latest" || :
    for _df_cu_v in _df_cu_tag _df_cu_obj _df_cu_com _df_cu_host; do
      eval "[ \"\${$_df_cu_v:-}\" = - ] && $_df_cu_v="
    done
    _df_cu_latest=$(printf '{"status":%s,"tag":%s,"tagobj":%s,"commit":%s,"checked_epoch":%s,"checking_host":%s}' \
      "$(df_jsn "${_df_cu_st:-}")" "$(df_jsn "${_df_cu_tag:-}")" "$(df_jsn "${_df_cu_obj:-}")" \
      "$(df_jsn "${_df_cu_com:-}")" "$(df_jnum "${_df_cu_ep:-}")" "$(df_jsn "${_df_cu_host:-}")")
    case ${_df_cu_st:-} in
      ok-verified)
        if df_is_strict_vtag "${_df_cu_tag:-}" && df_is_strict_vtag "${df_iv_VERSION:-}" &&
          [ "$(df_vercmp "$_df_cu_tag" "$df_iv_VERSION")" = 1 ]; then
          _df_cu_avail=1
        fi
        ;;
      error:*) df_issue W_UPDATE_CHECK_FAILING warn "last update check: $_df_cu_st" ;;
    esac
  fi
  [ "$_df_cu_avail" = 1 ] && df_issue W_UPDATE_AVAILABLE warn "$_df_cu_tag is available (installed $df_iv_VERSION)"
  _df_cu_snooze=null
  if [ -r "$df_state/update-snooze" ]; then
    read -r _df_cu_stag _df_cu_until _df_cu_who _df_cu_rest <"$df_state/update-snooze" || :
    _df_cu_snooze=$(printf '{"tag":%s,"until_epoch":%s,"by":%s}' "$(df_jsn "${_df_cu_stag:-}")" \
      "$(df_jnum "${_df_cu_until:-}")" "$(df_jsn "${_df_cu_who:-}")")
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
  df_s_update=$(printf '{"mode":%s,"remote":%s,"latest":%s,"available":%s,"snooze":%s,"remote_checked":%s,"remote_latest":%s}' \
    "$(df_jsn "${MU2EDAQ_DOTFILES_UPDATE_MODE:-}")" "$(df_jsn "${MU2EDAQ_DOTFILES_UPDATE_REMOTE:-}")" \
    "$_df_cu_latest" "$(df_jbool "$_df_cu_avail")" "$_df_cu_snooze" "$(df_jbool "$_df_cu_rchk")" \
    "$(df_jsn "$_df_cu_remote")")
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
  df_s_lock=$(printf '{"install":%s,"check":%s}' "$_df_ck_i" "$_df_ck_c")
  case $_df_ck_i in *'"state":"stale"'*) df_issue E_LOCK_STALE error "install.lock is stale" ;; esac
}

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
  [ -d "$df_bk" ] && _df_cb_kb=$(du -sk "$df_bk" 2>/dev/null | awk '{ print $1 }')
  df_s_backups=$(printf '{"count":%s,"latest":%s,"legacy_latest":%s,"kbytes":%s}' "$_df_cb_n" \
    "$(df_jsn "$_df_cb_latest")" "$(df_jsn "$_df_cb_leg")" "$(df_jnum "$_df_cb_kb")")
  [ "${_df_cb_kb:-0}" -le 102400 ] || df_issue W_BACKUPS_LARGE warn "~/.mu2edaq/backups holds ${_df_cb_kb} KiB"
}

df_collect_trust() {
  _df_ct_pinned=$(df_fpr_list "$df_state/trust-pinned/signers.fpr")
  _df_ct_rel=
  [ "$df_s_installed" = 1 ] && _df_ct_rel=$(df_fpr_list "$df_cur_dir/trust/signers.fpr")
  _df_ct_sp=null
  if [ -n "${df_iv_SIGNER_FPR:-}" ]; then
    if printf '%s\n' "$_df_ct_pinned" | grep -qx "$df_iv_SIGNER_FPR"; then
      _df_ct_sp=true
    else
      _df_ct_sp=false
      df_issue E_TRUST error "the installed release was signed by a key that is not pinned"
    fi
  fi
  df_s_trust=$(printf '{"pinned_present":%s,"pinned":%s,"release_signers":%s,"signer_fpr":%s,"signer_pinned":%s}' \
    "$(df_jbool "$([ -r "$df_state/trust-pinned/signers.fpr" ] && echo 1)")" "$(df_jarr "$_df_ct_pinned")" \
    "$(df_jarr "$_df_ct_rel")" "$(df_jsn "${df_iv_SIGNER_FPR:-}")" "$_df_ct_sp")
}

df_collect_packages() {
  _df_cp_tools=
  _df_cp_local=$df_h/.local/bin
  _df_cp_selector=0
  if [ -r "$df_s_gen/tools.tsv" ]; then
    while IFS=$df_tab read -r _df_cp_n _df_cp_req _df_cp_min _df_cp_m _df_cp_rest || [ -n "$_df_cp_n" ]; do
      [ -n "$_df_cp_n" ] || continue
      case $_df_cp_n in *[!A-Za-z0-9._+-]*) continue ;; esac
      [ "$_df_cp_min" = - ] && _df_cp_min=
      _df_cp_p=$(df_find_on_path "$_df_cp_n" "$_df_cp_local") || _df_cp_p=
      _df_cp_managed=0
      if [ -z "$_df_cp_p" ] && [ -x "$_df_cp_local/$_df_cp_n" ]; then
        _df_cp_p=$_df_cp_local/$_df_cp_n
        case $(readlink "$_df_cp_p" 2>/dev/null) in "$df_h/.local/opt/"*) _df_cp_managed=1 ;; esac
      fi
      _df_cp_v=
      _df_cp_ok=0
      if [ -n "$_df_cp_p" ]; then
        _df_cp_v=$(df_tool_version "$_df_cp_n" "$_df_cp_p")
        if [ -z "$_df_cp_min" ] || { [ -n "$_df_cp_v" ] && df_version_ge "$_df_cp_v" "$_df_cp_min"; }; then
          _df_cp_ok=1
        fi
      fi
      if [ "$_df_cp_ok" = 0 ] && [ "$_df_cp_req" = 1 ]; then
        if [ "$_df_cp_n" = git ] && [ -z "$_df_cp_p" ]; then
          df_issue E_GIT_MISSING error "git is not installed"
        else
          df_issue W_TOOL_MISSING warn "$_df_cp_n ${_df_cp_p:+${_df_cp_v:-?} < $_df_cp_min}${_df_cp_p:-missing}"
        fi
      fi
      _df_cp_tools=$_df_cp_tools${_df_cp_tools:+,}$(printf '{"name":%s,"required":%s,"min_version":%s,"method":%s,"path":%s,"version":%s,"ok":%s,"managed":%s}' \
        "$(df_json_str "$_df_cp_n")" "$(df_jbool "$_df_cp_req")" "$(df_jsn "$_df_cp_min")" "$(df_jsn "$_df_cp_m")" \
        "$(df_jsn "$_df_cp_p")" "$(df_jsn "$_df_cp_v")" "$(df_jbool "$_df_cp_ok")" "$(df_jbool "$_df_cp_managed")")
    done <"$df_s_gen/tools.tsv"
  fi
  _df_cp_pk=
  if [ -r "$df_s_gen/packages.tsv" ]; then
    while IFS=$df_tab read -r _df_cp_n _df_cp_repo _df_cp_ref _df_cp_i _df_cp_post _df_cp_st || [ -n "$_df_cp_n" ]; do
      [ -n "$_df_cp_n" ] || continue
      case $_df_cp_n in *[!A-Za-z0-9._-]*) continue ;; esac
      _df_cp_dir=$df_mu/packages/$_df_cp_n
      _df_cp_present=0
      _df_cp_head=
      _df_cp_atref=0
      if [ -e "$_df_cp_dir/.git" ] && command -v git >/dev/null 2>&1; then
        _df_cp_present=1
        _df_cp_head=$(df_git -C "$_df_cp_dir" rev-parse -q --verify HEAD 2>/dev/null) || _df_cp_head=
        _df_cp_rc=$(df_git -C "$_df_cp_dir" rev-parse -q --verify "refs/tags/$_df_cp_ref^{commit}" 2>/dev/null) || _df_cp_rc=
        [ -n "$_df_cp_head" ] && [ "$_df_cp_head" = "$_df_cp_rc" ] && _df_cp_atref=1
      fi
      _df_cp_src=null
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
      [ "$_df_cp_n" = mu2edaq-cluster-tools ] && [ "$_df_cp_src" = 0 ] && _df_cp_selector=1
      _df_cp_pk=$_df_cp_pk${_df_cp_pk:+,}$(printf '{"name":%s,"ref":%s,"present":%s,"head":%s,"at_ref":%s,"installed_commit":%s,"status_rc":%s}' \
        "$(df_json_str "$_df_cp_n")" "$(df_jsn "$(printf '%s' "$_df_cp_ref" | sed 's/^-$//')")" \
        "$(df_jbool "$_df_cp_present")" "$(df_jsn "$_df_cp_head")" "$(df_jbool "$_df_cp_atref")" \
        "$(df_jsn "$(df_marker_get "$df_mu/packages/$_df_cp_n.installed" commit 2>/dev/null)")" "$_df_cp_src")
      if [ "$_df_cp_n" = mu2edaq-cluster-tools ] && [ "$_df_cp_selector" = 0 ] && [ "$_df_cp_ref" != - ]; then
        df_issue W_SSH_SELECTOR warn "ssh-selector (mu2edaq-cluster-tools) is not working"
      fi
    done <"$df_s_gen/packages.tsv"
  fi
  df_s_packages=$(printf '{"tools":[%s],"packages":[%s]}' "$_df_cp_tools" "$_df_cp_pk")
}

df_collect_shells() {
  _df_cs_login=
  if command -v getent >/dev/null 2>&1; then
    _df_cs_login=$(getent passwd "$df_account" 2>/dev/null | awk -F: '{ print $7; exit }')
  fi
  _df_cs_valid=1
  case $_df_cs_login in
    */nologin | */false | */true) _df_cs_valid=0 ;;
    '') _df_cs_valid=1 ;;
    *) [ -x "$_df_cs_login" ] || _df_cs_valid=0 ;;
  esac
  [ "$_df_cs_valid" = 1 ] || df_issue E_SHELL_INVALID error "login shell is $_df_cs_login"
  _df_cs_bash=
  _df_cs_tcsh=
  _df_cs_dash=0
  _df_cs_p=$(df_find_on_path bash) && _df_cs_bash=$(df_tool_version bash "$_df_cs_p")
  _df_cs_p=$(df_find_on_path tcsh) && _df_cs_tcsh=$(df_tool_version tcsh "$_df_cs_p")
  df_find_on_path dash >/dev/null && _df_cs_dash=1
  df_s_shells=$(printf '{"login_shell":%s,"login_shell_valid":%s,"bash":%s,"tcsh":%s,"dash":%s}' \
    "$(df_jsn "$_df_cs_login")" "$(df_jbool "$_df_cs_valid")" "$(df_jsn "$_df_cs_bash")" \
    "$(df_jsn "$_df_cs_tcsh")" "$(df_jbool "$_df_cs_dash")")
}

df_collect_kerberos() {
  # .k5login: counts and flags only, never a principal.
  _df_ck_f=$df_h/.k5login
  _df_ck_present=0
  _df_ck_mode=
  _df_ck_own=0
  _df_ck_count=0
  _df_ck_bad=0
  _df_ck_dup=0
  _df_ck_op=null
  _df_ck_group=0
  [ -r "$df_s_gen/accounts.tsv" ] && awk -F '\t' -v a="$df_account" '$1 == a { f = 1 } END { exit !f }' \
    "$df_s_gen/accounts.tsv" && _df_ck_group=1
  if [ -f "$_df_ck_f" ]; then
    _df_ck_present=1
    _df_ck_um=$(df_stat_um "$_df_ck_f") || _df_ck_um=
    _df_ck_mode=$(df_mode4 "${_df_ck_um#* }")
    [ "${_df_ck_um%% *}" = "$df_uid" ] && _df_ck_own=1
    _df_ck_count=$(grep -cv '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null) || _df_ck_count=0
    _df_ck_bad=$(grep -v '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null |
      grep -cv '^[^[:space:]@]\{1,\}@[A-Z0-9][A-Z0-9.-]*$') || _df_ck_bad=0
    _df_ck_dup=$(grep -v '^[[:space:]]*\(#.*\)\{0,1\}$' "$_df_ck_f" 2>/dev/null | LC_ALL=C sort | uniq -d | wc -l | tr -d ' ')
    if [ -n "${opt_operator:-}" ]; then
      if grep -qxF "$opt_operator" "$_df_ck_f" 2>/dev/null; then _df_ck_op=true; else
        _df_ck_op=false
        df_issue I_K5LOGIN_OPERATOR_ABSENT info "the operator principal is not listed"
      fi
    fi
    case $_df_ck_mode in *[2367][0-7] | *[0-7][2367]) df_issue W_K5LOGIN_PERMS warn ".k5login mode $_df_ck_mode" ;; esac
    [ "$_df_ck_own" = 1 ] || df_issue W_K5LOGIN_PERMS warn ".k5login is not owned by the account"
    [ "$_df_ck_bad" -eq 0 ] || df_issue W_K5LOGIN_MALFORMED warn "$_df_ck_bad malformed .k5login line(s)"
  elif [ "$_df_ck_group" = 1 ]; then
    df_issue W_K5LOGIN_MISSING warn "~/.k5login is missing"
  fi
  _df_ck_k5=$(printf '{"present":%s,"mode":%s,"owner_ok":%s,"principals_count":%s,"malformed":%s,"duplicates":%s' \
    "$(df_jbool "$_df_ck_present")" "$(df_jsn "$_df_ck_mode")" "$(df_jbool "$_df_ck_own")" "${_df_ck_count:-0}" \
    "${_df_ck_bad:-0}" "${_df_ck_dup:-0}")
  [ -n "${opt_operator:-}" ] && _df_ck_k5="$_df_ck_k5,\"operator_listed\":$_df_ck_op"
  _df_ck_k5="$_df_ck_k5}"
  # Keytabs: group service principals only.
  _df_ck_dir=${MU2EDAQ_DOTFILES_KRB_KEYTAB_DIR:-$df_h/.krb5}
  _df_ck_realm=${MU2EDAQ_DOTFILES_KRB_REALM:-FNAL.GOV}
  _df_ck_kts=
  _df_ck_nkt=0
  for _df_ck_kt in "$_df_ck_dir"/*.keytab; do
    [ -f "$_df_ck_kt" ] || continue
    _df_ck_nkt=$((_df_ck_nkt + 1))
    _df_ck_um=$(df_stat_um "$_df_ck_kt") || _df_ck_um=
    _df_ck_km=$(df_mode4 "${_df_ck_um#* }")
    _df_ck_mok=1
    case $_df_ck_km in *[1-7][0-7] | *[0-7][1-7]) _df_ck_mok=0 ;; esac
    [ "$_df_ck_mok" = 1 ] || df_issue W_KEYTAB_PERMS warn "${_df_ck_kt##*/} mode $_df_ck_km"
    _df_ck_pr=
    _df_ck_other=0
    _df_ck_unknown=0
    if command -v klist >/dev/null 2>&1; then
      for _df_ck_p in $(df_timeout 10 klist -k -t "$_df_ck_kt" </dev/null 2>/dev/null |
        awk -v r="@$_df_ck_realm" '{ p = $NF; if (substr(p, length(p) - length(r) + 1) == r) print p }' | LC_ALL=C sort -u); do
        case ${_df_ck_p%@*} in
          */*)
            _df_ck_pr=$_df_ck_pr$_df_ck_p$df_nl
            if [ -r "$df_s_gen/kerberos-principals.txt" ] && ! grep -qxF "$_df_ck_p" "$df_s_gen/kerberos-principals.txt"; then
              _df_ck_unknown=$((_df_ck_unknown + 1))
            fi
            ;;
          *) _df_ck_other=$((_df_ck_other + 1)) ;;
        esac
      done
    fi
    [ "$_df_ck_unknown" -eq 0 ] ||
      df_issue W_KEYTAB_PRINCIPAL_UNKNOWN warn "${_df_ck_kt##*/}: $_df_ck_unknown principal(s) not in kerberos-principals"
    _df_ck_kts=$_df_ck_kts${_df_ck_kts:+,}$(printf '{"name":%s,"mode":%s,"mode_ok":%s,"principals":%s,"other_count":%s}' \
      "$(df_json_str "${_df_ck_kt##*/}")" "$(df_jsn "$_df_ck_km")" "$(df_jbool "$_df_ck_mok")" \
      "$(df_jarr "$_df_ck_pr")" "$_df_ck_other")
  done
  if [ "$_df_ck_nkt" -eq 0 ] && [ "$_df_ck_group" = 1 ]; then
    df_issue W_KEYTAB_MISSING warn "no keytab in $_df_ck_dir"
  fi
  _df_ck_cc=${DF_CCACHE_DIR:-/tmp}
  _df_ck_ours=0
  for _df_ck_c in "$_df_ck_cc"/krb5cc_"${df_uid:-x}"_mu2e_*; do
    [ -f "$_df_ck_c" ] && _df_ck_ours=$((_df_ck_ours + 1))
  done
  df_s_kerberos=$(printf '{"k5login":%s,"keytab":{"dir":%s,"files":[%s]},"realm":%s,"private_caches":%s}' \
    "$_df_ck_k5" "$(df_json_str "$_df_ck_dir")" "$_df_ck_kts" "$(df_json_str "$_df_ck_realm")" "$_df_ck_ours")
}

df_collect_ssh() {
  _df_cs_d=$df_h/.ssh
  _df_cs_dm=
  _df_cs_dok=1
  _df_cs_cfg=$_df_cs_d/config
  _df_cs_cp=0
  _df_cs_cm=
  _df_cs_man=0
  _df_cs_parse=null
  _df_cs_detail=
  _df_cs_keys=0
  if [ -d "$_df_cs_d" ]; then
    _df_cs_um=$(df_stat_um "$_df_cs_d") || _df_cs_um=
    _df_cs_dm=$(df_mode4 "${_df_cs_um#* }")
    case $_df_cs_dm in *[1-7][0-7] | *[0-7][1-7]) _df_cs_dok=0 ;; esac
    [ "$_df_cs_dok" = 1 ] || df_issue W_SSH_PERMS warn "~/.ssh mode $_df_cs_dm"
    for _df_cs_k in "$_df_cs_d"/id_*; do
      [ -f "$_df_cs_k" ] || continue
      case $_df_cs_k in *.pub) continue ;; esac
      _df_cs_keys=$((_df_cs_keys + 1))
    done
  fi
  if [ -f "$_df_cs_cfg" ]; then
    _df_cs_cp=1
    _df_cs_um=$(df_stat_um "$_df_cs_cfg") || _df_cs_um=
    _df_cs_cm=$(df_mode4 "${_df_cs_um#* }")
    case $_df_cs_cm in *[2367][0-7] | *[0-7][2367]) df_issue W_SSH_PERMS warn "~/.ssh/config mode $_df_cs_cm" ;; esac
    _df_cs_first=
    IFS= read -r _df_cs_first <"$_df_cs_cfg" 2>/dev/null || :
    case $_df_cs_first in *'Managed by mu2edaq-bootstrap'*) _df_cs_man=1 ;; esac
    if command -v ssh >/dev/null 2>&1; then
      _df_cs_err=$(df_timeout 15 ssh -G -T -F "$_df_cs_cfg" localhost </dev/null 2>&1 >/dev/null 3>&-) && _df_cs_parse=true ||
        _df_cs_parse=false
      [ -z "$_df_cs_err" ] || _df_cs_parse=false
      if [ "$_df_cs_parse" = false ]; then
        _df_cs_detail=$(printf '%s' "$_df_cs_err" | head -n 1)
        df_issue W_SSH_CONFIG_PARSE warn "ssh -G: ${_df_cs_detail:-failed}"
      fi
    fi
  fi
  df_s_ssh=$(printf '{"dir_present":%s,"dir_mode":%s,"dir_ok":%s,"config":{"present":%s,"mode":%s,"managed":%s,"parse_ok":%s,"detail":%s},"keys":%s}' \
    "$(df_jbool "$([ -d "$_df_cs_d" ] && echo 1)")" "$(df_jsn "$_df_cs_dm")" "$(df_jbool "$_df_cs_dok")" \
    "$(df_jbool "$_df_cs_cp")" "$(df_jsn "$_df_cs_cm")" "$(df_jbool "$_df_cs_man")" "$_df_cs_parse" \
    "$(df_jsn "$_df_cs_detail")" "$_df_cs_keys")
}

df_collect_git() {
  _df_cg_v=
  _df_cg_p=$(df_find_on_path git) && _df_cg_v=$(df_tool_version git "$_df_cg_p")
  _df_cg_f=$df_h/.gitconfig
  _df_cg_man=0
  _df_cg_user=0
  if [ -f "$_df_cg_f" ]; then
    _df_cg_first=
    IFS= read -r _df_cg_first <"$_df_cg_f" 2>/dev/null || :
    case $_df_cg_first in *'Managed by mu2edaq-bootstrap'*) _df_cg_man=1 ;; esac
    grep -q '^[[:space:]]*\[user\]' "$_df_cg_f" 2>/dev/null && _df_cg_user=1
  fi
  df_s_git=$(printf '{"version":%s,"gitconfig":{"present":%s,"managed":%s,"user_block":%s},"gitconfig_local":%s}' \
    "$(df_jsn "$_df_cg_v")" "$(df_jbool "$([ -f "$_df_cg_f" ] && echo 1)")" "$(df_jbool "$_df_cg_man")" \
    "$(df_jbool "$_df_cg_user")" "$(df_jbool "$([ -f "$df_h/.gitconfig.local" ] && echo 1)")")
}

df_collect_vault() {
  _df_cv_addr=${MU2EDAQ_DOTFILES_VAULT_ADDR:-}
  _df_cv_tok=0
  [ -n "${VAULT_TOKEN:-}${BAO_TOKEN:-}" ] && _df_cv_tok=1
  _df_cv_file=0
  if [ -e "$df_h/.vault-token" ]; then
    _df_cv_file=1
    df_issue W_SHARED_VAULT_TOKEN warn "~/.vault-token exists (shared by every login of the account)"
  fi
  _df_cv_reach=null
  if [ "$df_no_network" != 1 ] && [ -n "$_df_cv_addr" ] && command -v curl >/dev/null 2>&1; then
    _df_cv_code=$(df_timeout 10 curl -s -o /dev/null -w '%{http_code}' --connect-timeout 3 \
      --max-time "${MU2EDAQ_DOTFILES_VAULT_TIMEOUT:-3}" "$_df_cv_addr/v1/sys/health" </dev/null 2>/dev/null 3>&-) ||
      _df_cv_code=000
    case $_df_cv_code in
      000 | '') _df_cv_reach=false ;;
      *) _df_cv_reach=true ;;
    esac
    [ "$_df_cv_reach" = true ] || df_issue W_VAULT_UNREACHABLE warn "no answer from $_df_cv_addr"
  fi
  df_s_vault=$(printf '{"addr":%s,"login":%s,"secrets":%s,"token_env":%s,"vault_token_file":%s,"reachable":%s}' \
    "$(df_jsn "$_df_cv_addr")" "$(df_jsn "${MU2EDAQ_DOTFILES_VAULT_LOGIN:-}")" "$(df_jsn "${MU2EDAQ_DOTFILES_VAULT_SECRETS:-}")" \
    "$(df_jbool "$_df_cv_tok")" "$(df_jbool "$_df_cv_file")" "$_df_cv_reach")
}

df_collect_secrets() {
  _df_cx_files=
  _df_cx_total=0
  for _df_cx_n in .profile .bashrc .bash_profile .bash_login .zshrc .cshrc .tcshrc .login; do
    _df_cx_f=$df_h/$_df_cx_n
    [ -f "$_df_cx_f" ] || continue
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
  _df_cx_sok=null
  _df_cx_sc=0
  if [ -f "$_df_cx_se" ]; then
    _df_cx_sp=1
    _df_cx_um=$(df_stat_um "$_df_cx_se") || _df_cx_um=
    _df_cx_sm=$(df_mode4 "${_df_cx_um#* }")
    _df_cx_sok=true
    case $_df_cx_sm in *[1-7][0-7] | *[0-7][1-7]) _df_cx_sok=false ;; esac
    _df_cx_sc=$(grep -cE '^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_]*=' "$_df_cx_se" 2>/dev/null) || _df_cx_sc=0
  fi
  df_s_secrets=$(printf '{"files":[%s],"total":%s,"secrets_env":{"present":%s,"mode":%s,"mode_ok":%s,"count":%s}}' \
    "$_df_cx_files" "$_df_cx_total" "$(df_jbool "$_df_cx_sp")" "$(df_jsn "$_df_cx_sm")" "$_df_cx_sok" "$_df_cx_sc")
}

# df_status_collect: run every collector (read-only).
df_status_collect() {
  df_issues=
  df_issue_lines=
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
    "$(df_jsn "${df_iv_INSTALLED_BY:-}")" "$(df_jsn "${df_iv_HOST_CLASS:-}")" "$(df_jsn "${df_iv_STUB_API:-}")" \
    "$df_s_safe" "$df_s_integrity" "$df_s_legacy"
  printf '"clone":%s,"update":%s,"lock":%s,"backups":%s,"trust":%s,"packages":%s,"shells":%s,' \
    "$df_s_clone" "$df_s_update" "$df_s_lock" "$df_s_backups" "$df_s_trust" "$df_s_packages" "$df_s_shells"
  printf '"kerberos":%s,"ssh":%s,"git":%s,"vault":%s,"secrets_scan":%s,"issues":[%s],"exit_code":%s}\n' \
    "$df_s_kerberos" "$df_s_ssh" "$df_s_git" "$df_s_vault" "$df_s_secrets" "$df_issues" "$df_s_exit"
}

df_status_text() {
  if [ "$df_s_installed" = 1 ]; then
    printf 'mu2edaq-dotfiles %s (release %s) for %s@%s, installed %s by %s\n' "$df_iv_VERSION" \
      "$df_iv_RELEASE_ID" "$df_account" "$df_short" "$df_iv_INSTALLED_AT" "$df_iv_INSTALLED_BY"
  else
    printf 'mu2edaq-dotfiles is not installed for %s@%s (home %s)\n' "$df_account" "$df_short" "$df_h"
  fi
  [ -z "$df_s_safe_reason" ] || printf '  SAFE MODE: %s\n' "$df_s_safe_reason"
  printf '  integrity: %s%s\n' "$df_int_state" "$([ -n "$df_int_findings" ] && printf ', %s finding(s)' "$(printf '%s\n' "$df_int_findings" | wc -l | tr -d ' ')")"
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
  df_status_collect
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
    [ "$df_int_state" = ok ] && [ -z "$df_int_findings" ] || _df_cv_rc=1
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
  # Kerberos private caches.
  _df_dd_cc=${DF_CCACHE_DIR:-/tmp}
  _df_dd_exp=0
  _df_dd_cleaned=0
  _df_dd_mine=${KRB5CCNAME#FILE:}
  for _df_dd_c in "$_df_dd_cc"/krb5cc_"${df_uid:-x}"_mu2e_*; do
    [ -f "$_df_dd_c" ] || continue
    [ "$_df_dd_c" = "$_df_dd_mine" ] && continue
    if command -v klist >/dev/null 2>&1 && ! df_timeout 5 klist -s -c "FILE:$_df_dd_c" </dev/null >/dev/null 2>&1 3>&-; then
      _df_dd_exp=$((_df_dd_exp + 1))
      _df_dd_um=$(df_stat_um "$_df_dd_c") || _df_dd_um=
      if [ "${opt_clean_caches:-0}" = 1 ] && [ "${_df_dd_um%% *}" = "$df_uid" ]; then
        rm -f "$_df_dd_c" && _df_dd_cleaned=$((_df_dd_cleaned + 1))
      fi
    fi
  done
  if [ "$_df_dd_exp" -gt "$_df_dd_cleaned" ]; then
    df_issue W_STALE_CACHES warn "$((_df_dd_exp - _df_dd_cleaned)) expired private Kerberos cache(s)"
  fi
  case ${KRB5CCNAME:-} in
    '' | "FILE:/tmp/krb5cc_${df_uid:-x}" | "/tmp/krb5cc_${df_uid:-x}")
      if [ -t 0 ]; then df_issue W_CCACHE_SHARED warn "this shell uses the shared cache"; fi
      ;;
  esac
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
  _df_dd_exit=0
  [ $((df_n_err + df_n_warn)) -eq 0 ] || _df_dd_exit=1
  if [ "$df_json" = 1 ]; then
    printf '{"schema":"mu2edaq-dotfiles/doctor/1","home":%s,"installed":%s,"version":%s,"issues":[%s],"notes":%s,"caches":{"expired":%s,"cleaned":%s},"timing":%s,"exit_code":%s}\n' \
      "$(df_json_str "$df_h")" "$(df_jbool "$df_s_installed")" "$(df_jsn "${df_iv_VERSION:-}")" "$df_issues" \
      "$(df_jarr "$_df_dd_notes")" "$_df_dd_exp" "$_df_dd_cleaned" "$(df_jarr "$_df_dd_timing")" "$_df_dd_exit" >&3
  else
    {
      df_status_text
      [ -z "$_df_dd_notes" ] || printf '%s' "$_df_dd_notes" | sed 's/^/  note: /'
      [ "${opt_clean_caches:-0}" != 1 ] || printf '  removed %s expired private Kerberos cache(s)\n' "$_df_dd_cleaned"
      [ -z "$_df_dd_timing" ] || printf '%s\n' "$_df_dd_timing" | sed 's/^/  trace: /'
      printf 'Recovery: MU2EDAQ_DOTFILES_DISABLE=1 bash -l; mu2edaq-dotfiles disable|rollback|repair\n'
    } >&3
  fi
  exit "$_df_dd_exit"
}
