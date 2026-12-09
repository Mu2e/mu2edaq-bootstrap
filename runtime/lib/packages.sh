# shellcheck shell=sh
# shellcheck disable=SC2034,SC2154,SC2088  # shared df_*/opt_* globals (A4 libs + CLI); messages show a literal ~
# mu2edaq-bootstrap runtime/lib/packages.sh: the packages step of mu2edaq-dotfiles (stream A4).
#
# Sourced by runtime/bin/mu2edaq-dotfiles after lib/common.sh and lib/install.sh; never by a
# login shell. Contract: docs/INTERFACES.md section 12 (D8). The step NEVER runs at login: only
# "mu2edaq-dotfiles install" (step 10) and "install --packages-only" call df_packages_step.
#
# Tools (generated/tools.tsv: name required min_version method version url sha256 bin_relpath,
# "-" = empty or TBD):
#   - A copy found on PATH (outside ~/.local/bin) that meets min_version always wins.
#   - A file in ~/.local/bin that this step did not create (for example uv's own installer) is
#     never replaced; it counts as the user's copy.
#   - method "none": report only. A missing required tool is a warning.
#   - method "tarball": download url (https only, bounded), verify sha256, unpack into
#     ~/.local/opt/<name>-<version>/ (through a temporary directory and a rename), then point
#     ~/.local/bin/<name> at <bin_relpath> with an atomic symlink swap. The pins are linux
#     x86_64 builds: other platforms are skipped with a note (DF_PLATFORM overrides uname).
# Packages (generated/packages.tsv: name repo ref install_cmd post_install status_cmd):
#   - ref "-" = not released yet: skipped.
#   - Clone or fetch into ~/.mu2edaq/packages/<name>, check out ref detached (refs/tags/<ref>
#     first), run install_cmd and then post_install from that directory with stdin /dev/null.
#   - packages/<name>.installed records ref and commit after a successful run, so a rerun at
#     the same ref does nothing (idempotent: no new backups by the package's own installer).
# Network: https/ssh remotes and tarball URLs are skipped with --no-network; file:// and plain
# paths are local. A failure of one item is a warning (exit status 1 of the command); the step
# always goes on with the next item.
#
# Results (for the JSON report): df_pkg_ran, df_pkg_ok, df_pkg_tools_json, df_pkg_packages_json.

df_pkg_ran=0
df_pkg_ok=1
df_pkg_tools_json='[]'
df_pkg_packages_json='[]'

# df_platform: print the platform of the tool pins, e.g. linux-x86_64 ($DF_PLATFORM wins).
df_platform() {
  if [ -n "${DF_PLATFORM:-}" ]; then
    printf '%s\n' "$DF_PLATFORM"
    return 0
  fi
  _df_pf_s=$(uname -s 2>/dev/null | tr 'ABCDEFGHIJKLMNOPQRSTUVWXYZ' 'abcdefghijklmnopqrstuvwxyz')
  _df_pf_m=$(uname -m 2>/dev/null)
  case $_df_pf_m in amd64) _df_pf_m=x86_64 ;; esac
  printf '%s-%s\n' "${_df_pf_s:-unknown}" "${_df_pf_m:-unknown}"
}

# _df_lead_digits S: the leading digits of S without leading zeros ("0" when there are none).
_df_lead_digits() {
  _df_ld_s=${1%%[!0-9]*}
  while :; do case $_df_ld_s in 0?*) _df_ld_s=${_df_ld_s#0} ;; *) break ;; esac; done
  printf '%s\n' "${_df_ld_s:-0}"
}

# df_version_ge A B: status 0 if the dotted version A is at least B. Components are compared
# as numbers (only their leading digits count, so 3.2a is 3.2); missing components are 0. No
# shell arithmetic: leading zeros never mean octal and any length works.
df_version_ge() {
  _df_vg_a=${1:-0}
  _df_vg_b=${2:-0}
  while :; do
    _df_vg_x=$(_df_lead_digits "${_df_vg_a%%.*}")
    _df_vg_y=$(_df_lead_digits "${_df_vg_b%%.*}")
    case $_df_vg_a in *.*) _df_vg_a=${_df_vg_a#*.} ;; *) _df_vg_a= ;; esac
    case $_df_vg_b in *.*) _df_vg_b=${_df_vg_b#*.} ;; *) _df_vg_b= ;; esac
    if [ "${#_df_vg_x}" -ne "${#_df_vg_y}" ]; then
      [ "${#_df_vg_x}" -gt "${#_df_vg_y}" ]
      return
    fi
    if [ "$_df_vg_x" != "$_df_vg_y" ]; then
      # Same length, no leading zeros: byte order of the digit strings is numeric order.
      df_str_ge "$_df_vg_x" "$_df_vg_y"
      return
    fi
    [ -n "$_df_vg_a$_df_vg_b" ] || return 0
  done
}

# df_find_on_path NAME [SKIPDIR]: print the first executable NAME on PATH, skipping SKIPDIR.
df_find_on_path() {
  _df_fp_ifs=$IFS
  IFS=:
  case $- in *f*) _df_fp_nog=1 ;; *) _df_fp_nog= ;; esac
  set -f
  for _df_fp_d in $PATH; do
    [ -n "$_df_fp_d" ] || continue
    case $_df_fp_d in /*) ;; *) continue ;; esac
    if [ -n "${2:-}" ] && [ "$_df_fp_d" = "$2" ]; then continue; fi
    if [ -f "$_df_fp_d/$1" ] && [ -x "$_df_fp_d/$1" ]; then
      IFS=$_df_fp_ifs
      [ -n "$_df_fp_nog" ] || set +f
      printf '%s\n' "$_df_fp_d/$1"
      return 0
    fi
  done
  IFS=$_df_fp_ifs
  [ -n "$_df_fp_nog" ] || set +f
  return 1
}

# df_tool_isolated SECS CMD...: run a third-party tool bounded by df_timeout, with stdin
# /dev/null, no update notifiers, and HOME, GNUPGHOME, the XDG directories and gh's configuration
# inside the run's private temporary directory ($df_tmp/tool-home), never in the account's home:
# "<tool> --version" must not write there (gh >= 2.80 creates $XDG_STATE_HOME/gh/device-id, by
# default ~/.local/state, on its first run; status, doctor and the report are read-only).
# Status 125 (nothing run) without a private temporary directory: never a shared /tmp path.
df_tool_isolated() {
  if [ -z "${df_tmp:-}" ] || [ ! -d "$df_tmp" ] || [ -L "$df_tmp" ]; then
    return 125
  fi
  _df_ti_g=$df_tmp/tool-home
  if [ ! -d "$_df_ti_g" ] && ! mkdir -m 700 "$_df_ti_g" 2>/dev/null; then
    return 125
  fi
  _df_ti_s=$1
  shift
  df_timeout "$_df_ti_s" env HOME="$_df_ti_g" GH_NO_UPDATE_NOTIFIER=1 GH_PROMPT_DISABLED=1 \
    GNUPGHOME="$_df_ti_g/gnupg" GH_CONFIG_DIR="$_df_ti_g/gh" XDG_CONFIG_HOME="$_df_ti_g/config" \
    XDG_CACHE_HOME="$_df_ti_g/cache" XDG_DATA_HOME="$_df_ti_g/data" XDG_STATE_HOME="$_df_ti_g/state" \
    PYTHONDONTWRITEBYTECODE=1 "$@" </dev/null 3>&-
}

# df_tool_version NAME PATH: print the first dotted version number the tool reports (run by
# df_tool_isolated, bounded to 10 s). Prints nothing if unknown.
df_tool_version() {
  case $1 in
    ssh) set -- "$2" -V ;;
    bao) set -- "$2" version ;;
    tmux) set -- "$2" -V ;;
    kinit | klist | kdestroy) return 0 ;;
    *) set -- "$2" --version ;;
  esac
  _df_tv_out=$(df_tool_isolated 10 "$@" 2>&1) || :
  printf '%s\n' "$_df_tv_out" | sed -n 's/^[^0-9]*\([0-9][0-9]*\(\.[0-9][0-9]*\)\{1,\}\).*/\1/p' |
    head -n 1
}

# df_is_local_url URL: status 0 for file:// URLs and plain paths (no network needed).
df_is_local_url() {
  case $1 in
    file://* | /*) return 0 ;;
    *) return 1 ;;
  esac
}

# _df_tool_json NAME REQUIRED METHOD MIN STATUS PATH VERSION DETAIL: one tools[] record.
_df_tool_json() {
  printf '{"name":%s,"required":%s,"method":%s,"min_version":%s,"status":%s,"path":%s,"version":%s,"detail":%s}' \
    "$(df_json_str "$1")" "$(df_jbool "$2")" "$(df_json_str "$3")" "$(df_jsn "$4")" \
    "$(df_json_str "$5")" "$(df_jsn "$6")" "$(df_jsn "$7")" "$(df_jsn "$8")"
}

# df_tools_step TSV: the tools half of the step.
df_tools_step() {
  _df_ts_json=
  _df_ts_local=$df_h/.local/bin
  _df_ts_opt=$df_h/.local/opt
  [ -r "$1" ] || {
    df_note "no generated/tools.tsv in this release: tools skipped"
    df_pkg_tools_json='[]'
    return 0
  }
  while IFS=$df_tab read -r _df_t_name _df_t_req _df_t_min _df_t_method _df_t_ver _df_t_url \
    _df_t_sha _df_t_rel || [ -n "$_df_t_name" ]; do
    [ -n "$_df_t_name" ] || continue
    case $_df_t_name in *[!A-Za-z0-9._+-]*) continue ;; esac
    [ "$_df_t_min" = - ] && _df_t_min=
    [ "$_df_t_req" = 1 ] || _df_t_req=0
    _df_t_status=missing
    _df_t_path=
    _df_t_version=
    _df_t_detail=
    # 1. A copy outside ~/.local/bin.
    if _df_t_path=$(df_find_on_path "$_df_t_name" "$_df_ts_local"); then
      _df_t_version=$(df_tool_version "$_df_t_name" "$_df_t_path")
      if [ -z "$_df_t_min" ] || { [ -n "$_df_t_version" ] && df_version_ge "$_df_t_version" "$_df_t_min"; }; then
        _df_t_status=system
      else
        _df_t_status=too-old
        _df_t_detail="found ${_df_t_version:-unknown version}, need $_df_t_min"
      fi
    fi
    # 2. ~/.local/bin/<name>: ours (a symlink into ~/.local/opt) or the user's own copy.
    _df_t_link=$_df_ts_local/$_df_t_name
    _df_t_ours=
    if [ -L "$_df_t_link" ]; then
      case $(readlink "$_df_t_link" 2>/dev/null) in "$_df_ts_opt"/*) _df_t_ours=1 ;; esac
    fi
    if [ "$_df_t_status" != system ] && [ -z "$_df_t_ours" ] && [ -x "$_df_t_link" ]; then
      _df_t_uv=$(df_tool_version "$_df_t_name" "$_df_t_link")
      if [ -z "$_df_t_min" ] || { [ -n "$_df_t_uv" ] && df_version_ge "$_df_t_uv" "$_df_t_min"; }; then
        _df_t_status=user
        _df_t_path=$_df_t_link
        _df_t_version=$_df_t_uv
        _df_t_detail=
      else
        _df_t_status=too-old
        _df_t_path=$_df_t_link
        _df_t_version=$_df_t_uv
        _df_t_detail="$_df_t_link is not managed by mu2edaq-dotfiles and is older than $_df_t_min; not replaced"
      fi
    fi
    # 3. Install from the pinned tarball when nothing usable was found.
    if [ "$_df_t_status" != system ] && [ "$_df_t_status" != user ]; then
      case $_df_t_method in
        tarball)
          if [ "$_df_t_status" = too-old ] && [ -e "$_df_t_link" ] && [ -z "$_df_t_ours" ]; then
            : # the user's own copy stays
          else
            df_tool_tarball "$_df_t_name" "$_df_t_ver" "$_df_t_url" "$_df_t_sha" "$_df_t_rel"
            case $df_tt_status in
              installed | managed)
                _df_t_status=$df_tt_status
                _df_t_path=$_df_t_link
                _df_t_version=$df_tt_version
                _df_t_detail=$df_tt_detail
                ;;
              *)
                [ "$_df_t_status" = too-old ] || _df_t_status=$df_tt_status
                _df_t_detail=${df_tt_detail:-$_df_t_detail}
                ;;
            esac
          fi
          ;;
      esac
    fi
    case $_df_t_status in
      system | user | installed | managed | not-pinned | unsupported-platform | skipped) ;;
      missing | too-old)
        if [ "$_df_t_req" = 1 ]; then
          df_warn "required tool $_df_t_name: $_df_t_status${_df_t_detail:+ ($_df_t_detail)}"
        else
          df_vsay "optional tool $_df_t_name: $_df_t_status"
        fi
        ;;
      *)
        df_pkg_ok=0
        df_warn "tool $_df_t_name: $_df_t_status${_df_t_detail:+ ($_df_t_detail)}"
        ;;
    esac
    _df_ts_json=$_df_ts_json${_df_ts_json:+,}$(_df_tool_json "$_df_t_name" "$_df_t_req" \
      "$_df_t_method" "$_df_t_min" "$_df_t_status" "$_df_t_path" "$_df_t_version" "$_df_t_detail")
  done <"$1"
  df_pkg_tools_json="[$_df_ts_json]"
  return 0
}

# df_tool_tarball NAME VERSION URL SHA256 RELPATH: install one pinned tarball. Sets
# df_tt_status (installed|managed|not-pinned|unsupported-platform|skipped|failed),
# df_tt_version and df_tt_detail.
df_tool_tarball() {
  df_tt_status=failed
  df_tt_version=
  df_tt_detail=
  _df_tt_name=$1
  _df_tt_ver=$2
  _df_tt_url=$3
  _df_tt_sha=$4
  _df_tt_rel=$5
  if [ "$_df_tt_ver" = - ] || [ "$_df_tt_url" = - ] || [ "$_df_tt_sha" = - ] || [ "$_df_tt_rel" = - ]; then
    df_tt_status=not-pinned
    df_tt_detail="no pinned version/url/sha256/bin_relpath in config/tools.yaml"
    return 0
  fi
  case $_df_tt_ver in '' | *[!A-Za-z0-9._+-]*) df_tt_detail="bad version"; return 0 ;; esac
  case $_df_tt_rel in '' | /* | *..* | *[!A-Za-z0-9._/+-]*) df_tt_detail="bad bin_relpath"; return 0 ;; esac
  case $_df_tt_sha in *[!0-9a-f]*) df_tt_detail="bad sha256"; return 0 ;; esac
  [ "${#_df_tt_sha}" -eq 64 ] || { df_tt_detail="bad sha256"; return 0; }
  _df_tt_plat=$(df_platform)
  if [ "$_df_tt_plat" != linux-x86_64 ]; then
    df_tt_status=unsupported-platform
    df_tt_detail="pinned builds are linux-x86_64; this host is $_df_tt_plat"
    return 0
  fi
  _df_tt_opt=$df_h/.local/opt
  _df_tt_dest=$_df_tt_opt/$_df_tt_name-$_df_tt_ver
  _df_tt_bin=$_df_tt_dest/$_df_tt_rel
  _df_tt_link=$df_h/.local/bin/$_df_tt_name
  if [ -f "$_df_tt_bin" ] && [ -x "$_df_tt_bin" ] && [ -L "$_df_tt_link" ] &&
    [ "$(readlink "$_df_tt_link" 2>/dev/null)" = "$_df_tt_bin" ]; then
    df_tt_status=managed
    df_tt_version=$(df_tool_version "$_df_tt_name" "$_df_tt_link")
    df_tt_detail="$_df_tt_dest"
    return 0
  fi
  case $_df_tt_url in
    https://*) ;;
    *) df_tt_detail="only https:// URLs are accepted: $_df_tt_url"; return 0 ;;
  esac
  if [ "${df_no_network:-0}" = 1 ]; then
    df_tt_status=skipped
    df_tt_detail="download skipped (--no-network)"
    return 0
  fi
  if ! command -v curl >/dev/null 2>&1; then
    df_tt_detail="curl is missing"
    return 0
  fi
  _df_tt_file=$df_tmp/tool-$_df_tt_name.tar.gz
  rm -f "$_df_tt_file"
  df_say "downloading $_df_tt_name $_df_tt_ver"
  if ! df_timeout 900 curl -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 20 \
    --retry 2 -o "$_df_tt_file" "$_df_tt_url" </dev/null 3>&-; then
    rm -f "$_df_tt_file"
    df_tt_detail="download failed: $_df_tt_url"
    return 0
  fi
  _df_tt_got=$(df_sha256 "$_df_tt_file") || _df_tt_got=
  if [ "$_df_tt_got" != "$_df_tt_sha" ]; then
    rm -f "$_df_tt_file"
    df_tt_detail="sha256 mismatch for $_df_tt_url (got ${_df_tt_got:-none})"
    return 0
  fi
  if ! mkdir -p "$_df_tt_opt" "$df_h/.local/bin"; then
    df_tt_detail="cannot create ~/.local/opt or ~/.local/bin"
    return 0
  fi
  _df_tt_new=$_df_tt_opt/.$_df_tt_name-$_df_tt_ver.tmp.$$
  rm -rf "$_df_tt_new"
  if ! mkdir "$_df_tt_new" || ! tar -xzf "$_df_tt_file" -C "$_df_tt_new" </dev/null 3>&-; then
    rm -rf "$_df_tt_new"
    rm -f "$_df_tt_file"
    df_tt_detail="cannot unpack $_df_tt_url"
    return 0
  fi
  rm -f "$_df_tt_file"
  if [ ! -f "$_df_tt_new/$_df_tt_rel" ] || [ ! -x "$_df_tt_new/$_df_tt_rel" ]; then
    rm -rf "$_df_tt_new"
    df_tt_detail="$_df_tt_rel is not an executable in the tarball"
    return 0
  fi
  if [ -e "$_df_tt_dest" ]; then
    _df_tt_old=$_df_tt_opt/.$_df_tt_name-$_df_tt_ver.old.$$
    mv "$_df_tt_dest" "$_df_tt_old" && rm -rf "$_df_tt_old"
  fi
  if ! mv "$_df_tt_new" "$_df_tt_dest"; then
    rm -rf "$_df_tt_new"
    df_tt_detail="cannot rename into $_df_tt_dest"
    return 0
  fi
  if ! df_swap_link "$_df_tt_bin" "$_df_tt_link"; then
    df_tt_detail="cannot link $_df_tt_link"
    return 0
  fi
  df_tt_version=$(df_tool_version "$_df_tt_name" "$_df_tt_link")
  if [ -z "$df_tt_version" ]; then
    df_tt_detail="installed in $_df_tt_dest, but '$_df_tt_name --version' printed no version"
  else
    df_tt_detail=$_df_tt_dest
  fi
  df_tt_status=installed
  df_say "installed $_df_tt_name $_df_tt_ver in ~/.local/opt"
  return 0
}

_df_pkg_json() {
  printf '{"name":%s,"ref":%s,"status":%s,"commit":%s,"detail":%s}' \
    "$(df_json_str "$1")" "$(df_jsn "$2")" "$(df_json_str "$3")" "$(df_jsn "$4")" "$(df_jsn "$5")"
}

# df_marker_get FILE KEY: print KEY's value from a key=value file.
df_marker_get() {
  [ -r "$1" ] || return 1
  while IFS= read -r _df_mg_l || [ -n "$_df_mg_l" ]; do
    case $_df_mg_l in "$2="*)
      printf '%s\n' "${_df_mg_l#*=}"
      return 0
      ;;
    esac
  done <"$1"
  return 1
}

# df_package_one NAME REPO REF INSTALL POST: sets df_po_status, df_po_commit, df_po_detail.
df_package_one() {
  df_po_status=failed
  df_po_commit=
  df_po_detail=
  _df_po_dir=$df_mu/packages/$1
  _df_po_marker=$df_mu/packages/$1.installed
  _df_po_local=0
  df_is_local_url "$2" && _df_po_local=1
  if [ ! -e "$_df_po_dir/.git" ]; then
    if [ -e "$_df_po_dir" ]; then
      df_po_detail="$_df_po_dir exists but is not a git checkout; not touched"
      return 0
    fi
    if [ "${df_no_network:-0}" = 1 ] && [ "$_df_po_local" = 0 ]; then
      df_po_status=skipped
      df_po_detail="clone skipped (--no-network)"
      return 0
    fi
    _df_po_new=$_df_po_dir.tmp.$$
    rm -rf "$_df_po_new"
    df_say "cloning $1"
    if ! df_git_net 600 clone -q --no-checkout -- "$2" "$_df_po_new" </dev/null 3>&-; then
      rm -rf "$_df_po_new"
      df_po_detail="clone failed: $2"
      return 0
    fi
    if ! mv "$_df_po_new" "$_df_po_dir"; then
      rm -rf "$_df_po_new"
      df_po_detail="cannot rename the clone into $_df_po_dir"
      return 0
    fi
  fi
  _df_po_c=$(df_git -C "$_df_po_dir" rev-parse -q --verify "refs/tags/$3^{commit}" 2>/dev/null) ||
    _df_po_c=$(df_git -C "$_df_po_dir" rev-parse -q --verify "$3^{commit}" 2>/dev/null) || _df_po_c=
  if [ -z "$_df_po_c" ]; then
    if [ "${df_no_network:-0}" = 1 ] && [ "$_df_po_local" = 0 ]; then
      df_po_status=skipped
      df_po_detail="ref $3 not present and --no-network"
      return 0
    fi
    df_say "fetching $1"
    if ! df_git_net 300 -C "$_df_po_dir" fetch -q --tags origin </dev/null 3>&-; then
      df_po_detail="fetch failed for $1"
      return 0
    fi
    _df_po_c=$(df_git -C "$_df_po_dir" rev-parse -q --verify "refs/tags/$3^{commit}" 2>/dev/null) ||
      _df_po_c=$(df_git -C "$_df_po_dir" rev-parse -q --verify "$3^{commit}" 2>/dev/null) || _df_po_c=
  fi
  if [ -z "$_df_po_c" ]; then
    df_po_detail="ref $3 not found in $2"
    return 0
  fi
  df_po_commit=$_df_po_c
  _df_po_head=$(df_git -C "$_df_po_dir" rev-parse -q --verify HEAD 2>/dev/null) || _df_po_head=
  if [ "$_df_po_head" = "$_df_po_c" ] &&
    [ "$(df_marker_get "$_df_po_marker" commit 2>/dev/null)" = "$_df_po_c" ] &&
    [ "$(df_marker_get "$_df_po_marker" ref 2>/dev/null)" = "$3" ]; then
    df_po_status=up-to-date
    return 0
  fi
  if ! df_git -C "$_df_po_dir" checkout -q -f --detach "$_df_po_c" </dev/null >&2 3>&-; then
    df_po_detail="checkout of $3 failed"
    return 0
  fi
  df_say "installing $1 $3"
  if ! (cd "$_df_po_dir" && df_timeout 900 /bin/sh -c "$4") </dev/null >&2 3>&-; then
    df_po_detail="install_cmd failed: $4"
    return 0
  fi
  if [ -n "$5" ] && [ "$5" != - ]; then
    if ! (cd "$_df_po_dir" && df_timeout 300 /bin/sh -c "$5") </dev/null >&2 3>&-; then
      df_po_detail="post_install failed: $5"
      return 0
    fi
  fi
  if ! printf 'name=%s\nref=%s\ncommit=%s\ninstalled_at=%s\n' "$1" "$3" "$_df_po_c" \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" | df_atomic_write "$_df_po_marker" 644; then
    df_po_detail="installed, but the marker $_df_po_marker could not be written"
  fi
  df_po_status=installed
  return 0
}

# df_packages_only TSV: the packages half of the step.
df_packages_only() {
  _df_ps_json=
  [ -r "$1" ] || {
    df_note "no generated/packages.tsv in this release: packages skipped"
    df_pkg_packages_json='[]'
    return 0
  }
  if ! command -v git >/dev/null 2>&1; then
    df_pkg_ok=0
    df_warn "git is missing: supporting packages skipped"
    df_pkg_packages_json='[]'
    return 0
  fi
  if ! mkdir -p "$df_mu/packages"; then
    df_pkg_ok=0
    df_warn "cannot create $df_mu/packages"
    return 0
  fi
  while IFS=$df_tab read -r _df_p_name _df_p_repo _df_p_ref _df_p_inst _df_p_post _df_p_stat ||
    [ -n "$_df_p_name" ]; do
    [ -n "$_df_p_name" ] || continue
    case $_df_p_name in *[!A-Za-z0-9._-]*) continue ;; esac
    if [ "$_df_p_ref" = - ] || [ -z "$_df_p_ref" ]; then
      df_po_status=skipped
      df_po_commit=
      df_po_detail="not released yet (ref -)"
    else
      case $_df_p_ref in
        -* | *[!A-Za-z0-9._/+-]*)
          df_po_status=failed
          df_po_commit=
          df_po_detail="unsafe ref"
          ;;
        *) df_package_one "$_df_p_name" "$_df_p_repo" "$_df_p_ref" "$_df_p_inst" "$_df_p_post" ;;
      esac
    fi
    case $df_po_status in
      failed)
        df_pkg_ok=0
        df_warn "package $_df_p_name: $df_po_detail"
        ;;
      skipped) df_note "package $_df_p_name: $df_po_detail" ;;
    esac
    _df_ps_json=$_df_ps_json${_df_ps_json:+,}$(_df_pkg_json "$_df_p_name" "$_df_p_ref" \
      "$df_po_status" "$df_po_commit" "$df_po_detail")
  done <"$1"
  df_pkg_packages_json="[$_df_ps_json]"
  return 0
}

# df_packages_step GENERATED_DIR: run tools then packages from GENERATED_DIR/{tools,packages}.tsv
# with HOME = the target home. Never fatal; failures turn into warnings (exit status 1).
df_packages_step() {
  df_pkg_ran=1
  df_pkg_ok=1
  _df_pk_gen=$1
  # The installers' opt-outs of rc-file editing (DESIGN B.15).
  UV_NO_MODIFY_PATH=1
  INSTALLER_NO_MODIFY_PATH=1
  export UV_NO_MODIFY_PATH INSTALLER_NO_MODIFY_PATH
  df_tools_step "$_df_pk_gen/tools.tsv"
  df_packages_only "$_df_pk_gen/packages.tsv"
  return 0
}
