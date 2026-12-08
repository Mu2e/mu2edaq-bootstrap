# shellcheck shell=sh
# Account script "disable" (stream C; DESIGN C.1 "Rollback and emergencies", INTERFACES 2, 3).
# POSIX sh; deploy prepends share/remote/lib.sh.
#
# Usage: disable.sh [per_host=1] [run=ID] [who=NAME]
# Creates the kill switch ~/.mu2edaq/disable (per_host=1: ~/.mu2edaq/disable.<shorthost>) with
# mkdir and a redirection only, so it works whatever the installed release looks like, and needs
# no payload tree. The deploy tool reaches the account through the root path (runuser, no rc file
# is read) or, without one, through a login whose remote command carries the stubs' out-of-band
# switch MU2EDAQ_DOTFILES_DISABLE=1. A history.log line is appended when the state directory exists.
# stdout: one JSON object, schema mu2edaq-bootstrap/switch/1. Exit status 0, 4 when the switch
# could not be set, 2 on usage.

_d_ph=0 _d_run=- _d_who=unknown
for _d_arg in "$@"; do
    case $_d_arg in
    per_host=1) _d_ph=1 ;;
    per_host=0) _d_ph=0 ;;
    run=*) _d_run=${_d_arg#*=} ;;
    who=*) _d_who=${_d_arg#*=} ;;
    *)
        _mdq_log "unknown argument: $_d_arg"
        exit 2
        ;;
    esac
done
case $_d_run$_d_who in
*[!A-Za-z0-9._@:+-]*)
    _mdq_log "run= and who= take [A-Za-z0-9._@:+-] only"
    exit 2
    ;;
esac
_mdq_switch disable "$_d_ph" "$_d_run" "$_d_who"
exit $?
