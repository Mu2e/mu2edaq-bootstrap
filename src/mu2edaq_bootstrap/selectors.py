"""Target selection: which ``(host, account)`` pairs a fleet run acts on.

Options and their argparse ``dest`` (:func:`add_arguments` defines them; every option takes a comma-separated
list of *terms* and may be repeated):

=========================  ====================  ===============================================================
option                     dest                  terms are matched against
=========================  ====================  ===============================================================
``--hosts``                ``hosts``             each host's FQDN and short name
``--groups``               ``groups``            inventory group names (``Farm MC1``, ``Tracker``, ...)
``--host-class``           ``host_class``        host classes (``mgr``, ``mc2``, ``mc1-worker``, ...)
``--accounts``             ``accounts``          account names in ``config/accounts.yaml``
``--all-accounts``         ``all_accounts``      (flag) every account in ``config/accounts.yaml``
``--targets``              ``targets``           ``ACCOUNT@HOST`` pairs; each side is a term
``--exclude-hosts``        ``exclude_hosts``     as ``--hosts``; removes those hosts
``--exclude-groups``       ``exclude_groups``    as ``--groups``
``--exclude-host-class``   ``exclude_host_class`` as ``--host-class``
``--exclude-accounts``     ``exclude_accounts``  as ``--accounts``
``--exclude-targets``      ``exclude_targets``   as ``--targets``; removes exactly those pairs
=========================  ====================  ===============================================================

Term forms (exactly these):

1. **Literal**: ``mu2e-trk-01``, ``mu2e-trk-01.fnal.gov``, ``mu2eshift``, ``Farm MC1``.
2. **Glob** (fnmatch): ``*`` any run of characters, ``?`` one character, ``[seq]`` / ``[!seq]`` one character
   from / not from the set: ``mu2e-trk-*``, ``mu2e-mc1-worker-0?``, ``mu2edaq[0-9]*``, ``mu2ecr0[1-3]``.
3. **Numeric range** in braces: ``{N..M}``, inclusive, ascending or descending. If either bound is written with a
   leading zero, every number is zero-padded to the wider bound's width: ``mu2e-mc1-worker-{02..16}`` gives
   ``02`` ... ``16``; ``mu2ecr{1..6}`` gives ``mu2ecr1`` ... ``mu2ecr6`` (unpadded).
4. **Alternation** in braces: ``{a,b,...}``; items may themselves be ranges:
   ``mu2e-{trk,calo}-01``, ``mu2e-mc1-worker-{01,17..18}``. Several brace groups in one term multiply out.
   Braces do not nest; at most 4096 expansions per term.

Commas inside braces belong to the brace group; other commas separate terms. Expansion happens first, then each
expanded word is matched as a glob. Matching is case-insensitive. For groups, runs of spaces, ``_`` and ``-`` are
treated alike, so ``"Farm MC1"``, ``farm-mc1`` and ``FARM_MC1`` are the same group.

Semantics:

- Within one option the terms are OR'ed. Across ``--hosts``, ``--groups`` and ``--host-class`` the results are
  AND'ed (each given option narrows the host set; no host option means every inventory host).
- Accounts must be chosen explicitly: ``--accounts``, ``--all-accounts`` or ``--targets``. Otherwise
  :class:`SelectionError`, so a host-only selection can never fan out to every account by accident.
- ``--targets`` gives explicit pairs and cannot be combined with the host or account options.
- Excludes apply last, in any combination.
- **Every term, including exclude terms, must match at least one item of the inventory or account list**,
  otherwise :class:`SelectionError` (with close-match suggestions). A typo therefore never silently widens or
  narrows a run. A valid combination may still yield an empty selection; that is returned as ``[]``.

The result is sorted by FQDN, then by the account order of ``config/accounts.yaml``.
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import itertools
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Set, Tuple

from .accounts import Account
from .inventory import Host, Inventory

__all__ = ["MAX_EXPANSION", "SelectionError", "Target", "add_arguments", "expand", "select", "split_terms"]

#: Upper bound on the words one term may expand to.
MAX_EXPANSION = 4096
_RANGE_RE = re.compile(r"([0-9]+)\.\.([0-9]+)")


class SelectionError(ValueError):
    """A selector term is malformed or matches nothing; the message names the option and the term."""


@dataclass(frozen=True)
class Target:
    """One ``(host, account)`` pair to act on."""

    host: Host
    account: str

    @property
    def key(self) -> str:
        """``account@fqdn``, unique within a run."""
        return "%s@%s" % (self.account, self.host.fqdn)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the selection options (dests as in the module table) to an argparse parser."""
    group = parser.add_argument_group(
        "target selection",
        "Comma-separated terms; options are repeatable. Terms: literal, glob (* ? [..]), "
        "{N..M} ranges, {a,b} alternation. Every term must match something.",
    )
    group.add_argument("--hosts", action="append", metavar="TERMS", help="hosts (FQDN or short name)")
    group.add_argument("--groups", action="append", metavar="TERMS", help="inventory groups")
    group.add_argument("--host-class", dest="host_class", action="append", metavar="TERMS", help="host classes")
    group.add_argument("--accounts", action="append", metavar="TERMS", help="accounts")
    group.add_argument("--all-accounts", dest="all_accounts", action="store_true", help="every managed account")
    group.add_argument("--targets", action="append", metavar="ACCT@HOST", help="explicit account@host pairs")
    group.add_argument("--exclude-hosts", dest="exclude_hosts", action="append", metavar="TERMS")
    group.add_argument("--exclude-groups", dest="exclude_groups", action="append", metavar="TERMS")
    group.add_argument("--exclude-host-class", dest="exclude_host_class", action="append", metavar="TERMS")
    group.add_argument("--exclude-accounts", dest="exclude_accounts", action="append", metavar="TERMS")
    group.add_argument("--exclude-targets", dest="exclude_targets", action="append", metavar="ACCT@HOST")


def split_terms(values: Any) -> List[str]:
    """Flatten option values (``None``, a string, or an iterable of strings) into terms.

    Splits on commas that are not inside braces; strips blanks; drops empty terms.
    """
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    terms: List[str] = []
    for value in values:
        depth = 0
        current: List[str] = []
        for char in str(value):
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
            if char == "," and depth == 0:
                terms.append("".join(current))
                current = []
            else:
                current.append(char)
        terms.append("".join(current))
    return [term.strip() for term in terms if term.strip()]


def expand(term: str) -> List[str]:
    """Expand the brace groups of one term (ranges and alternations) into plain glob words.

    :raises SelectionError: on unbalanced or nested braces, an empty group, or more than ``MAX_EXPANSION`` words.
    """
    pieces: List[List[str]] = []
    literal: List[str] = []
    index = 0
    while index < len(term):
        char = term[index]
        if char == "}":
            raise SelectionError("unbalanced '}' in %r" % term)
        if char != "{":
            literal.append(char)
            index += 1
            continue
        close = term.find("}", index)
        if close < 0:
            raise SelectionError("unbalanced '{' in %r" % term)
        body = term[index + 1 : close]
        if "{" in body:
            raise SelectionError("nested braces are not supported in %r" % term)
        pieces.append(["".join(literal)])
        literal = []
        pieces.append(_brace_items(body, term))
        index = close + 1
    pieces.append(["".join(literal)])
    total = 1
    for options in pieces:
        total *= len(options)
        if total > MAX_EXPANSION:
            raise SelectionError("%r expands to more than %d words" % (term, MAX_EXPANSION))
    return ["".join(parts) for parts in itertools.product(*pieces)]


def select(inv: Inventory, accounts: Mapping[str, Account], args: Any) -> List[Target]:
    """Return the selected targets (see the module documentation for the rules).

    :param args: an object with the attributes of :func:`add_arguments` (missing attributes mean "not given").
    :raises SelectionError: on a malformed term, a term that matches nothing, or a missing account choice.
    """

    def terms(name: str) -> List[str]:
        return split_terms(getattr(args, name, None))

    host_terms, group_terms, class_terms = terms("hosts"), terms("groups"), terms("host_class")
    account_terms, target_terms = terms("accounts"), terms("targets")
    all_accounts = bool(getattr(args, "all_accounts", False))

    if all_accounts and account_terms:
        raise SelectionError("--accounts and --all-accounts are mutually exclusive")
    if target_terms and (host_terms or group_terms or class_terms or account_terms or all_accounts):
        raise SelectionError("--targets cannot be combined with --hosts, --groups, --host-class or --accounts")

    pairs: Set[Tuple[str, str]] = set()
    if target_terms:
        for term in target_terms:
            pairs |= _target_pairs(term, inv, accounts, "--targets")
    else:
        hosts = set(inv.hosts)
        if host_terms:
            hosts &= _hosts_by_name(host_terms, inv, "--hosts")
        if group_terms:
            hosts &= _hosts_by_group(group_terms, inv, "--groups")
        if class_terms:
            hosts &= _hosts_by_class(class_terms, inv, "--host-class")
        if all_accounts:
            chosen = set(accounts)
        elif account_terms:
            chosen = _accounts_matching(account_terms, accounts, "--accounts")
        else:
            raise SelectionError("no accounts selected: use --accounts TERMS, --all-accounts or --targets ACCOUNT@HOST")
        pairs = {(fqdn, name) for fqdn in hosts for name in chosen}

    drop_hosts: Set[str] = set()
    if terms("exclude_hosts"):
        drop_hosts |= _hosts_by_name(terms("exclude_hosts"), inv, "--exclude-hosts")
    if terms("exclude_groups"):
        drop_hosts |= _hosts_by_group(terms("exclude_groups"), inv, "--exclude-groups")
    if terms("exclude_host_class"):
        drop_hosts |= _hosts_by_class(terms("exclude_host_class"), inv, "--exclude-host-class")
    drop_accounts: Set[str] = set()
    if terms("exclude_accounts"):
        drop_accounts = _accounts_matching(terms("exclude_accounts"), accounts, "--exclude-accounts")
    drop_pairs: Set[Tuple[str, str]] = set()
    for term in terms("exclude_targets"):
        drop_pairs |= _target_pairs(term, inv, accounts, "--exclude-targets")
    pairs = {
        pair for pair in pairs if pair[0] not in drop_hosts and pair[1] not in drop_accounts and pair not in drop_pairs
    }

    rank = {name: index for index, name in enumerate(accounts)}
    ordered = sorted(pairs, key=lambda pair: (pair[0], rank.get(pair[1], len(rank)), pair[1]))
    return [Target(inv.hosts[fqdn], name) for fqdn, name in ordered]


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
def _brace_items(body: str, term: str) -> List[str]:
    if not body:
        raise SelectionError("empty braces in %r" % term)
    items: List[str] = []
    for item in body.split(","):
        match = _RANGE_RE.fullmatch(item.strip())
        if not match:
            items.append(item)
            continue
        low, high = match.group(1), match.group(2)
        padded = (len(low) > 1 and low[0] == "0") or (len(high) > 1 and high[0] == "0")
        width = max(len(low), len(high)) if padded else 0
        start, stop = int(low), int(high)
        if abs(stop - start) >= MAX_EXPANSION:
            raise SelectionError("range {%s} in %r is too large" % (item, term))
        step = 1 if stop >= start else -1
        items.extend("%0*d" % (width, number) for number in range(start, stop + step, step))
    return items


def _patterns(term: str) -> List[str]:
    return [word.lower() for word in expand(term)]


def _suggest(term: str, names: Iterable[str]) -> str:
    close = difflib.get_close_matches(term.lower(), sorted(set(names)), n=3, cutoff=0.6)
    return "; did you mean %s?" % ", ".join(close) if close else ""


def _hosts_by_name(terms: List[str], inv: Inventory, option: str) -> Set[str]:
    found: Set[str] = set()
    for term in terms:
        patterns = _patterns(term)
        hits = {
            fqdn
            for fqdn, host in inv.hosts.items()
            if any(fnmatch.fnmatchcase(fqdn, p) or fnmatch.fnmatchcase(host.short, p) for p in patterns)
        }
        if not hits:
            names = [h.short for h in inv.hosts.values()]
            raise SelectionError("%s: %r matches no inventory host%s" % (option, term, _suggest(term, names)))
        found |= hits
    return found


def _norm_group(name: str) -> str:
    return re.sub(r"[\s_-]+", "-", name.strip().lower())


def _hosts_by_group(terms: List[str], inv: Inventory, option: str) -> Set[str]:
    groups: Dict[str, Set[str]] = {}
    for fqdn, host in inv.hosts.items():
        for group in host.groups:
            groups.setdefault(_norm_group(group), set()).add(fqdn)
    found: Set[str] = set()
    for term in terms:
        patterns = [_norm_group(word) for word in expand(term)]
        hits = [g for g in groups if any(fnmatch.fnmatchcase(g, p) for p in patterns)]
        if not hits:
            raise SelectionError("%s: %r matches no inventory group%s" % (option, term, _suggest(_norm_group(term), groups)))
        for group in hits:
            found |= groups[group]
    return found


def _hosts_by_class(terms: List[str], inv: Inventory, option: str) -> Set[str]:
    classes: Dict[str, Set[str]] = {}
    for fqdn, host in inv.hosts.items():
        classes.setdefault(host.host_class.lower(), set()).add(fqdn)
    found: Set[str] = set()
    for term in terms:
        patterns = _patterns(term)
        hits = [c for c in classes if any(fnmatch.fnmatchcase(c, p) for p in patterns)]
        if not hits:
            raise SelectionError(
                "%s: %r matches no host class in the inventory (%s)" % (option, term, ", ".join(sorted(classes)))
            )
        for cls in hits:
            found |= classes[cls]
    return found


def _accounts_matching(terms: List[str], accounts: Mapping[str, Account], option: str) -> Set[str]:
    found: Set[str] = set()
    for term in terms:
        patterns = _patterns(term)
        hits = {name for name in accounts if any(fnmatch.fnmatchcase(name, p) for p in patterns)}
        if not hits:
            raise SelectionError("%s: %r matches no managed account%s" % (option, term, _suggest(term, accounts)))
        found |= hits
    return found


def _target_pairs(term: str, inv: Inventory, accounts: Mapping[str, Account], option: str) -> Set[Tuple[str, str]]:
    account_part, sep, host_part = term.partition("@")
    if not sep or not account_part.strip() or not host_part.strip():
        raise SelectionError("%s: %r is not ACCOUNT@HOST" % (option, term))
    names = _accounts_matching([account_part.strip()], accounts, option)
    hosts = _hosts_by_name([host_part.strip()], inv, option)
    return {(fqdn, name) for fqdn in hosts for name in names}
