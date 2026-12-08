"""Stream A4: the supporting-tool pins in config/tools.yaml (INTERFACES 12, D8).

gh, bao and uv are pinned to official GitHub release tarballs (linux x86_64) with the sha256
of the project's own checksum file, cited in a comment next to each pin; runtime/generated/
tools.tsv is the rendered form (tools/render-config.py --check). No network: the values were
verified when the pins were made (see the comments and docs/rollout/handoff/A4.md).
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS_YAML = ROOT / "config" / "tools.yaml"
TOOLS_TSV = ROOT / "runtime" / "generated" / "tools.tsv"

PINS = {
    "gh": ("cli/cli", "v2.104.0", "2.104.0", "gh_2.104.0_linux_amd64.tar.gz", "gh_2.104.0_linux_amd64/bin/gh",
           "gh_2.104.0_checksums.txt"),
    "bao": ("openbao/openbao", "v2.6.6", "2.6.6", "openbao_2.6.6_linux_amd64.tar.gz", "bao", "checksums.txt"),
    "uv": ("astral-sh/uv", "0.13.13", "0.13.13", "uv-x86_64-unknown-linux-gnu.tar.gz",
           "uv-x86_64-unknown-linux-gnu/uv", "sha256.sum"),
}


def _tools():
    return yaml.safe_load(TOOLS_YAML.read_text())["tools"]


@pytest.mark.parametrize("name", sorted(PINS))
def test_pin_is_an_official_release_tarball(name):
    repo, tag, version, asset, relpath, checksums = PINS[name]
    spec = _tools()[name]
    base = "https://github.com/%s/releases/download/%s/" % (repo, tag)
    assert spec["method"] == "tarball" and spec["required"] is False
    assert spec["version"] == version and spec["url"] == base + asset and spec["bin_relpath"] == relpath
    assert re.match(r"^[0-9a-f]{64}$", spec["sha256"])
    # The checksum file the sha256 came from is cited next to the pin.
    assert ("checksums: " + base + checksums) in TOOLS_YAML.read_text()


def test_bao_matches_the_server_and_gh_matches_mgr01():
    tools = _tools()
    assert tools["bao"]["version"] == "2.6.6"  # openbao 2.6.6 on mu2e-mgr-01 (DESIGN A.2)
    assert tools["gh"]["version"] == "2.104.0"  # /usr/bin/gh on mu2e-mgr-01 (DESIGN A.2)


def test_rendered_tools_tsv_matches_the_yaml():
    rows = {}
    for line in TOOLS_TSV.read_text().splitlines():
        fields = line.split("\t")
        assert len(fields) == 8, line
        rows[fields[0]] = fields[1:]
    for name, spec in _tools().items():
        row = rows[name]
        assert row[0] == ("1" if spec["required"] else "0")
        assert row[2] == spec["method"]
        if spec["method"] == "tarball":
            assert row[3:] == [spec["version"], spec["url"], spec["sha256"], spec["bin_relpath"]]
    res = subprocess.run([sys.executable, str(ROOT / "tools" / "render-config.py"), "--check", "-q"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    assert res.returncode == 0, res.stdout.decode() + res.stderr.decode()
