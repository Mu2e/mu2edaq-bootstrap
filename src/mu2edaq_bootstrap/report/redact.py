"""Redaction: no principal or secret value ever leaves the report (H-17; INTERFACES 0 and 9.4, DESIGN C.2).

Two layers, applied to everything the report writes (JSON, text, HTML and the raw records of ``--out DIR/raw``):

1. **Structural whitelists** for the sections of a status document that could carry sensitive values
   (:meth:`Redactor.status`): ``kerberos.k5login`` keeps only its counts and flags; keytab entries keep only
   principals that are known group principals (``generated/kerberos-principals.txt``, or a principal whose
   primary is a managed group account and that has an instance component) and count the rest into ``unknown``;
   ``kerberos.ccache``, ``git``, ``vault`` and ``secrets_scan`` keep only their schema keys; ``issues`` keep only
   ``code severity detail hint``.
2. **Text scrubbing** of every string (:meth:`Redactor.text`):

   - Kerberos principals ``name[/instance]@REALM`` (upper-case realm) become ``<principal>`` unless they are
     group principals;
   - e-mail addresses become ``<email>`` unless the local part is a managed account (so ``account@host`` target
     keys survive);
   - ``NAME=value`` and JSON ``"NAME": "value"`` where NAME contains KEY (not KEYTAB), TOKEN, SECRET, PASSWORD,
     PASSWD or CREDENTIAL keep the name and lose the value;
   - well-known token shapes (Vault/openbao ``hvs.``/``hvb.``/``s.`` tokens, GitHub ``gh?_``/``github_pat_``,
     ``sk-`` API keys, Slack ``xox?-``, AWS access key ids, JWTs, PEM private-key blocks) become ``<redacted>``;
   - explicitly named strings (the operator principal given with ``--operator-principal``) become
     ``<principal>``;
   - only with ``long_tokens=N`` (deploy's sandbox output heads, contract 1.7): every run of N or more characters
     from ``A-Z a-z 0-9 + = _ -`` becomes ``<redacted>``, whatever it is (a token of unknown shape; also a long
     hex digest or knob name). Dots, slashes and colons end a run, so host names and paths keep their parts.

Without ``long_tokens`` the scrubber never touches hex digests, fingerprints, hostnames or paths, which the report
needs.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Set

__all__ = ["Redactor", "SECRET_NAME_RE"]

#: Variable names treated as secrets (the adoption rule of INTERFACES 12 plus PASSWD/CREDENTIAL; KEYTAB is a
#: path knob, not a secret).
SECRET_NAME_RE = re.compile(
    r"[A-Za-z0-9_]*(?:KEY(?!TAB)|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)[A-Za-z0-9_]*", re.I)

_PRINCIPAL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+/-])([A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*)@([A-Z0-9][A-Z0-9-]*(?:\.[A-Z0-9-]+)+)(?![A-Za-z0-9.-])"
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+/-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![A-Za-z0-9.-])"
)
_ASSIGN_RE = re.compile(
    r"(?P<name>(?<![A-Za-z0-9_.])%s)(?P<sep>=)(?P<value>\"[^\"]*\"|'[^']*'|[^\s,;]*)" % SECRET_NAME_RE.pattern, re.I
)
_JSON_ASSIGN_RE = re.compile(
    r"(?P<name>\"%s\")(?P<sep>\s*:\s*)(?P<value>\"(?:[^\"\\]|\\.)*\")" % SECRET_NAME_RE.pattern, re.I
)
_TOKEN_RES = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\bhv[sbr]\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?<![A-Za-z0-9.])s\.[A-Za-z0-9]{24}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
)
_GROUP_PRINCIPAL_SHAPE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+@[A-Z0-9.-]+$")

_K5LOGIN_KEYS = ("present", "mode", "owner_ok", "principals_count", "malformed", "duplicates", "operator_listed")
_CCACHE_KEYS = ("default", "shared_present", "shared_has_person", "private_count", "stale_count")
_KEYTAB_KEYS = ("dir", "expected", "present")
_KEYTAB_FILE_KEYS = ("name", "mode", "owner_ok")
_GIT_KEYS = ("version", "gitconfig_managed", "user_block", "use_config_only")
_GH_KEYS = ("present", "version", "hosts_yml")
_VAULT_KEYS = ("addr", "reachable", "token_file", "bao", "login", "secrets")
_SCAN_KEYS = ("files_scanned", "findings")
_SECRETS_ENV_KEYS = ("present", "mode", "mode_ok", "keys")
_ISSUE_KEYS = ("code", "severity", "detail", "hint")


class Redactor(object):
    """Scrubs strings and whitelists sensitive status sections.

    :param accounts: managed group account names (``config/accounts.yaml``).
    :param group_principals: known group service principals (``generated/kerberos-principals.txt``).
    :param extra: exact strings to remove wherever they appear (the operator principal).
    :param long_tokens: redact every run of this many or more token characters (``None``: off; module docs).
    """

    def __init__(self, accounts: Iterable[str] = (), group_principals: Iterable[str] = (),
                 extra: Iterable[str] = (), long_tokens: Optional[int] = None) -> None:
        self.accounts: Set[str] = {a for a in accounts if a}
        self.group_principals: Set[str] = {p for p in group_principals if p}
        self.extra: List[str] = sorted({e for e in extra if e}, key=len, reverse=True)
        self.long_tokens = re.compile(r"[A-Za-z0-9+=_-]{%d,}" % int(long_tokens)) if long_tokens else None

    # -- predicates ------------------------------------------------------------------------------------------
    def is_group_principal(self, principal: str) -> bool:
        """True for a known group principal, or ``<managed account>/<instance...>@REALM``."""
        if principal in self.group_principals:
            return True
        if not _GROUP_PRINCIPAL_SHAPE.match(principal):
            return False
        return principal.split("/", 1)[0] in self.accounts

    # -- text --------------------------------------------------------------------------------------------------
    def text(self, value: str) -> str:
        """Scrub one string (see the module documentation)."""
        if not value:
            return value
        out = value
        for exact in self.extra:
            out = out.replace(exact, "<principal>")
        for pattern in _TOKEN_RES:
            out = pattern.sub("<redacted>", out)
        out = _ASSIGN_RE.sub(lambda m: "%s%s<redacted>" % (m.group("name"), m.group("sep")), out)
        out = _JSON_ASSIGN_RE.sub(lambda m: '%s%s"<redacted>"' % (m.group("name"), m.group("sep")), out)
        out = _PRINCIPAL_RE.sub(self._principal, out)
        out = _EMAIL_RE.sub(self._email, out)
        if self.long_tokens is not None:
            out = self.long_tokens.sub("<redacted>", out)
        return out

    def _principal(self, match: "re.Match[str]") -> str:
        whole = match.group(0)
        return whole if self.is_group_principal(whole) else "<principal>"

    def _email(self, match: "re.Match[str]") -> str:
        return match.group(0) if match.group(1) in self.accounts else "<email>"

    def deep(self, value: Any) -> Any:
        """Scrub every string inside a JSON-like value (dict keys included)."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.deep(v) for v in value]
        if isinstance(value, tuple):
            return [self.deep(v) for v in value]
        if isinstance(value, dict):
            return {self.text(str(k)): self.deep(v) for k, v in value.items()}
        return value

    # -- status documents -------------------------------------------------------------------------------------
    def status(self, doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """A copy of a status document with the sensitive sections whitelisted and every string scrubbed."""
        if not isinstance(doc, dict):
            return None
        out = dict(doc)
        if "kerberos" in out:
            out["kerberos"] = self.kerberos(out.get("kerberos"))
        if "git" in out:
            git = _pick(out.get("git"), _GIT_KEYS)
            if git is not None and isinstance(_get(out.get("git"), "gh"), dict):
                git["gh"] = _pick(out["git"]["gh"], _GH_KEYS)
            out["git"] = git
        if "vault" in out:
            out["vault"] = _pick(out.get("vault"), _VAULT_KEYS)
        if "secrets_scan" in out:
            out["secrets_scan"] = self.secrets_scan(out.get("secrets_scan"))
        if "issues" in out:
            out["issues"] = [_pick(i, _ISSUE_KEYS) for i in out["issues"] if isinstance(i, dict)] \
                if isinstance(out.get("issues"), list) else out.get("issues")
        return self.deep(out)

    def kerberos(self, krb: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(krb, dict):
            return None
        out: Dict[str, Any] = {
            "k5login": _pick(krb.get("k5login"), _K5LOGIN_KEYS),
            "keytab": None,
            "ccache": _pick(krb.get("ccache"), _CCACHE_KEYS),
        }
        kt = krb.get("keytab")
        if isinstance(kt, dict):
            keytab = _pick(kt, _KEYTAB_KEYS) or {}
            files = []
            for item in kt.get("files") or []:
                if not isinstance(item, dict):
                    continue
                entry = _pick(item, _KEYTAB_FILE_KEYS) or {}
                principals = [p for p in item.get("principals") or [] if isinstance(p, str)]
                good = [p for p in principals if self.is_group_principal(p)]
                unknown = item.get("unknown") if isinstance(item.get("unknown"), int) else 0
                entry["principals"] = good
                entry["unknown"] = max(0, unknown) + (len(principals) - len(good))
                files.append(entry)
            keytab["files"] = files
            out["keytab"] = keytab
        if "kinit" in krb:
            out["kinit"] = krb.get("kinit")
        return out

    def secrets_scan(self, scan: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(scan, dict):
            return None
        out = _pick(scan, _SCAN_KEYS) or {}
        files = []
        for item in scan.get("files") or []:
            if isinstance(item, dict):
                files.append({"path": item.get("path"), "count": item.get("count")})
        out["files"] = files
        out["secrets_env"] = _pick(scan.get("secrets_env"), _SECRETS_ENV_KEYS)
        return out


def _pick(value: Any, keys: Iterable[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    return {k: value[k] for k in keys if k in value}


def _get(value: Any, key: str) -> Any:
    return value.get(key) if isinstance(value, dict) else None
