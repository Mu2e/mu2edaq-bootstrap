# shellcheck shell=sh
# Account script "sandbox" (stream C; DESIGN C.1 "Modes", C.4 S-01..S-08). POSIX sh; deploy
# prepends share/remote/lib.sh.
#
# Usage: sandbox.sh version=vX.Y.Z commit=SHA url=URL [transport=git|bundle] [run=ID] [trust=FPR]...
#
# Installs the release into a throwaway home SBX (mktemp -d next to the payload directory, removed
# at the end) and never into the real one:
#   1. sha256 of the real home's managed paths (the stubs, .gitconfig, .ssh/config, their .local
#      files, ~/.mu2edaq/current, state/{history.log,home-id,latest}, the clone's HEAD and the
#      names under ~/.mu2edaq);
#   2. transport into SBX/.mu2edaq/bootstrap (git or bundle) and checkout of the tag (HEAD = SHA);
#   3. HOME=SBX .../mu2edaq-dotfiles install --home SBX --version vX.Y.Z --yes --json --no-packages
#      --deploy-run ID --trust-fingerprint FPR... (HOME points at SBX so nothing can reach the real
#      home; no packages step, whose installers write to $HOME);
#   4. HOME=SBX .../mu2edaq-dotfiles verify --home SBX --json;
#   5. smoke logins, each env -i HOME=SBX KRB5CCNAME=FILE:SBX/krb5cc MU2EDAQ_DOTFILES_NO_NETWORK=1
#      bounded to 20 s, stdin /dev/null: bash -l -i, sh -l, tcsh -l (when installed), bash -c true;
#      recording rc, milliseconds and stdout/stderr bytes;
#   6. HOME=SBX ... uninstall --yes;
#   7. the sha256 of step 1 again: real_home.unchanged must be true.
# stdout: one JSON object, schema mu2edaq-bootstrap/sandbox/1. Exit status: 0 when everything
# passed; 7 when a smoke login failed (bash -c true must exit 0 with no output, the others must
# exit 0); 1 when the real home changed; else the install's status (4, 5, 6) or 2 on usage.

_s_version='' _s_commit='' _s_url='' _s_tr=git _s_run='' _s_trust=''
for _s_arg in "$@"; do
    case $_s_arg in
    version=v[0-9]*) _s_version=${_s_arg#*=} ;;
    commit=*) _s_commit=${_s_arg#*=} ;;
    url=*) _s_url=${_s_arg#*=} ;;
    transport=git | transport=bundle) _s_tr=${_s_arg#*=} ;;
    run=*) _s_run=${_s_arg#*=} ;;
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

_s_sbx='' _s_w=''
# Set by _mdq_transport (lib.sh).
_mdq_clone_action='' _mdq_head=''
# shellcheck disable=SC2317,SC2329  # invoked by the EXIT trap
_s_cleanup() {
    case $_s_sbx in
    */mu2edaq-sbx.????????) rm -rf "$_s_sbx" ;;
    esac
    _mdq_rmwork "$_s_w"
}
trap _s_cleanup EXIT
_s_w=$(_mdq_work sandbox) || _s_w=''
if [ -z "$_s_w" ]; then
    printf '{"schema":"mu2edaq-bootstrap/sandbox/1","error":"cannot create a scratch directory"}\n'
    exit 4
fi
_s_sbx=$(mktemp -d "${_s_w%/*}/mu2edaq-sbx.XXXXXXXX" 2>/dev/null) || _s_sbx=''
if [ -z "$_s_sbx" ] || [ ! -d "$_s_sbx" ]; then
    printf '{"schema":"mu2edaq-bootstrap/sandbox/1","error":"cannot create the sandbox home"}\n'
    exit 4
fi
chmod 0700 "$_s_sbx"
_s_real_hash >"$_s_w/before"
_s_before=$(_mdq_sha256 "$_s_w/before")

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
    for _s_cmd in "bash -l -i" "sh -l" "tcsh -l" "bash -c true"; do
        set -- "$_s_cmd"
        case $_s_cmd in
        "bash -l -i") set -- bash -l -i ;;
        "sh -l") set -- sh -l ;;
        "tcsh -l")
            command -v tcsh >/dev/null 2>&1 || continue
            set -- tcsh -l
            ;;
        *) set -- bash -c true ;;
        esac
        _s_t0=$(_mdq_now_ms)
        _mdq_to 20 env -i HOME="$_s_sbx" USER="${USER:-}" LOGNAME="${LOGNAME:-}" SHELL="${SHELL:-/bin/sh}" \
            PATH=/usr/bin:/bin TERM=dumb KRB5CCNAME="FILE:$_s_sbx/krb5cc" MU2EDAQ_DOTFILES_NO_NETWORK=1 "$@" \
            </dev/null >"$_s_w/smoke.out" 2>"$_s_w/smoke.err"
        _s_src=$?
        _s_t1=$(_mdq_now_ms)
        _s_ob=$(wc -c <"$_s_w/smoke.out" | tr -d ' ')
        _s_eb=$(wc -c <"$_s_w/smoke.err" | tr -d ' ')
        _s_smoke="$_s_smoke$_s_sep{\"cmd\":$(_mdq_jstr "$_s_cmd"),\"rc\":$(_mdq_jint "$_s_src"),\"ms\":$(_mdq_jint "$((_s_t1 - _s_t0))"),\"stdout_bytes\":$(_mdq_jint "$_s_ob"),\"stderr_bytes\":$(_mdq_jint "$_s_eb")}"
        _s_sep=,
        if [ "$_s_src" != 0 ]; then
            _s_rc=7
        elif [ "$_s_cmd" = "bash -c true" ] && [ "$_s_ob" != 0 ]; then
            _s_rc=7
        fi
    done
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
printf '{"schema":"mu2edaq-bootstrap/sandbox/1","account":%s,"version":%s,"transport":%s,"stage":%s,' \
    "$(_mdq_jopt "${USER:-}")" "$(_mdq_jstr "$_s_version")" "$(_mdq_jstr "$_s_tr")" "$(_mdq_jstr "$_s_stage")"
printf '"clone":{"action":%s,"head":%s},' "$(_mdq_jopt "$_mdq_clone_action")" "$(_mdq_jopt "$_mdq_head")"
printf '"install":{"rc":%s,"json":%s},' "$(_mdq_jint "$_s_irc")" "$(_mdq_jfile "$_s_w/install.json")"
printf '"verify":{"rc":%s,"json":%s},' "$(_mdq_jint "$_s_vrc")" "$(_mdq_jfile "$_s_w/verify.json")"
printf '"smoke":[%s],"uninstall":{"rc":%s},' "$_s_smoke" "$(_mdq_jint "$_s_urc")"
printf '"real_home":{"before":%s,"after":%s,"unchanged":%s}}\n' "$(_mdq_jopt "$_s_before")" \
    "$(_mdq_jopt "$_s_after")" "$(_mdq_jbool "$_s_same")"
exit "$_s_rc"
