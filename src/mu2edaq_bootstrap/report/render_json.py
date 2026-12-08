"""JSON output: the ``mu2edaq-dotfiles/fleet-report/1`` document (``share/schema/fleet-report-v1.json``).

The document handed in has already been redacted by the CLI (``redact.Redactor.deep``); this module only
serialises it: UTF-8, two-space indentation, keys in document order, a final newline.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

__all__ = ["render"]


def render(doc: Mapping[str, Any]) -> str:
    """Serialise a (redacted) report document."""
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
