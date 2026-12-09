# shellcheck shell=sh
# Account script "probe" (stream C; DESIGN C.1 step 2, INTERFACES 14.3). POSIX sh; deploy prepends
# share/remote/lib.sh. Read-only: writes nothing in any home. Its only scratch directory (the
# isolated HOME of the tools' version probes, _mdq_isolated) lives next to the payload directory and
# is removed on exit.
#
# Usage: probe.sh [url=URL] ACCOUNT...
#
# Prints one JSON object (schema mu2edaq-bootstrap/probe/1) on stdout:
#   self, uid       the account running this script (login mode: the probe account; root mode:
#                   runuser runs it once per account, each as itself)
#   host            hostname, uname, os (/etc/os-release), selinux, puppet, tools (path and first
#                   line of the version output), ccache_default/ccache_type (krb5.conf), tmp_noexec,
#                   url_reachable (git ls-remote URL; only with url=)
#   accounts.NAME   for every ACCOUNT and for self: exists, uid, gid, home, shell, shell_ok,
#                   home_exists, home_stat {uid,gid,mode,inode}, owner_ok, fs {source,fstype,target}
#                   (findmnt -no SOURCE,FSTYPE,TARGET -T home, after the stat so that an automounted
#                   home is mounted), sessions (who), processes (ps by uid), and view: "self" or
#                   "foreign". Only a self view reads inside the home: writable, home_id
#                   (state/home-id), installed {release_id,version,commit}, lock, disabled,
#                   disabled_host, clone, legacy (rc files without the managed header). Other
#                   accounts' homes are never read, so login-mode and root-mode probes report
#                   the same facts for a given account.
# Exit status 0; 2 on a usage error.

_p_url=
_p_list=
for _p_arg in "$@"; do
    case $_p_arg in
    url=*) _p_url=${_p_arg#url=} ;;
    *=* | -*)
        _mdq_log "unknown argument: $_p_arg"
        exit 2
        ;;
    *[!a-z0-9_-]* | '')
        _mdq_log "invalid account name: $_p_arg"
        exit 2
        ;;
    *) _p_list="$_p_list $_p_arg" ;;
    esac
done
_p_self=$(id -un 2>/dev/null) || _p_self=
_p_uid=$(id -u 2>/dev/null) || _p_uid=
case " $_p_list " in
*" $_p_self "*) ;;
*) [ -z "$_p_self" ] || _p_list="$_p_list $_p_self" ;;
esac
_p_short=$(_mdq_short)

# Version probes run in a private scratch directory (_mdq_isolated), removed on exit: a tool's
# "--version" must not write into the home (gh >= 2.80 creates ~/.local/state/gh/device-id).
_p_vd=$(_mdq_work probe) || _p_vd=
trap '_mdq_rmwork "$_p_vd"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# _p_tool NAME [VERSION-COMMAND...]: one "name":{"path":..,"version":..} member.
_p_tool() {
    _p_tn=$1
    shift
    _p_tp=$(command -v "$_p_tn" 2>/dev/null) || _p_tp=
    case $_p_tp in /*) ;; *) _p_tp= ;; esac
    _p_tv=
    if [ -n "$_p_tp" ] && [ $# -gt 0 ]; then
        _p_tv=$(_mdq_isolated "$_p_vd" 5 "$@" 2>&1 | sed -n '1p' | tr -d '\000-\037' | cut -c1-120)
    fi
    printf '%s:{"path":%s,"version":%s}' "$(_mdq_jstr "$_p_tn")" "$(_mdq_jopt "$_p_tp")" "$(_mdq_jopt "$_p_tv")"
}

# _p_osval KEY: a value of /etc/os-release, quotes removed.
_p_osval() {
    [ -r /etc/os-release ] || return 0
    sed -n "s/^$1=//p" /etc/os-release | sed -n '1{s/^"//;s/"$//;s/^'"'"'//;s/'"'"'$//;p;}'
}

_p_host() {
    _p_sel=absent
    if command -v getenforce >/dev/null 2>&1; then
        _p_sel=$(_mdq_to 5 getenforce 2>/dev/null) || _p_sel=unknown
    fi
    _p_pup=absent
    if [ -x /opt/puppetlabs/bin/puppet ] || command -v puppet >/dev/null 2>&1; then
        _p_pup=installed
        if command -v systemctl >/dev/null 2>&1; then
            _p_pup=$(_mdq_to 5 systemctl is-active puppet 2>/dev/null) || :
            [ -n "$_p_pup" ] || _p_pup=unknown
        fi
    fi
    _p_cc=$(sed -n 's/^[[:space:]]*default_ccache_name[[:space:]]*=[[:space:]]*//p' \
        /etc/krb5.conf /etc/krb5.conf.d/* 2>/dev/null | sed -n '1p')
    _p_cct=FILE
    case $_p_cc in
    *:*) _p_cct=${_p_cc%%:*} ;;
    esac
    _p_noexec=
    if command -v findmnt >/dev/null 2>&1; then
        case ,$(_mdq_to 5 findmnt -no OPTIONS -T /tmp 2>/dev/null), in
        *,noexec,*) _p_noexec=1 ;;
        ,,) ;;
        *) _p_noexec=0 ;;
        esac
    fi
    _p_reach=
    if [ -n "$_p_url" ]; then
        if _mdq_git 20 ls-remote --heads "$_p_url" >/dev/null 2>&1; then _p_reach=1; else _p_reach=0; fi
    fi
    printf '"host":{"hostname":%s,"short":%s,"uname":%s,' \
        "$(_mdq_jopt "$(hostname 2>/dev/null)")" "$(_mdq_jopt "$_p_short")" "$(_mdq_jopt "$(uname -srm 2>/dev/null)")"
    printf '"os":{"id":%s,"version_id":%s,"pretty":%s},' \
        "$(_mdq_jopt "$(_p_osval ID)")" "$(_mdq_jopt "$(_p_osval VERSION_ID)")" "$(_mdq_jopt "$(_p_osval PRETTY_NAME)")"
    printf '"selinux":%s,"puppet":%s,"ccache_default":%s,"ccache_type":%s,"tmp_noexec":%s,"url_reachable":%s,' \
        "$(_mdq_jstr "$_p_sel")" "$(_mdq_jstr "$_p_pup")" "$(_mdq_jopt "$_p_cc")" "$(_mdq_jstr "$_p_cct")" \
        "$(_mdq_jbool "$_p_noexec")" "$(_mdq_jbool "$_p_reach")"
    printf '"tools":{'
    _p_tool bash bash --version
    printf ','
    _p_tool sh
    printf ','
    _p_tool dash
    printf ','
    _p_tool tcsh tcsh --version
    printf ','
    _p_tool git git --version
    printf ','
    _p_tool gpg gpg --version
    printf ','
    _p_tool ssh ssh -V
    printf ','
    _p_tool timeout timeout --version
    printf ','
    _p_tool base64
    printf ','
    _p_tool mktemp
    printf ','
    _p_tool tar
    printf ','
    _p_tool findmnt
    printf ','
    _p_tool getent
    printf ','
    _p_tool runuser
    printf ','
    _p_tool klist
    printf ','
    _p_tool curl curl --version
    printf ','
    _p_tool bao bao version
    printf ','
    _p_tool python3 python3 --version
    printf ','
    _p_tool gh gh --version
    printf '}}'
}

# _p_kv FILE KEY: the value of KEY= in a key=value file.
_p_kv() {
    sed -n "s/^$2=//p" "$1" 2>/dev/null | sed -n '1p'
}

# _p_self_view HOME: the members only an account's own view may read (inside its home).
_p_self_view() {
    _p_h=$1
    _p_w=0
    [ -w "$_p_h" ] && _p_w=1
    printf ',"writable":%s' "$(_mdq_jbool "$_p_w")"
    _p_hid=$_p_h/.mu2edaq/state/home-id
    if [ -r "$_p_hid" ]; then
        printf ',"home_id":{"uuid":%s,"host":%s,"path":%s,"inode":%s,"created":%s}' \
            "$(_mdq_jopt "$(_p_kv "$_p_hid" uuid)")" "$(_mdq_jopt "$(_p_kv "$_p_hid" host)")" \
            "$(_mdq_jopt "$(_p_kv "$_p_hid" path)")" "$(_mdq_jopt "$(_p_kv "$_p_hid" inode)")" \
            "$(_mdq_jopt "$(_p_kv "$_p_hid" created)")"
    else
        printf ',"home_id":null'
    fi
    _p_cur=$_p_h/.mu2edaq/current
    if [ -L "$_p_cur" ] || [ -d "$_p_cur" ]; then
        _p_rid=$(readlink "$_p_cur" 2>/dev/null) || _p_rid=
        _p_rid=${_p_rid##*/}
        _p_ver=
        _p_com=
        if [ -r "$_p_cur/INSTALLED.sh" ]; then
            _p_ver=$(sed -n "s/^MU2EDAQ_DF_VERSION='\\(.*\\)'\$/\\1/p" "$_p_cur/INSTALLED.sh" | sed -n '1p')
            _p_com=$(sed -n "s/^MU2EDAQ_DF_COMMIT='\\(.*\\)'\$/\\1/p" "$_p_cur/INSTALLED.sh" | sed -n '1p')
        fi
        printf ',"installed":{"release_id":%s,"version":%s,"commit":%s}' \
            "$(_mdq_jopt "$_p_rid")" "$(_mdq_jopt "$_p_ver")" "$(_mdq_jopt "$_p_com")"
    else
        printf ',"installed":null'
    fi
    _p_lock=$_p_h/.mu2edaq/state/install.lock
    if [ -d "$_p_lock" ]; then
        _p_owners=$(cd "$_p_lock" 2>/dev/null && for _p_o in owner.*; do [ -e "$_p_o" ] && printf '%s ' "$_p_o"; done)
        _p_mt=$(stat -c %Y "$_p_lock" 2>/dev/null) || _p_mt=$(stat -f %m "$_p_lock" 2>/dev/null) || _p_mt=
        _p_age=
        case $_p_mt in
        '' | *[!0-9]*) ;;
        *) _p_age=$(($(date +%s) - _p_mt)) ;;
        esac
        printf ',"lock":{"state":"held","owners":%s,"age_s":%s}' "$(_mdq_jstr "${_p_owners% }")" "$(_mdq_jint "$_p_age")"
    else
        printf ',"lock":{"state":"free"}'
    fi
    _p_d=0
    [ -e "$_p_h/.mu2edaq/disable" ] && _p_d=1
    _p_dh=0
    [ -n "$_p_short" ] && [ -e "$_p_h/.mu2edaq/disable.$_p_short" ] && _p_dh=1
    _p_cl=0
    [ -d "$_p_h/.mu2edaq/bootstrap/.git" ] && _p_cl=1
    printf ',"disabled":%s,"disabled_host":%s,"clone":%s,"legacy":[' \
        "$(_mdq_jbool "$_p_d")" "$(_mdq_jbool "$_p_dh")" "$(_mdq_jbool "$_p_cl")"
    _p_sep=
    for _p_f in .bashrc .bash_profile .bash_logout .profile .aliases .cshrc .login .logout; do
        [ -f "$_p_h/$_p_f" ] || continue
        _p_l1=
        IFS= read -r _p_l1 <"$_p_h/$_p_f" 2>/dev/null || :
        case $_p_l1 in
        '# Managed by mu2edaq-bootstrap'*) ;;
        *)
            printf '%s%s' "$_p_sep" "$(_mdq_jstr "$_p_f")"
            _p_sep=,
            ;;
        esac
    done
    printf ']'
}

# _p_account NAME: one "name":{...} member.
_p_account() {
    _p_a=$1
    _p_ent=$(getent passwd "$_p_a" 2>/dev/null) || _p_ent=
    if [ -z "$_p_ent" ]; then
        printf '%s:{"exists":false}' "$(_mdq_jstr "$_p_a")"
        return 0
    fi
    IFS=: read -r _p_n _p_x _p_au _p_ag _p_gecos _p_home _p_shell <<EOF
$_p_ent
EOF
    _p_sok=1
    case $_p_shell in
    '' | */nologin | */false) _p_sok=0 ;;
    esac
    _p_he=0
    _p_st=
    if [ -n "$_p_home" ] && [ -d "$_p_home" ]; then
        _p_he=1
        _p_st=$(stat -L -c '%u %g %a %i' "$_p_home" 2>/dev/null) ||
            _p_st=$(stat -L -f '%u %g %Lp %i' "$_p_home" 2>/dev/null) || _p_st=
    fi
    _p_su='' _p_sg='' _p_sm='' _p_si=''
    read -r _p_su _p_sg _p_sm _p_si <<EOF
$_p_st
EOF
    _p_fsrc='' _p_fty='' _p_ftg=''
    if [ "$_p_he" = 1 ] && command -v findmnt >/dev/null 2>&1; then
        _p_fs=$(_mdq_to 10 findmnt -no SOURCE,FSTYPE,TARGET -T "$_p_home" 2>/dev/null | sed -n '1p')
        read -r _p_fsrc _p_fty _p_ftg <<EOF
$_p_fs
EOF
    fi
    _p_own=
    if [ -n "$_p_su" ]; then
        if [ "$_p_su" = "$_p_au" ]; then _p_own=1; else _p_own=0; fi
    fi
    _p_who=$(who 2>/dev/null | awk -v u="$_p_a" '$1 == u { n++ } END { print n + 0 }')
    _p_ps=$(ps -e -o uid= 2>/dev/null | awk -v u="$_p_au" '$1 == u { n++ } END { print n + 0 }')
    _p_view=foreign
    [ "$_p_a" = "$_p_self" ] && _p_view=self
    printf '%s:{"exists":true,"uid":%s,"gid":%s,"home":%s,"shell":%s,"shell_ok":%s,"home_exists":%s,' \
        "$(_mdq_jstr "$_p_a")" "$(_mdq_jint "$_p_au")" "$(_mdq_jint "$_p_ag")" "$(_mdq_jopt "$_p_home")" \
        "$(_mdq_jopt "$_p_shell")" "$(_mdq_jbool "$_p_sok")" "$(_mdq_jbool "$_p_he")"
    if [ -n "$_p_st" ]; then
        printf '"home_stat":{"uid":%s,"gid":%s,"mode":%s,"inode":%s},' "$(_mdq_jint "$_p_su")" \
            "$(_mdq_jint "$_p_sg")" "$(_mdq_jopt "$_p_sm")" "$(_mdq_jint "$_p_si")"
    else
        printf '"home_stat":null,'
    fi
    if [ -n "$_p_fsrc" ]; then
        printf '"fs":{"source":%s,"fstype":%s,"target":%s},' \
            "$(_mdq_jstr "$_p_fsrc")" "$(_mdq_jopt "$_p_fty")" "$(_mdq_jopt "$_p_ftg")"
    else
        printf '"fs":null,'
    fi
    printf '"owner_ok":%s,"sessions":%s,"processes":%s,"view":"%s"' "$(_mdq_jbool "$_p_own")" \
        "$(_mdq_jint "$_p_who")" "$(_mdq_jint "$_p_ps")" "$_p_view"
    if [ "$_p_view" = self ] && [ "$_p_he" = 1 ]; then
        _p_self_view "$_p_home"
    fi
    printf '}'
}

printf '{"schema":"mu2edaq-bootstrap/probe/1","self":%s,"uid":%s,' "$(_mdq_jopt "$_p_self")" "$(_mdq_jint "$_p_uid")"
_p_host
printf ',"accounts":{'
_p_sep0=
_p_seen=' '
for _p_acct in $_p_list; do
    case $_p_seen in *" $_p_acct "*) continue ;; esac
    _p_seen="$_p_seen$_p_acct "
    printf '%s' "$_p_sep0"
    _p_account "$_p_acct"
    _p_sep0=,
done
printf '}}\n'
exit 0
