"""Managed group accounts (``config/accounts.yaml``, decision D10).

Format::

    accounts:
      mu2eshift: {kind: shifter, expected_on: [mgr, mc2, ...], keytab: ""}

- ``kind``: one of :data:`KINDS` (required).
- ``expected_on``: host classes where the account's absence is a warning; elsewhere it is info only.
- ``keytab``: identity whose ``~/.krb5/<keytab>.keytab`` feeds the group kinit; ``""`` means the account name
  (then the ``KRB_FALLBACK_KEYTAB`` fallback, which is the runtime's business).

Unknown per-account keys are ignored, so the file can grow (stream A0 may extend it) without breaking the
fleet tools. The mapping order of the file is preserved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

import yaml

__all__ = ["ACCOUNT_RE", "Account", "AccountsError", "KINDS", "load_accounts"]

#: Account kinds of DESIGN C.4 (expert, shifter, subsystem, console, batch, hw/test).
KINDS = ("expert", "shifter", "subsystem", "console", "batch", "hwtest")
#: Portable user names (lower case, at most 32 characters).
ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}")


class AccountsError(ValueError):
    """``accounts.yaml`` is malformed."""


@dataclass(frozen=True)
class Account:
    """One managed group account."""

    name: str
    kind: str
    expected_on: Tuple[str, ...]
    keytab: str

    def expected(self, host_class: str) -> bool:
        """True when this account's absence on a host of ``host_class`` is a warning rather than info."""
        return host_class in self.expected_on


def load_accounts(path: Path) -> Dict[str, Account]:
    """Read ``config/accounts.yaml`` into ``{name: Account}`` in file order.

    :raises AccountsError: when the file is unreadable or an entry is malformed.
    """
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise AccountsError("%s: cannot read: %s" % (path, exc)) from None
    table = doc.get("accounts") if isinstance(doc, dict) else None
    if not isinstance(table, dict) or not table:
        raise AccountsError("%s: expected a non-empty 'accounts' mapping" % (path,))
    accounts: Dict[str, Account] = {}
    for name, entry in table.items():
        where = "%s: accounts.%s" % (path, name)
        if not isinstance(name, str) or not ACCOUNT_RE.fullmatch(name):
            raise AccountsError("%s: invalid account name" % where)
        if not isinstance(entry, dict):
            raise AccountsError("%s: expected a mapping" % where)
        kind = entry.get("kind")
        if kind not in KINDS:
            raise AccountsError("%s: kind must be one of %s, got %r" % (where, ", ".join(KINDS), kind))
        expected = entry.get("expected_on") or []
        if not isinstance(expected, list) or not all(isinstance(c, str) and c for c in expected):
            raise AccountsError("%s: expected_on must be a list of host classes" % where)
        keytab = entry.get("keytab", "")
        if keytab is None:
            keytab = ""
        if not isinstance(keytab, str):
            raise AccountsError("%s: keytab must be a string" % where)
        accounts[name] = Account(name=name, kind=kind, expected_on=tuple(expected), keytab=keytab)
    return accounts
