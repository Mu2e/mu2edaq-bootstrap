# shellcheck shell=sh
# Account script "status" (stream C; INTERFACES 14.3). POSIX sh, self-contained: deploy runs it as
# it is and the report tool may build it with payload.remote_script("status").
#
# Usage: status.sh [ARGS...]
# Runs the staged release's own status, /bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles"
# status --json ARGS... (for example --no-network, --operator-principal P), so every home is
# described by one schema (mu2edaq-dotfiles/status/1, INTERFACES 9.4) whatever is installed there.
# stdout is that tool's JSON, unchanged. Exit status: the tool's (0 clean, 1 drift or warnings, ...);
# 4 when the payload has no staged tree. The reserved payload codes 100-105 are mapped to 4.

_st_tool=${MU2EDAQ_PAYLOAD_TREE:-}/runtime/bin/mu2edaq-dotfiles
if [ -z "${MU2EDAQ_PAYLOAD_TREE:-}" ] || [ ! -f "$_st_tool" ]; then
    printf '{"schema":"mu2edaq-bootstrap/error/1","kind":"status","error":"the payload has no staged mu2edaq-dotfiles"}\n'
    printf 'mu2edaq-status: the payload has no staged mu2edaq-dotfiles\n' >&2
    exit 4
fi
/bin/sh "$_st_tool" status --json "$@"
_st_rc=$?
case $_st_rc in
10[0-5]) exit 4 ;;
esac
exit "$_st_rc"
