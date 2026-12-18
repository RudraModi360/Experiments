"""Tools that write and retrieve durable working memory (plan, notes, history search/read)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ..config import Config
from ..state.working_state import WorkingState
from ..storage.session_store import SessionStore, _compile_query, _match_text
from ..utilities.text import clip
from .result import ToolError, ToolResult


def _allocate_sections(sections: List[Tuple[str, List[str], float]], budget: int) -> List[str]:
    """Render non-empty result sections with fair budget shares and slack redistribution."""
    rendered: List[Tuple[str, float]] = []
    for heading, rows, share in sections:
        if rows:
            rendered.append((heading + "\n" + "\n".join(rows), share))
    if not rendered:
        return []
    total_len = sum(len(text) for text, _ in rendered) + 2 * (len(rendered) - 1)
    if total_len <= budget:
        return [text for text, _ in rendered]

    # Allocate shares strictly proportional to weight, redistributing unused surplus
    n = len(rendered)
    usable = max(300, budget - 2 * (n - 1))
    caps = [0] * n
    remaining = usable
    open_idxs = list(range(n))
    for _ in range(n):
        if not open_idxs or remaining <= 0:
            break
        w_sum = sum(rendered[i][1] for i in open_idxs) or float(len(open_idxs))
        next_open: List[int] = []
        spent = 0
        for i in open_idxs:
            alloc = int(remaining * (rendered[i][1] / w_sum))
            need = len(rendered[i][0])
            if need <= alloc:
                caps[i] = need
                spent += need
            else:
                caps[i] = alloc
                next_open.append(i)
        if len(next_open) == len(open_idxs):
            break
        remaining -= spent
        open_idxs = next_open

    # Clip along newline boundaries so no single hit gets cut arbitrarily mid-header when avoidable
    out: List[str] = []
    for (text, _), cap in zip(rendered, caps):
        cap = max(250, cap)
        if len(text) <= cap:
            out.append(text)
            continue
        lines: List[str] = []
        used = 0
        for ln in text.splitlines():
            add = len(ln) + (1 if lines else 0)
            if used + add > cap:
                break
            lines.append(ln)
            used += add
        out.append("\n".join(lines) if len(lines) > 1 else clip(text, cap))
    return out


def _focus_passages(full_text: str, query: str, budget: int) -> Optional[str]:
    """Extract query-matching windows from an oversized turn while keeping its header lines."""
    rx, terms = _compile_query(query)
    if rx is None and not terms:
        return None
    low = full_text.lower()
    anchors: List[int] = []
    if rx is not None:
        for m in rx.finditer(full_text):
            anchors.append(m.start())
            if len(anchors) >= 24:
                break
    if not anchors and terms:
        for t in terms:
            idx = low.find(t)
            while idx != -1 and len(anchors) < 24:
                anchors.append(idx)
                idx = low.find(t, idx + max(1, len(t)))
    if not anchors:
        return None

    anchors.sort()
    # Keep top header lines (turn tag + Session/Session Date) so metadata is always visible
    head_lines = full_text.splitlines()[:4]
    prefix = "\n".join(head_lines).strip()
    rem = max(400, budget - len(prefix) - 40)

    # Merge nearby anchors into cohesive windows
    spans: List[Tuple[int, int]] = []
    win = max(500, min(1400, rem // min(3, max(1, len(anchors)))))
    half_back = win // 3
    for pos in anchors:
        lo = max(len(prefix), pos - half_back)
        hi = min(len(full_text), lo + win)
        if spans and lo <= spans[-1][1] + 80:
            spans[-1] = (spans[-1][0], max(spans[-1][1], hi))
        else:
            spans.append((lo, hi))

    excerpts: List[str] = []
    used = 0
    for lo, hi in spans:
        # Snap to word/line boundaries cleanly
        while lo > 0 and full_text[lo - 1] not in "\n ":
            lo -= 1
        excerpt = full_text[lo:hi].strip()
        block = f"--- [chars {lo}-{hi} of {len(full_text)}] ---\n{excerpt}"
        if excerpts and used + len(block) + 2 > rem:
            break
        if not excerpts and len(block) > rem:
            block = clip(block, rem)
        excerpts.append(block)
        used += len(block) + 2
    return (prefix + "\n\n" + "\n\n".join(excerpts)).strip()


class MemoryTools:
    def __init__(self, cfg: Config, state: WorkingState, store: Optional[SessionStore] = None):
        self.cfg = cfg
        self.state = state
        self.store = store
        self.turn_start_seq: Optional[int] = None

    def set_turn_start_seq(self, seq: Optional[int]) -> None:
        self.turn_start_seq = seq

    def update_plan(
        self,
        plan: Optional[str] = None,
        mark_id: Optional[str] = None,
        mark_status: Optional[str] = None,
        evidence: Optional[str] = None,
    ) -> ToolResult:
        did_plan = False
        did_mark = False
        notes: List[str] = []
        if plan is not None and str(plan).strip():
            self.state.plan = str(plan).strip()[:self.cfg.max_plan_chars]
            parsed = self.state.set_plan_milestones(self.state.plan)
            did_plan = True
            if parsed:
                pending = len(self.state.pending_milestones())
                notes.append(f"Plan updated ({len(parsed)} milestone(s), {pending} pending).")
            else:
                notes.append("Plan updated.")
        if mark_id is not None or mark_status is not None:
            if not mark_id or not mark_status:
                pending_ms = self.state.pending_milestones()
                hint = ""
                if pending_ms:
                    ids = ", ".join(m["id"] for m in pending_ms)
                    first_id = pending_ms[0]["id"]
                    hint = (
                        f" Pending milestones: {ids}. "
                        f"Example: update_plan(mark_id='{first_id}', mark_status='completed', evidence='...')."
                    )
                raise ToolError(
                    "Both 'mark_id' and 'mark_status' are required to update a milestone." + hint
                )
            updated = self.state.update_milestone(str(mark_id), str(mark_status), str(evidence or ""))
            if updated is None:
                valid_ids = ", ".join(m["id"] for m in self.state.goal.get("milestones", [])) or "(none)"
                raise ToolError(
                    f"Could not update milestone {mark_id!r} to {mark_status!r} "
                    f"(valid ids: {valid_ids}; valid statuses: pending, in_progress, completed, failed, blocked)."
                )
            did_mark = True
            pending = len(self.state.pending_milestones())
            notes.append(
                f"Milestone {updated['id']} -> {updated['status']} ({pending} pending)."
            )
        if not did_plan and not did_mark:
            pending_ms = self.state.pending_milestones()
            hint = ""
            if pending_ms:
                ids = ", ".join(m["id"] for m in pending_ms)
                first_id = pending_ms[0]["id"]
                hint = (
                    f" Pending milestones: {ids}. "
                    f"Use mark_milestone(mark_id='{first_id}', mark_status='completed', evidence='...') "
                    f"or pass 'plan' to update_plan."
                )
            raise ToolError(
                "update_plan requires 'plan' or ('mark_id' and 'mark_status')." + hint
            )
        return ToolResult(" ".join(notes), capped=True)

    def mark_milestone(
        self,
        mark_id: str,
        mark_status: str,
        evidence: Optional[str] = None,
    ) -> ToolResult:
        updated = self.state.update_milestone(str(mark_id), str(mark_status), str(evidence or ""))
        if updated is None:
            valid_ids = ", ".join(m["id"] for m in self.state.goal.get("milestones", [])) or "(none)"
            raise ToolError(
                f"Could not update milestone {mark_id!r} to {mark_status!r} "
                f"(valid ids: {valid_ids}; valid statuses: pending, in_progress, completed, failed, blocked)."
            )
        pending = len(self.state.pending_milestones())
        ev = f" ({updated['evidence']})" if updated.get("evidence") else ""
        return ToolResult(
            f"Milestone {updated['id']} -> {updated['status']}{ev} ({pending} pending).",
            capped=True,
        )

    def save_note(self, key: str, content: str) -> ToolResult:
        key, content = clip(key.strip(), 40), content.strip()
        if not key:
            raise ToolError("note key is empty")
        if not content:
            self.state.notes.pop(key, None)
            return ToolResult(f"Deleted note '{key}'.", capped=True)
        content = clip(content, self.cfg.max_note_chars)
        self.state.notes.pop(key, None)
        archived = 0
        archived_entries: List[Dict[str, Any]] = []
        max_notes = int(self.cfg.max_notes_chars or 3000)
        while self.state.notes and self.state.notes_chars() + len(key) + len(content) > max_notes:
            old_key = next(iter(self.state.notes))
            old_val = self.state.notes.pop(old_key)
            archived += 1
            archived_entries.append({
                "turns": "note",
                "date": "",
                "key": old_key,
                "text": f"Saved note '{old_key}': {old_val}",
            })
        if archived_entries and self.store is not None:
            self.store.append_episodic(archived_entries)
        if self.state.notes_chars() + len(key) + len(content) > max_notes:
            raise ToolError("note exceeds max_notes_chars")
        self.state.notes[key] = content
        if archived:
            return ToolResult(
                f"Saved note '{key}' (archived {archived} older note(s); retrieve via search_history).",
                capped=True,
            )
        return ToolResult(f"Saved note '{key}'.", capped=True)

    def search_history(
        self,
        query: str,
        role: str = "all",
        max_results: int = 10,
        include_current_turn: bool = False,
    ) -> ToolResult:
        query = (query or "").strip()
        if not query:
            raise ToolError("search_history needs a non-empty query")
        if self.store is None:
            raise ToolError("session store is unavailable")
        limit = max(1, min(int(max_results), 30))
        rx, terms = _compile_query(query)

        # 1. Search in-memory episodic entries + archived episodic entries, sorted by relevance
        ep_scored: List[Tuple[float, str, str]] = []
        seen_ep: set[str] = set()
        for idx, entry in enumerate(self.state.episodic, start=1):
            body = " ".join(str(entry.get(k) or "") for k in ("turns", "date", "text"))
            score, snippet = _match_text(body, rx, terms)
            if score > 0:
                tag = " | ".join(p for p in (entry.get("turns"), entry.get("date")) if p)
                clean_snip = snippet.replace("\n", " ")
                dedup_key = f"{tag}:{clean_snip[:80]}"
                if dedup_key not in seen_ep:
                    seen_ep.add(dedup_key)
                    ep_scored.append((score, f"e{idx}", f"- [episodic #{idx}{' | ' + tag if tag else ''}] {clean_snip}"))
        for hit in self.store.search_episodic(query, max_hits=limit):
            tag = " | ".join(p for p in (hit.get("turns"), hit.get("date")) if p)
            clean_snip = hit["snippet"]
            dedup_key = f"{tag}:{clean_snip[:80]}"
            if dedup_key not in seen_ep:
                seen_ep.add(dedup_key)
                ep_scored.append((float(hit.get("score") or 0.0), f"a{hit.get('idx', 0)}", f"- [archived episodic{' | ' + tag if tag else ''}] {clean_snip}"))
        ep_scored.sort(key=lambda item: item[0], reverse=True)
        ep_rows = [row for _, _, row in ep_scored[:limit]]

        # 2. Search verbatim transcript.jsonl (excluding active-turn & history-tool self-echoes by default)
        before_seq = None if include_current_turn else self.turn_start_seq
        t_hits = self.store.search_transcript(
            query, role=role, max_hits=limit, before_seq=before_seq, skip_self_tools=not include_current_turn
        )
        t_rows: List[str] = []
        for h in t_hits:
            who = h["role"] + (f":{h['tool_name']}" if h.get("tool_name") else "")
            spill = f" | spill={h['spill']}" if h.get("spill") else ""
            t_rows.append(f"- [T{h['seq']} | {h['ts']} | {who}{spill}] {h['snippet']}")

        # 3. Search spilled outputs / condensed turns
        s_hits = self.store.search_spills(query, max_hits=max(3, limit // 2))
        s_rows = [
            f"- [{h['path']} ({h['chars']} chars)] {h['snippet']}"
            for h in s_hits
        ]

        total_turns = self.store.transcript_count()
        budget = max(1200, int((self.cfg.max_tool_chars or 5000) - 200))
        blocks = _allocate_sections(
            [
                ("Episodic / archived memory matches:", ep_rows, 0.36),
                ("Transcript matches (inspect with read_history(start_turn=N, query='...')):", t_rows, 0.48),
                ("Spilled tool/message matches (inspect with read_file):", s_rows, 0.16),
            ],
            budget,
        )
        if not blocks:
            return ToolResult(
                f"No matches in session history for {query!r} "
                f"(searched {total_turns} transcript turn(s), episodic archive, and spill files).",
                capped=True,
            )
        header = f"[search_history {query!r} | {total_turns} total turns in transcript]"
        return ToolResult(header + "\n" + "\n\n".join(blocks), capped=True)

    @staticmethod
    def _format_transcript_record(rec: Dict[str, Any]) -> str:
        seq = rec.get("seq", "?")
        ts = rec.get("ts") or ""
        msg = rec.get("msg") or {}
        role = str(msg.get("role") or "?")
        tool_name = msg.get("tool_name") or ""
        meta = msg.get("_meta") or {}
        role_tag = f"{role}:{tool_name}" if tool_name else role
        head = f"=== [T{seq}" + (f" | {ts}" if ts else "") + f" | {role_tag}] ==="
        parts = [head]
        content = (msg.get("content") or "").strip()
        if content:
            parts.append(content)
        calls = msg.get("tool_calls") or []
        if calls:
            call_lines = []
            for call in calls:
                fn = (call or {}).get("function") or {}
                name = fn.get("name") or "?"
                args = fn.get("arguments")
                if isinstance(args, dict):
                    arg_s = json.dumps(args, ensure_ascii=False, default=str)
                else:
                    arg_s = str(args or "")
                call_lines.append(f"  CALL {name}({clip(arg_s, 600)})")
            parts.append("\n".join(call_lines))
        if meta.get("spill"):
            parts.append(f"[full output in {meta['spill']}]")
        return "\n".join(parts)

    def read_history(
        self,
        start_turn: Any = 1,
        limit: int = 6,
        offset_chars: int = 0,
        query: str = "",
    ) -> ToolResult:
        if self.store is None:
            raise ToolError("session store is unavailable")
        total = self.store.transcript_count()
        if total == 0:
            return ToolResult("Transcript is empty (0 turns recorded yet).", capped=True)
        if isinstance(start_turn, str):
            cleaned_start = re.sub(r"^[Tt#]+", "", start_turn.strip())
            if not re.fullmatch(r"-?\d+", cleaned_start):
                raise ToolError("argument 'start_turn' must be an integer")
            start_val = int(cleaned_start)
        else:
            start_val = int(start_turn)
        start = max(1, start_val)
        if start > total:
            return ToolResult(f"start_turn={start} is past end of transcript ({total} turn(s)).", capped=True)
        count = max(1, min(int(limit), 20))
        records = self.store.read_transcript(start=start, limit=count)
        if not records:
            return ToolResult(f"No transcript records found at start_turn={start}.", capped=True)
        budget = max(1000, int((self.cfg.max_tool_chars or 5000) - 250))

        # Single-turn focused or char-offset pagination when a turn exceeds budget
        first_rendered = self._format_transcript_record(records[0])
        q = (query or "").strip()
        off = max(0, int(offset_chars))
        if q and off == 0 and len(first_rendered) > budget:
            focused = _focus_passages(first_rendered, q, budget)
            if focused:
                header = f"[read_history T{start} of {total} | query={q!r} ({len(first_rendered)} total chars)]"
                return ToolResult(header + "\n" + focused, capped=True)

        if off > 0 or len(first_rendered) > budget:
            slice_text = first_rendered[off:off + budget]
            end_off = off + len(slice_text)
            banner = ""
            if end_off < len(first_rendered):
                more = f" | next: read_history(start_turn={start}, offset_chars={end_off})"
                banner = (
                    f"[NOTE: T{start} is {len(first_rendered)} chars (showing {off}-{end_off}). "
                    f"Pass offset_chars={end_off} or query='...' to inspect the rest; raising limit stays at offset 0.]\n"
                )
            elif start < total:
                more = f" | next: read_history(start_turn={start + 1})"
            else:
                more = ""
            miss_q = f" [query {q!r} not found in T{start}]" if q else ""
            header = f"[read_history T{start} of {total} | chars {off}-{end_off} of {len(first_rendered)}{more}]{miss_q}"
            return ToolResult(header + "\n" + banner + slice_text, capped=True)

        chunks: List[str] = []
        used = 0
        last_seq = start
        for rec in records:
            rendered = self._format_transcript_record(rec)
            if chunks and used + len(rendered) + 2 > budget:
                break
            chunks.append(rendered)
            used += len(rendered) + 2
            last_seq = int(rec.get("seq") or last_seq)
        more = f" | next: read_history(start_turn={last_seq + 1})" if last_seq < total else ""
        header = f"[read_history T{start}-T{last_seq} of {total}{more}]"
        return ToolResult(header + "\n" + "\n\n".join(chunks), capped=True)
