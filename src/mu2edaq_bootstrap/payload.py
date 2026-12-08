"""Remote payloads: the POSIX sh program a fleet session feeds to ``exec /bin/sh -s``, and its output framing.

A payload (:func:`build_payload`) is one self-contained POSIX sh script, sent on ssh's stdin.

**All or nothing.** The program is base64-encoded inside a single here-document of a small transport wrapper::

    # mu2edaq-bootstrap payload (generated)
    _mdq_code=$(PATH=/usr/bin:/bin:${PATH:-} base64 -d <<'__MU2EDAQ_CODE_<nonce>__'
    <base64 of the program>
    __MU2EDAQ_CODE_<nonce>__
    ) || exit 4
    eval "$_mdq_code"

The shell must read the whole here-document before it can run the assignment, so the program runs complete or
not at all. If a legacy login rc file consumed the beginning of stdin (an ``ssh`` without ``-n``, a ``read``),
every possible remainder is inert: a syntax error, base64 lines that are not commands, and an unmatched ``)``
that stops the shell. Without the wrapper a truncated payload could execute a fragment of an account script at
top level, which in root mode means as root. :func:`decode_payload` returns the program for inspection. The
payload exits 4 when ``base64 -d`` fails.

On the target the program:

1. normalises the shell (``set +e +u +f +x +C``, ``PATH=/usr/sbin:/usr/bin:/sbin:/bin``, ``LC_ALL=C``,
   ``umask 022``, ``cd /``), whatever the login rc files did before ``exec /bin/sh -s``;
2. creates its work directory with ``mktemp -d /tmp/mu2edaq-<nonce>.XXXXXXXXXX`` (mode 0755) and removes it from
   an ``EXIT`` trap (``HUP``, ``INT``, ``PIPE`` and ``TERM`` exit through that trap);
3. optionally unpacks an embedded tree: a base64 here-document decoded with ``base64 -d`` into a tar, extracted
   with ``tar --no-same-owner`` into ``<dir>/tree`` and made world-readable (``chmod -R u=rwX,go=rX``: files
   0644, executables and directories 0755);
4. writes the per-kind account script to ``<dir>/run.sh`` (0644), from ``share/remote/<kind>.sh`` (stream C)
   or from the ``script`` argument;
5. runs that script once per account, stdin from ``/dev/null``, stdout and stderr captured to files:

   - **login mode**: the session's own account; anything else is refused with :data:`RC_WRONG_LOGIN`.
     ``env -i HOME=<home> USER=<acct> LOGNAME=<acct> SHELL=<shell> PATH=/usr/bin:/bin ... /bin/sh run.sh ARGS``
   - **root mode**: ``runuser -u <acct> -- env -i HOME=<home> USER=<acct> LOGNAME=<acct> SHELL=<shell>
     PATH=/usr/bin:/bin ... /bin/sh run.sh ARGS`` (no rc file is read; ``su`` is never used). Home and shell
     come from ``getent passwd``.

   Both modes also pass ``LC_ALL=C`` and ``MU2EDAQ_PAYLOAD_DIR``, ``MU2EDAQ_PAYLOAD_TREE`` (empty without a
   tree), ``MU2EDAQ_PAYLOAD_KIND``, ``MU2EDAQ_PAYLOAD_MODE`` and ``MU2EDAQ_PAYLOAD_ACCOUNT``. The script's
   arguments are ``args``. With ``account_timeout`` the script runs under ``timeout -k 10 <seconds>`` when the
   target has ``timeout`` (exit status 124 on expiry);
6. prints one frame per account, in order::

       <newline>
       __MU2EDAQ_BEGIN__ <nonce> <account>
       <the script's stdout, byte for byte><newline>
       __MU2EDAQ_STDERR__ <nonce> <account>
       <the script's stderr, byte for byte><newline>
       __MU2EDAQ_END__ <nonce> <account> rc=<exit status>

   The newline before ``__MU2EDAQ_BEGIN__`` protects the marker from rc-file noise without a trailing newline;
   the newline after each captured stream is framing and is removed again by :func:`parse_output`.

The payload exits 0 once every frame is printed, 3 when its setup failed (frames are still printed, with
:data:`RC_SETUP`), or 4 when the program could not be decoded (no frames). It never exits 255, which ssh
reserves for its own errors. An account without a frame did not run. Reserved per-account exit
statuses (scripts must not use them):

=====  ================  ============================================================
code   constant          meaning
=====  ================  ============================================================
100    ``RC_ABSENT``     root mode: ``getent passwd`` has no entry for the account
101    ``RC_WRONG_LOGIN`` login mode: the session is not logged in as that account
103    ``RC_NO_RUNUSER`` root mode: ``runuser`` is not installed
104    ``RC_NOT_ROOT``   root mode: the session is not uid 0
105    ``RC_SETUP``      payload setup failed (temporary directory, base64, tar, script)
=====  ================  ============================================================

Robustness notes: every path built from the work directory is written ``${_mdq_d:?}``, so if a legacy rc file
consumed the start of the payload from stdin, the shell aborts at the first such reference instead of running
a decapitated tail; the work directory is removed only if its name has the expected prefix; and capture files
(not the ssh channel) are the scripts' stdout/stderr, so a daemonised child cannot hold the session open.

Test hooks (never set by the tools): ``MU2EDAQ_PAYLOAD_PATH`` replaces the payload's own ``PATH`` and
``MU2EDAQ_PAYLOAD_TMPDIR`` replaces ``/tmp``.

:func:`parse_output` reads frames for one nonce and ignores every byte outside them.
"""

from __future__ import annotations

import base64
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

__all__ = [
    "AccountResult",
    "BEGIN",
    "END",
    "KINDS",
    "MODES",
    "PAYLOAD_RC_SETUP",
    "RC_ABSENT",
    "RC_NOT_ROOT",
    "RC_NO_RUNUSER",
    "RC_REASONS",
    "RC_SETUP",
    "RC_WRONG_LOGIN",
    "STDERR",
    "build_payload",
    "decode_payload",
    "new_nonce",
    "parse_output",
    "remote_script",
    "shell_quote",
]

BEGIN = "__MU2EDAQ_BEGIN__"
STDERR = "__MU2EDAQ_STDERR__"
END = "__MU2EDAQ_END__"

#: Access modes.
MODES = ("login", "root")
#: Payload kinds of INTERFACES 14.3 (the per-kind scripts live in ``share/remote/<kind>.sh``, stream C).
KINDS = ("probe", "status", "install", "sandbox", "verify", "disable", "enable")

RC_ABSENT = 100
RC_WRONG_LOGIN = 101
RC_NO_RUNUSER = 103
RC_NOT_ROOT = 104
RC_SETUP = 105
#: Reserved per-account exit statuses and their meaning.
RC_REASONS = {
    RC_ABSENT: "account absent (no passwd entry)",
    RC_WRONG_LOGIN: "session is not logged in as this account",
    RC_NO_RUNUSER: "runuser is not installed",
    RC_NOT_ROOT: "root mode without uid 0",
    RC_SETUP: "payload setup failed",
}
#: Exit status of the whole payload when its setup failed.
PAYLOAD_RC_SETUP = 3

_NONCE_RE = re.compile(r"[A-Za-z0-9]{8,64}")
_ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_KIND_RE = re.compile(r"[a-z][a-z0-9-]{0,31}")
_MARK_RE = re.compile(r"(__MU2EDAQ_BEGIN__|__MU2EDAQ_STDERR__|__MU2EDAQ_END__) (\S+) (\S+)(?: rc=(-?[0-9]+))?")
_SHARE_DIR = Path(__file__).resolve().parents[2] / "share"

# The transport wrapper. The program travels base64-encoded inside ONE here-document, so the shell has parsed
# all of it before anything runs. If a login rc file consumed the head of stdin, every possible remainder is
# inert: a syntax error (the comment line ends in "(generated)"), base64 lines and the delimiter (command not
# found), then an unmatched ")" (syntax error, the shell stops). Keep the comment free of command-like words.
_WRAPPER = r"""# mu2edaq-bootstrap payload (generated)
_mdq_code=$(PATH=/usr/bin:/bin:${PATH:-} base64 -d <<'@CODEDELIM@'
@CODE@@CODEDELIM@
) || exit 4
eval "$_mdq_code"
"""

_HEAD = r"""# mu2edaq-bootstrap remote payload (generated; do not edit): kind=@KIND@ mode=@MODE@ accounts=@NACCT@
# Read by 'exec /bin/sh -s' on the target; POSIX sh. Output is framed per account by __MU2EDAQ_BEGIN__,
# __MU2EDAQ_STDERR__ and __MU2EDAQ_END__ lines carrying this run's nonce; everything else is discarded.
set +e +u +f +x +C
_mdq_nonce=@NONCE@
_mdq_kind=@KINDQ@
_mdq_mode=@MODEQ@
_mdq_tmo=@TMO@
PATH=${MU2EDAQ_PAYLOAD_PATH:-/usr/sbin:/usr/bin:/sbin:/bin}
export PATH
LC_ALL=C
export LC_ALL
umask 022
cd / || exit 3
_mdq_base=${MU2EDAQ_PAYLOAD_TMPDIR:-/tmp}
_mdq_d=
_mdq_t=
_mdq_err=
# shellcheck disable=SC2317,SC2329  # invoked by the EXIT trap below (SC2317 on shellcheck < 0.11)
_mdq_cleanup() {
    case ${_mdq_d:-} in
    "${_mdq_base:?}"/mu2edaq-"${_mdq_nonce:?}".*) rm -rf "$_mdq_d" ;;
    esac
}
trap _mdq_cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 141' PIPE
trap 'exit 143' TERM
if _mdq_d=$(mktemp -d "$_mdq_base/mu2edaq-$_mdq_nonce.XXXXXXXXXX" 2>/dev/null) && [ -d "$_mdq_d" ]; then
    chmod 0755 "$_mdq_d" || _mdq_err='cannot set the mode of the payload directory'
else
    _mdq_d=
    _mdq_err="cannot create a payload directory under $_mdq_base"
fi
"""

_TREE = r"""if [ -z "$_mdq_err" ]; then
    base64 -d >"${_mdq_d:?}/tree.tar" 2>/dev/null <<'@TREEDELIM@' || _mdq_err='cannot decode the embedded tree (base64 -d)'
@TREEB64@@TREEDELIM@
fi
if [ -z "$_mdq_err" ]; then
    if mkdir "${_mdq_d:?}/tree" &&
        tar -x -f "$_mdq_d/tree.tar" -C "$_mdq_d/tree" --no-same-owner 2>"$_mdq_d/tar.err" &&
        chmod -R u=rwX,go=rX "$_mdq_d/tree"; then
        _mdq_t=$_mdq_d/tree
    else
        _mdq_err="cannot unpack the embedded tree: $(sed -n 1,3p "$_mdq_d/tar.err" 2>/dev/null)"
    fi
    rm -f "$_mdq_d/tree.tar" "$_mdq_d/tar.err"
fi
"""

_BODY = r"""if [ -z "$_mdq_err" ]; then
    cat >"${_mdq_d:?}/run.sh" <<'@SCRIPTDELIM@' || _mdq_err='cannot write the account script'
@SCRIPT@@SCRIPTDELIM@
    chmod 0644 "$_mdq_d/run.sh" 2>/dev/null
fi
_mdq_frame() {
    printf '\n%s %s %s\n' __MU2EDAQ_BEGIN__ "$_mdq_nonce" "$1"
    [ -z "$3" ] || cat "$3"
    printf '\n%s %s %s\n' __MU2EDAQ_STDERR__ "$_mdq_nonce" "$1"
    if [ -n "$4" ]; then cat "$4"; else printf '%s\n' "$5"; fi
    printf '\n%s %s %s rc=%s\n' __MU2EDAQ_END__ "$_mdq_nonce" "$1" "$2"
}
_mdq_run() {
    if [ -n "$_mdq_tmo" ] && command -v timeout >/dev/null 2>&1; then
        timeout -k 10 "$_mdq_tmo" "$@"
    else
        "$@"
    fi
}
_mdq_one() {
    _mdq_a=$1
    shift
    if [ -n "$_mdq_err" ]; then
        _mdq_frame "$_mdq_a" 105 '' '' "mu2edaq-payload: $_mdq_err"
        return 0
    fi
    _mdq_o=${_mdq_d:?}/out.$_mdq_a
    _mdq_e=${_mdq_d:?}/err.$_mdq_a
    : >"$_mdq_o"
    : >"$_mdq_e"
    _mdq_home=
    _mdq_shell=
    _mdq_ent=$(getent passwd "$_mdq_a" 2>/dev/null) || _mdq_ent=
    if [ -n "$_mdq_ent" ]; then
        _mdq_home=$(printf '%s\n' "$_mdq_ent" | cut -d: -f6)
        _mdq_shell=$(printf '%s\n' "$_mdq_ent" | cut -d: -f7)
    fi
    if [ "$_mdq_mode" = root ]; then
        if [ "$(id -u 2>/dev/null)" != 0 ]; then
            _mdq_rc=104
            printf 'mu2edaq-payload: root mode needs uid 0\n' >"$_mdq_e"
        elif [ -z "$_mdq_ent" ]; then
            _mdq_rc=100
            printf 'mu2edaq-payload: no passwd entry for %s\n' "$_mdq_a" >"$_mdq_e"
        elif ! command -v runuser >/dev/null 2>&1; then
            _mdq_rc=103
            printf 'mu2edaq-payload: runuser not found\n' >"$_mdq_e"
        else
            _mdq_run runuser -u "$_mdq_a" -- env -i HOME="$_mdq_home" USER="$_mdq_a" LOGNAME="$_mdq_a" \
                SHELL="${_mdq_shell:-/bin/sh}" PATH=/usr/bin:/bin LC_ALL=C MU2EDAQ_PAYLOAD_DIR="$_mdq_d" \
                MU2EDAQ_PAYLOAD_TREE="$_mdq_t" MU2EDAQ_PAYLOAD_KIND="$_mdq_kind" MU2EDAQ_PAYLOAD_MODE="$_mdq_mode" \
                MU2EDAQ_PAYLOAD_ACCOUNT="$_mdq_a" /bin/sh "$_mdq_d/run.sh" "$@" </dev/null >"$_mdq_o" 2>"$_mdq_e"
            _mdq_rc=$?
        fi
    else
        _mdq_me=$(id -un 2>/dev/null)
        if [ "$_mdq_me" != "$_mdq_a" ]; then
            _mdq_rc=101
            printf 'mu2edaq-payload: logged in as %s, not %s\n' "$_mdq_me" "$_mdq_a" >"$_mdq_e"
        else
            [ -n "$_mdq_home" ] || _mdq_home=$HOME
            [ -n "$_mdq_shell" ] || _mdq_shell=${SHELL:-/bin/sh}
            _mdq_run env -i HOME="$_mdq_home" USER="$_mdq_a" LOGNAME="$_mdq_a" \
                SHELL="$_mdq_shell" PATH=/usr/bin:/bin LC_ALL=C MU2EDAQ_PAYLOAD_DIR="$_mdq_d" \
                MU2EDAQ_PAYLOAD_TREE="$_mdq_t" MU2EDAQ_PAYLOAD_KIND="$_mdq_kind" MU2EDAQ_PAYLOAD_MODE="$_mdq_mode" \
                MU2EDAQ_PAYLOAD_ACCOUNT="$_mdq_a" /bin/sh "$_mdq_d/run.sh" "$@" </dev/null >"$_mdq_o" 2>"$_mdq_e"
            _mdq_rc=$?
        fi
    fi
    _mdq_frame "$_mdq_a" "$_mdq_rc" "$_mdq_o" "$_mdq_e"
    rm -f "$_mdq_o" "$_mdq_e"
}
set -- @ARGS@
# shellcheck disable=SC2043  # generated list; a single account is the common case
for _mdq_acct in @ACCOUNTS@; do
    _mdq_one "$_mdq_acct" "$@"
done
[ -z "$_mdq_err" ] || exit 3
exit 0
"""


@dataclass
class AccountResult:
    """One account's framed output.

    :ivar account: account name from the markers.
    :ivar rc: exit status from the END marker; ``None`` when the frame is incomplete.
    :ivar body: the script's stdout, exactly.
    :ivar stderr: the script's stderr, exactly (empty for frames without a ``__MU2EDAQ_STDERR__`` section).
    :ivar complete: ``False`` when the output ended (or another frame began) before the END marker.
    """

    account: str
    rc: Optional[int]
    body: str
    stderr: str = ""
    complete: bool = True

    @property
    def ok(self) -> bool:
        """Complete and exit status 0."""
        return self.complete and self.rc == 0

    @property
    def reason(self) -> Optional[str]:
        """Meaning of a reserved exit status, ``"incomplete output"``, or ``None``."""
        if not self.complete:
            return "incomplete output"
        return RC_REASONS.get(self.rc) if self.rc is not None else None


def new_nonce() -> str:
    """A fresh random nonce (16 hex characters) for one payload."""
    return secrets.token_hex(8)


def shell_quote(value: str) -> str:
    """Quote a string as one POSIX sh word (single quotes; ``'`` becomes ``'\\''``)."""
    if "\0" in value:
        raise ValueError("NUL bytes cannot be passed to a shell")
    return "'" + value.replace("'", "'\\''") + "'"


def remote_script(kind: str, share_dir: Optional[Path] = None) -> str:
    """Read the per-kind account script ``<share_dir>/remote/<kind>.sh`` (default: the checkout's ``share/``)."""
    if not _KIND_RE.fullmatch(kind or ""):
        raise ValueError("invalid payload kind %r" % (kind,))
    path = Path(share_dir if share_dir is not None else _SHARE_DIR) / "remote" / ("%s.sh" % kind)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FileNotFoundError("payload kind %r: cannot read %s: %s" % (kind, path, exc)) from None


def build_payload(
    kind: str,
    *,
    nonce: str,
    accounts: Sequence[str],
    mode: str,
    tree_tar: Optional[bytes],
    args: Sequence[str],
    script: Optional[str] = None,
    share_dir: Optional[Path] = None,
    account_timeout: Optional[int] = None,
) -> bytes:
    """Build the POSIX sh payload for ``exec /bin/sh -s`` (see the module documentation).

    :param kind: payload kind (``probe``, ``status``, ``install``, ...); selects ``share/remote/<kind>.sh``.
    :param nonce: per-payload random token (:func:`new_nonce`), 8-64 alphanumerics.
    :param accounts: accounts to run as, in order; exactly one in login mode.
    :param mode: ``"login"`` or ``"root"``.
    :param tree_tar: a tar archive (optionally compressed) to unpack into ``$MU2EDAQ_PAYLOAD_TREE``, or ``None``.
    :param args: arguments for the account script.
    :param script: the account script text; overrides the ``share/remote`` lookup.
    :param share_dir: alternative ``share`` directory for the lookup.
    :param account_timeout: seconds per account (``timeout -k 10``), or ``None`` for no remote limit.
    :raises ValueError: on an invalid kind, nonce, mode, account, argument or timeout.
    """
    if not _KIND_RE.fullmatch(kind or ""):
        raise ValueError("invalid payload kind %r" % (kind,))
    if not isinstance(nonce, str) or not _NONCE_RE.fullmatch(nonce):
        raise ValueError("nonce must be 8-64 ASCII letters or digits")
    if mode not in MODES:
        raise ValueError("mode must be one of %s" % ", ".join(MODES))
    names = list(accounts)
    if not names:
        raise ValueError("no accounts given")
    for name in names:
        if not isinstance(name, str) or not _ACCOUNT_RE.fullmatch(name):
            raise ValueError("invalid account name %r" % (name,))
    if len(set(names)) != len(names):
        raise ValueError("duplicate account in %r" % (names,))
    if mode == "login" and len(names) != 1:
        raise ValueError("login mode runs as the session's own account: give exactly one account")
    if account_timeout is not None and (
        isinstance(account_timeout, bool) or not isinstance(account_timeout, int) or account_timeout <= 0
    ):
        raise ValueError("account_timeout must be a positive integer number of seconds")
    if tree_tar is not None and not tree_tar:
        raise ValueError("tree_tar is empty; pass None for a payload without a tree")
    body = script if script is not None else remote_script(kind, share_dir)
    if not body.endswith("\n"):
        body += "\n"
    script_delim = "__MU2EDAQ_SCRIPT_%s__" % nonce
    tree_delim = "__MU2EDAQ_TREE_%s__" % nonce
    if script_delim in body.splitlines():
        raise ValueError("the account script contains the here-document delimiter")

    text = (
        _HEAD.replace("@KIND@", kind)
        .replace("@MODE@", mode)
        .replace("@NACCT@", str(len(names)))
        .replace("@NONCE@", shell_quote(nonce))
        .replace("@KINDQ@", shell_quote(kind))
        .replace("@MODEQ@", shell_quote(mode))
        .replace("@TMO@", shell_quote(str(account_timeout) if account_timeout else ""))
    )
    if tree_tar is not None:
        encoded = base64.encodebytes(bytes(tree_tar)).decode("ascii")
        text += _TREE.replace("@TREEDELIM@", tree_delim).replace("@TREEB64@", encoded)
    quoted_args = " ".join(shell_quote(str(arg)) for arg in args)
    text += (
        _BODY.replace("@SCRIPTDELIM@", script_delim)
        .replace("@ARGS@", quoted_args)
        .replace("@ACCOUNTS@", " ".join(names))
        .replace("@SCRIPT@", body)
    )
    code = base64.encodebytes(text.encode("utf-8")).decode("ascii")
    wrapper = _WRAPPER.replace("@CODEDELIM@", "__MU2EDAQ_CODE_%s__" % nonce).replace("@CODE@", code)
    return wrapper.encode("ascii")


def decode_payload(payload: bytes) -> str:
    """Return the program inside a payload built by :func:`build_payload` (for inspection and debugging).

    :raises ValueError: when ``payload`` does not have the transport wrapper's shape.
    """
    lines = payload.decode("ascii").split("\n")
    try:
        start = next(i for i, line in enumerate(lines) if line.startswith("_mdq_code=$("))
        delim = lines[start].rsplit("<<", 1)[1].strip("'")
        stop = lines.index(delim, start + 1)
    except (StopIteration, IndexError, ValueError):
        raise ValueError("not a mu2edaq-bootstrap payload") from None
    return base64.b64decode("".join(lines[start + 1 : stop])).decode("utf-8")


def parse_output(stdout: str, nonce: str) -> Dict[str, AccountResult]:
    """Collect the frames carrying ``nonce`` from a session's stdout; every byte outside them is ignored.

    Marker lines must stand alone (a trailing ``\\r`` is tolerated) and carry this nonce; markers with another
    nonce are ordinary text. A frame cut short (end of output, or a new BEGIN) is returned with
    ``complete=False`` and ``rc=None``. If an account has several frames, the first complete one wins.
    """
    results: Dict[str, AccountResult] = {}
    account: Optional[str] = None
    out_lines: List[str] = []
    err_lines: List[str] = []
    section = ""

    def keep(result: AccountResult) -> None:
        previous = results.get(result.account)
        if previous is None or (not previous.complete and result.complete):
            results[result.account] = result

    def abandon() -> None:
        if account is not None:
            keep(AccountResult(account, None, "\n".join(out_lines), "\n".join(err_lines), complete=False))

    for line in stdout.split("\n"):
        match = _MARK_RE.fullmatch(line[:-1] if line.endswith("\r") else line)
        if match and match.group(2) == nonce:
            tag, name, rc = match.group(1), match.group(3), match.group(4)
            if tag == BEGIN and rc is None:
                abandon()
                account, out_lines, err_lines, section = name, [], [], "out"
                continue
            if account is not None and name == account:
                if tag == STDERR and rc is None and section == "out":
                    section = "err"
                    continue
                if tag == END and rc is not None:
                    keep(AccountResult(account, int(rc), "\n".join(out_lines), "\n".join(err_lines)))
                    account = None
                    continue
            abandon()
            account = None
            continue
        if account is not None:
            (out_lines if section == "out" else err_lines).append(line)
    abandon()
    return results
