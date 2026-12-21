"""Post-run audit: file-tracker sync + output-clearing evidence.

Sources are the agent's own persisted artifacts:
- sessions/<sid>/state.json  -> files tracker records (version = sha1(size:mtime_ns)[:8])
- sessions/<sid>/transcript.jsonl -> per-message _meta.cleared/stubbed flags
- sessions/<sid>/spill/      -> spilled oversized outputs
Sync check recomputes file_version(path) on the final workspace and compares
with the tracker's recorded version (must run BEFORE test_patch is applied).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from context_agent.utilities.files import file_version


def _latest_session(home: Path) -> Path | None:
    dirs = sorted((home / "sessions").glob("*")) if (home / "sessions").exists() else []
    dirs = [d for d in dirs if d.is_dir()]
    return dirs[-1] if dirs else None


def audit_session(home: Path, workspace: Path) -> Dict[str, Any]:
    sess = _latest_session(home)
    out: Dict[str, Any] = {"session_dir": str(sess) if sess else None}
    if sess is None:
        return {**out, "error": "no session dir"}
    state_path = sess / "state.json"
    transcript_path = sess / "transcript.jsonl"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    files = (state.get("files") or {})
    records = files.get("records") or files or {}
    if isinstance(records, list):
        records = {r.get("path", ""): r for r in records if isinstance(r, dict)}
    tracked = []
    synced = 0
    for rec in records.values():
        if not isinstance(rec, dict) or not rec.get("path"):
            continue
        path = Path(rec["path"])
        # tracker keys/paths may be absolute (workspace cwd) or relative to it
        candidates = [path]
        if not path.is_absolute():
            candidates.append(workspace / path)
        current = None
        for cand in candidates:
            current = file_version(str(cand))
            if current is not None:
                path = cand
                break
        deleted = bool(rec.get("deleted"))
        ok = (current is None) if deleted else (current == rec.get("version"))
        synced += 1 if ok else 0
        tracked.append({
            "path": str(rec.get("path")),
            "recorded_version": rec.get("version"),
            "current_version": current,
            "synced": ok,
            "writes": rec.get("writes", 0), "edits": rec.get("edits", 0),
            "reads": len(rec.get("reads") or []),
            "changed_externally": bool(rec.get("changed_externally")),
            "deleted": deleted,
        })
    out["tracked_files"] = len(tracked)
    out["synced_files"] = synced
    out["sync_rate"] = round(synced / len(tracked), 4) if tracked else None
    out["changed_externally_count"] = sum(1 for t in tracked if t["changed_externally"])
    out["tracked"] = tracked

    n_cleared = n_stubbed = n_stale = n_duplicate = n_msgs = 0
    kinds: dict[str, int] = {}
    if transcript_path.exists():
        for line in transcript_path.open(encoding="utf-8"):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            msg = entry.get("msg") or entry  # transcript lines wrap messages: {"ts", "msg"}
            n_msgs += 1
            meta = msg.get("_meta") or {}
            n_cleared += 1 if meta.get("cleared") else 0
            n_stubbed += 1 if meta.get("stubbed") else 0
            content = str(msg.get("content") or "")
            if content.startswith("[STALE:"):
                n_stale += 1
            if content.startswith("[duplicate:"):
                n_duplicate += 1
            tool = meta.get("tool")
            if tool:
                kinds[str(tool)] = kinds.get(str(tool), 0) + 1
    # Clearing/staleness mutations happen in the live history and persist in
    # state.json; transcript.jsonl is append-only snapshots without _meta.
    hist = state.get("history") or []
    def _h(pred) -> int:
        return sum(1 for m in hist if isinstance(m, dict) and pred(m))
    state_cleared = _h(lambda m: (m.get("_meta") or {}).get("cleared"))
    state_stubbed = _h(lambda m: (m.get("_meta") or {}).get("stubbed"))
    state_stale = _h(lambda m: str(m.get("content") or "").startswith("[STALE:"))
    state_dup = _h(lambda m: str(m.get("content") or "").startswith("[duplicate:"))
    out.update({
        "transcript_messages": n_msgs,
        "n_cleared_outputs": state_cleared or n_cleared,
        "n_stubbed_outputs": state_stubbed or n_stubbed,
        "n_stale_marked_outputs": state_stale or n_stale,
        "n_duplicate_outputs": state_dup or n_duplicate,
        "tool_result_kinds": kinds,
        "n_spill_files": len(list(sess.glob("spill/*"))) if (sess / "spill").exists() else 0,
        "final_history_messages": len(hist),
    })
    return out
