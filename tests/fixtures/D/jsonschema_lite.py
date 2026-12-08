"""A small JSON Schema draft-07 validator for the stream D tests (standard library only).

Supported keywords: ``$ref`` (local ``#/...`` pointers only), ``type`` (string or list), ``enum``, ``const``,
``properties``, ``required``, ``additionalProperties`` (bool or schema), ``patternProperties``, ``items`` (a single
schema), ``minItems``, ``maxItems``, ``uniqueItems``, ``pattern``, ``minLength``, ``maxLength``, ``minimum``,
``maximum``, ``allOf``, ``anyOf``, ``oneOf``, ``not``, ``if``/``then``/``else``. Annotation keywords (``title``,
``description``, ``$id``, ``$schema``, ``definitions``) are ignored. Any other keyword raises ``SchemaError`` so a
schema can never rely on a keyword this validator silently skips.

JSON semantics: ``true``/``false`` are never integers or numbers (Python's bool is an int subclass); ``1.0`` is
an integer (draft-07 counts a number with a zero fractional part as an integer).

``validate(instance, schema) -> list of "pointer: message"`` (empty when valid).
"""

import json
import re
from pathlib import Path

SUPPORTED = {
    "$ref", "type", "enum", "const", "properties", "required", "additionalProperties", "patternProperties",
    "items", "minItems", "maxItems", "uniqueItems", "pattern", "minLength", "maxLength", "minimum", "maximum",
    "allOf", "anyOf", "oneOf", "not", "if", "then", "else",
}
ANNOTATIONS = {"$schema", "$id", "title", "description", "definitions", "default", "examples", "$comment"}


class SchemaError(ValueError):
    """The schema itself uses something this validator does not implement."""


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _type_ok(value, name):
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


def _equal(a, b):
    # JSON equality: booleans never equal numbers
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    return a == b


def _resolve(root, ref):
    if not ref.startswith("#"):
        raise SchemaError("only local $ref is supported: %r" % ref)
    node = root
    for part in [p for p in ref[1:].split("/") if p]:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, list):
            node = node[int(part)]
        else:
            if part not in node:
                raise SchemaError("unresolvable $ref %r" % ref)
            node = node[part]
    return node


class Validator(object):
    def __init__(self, schema):
        self.root = schema
        self._patterns = {}

    def _re(self, pattern):
        compiled = self._patterns.get(pattern)
        if compiled is None:
            compiled = self._patterns[pattern] = re.compile(pattern)
        return compiled

    def errors(self, instance):
        out = []
        self._check(instance, self.root, "", out)
        return out

    def _check(self, value, schema, ptr, out):
        if schema is True or schema == {}:
            return
        if schema is False:
            out.append("%s: no value allowed here" % (ptr or "/"))
            return
        if not isinstance(schema, dict):
            raise SchemaError("schema at %s is not an object" % ptr)
        unknown = set(schema) - SUPPORTED - ANNOTATIONS
        if unknown:
            raise SchemaError("unsupported keyword(s) %s" % ", ".join(sorted(unknown)))
        where = ptr or "/"
        if "$ref" in schema:
            # draft-07: $ref siblings are ignored
            self._check(value, _resolve(self.root, schema["$ref"]), ptr, out)
            return
        if "type" in schema:
            names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            if not any(_type_ok(value, n) for n in names):
                out.append("%s: expected type %s, got %s" % (where, "/".join(names), _json_type(value)))
                return
        if "enum" in schema and not any(_equal(value, e) for e in schema["enum"]):
            out.append("%s: %r is not one of %r" % (where, value, schema["enum"]))
        if "const" in schema and not _equal(value, schema["const"]):
            out.append("%s: %r is not %r" % (where, value, schema["const"]))
        if isinstance(value, str):
            if "pattern" in schema and not self._re(schema["pattern"]).search(value):
                out.append("%s: %r does not match %r" % (where, value, schema["pattern"]))
            if "minLength" in schema and len(value) < schema["minLength"]:
                out.append("%s: shorter than %d" % (where, schema["minLength"]))
            if "maxLength" in schema and len(value) > schema["maxLength"]:
                out.append("%s: longer than %d" % (where, schema["maxLength"]))
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                out.append("%s: %r < minimum %r" % (where, value, schema["minimum"]))
            if "maximum" in schema and value > schema["maximum"]:
                out.append("%s: %r > maximum %r" % (where, value, schema["maximum"]))
        if isinstance(value, list):
            if "minItems" in schema and len(value) < schema["minItems"]:
                out.append("%s: fewer than %d items" % (where, schema["minItems"]))
            if "maxItems" in schema and len(value) > schema["maxItems"]:
                out.append("%s: more than %d items" % (where, schema["maxItems"]))
            if schema.get("uniqueItems"):
                seen = []
                for item in value:
                    if any(_equal(item, s) for s in seen):
                        out.append("%s: duplicate item %r" % (where, item))
                        break
                    seen.append(item)
            if "items" in schema:
                if isinstance(schema["items"], list):
                    raise SchemaError("tuple 'items' is not supported")
                for index, item in enumerate(value):
                    self._check(item, schema["items"], "%s/%d" % (ptr, index), out)
        if isinstance(value, dict):
            for name in schema.get("required", ()):
                if name not in value:
                    out.append("%s: missing required key %r" % (where, name))
            props = schema.get("properties", {})
            pattern_props = schema.get("patternProperties", {})
            for key, item in value.items():
                matched = False
                if key in props:
                    matched = True
                    self._check(item, props[key], "%s/%s" % (ptr, key), out)
                for pattern, sub in pattern_props.items():
                    if self._re(pattern).search(key):
                        matched = True
                        self._check(item, sub, "%s/%s" % (ptr, key), out)
                if not matched and "additionalProperties" in schema:
                    extra = schema["additionalProperties"]
                    if extra is False:
                        out.append("%s: unexpected key %r" % (where, key))
                    elif extra is not True:
                        self._check(item, extra, "%s/%s" % (ptr, key), out)
        for sub in schema.get("allOf", ()):
            self._check(value, sub, ptr, out)
        if "anyOf" in schema:
            if not any(not self._sub(value, sub, ptr) for sub in schema["anyOf"]):
                out.append("%s: matches none of anyOf" % where)
        if "oneOf" in schema:
            hits = sum(1 for sub in schema["oneOf"] if not self._sub(value, sub, ptr))
            if hits != 1:
                out.append("%s: matches %d of oneOf (exactly 1 required)" % (where, hits))
        if "not" in schema and not self._sub(value, schema["not"], ptr):
            out.append("%s: matches a 'not' schema" % where)
        if "if" in schema:
            if not self._sub(value, schema["if"], ptr):
                if "then" in schema:
                    self._check(value, schema["then"], ptr, out)
            elif "else" in schema:
                self._check(value, schema["else"], ptr, out)

    def _sub(self, value, schema, ptr):
        errs = []
        self._check(value, schema, ptr, errs)
        return errs


def _json_type(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def validate(instance, schema):
    """Return the validation errors of ``instance`` against ``schema`` (``[]`` when valid)."""
    return Validator(schema).errors(instance)


def check_schema(schema):
    """Walk every subschema once (with a dummy instance of each type) so unsupported keywords and broken
    ``$ref`` pointers raise ``SchemaError`` even where no test instance reaches them."""
    seen = set()

    def walk(node):
        if isinstance(node, dict):
            if id(node) in seen:
                return
            seen.add(id(node))
            unknown = set(node) - SUPPORTED - ANNOTATIONS
            # keys inside "properties"/"definitions"/"patternProperties" are names, not keywords
            if unknown and not node.get("__container__"):
                raise SchemaError("unsupported keyword(s) %s" % ", ".join(sorted(unknown)))
            if "$ref" in node:
                _resolve(schema, node["$ref"])
            for key, sub in node.items():
                if key in ("properties", "definitions", "patternProperties"):
                    for inner in sub.values():
                        walk(inner)
                elif key in ("items", "additionalProperties", "not", "if", "then", "else"):
                    walk(sub)
                elif key in ("allOf", "anyOf", "oneOf"):
                    for inner in sub:
                        walk(inner)
                if key == "pattern":
                    re.compile(sub)
        elif isinstance(node, list):
            for inner in node:
                walk(inner)

    walk(schema)
