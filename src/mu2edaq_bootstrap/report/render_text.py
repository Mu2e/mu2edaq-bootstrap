"""Text summary of a fleet report (DESIGN C.2): headline counts, versions, drift and severity totals, the
group x account matrix, and the top issues with their hints.

The input is the redacted report document (``mu2edaq-dotfiles/fleet-report/1``); the output is deterministic for a
given document (golden tests rely on it). Matrix columns are the accounts in ``config/accounts.yaml`` order;
their names are printed vertically, without a prefix common to all of them (``mu2e``), two characters per column.
"""

from __future__ import annotations

from typing import Any, List, Mapping, Sequence

from .model import SYMBOL_LEGEND

__all__ = ["render", "MAX_ISSUES", "MAX_LIST"]

#: Issue codes listed in "top issues".
MAX_ISSUES = 20
#: Entries listed in the incomplete-coverage and changes sections.
MAX_LIST = 25
_GROUP_WIDTH = 28


def render(doc: Mapping[str, Any]) -> str:
    """The text report."""
    run, summary = doc["run"], doc["summary"]
    lines: List[str] = []
    checks = ",".join(run.get("checks") or []) or "-"
    lines.append("mu2edaq-dotfiles-report  run %s  (%s, access %s, checks %s, fail-on %s)"
                 % (run["id"], run["mode"], run["access"], checks, run["fail_on"]))
    repo = doc.get("repo") or {}
    latest = repo.get("latest") or {}
    repo_line = "repo      %s" % (repo.get("url") or "-")
    if latest:
        repo_line += "  latest %s (%s)" % (latest.get("tag"), str(latest.get("commit") or "")[:12])
    elif repo.get("error"):
        repo_line += "  latest unknown: %s" % repo["error"]
    lines.append(repo_line)
    lines.append("targets   %d selected: %d collected, %d absent, %d incomplete; hosts %d (%d reached)"
                 % (summary["targets"], summary["collected"], summary["absent"], summary["incomplete"],
                    summary["hosts"], summary["hosts_reached"]))
    sev = summary["by_severity"]
    tsev = summary["targets_by_severity"]
    lines.append("issues    %d error, %d warn, %d info   targets: %d error, %d warn, %d info, %d ok"
                 % (sev["error"], sev["warn"], sev["info"], tsev["error"], tsev["warn"], tsev["info"], tsev["ok"]))
    versions = ", ".join("%s x%d" % (v, n) for v, n in summary["versions"].items()) or "-"
    tail = ""
    if summary.get("latest"):
        tail = "   (%d at %s)" % (summary["at_latest"], summary["latest"])
    lines.append("versions  %s%s" % (versions, tail))
    lines.append("drift     %d target(s)" % summary["drift"])
    lines.append("exit      %d" % summary["exit_code"])
    lines.append("")
    lines.extend(_matrix(summary["matrix"]))
    lines.append("")
    lines.extend(_issues(summary["issues"]))
    if summary["incomplete_targets"]:
        lines.append("")
        lines.append("incomplete coverage (%d)" % len(summary["incomplete_targets"]))
        for item in summary["incomplete_targets"][:MAX_LIST]:
            lines.append("  %-44s %-12s %s" % (item["key"], item["reach"], item["detail"]))
        if len(summary["incomplete_targets"]) > MAX_LIST:
            lines.append("  ... %d more" % (len(summary["incomplete_targets"]) - MAX_LIST))
    if summary["inconsistent_domains"]:
        lines.append("")
        lines.append("inconsistent home domains (members disagree on version, release or home-id)")
        for dom in summary["inconsistent_domains"]:
            lines.append("  %s" % dom)
    if summary.get("changes"):
        lines.append("")
        lines.extend(_changes(summary["changes"]))
    if run.get("warnings"):
        lines.append("")
        lines.append("run warnings")
        for warning in run["warnings"][:MAX_LIST]:
            lines.append("  %s" % warning)
        if len(run["warnings"]) > MAX_LIST:
            lines.append("  ... %d more" % (len(run["warnings"]) - MAX_LIST))
    return "\n".join(lines).rstrip("\n") + "\n"


def _legend() -> str:
    return "  ".join("%s %s" % (sym, label) for sym, label in SYMBOL_LEGEND)


def _common_prefix(names: Sequence[str]) -> str:
    if len(names) < 2:
        return ""
    prefix = names[0]
    for name in names[1:]:
        while not name.startswith(prefix):
            prefix = prefix[:-1]
    # keep at least one character of every name
    while prefix and any(len(n) <= len(prefix) for n in names):
        prefix = prefix[:-1]
    return prefix


def _matrix(mat: Mapping[str, Any]) -> List[str]:
    accounts: List[str] = list(mat["accounts"])
    out = ["matrix (group x account)   %s" % _legend()]
    if not accounts or not mat["rows"]:
        out.append("  (no targets)")
        return out
    prefix = _common_prefix(accounts)
    labels = [a[len(prefix):] for a in accounts]
    if prefix:
        out.append("  columns: account names without the common prefix %r" % prefix)
    width = min(max([len(r["group"]) for r in mat["rows"]] + [5]), _GROUP_WIDTH)
    depth = max(len(label) for label in labels)
    for index in range(depth):
        chars = [(label[index] if index < len(label) else " ") for label in labels]
        out.append(("  %-*s  " % (width, "")) + " ".join(chars).rstrip())
    for row in mat["rows"]:
        group = row["group"]
        if len(group) > width:
            group = group[: width - 1] + "+"  # "~" is a matrix symbol
        cells = [row["cells"].get(a, " ") for a in accounts]
        out.append(("  %-*s  " % (width, group)) + " ".join(cells).rstrip())
    return out


def _issues(issues: Sequence[Mapping[str, Any]]) -> List[str]:
    if not issues:
        return ["issues: none"]
    out = ["top issues (%d code(s); most severe first)" % len(issues)]
    for item in issues[:MAX_ISSUES]:
        example = item["examples"][0] if item["examples"] else ""
        out.append("  %-5s  %-27s %3d target(s) on %d host(s)   e.g. %s"
                   % (item["severity"], item["code"], item["count"], item["hosts"], example))
        out.append("         hint: %s" % item["hint"])
    if len(issues) > MAX_ISSUES:
        out.append("  ... %d more code(s)" % (len(issues) - MAX_ISSUES))
    return out


def _changes(changes: Mapping[str, Any]) -> List[str]:
    out = ["changes since run %s: %d changed, %d added, %d removed, %d unchanged"
           % (changes.get("against") or "?", len(changes["changed"]), len(changes["added"]),
              len(changes["removed"]), changes["unchanged"])]
    for item in changes["changed"][:MAX_LIST]:
        parts = []
        if item["version"][0] != item["version"][1]:
            parts.append("version %s -> %s" % (item["version"][0], item["version"][1]))
        if item["symbol"][0] != item["symbol"][1]:
            parts.append("state %s -> %s" % (item["symbol"][0], item["symbol"][1]))
        if item["new_issues"]:
            parts.append("new " + ",".join(item["new_issues"]))
        if item["resolved_issues"]:
            parts.append("resolved " + ",".join(item["resolved_issues"]))
        out.append("  %-44s %s" % (item["key"], "; ".join(parts)))
    if len(changes["changed"]) > MAX_LIST:
        out.append("  ... %d more" % (len(changes["changed"]) - MAX_LIST))
    for key in changes["added"][:MAX_LIST]:
        out.append("  + %s" % key)
    for key in changes["removed"][:MAX_LIST]:
        out.append("  - %s" % key)
    return out

