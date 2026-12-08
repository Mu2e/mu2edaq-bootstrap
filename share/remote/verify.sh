# shellcheck shell=sh
# Account script "verify" (stream C; DESIGN C.1 steps 4c/4d, INTERFACES 14.3). POSIX sh; deploy
# prepends share/remote/lib.sh. Read-only: the shells it starts are non-interactive, which must
# print nothing and touch nothing (DESIGN B.1).
#
# Usage: verify.sh [--no-network]   (passed to the staged status)
#
# 1. the staged status: /bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" status --json;
# 2. the installed tool on this host, when there is one: ~/.mu2edaq/current/bin/mu2edaq-dotfiles
#    verify --json (integrity; exit 1 on drift);
# 3. "working host tools": non-interactive shells started the way sshd and scp start them, each
#    with env -i and bounded to 20 s, recording rc, milliseconds and stdout/stderr bytes:
#    bash -c true with SSH_CLIENT set (EL bash then reads ~/.bashrc), bash -l -c true,
#    sh -l -c true (reads ~/.profile) and, where tcsh is installed, tcsh -c true (reads ~/.cshrc).
# stdout: one JSON object, schema mu2edaq-bootstrap/verify-session/1. Exit status: 0 when the status
# succeeded, 1 when it reported drift or warnings, 4 without a staged tree.

for _v_arg in "$@"; do
    case $_v_arg in
    --no-network) ;;
    *)
        _mdq_log "unknown argument: $_v_arg"
        exit 2
        ;;
    esac
done
_v_staged=$(_mdq_staged)
if [ -z "$_v_staged" ]; then
    printf '{"schema":"mu2edaq-bootstrap/verify-session/1","error":"the payload has no staged mu2edaq-dotfiles"}\n'
    _mdq_log "the payload has no staged mu2edaq-dotfiles"
    exit 4
fi
_v_w=$(_mdq_work verify) || _v_w=''
trap '_mdq_rmwork "$_v_w"' EXIT
if [ -z "$_v_w" ]; then
    printf '{"schema":"mu2edaq-bootstrap/verify-session/1","error":"cannot create a scratch directory"}\n'
    exit 4
fi

/bin/sh "$_v_staged" status --json "$@" >"$_v_w/status.json" 2>"$_v_w/status.err"
_v_src=$?
_v_vrc=''
if [ -f "$HOME/.mu2edaq/current/bin/mu2edaq-dotfiles" ]; then
    /bin/sh "$HOME/.mu2edaq/current/bin/mu2edaq-dotfiles" verify --json >"$_v_w/verify.json" 2>"$_v_w/verify.err"
    _v_vrc=$?
fi

# _v_shell NAME SHELL ARGS...: one non-interactive shell; prints one JSON member.
_v_shell() {
    _v_n=$1
    shift
    _v_t0=$(_mdq_now_ms)
    _mdq_to 20 env -i HOME="$HOME" USER="${USER:-}" LOGNAME="${LOGNAME:-}" SHELL="${SHELL:-/bin/sh}" \
        PATH=/usr/bin:/bin TERM=dumb SSH_CLIENT='127.0.0.1 50022 22' "$@" </dev/null \
        >"$_v_w/sh.out" 2>"$_v_w/sh.err"
    _v_rc=$?
    _v_t1=$(_mdq_now_ms)
    _v_ob=$(wc -c <"$_v_w/sh.out" | tr -d ' ')
    _v_eb=$(wc -c <"$_v_w/sh.err" | tr -d ' ')
    _v_e1=$(sed -n '1p' "$_v_w/sh.err" | cut -c1-200)
    printf '%s:{"rc":%s,"ms":%s,"stdout_bytes":%s,"stderr_bytes":%s,"stderr_head":%s}' "$(_mdq_jstr "$_v_n")" \
        "$(_mdq_jint "$_v_rc")" "$(_mdq_jint "$((_v_t1 - _v_t0))")" "$(_mdq_jint "$_v_ob")" "$(_mdq_jint "$_v_eb")" \
        "$(_mdq_jopt "$_v_e1")"
}

printf '{"schema":"mu2edaq-bootstrap/verify-session/1","account":%s,' "$(_mdq_jopt "${USER:-}")"
printf '"status":{"rc":%s,"json":%s},' "$(_mdq_jint "$_v_src")" "$(_mdq_jfile "$_v_w/status.json")"
printf '"verify":{"rc":%s,"json":%s},' "$(_mdq_jint "$_v_vrc")" "$(_mdq_jfile "$_v_w/verify.json")"
printf '"shells":{'
_v_shell "bash -c true" bash -c true
if [ -x /bin/bash ] || command -v bash >/dev/null 2>&1; then
    printf ','
    _v_shell "bash -l -c true" bash -l -c true
fi
printf ','
_v_shell "sh -l -c true" sh -l -c true
if command -v tcsh >/dev/null 2>&1; then
    printf ','
    _v_shell "tcsh -c true" tcsh -c true
fi
printf '}}\n'
_v_rc=$(_mdq_tool_rc "$_v_src")
case $_v_rc in
0 | 1) exit "$_v_rc" ;;
*) exit 1 ;;
esac
