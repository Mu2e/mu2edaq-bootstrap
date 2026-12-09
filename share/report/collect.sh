#!/bin/sh
# mu2edaq-dotfiles-report account script (share/report/collect.sh; owner: stream D).
#
# Sent by mu2edaq-dotfiles-report inside the fleet payload (docs/INTERFACES.md 14.3, payload kind "status").
# The payload runs it once per account, as that account, with cwd /, stdin /dev/null, PATH=/usr/bin:/bin,
# LC_ALL=C and MU2EDAQ_PAYLOAD_{DIR,TREE,KIND,MODE,ACCOUNT}. POSIX sh (dash, bash --posix).
#
# READ-ONLY: it writes nothing in any home (no cache, no known_hosts). Its only scratch directory, the isolated
# HOME/XDG/GNUPGHOME/GH_CONFIG_DIR of the tools' version probes (gh >= 2.80 writes ~/.local/state/gh/device-id on
# its first run), is created next to the payload directory (else in TMPDIR or /tmp) and removed on exit.
# The staged status runs as  /bin/sh "$MU2EDAQ_PAYLOAD_TREE/runtime/bin/mu2edaq-dotfiles" status --json
# --source "$MU2EDAQ_PAYLOAD_TREE" --no-network [--operator-principal P]  (14.3 and section 8).
#
# Output on stdout (the report parses it; anything else goes to stderr):
#   @@mu2edaq-report 1
#   @@facts                       key=value lines, one line each
#   @@exists                      ACCOUNT<TAB>1<TAB>HOME<TAB>SHELL | ACCOUNT<TAB>0 | ACCOUNT<TAB>?
#   @@status rc=N                 then the status JSON, verbatim
#   @@end
#
# Vault facts (network check, facts account only): vault.addr; vault.health ok | standby | sealed |
# uninitialized | unreachable | error | skipped (no curl); and only when unreachable or error, vault.curl_rc (curl's
# exit status) and vault.reason: dns (6), refused (7: refused or rejected, e.g. a firewalld REJECT), timeout (28,
# or timeout(1) fired: a dropped packet), tls (35 51 53 54 58 59 60 64 66 77 80 82 83 90 91: handshake or
# certificate trust), http:<code> (an answer that is not openbao's), other:<rc>. The request stays bounded by
# --probe-timeout and prints nothing.
#
# Options (all optional):
#   --facts-account NAME   collect host facts (os, kernel, tools, krb5, network probes) only as NAME
#   --checks LIST          comma list; "network", "keytab-kinit" and "ssh-probe" enable those probes
#   --vault-addr URL       Vault/openbao address for the health probe (network)
#   --github-url URL       release repository for the reachability probe (network)
#   --realm REALM          Kerberos realm of the group principals (keytab-kinit; default FNAL.GOV)
#   --operator-principal P passed to status (kerberos.k5login.operator_listed)
#   --exists LIST          report getent existence of these accounts (comma list)
#   --skip-status          do not run the staged status
#   --ssh-probe DEST       ssh destination for the ssh-probe check (repeatable)
#   --probe-timeout N      seconds for each network probe (default 5)

facts_account=
checks=
vault_addr=
github_url=
realm=FNAL.GOV
operator=
exists=
skip_status=
probes=
ptimeout=5

need() {
  if [ "$1" -lt 2 ]; then
    printf 'collect.sh: %s needs a value\n' "$2" >&2
    exit 2
  fi
}
while [ $# -gt 0 ]; do
  case $1 in
    --facts-account) need $# "$1"; facts_account=$2; shift 2 ;;
    --checks) need $# "$1"; checks=$2; shift 2 ;;
    --vault-addr) need $# "$1"; vault_addr=$2; shift 2 ;;
    --github-url) need $# "$1"; github_url=$2; shift 2 ;;
    --realm) need $# "$1"; realm=$2; shift 2 ;;
    --operator-principal) need $# "$1"; operator=$2; shift 2 ;;
    --exists) need $# "$1"; exists=$2; shift 2 ;;
    --skip-status) skip_status=1; shift ;;
    --ssh-probe) need $# "$1"; probes="$probes $2"; shift 2 ;;
    --probe-timeout) need $# "$1"; ptimeout=$2; shift 2 ;;
    *) printf 'collect.sh: unknown argument %s (ignored)\n' "$1" >&2; shift ;;
  esac
done
case $ptimeout in '' | *[!0-9]*) ptimeout=5 ;; esac

me=${MU2EDAQ_PAYLOAD_ACCOUNT:-${USER:-}}
home=${HOME:-/}

has() {
  case ",$checks," in *",$1,"*) return 0 ;; esac
  return 1
}

# tmo SECS CMD...: run an external CMD with a time limit where timeout(1) exists.
tmo() {
  _t=$1
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout -k 2 "$_t" "$@"
  else
    "$@"
  fi
}

# kv KEY VALUE: one facts line; the value is flattened to one line of at most 300 characters.
kv() {
  _v=$(printf '%s' "$2" | tr -d '\000' | tr '\n\r\t' '   ' | cut -c1-300)
  printf '%s=%s\n' "$1" "$_v"
}

# where TOOL: the tool on PATH, else in ~/.local/bin or ~/bin.
where() {
  _w=$(command -v "$1" 2>/dev/null) || _w=
  case $_w in /*) printf '%s\n' "$_w"; return 0 ;; esac
  for _d in "$home/.local/bin" "$home/bin"; do
    if [ -x "$_d/$1" ] && [ ! -d "$_d/$1" ]; then
      printf '%s\n' "$_d/$1"
      return 0
    fi
  done
  return 1
}

# Scratch directory of the version probes (see the header): next to the payload directory, removed on exit.
vbase=${MU2EDAQ_PAYLOAD_DIR:-}
vbase=${vbase%/*}
if [ -z "$vbase" ] || [ ! -d "$vbase" ]; then
  vbase=${TMPDIR:-/tmp}
fi
vdir=$(mktemp -d "$vbase/mu2edaq-collect.XXXXXXXX" 2>/dev/null) || vdir=
if [ -z "$vdir" ] || [ ! -d "$vdir" ] || ! chmod 0700 "$vdir"; then
  vdir=
fi
# shellcheck disable=SC2317,SC2329  # invoked by the EXIT trap below (SC2317 on shellcheck < 0.11)
rmvdir() {
  case $vdir in */mu2edaq-collect.????????) rm -rf "$vdir" ;; esac
}
trap rmvdir EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# isolated SECS CMD...: CMD bounded by tmo, with HOME, the XDG directories, GNUPGHOME and gh's configuration in
# the scratch directory (never the account's home) and stdin /dev/null. Without a scratch directory nothing runs.
isolated() {
  [ -n "$vdir" ] || return 1
  _is=$1
  shift
  tmo "$_is" env HOME="$vdir" XDG_CONFIG_HOME="$vdir/config" XDG_CACHE_HOME="$vdir/cache" \
    XDG_DATA_HOME="$vdir/data" XDG_STATE_HOME="$vdir/state" GH_CONFIG_DIR="$vdir/gh" GNUPGHOME="$vdir/gnupg" \
    GH_NO_UPDATE_NOTIFIER=1 GH_PROMPT_DISABLED=1 PYTHONDONTWRITEBYTECODE=1 "$@" </dev/null
}

# version TOOL PATH: first line of the tool's version output (run isolated: see the header).
version() {
  case $1 in
    dash | kinit) printf 'present\n' ;;
    ssh) isolated 5 "$2" -V 2>&1 | head -n 1 ;;
    bao) isolated 5 "$2" version 2>&1 | head -n 1 ;;
    klist) isolated 5 "$2" -V 2>&1 | head -n 1 ;;
    *) isolated 5 "$2" --version 2>&1 | head -n 1 ;;
  esac
}

printf '@@mu2edaq-report 1\n'
printf '@@facts\n'
hn=$(hostname -f 2>/dev/null) || hn=
[ -n "$hn" ] || hn=$(hostname 2>/dev/null) || hn=
[ -n "$hn" ] || hn=$(uname -n 2>/dev/null) || hn=
kv hostname "$hn"
kv account "$me"
kv sessions "$(who 2>/dev/null | awk -v u="$me" '$1 == u { n++ } END { print n + 0 }')"

if [ -n "$facts_account" ] && [ "$me" = "$facts_account" ]; then
  if [ -r /etc/os-release ]; then
    os=$(sed -n 's/^PRETTY_NAME=//p' /etc/os-release | head -n 1 | sed 's/^"//; s/"$//')
  else
    os=$(uname -s 2>/dev/null)
  fi
  kv os "$os"
  kv kernel "$(uname -sr 2>/dev/null)"
  for tool in git gh bao tcsh bash dash python3 ssh kinit klist curl gpg ssh-selector timeout; do
    if path=$(where "$tool"); then
      kv "tool.$tool" "$(version "$tool" "$path")"
    else
      kv "tool.$tool" ""
    fi
  done
  cc=$(sed -n 's/^[[:space:]]*default_ccache_name[[:space:]]*=[[:space:]]*//p' /etc/krb5.conf 2>/dev/null | head -n 1)
  kv krb5.default_ccache "${cc:-default}"
  if has network; then
    if [ -n "$vault_addr" ]; then
      kv vault.addr "$vault_addr"
      if command -v curl >/dev/null 2>&1; then
        crc=0
        code=$(tmo $((ptimeout + 2)) curl -s -o /dev/null -w '%{http_code}' --connect-timeout "$ptimeout" \
          --max-time "$ptimeout" "$vault_addr/v1/sys/health" </dev/null 2>/dev/null) || crc=$?
        case $code in
          200) health=ok ;;
          429 | 472 | 473) health=standby ;;
          501) health=uninitialized ;;
          503) health=sealed ;;
          000 | '') health=unreachable ;;
          *) health=error ;;
        esac
        kv vault.health "$health"
        # Why, for whoever must fix it: curl's exit status (curl(1) EXIT CODES; 124 and 137: timeout(1) fired).
        case $health in
          unreachable | error)
            case $crc in
              0)
                case $code in
                  [1-9][0-9][0-9]) reason=http:$code ;;
                  *) reason=other:0 ;;
                esac
                ;;
              6) reason=dns ;;
              7) reason=refused ;;
              28 | 124 | 137) reason=timeout ;;
              35 | 51 | 53 | 54 | 58 | 59 | 60 | 64 | 66 | 77 | 80 | 82 | 83 | 90 | 91) reason=tls ;;
              *) reason=other:$crc ;;
            esac
            kv vault.reason "$reason"
            kv vault.curl_rc "$crc"
            ;;
        esac
      else
        kv vault.health skipped
      fi
    fi
    if [ -n "$github_url" ] && command -v git >/dev/null 2>&1; then
      if GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false \
        SSH_ASKPASS=/bin/false tmo $((ptimeout * 3)) git ls-remote "$github_url" HEAD </dev/null >/dev/null 2>&1; then
        kv github ok
      else
        kv github unreachable
      fi
    else
      kv github skipped
    fi
  fi
fi

if has keytab-kinit; then
  kt=$home/.krb5/$me.keytab
  [ -r "$kt" ] || kt=$home/.krb5/mu2edaq.keytab
  if [ -r "$kt" ] && command -v kinit >/dev/null 2>&1 && command -v klist >/dev/null 2>&1; then
    pr=$(tmo 10 klist -k "$kt" </dev/null 2>/dev/null | awk -v r="@$realm" \
      'length($NF) > length(r) && substr($NF, length($NF) - length(r) + 1) == r { print $NF; exit }')
    if [ -n "$pr" ] && KRB5CCNAME=MEMORY: tmo 10 kinit -k -t "$kt" "$pr" </dev/null >/dev/null 2>&1; then
      kv kinit ok
    else
      kv kinit failed
    fi
  else
    kv kinit no-keytab
  fi
fi

if has ssh-probe && [ -n "$probes" ]; then
  for dest in $probes; do
    case $dest in *[!A-Za-z0-9._@-]* | -*) continue ;; esac
    if err=$(tmo $((ptimeout + 5)) ssh -n -o BatchMode=yes -o ConnectTimeout="$ptimeout" \
      -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ControlMaster=no -o ControlPath=none \
      "$dest" true 2>&1 >/dev/null </dev/null); then
      result=ok
    else
      case $err in
        *"Permission denied"*) result=auth_denied ;;
        *"Could not resolve"* | *"Name or service not known"*) result=dns ;;
        *"Connection refused"*) result=refused ;;
        *"timed out"*) result=timeout ;;
        *"No route to host"* | *"Network is unreachable"*) result=unreachable ;;
        *"Host key verification failed"* | *"REMOTE HOST IDENTIFICATION"*) result=hostkey ;;
        *) result=error ;;
      esac
    fi
    kv "ssh_probe.$dest" "$result"
  done
fi

if [ -n "$exists" ]; then
  printf '@@exists\n'
  have_getent=
  command -v getent >/dev/null 2>&1 && have_getent=1
  for acct in $(printf '%s\n' "$exists" | tr ',' ' '); do
    case $acct in '' | *[!a-z0-9_-]*) continue ;; esac
    if [ -z "$have_getent" ]; then
      printf '%s\t?\n' "$acct"
    elif ent=$(getent passwd "$acct" 2>/dev/null) && [ -n "$ent" ]; then
      printf '%s\t1\t%s\t%s\n' "$acct" "$(printf '%s\n' "$ent" | cut -d: -f6)" "$(printf '%s\n' "$ent" | cut -d: -f7)"
    else
      printf '%s\t0\n' "$acct"
    fi
  done
fi

if [ -z "$skip_status" ]; then
  tree=${MU2EDAQ_PAYLOAD_TREE:-}
  bin=$tree/runtime/bin/mu2edaq-dotfiles
  if [ -n "$tree" ] && [ -r "$bin" ]; then
    set -- status --json --source "$tree" --no-network
    if [ -n "$operator" ]; then
      set -- "$@" --operator-principal "$operator"
    fi
    out=$(/bin/sh "$bin" "$@" </dev/null)
    rc=$?
    printf '@@status rc=%s\n' "$rc"
    printf '%s\n' "$out"
  else
    printf '@@status rc=127\n'
    printf 'collect.sh: the payload carries no runtime/bin/mu2edaq-dotfiles\n' >&2
  fi
fi
printf '@@end\n'
exit 0
