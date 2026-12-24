"""JSON schemas advertised to the model for every tool."""

from __future__ import annotations

from typing import Any, Dict, Tuple


def _spec(name: str, desc: str, props: Dict[str, Tuple[str, str]],
          required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    properties: Dict[str, Any] = {
        k: {"type": t, "description": d} for k, (t, d) in props.items()
    }
    properties["step_hint"] = {
        "type": "string",
        "description": "Optional brief intent phrase (4-12 words) stating what this step is trying to do or achieve.",
    }
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object",
                       "properties": properties,
                       "required": list(required)}}}


TOOL_SPECS = [
    _spec("read_file", "Read a plain-text file in pages, with line numbers (for binary files like .docx/.xlsx/.pdf/.db/.gz, inspect via bash instead). Use offset/limit to page; never needed for whole files.",
          {"path": ("string", "File path"), "offset": ("integer", "First line (1-based), default 1"),
           "limit": ("integer", "Max lines (auto-scaled to context window, e.g. 450 at 128k)"),
           "start_char": ("integer", "For very long lines: column to start from, default 0")}, ("path",)),
    _spec("write_file", "Create a file, or overwrite one you have already read. Existing unread files need overwrite=true.",
          {"path": ("string", "File path"), "content": ("string", "Full file content"),
           "overwrite": ("boolean", "Allow replacing an existing file")}, ("path", "content")),
    _spec("edit_file", "Replace exact text in a file. old_content must be raw text (no line-number prefixes) and unique unless replace_all.",
          {"path": ("string", "File path"), "old_content": ("string", "Exact text to replace"),
           "new_content": ("string", "Replacement text"), "replace_all": ("boolean", "Replace every occurrence")},
          ("path", "old_content", "new_content")),
    _spec("search_text", "Regex search inside a file or directory tree. Returns file:line matches.",
          {"pattern": ("string", "Regex (falls back to literal)"), "path": ("string", "File or directory, default ."),
           "max_results": ("integer", "Default 30"), "context_lines": ("integer", "0-3 lines around each match"),
           "ignore_case": ("boolean", "Default true")}, ("pattern",)),
    _spec("search_files", "Find files whose NAME matches a regex (required: pattern; use list_files to browse a directory).",
          {"pattern": ("string", "Regex on file name"), "directory": ("string", "Default ."),
           "max_results": ("integer", "Default 50")}, ("pattern",)),
    _spec("list_files", "List a directory (depth-limited, skips junk folders).",
          {"directory": ("string", "Default ."), "max_depth": ("integer", "Default 2"),
           "max_entries": ("integer", "Default 150")}),
    _spec("view_image", "Show an image file to yourself inline (PNG/JPG/WebP/GIF/BMP). Use for screenshots, charts, diagrams and photos — read_file cannot read images. detail='high' preserves dense text/detail at higher token cost; pass x/y/w/h to view a native-resolution crop of a dense image instead of shrinking the whole thing (pixels by default, or coord_space='rel1000' for 0-1000 normalized coordinates).",
          {"path": ("string", "Image file path (workspace path or attachments/... from a cleared image)"),
           "detail": ("string", "auto (default, <=1568px) | high (<=3072px, dense text) | low (<=1024px)"),
           "x": ("integer", "Crop left edge (pixels by default, or 0-1000 when coord_space='rel1000'), default 0"),
           "y": ("integer", "Crop top edge (pixels by default, or 0-1000 when coord_space='rel1000'), default 0"),
           "w": ("integer", "Crop width (0 = whole image; pixels or 0-1000 when coord_space='rel1000')"),
           "h": ("integer", "Crop height (0 = whole image; pixels or 0-1000 when coord_space='rel1000')"),
           "coord_space": ("string", "pixels (default) | rel1000 (normalized 0-1000 integers)")}, ("path",)),
    _spec("bash", "Run a non-interactive bash command; use for tests, builds, git and scripts. Returns combined output and exit code. Commands run with your user permissions.",
          {"command": ("string", "Bash command to run"), "cwd": ("string", "Working directory, default ."),
           "timeout": ("integer", "Seconds, default 30, max 300")}, ("command",)),
    _spec("take_screenshot", "Capture the live desktop (macOS) and show it to yourself inline. Call FIRST in a UI task to see the current screen; the result states the coordinate mapping. Coordinates for computer() default to coord_space='rel1000' (x,y in 0-1000 over THIS screenshot). detail='high' only for dense small text; 'low' for routine checks. Do not re-screenshot when the last screenshot in context already shows the current screen.",
          {"display": ("integer", "Display number, default 1 (main)"),
           "detail": ("string", "auto (default) | high (dense text) | low (routine, cheapest)")}, ()),
    _spec("computer", "Execute a BATCH of live-desktop mouse/keyboard/focus actions in ONE step (macOS): open_app, focus_app, click, double_click, right_click, move, drag, scroll, type, key, hotkey, wait. Use open_app (optionally with url) or focus_app instead of Spotlight (cmd+space) or Dock clicks to launch and focus applications reliably, and pass target_app to focus and guard against mid-batch focus loss. Batch predictable sequences (open_app/focus_app -> click field -> type -> key Return) instead of one action per step, and keep screenshot_after=true (default) so the outcome screenshot arrives in this same result. Actions already include pacing, so only add wait after app launches, page loads, or dialogs—not between consecutive clicks/drags. Coordinates default to coord_space='rel1000' (0-1000) over the last screenshot and executed coordinates are logged back in rel1000; pass screenshot_id from that screenshot to guard against stale targets. For scroll, dy is in lines (typically 3-10; dy>0 scrolls down). Prefer keyboard (hotkeys, Tab) over pixel-hunting. Never type passwords, OTPs or API keys - stop and ask the user instead. Execution stops at the first failing action or unexpected focus loss; the result lists what ran.",
          {"actions": ("array", "Array of action objects, e.g. [{\"action\":\"open_app\",\"app\":\"TextEdit\"},{\"action\":\"focus_app\",\"app\":\"Google Chrome\"},{\"action\":\"click\",\"x\":500,\"y\":500},{\"action\":\"type\",\"text\":\"hello\"},{\"action\":\"key\",\"key\":\"Return\"},{\"action\":\"hotkey\",\"keys\":[\"cmd\",\"l\"]},{\"action\":\"scroll\",\"x\":500,\"y\":500,\"dy\":5},{\"action\":\"wait\",\"duration\":1.0},{\"action\":\"drag\",\"x\":200,\"y\":300,\"to_x\":600,\"to_y\":300}]"),
           "screenshot_after": ("boolean", "Default true: return one final screenshot in this result"),
           "coord_space": ("string", "rel1000 (default) | points | pixels - applies to actions without their own coord_space"),
           "display": ("integer", "Display for screenshot_after, default 1"),
           "screenshot_id": ("string", "Optional guard: screenshot_id from the screenshot these coordinates were read from"),
           "target_app": ("string", "Optional app name to focus and verify as frontmost before and during actions")}, ("actions",)),
    _spec("web_search", "Search the web for current or external information.",
          {"query": ("string", "Search query"), "max_results": ("integer", "Default 5")}, ("query",)),
    _spec("fetch_url", "Download a web page as text. Returns the first page and saves the rest to a file you can page with read_file.",
          {"url": ("string", "http(s) URL")}, ("url",)),
    _spec("update_plan", "Create/update your plan and milestone statuses on complex multi-phase tasks. Pass `plan` to set milestones (use `mark_milestone` to tick individual milestones).",
          {"plan": ("string", "Full plan text (numbered, bulleted, or checkbox items are parsed into milestones)"),
           "mark_id": ("string", "Optional milestone ID (e.g. 'm1' or '1') to update in place"),
           "mark_status": ("string", "Status for mark_id: pending, in_progress, completed, failed, or blocked"),
           "evidence": ("string", "Brief verification evidence or failure/blocker reason for mark_id")}),
    _spec("mark_milestone", "Update one milestone's status with brief verification evidence or a blocker/failure reason.",
          {"mark_id": ("string", "Milestone ID (e.g. 'm1', 'm2', or '1')"),
           "mark_status": ("string", "New status: pending, in_progress, completed, failed, or blocked"),
           "evidence": ("string", "Brief verification evidence or failure/blocker reason")},
          ("mark_id", "mark_status")),
    _spec("save_note", "Save a durable fact on long multi-source or multi-turn tasks that may compact (skip on short local tasks). Empty content deletes it.",
          {"key": ("string", "Short label"), "content": ("string", "The fact to remember")}, ("key", "content")),
    _spec("search_history", "Search archived/compacted conversation turns, episodic memory, tool calls, and spilled outputs from earlier in this session.",
          {"query": ("string", "Keywords or regex to search for in earlier turns or spills"),
           "role": ("string", "Optional filter: all, user, assistant, or tool (default all)"),
           "max_results": ("integer", "Max hits per source, default 10")}, ("query",)),
    _spec("read_history", "Read verbatim earlier conversation turns and tool results by turn number (T1, T2, ...) after compaction. Use query or offset_chars to inspect specific sections inside long turns.",
          {"start_turn": ("integer", "1-based turn number to start from (e.g. 43, default 1)"),
           "limit": ("integer", "Max turns to read, default 6"),
           "offset_chars": ("integer", "Character offset when paging sequentially through a single long turn, default 0"),
           "query": ("string", "Optional keyword/regex filter to jump straight to matching passages inside a long turn")}),
]
