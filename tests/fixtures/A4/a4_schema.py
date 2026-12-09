"""A draft-07 JSON Schema subset validator for the stream A4 tests (standard library only,
Python 3.9), and the location of stream D's schemas.

D owns share/schema/{status-v1,installed-v1}.json. Before the Phase-2 merge they exist only in
D's worktree; afterwards in this repository. ``schema_path(name)`` returns the first that
exists of $MU2EDAQ_TEST_SCHEMA_DIR/<name> (a directory mounted into a test container), this
repository's share/schema/<name>, and D's worktree's; None means the test skips.

Keywords: $ref (local "#/..." only), type, enum, const, properties, required,
additionalProperties, patternProperties, items (one schema), minItems, maxItems, uniqueItems,
pattern, minLength, maxLength, minimum, maximum, allOf, anyOf, oneOf, not, if/then/else.
Annotations ($schema, $id, title, description, definitions, default, examples, $comment) are
ignored. Any other keyword raises SchemaError, so a schema can never rely on a keyword that is
silently skipped. JSON semantics: booleans are not numbers; 1.0 is an integer.

    errors = validate(instance, load(path))   # [] when valid, else ["/pointer: message", ...]
"""

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
#: Stream D's worktree (Phase 2); read only.
D_WORKTREE = Path("/Users/anorman/Git-Repositories/Mu2e/mu2edaq-main/wt/bootstrap-report")

KEYWORDS = {"$ref", "type", "enum", "const", "properties", "required", "additionalProperties",
            "patternProperties", "items", "minItems", "maxItems", "uniqueItems", "pattern", "minLength",
            "maxLength", "minimum", "maximum", "allOf", "anyOf", "oneOf", "not", "if", "then", "else"}
ANNOTATIONS = {"$schema", "$id", "title", "description", "definitions", "default", "examples", "$comment"}


class SchemaError(ValueError):
    """The schema uses something this validator does not implement."""


def schema_path(name):
    # type: (str) -> Optional[Path]
    dirs = []  # type: List[Path]
    if os.environ.get("MU2EDAQ_TEST_SCHEMA_DIR"):
        dirs.append(Path(os.environ["MU2EDAQ_TEST_SCHEMA_DIR"]))
    dirs += [REPO_ROOT / "share" / "schema", D_WORKTREE / "share" / "schema"]
    for directory in dirs:
        if (directory / name).is_file():
            return directory / name
    return None


def load(path):
    # type: (Path) -> Dict[str, Any]
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _is_type(value, name):
    # type: (Any, str) -> bool
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        if isinstance(value, bool):
            return False
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise SchemaError("unknown type %r" % name)


def _same(a, b):
    # type: (Any, Any) -> bool
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return a == b


class _Validator(object):
    def __init__(self, root):
        # type: (Dict[str, Any]) -> None
        self.root = root

    def resolve(self, ref):
        # type: (str) -> Any
        if not ref.startswith("#"):
            raise SchemaError("only local $ref is supported: %r" % ref)
        node = self.root  # type: Any
        for part in [p for p in ref[1:].split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            node = node[int(part)] if isinstance(node, list) else node[part]
        return node

    def errors(self, value, schema, ptr):
        # type: (Any, Any, str) -> List[str]
        out = []  # type: List[str]
        self.check(value, schema, ptr, out)
        return out

    def check(self, value, schema, ptr, out):
        # type: (Any, Any, str, List[str]) -> None
        if schema is True:
            return
        if schema is False:
            out.append("%s: no value allowed" % (ptr or "/"))
            return
        unknown = set(schema) - KEYWORDS - ANNOTATIONS
        if unknown:
            raise SchemaError("unsupported keyword(s) %s at %s" % (sorted(unknown), ptr or "/"))
        where = ptr or "/"
        if "$ref" in schema:  # draft-07: siblings of $ref are ignored
            self.check(value, self.resolve(schema["$ref"]), ptr, out)
            return
        if "type" in schema:
            names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            if not any(_is_type(value, n) for n in names):
                out.append("%s: %r is not of type %s" % (where, value, "/".join(names)))
                return
        if "enum" in schema and not any(_same(value, e) for e in schema["enum"]):
            out.append("%s: %r not in %r" % (where, value, schema["enum"]))
        if "const" in schema and not _same(value, schema["const"]):
            out.append("%s: %r is not %r" % (where, value, schema["const"]))
        if isinstance(value, str):
            if "pattern" in schema and not re.search(schema["pattern"], value):
                out.append("%s: %r does not match %r" % (where, value, schema["pattern"]))
            if len(value) < schema.get("minLength", 0):
                out.append("%s: shorter than %d" % (where, schema["minLength"]))
            if "maxLength" in schema and len(value) > schema["maxLength"]:
                out.append("%s: longer than %d" % (where, schema["maxLength"]))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                out.append("%s: %r below %r" % (where, value, schema["minimum"]))
            if "maximum" in schema and value > schema["maximum"]:
                out.append("%s: %r above %r" % (where, value, schema["maximum"]))
        if isinstance(value, list):
            if len(value) < schema.get("minItems", 0):
                out.append("%s: fewer than %d items" % (where, schema["minItems"]))
            if "maxItems" in schema and len(value) > schema["maxItems"]:
                out.append("%s: more than %d items" % (where, schema["maxItems"]))
            if schema.get("uniqueItems"):
                for i, item in enumerate(value):
                    if any(_same(item, other) for other in value[:i]):
                        out.append("%s: duplicate item %r" % (where, item))
                        break
            if "items" in schema:
                if isinstance(schema["items"], list):
                    raise SchemaError("tuple items are not supported")
                for i, item in enumerate(value):
                    self.check(item, schema["items"], "%s/%d" % (ptr, i), out)
        if isinstance(value, dict):
            for key in schema.get("required", ()):
                if key not in value:
                    out.append("%s: missing required key %r" % (where, key))
            props = schema.get("properties", {})
            pprops = schema.get("patternProperties", {})
            for key, item in value.items():
                hit = False
                if key in props:
                    hit = True
                    self.check(item, props[key], "%s/%s" % (ptr, key), out)
                for pat, sub in pprops.items():
                    if re.search(pat, key):
                        hit = True
                        self.check(item, sub, "%s/%s" % (ptr, key), out)
                if not hit and "additionalProperties" in schema:
                    extra = schema["additionalProperties"]
                    if extra is False:
                        out.append("%s: unexpected key %r" % (where, key))
                    elif extra is not True:
                        self.check(item, extra, "%s/%s" % (ptr, key), out)
        for sub in schema.get("allOf", ()):
            self.check(value, sub, ptr, out)
        if "anyOf" in schema and all(self.errors(value, s, ptr) for s in schema["anyOf"]):
            out.append("%s: matches none of anyOf" % where)
        if "oneOf" in schema:
            hits = sum(1 for s in schema["oneOf"] if not self.errors(value, s, ptr))
            if hits != 1:
                out.append("%s: matches %d of oneOf" % (where, hits))
        if "not" in schema and not self.errors(value, schema["not"], ptr):
            out.append("%s: matches a 'not' schema" % where)
        if "if" in schema:
            if not self.errors(value, schema["if"], ptr):
                if "then" in schema:
                    self.check(value, schema["then"], ptr, out)
            elif "else" in schema:
                self.check(value, schema["else"], ptr, out)


def validate(instance, schema):
    # type: (Any, Dict[str, Any]) -> List[str]
    """The validation errors of ``instance`` (``[]`` when it is valid)."""
    return _Validator(schema).errors(instance, schema, "")
