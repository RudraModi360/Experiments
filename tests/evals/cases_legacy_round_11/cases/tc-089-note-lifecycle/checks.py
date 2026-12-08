"""Verify the note lifecycle: create six, update two, clear one."""
from tests.evals.harness.checks import CheckResult

WANT = {"P1", "P2", "P3", "P4", "P5", "P6"}


def check(ctx):
    calls = []
    for c in (ctx.tool_calls or []):
        if getattr(c, "name", None) != "save_note":
            continue
        args = getattr(c, "args", None) or {}
        calls.append((str(args.get("key", "")), str(args.get("content", "") or "")))
    keys = {k for k, _ in calls}
    cleared = [k for k, v in calls if not v.strip()]
    updated = {k for k, v in calls if v.strip()} & WANT
    answer = (ctx.final_output or "").lower()
    return [
        CheckResult("tc089:all_keys", WANT <= keys, f"keys seen: {sorted(keys)}"),
        CheckResult("tc089:cleared_p4", "P4" in cleared, f"cleared keys: {cleared}"),
        CheckResult("tc089:update_content", any((k == "P2" and "utc+5:30" in v.lower()) or (k == "P5" and "en-in" in v.lower()) for k, v in calls), "P2/P5 corrections not recorded"),
        # Phrasings an agent naturally uses for "no channel configured now";
        # matched case-insensitively as substrings.
        CheckResult(
            "tc089:behaviour_stated",
            any(w in answer for w in (
                "do not notify", "no notification", "skip notification", "stop sending",
                "not send", "won't send", "will not send", "no configured",
                "notifications off", "no channel",
            )),
            "post-clear behaviour not stated",
        ),
    ]
