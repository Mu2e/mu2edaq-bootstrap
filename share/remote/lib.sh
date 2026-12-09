# shellcheck shell=sh disable=SC2329
# mu2edaq-bootstrap account-script library (POSIX sh). Owner: stream C.
#
# mu2edaq_bootstrap.deploy prepends this file to every account script in share/remote/ except
# status.sh, which stays self-contained because the report tool builds it with
# payload.remote_script("status"). Nothing here runs at login.
#
# Environment of an account script (docs/INTERFACES.md 14.3): HOME USER LOGNAME SHELL,
# PATH=/usr/bin:/bin, LC_ALL=C and MU2EDAQ_PAYLOAD_{DIR,TREE,KIND,MODE,ACCOUNT}; cwd /, stdin
# /dev/null. JSON goes to stdout, log lines to stderr. Exit statuses follow mu2edaq-dotfiles
# (INTERFACES 8): 0 ok, 1 warnings, 2 usage, 3 lock busy, 4 precondition, 5 network, 6 trust,
# 7 smoke; 124 is the payload's remote timeout. 100-105 are reserved by the payload: never used.
# Every name defined here starts with _mdq_ (the payload wrapper's own names start with _mdq_ too,
# but it has finished with them before the account script starts).

# _mdq_log MSG...: one line on stderr.
_mdq_log() {
    printf 'mu2edaq-%s: %s\n' "${MU2EDAQ_PAYLOAD_KIND:-remote}" "$*" >&2
}

# _mdq_jesc: stdin as one JSON string literal (quotes included) on stdout. Line breaks become \n;
# a final line break is dropped. Bytes >= 0x80 pass through unchanged.
_mdq_jesc() {
    LC_ALL=C awk '
BEGIN {
    for (i = 1; i < 32; i++) ctl[sprintf("%c", i)] = sprintf("\\u%04x", i)
    ctl["\t"] = "\\t"
    ctl["\r"] = "\\r"
    printf "\""
}
{
    if (NR > 1) printf "\\n"
    if ($0 !~ /[\\"]/ && $0 !~ /[\001-\037]/) { printf "%s", $0; next }
    n = length($0)
    out = ""
    for (i = 1; i <= n; i++) {
        c = substr($0, i, 1)
        if (c == "\\") out = out "\\\\"
        else if (c == "\"") out = out "\\\""
        else if (c in ctl) out = out ctl[c]
        else out = out c
    }
    printf "%s", out
}
END { printf "\"" }'
}

# _mdq_jstr VALUE: VALUE as a JSON string literal. Plain values are printed with builtins only.
_mdq_jstr() {
    case $1 in
    *[!A-Za-z0-9\ ._/:@+=,-]*) printf '%s' "$1" | _mdq_jesc ;;
    *) printf '"%s"' "$1" ;;
    esac
}

# _mdq_jopt VALUE: like _mdq_jstr, but null for an empty VALUE.
_mdq_jopt() {
    if [ -n "$1" ]; then _mdq_jstr "$1"; else printf 'null'; fi
}

# _mdq_jfile FILE: the content of FILE as a JSON string literal, or null when FILE is missing.
_mdq_jfile() {
    if [ -f "$1" ]; then _mdq_jesc <"$1"; else printf 'null'; fi
}

# _mdq_jint VALUE: VALUE when it is a decimal integer without leading zeros, else null.
_mdq_jint() {
    case $1 in
    0 | [1-9] | [1-9]*[0-9])
        case $1 in
        *[!0-9]*) printf 'null' ;;
        *) printf '%s' "$1" ;;
        esac
        ;;
    *) printf 'null' ;;
    esac
}

# _mdq_jbool VALUE: true for 1, false for 0, null for anything else.
_mdq_jbool() {
    case $1 in
    1) printf 'true' ;;
    0) printf 'false' ;;
    *) printf 'null' ;;
    esac
}

# _mdq_to SECS CMD...: run the external command CMD, bounded by GNU timeout when it is installed
# (status 124 on expiry). Never use it for a command that reads the terminal.
_mdq_to() {
    _mdq_to_s=$1
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout -k 5 "$_mdq_to_s" "$@"
    else
        "$@"
    fi
}

# _mdq_git SECS ARGS...: git without system or global configuration, prompts or askpass helpers,
# bounded by _mdq_to. The account's own ~/.gitconfig (url rewrites, credential helpers) never
# applies to the release clone, and nothing the clone's own .git/ holds runs (hooks such as
# post-checkout, an fsmonitor command, ext:: transports): the clone is not verified yet when the
# transport checks it out (as df_git does for the verifier, INTERFACES 11).
_mdq_git() {
    _mdq_git_s=$1
    shift
    _mdq_to "$_mdq_git_s" env GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 \
        GIT_ASKPASS=/bin/false SSH_ASKPASS=/bin/false git -c core.hooksPath=/dev/null -c core.fsmonitor=false \
        -c protocol.ext.allow=never "$@"
}

# _mdq_now_ms: wall clock in milliseconds (GNU date), else whole seconds times 1000.
_mdq_now_ms() {
    _mdq_t=$(date +%s%N 2>/dev/null)
    case $_mdq_t in
    '' | *[!0-9]*) printf '%s000\n' "$(date +%s)" ;;
    *) printf '%s\n' "${_mdq_t%??????}" ;;
    esac
}

# _mdq_iso / _mdq_utc: UTC now as ISO-8601 (2026-12-08T15:04:05Z) or compact (20261208T150405Z).
_mdq_iso() {
    date -u +%Y-%m-%dT%H:%M:%SZ
}
_mdq_utc() {
    date -u +%Y%m%dT%H%M%SZ
}

# _mdq_short: the short host name (hostname, else uname -n, up to the first dot).
_mdq_short() {
    _mdq_h=$(hostname 2>/dev/null) || _mdq_h=
    [ -n "$_mdq_h" ] || _mdq_h=$(uname -n 2>/dev/null)
    printf '%s\n' "${_mdq_h%%.*}"
}

# _mdq_sha256 FILE: hex SHA-256 of FILE (sha256sum, else shasum -a 256); empty when unavailable.
_mdq_sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum <"$1" | cut -d' ' -f1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 <"$1" | cut -d' ' -f1
    fi
}

# _mdq_staged: path of the staged mu2edaq-dotfiles of the payload tree, or nothing.
_mdq_staged() {
    if [ -n "${MU2EDAQ_PAYLOAD_TREE:-}" ] && [ -f "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" ]; then
        printf '%s\n' "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles"
    fi
}

# _mdq_tool_rc RC: map a mu2edaq-dotfiles exit status onto the account-script status space
# (0-7 and 124 pass through; anything else, including the reserved 100-105, becomes 4).
_mdq_tool_rc() {
    case $1 in
    [0-7] | 124) printf '%s\n' "$1" ;;
    *) printf '4\n' ;;
    esac
}

# _mdq_work NAME: create a private scratch directory (mktemp -d next to the payload directory,
# which root owns in root mode) and print its path. Remove it with _mdq_rmwork.
_mdq_work() {
    _mdq_wb=${MU2EDAQ_PAYLOAD_DIR:-/tmp/x}
    _mdq_wb=${_mdq_wb%/*}
    [ -n "$_mdq_wb" ] || _mdq_wb=/tmp
    _mdq_wd=$(mktemp -d "$_mdq_wb/mu2edaq-$1.XXXXXXXX" 2>/dev/null) || return 1
    [ -d "$_mdq_wd" ] && chmod 0700 "$_mdq_wd" && printf '%s\n' "$_mdq_wd"
}

# _mdq_rmwork DIR: remove a directory made by _mdq_work (only a path with the expected name).
_mdq_rmwork() {
    case ${1:-} in
    */mu2edaq-*.????????) rm -rf "$1" ;;
    esac
}

# _mdq_isolated DIR SECS CMD...: run the external command CMD (a third-party tool's version probe)
# bounded by _mdq_to, with HOME, the XDG directories, GNUPGHOME and gh's configuration inside DIR (a
# _mdq_work scratch directory), stdin /dev/null and no update notifiers. "--version" must never write
# into the account's home: gh >= 2.80 creates $XDG_STATE_HOME/gh/device-id (default
# ~/.local/state) on its first run, other tools write caches. Without DIR the command is not run.
_mdq_isolated() {
    _mdq_iso_d=$1
    _mdq_iso_s=$2
    shift 2
    if [ -z "$_mdq_iso_d" ] || [ ! -d "$_mdq_iso_d" ]; then
        return 1
    fi
    _mdq_to "$_mdq_iso_s" env HOME="$_mdq_iso_d" XDG_CONFIG_HOME="$_mdq_iso_d/config" \
        XDG_CACHE_HOME="$_mdq_iso_d/cache" XDG_DATA_HOME="$_mdq_iso_d/data" XDG_STATE_HOME="$_mdq_iso_d/state" \
        GH_CONFIG_DIR="$_mdq_iso_d/gh" GNUPGHOME="$_mdq_iso_d/gnupg" GH_NO_UPDATE_NOTIFIER=1 \
        GH_PROMPT_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 "$@" </dev/null
}

# _mdq_transport TRANSPORT URL TAG COMMIT CLONE: put the release clone CLONE at TAG and check that
# HEAD is COMMIT. git: clone or fetch URL. bundle: clone or fetch the payload's bundle, then point
# origin at URL. A CLONE that is not a git work tree is moved aside to CLONE.broken.<UTC>, never
# deleted. Sets _mdq_clone_action (cloned|fetched|moved-aside+cloned) and _mdq_head.
# Returns 0, or 4 (precondition), 5 (network/transfer), 6 (HEAD is not COMMIT).
_mdq_clone_action=
_mdq_head=
_mdq_transport() {
    _mdq_tr=$1 _mdq_url=$2 _mdq_tag=$3 _mdq_commit=$4 _mdq_clone=$5
    _mdq_clone_action=
    _mdq_head=
    _mdq_src=$_mdq_url
    if [ "$_mdq_tr" = bundle ]; then
        _mdq_src=${MU2EDAQ_PAYLOAD_TREE:-}/bundle/mu2edaq-bootstrap.bundle
        if [ ! -f "$_mdq_src" ]; then
            _mdq_log "bundle transport: the payload carries no bundle"
            return 4
        fi
    fi
    if [ -e "$_mdq_clone" ] && [ ! -d "$_mdq_clone/.git" ]; then
        _mdq_aside=$_mdq_clone.broken.$(_mdq_utc)
        if ! mv "$_mdq_clone" "$_mdq_aside"; then
            _mdq_log "cannot move the broken clone $_mdq_clone aside"
            return 4
        fi
        _mdq_log "moved the broken clone aside to $_mdq_aside"
        _mdq_clone_action=moved-aside+
    fi
    if [ -d "$_mdq_clone/.git" ]; then
        if ! _mdq_git 600 -C "$_mdq_clone" fetch --quiet --no-tags "$_mdq_src" \
            "+refs/tags/$_mdq_tag:refs/tags/$_mdq_tag" >&2; then
            _mdq_log "cannot fetch $_mdq_tag from $_mdq_src"
            return 5
        fi
        _mdq_clone_action=${_mdq_clone_action}fetched
    else
        _mdq_tmp=$_mdq_clone.tmp.$$
        rm -rf "$_mdq_tmp"
        if ! _mdq_git 900 clone --quiet --no-checkout "$_mdq_src" "$_mdq_tmp" >&2; then
            rm -rf "$_mdq_tmp"
            _mdq_log "cannot clone $_mdq_src"
            return 5
        fi
        if ! mv "$_mdq_tmp" "$_mdq_clone"; then
            rm -rf "$_mdq_tmp"
            _mdq_log "cannot move the new clone into place"
            return 4
        fi
        _mdq_clone_action=${_mdq_clone_action}cloned
    fi
    if [ "$_mdq_tr" = bundle ]; then
        _mdq_git 30 -C "$_mdq_clone" remote set-url origin "$_mdq_url" >&2 ||
            _mdq_git 30 -C "$_mdq_clone" remote add origin "$_mdq_url" >&2 || :
    fi
    if ! _mdq_git 120 -C "$_mdq_clone" -c advice.detachedHead=false checkout --quiet --detach \
        "refs/tags/$_mdq_tag^{commit}" >&2; then
        _mdq_log "cannot check out $_mdq_tag in $_mdq_clone (local changes in the clone?)"
        return 4
    fi
    _mdq_head=$(_mdq_git 30 -C "$_mdq_clone" rev-parse HEAD 2>/dev/null) || _mdq_head=
    if [ "$_mdq_head" != "$_mdq_commit" ]; then
        _mdq_log "HEAD of $_mdq_clone is ${_mdq_head:-unknown}, expected $_mdq_commit (E_TAG_MISMATCH)"
        return 6
    fi
    return 0
}

# _mdq_switch ACTION PER_HOST RUN WHO: the kill switch (INTERFACES 2, 3). ACTION is disable or
# enable; PER_HOST 1 selects ~/.mu2edaq/disable.<shorthost>. Uses mkdir, a redirection and rm
# only, so it works whatever state the installed release is in; then appends to history.log
# (INTERFACES 9.3) when the state directory exists. Prints the JSON result; returns 0 or 4.
_mdq_switch() {
    _mdq_sw_act=$1 _mdq_sw_ph=$2 _mdq_sw_run=${3:--} _mdq_sw_who=${4:-unknown}
    _mdq_sw_short=$(_mdq_short)
    _mdq_sw_rel=.mu2edaq/disable
    if [ "$_mdq_sw_ph" = 1 ]; then
        if [ -z "$_mdq_sw_short" ]; then
            _mdq_log "cannot determine the short host name for a per-host switch"
            printf '{"schema":"mu2edaq-bootstrap/switch/1","action":"%s","error":"no short host name"}\n' "$_mdq_sw_act"
            return 4
        fi
        _mdq_sw_rel=.mu2edaq/disable.$_mdq_sw_short
    fi
    _mdq_sw_file=$HOME/$_mdq_sw_rel
    _mdq_sw_rc=0
    _mdq_sw_changed=0
    if [ "$_mdq_sw_act" = disable ]; then
        if [ ! -d "$HOME/.mu2edaq" ]; then
            mkdir "$HOME/.mu2edaq" && chmod 0750 "$HOME/.mu2edaq" || _mdq_sw_rc=4
        fi
        if [ "$_mdq_sw_rc" = 0 ] && [ ! -e "$_mdq_sw_file" ]; then
            if : >"$_mdq_sw_file"; then _mdq_sw_changed=1; else _mdq_sw_rc=4; fi
        fi
        [ -e "$_mdq_sw_file" ] || _mdq_sw_rc=4
    else
        if [ -e "$_mdq_sw_file" ]; then
            if rm -f "$_mdq_sw_file"; then _mdq_sw_changed=1; else _mdq_sw_rc=4; fi
        fi
        [ ! -e "$_mdq_sw_file" ] || _mdq_sw_rc=4
    fi
    _mdq_sw_hist=0
    if [ "$_mdq_sw_rc" = 0 ] && [ "$_mdq_sw_changed" = 1 ] && [ -d "$HOME/.mu2edaq/state" ]; then
        _mdq_sw_cur=-
        if [ -L "$HOME/.mu2edaq/current" ]; then
            _mdq_sw_cur=$(readlink "$HOME/.mu2edaq/current" 2>/dev/null) || _mdq_sw_cur=
            _mdq_sw_cur=${_mdq_sw_cur##*/}
            [ -n "$_mdq_sw_cur" ] || _mdq_sw_cur=-
        fi
        if printf '%s %s %s %s %s@%s %s\n' "$(_mdq_iso)" "$_mdq_sw_act" "$_mdq_sw_cur" "$_mdq_sw_cur" \
            "$_mdq_sw_who" "${_mdq_sw_short:-unknown}" "$_mdq_sw_run" >>"$HOME/.mu2edaq/state/history.log"; then
            _mdq_sw_hist=1
        fi
    fi
    _mdq_sw_present=0
    [ -e "$_mdq_sw_file" ] && _mdq_sw_present=1
    printf '{"schema":"mu2edaq-bootstrap/switch/1","action":"%s","file":%s,"present":%s,"changed":%s,"history":%s,"short":%s}\n' \
        "$_mdq_sw_act" "$(_mdq_jstr "$_mdq_sw_rel")" "$(_mdq_jbool "$_mdq_sw_present")" \
        "$(_mdq_jbool "$_mdq_sw_changed")" "$(_mdq_jbool "$_mdq_sw_hist")" "$(_mdq_jopt "$_mdq_sw_short")"
    return "$_mdq_sw_rc"
}
