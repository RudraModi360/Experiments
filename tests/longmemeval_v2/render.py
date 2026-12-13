"""Render one trajectory as ingest messages for the agent.

A raw V2 trajectory is far too large to put in a context window: the small-tier
enterprise haystack is ~80M characters, and a *single state* carries up to
~500k characters of accessibility tree. So the renderer is the first thing the
benchmark has to get right, and it is a knob rather than a constant:

- ``verbatim``   -- use the accessibility tree unchanged. Faithful, but one
  state can exceed the whole window; only useful for ``--limit 1`` probes.
- ``clip``       -- keep ``head`` + ``tail`` characters of each state. Cheap and
  predictable; can cut the middle of a long element list.
- ``structured`` -- drop the DOM id/attribute noise and keep the lines that
  actually carry a label (links, buttons, headings, options, StaticText), then
  clip. Same budget as ``clip`` with far more information per character.

Whichever mode is used is recorded in ``config.json`` so a score is never read
without knowing how it was rendered.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from context_agent.utilities.text import clip, head_tail

# A Playwright-style a11y line is ``[1234] link 'Home', clickable, visible`` or
# ``StaticText '...'``. Lines that match carry a human-readable label; the rest
# are structural ids and attributes.
_LABELLED_LINE_RE = re.compile(
    r"^\s*(?:\[\d+\]\s*[\w-]+\s+'(?P<label>[^']+)'|StaticText\s+'(?P<text>[^']+)')"
)
# Roles whose labels are the UI content worth remembering.
_KEEP_ROLE_RE = re.compile(
    r"\b(link|button|heading|combobox|listbox|option|checkbox|radio|textbox|"
    r"searchbox|menuitem|tab|listitem|gridcell|cell|columnheader|rowheader|"
    r"paragraph|strong|emphasis)\b",
    re.I,
)

_ACTION_VERBS = ("click", "type", "select", "hover", "scroll", "goto", "tab_focus",
                 "go_back", "go_forward", "press", "fill", "check", "focus", "stop")


def state_text(state: Dict[str, Any], mode: str = "structured",
               max_chars: int = 4000, head_ratio: float = 0.6) -> str:
    """Render one trajectory state as a bounded text block."""
    a11y = str(state.get("accessibility_tree") or state.get("text") or "")
    thought = str(state.get("thought") or state.get("thoughts") or "").strip()
    url = str(state.get("url") or "").strip()
    action = str(state.get("action") or "").strip()

    if mode == "verbatim":
        body = a11y
    elif mode == "clip":
        body = head_tail(a11y, int(max_chars * head_ratio), int(max_chars * (1 - head_ratio)))
    elif mode == "structured":
        body = _structural(a11y, max_chars)
    else:
        raise ValueError(f"unknown render mode: {mode!r} (expected verbatim/clip/structured)")

    parts: List[str] = []
    if url:
        parts.append(f"URL: {url}")
    if action:
        parts.append(f"ACTION: {action}")
    if thought:
        parts.append(f"THOUGHT: {thought}")
    parts.append("PAGE STATE:")
    parts.append(body if body else "(empty accessibility tree)")
    return "\n".join(parts)


def _structural(a11y: str, max_chars: int) -> str:
    """Keep label-bearing lines, normalised, within ``max_chars``."""
    out: List[str] = []
    for raw in a11y.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        match = _LABELLED_LINE_RE.match(line)
        if match is None:
            continue
        label = (match.group("label") or match.group("text") or "").strip()
        if not label or label in ("''", "'' "):
            continue
        role_match = re.search(r"\[\d+\]\s*([\w-]+)", line)
        role = role_match.group(1) if role_match else "text"
        if role != "text" and not _KEEP_ROLE_RE.search(role):
            # A labelled control of an uninteresting role still carries content
            # (a generic labelled container), so keep short labels only.
            if len(label) > 60:
                continue
        out.append(f"{role} '{label}'")

    if not out:  # nothing recognisable: fall back to a plain clip
        return head_tail(a11y, int(max_chars * 0.6), int(max_chars * 0.4))
    text = "\n".join(out)
    return head_tail(text, int(max_chars * 0.6), int(max_chars * 0.4)) if len(text) > max_chars else text


def trajectory_header(trajectory: Dict[str, Any], index: int, total: int) -> str:
    """The framing the benchmark puts before every trajectory."""
    goal = str(trajectory.get("goal") or "").strip()
    outcome = str(trajectory.get("outcome") or "unknown").strip()
    start = str(trajectory.get("start_url") or "").strip()
    return (f"### Trajectory {index}/{total}\n"
            f"trajectory_id: {trajectory.get('id')}\n"
            f"GOAL: {goal}\n"
            f"OUTCOME: {outcome}\n"
            f"START URL: {start}")


def render_trajectory(trajectory: Dict[str, Any], index: int, total: int, *,
                      mode: str = "structured", max_chars: int = 4000,
                      first_turn: int = 1) -> List[Dict[str, str]]:
    """Turn a trajectory into the message list the agent ingests.

    The first state is prefixed with the trajectory header so every turn in the
    transcript is self-identifying (needed by ``read_history`` pagination), and
    the whole thing is delivered as ``user`` messages, matching the V1 probe's
    ingest path.
    """
    states = list(trajectory.get("states") or [])
    header = trajectory_header(trajectory, index, total)
    messages: List[Dict[str, str]] = []
    for position, state in enumerate(states):
        body = state_text(state, mode=mode, max_chars=max_chars)
        if position == 0:
            body = header + "\n" + body
        messages.append({
            "role": "user",
            "content": (f"[trajectory {trajectory.get('id')} state {position + 1}/{len(states)}]\n"
                        + body),
        })
    return messages


def trajectory_characters(messages: List[Dict[str, str]]) -> int:
    return sum(len(m.get("content") or "") for m in messages)


def estimate_tokens(messages: List[Dict[str, str]]) -> int:
    return trajectory_characters(messages) // 4


def estimate_ingest_chars(trajectories: List[Dict[str, Any]], *, mode: str,
                         max_chars: int) -> int:
    """Total characters a haystack will contribute, without building the lists.

    Used before the run starts to publish an honest ``est_calls_total`` (and so an
    ETA and a "calls still required" figure) rather than discovering the cost
    half-way through.
    """
    total = 0
    for trajectory in trajectories:
        states = trajectory.get("states") or []
        total += len(states) * (len(str(trajectory.get("goal") or "")) + 120)
        for state in states:
            total += len(str(state.get("thought") or "")) + 40
            body = str(state.get("accessibility_tree") or state.get("text") or "")
            if mode == "verbatim":
                total += len(body)
            elif mode == "clip":
                total += min(len(body), max_chars)
            else:  # structured keeps roughly a third of the label-bearing lines
                total += min(len(body), max_chars)
    return total


def estimate_compaction_calls(trajectories: List[Dict[str, Any]], *, mode: str, max_chars: int,
                              num_ctx: int, num_predict: int, tools_tokens: int = 6000) -> int:
    """Rough LLM-call count for one ingest, from the maintenance budget policy.

    One compaction pass folds messages until the view fits ``keep`` and frees
    about ``trigger - keep`` tokens, so the number of summarizer calls tracks the
    ingest size divided by that freed amount.
    """
    usable = int((num_ctx - num_predict) * 0.92)
    prompt_limit = max(2000, usable - tools_tokens)
    trigger = int(prompt_limit * 0.75)
    keep = int(prompt_limit * 0.35)
    freed = max(1000, trigger - keep)
    tokens = estimate_ingest_chars(trajectories, mode=mode, max_chars=max_chars) // 4
    return max(1, int(tokens / freed))


def digest_evidence(trajectories: List[Dict[str, Any]], *, budget: int) -> str:
    """Compact, label-bearing evidence for a digest group, sized to ``budget``.

    The old digest prompt told the agent to recover details with ``read_history``,
    which turned every digest into a paging loop that burned its whole step budget
    before writing any notes. Here the evidence is handed over inline instead, so
    the digest turn only has to write.
    """
    if budget <= 0:
        return ""
    per_trajectory = max(1200, int(budget / max(1, len(trajectories))))
    blocks: List[str] = []
    for trajectory in trajectories:
        tid = str(trajectory.get("id") or "")
        states = list(trajectory.get("states") or [])
        state_budget = max(120, int(per_trajectory / max(1, len(states))))
        state_budget = min(state_budget, 900)
        body: List[str] = []
        for position, state in enumerate(states, start=1):
            url = str(state.get("url") or "").strip()
            action = str(state.get("action") or "").strip()
            thought = str(state.get("thought") or state.get("thoughts") or "").strip()
            a11y = str(state.get("accessibility_tree") or state.get("text") or "")
            labels = " | ".join(_label_lines(a11y)[:24])
            piece = f"  s{position}: url={clip(url, 90)}"
            if action:
                piece += f" action={clip(action, 60)}"
            if thought:
                piece += f" intent={clip(thought, 100)}"
            if labels:
                piece += f" labels=[{clip(labels, state_budget)}]"
            body.append(piece)
        blocks.append(
            f"### {tid} | outcome={trajectory.get('outcome') or 'unknown'}\n"
            f"GOAL: {clip(str(trajectory.get('goal') or ''), 200)}\n"
            + "\n".join(body))
    text = "\n\n".join(blocks)
    return text[:budget]


def _label_lines(a11y: str) -> List[str]:
    """All human-readable a11y lines, normalised to ``role 'label'``."""
    out: List[str] = []
    for raw in (a11y or "").splitlines():
        line = raw.rstrip()
        if not line:
            continue
        match = _LABELLED_LINE_RE.match(line)
        if match is None:
            continue
        label = (match.group("label") or match.group("text") or "").strip()
        if not label:
            continue
        role_match = re.search(r"\[\d+\]\s*([\w-]+)", line)
        role = role_match.group(1) if role_match else "text"
        if role != "text" and not _KEEP_ROLE_RE.search(role) and len(label) > 60:
            continue
        out.append(f"{role} '{label}'")
    return out


def digest_instruction(trajectories: List[Dict[str, Any]], *, inline_budget: int = 80_000) -> str:
    """Note-writing prompt with the evidence inline — no history read-back."""
    evidence = digest_evidence(trajectories, budget=inline_budget)
    listing = "\n".join(
        f"- {t.get('id')} (outcome={t.get('outcome') or 'unknown'})"
        for t in trajectories)
    return (
        "You have just read the trajectories below. All the evidence you need is "
        "INCLUDED IN THIS MESSAGE — it is summarised inline, state by state. "
        "Do NOT call `read_history` or `search_history`: that would waste your step "
        "budget re-reading material you already have. Your only job is to write notes "
        "with `save_note`.\n\n"
        "Write 1-3 durable notes per trajectory, each capturing a genuinely reusable "
        "environment fact, for example:\n"
        "- a page or module that exists, where it lives, and what it is for;\n"
        "- the ordered steps a recurring task takes in this environment;\n"
        "- a control, label, filter or option that is present (or conspicuously absent);\n"
        "- anything that repeatedly fails or behaves differently than expected;\n"
        "- how one action changes what a later state shows.\n\n"
        "EVERY note MUST name its source trajectory id, in the key or the content "
        "(for example `svc-task-sort-incidents [1d56a4d6]`). Notes without an id are "
        "useless for later retrieval. Prefer several precise short notes over one long "
        "one. Work through every trajectory in the list, then reply with a one-line "
        f"count of the notes you saved.\n\n"
        f"Trajectories: {listing}\n\n"
        f"=== INLINE EVIDENCE ===\n{evidence}\n=== END EVIDENCE ==="
    )