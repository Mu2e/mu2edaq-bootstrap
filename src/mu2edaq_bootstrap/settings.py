"""Settings for the fleet operator tools, with the origin of every value recorded.

Precedence, highest first (docs/INTERFACES.md section 0, docs/DESIGN.md C.1):

====  ==============================================================  ===========
rank  layer                                                           ``sources``
====  ==============================================================  ===========
1     command line: an attribute of the argparse Namespace that is    ``"cli"``
      not ``None`` (give every settings-managed argparse option
      ``default=None`` so that "not given" is distinguishable)
2     environment: ``MU2EDAQ_DOTFILES_<NAME>``; an empty value counts  ``"env"``
      as unset
3     ``.env`` files (dotenv), in the order given; the first file     ``"dotenv"``
      that sets a key wins; only ``MU2EDAQ_DOTFILES_*`` keys are read
4     YAML files, in the order given; the first file that sets a key  ``"yaml"``
      wins. Mapping-valued options are merged per key across files,
      the higher-ranked file winning each key. ``null`` means "not
      set in this file"
5     the built-in default                                           ``"default"``
====  ==============================================================  ===========

``load_settings`` returns a :class:`types.SimpleNamespace` (``Settings``) with one attribute per option
plus four bookkeeping attributes:

- ``sources``: ``{name: "cli"|"env"|"dotenv"|"yaml"|"default"}``;
- ``origins``: ``{name: human-readable origin}``, for example ``MU2EDAQ_DOTFILES_PER_JUMP`` or
  ``/repo/config/fleet.yaml:limits.per_jump``; ``--show-config`` prints these (see :func:`describe`);
- ``files``: the ``(kind, path)`` of every dotenv and YAML file that existed and was read;
- ``warnings``: unknown YAML keys and malformed dotenv lines (never fatal).

Options are described by the ``defaults`` mapping. A plain value is its own default, and its Python type
selects the parser (``bool``, ``int``, ``float``, ``str``, list/tuple -> ``list``, ``dict``). An
:class:`Option` adds a YAML key path that differs from the name (``limits.total`` for ``parallel``), a
different environment suffix, an explicit kind, or the allowed choices.

String values (environment, dotenv, a CLI string for a non-string option) are parsed as follows:

- ``bool``: ``1 true yes on`` / ``0 false no off`` (case-insensitive);
- ``int`` / ``float``: decimal literals;
- ``list``: ``a,b,c`` (comma-separated, blanks dropped) or a YAML flow sequence ``[a, b]``;
- ``dict``: ``key=value,key=value`` or a YAML flow mapping ``{mgr: [login, root], mc2: [login]}``.

Lists are returned as tuples; mappings as new dicts whose list values are tuples.

:data:`FLEET_DEFAULTS` is the canonical option table of ``mu2edaq-dotfiles-deploy`` and
``mu2edaq-dotfiles-report`` (``config/fleet.yaml``). ``sshcmd``, ``access`` and ``executor`` read these
attribute names, and every reader falls back to the same built-in defaults when an attribute is absent.
It includes the report's ``report_checks`` and ``report_fail_on`` (YAML ``report.*``; INTERFACES 17.1
OD-10), so one table keeps every knob name unique and ``--show-config`` of either tool shows every key of the
shared file. Deploy adds :data:`DEPLOY_OPTIONS` (meant for the environment, ``.env`` or the command line).
The unknown-key warning has one rule for every caller: a key is unknown only when neither table reads it, so
the report never warns about deploy's keys and deploy never about ``report.*`` (C-6/D-5).
"""

from __future__ import annotations

import json
import os
import re
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import yaml

__all__ = [
    "DEPLOY_OPTIONS",
    "ENV_PREFIX",
    "FLEET_DEFAULTS",
    "KINDS",
    "Option",
    "SOURCES",
    "Settings",
    "SettingsError",
    "describe",
    "load_settings",
    "read_dotenv",
    "standard_paths",
]

#: Prefix of every environment / dotenv variable the operator tools read.
ENV_PREFIX = "MU2EDAQ_DOTFILES_"
#: The values ``Settings.sources`` may hold, highest precedence first.
SOURCES = ("cli", "env", "dotenv", "yaml", "default")
#: Value kinds understood by the parser.
KINDS = ("str", "int", "float", "bool", "list", "dict")

#: Settings is a plain namespace: one attribute per option plus ``sources``, ``origins``, ``files``, ``warnings``.
Settings = types.SimpleNamespace

_RESERVED = frozenset({"sources", "origins", "files", "warnings"})
_NAME_RE = re.compile(r"[a-z][a-z0-9_]*")
_ENV_SUFFIX_RE = re.compile(r"[A-Z][A-Z0-9_]*")
_YAML_PATH_RE = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
_DOTENV_RE = re.compile(r"(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)")
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off"})


class SettingsError(ValueError):
    """A configuration source or value is malformed. The message names the file, variable or option."""


@dataclass(frozen=True)
class Option:
    """Description of one setting.

    :param default: built-in default (``None`` allowed: "unset").
    :param kind: one of :data:`KINDS`; inferred from ``default`` when omitted (``None`` -> ``"str"``).
    :param yaml: dotted key path in the YAML files; defaults to the option name.
    :param env: environment suffix after ``MU2EDAQ_DOTFILES_``; defaults to the upper-cased name.
    :param choices: allowed values (for ``list`` kinds: allowed elements).
    :param help: one-line description, shown by ``--show-config`` tooling.
    """

    default: Any = None
    kind: Optional[str] = None
    yaml: Optional[str] = None
    env: Optional[str] = None
    choices: Optional[Tuple[Any, ...]] = None
    help: str = ""


#: Canonical options of the fleet tools. Keys of ``config/fleet.yaml`` map onto these names; command-line
#: options use the same names as their argparse ``dest`` (``--per-jump`` -> ``per_jump``).
FLEET_DEFAULTS: Dict[str, Option] = {
    "repo_url": Option("https://github.com/Mu2e/mu2edaq-bootstrap.git", help="release repository (git ls-remote)"),
    "probe_accounts": Option(("mu2edaq", "mu2eshift"), kind="list", help="accounts discovery tries first"),
    "access": Option("auto", choices=("auto", "login", "root"), help="access mode (--access)"),
    "access_order": Option({}, kind="dict", help="host class -> ordered access modes, used by --access auto"),
    "jump_user": Option(None, kind="str", help="jump account for every jump host (--jump-user); beats jump_users"),
    "jump_users": Option({}, kind="dict", help="jump host -> account used for the jump hop"),
    "parallel": Option(12, yaml="limits.total", help="maximum concurrent sessions (--parallel)"),
    "per_jump": Option(4, yaml="limits.per_jump", help="maximum concurrent sessions through one jump host (1-8)"),
    "per_host": Option(2, yaml="limits.per_host", help="maximum concurrent sessions to one host"),
    "per_domain": Option(1, yaml="limits.per_domain", help="maximum concurrent sessions per home domain"),
    # Pacing of new ssh connections per target host and throttle retries (contract 1.6; executor.Pacing): a host
    # may rate-limit new connections per source address (mu2e-mgr-01 through the shared gateway, 2026-12-09).
    "connect_rate_per_host": Option(3, yaml="limits.connect_rate_per_host",
                                    help="new ssh connections to one host per connect_rate_window_s (0 = no pacing)"),
    "connect_rate_window_s": Option(60.0, kind="float", yaml="limits.connect_rate_window_s",
                                    help="length of the pacing window in seconds"),
    "throttle_backoff_s": Option(65.0, kind="float", yaml="limits.throttle_backoff_s",
                                 help="seconds before a throttled session is tried again"),
    "throttle_retries": Option(2, yaml="limits.throttle_retries",
                               help="retries of a throttled session before its target is unreachable"),
    # Contract 1.7: the pacing window kept across runs and tools of the operator's account (pacing_state.py).
    "pacing_state": Option("~/.cache/mu2edaq-bootstrap/pacing-state.json", kind="str", yaml="limits.pacing_state",
                           help="file of the new-connection window shared by every run (none = this run only)"),
    # Contract 1.7: the sandbox's smoke-login measurement (deploy sandbox; gate G2).
    "sandbox_samples": Option(5, yaml="sandbox.samples",
                              help="samples per smoke command, with an empty home and installed (1-20)"),
    "sandbox_login_budget_ms": Option(250, yaml="sandbox.login_budget_ms",
                                      help="G2 budget: added p95 of an interactive smoke login, in ms"),
    "connect_timeout": Option(15, yaml="timeouts.connect", help="ssh ConnectTimeout in seconds"),
    "probe_timeout": Option(60, yaml="timeouts.probe", help="seconds allowed for a discovery session"),
    "install_timeout": Option(900, yaml="timeouts.install", help="seconds allowed for an install session"),
    "verify_timeout": Option(180, yaml="timeouts.verify", help="seconds allowed for a verify/status session"),
    "command_timeout": Option(None, kind="float", help="--command-timeout: replaces every per-kind timeout"),
    "min_ticket_minutes": Option(60, help="minimum remaining Kerberos ticket lifetime at preflight"),
    "transport": Option("auto", choices=("auto", "git", "bundle"), help="release transport"),
    "on_drift": Option("abort", choices=("abort", "backup", "keep"), help="install policy for drifted files"),
    "control_dir": Option("~/.cache/mu2edaq-bootstrap/cm", help="ControlPath directory of the jump-host masters"),
    # The report's settings (stream D; INTERFACES 17.1 OD-10). The REPORT_ prefix keeps their environment names
    # clear of the login knobs.
    "report_checks": Option(("all",), kind="list", yaml="report.checks", env="REPORT_CHECKS",
                            help="report checks: all, or a comma list of check groups and opt-ins"),
    "report_fail_on": Option("warn", choices=("never", "warn", "error"), yaml="report.fail_on",
                             env="REPORT_FAIL_ON", help="report exit-code threshold (--fail-on)"),
}

#: Settings only ``mu2edaq-dotfiles-deploy`` reads (stream C; INTERFACES 14.4: meant for the environment, ``.env``
#: or the command line and kept out of the shared ``config/fleet.yaml``, but a YAML file that sets them is not
#: an unknown key for any fleet tool).
DEPLOY_OPTIONS: Dict[str, Option] = {
    "checkout": Option(None, kind="str", help="release source checkout (git archive, tags, release-signers.fpr)"),
    "runs_dir": Option(None, kind="str", help="directory of the run directories (default <repo>/runs)"),
    "lock_retries": Option(3, help="re-checks of a target whose install.lock is held, before it is blocked"),
    "lock_retry_delay": Option(15.0, kind="float", help="seconds between those re-checks (direct mode)"),
}



# --------------------------------------------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------------------------------------------
def load_settings(
    ns: Any,
    defaults: Mapping[str, Any],
    env: Mapping[str, str] = os.environ,
    dotenv_paths: Sequence[Path] = (),
    yaml_paths: Sequence[Path] = (),
) -> Settings:
    """Resolve every option in ``defaults`` through the five layers and record where each value came from.

    :param ns: parsed command line (``argparse.Namespace``) or ``None``; attributes that are ``None`` or
        absent count as "not given".
    :param defaults: option name -> default value or :class:`Option`.
    :param env: the environment to read ``MU2EDAQ_DOTFILES_*`` from.
    :param dotenv_paths: dotenv files, highest precedence first; missing files are skipped.
    :param yaml_paths: YAML files, highest precedence first; missing files are skipped.
    :raises SettingsError: on an unreadable or malformed file, or a value that does not parse.
    """
    specs = _compile_specs(defaults)
    files: List[Tuple[str, Path]] = []
    warnings: List[str] = []

    dotenv_layers: List[Tuple[Path, Dict[str, Tuple[str, int]]]] = []
    for path in dotenv_paths:
        path = Path(path)
        if not path.is_file():
            continue
        dotenv_layers.append((path, _parse_dotenv(path, warnings)))
        files.append(("dotenv", path))

    yaml_layers: List[Tuple[Path, Dict[str, Any]]] = []
    for path in yaml_paths:
        path = Path(path)
        if not path.is_file():
            continue
        doc = _read_yaml_mapping(path)
        yaml_layers.append((path, doc))
        files.append(("yaml", path))
        warnings.extend(_unknown_yaml_keys(path, doc, specs))

    values: Dict[str, Any] = {}
    sources: Dict[str, str] = {}
    origins: Dict[str, str] = {}
    for name, (spec, kind, envname, ypath) in specs.items():
        value, source, origin = _resolve(name, spec, kind, envname, ypath, ns, env, dotenv_layers, yaml_layers)
        values[name] = value
        sources[name] = source
        origins[name] = origin

    return Settings(**values, sources=sources, origins=origins, files=files, warnings=warnings)


def describe(settings: Settings, names: Optional[Iterable[str]] = None) -> str:
    """Render settings for ``--show-config``: ``name = value  [source: origin]``, one per line, sorted by name.

    The files that were read and any warnings follow as ``#`` comment lines.
    """
    chosen = sorted(names) if names is not None else sorted(settings.sources)
    width = max((len(n) for n in chosen), default=0)
    lines = []
    for name in chosen:
        rendered = json.dumps(_jsonable(getattr(settings, name)), sort_keys=True)
        lines.append(
            "%-*s = %s  [%s: %s]" % (width, name, rendered, settings.sources[name], settings.origins[name])
        )
    for kind, path in getattr(settings, "files", ()):
        lines.append("# %s file read: %s" % (kind, path))
    for warning in getattr(settings, "warnings", ()):
        lines.append("# warning: %s" % warning)
    return "\n".join(lines) + "\n"


def standard_paths(
    repo_root: Path,
    home: Path,
    config: Optional[Path] = None,
    env_file: Optional[Path] = None,
) -> Tuple[List[Path], List[Path]]:
    """Return ``(yaml_paths, dotenv_paths)`` in the precedence order of DESIGN C.1.

    - YAML: ``--config`` (if given), ``~/.config/mu2edaq/bootstrap/fleet.yaml``, ``<repo>/config/fleet.yaml``.
    - dotenv: ``--env-file`` (if given), ``<repo>/.env``, ``~/.config/mu2edaq/bootstrap/.env``.

    :raises SettingsError: when an explicitly named ``config`` or ``env_file`` does not exist.
    """
    for label, explicit in (("--config", config), ("--env-file", env_file)):
        if explicit is not None and not Path(explicit).is_file():
            raise SettingsError("%s: no such file: %s" % (label, explicit))
    user_dir = Path(home) / ".config" / "mu2edaq" / "bootstrap"
    yaml_paths = [Path(config)] if config is not None else []
    yaml_paths += [user_dir / "fleet.yaml", Path(repo_root) / "config" / "fleet.yaml"]
    dotenv_paths = [Path(env_file)] if env_file is not None else []
    dotenv_paths += [Path(repo_root) / ".env", user_dir / ".env"]
    return yaml_paths, dotenv_paths


def read_dotenv(path: Path) -> Dict[str, str]:
    """Return every ``KEY=VALUE`` of a dotenv file (all keys, not only ``MU2EDAQ_DOTFILES_*``).

    Format: ``[export ]KEY=VALUE``; ``#`` starts a comment line; a value wrapped in matching single or double
    quotes is unwrapped; there is no expansion and no escape processing. Later duplicates win.
    """
    return {key: value for key, (value, _line) in _parse_dotenv(Path(path), []).items()}


# --------------------------------------------------------------------------------------------------------------
# internals
# --------------------------------------------------------------------------------------------------------------
def _compile_specs(defaults: Mapping[str, Any]) -> Dict[str, Tuple[Option, str, str, str]]:
    specs: Dict[str, Tuple[Option, str, str, str]] = {}
    for name, raw in defaults.items():
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name) or name in _RESERVED:
            raise SettingsError("invalid option name %r" % (name,))
        spec = raw if isinstance(raw, Option) else Option(default=raw)
        kind = spec.kind or _infer_kind(spec.default)
        if kind not in KINDS:
            raise SettingsError("option %s: unknown kind %r" % (name, kind))
        suffix = spec.env or name.upper()
        if not _ENV_SUFFIX_RE.fullmatch(suffix):
            raise SettingsError("option %s: invalid environment suffix %r" % (name, suffix))
        ypath = spec.yaml or name
        if not _YAML_PATH_RE.fullmatch(ypath):
            raise SettingsError("option %s: invalid YAML path %r" % (name, ypath))
        specs[name] = (spec, kind, ENV_PREFIX + suffix, ypath)
    return specs


def _infer_kind(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, (list, tuple)):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return "str"


def _resolve(name, spec, kind, envname, ypath, ns, env, dotenv_layers, yaml_layers):
    # 1. command line
    if ns is not None:
        value = getattr(ns, name, None)
        if value is not None:
            where = "command line (%s)" % name
            return _coerce(value, kind, spec, where), "cli", "command line"
    # 2. environment
    raw = env.get(envname)
    if raw is not None and raw != "":
        return _coerce(raw, kind, spec, envname), "env", envname
    # 3. dotenv files, first file wins
    for path, entries in dotenv_layers:
        hit = entries.get(envname)
        if hit is not None and hit[0] != "":
            where = "%s:%d (%s)" % (path, hit[1], envname)
            return _coerce(hit[0], kind, spec, where), "dotenv", where
    # 4. YAML files, first file wins; mappings merge per key
    found = []
    for path, doc in yaml_layers:
        present, value = _lookup(doc, ypath)
        if present and value is not None:
            found.append((path, value))
    if found:
        if kind == "dict":
            merged: Dict[str, Any] = {}
            for path, value in reversed(found):  # lowest precedence first; higher files overwrite keys
                merged.update(_coerce(value, kind, spec, "%s:%s" % (path, ypath)))
            where = " + ".join("%s:%s" % (path, ypath) for path, _value in found)
            return merged, "yaml", where
        path, value = found[0]
        where = "%s:%s" % (path, ypath)
        return _coerce(value, kind, spec, where), "yaml", where
    # 5. built-in default
    return _coerce(spec.default, kind, spec, "built-in default of %s" % name), "default", "built-in default"


def _coerce(value: Any, kind: str, spec: Option, where: str) -> Any:
    if value is None:
        return None
    try:
        out = _PARSERS[kind](value)
    except (TypeError, ValueError, yaml.YAMLError) as exc:
        raise SettingsError("%s: invalid %s value %r (%s)" % (where, kind, value, exc)) from None
    if spec.choices is not None:
        items = out if kind == "list" else (out,)
        for item in items:
            if item not in spec.choices:
                raise SettingsError(
                    "%s: %r is not one of %s" % (where, item, ", ".join(str(c) for c in spec.choices))
                )
    return out


def _to_str(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise TypeError("expected a string (quote YAML words such as yes/no/on/off)")
    return value if isinstance(value, str) else str(value)


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
    raise ValueError("expected one of 1/0, true/false, yes/no, on/off")


def _to_int(value: Any) -> int:
    if isinstance(value, bool):
        raise TypeError("expected an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        return int(value.strip(), 10)
    raise TypeError("expected an integer")


def _to_float(value: Any) -> float:
    if isinstance(value, bool):
        raise TypeError("expected a number")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return float(value.strip())
    raise TypeError("expected a number")


def _to_list(value: Any) -> Tuple[str, ...]:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            value = yaml.safe_load(text)
            if not isinstance(value, list):
                raise ValueError("expected a YAML sequence")
        else:
            return tuple(part.strip() for part in text.split(",") if part.strip())
    if isinstance(value, (list, tuple)):
        return tuple(_to_str(item) for item in value)
    raise TypeError("expected a list")


def _to_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{"):
            value = yaml.safe_load(text)
            if not isinstance(value, dict):
                raise ValueError("expected a YAML mapping")
        else:
            out: Dict[str, Any] = {}
            for part in text.split(","):
                if not part.strip():
                    continue
                key, sep, val = part.partition("=")
                if not sep or not key.strip():
                    raise ValueError("expected key=value pairs separated by commas")
                out[key.strip()] = val.strip()
            return out
    if isinstance(value, dict):
        out = {}
        for key, val in value.items():
            if not isinstance(key, str):
                raise TypeError("mapping keys must be strings")
            out[key] = tuple(val) if isinstance(val, list) else val
        return out
    raise TypeError("expected a mapping")


_PARSERS = {
    "str": _to_str,
    "bool": _to_bool,
    "int": _to_int,
    "float": _to_float,
    "list": _to_list,
    "dict": _to_dict,
}


def _parse_dotenv(path: Path, warnings: List[str]) -> Dict[str, Tuple[str, int]]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SettingsError("%s: cannot read dotenv file: %s" % (path, exc)) from None
    entries: Dict[str, Tuple[str, int]] = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _DOTENV_RE.fullmatch(stripped)
        if not match:
            warnings.append("%s:%d: ignored malformed dotenv line" % (path, lineno))
            continue
        key, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        entries[key] = (value, lineno)
    return entries


def _read_yaml_mapping(path: Path) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            doc = yaml.safe_load(handle)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise SettingsError("%s: cannot read YAML: %s" % (path, exc)) from None
    if doc is None:
        return {}
    if not isinstance(doc, dict):
        raise SettingsError("%s: the top level must be a mapping" % (path,))
    return doc


def _lookup(doc: Mapping[str, Any], dotted: str) -> Tuple[bool, Any]:
    node: Any = doc
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return False, None
        node = node[key]
    return True, node


def _shared_specs() -> Dict[str, Tuple[Option, str, str, str]]:
    """The compiled specs of every option a fleet tool reads (FLEET_DEFAULTS and DEPLOY_OPTIONS)."""
    return _compile_specs(dict(FLEET_DEFAULTS, **DEPLOY_OPTIONS))


def _unknown_yaml_keys(path: Path, doc: Mapping[str, Any], specs) -> List[str]:
    """Leaf key paths of ``doc`` that no option consumes (typos such as ``limts:``).

    The fleet YAML files are shared by the tools: a key read by :data:`FLEET_DEFAULTS` or
    :data:`DEPLOY_OPTIONS` is known to every caller, so the report never warns about ``runs_dir`` (C-6/D-5)."""
    every = dict(_shared_specs())
    every.update(specs)
    exact = {ypath for (_spec, _kind, _env, ypath) in every.values()}
    subtrees = {ypath for (_spec, kind, _env, ypath) in every.values() if kind == "dict"}
    prefixes = set()
    for ypath in exact:
        parts = ypath.split(".")
        prefixes.update(".".join(parts[:i]) for i in range(1, len(parts)))
    unknown: List[str] = []

    def walk(node: Any, prefix: str) -> None:
        for key, value in node.items():
            dotted = "%s.%s" % (prefix, key) if prefix else str(key)
            if dotted in exact or dotted in subtrees:
                continue
            if dotted in prefixes and isinstance(value, dict):
                walk(value, dotted)
                continue
            unknown.append("%s: unknown key %r (ignored)" % (path, dotted))

    walk(doc, "")
    return unknown


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, Path):
        return str(value)
    return value
