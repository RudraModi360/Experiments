"""CSV IO helpers."""
from __future__ import annotations

from pathlib import Path
from typing import List


def read_records(path: Path) -> List[str]:
    return Path(path).read_text().splitlines()[1:]
