# shellcheck shell=sh
# Account script "sandbox" (stream C; DESIGN C.1 "Modes", C.4 S-01..S-08). POSIX sh; deploy
# prepends share/remote/lib.sh.
#
# Usage: sandbox.sh version=vX.Y.Z commit=SHA url=URL [transport=git|bundle] [run=ID] [samples=N]
#                   [trust=FPR]...
#
# Installs the release into a throwaway home SBX (mktemp -d next to the payload directory, removed
# at the end) and never into the real one:
#   1. sha256 of the real home's managed paths (the stubs, .gitconfig, .ssh/config, their .local
#      files, ~/.mu2edaq/current, state/{history.log,home-id,latest}, the clone's HEAD and the
#      names under ~/.mu2edaq);
#   1b. the baseline (contract 1.7): the smoke commands of step 5 with an EMPTY throwaway home BASE
#      (a second mktemp -d, removed after it), so only the system rc files run (/etc/profile ...),
#      never the account's own or legacy ones; same environment and bounds as step 5;
#   2. transport into SBX/.mu2edaq/bootstrap (git or bundle) and checkout of the tag (HEAD = SHA);
#   3. HOME=SBX .../mu2edaq-dotfiles install --home SBX --version vX.Y.Z --yes --json --no-packages
#      --deploy-run ID --trust-fingerprint FPR... (HOME points at SBX so nothing can reach the real
#      home; no packages step, whose installers write to $HOME);
#   4. HOME=SBX .../mu2edaq-dotfiles verify --home SBX --json;
#   5. smoke logins, each env -i HOME=SBX KRB5CCNAME=FILE:SBX/krb5cc MU2EDAQ_DOTFILES_NO_NETWORK=1
#      bounded to 20 s, stdin /dev/null: bash -l -i, sh -l, tcsh -l (when installed), bash -c true;
#      N samples each (samples=N, 1-20, default 5; no further sample once the command's samples
#      took 20 s together, so a timed-out one is the last), recording per command the exit status (the
#      first non-zero one), every sample's milliseconds, the largest stdout/stderr byte counts and
#      the first 512 bytes of the first sample's stdout and stderr;
#   6. HOME=SBX ... uninstall --yes;
#   7. the sha256 of step 1 again: real_home.unchanged must be true.
# stdout: one JSON object, schema mu2edaq-bootstrap/sandbox/2 (smoke[]: cmd, interactive,
# available, rc, samples_ms, stdout_bytes, stderr_bytes, stdout_head, stderr_head, baseline{the
# same without cmd}; a shell that is not installed: available false and nothing else). Exit
# status: 0 when everything passed; 7 when a smoke login failed (every installed sample must exit
# 0; the non-interactive sh -l and bash -c true must print 0 bytes on stdout and stderr); 1 when
# the real home changed; else the install's status (4, 5, 6) or 2 on usage. The baseline never
# fails the run; the operator side compares the two (added time, gate G2).

_s_version='' _s_commit='' _s_url='' _s_tr=git _s_run='' _s_trust='' _s_samples=5
for _s_arg in "$@"; do
    case $_s_arg in
    version=v[0-9]*) _s_version=${_s_arg#*=} ;;
    commit=*) _s_commit=${_s_arg#*=} ;;
    url=*) _s_url=${_s_arg#*=} ;;
    transport=git | transport=bundle) _s_tr=${_s_arg#*=} ;;
    run=*) _s_run=${_s_arg#*=} ;;
    samples=[1-9] | samples=1[0-9] | samples=20) _s_samples=${_s_arg#*=} ;;
    trust=*)
        _s_f=${_s_arg#*=}
        case $_s_f in
        *[!0-9A-Fa-f]* | '')
            _mdq_log "invalid trust fingerprint: $_s_f"
            exit 2
            ;;
        esac
        _s_trust="$_s_trust $_s_f"
        ;;
    *)
        _mdq_log "unknown argument: $_s_arg"
        exit 2
        ;;
    esac
done
if [ -z "$_s_version" ] || [ -z "$_s_commit" ] || [ -z "$_s_url" ]; then
    _mdq_log "usage: sandbox.sh version=vX.Y.Z commit=SHA url=URL [options]"
    exit 2
fi

# _s_real_hash: one sha256 over the real home's managed paths (content, or "absent", per path).
_s_real_hash() {
    for _s_p in .bashrc .bash_profile .bash_logout .profile .cshrc .login .logout .gitconfig \
        .gitconfig.local .ssh/config .ssh/config.local .mu2edaq/state/history.log .mu2edaq/state/home-id \
        .mu2edaq/state/latest .mu2edaq/bootstrap/.git/HEAD; do
        if [ -f "$HOME/$_s_p" ]; then
            printf '%s %s\n' "$_s_p" "$(_mdq_sha256 "$HOME/$_s_p")"
        else
            printf '%s absent\n' "$_s_p"
        fi
    done
    printf 'current %s\n' "$(readlink "$HOME/.mu2edaq/current" 2>/dev/null)"
    if [ -d "$HOME/.mu2edaq" ]; then
        (cd "$HOME/.mu2edaq" 2>/dev/null && find . -maxdepth 2 2>/dev/null | LC_ALL=C sort)
    fi
}

# _s_rmhome DIR: remove a throwaway home made below (only a path with the expected name).
_s_rmhome() {
    case ${1:-} in
    */mu2edaq-sbx.????????) rm -rf "$1" ;;
    esac
}

# _s_keyof CMD: sets _s_key, a variable-name form of the smoke command CMD.
_s_keyof() {
    case $1 in
    "bash -l -i") _s_key=bash_l_i ;;
    "sh -l") _s_key=sh_l ;;
    "tcsh -l") _s_key=tcsh_l ;;
    *) _s_key=bash_c_true ;;
    esac
}

# _s_head FILE: the first 512 bytes of FILE (NUL bytes dropped) as a JSON string literal.
_s_head() {
    dd bs=512 count=1 <"$1" 2>/dev/null | tr -d '\000' >"$1.head"
    _mdq_jfile "$1.head"
}

# _s_measure HOME CMD: up to _s_samples timed runs of the smoke command CMD ("bash -l -i", "sh -l",
# "tcsh -l", "bash -c true") with HOME, each env -i ... bounded to 20 s with stdin /dev/null; no
# further sample once the samples took 20 s together (a timed-out one alone). Sets _s_m (the JSON
# members rc, samples_ms, stdout_bytes, stderr_bytes, stdout_head, stderr_head), _s_m_rc (the first
# non-zero exit status, else 0) and _s_m_out (the largest stdout + stderr byte count of a sample).
_s_measure() {
    _s_mh=$1
    case $2 in
    "bash -l -i") set -- bash -l -i ;;
    "sh -l") set -- sh -l ;;
    "tcsh -l") set -- tcsh -l ;;
    *) set -- bash -c true ;;
    esac
    _s_m_rc=0 _s_m_out=0 _s_ml='' _s_mob=0 _s_meb=0 _s_mn=0 _s_mtot=0 _s_mhead=''
    while [ "$_s_mn" -lt "$_s_samples" ] && [ "$_s_mtot" -lt 20000 ]; do
        _s_t0=$(_mdq_now_ms)
        _mdq_to 20 env -i HOME="$_s_mh" USER="${USER:-}" LOGNAME="${LOGNAME:-}" SHELL="${SHELL:-/bin/sh}" \
            PATH=/usr/bin:/bin TERM=dumb KRB5CCNAME="FILE:$_s_mh/krb5cc" MU2EDAQ_DOTFILES_NO_NETWORK=1 "$@" \
            </dev/null >"$_s_w/smoke.out" 2>"$_s_w/smoke.err"
        _s_src=$?
        _s_t1=$(_mdq_now_ms)
        _s_ms=$((_s_t1 - _s_t0))
        _s_ml="$_s_ml${_s_ml:+,}$_s_ms"
        _s_mtot=$((_s_mtot + _s_ms))
        _s_mn=$((_s_mn + 1))
        _s_ob=$(wc -c <"$_s_w/smoke.out" | tr -d ' ')
        _s_eb=$(wc -c <"$_s_w/smoke.err" | tr -d ' ')
        [ "$_s_ob" -le "$_s_mob" ] || _s_mob=$_s_ob
        [ "$_s_eb" -le "$_s_meb" ] || _s_meb=$_s_eb
        [ $((_s_ob + _s_eb)) -le "$_s_m_out" ] || _s_m_out=$((_s_ob + _s_eb))
        if [ -z "$_s_mhead" ]; then
            _s_mhead=",\"stdout_head\":$(_s_head "$_s_w/smoke.out"),\"stderr_head\":$(_s_head "$_s_w/smoke.err")"
        fi
        if [ "$_s_src" != 0 ] && [ "$_s_m_rc" = 0 ]; then
            _s_m_rc=$_s_src
        fi
    done
    _s_m="\"rc\":$(_mdq_jint "$_s_m_rc"),\"samples_ms\":[$_s_ml],\"stdout_bytes\":$(_mdq_jint "$_s_mob"),"
    _s_m="$_s_m\"stderr_bytes\":$(_mdq_jint "$_s_meb")$_s_mhead"
}

_s_sbx='' _s_base='' _s_w=''
# Set by _mdq_transport (lib.sh).
_mdq_clone_action='' _mdq_head=''
# shellcheck disable=SC2317,SC2329  # invoked by the EXIT trap
_s_cleanup() {
    _s_rmhome "$_s_sbx"
    _s_rmhome "$_s_base"
    _mdq_rmwork "$_s_w"
}
trap _s_cleanup EXIT
_s_w=$(_mdq_work sandbox) || _s_w=''
if [ -z "$_s_w" ]; then
    printf '{"schema":"mu2edaq-bootstrap/sandbox/2","error":"cannot create a scratch directory"}\n'
    exit 4
fi
_s_sbx=$(mktemp -d "${_s_w%/*}/mu2edaq-sbx.XXXXXXXX" 2>/dev/null) || _s_sbx=''
if [ -z "$_s_sbx" ] || [ ! -d "$_s_sbx" ]; then
    printf '{"schema":"mu2edaq-bootstrap/sandbox/2","error":"cannot create the sandbox home"}\n'
    exit 4
fi
chmod 0700 "$_s_sbx"
_s_real_hash >"$_s_w/before"
_s_before=$(_mdq_sha256 "$_s_w/before")

# 1b. The baseline: the same smoke commands with an empty throwaway home (system rc files only).
_s_cmds="bash -l -i|sh -l|tcsh -l|bash -c true"
_s_base=$(mktemp -d "${_s_w%/*}/mu2edaq-sbx.XXXXXXXX" 2>/dev/null) || _s_base=''
if [ -n "$_s_base" ] && [ -d "$_s_base" ]; then
    chmod 0700 "$_s_base"
    _s_oifs=$IFS
    IFS='|'
    for _s_cmd in $_s_cmds; do
        IFS=$_s_oifs
        _s_keyof "$_s_cmd"
        if [ "$_s_cmd" = "tcsh -l" ] && ! command -v tcsh >/dev/null 2>&1; then
            continue
        fi
        _s_measure "$_s_base" "$_s_cmd"
        eval "_s_base_$_s_key=\$_s_m"
    done
    IFS=$_s_oifs
    _s_rmhome "$_s_base"
    _s_base=''
fi

_s_irc='' _s_vrc='' _s_urc='' _s_stage=transport _s_rc=0
mkdir "$_s_sbx/.mu2edaq" && chmod 0750 "$_s_sbx/.mu2edaq"
_s_clone=$_s_sbx/.mu2edaq/bootstrap
if ! command -v git >/dev/null 2>&1; then
    _s_rc=4
    _mdq_log "git is not installed on this host"
else
    _mdq_transport "$_s_tr" "$_s_url" "$_s_version" "$_s_commit" "$_s_clone"
    _s_rc=$?
fi
_s_tool=$_s_clone/runtime/bin/mu2edaq-dotfiles
if [ "$_s_rc" = 0 ]; then
    _s_stage=install
    set -- install --home "$_s_sbx" --version "$_s_version" --yes --json --no-packages
    [ -z "$_s_run" ] || set -- "$@" --deploy-run "$_s_run"
    for _s_f in $_s_trust; do
        set -- "$@" --trust-fingerprint "$_s_f"
    done
    env HOME="$_s_sbx" /bin/sh "$_s_tool" "$@" >"$_s_w/install.json" 2>"$_s_w/install.err"
    _s_irc=$?
    cat "$_s_w/install.err" >&2
    _s_rc=$(_mdq_tool_rc "$_s_irc")
    [ "$_s_rc" != 1 ] || _s_rc=0
fi

_s_smoke=''
if [ "$_s_rc" = 0 ]; then
    _s_stage=verify
    if [ -f "$_s_sbx/.mu2edaq/current/bin/mu2edaq-dotfiles" ]; then
        env HOME="$_s_sbx" /bin/sh "$_s_sbx/.mu2edaq/current/bin/mu2edaq-dotfiles" verify --home "$_s_sbx" --json \
            >"$_s_w/verify.json" 2>"$_s_w/verify.err"
        _s_vrc=$?
    fi
    _s_stage=smoke
    _s_sep=''
    _s_oifs=$IFS
    IFS='|'
    for _s_cmd in $_s_cmds; do
        IFS=$_s_oifs
        _s_keyof "$_s_cmd"
        _s_int=false
        case $_s_cmd in "bash -l -i" | "tcsh -l") _s_int=true ;; esac
        _s_smoke="$_s_smoke$_s_sep{\"cmd\":$(_mdq_jstr "$_s_cmd"),\"interactive\":$_s_int,"
        _s_sep=,
        if [ "$_s_cmd" = "tcsh -l" ] && ! command -v tcsh >/dev/null 2>&1; then
            _s_smoke="$_s_smoke\"available\":false}"
            continue
        fi
        _s_measure "$_s_sbx" "$_s_cmd"
        eval "_s_b=\${_s_base_$_s_key:-}"
        _s_smoke="$_s_smoke\"available\":true,$_s_m,\"baseline\":"
        if [ -n "$_s_b" ]; then _s_smoke="$_s_smoke{$_s_b}}"; else _s_smoke="${_s_smoke}null}"; fi
        if [ "$_s_m_rc" != 0 ]; then
            _s_rc=7
        elif [ "$_s_int" = false ] && [ "$_s_m_out" != 0 ]; then
            _s_rc=7 # a non-interactive shell printed something: scp, rsync and otsdaq break on it
        fi
    done
    IFS=$_s_oifs
    _s_stage=uninstall
    env HOME="$_s_sbx" /bin/sh "$_s_tool" uninstall --yes >"$_s_w/uninstall.out" 2>"$_s_w/uninstall.err"
    _s_urc=$?
fi

_s_real_hash >"$_s_w/after"
_s_after=$(_mdq_sha256 "$_s_w/after")
_s_same=0
[ "$_s_before" = "$_s_after" ] && _s_same=1
if [ "$_s_same" = 0 ]; then
    _mdq_log "the real home changed during the sandbox run"
    diff "$_s_w/before" "$_s_w/after" >&2
    [ "$_s_rc" != 0 ] || _s_rc=1
fi
printf '{"schema":"mu2edaq-bootstrap/sandbox/2","account":%s,"version":%s,"transport":%s,"stage":%s,' \
    "$(_mdq_jopt "${USER:-}")" "$(_mdq_jstr "$_s_version")" "$(_mdq_jstr "$_s_tr")" "$(_mdq_jstr "$_s_stage")"
printf '"samples":%s,' "$(_mdq_jint "$_s_samples")"
printf '"clone":{"action":%s,"head":%s},' "$(_mdq_jopt "$_mdq_clone_action")" "$(_mdq_jopt "$_mdq_head")"
printf '"install":{"rc":%s,"json":%s},' "$(_mdq_jint "$_s_irc")" "$(_mdq_jfile "$_s_w/install.json")"
printf '"verify":{"rc":%s,"json":%s},' "$(_mdq_jint "$_s_vrc")" "$(_mdq_jfile "$_s_w/verify.json")"
printf '"smoke":[%s],"uninstall":{"rc":%s},' "$_s_smoke" "$(_mdq_jint "$_s_urc")"
printf '"real_home":{"before":%s,"after":%s,"unchanged":%s}}\n' "$(_mdq_jopt "$_s_before")" \
    "$(_mdq_jopt "$_s_after")" "$(_mdq_jbool "$_s_same")"
exit "$_s_rc"
