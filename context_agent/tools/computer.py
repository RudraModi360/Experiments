"""Computer-use tools: live screenshots and batched mouse/keyboard actions.

Phase 1 targets macOS only (``screencapture`` + Quartz ``CGEvent``). The
tools share the vision pipeline with ``view_image``: captured bytes are
processed/saved as an attachment descriptor and returned in
``ToolResult.images``, so the next model call sees the screenshot inline.

Coordinates default to ``rel1000`` (0-1000 across the screenshot), which is
independent of Retina scaling and of the downscaling applied for the model.
``points`` means logical macOS points relative to the screenshot origin and
``pixels`` means native screenshot pixels; both are converted via the last
screenshot's recorded geometry.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from ..utilities.images import make_descriptor, process_image_bytes
from .context import ToolExecutionContext
from .result import ToolError, ToolResult

COMPUTER_TOOL_NAMES = frozenset({"take_screenshot", "computer"})

# macOS virtual keycodes for the names a model can plausibly emit.
_KEYCODES: Dict[str, int] = {
    "return": 36, "enter": 36, "tab": 48, "space": 49, "backspace": 51,
    "delete": 51, "esc": 53, "escape": 53, "cmd": 55, "command": 55,
    "shift": 56, "capslock": 57, "alt": 58, "option": 58, "ctrl": 59,
    "control": 59, "fn": 63,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "pageup": 116, "forwarddelete": 117, "end": 119, "pagedown": 121,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8,
    "v": 9, "b": 11, "n": 45, "m": 46, "e": 14, "r": 15, "t": 17, "y": 16,
    "u": 32, "i": 34, "o": 31, "p": 35, "l": 37, "j": 38, "k": 40,
    "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28,
    "9": 25, "0": 29,
}
_MODIFIERS = {
    "cmd": "cmd", "command": "cmd", "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt", "shift": "shift",
}
_INSTALL_HINT = (
    "macOS computer backend unavailable. Install the optional extra "
    "(uv sync --extra computer / pip install pyobjc-framework-Quartz) and make sure "
    "System Settings > Privacy & Security grants Screen Recording (capture) and "
    "Accessibility (mouse/keyboard) to the app that launched this agent "
    f"({sys.executable})."
)


def _quartz():
    try:
        import Quartz
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise ToolError(_INSTALL_HINT) from exc
    return Quartz


class MacOSBackend:
    """Real desktop backend: screencapture/mss/Quartz screenshots, CGEvent input."""

    name = "macos"

    # ------------------------------------------------------------- screenshot
    def screenshot_bytes(self, display: int = 1) -> bytes:
        errors: List[str] = []
        data = self._via_screencapture(display, errors)
        if data:
            return data
        data = self._via_mss(display, errors)
        if data:
            return data
        data = self._via_quartz(display, errors)
        if data:
            return data
        detail = "; ".join(errors) or "all backends failed"
        raise ToolError(
            f"screenshot failed ({detail}). {_INSTALL_HINT}")

    @staticmethod
    def _via_screencapture(display: int, errors: List[str]) -> Optional[bytes]:
        exe = "/usr/sbin/screencapture"
        if not os.path.isfile(exe):
            errors.append("screencapture CLI missing")
            return None
        fd, path = tempfile.mkstemp(suffix=".png", prefix="agent_shot_")
        os.close(fd)
        try:
            proc = subprocess.run(
                [exe, "-x", "-t", "png", "-D", str(max(1, int(display))), path],
                capture_output=True, text=True, timeout=20)
            if proc.returncode == 0 and os.path.isfile(path) and os.path.getsize(path) > 0:
                with open(path, "rb") as handle:
                    return handle.read()
            errors.append(f"screencapture rc={proc.returncode}: {(proc.stderr or '').strip()[:160]}")
            return None
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"screencapture error: {exc}")
            return None
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    @staticmethod
    def _via_mss(display: int, errors: List[str]) -> Optional[bytes]:
        try:
            import io
            import mss
            from PIL import Image
        except ImportError:
            return None
        try:
            with mss.mss() as grabber:
                monitors = grabber.monitors
                index = int(display) if 0 < int(display) < len(monitors) else 0
                shot = grabber.grab(monitors[index])
                image = Image.frombytes("RGB", shot.size, shot.rgb)
                out = io.BytesIO()
                image.save(out, format="PNG")
                return out.getvalue()
        except Exception as exc:  # permission or backend failure
            errors.append(f"mss: {exc}")
            return None

    def _via_quartz(self, display: int, errors: List[str]) -> Optional[bytes]:
        try:
            import io
            from PIL import Image
            Q = _quartz()
            did = self._display_id(display)
            image = Q.CGDisplayCreateImage(did)
            if image is None:
                errors.append("Quartz: CGDisplayCreateImage returned None")
                return None
            width = int(Q.CGImageGetWidth(image))
            height = int(Q.CGImageGetHeight(image))
            row_bytes = int(Q.CGImageGetBytesPerRow(image))
            raw = bytes(Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(image)))
            stride = width * 4
            if row_bytes == stride:
                pixels = raw[: stride * height]
            else:  # strip per-row padding
                pixels = b"".join(
                    raw[r * row_bytes: r * row_bytes + stride] for r in range(height))
            pil = Image.frombytes("RGBA", (width, height), pixels)
            out = io.BytesIO()
            pil.convert("RGB").save(out, format="PNG")
            return out.getvalue()
        except ToolError:
            raise
        except Exception as exc:
            errors.append(f"Quartz capture: {exc}")
            return None

    def _display_id(self, display: int) -> Any:
        Q = _quartz()
        if int(display) <= 1:
            return Q.CGMainDisplayID()
        count, ids = Q.CGGetActiveDisplayList()
        ids = list(ids or [])
        return ids[min(int(display) - 1, len(ids) - 1)] if ids else Q.CGMainDisplayID()

    def display_bounds(self, display: int = 1) -> Tuple[float, float, float, float]:
        """(origin_x, origin_y, width, height) in logical points."""
        try:
            Q = _quartz()
            bounds = Q.CGDisplayBounds(self._display_id(display))
            return (float(bounds.origin.x), float(bounds.origin.y),
                    float(bounds.size.width), float(bounds.size.height))
        except Exception:
            pass
        try:  # mss fallback reports logical sizes on macOS too
            import mss
            with mss.mss() as grabber:
                monitors = grabber.monitors
                index = int(display) if 0 < int(display) < len(monitors) else 1
                mon = monitors[index]
                return (float(mon["left"]), float(mon["top"]),
                        float(mon["width"]), float(mon["height"]))
        except Exception as exc:
            raise ToolError(_INSTALL_HINT) from exc

    def frontmost_app(self) -> str:
        try:
            proc = subprocess.run(
                ["osascript", "-e",
                 'tell application "System Events" to return name of '
                 "first application process whose frontmost is true"],
                capture_output=True, text=True, timeout=6)
            return proc.stdout.strip() if proc.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""

    @staticmethod
    def _app_matches(target: str, actual: str) -> bool:
        t = (target or "").strip().lower()
        a = (actual or "").strip().lower()
        if not t or not a:
            return False
        if t.endswith(".app"):
            t = t[:-4].strip()
        if a.endswith(".app"):
            a = a[:-4].strip()
        return t == a or t in a or a in t

    def focus_app(self, app: str, timeout_s: float = 5.0) -> Tuple[bool, str]:
        name = (app or "").strip()
        if not name:
            raise ToolError("focus_app needs a non-empty 'app' name")
        safe = name.replace("\\", "\\\\").replace('"', '\\"')
        # Try AppleScript activate first (works for app bundle names), then
        # System Events process frontmost fallback (works for process names like "Code").
        proc = subprocess.run(
            ["osascript", "-e", f'tell application "{safe}" to activate'],
            capture_output=True, text=True, timeout=10)
        if proc.returncode != 0:
            subprocess.run(
                ["osascript", "-e",
                 f'tell application "System Events" to set frontmost of '
                 f'(first application process whose name is "{safe}") to true'],
                capture_output=True, text=True, timeout=10)
        deadline = time.monotonic() + max(0.2, float(timeout_s))
        actual = self.frontmost_app()
        while not self._app_matches(name, actual) and time.monotonic() < deadline:
            time.sleep(0.15)
            actual = self.frontmost_app()
        return self._app_matches(name, actual), actual

    def open_app(self, app: str, url: str = "", timeout_s: float = 5.0) -> Tuple[bool, str]:
        name = (app or "").strip()
        if not name:
            raise ToolError("open_app needs a non-empty 'app' name")
        cmd = ["open", "-a", name]
        if url and str(url).strip():
            cmd.append(str(url).strip())
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            raise ToolError(f"open_app '{name}' failed: {err[:200]}")
        return self.focus_app(name, timeout_s=timeout_s)

    # ------------------------------------------------------------- input events
    @staticmethod
    def _event_source() -> Any:
        Q = _quartz()
        try:
            return Q.CGEventSourceCreate(Q.kCGEventSourceStatePrivate)
        except Exception:
            return None

    def _mouse_event(self, kind: int, x: float, y: float, button: int,
                     click_state: int = 1) -> Any:
        Q = _quartz()
        event = Q.CGEventCreateMouseEvent(
            self._event_source(), kind, Q.CGPointMake(float(x), float(y)), button)
        Q.CGEventSetFlags(event, 0)
        if click_state != 1:
            Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, int(click_state))
        Q.CGEventPost(Q.kCGHIDEventTap, event)
        return event

    def click(self, x: float, y: float, button: str = "left", double: bool = False) -> None:
        Q = _quartz()
        down, up, btn = ((Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight)
                         if str(button).lower() == "right"
                         else (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft))
        if double:
            self._mouse_event(down, x, y, btn, 1)
            time.sleep(0.025)
            self._mouse_event(up, x, y, btn, 1)
            time.sleep(0.04)
            self._mouse_event(down, x, y, btn, 2)
            time.sleep(0.025)
            self._mouse_event(up, x, y, btn, 2)
        else:
            self._mouse_event(down, x, y, btn, 1)
            time.sleep(0.03)
            self._mouse_event(up, x, y, btn, 1)

    def move(self, x: float, y: float) -> None:
        Q = _quartz()
        self._mouse_event(Q.kCGEventMouseMoved, x, y, Q.kCGMouseButtonLeft)

    def drag(self, x1: float, y1: float, x2: float, y2: float, steps: int = 12) -> None:
        Q = _quartz()
        self._mouse_event(Q.kCGEventLeftMouseDown, x1, y1, Q.kCGMouseButtonLeft)
        time.sleep(0.03)
        for i in range(1, steps + 1):
            frac = i / float(steps)
            self._mouse_event(
                Q.kCGEventLeftMouseDragged,
                x1 + (x2 - x1) * frac, y1 + (y2 - y1) * frac, Q.kCGMouseButtonLeft)
            time.sleep(0.015)
        self._mouse_event(Q.kCGEventLeftMouseUp, x2, y2, Q.kCGMouseButtonLeft)

    def scroll(self, x: float, y: float, dx: int = 0, dy: int = 0) -> None:
        Q = _quartz()
        self.move(x, y)
        time.sleep(0.02)
        # Quartz signature: (source, units, wheelCount, wheel1_vertical, wheel2_horizontal).
        # dy > 0 means "scroll down" (content moves up) -> negative vertical wheel delta.
        event = Q.CGEventCreateScrollWheelEvent(
            self._event_source(), Q.kCGScrollEventUnitLine, 2, -int(dy), int(dx))
        Q.CGEventSetFlags(event, 0)
        Q.CGEventPost(Q.kCGHIDEventTap, event)

    def _paste_text(self, text: str) -> bool:
        """Paste long text via macOS clipboard (pbcopy + Cmd+V), restoring prior clipboard."""
        prev: Optional[bytes] = None
        try:
            r = subprocess.run(["pbpaste"], capture_output=True, timeout=3)
            if r.returncode == 0:
                prev = r.stdout
        except (OSError, subprocess.TimeoutExpired):
            prev = None
        try:
            p = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=3)
            if p.returncode != 0:
                return False
            time.sleep(0.03)
            self.hotkey(["cmd", "v"])
            time.sleep(0.08)
            return True
        except (OSError, subprocess.TimeoutExpired):
            return False
        finally:
            if prev is not None:
                try:
                    time.sleep(0.08)
                    subprocess.run(["pbcopy"], input=prev, timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def type_text(self, text: str, key_delay_ms: int = 8, paste_threshold: int = 80) -> None:
        if paste_threshold > 0 and len(text) >= paste_threshold:
            if self._paste_text(text):
                return
        Q = _quartz()
        src = self._event_source()
        delay_s = max(0.0, float(key_delay_ms) / 1000.0)
        for ch in text:
            if ch in ("\n", "\r"):
                self.press_key("return")
            elif ch == "\t":
                self.press_key("tab")
            else:
                down = Q.CGEventCreateKeyboardEvent(src, 0, True)
                Q.CGEventSetFlags(down, 0)
                Q.CGEventKeyboardSetUnicodeString(down, len(ch), ch)
                Q.CGEventPost(Q.kCGHIDEventTap, down)
                time.sleep(0.004)
                up = Q.CGEventCreateKeyboardEvent(src, 0, False)
                Q.CGEventSetFlags(up, 0)
                Q.CGEventKeyboardSetUnicodeString(up, len(ch), ch)
                Q.CGEventPost(Q.kCGHIDEventTap, up)
            if delay_s > 0:
                time.sleep(delay_s)

    def _flag_mask(self, modifiers: Any) -> int:
        Q = _quartz()
        mask = 0
        for name in modifiers or ():
            kind = _MODIFIERS.get(str(name).strip().lower())
            mask |= {"cmd": Q.kCGEventFlagMaskCommand, "ctrl": Q.kCGEventFlagMaskControl,
                     "alt": Q.kCGEventFlagMaskAlternate, "shift": Q.kCGEventFlagMaskShift}.get(
                         kind or "", 0)
        return mask

    @staticmethod
    def _keycode(key: str) -> int:
        name = str(key or "").strip().lower()
        if name in _KEYCODES:
            return _KEYCODES[name]
        if len(name) == 1 and name.isalpha():
            return _KEYCODES[name]
        raise ToolError(f"unknown key '{key}'; supported: {', '.join(sorted(_KEYCODES))}")

    def press_key(self, key: str, modifiers: Any = ()) -> None:
        Q = _quartz()
        src = self._event_source()
        vk = self._keycode(key)
        flags = self._flag_mask(modifiers)
        mod_vks = [
            _KEYCODES[_MODIFIERS[str(m).strip().lower()]]
            for m in (modifiers or ())
            if str(m).strip().lower() in _MODIFIERS
        ]
        for mvk in mod_vks:
            mev = Q.CGEventCreateKeyboardEvent(src, mvk, True)
            Q.CGEventSetFlags(mev, flags)
            Q.CGEventPost(Q.kCGHIDEventTap, mev)
            time.sleep(0.01)
        for down_flag in (True, False):
            event = Q.CGEventCreateKeyboardEvent(src, vk, down_flag)
            Q.CGEventSetFlags(event, flags)
            Q.CGEventPost(Q.kCGHIDEventTap, event)
            time.sleep(0.02)
        for mvk in reversed(mod_vks):
            mev = Q.CGEventCreateKeyboardEvent(src, mvk, False)
            Q.CGEventSetFlags(mev, 0)
            Q.CGEventPost(Q.kCGHIDEventTap, mev)
            time.sleep(0.01)

    def hotkey(self, keys: Any) -> None:
        if isinstance(keys, str):
            parts = [p.strip() for p in keys.replace("+", " ").split() if p.strip()]
        else:
            parts = [str(p).strip() for p in (keys or []) if str(p).strip()]
        if not parts:
            raise ToolError("hotkey needs at least one key")
        mods = [p for p in parts[:-1] if p.lower() in _MODIFIERS]
        main = parts[-1]
        if main.lower() in _MODIFIERS:
            mods.append(main)
            raise ToolError("hotkey needs a non-modifier key last, e.g. ['cmd', 'space']")
        if len(mods) != len(parts) - 1:
            raise ToolError(f"hotkey modifiers must come first, got {parts!r}")
        self.press_key(main, mods)

    def check(self) -> Tuple[bool, str]:
        try:
            Q = _quartz()
            bounds = Q.CGDisplayBounds(Q.CGMainDisplayID())
            return True, f"main display {int(bounds.size.width)}x{int(bounds.size.height)} logical points"
        except Exception as exc:
            return False, f"{_INSTALL_HINT} ({exc})"


class ComputerTools:
    """Screenshot + batched-actions handlers registered in ``tools.registry``."""

    def __init__(self, ctx: ToolExecutionContext, backend: Any = None):
        self.ctx = ctx
        self._backend = backend
        self.last_screenshot: Optional[Dict[str, Any]] = None

    @property
    def backend(self) -> Any:
        if self._backend is None:
            if sys.platform != "darwin":
                raise ToolError(
                    "computer tools currently support macOS only "
                    f"(this host is {sys.platform!r}); install/use a macOS host for live testing")
            self._backend = MacOSBackend()
        return self._backend

    def _vision_ok(self) -> bool:
        check = getattr(self.ctx, "vision_available", None)
        return True if not callable(check) else bool(check())

    # ------------------------------------------------------------- screenshot
    def _store_shot(self, raw: bytes, source_name: str, detail: str,
                    display: int, backend: Any) -> Tuple[Dict[str, Any], Any, Dict[str, Any]]:
        cfg = self.ctx.cfg
        try:
            processed = process_image_bytes(
                raw, detail=detail,
                edge_auto=int(getattr(cfg, "max_image_edge_auto", 1568) or 1568),
                edge_high=int(getattr(cfg, "max_image_edge_high", 3072) or 3072),
                jpeg_quality=int(getattr(cfg, "image_jpeg_quality", 82) or 82),
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        rel = self.ctx.store.save_attachment(processed.data, processed.ext)
        desc = make_descriptor(processed, rel_path=rel, source_name=source_name, detail=detail)
        try:
            ox, oy, lw, lh = backend.display_bounds(display)
        except Exception:
            ox, oy, lw, lh = 0.0, 0.0, float(processed.original_width), float(processed.original_height)
        shot = {
            "id": desc["sha"], "display": int(display), "origin": (ox, oy),
            "logical": (lw, lh), "native": (processed.original_width, processed.original_height),
            "shown": (processed.width, processed.height), "path": rel,
            "est_tokens": desc["est_tokens"],
        }
        self.last_screenshot = shot
        return desc, processed, shot

    @staticmethod
    def _shot_header(tool: str, shot: Dict[str, Any], processed: Any) -> str:
        nw, nh = shot["native"]
        lw, lh = shot["logical"]
        dims = f"shown {processed.width}x{processed.height} (native {nw}x{nh}px; logical {lw:g}x{lh:g})"
        return (f"[{tool} display {shot['display']} | {dims} | {processed.mime} | "
                f"sha {shot['id']} | ~{shot['est_tokens']} tokens | screenshot_id={shot['id']}]")

    def take_screenshot(self, display: int = 1, detail: str = "auto") -> ToolResult:
        if not self._vision_ok():
            raise ToolError(
                "Vision input is unavailable (disabled or rejected by the active model "
                "endpoint); a screenshot cannot be shown. Enable vision "
                "(AGENT_VISION=on, a vision model, or a vision-capable provider) first.")
        detail = (str(detail or "auto")).strip().lower()
        if detail not in ("auto", "high", "low"):
            detail = "auto"
        backend = self.backend
        raw = backend.screenshot_bytes(int(display))
        desc, processed, shot = self._store_shot(
            raw, f"screenshot-display{int(display)}.png", detail, int(display), backend)
        front = ""
        try:
            app = backend.frontmost_app() or ""
        except Exception:
            app = ""
        if app:
            front = f" | frontmost app: {app}"
        header = self._shot_header("take_screenshot", shot, processed) + front
        body = (
            "\nScreenshot shown inline with this result. For clicks/typing, locate the "
            "target in THIS screenshot and use coord_space='rel1000' (x,y in 0-1000 "
            "across the shown image) unless you pass coord_space='points'/'pixels'. "
            "Prefer one batched computer() call for predictable sequences, with "
            "screenshot_after=true so the outcome is visible in the same step."
        )
        return ToolResult(
            header + body,
            meta={"screenshot_id": shot["id"], "display": shot["display"],
                  "native": list(shot["native"]), "logical": list(shot["logical"]),
                  "shown": list(shot["shown"]), "frontmost_app": app},
            images=[desc], capped=True)

    # ------------------------------------------------------------- coordinates
    def _points_to_rel1000(self, px: float, py: float) -> Tuple[int, int]:
        """Convert logical display points back to rel1000 (0-1000) for logging."""
        shot = self.last_screenshot
        if not shot:
            return int(round(px)), int(round(py))
        ox, oy = shot["origin"]
        lw, lh = shot["logical"]
        rx = int(round((px - ox) * 1000.0 / lw)) if lw else int(round(px))
        ry = int(round((py - oy) * 1000.0 / lh)) if lh else int(round(py))
        return max(0, min(1000, rx)), max(0, min(1000, ry))

    _ALLOWED_KEYS_BY_ACTION: Dict[str, frozenset] = {
        "open_app": frozenset({"action", "type", "app", "name", "url", "timeout"}),
        "launch_app": frozenset({"action", "type", "app", "name", "url", "timeout"}),
        "launch": frozenset({"action", "type", "app", "name", "url", "timeout"}),
        "focus_app": frozenset({"action", "type", "app", "name", "timeout"}),
        "focus": frozenset({"action", "type", "app", "name", "timeout"}),
        "activate_app": frozenset({"action", "type", "app", "name", "timeout"}),
        "activate": frozenset({"action", "type", "app", "name", "timeout"}),
        "click": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space", "button", "double"}),
        "double_click": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space", "button", "double"}),
        "doubleclick": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space", "button", "double"}),
        "right_click": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space", "button"}),
        "move": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space"}),
        "drag": frozenset({"action", "type", "x", "y", "to_x", "to_y", "x2", "y2", "coordinate", "coord", "coords", "end", "coord_space", "steps"}),
        "scroll": frozenset({"action", "type", "x", "y", "coordinate", "coord", "coords", "coord_space", "dx", "dy", "amount", "delta_x", "delta_y"}),
        "type": frozenset({"action", "type", "text"}),
        "key": frozenset({"action", "type", "key", "keys", "modifiers", "modifier"}),
        "press_key": frozenset({"action", "type", "key", "keys", "modifiers", "modifier"}),
        "hotkey": frozenset({"action", "type", "keys", "key", "hotkey"}),
        "wait": frozenset({"action", "type", "duration", "seconds", "duration_s"}),
    }

    @classmethod
    def _unknown_key_warning(cls, name: str, action: Dict[str, Any]) -> str:
        allowed = cls._ALLOWED_KEYS_BY_ACTION.get(name)
        if not allowed:
            return ""
        extra = sorted(k for k in action.keys() if k not in allowed)
        if not extra:
            return ""
        return f" [warn: ignored unknown key(s): {', '.join(extra)}]"

    def _to_points(self, action: Dict[str, Any], default_space: str) -> Tuple[float, float]:
        shot = self.last_screenshot
        if shot is None:
            raise ToolError("no screenshot yet this session; call take_screenshot first "
                            "so coordinates can be mapped onto the real display")
        raw = action.get("coordinate") or action.get("coord") or action.get("coords")
        if isinstance(raw, (list, tuple)) and len(raw) >= 2:
            x_raw, y_raw = raw[0], raw[1]
        else:
            x_raw, y_raw = action.get("x"), action.get("y")
        if x_raw is None or y_raw is None:
            raise ToolError(f"action '{action.get('action') or action.get('type')}' needs x and y")
        try:
            x, y = float(x_raw), float(y_raw)
        except (TypeError, ValueError) as exc:
            raise ToolError(f"coordinates must be numbers, got x={x_raw!r} y={y_raw!r}") from exc
        space = str(action.get("coord_space") or default_space or "rel1000").strip().lower()
        ox, oy = shot["origin"]
        lw, lh = shot["logical"]
        nw, nh = shot["native"]
        if space == "rel1000":
            if not (0 <= x <= 1000 and 0 <= y <= 1000):
                raise ToolError(f"rel1000 coordinates must be within 0-1000, got ({x:g}, {y:g})")
            return ox + x / 1000.0 * lw, oy + y / 1000.0 * lh
        if space == "points":
            if not (0 <= x <= lw and 0 <= y <= lh):
                raise ToolError(f"points coordinates must be within the display ({lw:g}x{lh:g}), got ({x:g}, {y:g})")
            return ox + x, oy + y
        if space == "pixels":
            if not (0 <= x <= nw and 0 <= y <= nh):
                raise ToolError(f"pixel coordinates must be within the native screenshot ({nw}x{nh}), got ({x:g}, {y:g})")
            return ox + x * lw / float(nw), oy + y * lh / float(nh)
        raise ToolError(f"unknown coord_space '{space}' (use rel1000, points, or pixels)")

    # ------------------------------------------------------------- batched actions
    @staticmethod
    def _parse_actions(raw: Any) -> List[Dict[str, Any]]:
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError) as exc:
                raise ToolError(f"actions must be a JSON array ({exc})") from exc
        if not isinstance(raw, list) or not raw:
            raise ToolError("computer needs a non-empty 'actions' array, e.g. "
                            "[{\"action\":\"click\",\"x\":500,\"y\":500},{\"action\":\"type\",\"text\":\"hi\"}]")
        out: List[Dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                raise ToolError(f"each action must be an object, got {type(item).__name__}")
            out.append(item)
        return out

    @staticmethod
    def _action_name(action: Dict[str, Any]) -> str:
        return str(action.get("action") or action.get("type") or "").strip().lower()

    def _focus_timeout(self, action: Optional[Dict[str, Any]] = None) -> float:
        default_t = float(getattr(self.ctx.cfg, "computer_focus_timeout_s", 5) or 5)
        if action and action.get("timeout") is not None:
            try:
                return max(0.2, min(float(action["timeout"]), 30.0))
            except (TypeError, ValueError) as exc:
                raise ToolError(f"focus timeout must be a number, got {action['timeout']!r}") from exc
        return max(0.2, min(default_t, 30.0))

    def _run_action(self, action: Dict[str, Any], backend: Any, default_space: str) -> str:
        name = self._action_name(action)
        if not name:
            raise ToolError("action needs an 'action' field (open_app/focus_app/click/type/key/hotkey/scroll/move/drag/wait)")
        warn = self._unknown_key_warning(name, action)
        if name in ("open_app", "launch_app", "launch"):
            app = str(action.get("app") or action.get("name") or "").strip()
            if not app:
                raise ToolError("open_app action needs non-empty 'app'")
            url = str(action.get("url") or "").strip()
            timeout_s = self._focus_timeout(action)
            matched, actual = backend.open_app(app, url=url, timeout_s=timeout_s)
            if not matched:
                raise ToolError(
                    f"open_app '{app}' launched but did not gain focus within {timeout_s:.1f}s "
                    f"(frontmost app is '{actual or 'unknown'}')")
            return (f"open_app '{app}'" + (f" url='{url[:40]}'" if url else "")
                    + f" -> frontmost: {actual}" + warn)
        if name in ("focus_app", "focus", "activate_app", "activate"):
            app = str(action.get("app") or action.get("name") or "").strip()
            if not app:
                raise ToolError("focus_app action needs non-empty 'app'")
            timeout_s = self._focus_timeout(action)
            matched, actual = backend.focus_app(app, timeout_s=timeout_s)
            if not matched:
                raise ToolError(
                    f"focus_app '{app}' could not bring app to front within {timeout_s:.1f}s "
                    f"(frontmost app is '{actual or 'unknown'}')")
            return f"focus_app '{app}' -> frontmost: {actual}" + warn
        if name in ("click", "double_click", "right_click", "doubleclick"):
            x, y = self._to_points(action, default_space)
            button = str(action.get("button") or ("right" if name == "right_click" else "left")).lower()
            if button not in ("left", "right"):
                raise ToolError(f"button must be 'left' or 'right', got '{button}'")
            double = name in ("double_click", "doubleclick") or bool(action.get("double"))
            backend.click(x, y, button=button, double=double)
            rx, ry = self._points_to_rel1000(x, y)
            return f"{name} rel({rx},{ry})" + warn
        if name == "move":
            x, y = self._to_points(action, default_space)
            backend.move(x, y)
            rx, ry = self._points_to_rel1000(x, y)
            return f"move rel({rx},{ry})" + warn
        if name == "drag":
            x1, y1 = self._to_points(action, default_space)
            end = dict(action)
            for src, dst in (("to_x", "x"), ("to_y", "y"), ("x2", "x"), ("y2", "y")):
                if action.get(src) is not None:
                    end[dst] = action[src]
            if action.get("end") is not None:
                end["coordinate"] = action["end"]
            x2, y2 = self._to_points(end, str(action.get("coord_space") or default_space))
            backend.drag(x1, y1, x2, y2)
            rx1, ry1 = self._points_to_rel1000(x1, y1)
            rx2, ry2 = self._points_to_rel1000(x2, y2)
            return f"drag rel({rx1},{ry1})->rel({rx2},{ry2})" + warn
        if name == "scroll":
            x, y = self._to_points(action, default_space)
            dy = action.get("dy", action.get("amount", action.get("delta_y", 0)))
            dx = action.get("dx", action.get("delta_x", 0))
            try:
                dx_i, dy_i = int(dx), int(dy)
            except (TypeError, ValueError) as exc:
                raise ToolError(f"scroll dx/dy must be integers, got dx={dx!r} dy={dy!r}") from exc
            if dx_i == 0 and dy_i == 0:
                raise ToolError("scroll needs a non-zero dx and/or dy (dy>0 scrolls down)")
            backend.scroll(x, y, dx=dx_i, dy=dy_i)
            rx, ry = self._points_to_rel1000(x, y)
            return f"scroll rel({rx},{ry}) dx={dx_i} dy={dy_i}" + warn
        if name == "type":
            text = str(action.get("text") or "")
            cap = int(getattr(self.ctx.cfg, "computer_max_type_chars", 5000) or 5000)
            if not text:
                raise ToolError("type action needs non-empty 'text'")
            if len(text) > cap:
                raise ToolError(f"type text is {len(text)} chars, over the {cap}-char cap; split it across actions")
            if isinstance(backend, MacOSBackend):
                key_delay = int(getattr(self.ctx.cfg, "computer_key_delay_ms", 8) or 0)
                paste_thr = int(getattr(self.ctx.cfg, "computer_paste_threshold", 80) or 0)
                backend.type_text(text, key_delay_ms=key_delay, paste_threshold=paste_thr)
            else:
                backend.type_text(text)
            return f"type ({len(text)} chars)" + warn
        if name in ("key", "press_key"):
            key = action.get("key") or action.get("keys")
            if isinstance(key, (list, tuple)):
                if len(key) == 1:
                    backend.press_key(str(key[0]))
                else:
                    backend.hotkey(list(key))
                return f"key {'+'.join(str(k) for k in key)}" + warn
            mods = action.get("modifiers") or action.get("modifier") or ()
            if isinstance(mods, str):
                mods = [mods]
            backend.press_key(str(key or ""), list(mods))
            return f"key {key}" + warn
        if name == "hotkey":
            keys = action.get("keys") or action.get("key") or action.get("hotkey")
            backend.hotkey(keys)
            return f"hotkey {keys}" + warn
        if name == "wait":
            dur = action.get("duration", action.get("seconds", action.get("duration_s", 0.5)))
            try:
                dur_f = float(dur)
            except (TypeError, ValueError) as exc:
                raise ToolError(f"wait duration must be a number, got {dur!r}") from exc
            dur_f = max(0.0, min(dur_f, 15.0))
            time.sleep(dur_f)
            return f"wait {dur_f:.2f}s" + warn
        raise ToolError(f"unknown action '{name}'; supported: open_app, focus_app, click, "
                        "double_click, right_click, move, drag, scroll, type, key, hotkey, wait")

    def computer(self, actions: Any, screenshot_after: bool = True,
                 coord_space: str = "rel1000", display: int = 1,
                 screenshot_id: Optional[str] = None,
                 target_app: Optional[str] = None) -> ToolResult:
        cfg = self.ctx.cfg
        parsed = self._parse_actions(actions)
        max_actions = int(getattr(cfg, "computer_max_actions", 20) or 20)
        if len(parsed) > max_actions:
            raise ToolError(f"{len(parsed)} actions exceeds the per-batch cap of "
                            f"{max_actions}; split into smaller computer() calls")
        if screenshot_id:
            current = (self.last_screenshot or {}).get("id", "")
            if str(screenshot_id) != current:
                raise ToolError(
                    f"screenshot_id {screenshot_id!r} is stale (latest is {current!r}); "
                    "take a fresh screenshot and re-locate the target before acting")
        backend = self.backend
        want_shot = bool(screenshot_after)
        blind_note = ""
        if want_shot and not self._vision_ok():
            want_shot = False
            blind_note = " (vision unavailable: no screenshot will be returned)"
        delay = max(0, int(getattr(cfg, "computer_action_delay_ms", 120) or 0)) / 1000.0
        timeout_s = max(5, int(getattr(cfg, "computer_batch_timeout", 60) or 60))
        abort_on_focus_loss = bool(getattr(cfg, "computer_abort_on_focus_loss", True))
        started = time.monotonic()
        lines: List[str] = []
        failed_at: Optional[int] = None
        fail_msg = ""
        focus_lost = False
        expected_app = str(target_app).strip() if (target_app and str(target_app).strip()) else ""

        # Optional pre-batch focus guard: ensure target_app is frontmost before
        # running any clicks or keystrokes so input cannot leak into another window.
        if expected_app:
            try:
                cur_front = backend.frontmost_app() or ""
            except Exception:
                cur_front = ""
            if not MacOSBackend._app_matches(expected_app, cur_front):
                focus_fn = getattr(backend, "focus_app", None)
                if callable(focus_fn):
                    matched, actual = focus_fn(expected_app, timeout_s=self._focus_timeout())
                    if not matched:
                        failed_at = 0
                        fail_msg = (
                            f"target_app '{expected_app}' could not be focused "
                            f"(frontmost app is '{actual or 'unknown'}')")
                        lines.append(f"0. focus target_app '{expected_app}' FAILED: {fail_msg}")
                    else:
                        lines.append(f"0. focus target_app '{expected_app}' -> frontmost: {actual} ok")
                else:
                    failed_at = 0
                    fail_msg = f"target_app '{expected_app}' does not match frontmost '{cur_front}'"
                    lines.append(f"0. focus target_app '{expected_app}' FAILED: {fail_msg}")

        _POINTER_ACTIONS = frozenset({"click", "double_click", "doubleclick", "right_click", "drag"})
        _APP_SWITCH_ACTIONS = frozenset({"open_app", "launch_app", "launch", "focus_app", "focus", "activate_app", "activate"})

        if failed_at is None:
            for index, action in enumerate(parsed, start=1):
                if time.monotonic() - started > timeout_s:
                    failed_at, fail_msg = index, f"batch timeout after {timeout_s}s"
                    lines.append(f"{index}. TIMEOUT")
                    break
                act_name = self._action_name(action)
                try:
                    label = self._run_action(action, backend, coord_space)
                    lines.append(f"{index}. {label} ok")
                except ToolError as exc:
                    failed_at, fail_msg = index, str(exc)
                    lines.append(f"{index}. {act_name or 'action'} FAILED: {exc}")
                    break
                except Exception as exc:  # a backend hiccup must not crash the agent loop
                    failed_at, fail_msg = index, f"{type(exc).__name__}: {exc}"
                    lines.append(f"{index}. {act_name or 'action'} FAILED: {fail_msg}")
                    break

                # Track explicit app switches inside the batch.
                if act_name in _APP_SWITCH_ACTIONS:
                    switched = str(action.get("app") or action.get("name") or "").strip()
                    if switched:
                        expected_app = switched
                # Mid-batch focus guard: if a click/drag shifted focus away from
                # expected_app, abort remaining actions so keystrokes don't leak.
                elif expected_app and act_name in _POINTER_ACTIONS:
                    try:
                        cur_app = backend.frontmost_app() or ""
                    except Exception:
                        cur_app = ""
                    if cur_app and not MacOSBackend._app_matches(expected_app, cur_app):
                        focus_lost = True
                        fail_msg = (
                            f"focus shifted from '{expected_app}' to '{cur_app}' "
                            f"after action {index}")
                        if abort_on_focus_loss and index < len(parsed):
                            failed_at = index
                            lines.append(f"{index}. FOCUS_LOST: {fail_msg} (aborted remaining actions)")
                            break

                if index < len(parsed) and delay:
                    time.sleep(delay)
        executed = sum(1 for ln in lines if ln.endswith(" ok") and not ln.startswith("0. "))
        elapsed = time.monotonic() - started

        images: List[Dict[str, Any]] = []
        shot_note = ""
        shot_ok = True
        new_shot_id = ""
        if want_shot:
            try:
                raw = backend.screenshot_bytes(int(display))
                detail = str(getattr(cfg, "computer_screenshot_detail", "auto") or "auto")
                desc, processed, shot = self._store_shot(
                    raw, f"screenshot-display{int(display)}.png", detail, int(display), backend)
                images = [desc]
                new_shot_id = shot["id"]
                shot_note = ("\n" + self._shot_header("screenshot_after", shot, processed)
                             + "\nFinal screen shown above (in this result). Continue from "
                               "it; do not re-screenshot unless the next decision needs it.")
            except Exception as exc:
                shot_ok = False
                shot_note = f"\nscreenshot_after FAILED: {exc}"
        front = ""
        try:
            app = backend.frontmost_app() or ""
        except Exception:
            app = ""
        if app:
            front = f" | frontmost app: {app}"
        if expected_app and app and not MacOSBackend._app_matches(expected_app, app):
            focus_lost = True
            if not fail_msg:
                fail_msg = f"expected '{expected_app}' but frontmost app is '{app}'"

        if focus_lost:
            status = "FOCUS_LOST"
            ok_flag = False
        elif failed_at is None and shot_ok:
            status = "ok"
            ok_flag = True
        else:
            status = "FAILED"
            ok_flag = False
        header = (f"[computer {status} | executed {executed}/{len(parsed)} action(s) "
                  f"in {elapsed:.2f}s{front}{blind_note}]")
        if focus_lost:
            header += f" expected '{expected_app}': {fail_msg}"
        elif failed_at is not None:
            header += f" stopped at action {failed_at}: {fail_msg}"
        text = header + "\n" + "\n".join(lines) + shot_note
        meta: Dict[str, Any] = {"actions_executed": executed, "actions_total": len(parsed),
                                "failed_action": failed_at, "frontmost_app": app,
                                "focus_lost": focus_lost}
        if new_shot_id:
            meta["screenshot_id"] = new_shot_id
        return ToolResult(text, ok=ok_flag, meta=meta,
                          images=images, capped=bool(images))

    def status(self) -> Dict[str, Any]:
        """Cheap health snapshot for the CLI ``/computer`` command (no screenshot)."""
        try:
            backend = self.backend
            ok, hint = backend.check() if hasattr(backend, "check") else (True, getattr(backend, "name", "custom"))
        except Exception as exc:
            ok, hint = False, str(exc)
        return {"enabled": bool(getattr(self.ctx.cfg, "computer_enabled", False)),
                "backend_ok": ok, "hint": hint, "last_screenshot": self.last_screenshot}
