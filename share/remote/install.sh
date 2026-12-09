# shellcheck shell=sh
# Account script "install" (stream C; DESIGN C.1 step 4b, INTERFACES 8, 11, 14.3). POSIX sh;
# deploy prepends share/remote/lib.sh.
#
# Usage: install.sh version=vX.Y.Z commit=SHA url=URL [transport=git|bundle] [on_drift=P]
#                   [run=ID] [trust=FPR]... [host_class=C] [allow_downgrade=1] [dry_run=1]
#
# Normal mode:
#   1. checks: the home exists and is writable, git is installed, the payload has a staged tree;
#   2. transport: git (clone or fetch URL into ~/.mu2edaq/bootstrap) or bundle (the payload's
#      bundle/mu2edaq-bootstrap.bundle, then origin points at URL); checkout --detach of the tag;
#      HEAD must equal SHA (else exit 6, E_TAG_MISMATCH);
#   3. the install, run with /bin/sh by the tooling that anchors trust (INTERFACES 11, A4 hand-off R7):
#      - a release is installed (~/.mu2edaq/current, else the newest complete release when current is
#        broken): ITS ~/.mu2edaq/current/bin/mu2edaq-dotfiles install --source ~/.mu2edaq/bootstrap
#        --version vX.Y.Z ..., so the installed verifier and the pinned list state/trust-pinned check the
#        candidate; a tampered candidate (say, a mu2edaq-verify-tag that always says ok) cannot vouch for
#        itself. --trust-fingerprint is passed only when no pinned list exists yet (a dev install);
#      - no complete release in the home (a first install, or a reinstall after uninstall): the clone's
#        own ~/.mu2edaq/bootstrap/runtime/bin/mu2edaq-dotfiles install --version vX.Y.Z ..., as for any
#        first install; trust comes from the pinned list uninstall kept, else from --trust-fingerprint
#        FPR... (the deploy checkout's config/release-signers.fpr: the only case it is used). The work
#        tree must be clean (no modified, deleted or untracked file; else exit 4, E_CLONE_BROKEN):
#        "checkout --detach" keeps local changes to files the commits share, and the tool that runs
#        here is the work tree's, not the verified commit's (INTERFACES 17.1 OD-2);
#      common options: --yes --json --on-drift P --deploy-run ID [--host-class C] [--allow-downgrade];
#   4. the staged status --json --no-network (post-state) and the installed verify --json.
# Dry-run mode (dry_run=1): no clone and no change; the staged tool runs
#   install --dry-run --json --yes --source <payload tree> --allow-unsigned-dev --no-network ...
#
# stdout: one JSON object, schema mu2edaq-bootstrap/install-session/1; the tools' own JSON is
# embedded as strings (install.json, post_status.json, verify.json). Exit status: the install's
# (0, 1 warnings, 3 lock busy, 5 network, 6 trust, 7 smoke), or 4 when a check failed, 2 on usage.

_i_version='' _i_commit='' _i_url='' _i_tr=git _i_drift=abort _i_run='' _i_class=''
_i_down=0 _i_dry=0 _i_trust=''
for _i_arg in "$@"; do
    case $_i_arg in
    version=v[0-9]*.[0-9]*.[0-9]*) _i_version=${_i_arg#*=} ;;
    commit=*) _i_commit=${_i_arg#*=} ;;
    url=*) _i_url=${_i_arg#*=} ;;
    transport=git | transport=bundle) _i_tr=${_i_arg#*=} ;;
    on_drift=abort | on_drift=backup | on_drift=keep) _i_drift=${_i_arg#*=} ;;
    run=*) _i_run=${_i_arg#*=} ;;
    host_class=*) _i_class=${_i_arg#*=} ;;
    allow_downgrade=1) _i_down=1 ;;
    dry_run=1) _i_dry=1 ;;
    trust=*)
        _i_f=${_i_arg#*=}
        case $_i_f in
        *[!0-9A-Fa-f]* | '')
            _mdq_log "invalid trust fingerprint: $_i_f"
            exit 2
            ;;
        esac
        [ ${#_i_f} -eq 40 ] || {
            _mdq_log "invalid trust fingerprint: $_i_f"
            exit 2
        }
        _i_trust="$_i_trust $_i_f"
        ;;
    *)
        _mdq_log "unknown argument: $_i_arg"
        exit 2
        ;;
    esac
done
if [ -z "$_i_version" ] || { [ "$_i_dry" = 0 ] && { [ -z "$_i_commit" ] || [ -z "$_i_url" ]; }; }; then
    _mdq_log "usage: install.sh version=vX.Y.Z commit=SHA url=URL [options]"
    exit 2
fi
case $_i_version in
*[!v0-9.]*)
    _mdq_log "invalid version: $_i_version"
    exit 2
    ;;
esac

_i_clone=$HOME/.mu2edaq/bootstrap
_i_staged=$(_mdq_staged)
_i_w=''
# installed: the trusted tooling of an installed release verifies; candidate: a first install (step 3).
_i_installer=''
# Set by _mdq_transport (lib.sh).
_mdq_clone_action='' _mdq_head=''

# _i_out RESULT CODE ERROR [RC]: print the session JSON (embedding whatever the steps produced).
_i_install_rc='' _i_post_rc='' _i_verify_rc=''
_i_out() {
    printf '{"schema":"mu2edaq-bootstrap/install-session/1","account":%s,"version":%s,"transport":%s,"dry_run":%s,' \
        "$(_mdq_jopt "${USER:-}")" "$(_mdq_jstr "$_i_version")" "$(_mdq_jstr "$_i_tr")" "$(_mdq_jbool "$_i_dry")"
    printf '"result":%s,"code":%s,"error":%s,"installer":%s,' "$(_mdq_jstr "$1")" "$(_mdq_jopt "$2")" \
        "$(_mdq_jopt "$3")" "$(_mdq_jopt "$_i_installer")"
    if [ -n "$_mdq_clone_action" ]; then
        printf '"clone":{"action":%s,"head":%s},' "$(_mdq_jstr "$_mdq_clone_action")" "$(_mdq_jopt "$_mdq_head")"
    else
        printf '"clone":null,'
    fi
    printf '"install":{"rc":%s,"json":%s},' "$(_mdq_jint "$_i_install_rc")" "$(_mdq_jfile "${_i_w:-/nonexistent}/install.json")"
    printf '"post_status":{"rc":%s,"json":%s},' "$(_mdq_jint "$_i_post_rc")" "$(_mdq_jfile "${_i_w:-/nonexistent}/post.json")"
    printf '"verify":{"rc":%s,"json":%s}}\n' "$(_mdq_jint "$_i_verify_rc")" "$(_mdq_jfile "${_i_w:-/nonexistent}/verify.json")"
}

trap '_mdq_rmwork "$_i_w"' EXIT
if [ -z "$HOME" ] || [ ! -d "$HOME" ]; then
    _i_out precondition E_HOME_MISSING "the home directory does not exist"
    exit 4
fi
if [ ! -w "$HOME" ]; then
    _i_out precondition E_HOME_NOT_WRITABLE "the home directory is not writable by $USER"
    exit 4
fi
if [ -z "$_i_staged" ]; then
    _i_out precondition E_PAYLOAD "the payload has no staged mu2edaq-dotfiles"
    exit 4
fi
_i_w=$(_mdq_work install) || _i_w=''
if [ -z "$_i_w" ]; then
    _i_out precondition E_PAYLOAD "cannot create a scratch directory"
    exit 4
fi

if [ "$_i_dry" = 1 ]; then
    set -- install --dry-run --json --yes --source "$MU2EDAQ_PAYLOAD_TREE" --allow-unsigned-dev --no-network \
        --on-drift "$_i_drift"
    [ -z "$_i_run" ] || set -- "$@" --deploy-run "$_i_run"
    [ -z "$_i_class" ] || set -- "$@" --host-class "$_i_class"
    /bin/sh "$_i_staged" "$@" >"$_i_w/install.json" 2>"$_i_w/install.err"
    _i_install_rc=$?
    cat "$_i_w/install.err" >&2
    _i_rc=$(_mdq_tool_rc "$_i_install_rc")
    case $_i_rc in
    0 | 1) _i_out dry-run '' '' ;;
    3) _i_out lock-busy '' "install.lock is held" ;;
    *) _i_out failed E_INSTALL_FAILED "install --dry-run exited $_i_install_rc" ;;
    esac
    exit "$_i_rc"
fi

if ! command -v git >/dev/null 2>&1; then
    _i_out precondition E_GIT_MISSING "git is not installed on this host"
    exit 4
fi
if [ ! -d "$HOME/.mu2edaq" ]; then
    if ! mkdir "$HOME/.mu2edaq" || ! chmod 0750 "$HOME/.mu2edaq"; then
        _i_out precondition E_HOME_NOT_WRITABLE "cannot create ~/.mu2edaq"
        exit 4
    fi
fi
_mdq_transport "$_i_tr" "$_i_url" "$_i_version" "$_i_commit" "$_i_clone"
_i_trc=$?
case $_i_trc in
0) ;;
5)
    _i_out failed E_NETWORK "cannot transfer $_i_version ($_i_tr transport)"
    exit 5
    ;;
6)
    _i_out failed E_TAG_MISMATCH "HEAD of the clone is not the release commit"
    exit 6
    ;;
*)
    _i_out failed E_CLONE_BROKEN "cannot prepare ~/.mu2edaq/bootstrap at $_i_version"
    exit 4
    ;;
esac

# _i_release_ok DIR: DIR is a complete activated release with the installer and the verifier.
_i_release_ok() {
    [ -f "$1/INSTALLED.sh" ] && [ -f "$1/MANIFEST" ] && [ -f "$1/bin/mu2edaq-dotfiles" ] &&
        [ -f "$1/libexec/mu2edaq-verify-tag" ]
}
# Step 3: which tooling verifies and installs (see the header). The newest complete release by the UTC
# suffix of its id stands in for a broken current, as "mu2edaq-dotfiles repair" would pick it.
_i_rel=''
if [ -d "$HOME/.mu2edaq/current" ] && _i_release_ok "$HOME/.mu2edaq/current"; then
    _i_rel=$HOME/.mu2edaq/current
else
    _i_best='' _i_bn=0
    for _i_d in "$HOME"/.mu2edaq/releases/*; do
        if [ ! -d "$_i_d" ] || [ -L "$_i_d" ] || ! _i_release_ok "$_i_d"; then continue; fi
        # <tag>-YYYYMMDDTHHMMSSZ: the stamp as a 14-digit number
        _i_n=${_i_d##*-}
        _i_n=${_i_n%Z}
        _i_n=${_i_n%%T*}${_i_n#*T}
        case $_i_n in *[!0-9]* | '') continue ;; esac
        [ ${#_i_n} -eq 14 ] || continue
        if [ "$_i_n" -gt "$_i_bn" ]; then
            _i_best=$_i_d _i_bn=$_i_n
        fi
    done
    _i_rel=$_i_best
fi
_i_pinned=0
grep -Eq '^[0-9A-Fa-f]{40}' "$HOME/.mu2edaq/state/trust-pinned/signers.fpr" 2>/dev/null && _i_pinned=1
set -- install --version "$_i_version" --yes --json --on-drift "$_i_drift"
if [ -n "$_i_rel" ]; then
    _i_installer=installed
    _i_tool=$_i_rel/bin/mu2edaq-dotfiles
    set -- "$@" --source "$_i_clone"
else
    _i_installer=candidate
    _i_tool=$_i_clone/runtime/bin/mu2edaq-dotfiles
    # The clone's own tool runs: its work tree must be the release commit, byte for byte (step 3).
    if ! _i_dirty=$(_mdq_git 120 --no-optional-locks -C "$_i_clone" status --porcelain --untracked-files=all 2>/dev/null); then
        _i_out failed E_CLONE_BROKEN "cannot read the state of the work tree of ~/.mu2edaq/bootstrap"
        exit 4
    fi
    if [ -n "$_i_dirty" ]; then
        _i_n=$(printf '%s\n' "$_i_dirty" | wc -l | tr -d ' ')
        _mdq_log "local changes in $_i_clone: $(printf '%s\n' "$_i_dirty" | head -n 5 | tr '\n' ' ')"
        _i_out failed E_CLONE_BROKEN "the work tree of ~/.mu2edaq/bootstrap has $_i_n locally changed or untracked path(s); a first install runs the clone's own tool, which must be the release commit: move the clone aside and deploy again"
        exit 4
    fi
fi
[ -z "$_i_run" ] || set -- "$@" --deploy-run "$_i_run"
[ -z "$_i_class" ] || set -- "$@" --host-class "$_i_class"
[ "$_i_down" = 0 ] || set -- "$@" --allow-downgrade
if [ "$_i_pinned" = 0 ]; then
    # Only an account without a pinned list yet takes the deploy checkout's fingerprints (INTERFACES 11).
    for _i_f in $_i_trust; do
        set -- "$@" --trust-fingerprint "$_i_f"
    done
fi
_mdq_log "install $_i_version with the $_i_installer tooling ($_i_tool)"
/bin/sh "$_i_tool" "$@" >"$_i_w/install.json" 2>"$_i_w/install.err"
_i_install_rc=$?
cat "$_i_w/install.err" >&2

/bin/sh "$_i_staged" status --json --no-network >"$_i_w/post.json" 2>"$_i_w/post.err"
_i_post_rc=$?
if [ -f "$HOME/.mu2edaq/current/bin/mu2edaq-dotfiles" ]; then
    /bin/sh "$HOME/.mu2edaq/current/bin/mu2edaq-dotfiles" verify --json >"$_i_w/verify.json" 2>"$_i_w/verify.err"
    _i_verify_rc=$?
fi

_i_rc=$(_mdq_tool_rc "$_i_install_rc")
case $_i_rc in
0 | 1) _i_out installed '' '' ;;
3) _i_out lock-busy '' "install.lock is held" ;;
5) _i_out failed E_NETWORK "mu2edaq-dotfiles install exited 5 (network)" ;;
6) _i_out failed E_TRUST "mu2edaq-dotfiles install exited 6 (trust or verification failed)" ;;
7) _i_out failed E_RC_SYNTAX "mu2edaq-dotfiles install exited 7 (smoke test failed; nothing activated)" ;;
*) _i_out failed E_INSTALL_FAILED "mu2edaq-dotfiles install exited $_i_install_rc" ;;
esac
exit "$_i_rc"
