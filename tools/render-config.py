#!/usr/bin/env python3
"""Render config/*.yaml into runtime/generated/ (mu2edaq-bootstrap, decision D24).

The login runtime is POSIX sh and tcsh and never parses YAML. This tool turns the YAML
configuration into small sh, csh and TSV files at release time. The output is committed,
and CI runs --check, so runtime/generated/ is always a deterministic rendering of config/.

Inputs besides config/*.yaml (stream A6, contract 1.1): the ssh/config.d fragments, whose names
validate the ssh_fragments map of host-classes.yaml (ssh-classes.tsv), and
share/legacy-fingerprints.json (legacy-fingerprints.tsv). Both are found next to the config
directory (<config-dir>/../ssh/config.d, <config-dir>/../share/legacy-fingerprints.json) unless
--ssh-dir / --fingerprints or their environment variables say otherwise.

Contract: docs/INTERFACES.md sections 0, 2, 5, 6, 9 (9.6, 9.7), 12 and 13.
Python 3.9 compatible; standard library plus PyYAML only.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only on hosts without PyYAML
    sys.stderr.write("render-config: PyYAML is required (pip install 'PyYAML>=5.4')\n")
    sys.exit(3)

PROG = "render-config"
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_DIR = REPO_ROOT / "config"
DEFAULT_OUT_DIR = REPO_ROOT / "runtime" / "generated"
ENV_CONFIG_DIR = "MU2EDAQ_RENDER_CONFIG_DIR"
ENV_OUT_DIR = "MU2EDAQ_RENDER_OUT"
ENV_SSH_DIR = "MU2EDAQ_RENDER_SSH_DIR"
ENV_FINGERPRINTS = "MU2EDAQ_RENDER_FINGERPRINTS"
# Relative to the parent of the configuration directory (the repository root by default).
SSH_DIR_REL = Path("ssh") / "config.d"
FINGERPRINTS_REL = Path("share") / "legacy-fingerprints.json"

EXIT_OK = 0
EXIT_DIFF = 1
EXIT_USAGE = 2
EXIT_CONFIG = 3
EXIT_IO = 4

# --------------------------------------------------------------------------------------------
# Knob table: docs/INTERFACES.md section 5. Each entry: (section, type, choices, may_be_empty).
#   section  "env"          must be in defaults.yaml "env:" (ENV phase, every shell)
#            "interactive"  must be in "interactive:"
#            "either"       may be in either section (used by the ENV phase too)
#   type     enum | int | pathlist | path | url | realm | skiplist | string (charset only)
# may_be_empty: an empty value counts as unset (section 5), so an empty YAML default would
# silently fall through to the built-in default in lib/core.sh. It is allowed only where the
# built-in default is itself empty.
# --------------------------------------------------------------------------------------------
KNOB_PREFIX = "MU2EDAQ_DOTFILES_"
ENV_ONLY_KNOBS = ("DISABLE",)
KNOBS: Dict[str, Tuple[str, str, Tuple[str, ...], bool]] = {
    "SKIP": ("either", "skiplist", (), True),
    "TRACE": ("either", "enum", ("0", "1"), False),
    "BANNER": ("interactive", "enum", ("login", "always", "never"), False),
    "PATH_PREPEND": ("env", "pathlist", (), False),
    "PATH_APPEND": ("env", "pathlist", (), False),
    "MANPATH_PREPEND": ("env", "pathlist", (), False),
    "KRB": ("interactive", "enum", ("on", "off"), False),
    "KRB_GROUP_KINIT": ("interactive", "enum", ("login", "always", "never"), False),
    "KRB_PURGE_SHARED": ("interactive", "enum", ("always", "person", "never"), False),
    "KRB_KEYTAB_DIR": ("interactive", "path", (), False),
    "KRB_FALLBACK_KEYTAB": ("interactive", "string", (), False),
    "KRB_PRINCIPAL": ("interactive", "string", (), True),
    "KRB_REALM": ("interactive", "realm", (), False),
    "KRB_TIMEOUT": ("interactive", "int", (), False),
    "KRB_COLLECTION_PERSON": ("interactive", "enum", ("ssh-login", "off"), False),
    "KRB_COLLECTION_WINDOW": ("interactive", "int", (), False),
    "IDENTITY_AUTO": ("interactive", "enum", ("on", "off"), False),
    "IDENTITY_BIND": ("interactive", "enum", ("tty", "off"), False),
    "VAULT_ADDR": ("interactive", "url", (), False),
    "VAULT_KV_MOUNT": ("interactive", "string", (), False),
    "VAULT_AUTH_PATH": ("interactive", "string", (), False),
    "VAULT_LOGIN": ("interactive", "enum", ("on", "off"), False),
    "VAULT_SECRETS": ("interactive", "enum", ("on", "off"), False),
    "VAULT_TIMEOUT": ("interactive", "int", (), False),
    "UPDATE_MODE": ("interactive", "enum", ("prompt", "notify", "off"), False),
    "UPDATE_REMOTE": ("interactive", "url", (), False),
    "UPDATE_INTERVAL_H": ("interactive", "int", (), False),
    "UPDATE_RETRY_H": ("interactive", "int", (), False),
    "PROMPT_TIMEOUT": ("interactive", "int", (), False),
    "SNOOZE_H": ("interactive", "int", (), False),
    "INTEGRITY": ("interactive", "enum", ("on", "off"), False),
    "SECRETS_FILE": ("interactive", "path", (), False),
}

# INTERFACES 9.6: characters allowed in a knob value. "$HOME" / "${HOME}" references and a
# leading "~/" are recognised separately and expand at login time.
KNOB_VALUE_CHARS = "A-Za-z0-9 _./:@%+=,~-"
SAFE_VALUE_RE = re.compile(r"[A-Za-z0-9 _./:@%+=,~-]*\Z")
HOME_REF_RE = re.compile(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])")

ACCOUNT_RE = re.compile(r"[a-z_][a-z0-9_-]*\Z")
ACCOUNT_KINDS = ("expert", "shifter", "subsystem", "console", "batch", "hwtest")
IDENT_RE = re.compile(r"[A-Za-z0-9._-]+\Z")
CLASS_RE = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
GROUP_RE = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
GLOB_RE = re.compile(r"[A-Za-z0-9._*?\[\]-]+\Z")
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
USER_RE = re.compile(r"[a-z][a-z0-9._-]*\Z")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+\Z")
TOOL_NAME_RE = re.compile(r"[A-Za-z0-9._+-]+\Z")
MIN_VERSION_RE = re.compile(r"[0-9]+(\.[0-9]+)*\Z")
TOOL_VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._+-]*\Z")
HTTPS_URL_RE = re.compile(r"https://[A-Za-z0-9._~:/?#@%+=,-]+\Z")
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
RELPATH_RE = re.compile(r"[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*\Z")
GIT_REF_RE = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/+-]*\Z")
REALM_RE = re.compile(r"[A-Z0-9][A-Z0-9.-]*\Z")
PRINC_PART_RE = re.compile(r"[A-Za-z0-9._-]+\Z")
# Characters a person's display name may not contain: TSV breakers, quotes, and everything
# lib/emit.sh would drop for csh (INTERFACES section 6).
NAME_FORBIDDEN = set("\t\n\r'\"!\\`$")

TOOL_METHODS = ("none", "tarball")
TOOL_KEYS = ("required", "min_version", "method", "version", "url", "sha256", "bin_relpath")
PACKAGE_KEYS = ("repo", "ref", "install_cmd", "post_install", "status_cmd")
TBD = "TBD"
EMPTY_FIELD = "-"

# ssh (INTERFACES 13). A fragment is ssh/config.d/<name>.conf; ssh_fragments names it without
# ".conf". Expectations compare the output of "ssh -G -F <config> <dest> true" (lower-case
# keywords); dest is passed to ssh as an argument, so it must never start with "-".
SSH_FRAGMENT_RE = re.compile(r"[0-9][0-9]-[a-z0-9][a-z0-9._-]*\Z")
SSH_DEST_RE = re.compile(r"[a-z0-9][a-z0-9.-]*\Z")
SSH_USER_RE = re.compile(r"[a-z_][a-z0-9_-]*\Z")
SSH_JUMP_RE = re.compile(r"(?:[a-z_][a-z0-9_-]*@)?[a-z0-9][a-z0-9.-]*(?::[0-9]{1,5})?\Z")
SSH_BOOL_KEYS = ("gssapiauthentication", "gssapidelegatecredentials", "gssapikeyexchange",
                 "pubkeyauthentication", "warnweakcrypto")
SSH_EXPECT_KEYS = ("hostname", "port", "proxyjump", "user") + SSH_BOOL_KEYS
SSH_EXPECT_ROW_KEYS = ("class", "dest", "expect")

# share/legacy-fingerprints.json (stream T; INTERFACES 12, T-1): {sha256: {source, path, commit,
# date, installed_as}}. installed_as is one of the five legacy files that adoption classifies.
FINGERPRINT_KEYS = ("source", "path", "commit", "date", "installed_as")
LEGACY_INSTALLED_AS = (".aliases", ".bash_logout", ".bash_profile", ".bashrc", ".profile")
SHA7_40_RE = re.compile(r"[0-9a-f]{7,40}\Z")
ISO_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
SOURCE_RE = re.compile(r"[A-Za-z0-9._-]+\Z")

GENERATED_FILES = (
    "README",
    "accounts.tsv",
    "config.csh",
    "config.sh",
    "env.csh",
    "env.sh",
    "hostclass.tsv",
    "hostgroups.csh",
    "hostgroups.sh",
    "kerberos-principals.txt",
    "legacy-fingerprints.tsv",
    "packages.tsv",
    "people.tsv",
    "secrets.tsv",
    "ssh-classes.tsv",
    "ssh-expectations.tsv",
    "tools.tsv",
)

# Names of the YAML inputs. vault.yaml is optional (cross-checked when present); the others
# are required.
REQUIRED_INPUTS = (
    "defaults.yaml",
    "accounts.yaml",
    "hosts.yaml",
    "host-classes.yaml",
    "people.yaml",
    "secrets.yaml",
    "tools.yaml",
    "packages.yaml",
    "kerberos-principals.yaml",
    "ssh-expectations.yaml",
)
OPTIONAL_INPUTS = ("vault.yaml",)


class ConfigError(Exception):
    """One or more problems in the YAML inputs; the message lists every problem found."""


class Problems:
    """Collects validation errors so that one run reports all of them."""

    def __init__(self) -> None:
        self.items: List[str] = []

    def add(self, where: str, msg: str) -> None:
        self.items.append("%s: %s" % (where, msg))

    def raise_if_any(self) -> None:
        if self.items:
            raise ConfigError("\n".join(self.items))


# --------------------------------------------------------------------------------------------
# YAML loading: safe_load semantics plus rejection of duplicate mapping keys, which PyYAML
# otherwise resolves silently (last one wins).
# --------------------------------------------------------------------------------------------
class _StrictLoader(yaml.SafeLoader):
    pass


def _construct_mapping_no_dups(loader: yaml.SafeLoader, node: yaml.MappingNode) -> Dict[Any, Any]:
    loader.flatten_mapping(node)
    seen: Dict[Any, int] = {}
    for key_node, _value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        try:
            first = seen.get(key)
        except TypeError:
            raise yaml.constructor.ConstructorError(
                None, None, "unhashable mapping key", key_node.start_mark)
        if first is not None:
            raise yaml.constructor.ConstructorError(
                None, None,
                "duplicate key %r (first defined on line %d)" % (key, first),
                key_node.start_mark)
        seen[key] = key_node.start_mark.line + 1
    return loader.construct_mapping(node, deep=True)


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
                              _construct_mapping_no_dups)


def load_yaml(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError("config/%s: cannot read: %s" % (path.name, exc.strerror or exc))
    except UnicodeDecodeError as exc:
        raise ConfigError("config/%s: not valid UTF-8: %s" % (path.name, exc))
    try:
        return yaml.load(text, Loader=_StrictLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise ConfigError("config/%s: invalid YAML: %s" % (path.name, exc))


# --------------------------------------------------------------------------------------------
# Small validation helpers
# --------------------------------------------------------------------------------------------
def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    return type(value).__name__


def _scalar_str(value: Any, where: str, probs: Problems, allow_none: bool = True) -> Optional[str]:
    """Return a YAML scalar as str. Booleans are rejected: YAML 1.1 turns on/off/yes/no into
    booleans, which is almost always a quoting mistake in this configuration."""
    if value is None:
        if allow_none:
            return ""
        probs.add(where, "a value is required")
        return None
    if isinstance(value, bool):
        probs.add(where, "is a YAML boolean (%s); quote the value, e.g. \"on\" or \"off\""
                  % ("true" if value else "false"))
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value
    probs.add(where, "expected a string, got %s" % _type_name(value))
    return None


def _mapping(value: Any, where: str, probs: Problems) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        probs.add(where, "expected a mapping, got %s" % _type_name(value))
        return {}
    for key in value:
        if not isinstance(key, str):
            probs.add(where, "keys must be strings, got %s %r" % (_type_name(key), key))
    return {k: v for k, v in value.items() if isinstance(k, str)}


def _str_list(value: Any, where: str, probs: Problems) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        probs.add(where, "expected a list, got %s" % _type_name(value))
        return []
    out = []
    for i, item in enumerate(value):
        s = _scalar_str(item, "%s[%d]" % (where, i), probs, allow_none=False)
        if s is not None:
            out.append(s)
    return out


def _check_top_keys(doc: Dict[str, Any], allowed: Sequence[str], fname: str,
                    probs: Problems) -> None:
    for key in doc:
        if key not in allowed:
            probs.add("config/%s" % fname, "unknown top-level key %r (allowed: %s)"
                      % (key, ", ".join(allowed)))


def _describe_bad_chars(text: str, allowed_re: "re.Pattern[str]") -> str:
    bad = sorted({c for c in text if not allowed_re.match(c)})
    return " ".join(repr(c) for c in bad) or "(none)"


def _tsv_cell(value: str, where: str, probs: Problems) -> str:
    if any(c in value for c in "\t\n\r"):
        probs.add(where, "contains a TAB or newline, which the TSV format cannot hold")
        return EMPTY_FIELD
    if value == "" or value == TBD:
        return EMPTY_FIELD
    return value


# --------------------------------------------------------------------------------------------
# Knob values
# --------------------------------------------------------------------------------------------
Segment = Tuple[str, str]  # ("lit", text) | ("home", "")


def parse_knob_value(raw: str, where: str, probs: Problems) -> Optional[List[Segment]]:
    """Split a knob value into literal text and $HOME references.

    "$HOME" and "${HOME}" may appear anywhere and a leading "~/" means "$HOME/" (as in
    dotfiles.env, INTERFACES 9.6). Every other character must be in the 9.6 charset."""
    s = raw
    segs: List[Segment] = []
    if s.startswith("~/"):
        segs.append(("home", ""))
        s = s[1:]
    pos = 0
    for m in HOME_REF_RE.finditer(s):
        if m.start() > pos:
            segs.append(("lit", s[pos:m.start()]))
        segs.append(("home", ""))
        pos = m.end()
    if pos < len(s):
        segs.append(("lit", s[pos:]))
    ok = True
    for kind, text in segs:
        if kind == "lit" and not SAFE_VALUE_RE.match(text):
            ok = False
            probs.add(where, "value %r contains unsafe character(s) %s; allowed: [%s] plus "
                      "$HOME, ${HOME} and a leading ~/ (INTERFACES 9.6)"
                      % (raw, _describe_bad_chars(text, re.compile(r"[A-Za-z0-9 _./:@%+=,~-]")),
                         KNOB_VALUE_CHARS))
    return segs if ok else None


def _expand_for_check(segs: List[Segment]) -> str:
    return "".join("/HOME" if kind == "home" else text for kind, text in segs)


def _check_knob_type(knob: str, raw: str, segs: List[Segment], where: str,
                     probs: Problems) -> None:
    _section, ktype, choices, may_be_empty = KNOBS[knob]
    if raw == "":
        if not may_be_empty:
            probs.add(where, "must not be empty: an empty value counts as unset (INTERFACES 5), "
                      "so it would fall through to the built-in default in lib/core.sh")
        return
    expanded = _expand_for_check(segs)
    if ktype == "enum":
        if raw not in choices:
            probs.add(where, "%r is not one of: %s" % (raw, ", ".join(choices)))
    elif ktype == "int":
        if not re.match(r"[0-9]+\Z", raw):
            probs.add(where, "%r is not a non-negative integer" % raw)
    elif ktype == "pathlist":
        for elem in expanded.split(":"):
            if not elem.startswith("/"):
                probs.add(where, "element %r of the colon list is not an absolute path "
                          "(use $HOME/... or /...)" % elem)
    elif ktype == "path":
        if ":" in expanded or not expanded.startswith("/"):
            probs.add(where, "%r is not a single absolute path (use $HOME/... or /...)" % raw)
    elif ktype == "url":
        if not raw.startswith("https://") or " " in raw:
            probs.add(where, "%r is not an https:// URL" % raw)
    elif ktype == "skiplist":
        for name in raw.split():
            if not re.match(r"[0-9][0-9]-[A-Za-z0-9._-]+\Z", name):
                probs.add(where, "%r is not a fragment name such as 50-aliases" % name)
    elif ktype == "realm":
        if not REALM_RE.match(raw):
            probs.add(where, "%r is not a Kerberos realm (upper case, e.g. FNAL.GOV)" % raw)


def knob_sh_value(segs: List[Segment]) -> str:
    # Double quotes: nothing in the 9.6 charset is special inside them, and ${HOME:-}
    # expands at login time without tripping "set -u".
    return '"' + "".join("${HOME:-}" if k == "home" else t for k, t in segs) + '"'


CSH_HOME_VAR = "_mu2edaq_cfg_home"


def knob_csh_value(segs: List[Segment]) -> str:
    # ${_mu2edaq_cfg_home} is defined at the top of the file (empty when HOME is unset), so
    # the value never triggers tcsh's fatal "Undefined variable". Braces keep a following ":"
    # from being parsed as a modifier.
    return '"' + "".join("${%s}" % CSH_HOME_VAR if k == "home" else t for k, t in segs) + '"'


# --------------------------------------------------------------------------------------------
# Input model
# --------------------------------------------------------------------------------------------
class Model:
    def __init__(self) -> None:
        self.knobs: Dict[str, Dict[str, Tuple[str, List[Segment]]]] = {"env": {}, "interactive": {}}
        self.accounts: Dict[str, Dict[str, Any]] = {}
        self.host_groups: Dict[str, List[str]] = {}
        self.class_rules: List[Tuple[str, List[str]]] = []
        self.default_class = ""
        self.ssh_class: Dict[str, str] = {}
        # per rule of class_rules: its own ssh_class (overrides ssh_class[class] for its patterns), or None
        self.class_rule_ssh: List[Optional[str]] = []
        self.ssh_fragments: Dict[str, List[str]] = {}
        self.ssh_expectations: List[Tuple[str, str, str, str]] = []
        self.fingerprints: List[Tuple[str, str, str, str, str, str]] = []
        self.people: Dict[str, Tuple[str, str]] = {}
        self.secrets: Dict[str, Tuple[str, str, List[str]]] = {}
        self.tools: Dict[str, Dict[str, str]] = {}
        self.packages: Dict[str, Dict[str, str]] = {}
        self.realm = ""
        self.principals: List[str] = []


def _load_defaults(doc: Any, model: Model, probs: Problems) -> None:
    fname = "defaults.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("env", "interactive"), fname, probs)
    seen_in: Dict[str, str] = {}
    for section in ("env", "interactive"):
        entries = _mapping(top.get(section), "config/%s: %s" % (fname, section), probs)
        for knob, value in entries.items():
            where = "config/%s: %s.%s" % (fname, section, knob)
            if knob.startswith(KNOB_PREFIX):
                probs.add(where, "write the knob without the %s prefix" % KNOB_PREFIX)
                continue
            if knob in ENV_ONLY_KNOBS:
                probs.add(where, "%s is environment-only (INTERFACES 5) and must not have a "
                          "rendered default" % knob)
                continue
            if knob not in KNOBS:
                probs.add(where, "unknown knob (not in the INTERFACES section 5 table)")
                continue
            want = KNOBS[knob][0]
            if want != "either" and want != section:
                probs.add(where, "belongs in the %r section (its phase in INTERFACES 4/5)" % want)
                continue
            if knob in seen_in:
                probs.add(where, "also defined in section %r" % seen_in[knob])
                continue
            seen_in[knob] = section
            raw = _scalar_str(value, where, probs)
            if raw is None:
                continue
            segs = parse_knob_value(raw, where, probs)
            if segs is None:
                continue
            _check_knob_type(knob, raw, segs, where, probs)
            model.knobs[section][knob] = (raw, segs)
    for knob in sorted(KNOBS):
        if knob not in seen_in:
            probs.add("config/%s" % fname, "knob %s has no default; every knob of INTERFACES "
                      "section 5 (except DISABLE) must be defined" % knob)


def _load_accounts(doc: Any, model: Model, classes: Sequence[str], probs: Problems) -> None:
    fname = "accounts.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("accounts",), fname, probs)
    accounts = _mapping(top.get("accounts"), "config/%s: accounts" % fname, probs)
    if not accounts:
        probs.add("config/" + fname, "no accounts defined")
    for name, spec in accounts.items():
        where = "config/%s: accounts.%s" % (fname, name)
        if not ACCOUNT_RE.match(name):
            probs.add(where, "invalid account name")
            continue
        spec_map = _mapping(spec, where, probs)
        for key in spec_map:
            if key not in ("kind", "expected_on", "keytab"):
                probs.add(where, "unknown key %r (allowed: kind, expected_on, keytab)" % key)
        kind = _scalar_str(spec_map.get("kind"), where + ".kind", probs, allow_none=False)
        if kind is not None and kind not in ACCOUNT_KINDS:
            probs.add(where + ".kind", "%r is not one of: %s" % (kind, ", ".join(ACCOUNT_KINDS)))
        expected = _str_list(spec_map.get("expected_on"), where + ".expected_on", probs)
        for cls in expected:
            if cls not in classes:
                probs.add(where + ".expected_on", "unknown host class %r (config/host-classes.yaml)"
                          % cls)
        if len(set(expected)) != len(expected):
            probs.add(where + ".expected_on", "lists a host class twice")
        keytab = _scalar_str(spec_map.get("keytab"), where + ".keytab", probs)
        if keytab and not IDENT_RE.match(keytab):
            probs.add(where + ".keytab", "%r is not a keytab identity name" % keytab)
        model.accounts[name] = {
            "kind": kind or "",
            "expected_on": sorted(set(expected)),
            "keytab": keytab or "",
        }


def _load_hosts(doc: Any, model: Model, probs: Problems) -> None:
    fname = "hosts.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("groups",), fname, probs)
    groups = _mapping(top.get("groups"), "config/%s: groups" % fname, probs)
    for name, patterns in groups.items():
        where = "config/%s: groups.%s" % (fname, name)
        if not GROUP_RE.match(name):
            probs.add(where, "invalid group name (it becomes host.d/group-<name>.*): use "
                      "lower-case letters, digits and '-'")
            continue
        pats = _str_list(patterns, where, probs)
        if not pats:
            probs.add(where, "needs at least one hostname pattern")
        for pat in pats:
            if not GLOB_RE.match(pat):
                probs.add(where, "pattern %r: only letters, digits, '.', '_', '-' and the glob "
                          "characters * ? [ ] are allowed" % pat)
        model.host_groups[name] = sorted(set(pats))


def _load_host_classes(doc: Any, model: Model, probs: Problems) -> None:
    fname = "host-classes.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("classes", "default_class", "ssh_class", "ssh_fragments"), fname, probs)
    rules = top.get("classes")
    if not isinstance(rules, list) or not rules:
        probs.add("config/%s: classes" % fname, "expected a non-empty list of {class, patterns}")
        rules = []
    for i, rule in enumerate(rules):
        where = "config/%s: classes[%d]" % (fname, i)
        rmap = _mapping(rule, where, probs)
        for key in rmap:
            if key not in ("class", "patterns", "ssh_class"):
                probs.add(where, "unknown key %r (allowed: class, patterns, ssh_class)" % key)
        cls = _scalar_str(rmap.get("class"), where + ".class", probs, allow_none=False)
        if cls is None:
            continue
        if not CLASS_RE.match(cls):
            probs.add(where + ".class", "invalid class name %r" % cls)
            continue
        rule_ssh = None
        if "ssh_class" in rmap:
            rule_ssh = _scalar_str(rmap.get("ssh_class"), where + ".ssh_class", probs, allow_none=False)
            if rule_ssh is not None and not CLASS_RE.match(rule_ssh):
                probs.add(where + ".ssh_class", "invalid ssh class name %r" % rule_ssh)
                rule_ssh = None
            elif rule_ssh is not None and cls not in [c for c, _ in model.class_rules]:
                # "install --host-class C" on a host that no rule of C matches takes the first row of C.
                probs.add(where + ".ssh_class", "the first rule of class %r cannot carry an ssh_class (it "
                          "stands for ssh_class.%s)" % (cls, cls))
                rule_ssh = None
        pats = _str_list(rmap.get("patterns"), where + ".patterns", probs)
        if not pats:
            probs.add(where + ".patterns", "needs at least one hostname pattern")
        for pat in pats:
            if not GLOB_RE.match(pat):
                probs.add(where + ".patterns", "pattern %r: only letters, digits, '.', '_', '-' "
                          "and the glob characters * ? [ ] are allowed" % pat)
        model.class_rules.append((cls, pats))
        model.class_rule_ssh.append(rule_ssh)
    ssh = _mapping(top.get("ssh_class"), "config/%s: ssh_class" % fname, probs)
    for cls, sshcls in ssh.items():
        where = "config/%s: ssh_class.%s" % (fname, cls)
        value = _scalar_str(sshcls, where, probs, allow_none=False)
        if value is None:
            continue
        if not CLASS_RE.match(value):
            probs.add(where, "invalid ssh class name %r" % value)
        model.ssh_class[cls] = value
    default = _scalar_str(top.get("default_class"), "config/%s: default_class" % fname, probs,
                          allow_none=False)
    model.default_class = default or ""
    known = [c for c, _ in model.class_rules]
    for cls in known + ([default] if default else []):
        if cls not in model.ssh_class:
            probs.add("config/%s: ssh_class" % fname, "host class %r has no ssh_class entry" % cls)
    for cls in model.ssh_class:
        if cls not in known and cls != default:
            probs.add("config/%s: ssh_class.%s" % (fname, cls), "is not a host class used by any "
                      "rule or by default_class")
    for i, ((cls, _pats), rule_ssh) in enumerate(zip(model.class_rules, model.class_rule_ssh)):
        if rule_ssh is not None and rule_ssh == model.ssh_class.get(cls):
            probs.add("config/%s: classes[%d].ssh_class" % (fname, i), "%r is already ssh_class.%s: drop it"
                      % (rule_ssh, cls))
    _load_ssh_fragments(top, model, probs)


def _used_ssh_classes(model: Model) -> List[str]:
    """Every ssh class a host can get: the ssh_class map's values and the rules' own ssh_class."""
    return sorted(set(model.ssh_class.values()) | {c for c in model.class_rule_ssh if c})


def _load_ssh_fragments(top: Dict[str, Any], model: Model, probs: Problems) -> None:
    """ssh_fragments: {<ssh class>: [<fragment>, ...]} (INTERFACES 13). The names (without .conf)
    are checked against ssh/config.d later, by _check_ssh_fragment_files."""
    fname = "host-classes.yaml"
    if "ssh_fragments" not in top:
        probs.add("config/%s" % fname, "ssh_fragments is required: the ssh/config.d fragments "
                  "of every ssh class (INTERFACES 13)")
        return
    used = _used_ssh_classes(model)
    frags = _mapping(top.get("ssh_fragments"), "config/%s: ssh_fragments" % fname, probs)
    for sshcls, value in frags.items():
        where = "config/%s: ssh_fragments.%s" % (fname, sshcls)
        if sshcls not in used:
            probs.add(where, "is not an ssh class named in ssh_class (%s)" % ", ".join(used))
        names = _str_list(value, where, probs)
        if not names:
            probs.add(where, "needs at least one fragment")
        for name in names:
            if name.endswith(".conf"):
                probs.add(where, "%r: name the fragment without its .conf suffix" % name)
            elif not SSH_FRAGMENT_RE.match(name):
                probs.add(where, "%r is not a fragment name NN-name (two digits, '-', then lower-case "
                          "letters, digits, '.', '_' and '-')" % name)
        if len(set(names)) != len(names):
            probs.add(where, "lists a fragment twice")
        elif names != sorted(names):
            probs.add(where, "must be in ascending order, the order in which the installer "
                      "concatenates them (ssh keeps the first value it reads): %s"
                      % ", ".join(sorted(names)))
        model.ssh_fragments[sshcls] = names
    for sshcls in used:
        if sshcls not in frags:
            probs.add("config/%s: ssh_fragments" % fname, "ssh class %r has no fragment list" % sshcls)


def _check_fragment_text(path: Path, where: str, probs: Problems) -> None:
    """The installer concatenates fragments byte for byte, so each one must end with a newline (or
    its last line would merge with the next fragment's first) and hold plain ASCII text."""
    if not path.is_file():
        probs.add(where, "is not a regular file")
        return
    try:
        data = path.read_bytes()
    except OSError as exc:
        probs.add(where, "cannot read: %s" % (exc.strerror or exc))
        return
    if not data:
        probs.add(where, "is empty")
        return
    if not data.endswith(b"\n"):
        probs.add(where, "does not end with a newline (fragments are concatenated)")
    bad = sorted({b for b in data if (b < 32 and b not in (9, 10)) or b > 126})
    if bad:
        probs.add(where, "contains bytes other than printable ASCII, TAB and LF: %s"
                  % " ".join("0x%02x" % b for b in bad))


def _check_ssh_fragment_files(model: Model, ssh_dir: Path, label: str, probs: Problems) -> None:
    """Every fragment that ssh_fragments names must be a usable <ssh_dir>/<name>.conf, and every
    *.conf file there must be selected by some ssh class (a dead fragment is a mistake)."""
    if not ssh_dir.is_dir():
        probs.add(label, "fragment directory not found (config/host-classes.yaml ssh_fragments "
                  "names its files)")
        return
    present: Dict[str, Path] = {}
    for entry in sorted(ssh_dir.iterdir()):
        if not entry.name.endswith(".conf"):
            continue
        name = entry.name[:-len(".conf")]
        if not SSH_FRAGMENT_RE.match(name):
            probs.add("%s/%s" % (label, entry.name), "is not a fragment name NN-name.conf")
            continue
        present[name] = entry
    selected = sorted({n for names in model.ssh_fragments.values() for n in names
                       if SSH_FRAGMENT_RE.match(n)})
    for name in selected:
        where = "%s/%s.conf" % (label, name)
        if name not in present:
            probs.add(where, "is missing (named in config/host-classes.yaml ssh_fragments)")
            continue
        _check_fragment_text(present[name], where, probs)
    for name in sorted(present):
        if name not in selected:
            probs.add("%s/%s.conf" % (label, name), "is not selected by any ssh class "
                      "(config/host-classes.yaml ssh_fragments): select it or delete it")


def _ssh_expect_value_problem(key: str, value: str) -> Optional[str]:
    if key in SSH_BOOL_KEYS:
        return None if value in ("yes", "no") else '%r is not "yes" or "no"' % value
    if key == "hostname":
        return None if SSH_DEST_RE.match(value) else "%r is not a lower-case host name" % value
    if key == "user":
        return None if SSH_USER_RE.match(value) else "%r is not an account name" % value
    if key == "port":
        if re.match(r"[0-9]{1,5}\Z", value) and 0 < int(value) < 65536:
            return None
        return "%r is not a port number" % value
    # proxyjump: "none" (no jump) or [user@]host[:port].
    if value == "none" or SSH_JUMP_RE.match(value):
        return None
    return '%r is not "none" or [user@]host[:port] (one jump, lower case)' % value


def _load_ssh_expectations(doc: Any, model: Model, probs: Problems) -> None:
    """config/ssh-expectations.yaml: expectations: [{class, dest, expect: {keyword: value}}]
    (INTERFACES 13). class is an ssh class; each keyword is an "ssh -G" keyword in lower case."""
    fname = "ssh-expectations.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("expectations",), fname, probs)
    rows = top.get("expectations")
    if not isinstance(rows, list) or not rows:
        probs.add("config/%s: expectations" % fname, "expected a non-empty list of "
                  "{class, dest, expect}")
        rows = []
    used = _used_ssh_classes(model)
    seen: Dict[Tuple[str, str], int] = {}
    covered = set()
    for i, row in enumerate(rows):
        where = "config/%s: expectations[%d]" % (fname, i)
        rmap = _mapping(row, where, probs)
        for key in rmap:
            if key not in SSH_EXPECT_ROW_KEYS:
                probs.add(where, "unknown key %r (allowed: %s)"
                          % (key, ", ".join(SSH_EXPECT_ROW_KEYS)))
        cls = _scalar_str(rmap.get("class"), where + ".class", probs, allow_none=False)
        dest = _scalar_str(rmap.get("dest"), where + ".dest", probs, allow_none=False)
        if cls is not None and cls not in used:
            probs.add(where + ".class", "%r is not an ssh class named in config/host-classes.yaml "
                      "ssh_class (%s)" % (cls, ", ".join(used)))
            cls = None
        if dest is not None and not SSH_DEST_RE.match(dest):
            probs.add(where + ".dest", "%r is not a lower-case host name or IPv4 address (it is "
                      "passed to ssh as an argument)" % dest)
            dest = None
        if cls is not None and dest is not None:
            if (cls, dest) in seen:
                probs.add(where, "repeats class %s, dest %s of expectations[%d]; merge the rows"
                          % (cls, dest, seen[(cls, dest)]))
            else:
                seen[(cls, dest)] = i
            covered.add(cls)
        expect = _mapping(rmap.get("expect"), where + ".expect", probs)
        if not expect:
            probs.add(where + ".expect", "needs at least one ssh -G keyword")
        for key in sorted(expect):
            kwhere = "%s.expect.%s" % (where, key)
            if key not in SSH_EXPECT_KEYS:
                probs.add(kwhere, "is not a known ssh -G keyword (lower case: %s)"
                          % ", ".join(SSH_EXPECT_KEYS))
                continue
            if isinstance(expect[key], bool):
                probs.add(kwhere, 'is a YAML boolean; quote the value: "yes" or "no"')
                continue
            value = _scalar_str(expect[key], kwhere, probs, allow_none=False)
            if value is None:
                continue
            problem = _ssh_expect_value_problem(key, value)
            if problem:
                probs.add(kwhere, problem)
                continue
            if cls is not None and dest is not None:
                model.ssh_expectations.append((cls, dest, key, value))
    for cls in used:
        if cls not in covered:
            probs.add("config/%s" % fname, "ssh class %r has no expectation rows (its install "
                      "smoke test would check nothing)" % cls)


def _reject_duplicate_json_keys(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key %r" % (key,))
        out[key] = value
    return out


def _load_fingerprints(path: Path, label: str, model: Model, probs: Problems) -> None:
    """share/legacy-fingerprints.json (owner T): {sha256: {source, path, commit, date,
    installed_as}}. Stricter than gen-legacy-fingerprints.py --validate where the TSV needs it:
    every value is a non-empty run of printable ASCII without spaces."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        probs.add(label, "not found (tools/gen-legacy-fingerprints.py writes it)")
        return
    except OSError as exc:
        probs.add(label, "cannot read: %s" % (exc.strerror or exc))
        return
    except UnicodeDecodeError as exc:
        probs.add(label, "not valid UTF-8: %s" % exc)
        return
    try:
        doc = json.loads(text, object_pairs_hook=_reject_duplicate_json_keys)
    except ValueError as exc:
        probs.add(label, "invalid JSON: %s" % exc)
        return
    if not isinstance(doc, dict):
        probs.add(label, "expected a JSON object keyed by sha256, got %s" % type(doc).__name__)
        return
    if not doc:
        probs.add(label, "no fingerprints")
    for digest in sorted(doc):
        entry = doc[digest]
        where = "%s: %s" % (label, digest[:16])
        if not SHA256_RE.match(digest):
            probs.add(where, "key is not a lower-case sha256 hex digest")
            continue
        if not isinstance(entry, dict) or set(entry) != set(FINGERPRINT_KEYS):
            probs.add(where, "entry must be an object with exactly the keys %s"
                      % ", ".join(FINGERPRINT_KEYS))
            continue
        bad = [k for k in FINGERPRINT_KEYS if not isinstance(entry[k], str)
               or not re.match(r"[!-~]+\Z", entry[k])]
        if bad:
            probs.add(where, "%s: every value must be a non-empty string of printable ASCII "
                      "without spaces" % ", ".join(bad))
            continue
        checks = (
            ("installed_as", entry["installed_as"] in LEGACY_INSTALLED_AS,
             "one of %s" % " ".join(LEGACY_INSTALLED_AS)),
            ("source", bool(SOURCE_RE.match(entry["source"])), "a repository name"),
            ("path", bool(RELPATH_RE.match(entry["path"])) and ".." not in entry["path"].split("/"),
             "a relative path"),
            ("commit", bool(SHA7_40_RE.match(entry["commit"])), "an abbreviated commit sha"),
            ("date", bool(ISO_DATE_RE.match(entry["date"])), "a YYYY-MM-DD date"),
        )
        failed = False
        for key, ok, what in checks:
            if not ok:
                probs.add(where, "%s %r is not %s" % (key, entry[key], what))
                failed = True
        if not failed:
            model.fingerprints.append((digest, entry["installed_as"], entry["source"],
                                       entry["path"], entry["commit"], entry["date"]))


def _load_people(doc: Any, model: Model, probs: Problems) -> None:
    fname = "people.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("people",), fname, probs)
    people = _mapping(top.get("people"), "config/%s: people" % fname, probs)
    for user, spec in people.items():
        where = "config/%s: people.%s" % (fname, user)
        if not USER_RE.match(user):
            probs.add(where, "invalid user name")
            continue
        smap = _mapping(spec, where, probs)
        for key in smap:
            if key not in ("name", "email"):
                probs.add(where, "unknown key %r (allowed: name, email)" % key)
        name = _scalar_str(smap.get("name"), where + ".name", probs, allow_none=False)
        email = _scalar_str(smap.get("email"), where + ".email", probs, allow_none=False)
        if name is not None:
            bad = sorted({c for c in name if c in NAME_FORBIDDEN or ord(c) < 32 or ord(c) == 127})
            if bad or not name.strip():
                probs.add(where + ".name", "%r is empty or contains forbidden characters %s "
                          "(no TAB, newline, quotes, ! \\ ` or $)" % (name, " ".join(map(repr, bad))))
        if email is not None and not EMAIL_RE.match(email):
            probs.add(where + ".email", "%r is not a plain e-mail address" % email)
        model.people[user] = (name or "", email or "")


def _load_secrets(doc: Any, model: Model, probs: Problems) -> None:
    fname = "secrets.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("secrets",), fname, probs)
    secrets = _mapping(top.get("secrets"), "config/%s: secrets" % fname, probs)
    for env, spec in secrets.items():
        where = "config/%s: secrets.%s" % (fname, env)
        if not ENV_NAME_RE.match(env):
            probs.add(where, "invalid environment variable name")
            continue
        if env.startswith(KNOB_PREFIX):
            probs.add(where, "the %s prefix is reserved for knobs" % KNOB_PREFIX)
        smap = _mapping(spec, where, probs)
        for key in smap:
            if key not in ("name", "field", "accounts"):
                probs.add(where, "unknown key %r (allowed: name, field, accounts)" % key)
        name = _scalar_str(smap.get("name"), where + ".name", probs, allow_none=False)
        field = _scalar_str(smap.get("field"), where + ".field", probs, allow_none=False)
        for label, value in (("name", name), ("field", field)):
            if value is not None and not IDENT_RE.match(value):
                probs.add("%s.%s" % (where, label), "%r: only letters, digits, '.', '_' and '-'"
                          % value)
        accts = _str_list(smap.get("accounts"), where + ".accounts", probs)
        for acct in accts:
            if acct not in model.accounts:
                probs.add(where + ".accounts", "unknown account %r (config/accounts.yaml)" % acct)
        model.secrets[env] = (name or "", field or "", sorted(set(accts)))


def _load_tools(doc: Any, model: Model, probs: Problems) -> None:
    fname = "tools.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("tools",), fname, probs)
    tools = _mapping(top.get("tools"), "config/%s: tools" % fname, probs)
    for name, spec in tools.items():
        where = "config/%s: tools.%s" % (fname, name)
        if not TOOL_NAME_RE.match(name):
            probs.add(where, "invalid tool name")
            continue
        smap = _mapping(spec, where, probs)
        for key in smap:
            if key not in TOOL_KEYS:
                probs.add(where, "unknown key %r (allowed: %s)" % (key, ", ".join(TOOL_KEYS)))
        required = smap.get("required")
        if not isinstance(required, bool):
            probs.add(where + ".required", "must be true or false")
        fields: Dict[str, str] = {"required": "1" if required is True else "0"}
        for key in ("min_version", "method", "version", "url", "sha256", "bin_relpath"):
            value = _scalar_str(smap.get(key), "%s.%s" % (where, key), probs)
            fields[key] = value if value is not None else ""
        if fields["method"] not in TOOL_METHODS:
            probs.add(where + ".method", "%r is not one of: %s"
                      % (fields["method"], ", ".join(TOOL_METHODS)))
        if fields["min_version"] and not MIN_VERSION_RE.match(fields["min_version"]):
            probs.add(where + ".min_version", "%r is not a dotted number" % fields["min_version"])
        checks = (("version", TOOL_VERSION_RE, "a version string"),
                  ("url", HTTPS_URL_RE, "an https:// URL without shell metacharacters"),
                  ("sha256", SHA256_RE, "64 lower-case hex digits"),
                  ("bin_relpath", RELPATH_RE, "a relative path"))
        for key, rx, what in checks:
            value = fields[key]
            if value in ("", TBD):
                continue
            if not rx.match(value) or (key == "bin_relpath" and ".." in value.split("/")):
                probs.add("%s.%s" % (where, key), "%r is not %s" % (value, what))
        if fields["method"] == "none":
            for key in ("version", "url", "sha256", "bin_relpath"):
                if fields[key] not in ("", TBD):
                    probs.add("%s.%s" % (where, key), "is meaningless with method none")
        model.tools[name] = fields


def _check_command(value: str, where: str, probs: Problems) -> None:
    bad = sorted({c for c in value if ord(c) < 32 or ord(c) == 127})
    if bad:
        probs.add(where, "contains control characters %s" % " ".join(map(repr, bad)))
    if value.strip() == EMPTY_FIELD:
        probs.add(where, "%r is reserved for an empty field" % EMPTY_FIELD)


def _load_packages(doc: Any, model: Model, probs: Problems) -> None:
    fname = "packages.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("packages",), fname, probs)
    packages = _mapping(top.get("packages"), "config/%s: packages" % fname, probs)
    for name, spec in packages.items():
        where = "config/%s: packages.%s" % (fname, name)
        if not IDENT_RE.match(name):
            probs.add(where, "invalid package name")
            continue
        smap = _mapping(spec, where, probs)
        for key in smap:
            if key not in PACKAGE_KEYS:
                probs.add(where, "unknown key %r (allowed: %s)" % (key, ", ".join(PACKAGE_KEYS)))
        fields: Dict[str, str] = {}
        for key in PACKAGE_KEYS:
            value = _scalar_str(smap.get(key), "%s.%s" % (where, key), probs)
            fields[key] = value if value is not None else ""
        if not HTTPS_URL_RE.match(fields["repo"]):
            probs.add(where + ".repo", "%r is not an https:// git URL" % fields["repo"])
        ref = fields["ref"]
        if ref == "":
            probs.add(where + ".ref", "is required (a released tag, or TBD)")
        elif ref != TBD and not GIT_REF_RE.match(ref):
            probs.add(where + ".ref", "%r is not a safe git ref (it must not start with '-')" % ref)
        if fields["install_cmd"].strip() == "":
            probs.add(where + ".install_cmd", "is required")
        for key in ("install_cmd", "post_install", "status_cmd"):
            _check_command(fields[key], "%s.%s" % (where, key), probs)
        model.packages[name] = fields


def _load_principals(doc: Any, model: Model, probs: Problems) -> None:
    fname = "kerberos-principals.yaml"
    top = _mapping(doc, "config/" + fname, probs)
    _check_top_keys(top, ("realm", "group_principals"), fname, probs)
    realm = _scalar_str(top.get("realm"), "config/%s: realm" % fname, probs, allow_none=False)
    if realm is not None and not REALM_RE.match(realm):
        probs.add("config/%s: realm" % fname, "%r is not a Kerberos realm" % realm)
    model.realm = realm or ""
    princs = _str_list(top.get("group_principals"), "config/%s: group_principals" % fname, probs)
    for i, princ in enumerate(princs):
        where = "config/%s: group_principals[%d]" % (fname, i)
        name, at, prealm = princ.rpartition("@")
        if not at or not name:
            probs.add(where, "%r has no @REALM" % princ)
            continue
        if prealm != model.realm:
            probs.add(where, "%r is not in realm %s" % (princ, model.realm))
        parts = name.split("/")
        if len(parts) < 2:
            probs.add(where, "%r looks like a person principal (no '/' component); only group "
                      "(service) principals may be listed (public repo)" % princ)
            continue
        if not all(PRINC_PART_RE.match(p) for p in parts):
            probs.add(where, "%r contains characters outside [A-Za-z0-9._-]" % princ)
    if len(set(princs)) != len(princs):
        probs.add("config/%s: group_principals" % fname, "lists a principal twice")
    model.principals = sorted(set(princs))


def _cross_check(model: Model, vault_doc: Any, probs: Problems) -> None:
    interactive = model.knobs["interactive"]

    def knob_raw(knob: str) -> Optional[str]:
        entry = interactive.get(knob) or model.knobs["env"].get(knob)
        return entry[0] if entry else None

    realm = knob_raw("KRB_REALM")
    if realm is not None and model.realm and realm != model.realm:
        probs.add("config/defaults.yaml: interactive.KRB_REALM",
                  "%r differs from config/kerberos-principals.yaml realm %r" % (realm, model.realm))
    if vault_doc is None:
        return
    vault = _mapping(_mapping(vault_doc, "config/vault.yaml", probs).get("vault"),
                     "config/vault.yaml: vault", probs)
    pairs = (("addr", "VAULT_ADDR"), ("kv_mount", "VAULT_KV_MOUNT"), ("auth_path", "VAULT_AUTH_PATH"))
    for vkey, knob in pairs:
        if vkey in vault and knob_raw(knob) is not None and str(vault[vkey]) != knob_raw(knob):
            probs.add("config/defaults.yaml: interactive.%s" % knob,
                      "%r differs from config/vault.yaml vault.%s %r"
                      % (knob_raw(knob), vkey, vault[vkey]))
    flags = (("login_at_session_start", "VAULT_LOGIN"), ("secrets_enabled", "VAULT_SECRETS"))
    for vkey, knob in flags:
        if vkey in vault and knob_raw(knob) is not None:
            if not isinstance(vault[vkey], bool):
                probs.add("config/vault.yaml: vault.%s" % vkey, "must be true or false")
                continue
            want = "on" if vault[vkey] else "off"
            if knob_raw(knob) != want:
                probs.add("config/defaults.yaml: interactive.%s" % knob,
                          "%r contradicts config/vault.yaml vault.%s: %s"
                          % (knob_raw(knob), vkey, "true" if vault[vkey] else "false"))


def source_paths(config_dir: Path, ssh_dir: Optional[Path] = None,
                 fingerprints: Optional[Path] = None) -> Tuple[Path, str, Path, str]:
    """(ssh_dir, label, fingerprints, label). Inputs not given are taken next to the configuration
    directory, as in the repository (<config-dir>/../ssh/config.d and
    <config-dir>/../share/legacy-fingerprints.json); messages then name them relative to it."""
    tree = config_dir.resolve().parent
    if ssh_dir is None:
        ssh_dir, ssh_label = tree / SSH_DIR_REL, SSH_DIR_REL.as_posix()
    else:
        ssh_label = str(ssh_dir)
    if fingerprints is None:
        fingerprints, fp_label = tree / FINGERPRINTS_REL, FINGERPRINTS_REL.as_posix()
    else:
        fp_label = str(fingerprints)
    return ssh_dir, ssh_label, fingerprints, fp_label


def load_model(config_dir: Path, ssh_dir: Optional[Path] = None,
               fingerprints: Optional[Path] = None) -> Model:
    if not config_dir.is_dir():
        raise ConfigError("%s: configuration directory not found" % config_dir)
    missing = [n for n in REQUIRED_INPUTS if not (config_dir / n).is_file()]
    if missing:
        raise ConfigError("\n".join("config/%s: required input file is missing" % n
                                    for n in missing))
    ssh_dir, ssh_label, fingerprints, fp_label = source_paths(config_dir, ssh_dir, fingerprints)
    docs = {n: load_yaml(config_dir / n) for n in REQUIRED_INPUTS}
    vault_doc = load_yaml(config_dir / "vault.yaml") if (config_dir / "vault.yaml").is_file() else None
    model = Model()
    probs = Problems()
    _load_defaults(docs["defaults.yaml"], model, probs)
    _load_host_classes(docs["host-classes.yaml"], model, probs)
    classes = [c for c, _ in model.class_rules] + ([model.default_class] if model.default_class else [])
    _load_accounts(docs["accounts.yaml"], model, classes, probs)
    _load_hosts(docs["hosts.yaml"], model, probs)
    _load_people(docs["people.yaml"], model, probs)
    _load_secrets(docs["secrets.yaml"], model, probs)
    _load_tools(docs["tools.yaml"], model, probs)
    _load_packages(docs["packages.yaml"], model, probs)
    _load_principals(docs["kerberos-principals.yaml"], model, probs)
    _load_ssh_expectations(docs["ssh-expectations.yaml"], model, probs)
    _check_ssh_fragment_files(model, ssh_dir, ssh_label, probs)
    _load_fingerprints(fingerprints, fp_label, model, probs)
    _cross_check(model, vault_doc, probs)
    probs.raise_if_any()
    return model


# --------------------------------------------------------------------------------------------
# Renderers. Every function returns the complete file text; nothing depends on time, the
# environment or dict iteration order beyond what is sorted here.
# --------------------------------------------------------------------------------------------
GEN_BANNER = "Generated by tools/render-config.py from %s. DO NOT EDIT: change the YAML and re-render."


def _header(comment: str, sources: str, lines: Sequence[str], shellcheck: bool = False) -> List[str]:
    out = []
    if shellcheck:
        out.append("# shellcheck shell=sh")
    out.append("%s %s" % (comment, GEN_BANNER % sources))
    out.extend("%s %s" % (comment, line) if line else comment for line in lines)
    return out


def render_knobs_sh(knobs: Dict[str, Tuple[str, List[Segment]]], section: str) -> str:
    phase = ("ENV-phase knob defaults (every shell, interactive or not)" if section == "env"
             else "Interactive knob defaults (interactive shells and helpers)")
    out = _header("#", "config/defaults.yaml (%s)" % section, [
        "%s." % phase,
        "POSIX sh, builtins only; sourced by lib/core.sh df_cfg_load. Each assignment applies",
        "only if the variable is unset or empty (INTERFACES 5: the environment and",
        "~/.mu2edaq/dotfiles.env win). The knobs are shell variables and are never exported.",
    ], shellcheck=True)
    out.append("# The knobs are read by the sourcing driver, not by this file.")
    out.append("# shellcheck disable=SC2034")
    for knob in sorted(knobs):
        var = KNOB_PREFIX + knob
        out.append('[ -n "${%s:-}" ] || %s=%s' % (var, var, knob_sh_value(knobs[knob][1])))
    return "\n".join(out) + "\n"


def render_knobs_csh(knobs: Dict[str, Tuple[str, List[Segment]]], section: str) -> str:
    phase = ("ENV-phase knob defaults (every shell, interactive or not)" if section == "env"
             else "Interactive knob defaults (interactive shells)")
    out = _header("#", "config/defaults.yaml (%s)" % section, [
        "%s. tcsh, builtins only." % phase,
        "Each assignment applies only if the variable is unset or empty; the knobs are shell",
        "variables (set), never setenv. $%VAR is used for the emptiness test because \"$VAR\"",
        "fails on values that contain a newline.",
    ])
    uses_home = any(k == "home" for _, segs in knobs.values() for k, _ in segs)
    if uses_home:
        out += [
            "if ($?HOME) then",
            "  set %s=$HOME:q" % CSH_HOME_VAR,
            "else",
            '  set %s=""' % CSH_HOME_VAR,
            "endif",
        ]
    for knob in sorted(knobs):
        var = KNOB_PREFIX + knob
        out.append('if (! $?%s) set %s=""' % (var, var))
        out.append("if ($%%%s == 0) set %s=%s" % (var, var, knob_csh_value(knobs[knob][1])))
    if uses_home:
        out.append("unset %s" % CSH_HOME_VAR)
    return "\n".join(out) + "\n"


def render_hostgroups_sh(groups: Dict[str, List[str]]) -> str:
    out = _header("#", "config/hosts.yaml", [
        "_mu2edaq_hostgroups [HOST]: set _mu2edaq_groups to the space-separated, sorted list of",
        "host groups (runtime/host.d/group-<name>.*) whose shell-glob patterns match the short",
        "name of HOST (default: $HOSTNAME; dash does not set HOSTNAME, so pass the host there).",
        "POSIX sh, builtins only.",
    ], shellcheck=True)
    out.append("_mu2edaq_hostgroups() {")
    out.append("  # HOSTNAME is set by bash only; under other shells the caller passes HOST.")
    out.append("  # shellcheck disable=SC3028")
    out.append("  _mu2edaq_hg_h=${1:-${HOSTNAME:-}}")
    out.append("  _mu2edaq_hg_h=${_mu2edaq_hg_h%%.*}")
    out.append("  _mu2edaq_groups=")
    out.append('  if [ -n "$_mu2edaq_hg_h" ]; then')
    for name in sorted(groups):
        pats = "|".join(groups[name])
        out.append('    case $_mu2edaq_hg_h in %s) _mu2edaq_groups="$_mu2edaq_groups %s" ;; esac'
                   % (pats, name))
    out.append("  fi")
    out.append("  _mu2edaq_groups=${_mu2edaq_groups# }")
    out.append("  unset _mu2edaq_hg_h")
    out.append("  return 0")
    out.append("}")
    return "\n".join(out) + "\n"


def render_hostgroups_csh(groups: Dict[str, List[str]]) -> str:
    out = _header("#", "config/hosts.yaml", [
        "Sets the word list _mu2edaq_groups to the sorted host groups whose shell-glob patterns",
        "match the short host name $HOST:ar (tcsh sets HOST at startup). tcsh, builtins only.",
        "The =~ patterns must stay unquoted: a quoted pattern is compared literally.",
    ])
    out.append("set _mu2edaq_groups=()")
    out.append("if ($?HOST) then")
    out.append("  set _mu2edaq_hg_h=$HOST:ar:q")
    for name in sorted(groups):
        cond = " || ".join('"$_mu2edaq_hg_h" =~ %s' % p for p in groups[name])
        out.append("  if (%s) set _mu2edaq_groups=($_mu2edaq_groups %s)" % (cond, name))
    out.append("  unset _mu2edaq_hg_h")
    out.append("endif")
    return "\n".join(out) + "\n"


def _tsv(rows: List[List[str]], where: str, probs: Problems) -> str:
    lines = []
    for row in rows:
        lines.append("\t".join(_tsv_cell(c, where, probs) for c in row))
    return "".join(line + "\n" for line in lines)


def render_hostclass(model: Model, probs: Problems) -> str:
    rows = []
    for (cls, pats), rule_ssh in zip(model.class_rules, model.class_rule_ssh):
        for pat in pats:
            rows.append([pat, cls, rule_ssh or model.ssh_class.get(cls, "")])
    rows.append(["*", model.default_class, model.ssh_class.get(model.default_class, "")])
    return _tsv(rows, "hostclass.tsv", probs)


def render_accounts(model: Model, probs: Problems) -> str:
    rows = [[name, a["kind"], a["keytab"], ",".join(a["expected_on"])]
            for name, a in sorted(model.accounts.items())]
    return _tsv(rows, "accounts.tsv", probs)


def render_people(model: Model, probs: Problems) -> str:
    rows = [[user, name, email] for user, (name, email) in sorted(model.people.items())]
    return _tsv(rows, "people.tsv", probs)


def render_secrets(model: Model, probs: Problems) -> str:
    rows = [[env, name, field, ",".join(accts)]
            for env, (name, field, accts) in sorted(model.secrets.items())]
    return _tsv(rows, "secrets.tsv", probs)


def render_tools(model: Model, probs: Problems) -> str:
    cols = ("required", "min_version", "method", "version", "url", "sha256", "bin_relpath")
    rows = [[name] + [t[c] for c in cols] for name, t in sorted(model.tools.items())]
    return _tsv(rows, "tools.tsv", probs)


def render_packages(model: Model, probs: Problems) -> str:
    cols = ("repo", "ref", "install_cmd", "post_install", "status_cmd")
    rows = [[name] + [p[c] for c in cols] for name, p in sorted(model.packages.items())]
    return _tsv(rows, "packages.tsv", probs)


def render_principals(model: Model) -> str:
    return "".join(p + "\n" for p in model.principals)


def _tsv_exact(rows: List[Sequence[str]]) -> str:
    """TSV of values validated on input (non-empty, no TAB, CR or LF): written exactly, without
    the "-" and TBD mapping of _tsv."""
    for row in rows:
        assert all(c and not any(x in c for x in "\t\r\n") for c in row), row
    return "".join("\t".join(row) + "\n" for row in rows)


def render_ssh_classes(model: Model) -> str:
    # sshclass, comma-separated fragments in concatenation order (INTERFACES 13).
    return _tsv_exact([[cls, ",".join(model.ssh_fragments[cls])]
                       for cls in sorted(model.ssh_fragments)])


def render_ssh_expectations(model: Model) -> str:
    # sshclass, dest, keyword, value; sorted, so the rows of one (class, dest) are adjacent.
    return _tsv_exact(sorted(model.ssh_expectations))


def render_fingerprints(model: Model) -> str:
    # T-1: sha256, installed_as, source, path, commit, date; sorted as LC_ALL=C sort would.
    lines = sorted(("\t".join(row) for row in model.fingerprints), key=lambda s: s.encode("utf-8"))
    return "".join(line + "\n" for line in lines)


README_TEXT = """\
runtime/generated/ -- GENERATED FILES. DO NOT EDIT.

Every file in this directory is written by tools/render-config.py from config/*.yaml
(docs/INTERFACES.md, decision D24). To change one, edit the YAML and re-render:

    python3 tools/render-config.py            # rewrite runtime/generated/
    python3 tools/render-config.py --check    # exit 1 if these files are stale (CI)

A hand edit is overwritten by the next render, fails the CI check, and shows up as drift in
the integrity check of every account that installs the release (the files are in its MANIFEST).

Files
  env.sh  env.csh         ENV-phase knob defaults (config/defaults.yaml, section env).
                          Sourced in every shell; builtins only.
  config.sh  config.csh   Interactive knob defaults (config/defaults.yaml, section interactive).
                          In all four files each assignment applies only if the variable is
                          unset or empty; $HOME expands when the file is sourced.
  hostgroups.sh           Defines _mu2edaq_hostgroups [HOST], which sets _mu2edaq_groups to the
                          space-separated, sorted host groups of the short host name
                          (config/hosts.yaml).
  hostgroups.csh          Sets the word list _mu2edaq_groups from $HOST:ar.
  hostclass.tsv           pattern, class, sshclass (config/host-classes.yaml). Rules are in
                          YAML order and the first matching pattern wins; the last row, "*",
                          carries default_class. sshclass is the rule's own ssh_class, else
                          ssh_class[class].
  accounts.tsv            account, kind, keytab, expected_on (config/accounts.yaml).
                          keytab "-" means the account name; expected_on is a comma-separated
                          list of host classes, "-" when empty.
  people.tsv              user, name, email (config/people.yaml).
  secrets.tsv             ENV, name, field, accounts (config/secrets.yaml). The Vault path is
                          <VAULT_KV_MOUNT>/secrets/<account>/<name>; accounts is a
                          comma-separated list, "-" meaning every account.
  tools.tsv               name, required (1 or 0), min_version, method, version, url, sha256,
                          bin_relpath (config/tools.yaml).
  packages.tsv            name, repo, ref, install_cmd, post_install, status_cmd
                          (config/packages.yaml). A ref of "-" (TBD) means "not released yet".
  kerberos-principals.txt One group (service) principal per line
                          (config/kerberos-principals.yaml).
  ssh-classes.tsv         sshclass, fragments (config/host-classes.yaml ssh_fragments). The
                          fragments are ssh/config.d/<name>.conf names without ".conf", comma-
                          separated, in the order the installer concatenates them into the
                          release's ssh/config. sshclass is column 3 of hostclass.tsv.
  ssh-expectations.tsv    sshclass, dest, keyword, value (config/ssh-expectations.yaml): what
                          "ssh -G -F <config> <dest> true" must print for keyword (the trailing
                          command keeps OpenSSH from warning about a missing terminal). One
                          row per keyword; the rows of one dest are adjacent. Boolean values
                          are yes/no, and ssh may print them as true/false. proxyjump "none"
                          means no proxyjump line. A keyword the local ssh never prints is
                          unknown to that ssh build and is skipped.
  legacy-fingerprints.tsv sha256, installed_as, source, path, commit, date
                          (share/legacy-fingerprints.json): the pristine legacy login files. A
                          replaced ~/<installed_as> whose sha256 is listed with that same
                          installed_as is pristine legacy, anything else is hand-edited.

TSV conventions
  - One record per line, fields separated by exactly one TAB; no header and no comments.
  - An empty or TBD value is written as "-", so no field is ever empty. (TAB is IFS white
    space in sh: "read" would merge two adjacent TABs and shift the columns.)
  - Fields never contain TAB, CR or newline. Lists are comma-separated without spaces.
  - Rows are sorted by their first column, except hostclass.tsv (YAML rule order).
  - Read them in sh with IFS set to a single TAB character and read -r, for example
        tab=$(printf '\\t'); while IFS=$tab read -r name kind keytab expected; do ...; done < accounts.tsv
"""


def render_all(config_dir: Path, ssh_dir: Optional[Path] = None,
               fingerprints: Optional[Path] = None) -> Dict[str, str]:
    model = load_model(config_dir, ssh_dir, fingerprints)
    probs = Problems()
    files = {
        "README": README_TEXT,
        "env.sh": render_knobs_sh(model.knobs["env"], "env"),
        "env.csh": render_knobs_csh(model.knobs["env"], "env"),
        "config.sh": render_knobs_sh(model.knobs["interactive"], "interactive"),
        "config.csh": render_knobs_csh(model.knobs["interactive"], "interactive"),
        "hostgroups.sh": render_hostgroups_sh(model.host_groups),
        "hostgroups.csh": render_hostgroups_csh(model.host_groups),
        "hostclass.tsv": render_hostclass(model, probs),
        "accounts.tsv": render_accounts(model, probs),
        "people.tsv": render_people(model, probs),
        "secrets.tsv": render_secrets(model, probs),
        "tools.tsv": render_tools(model, probs),
        "packages.tsv": render_packages(model, probs),
        "kerberos-principals.txt": render_principals(model),
        "ssh-classes.tsv": render_ssh_classes(model),
        "ssh-expectations.tsv": render_ssh_expectations(model),
        "legacy-fingerprints.tsv": render_fingerprints(model),
    }
    probs.raise_if_any()
    assert tuple(sorted(files)) == GENERATED_FILES
    return files


# --------------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------------
def _read_existing(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        return "\x00<not valid UTF-8>\n"


def check_outputs(out_dir: Path, files: Dict[str, str]) -> List[str]:
    """Return human-readable differences between out_dir and a fresh render ([] if none)."""
    problems: List[str] = []
    if not out_dir.is_dir():
        return ["%s: output directory does not exist" % out_dir]
    for name in sorted(files):
        current = _read_existing(out_dir / name)
        if current is None:
            problems.append("missing: %s" % name)
            continue
        if current != files[name]:
            diff = difflib.unified_diff(current.splitlines(True), files[name].splitlines(True),
                                        "%s (committed)" % name, "%s (rendered)" % name)
            problems.append("stale: %s\n%s" % (name, "".join(diff).rstrip("\n")))
    for entry in sorted(p.name for p in out_dir.iterdir()):
        if entry not in files:
            problems.append("unexpected: %s (not produced by the renderer; delete it)" % entry)
    return problems


def write_outputs(out_dir: Path, files: Dict[str, str]) -> List[str]:
    """Write changed files atomically (temp file + rename). Returns the names written."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in sorted(files):
        dest = out_dir / name
        if _read_existing(dest) == files[name]:
            continue
        fd, tmp = tempfile.mkstemp(prefix=".%s." % name, dir=str(out_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(files[name])
            os.chmod(tmp, 0o644)
            os.replace(tmp, str(dest))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        written.append(name)
    return written


def _version() -> str:
    try:
        return (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="render-config.py",
        description="Render config/*.yaml into runtime/generated/ (env.sh, config.sh, csh twins, "
                    "host groups and classes, and the TSV tables the login runtime and the "
                    "installer read). The output is deterministic and is committed.",
        epilog="Environment: %s (default for --config-dir), %s (default for --out), "
               "%s (default for --ssh-dir), %s (default for --fingerprints). "
               "Precedence: command line > environment > built-in default. "
               "Exit status: 0 success (or up to date with --check), 1 --check found "
               "differences, 2 usage error, 3 invalid or unreadable configuration, "
               "4 cannot write the output."
               % (ENV_CONFIG_DIR, ENV_OUT_DIR, ENV_SSH_DIR, ENV_FINGERPRINTS),
    )
    parser.add_argument("--version", action="version", version="%%(prog)s %s" % _version())
    parser.add_argument("--config-dir", metavar="DIR",
                        help="read the YAML from DIR (default: %s)" % DEFAULT_CONFIG_DIR)
    parser.add_argument("--out", metavar="DIR",
                        help="write to (or, with --check, compare against) DIR "
                             "(default: %s)" % DEFAULT_OUT_DIR)
    parser.add_argument("--ssh-dir", metavar="DIR",
                        help="the ssh/config.d fragments that ssh_fragments of host-classes.yaml "
                             "names (default: <config-dir>/../%s)" % SSH_DIR_REL.as_posix())
    parser.add_argument("--fingerprints", metavar="FILE",
                        help="the legacy fingerprint table rendered to legacy-fingerprints.tsv "
                             "(default: <config-dir>/../%s)" % FINGERPRINTS_REL.as_posix())
    parser.add_argument("--check", action="store_true",
                        help="do not write; exit 1 if DIR differs from a fresh render "
                             "(stale, missing or unexpected files)")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="print only errors and differences")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    config_dir = Path(args.config_dir or os.environ.get(ENV_CONFIG_DIR) or DEFAULT_CONFIG_DIR)
    out_dir = Path(args.out or os.environ.get(ENV_OUT_DIR) or DEFAULT_OUT_DIR)
    ssh_dir = args.ssh_dir or os.environ.get(ENV_SSH_DIR) or None
    fingerprints = args.fingerprints or os.environ.get(ENV_FINGERPRINTS) or None
    try:
        files = render_all(config_dir, Path(ssh_dir) if ssh_dir else None,
                           Path(fingerprints) if fingerprints else None)
    except ConfigError as exc:
        for line in str(exc).splitlines():
            sys.stderr.write("%s: error: %s\n" % (PROG, line))
        sys.stderr.write("%s: configuration is invalid; nothing was written\n" % PROG)
        return EXIT_CONFIG
    if args.check:
        problems = check_outputs(out_dir, files)
        if problems:
            sys.stdout.write("\n".join(problems) + "\n")
            sys.stderr.write("%s: %s is out of date with %s: run tools/render-config.py\n"
                             % (PROG, out_dir, config_dir))
            return EXIT_DIFF
        if not args.quiet:
            sys.stderr.write("%s: %s is up to date (%d files)\n" % (PROG, out_dir, len(files)))
        return EXIT_OK
    try:
        written = write_outputs(out_dir, files)
    except OSError as exc:
        sys.stderr.write("%s: error: cannot write %s: %s\n" % (PROG, out_dir, exc))
        return EXIT_IO
    if not args.quiet:
        if written:
            sys.stderr.write("%s: wrote %s in %s\n" % (PROG, " ".join(written), out_dir))
        else:
            sys.stderr.write("%s: %s already up to date (%d files)\n" % (PROG, out_dir, len(files)))
        extra = sorted(p.name for p in out_dir.iterdir() if p.name not in files)
        if extra:
            sys.stderr.write("%s: warning: unexpected files in %s (not removed): %s\n"
                             % (PROG, out_dir, " ".join(extra)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
