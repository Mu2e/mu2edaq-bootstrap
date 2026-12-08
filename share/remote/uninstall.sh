# shellcheck shell=sh
# Account script "uninstall" (stream C; DESIGN C.1 "Rollback and emergencies"). POSIX sh; deploy
# prepends share/remote/lib.sh.
#
# Usage: uninstall.sh [restore=latest|UTC] [run=ID]
# Runs the staged release's mu2edaq-dotfiles (INTERFACES 8):
#   status --json --no-network (pre-state), uninstall [--restore latest|UTC] --yes, status again.
# restore=UTC names a backup directory ~/.mu2edaq/backups/UTC (rollback of a target whose legacy
# files the deploy's install displaced); without restore= the managed files are removed and
# nothing is restored.
# stdout: one JSON object, schema mu2edaq-bootstrap/uninstall-session/1, with the tools' JSON
# embedded as strings. Exit status: uninstall's (0, 1, 3 lock busy, 4 ...); 4 without a staged tree.

_u_restore='' _u_run=''
for _u_arg in "$@"; do
    case $_u_arg in
    restore=latest | restore=[0-9]*T*Z) _u_restore=${_u_arg#*=} ;;
    run=*) _u_run=${_u_arg#*=} ;;
    *)
        _mdq_log "unknown argument: $_u_arg"
        exit 2
        ;;
    esac
done
_u_staged=$(_mdq_staged)
if [ -z "$_u_staged" ]; then
    printf '{"schema":"mu2edaq-bootstrap/uninstall-session/1","error":"the payload has no staged mu2edaq-dotfiles"}\n'
    _mdq_log "the payload has no staged mu2edaq-dotfiles"
    exit 4
fi
_u_w=$(_mdq_work uninstall) || _u_w=''
trap '_mdq_rmwork "$_u_w"' EXIT
if [ -z "$_u_w" ]; then
    printf '{"schema":"mu2edaq-bootstrap/uninstall-session/1","error":"cannot create a scratch directory"}\n'
    exit 4
fi
/bin/sh "$_u_staged" status --json --no-network >"$_u_w/pre.json" 2>"$_u_w/pre.err"
_u_prc=$?
set -- uninstall --yes
[ -z "$_u_restore" ] || set -- uninstall --restore "$_u_restore" --yes
/bin/sh "$_u_staged" "$@" >"$_u_w/uninstall.out" 2>"$_u_w/uninstall.err"
_u_urc=$?
cat "$_u_w/uninstall.err" >&2
/bin/sh "$_u_staged" status --json --no-network >"$_u_w/post.json" 2>"$_u_w/post.err"
_u_src=$?
printf '{"schema":"mu2edaq-bootstrap/uninstall-session/1","account":%s,"restore":%s,"run":%s,' \
    "$(_mdq_jopt "${USER:-}")" "$(_mdq_jopt "$_u_restore")" "$(_mdq_jopt "$_u_run")"
printf '"pre_status":{"rc":%s,"json":%s},' "$(_mdq_jint "$_u_prc")" "$(_mdq_jfile "$_u_w/pre.json")"
printf '"uninstall":{"rc":%s,"out":%s},' "$(_mdq_jint "$_u_urc")" "$(_mdq_jfile "$_u_w/uninstall.out")"
printf '"post_status":{"rc":%s,"json":%s}}\n' "$(_mdq_jint "$_u_src")" "$(_mdq_jfile "$_u_w/post.json")"
exit "$(_mdq_tool_rc "$_u_urc")"
