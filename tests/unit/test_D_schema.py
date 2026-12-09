"""H-15 (schema part): share/schema/{status,fleet-report,installed}-v1.json against the contract, and the
draft-07 subset validator the D tests use (tests/fixtures/D/jsonschema_lite.py)."""

import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "fixtures" / "D"))
import d_helpers as d  # noqa: E402
import jsonschema_lite as js  # noqa: E402

from mu2edaq_bootstrap.report import rules  # noqa: E402
from helpers.layout import make_installed_home  # noqa: E402

INTERFACES = (REPO / "docs" / "INTERFACES.md").read_text(encoding="utf-8")
DESIGN = (REPO / "docs" / "DESIGN.md").read_text(encoding="utf-8")


def contract_status_keys():
    """The top-level keys listed in INTERFACES 9.4."""
    section = INTERFACES[INTERFACES.index("### 9.4"):INTERFACES.index("### 9.5")]
    match = re.search(r"Top-level keys:\s*`([^`]+)`", section)
    assert match, "INTERFACES 9.4 lost its key list"
    return match.group(1).split()


def contract_k5login_keys():
    """The keys of the INTERFACES 9.4 bullet "kerberos.k5login holds ..." (with its continuation lines)."""
    section = INTERFACES[INTERFACES.index("### 9.4"):INTERFACES.index("### 9.5")]
    lines = section.splitlines()
    start = [i for i, l in enumerate(lines) if "`kerberos.k5login` holds" in l][0]
    bullet = [lines[start]]
    for line in lines[start + 1:]:
        if not line.startswith("  ") or line.lstrip().startswith("- "):
            break
        bullet.append(line)
    text = " ".join(bullet).split("holds", 1)[1]
    return [w for w in re.findall(r"`([a-z_-]+)`", text) if not w.startswith("-")]


def design_codes():
    """{code: severity} from the DESIGN C.2 issue table."""
    section = DESIGN[DESIGN.index("### C.2"):DESIGN.index("### C.3")]
    out = {}
    for severity in ("error", "warn", "info"):
        row = re.search(r"^\s*\|\s*%s\s*\|\s*`([^`]+)`\s*\|" % severity, section, re.M)
        assert row, severity
        for code in row.group(1).split():
            out[code] = severity
    return out


@pytest.fixture(scope="module")
def status_schema():
    return d.schema("status-v1")


@pytest.mark.parametrize("name", ["status-v1", "fleet-report-v1", "installed-v1"])
def test_schemas_are_draft07_within_the_supported_subset(name):
    schema = d.schema(name)
    assert schema["$schema"] == "http://json-schema.org/draft-07/schema#"
    js.check_schema(schema)  # unsupported keywords and broken $ref raise


def test_status_top_level_is_exactly_the_contract_list(status_schema):
    keys = contract_status_keys()
    assert len(keys) == 34
    assert status_schema["required"] == keys
    assert sorted(status_schema["properties"]) == sorted(keys)
    assert status_schema["additionalProperties"] is False
    assert status_schema["properties"]["schema"] == {"const": "mu2edaq-dotfiles/status/1"}


def test_every_top_level_key_is_required(status_schema):
    doc = d.clean_status()
    assert js.validate(doc, status_schema) == []
    for key in contract_status_keys():
        broken = copy.deepcopy(doc)
        del broken[key]
        errors = js.validate(broken, status_schema)
        assert any("missing required key %r" % key in e for e in errors), key


def test_no_extra_top_level_key(status_schema):
    doc = d.clean_status()
    doc["k5login_principals"] = ["someone@EXAMPLE.ORG"]
    assert any("unexpected key 'k5login_principals'" in e for e in js.validate(doc, status_schema))


def test_k5login_counts_and_flags_only(status_schema):
    k5 = status_schema["properties"]["kerberos"]["properties"]["k5login"]
    assert k5["additionalProperties"] is False
    assert sorted(k5["properties"]) == sorted(contract_k5login_keys())
    assert "operator_listed" not in k5["required"]  # only when --operator-principal is given
    doc = d.clean_status()
    doc["kerberos"]["k5login"]["operator_listed"] = False
    assert js.validate(doc, status_schema) == []
    for leak in ("principals", "lines", "entries"):
        bad = copy.deepcopy(doc)
        bad["kerberos"]["k5login"][leak] = ["a@EXAMPLE.ORG"]
        assert js.validate(bad, status_schema), leak


def test_sensitive_sections_are_closed(status_schema):
    props = status_schema["properties"]
    for name in ("kerberos", "git", "vault", "secrets_scan"):
        assert props[name]["additionalProperties"] is False, name
    keytab = props["kerberos"]["properties"]["keytab"]
    assert keytab["additionalProperties"] is False
    assert keytab["properties"]["files"]["items"]["additionalProperties"] is False


def test_keytab_lists_group_service_principals_only(status_schema):
    doc = d.clean_status()
    files = doc["kerberos"]["keytab"]["files"]
    files[0]["principals"] = ["mu2eshift/mu2edaq/mu2e.fnal.gov@FNAL.GOV"]
    assert js.validate(doc, status_schema) == []
    for person in ("someone@FNAL.GOV", "mu2eshift@FNAL.GOV", "a/b@lower.realm"):
        files[0]["principals"] = [person]
        assert js.validate(doc, status_schema), person


def test_issue_codes_are_the_design_c2_list_with_matching_severities(status_schema):
    codes = design_codes()
    assert len(codes) == 50  # 1.6 (report): W_DOMAIN_MIXED_SSH_CLASS
    enum = status_schema["definitions"]["issue_code"]["enum"]
    assert sorted(enum) == sorted(codes)
    fleet = d.schema("fleet-report-v1")
    assert sorted(fleet["definitions"]["issue_code"]["enum"]) == sorted(codes)
    assert list(rules.RULES) == list(codes)  # the rules table holds every code, in C.2 order
    for code, severity in codes.items():
        assert rules.RULES[code].severity == severity, code


def test_issue_form(status_schema):
    doc = d.clean_status()
    good = {"code": "W_DRIFT", "severity": "warn", "detail": ".bashrc modified", "hint": "run repair"}
    doc["issues"] = [good]
    assert js.validate(doc, status_schema) == []
    for bad in (dict(good, severity="error"),                  # severity must match the code
                dict(good, code="W_NOT_A_CODE"),               # code from the list
                {k: v for k, v in good.items() if k != "hint"},  # all four keys
                dict(good, principal="x@EXAMPLE.ORG"),         # nothing else
                dict(good, severity="warning")):
        doc["issues"] = [bad]
        assert js.validate(doc, status_schema), bad


def test_status_field_types(status_schema):
    doc = d.clean_status()
    cases = [
        (("uid",), True), (("uid",), "55438"), (("installed",), "yes"), (("version",), "0.9.1"),
        (("version",), "v0.9"), (("commit",), "abc"), (("collected_at",), "2026-12-08 15:04:05"),
        (("home_stat", "mode"), "rwx"), (("safe_mode", "reason"), "maybe"), (("integrity", "status"), "dirty"),
        (("legacy", "files"), [{"path": ".profile", "class": "edited", "sha256": None}]),
        (("host_class",), "laptop"), (("exit_code",), 9), (("kerberos", "k5login", "principals_count"), -1),
        (("secrets_scan", "files"), [{"path": ".profile", "count": 1, "names": ["X_KEY"]}]),
    ]
    for path, value in cases:
        bad = copy.deepcopy(doc)
        node = bad
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
        assert js.validate(bad, status_schema), (path, value)
    for version in ("v0.9.0", "v10.20.30", "dev-0123abc"):
        doc["version"] = version
        assert js.validate(doc, status_schema) == [], version


def test_not_installed_document_validates(status_schema):
    doc = d.clean_status(installed=False)
    doc["home_id"] = {"present": False, "valid": None, "uuid": None, "host": None, "path": None, "inode": None,
                      "created": None}
    assert js.validate(doc, status_schema) == []


@pytest.mark.shell
def test_stub_status_output_validates(tmp_path, repo_root):
    """The stub status (tests/fixtures/D/stub-tree) is schema-valid on a harness-installed home and a bare one."""
    homes = [make_installed_home(tmp_path / "inst", repo_root, account="mu2eshift")]
    bare = tmp_path / "bare" / "mu2etrk"
    (bare / ".ssh").mkdir(parents=True)
    (bare / ".profile").write_text("# legacy\n# >>> mu2edaq-controlroom >>>\n")
    homes.append(bare)
    schema = d.schema("status-v1")
    for home in homes:
        env = {"HOME": str(home), "USER": home.name, "PATH": "/usr/bin:/bin", "SHELL": "/bin/bash", "LC_ALL": "C"}
        proc = subprocess.run(["/bin/sh", str(d.STUB_TREE / "runtime" / "bin" / "mu2edaq-dotfiles"), "status",
                               "--json", "--source", str(d.STUB_TREE), "--no-network"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        assert proc.returncode == 0, proc.stderr
        doc = json.loads(proc.stdout.decode())
        assert js.validate(doc, schema) == [], home
    assert doc["legacy"]["controlroom_block"] == [".profile"]


def installed_doc():
    return {"schema": "mu2edaq-dotfiles/installed/1", "version": "v0.9.0", "commit": "1" * 40,
            "release_id": "v0.9.0-20261208T150405Z", "installed_at": "2026-12-08T15:04:05Z",
            "installed_by": "unknown@mu2e-mgr-01", "account": "mu2eshift", "host_class": "mgr", "stub_api": "1",
            "signer_fpr": "B94450DBD9531A10F22952440C158B13A02A4BF4", "deploy_run": None,
            "manifest_sha256": "f" * 64}


def test_installed_schema():
    schema = d.schema("installed-v1")
    doc = installed_doc()
    assert js.validate(doc, schema) == []
    assert sorted(schema["required"]) == sorted(
        ["schema", "manifest_sha256"] + [k.lower() for k in ("VERSION COMMIT RELEASE_ID INSTALLED_AT INSTALLED_BY "
                                                             "ACCOUNT HOST_CLASS STUB_API SIGNER_FPR DEPLOY_RUN").split()])
    for key, value in (("signer_fpr", ""), ("deploy_run", ""), ("manifest_sha256", None), ("version", "0.9.0"),
                       ("installed_at", "20261208T150405Z"), ("extra", 1)):
        bad = dict(doc)
        bad[key] = value
        assert js.validate(bad, schema), key
    dev = dict(doc, version="dev-0123abc", signer_fpr=None, deploy_run="20261208T150405Z-r1")
    assert js.validate(dev, schema) == []
    # A dev install from a plain tree (no git) has no commit (A4 hand-off 3.11, R11): null, never "".
    assert js.validate(dict(dev, commit=None), schema) == []
    assert js.validate(dict(dev, commit=""), schema)
    # ... and only there: a vX.Y.Z release always names its commit (INTERFACES 17.1 OD-7).
    assert js.validate(dict(doc, commit=None), schema)


def test_harness_installed_json_matches_but_for_empty_strings(tmp_path, repo_root):
    """helpers/layout.py writes '' where INTERFACES 9.2 asks for null (hand-off D.md, request to E)."""
    home = make_installed_home(tmp_path, repo_root)
    doc = json.loads((home / ".mu2edaq" / "current" / "INSTALLED.json").read_text())
    for key in ("signer_fpr", "deploy_run"):
        if doc.get(key) == "":
            doc[key] = None
    assert js.validate(doc, d.schema("installed-v1")) == []


# ---- the validator itself -----------------------------------------------------------------------------------------
def test_validator_json_semantics():
    assert js.validate(True, {"type": "integer"})
    assert js.validate(1, {"type": "boolean"})
    assert js.validate(1.0, {"type": "integer"}) == []
    assert js.validate(True, {"enum": [1]})
    assert js.validate(1, {"const": True})
    assert js.validate(None, {"type": ["string", "null"]}) == []


def test_validator_combinators_and_refs():
    schema = {"definitions": {"n": {"type": "integer", "minimum": 0}},
              "type": "object", "properties": {"a": {"$ref": "#/definitions/n"},
                                               "b": {"oneOf": [{"type": "null"}, {"type": "string"}]}},
              "allOf": [{"if": {"properties": {"a": {"const": 0}}}, "then": {"required": ["b"]}}]}
    assert js.validate({"a": 1}, schema) == []
    assert js.validate({"a": -1}, schema)
    assert js.validate({"a": 0}, schema)
    assert js.validate({"a": 0, "b": None}, schema) == []
    assert js.validate({"b": 3}, schema)


def test_validator_refuses_unknown_keywords():
    with pytest.raises(js.SchemaError):
        js.validate({}, {"type": "object", "propertyNames": {"pattern": "x"}})
    with pytest.raises(js.SchemaError):
        js.check_schema({"properties": {"a": {"$ref": "#/definitions/missing"}}})
