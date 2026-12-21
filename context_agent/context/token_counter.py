"""Approximate, multilingual-aware token counting that self-corrects upward."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional


class TokenCounter:
    def __init__(self, chars_per_token: float = 3.4):
        self.cpt = chars_per_token
        self.scale = 1.0

    def text(self, s: str) -> int:
        if not s:
            return 0
        non_ascii = sum(1 for c in s if ord(c) > 127)
        ascii_n = len(s) - non_ascii
        return int((ascii_n / self.cpt + non_ascii * 1.3) * self.scale) + 1

    def message(self, m: Dict[str, Any]) -> int:
        content = m.get("content")
        if isinstance(content, list):
            # Wire view: text parts count as text; image parts use their
            # stored estimate (never size-of-base64, which would be absurd).
            n = 6
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    n += self.text(part["text"])
                elif isinstance(part, dict) and (part.get("type") == "image_url" or "image_url" in part):
                    n += int(part.get("_est_tokens") or 765)
        else:
            n = self.text(str(content or "")) + 6
        if not isinstance(content, list):
            # Stored history: descriptor estimates. Lifted wire views (list
            # content) already counted the same estimate via _est_tokens.
            for img in ((m.get("_meta") or {}).get("images") or []):
                if isinstance(img, dict):
                    n += int(img.get("est_tokens") or 0)
        if m.get("tool_calls"):
            n += self.text(json.dumps(m["tool_calls"], ensure_ascii=False, default=str))
        # Reasoning echoed back must be budgeted too, or the window silently
        # overflows on thinking models.
        reasoning = m.get("reasoning_content") or m.get("reasoning")
        if isinstance(reasoning, str):
            n += self.text(reasoning)
        return n

    def calibrate(self, estimated: int, actual: Optional[int]) -> None:
        """Adjust scale cautiously from observed prompt tokens (ignoring cache-skewed lows)."""
        if not actual or estimated < 500:
            return
        ratio = actual / estimated
        if 1.0 < ratio <= 2.0:
            self.scale = min(1.8, self.scale * (1 + 0.3 * (ratio - 1)))
        elif 0.70 <= ratio < 1.0 and self.scale > 1.0:
            self.scale = max(1.0, self.scale * (1 + 0.15 * (ratio - 1)))
