"""Output helpers - the JSON-lines contract lives here."""
from __future__ import annotations

import json
from typing import Any, Dict


def jsonl_row(row: Dict[str, Any]) -> str:
    """One JSON object per line with stable key order."""
    return json.dumps({k: row[k] for k in ("id", "text", "tags", "created", "done")}, separators=(", ", ": "))
