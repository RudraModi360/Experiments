"""FastAPI app: REST + SSE endpoints and the static SPA mount."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .runtime import AgentRuntime

_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class ChatRequest(BaseModel):
    message: str
    replace_last: bool = False
    # Vision attachments: [{"name": "photo.png", "data_base64": "..."}].
    # Decoded to bytes here; the agent ingests/validates/processes them.
    images: Optional[list] = None


class ChatEditRequest(BaseModel):
    turn_index: int
    message: str


class VersionRequest(BaseModel):
    turn_index: int
    version_index: int


class RenameRequest(BaseModel):
    title: str


class SettingsRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    endpoint: Optional[str] = None
    api_key: Optional[str] = None
    reasoning_effort: Optional[str] = None  # "", "low", "medium", "high"
    # Separate vision-capable model for image turns ("" = auto/default).
    vision_model: Optional[str] = None


def _sse(event: Dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


def pillow_available() -> bool:
    """True when the *server's* interpreter can import Pillow.

    The web server may run under a different interpreter than the dev venv;
    image attachments are only accepted when this server process itself has
    Pillow, otherwise the agent pipeline would crash mid-turn with an opaque
    "Internal error (RuntimeError): Pillow is required...".
    """
    import importlib.util

    try:
        return importlib.util.find_spec("PIL") is not None
    except (ImportError, ValueError):
        return False


def _decode_images(raw: Optional[list]) -> list:
    """Validate + base64-decode the chat request's image attachments.

    Each item is ``{"name": str, "data_base64": str}``. Returns the list in
    the shape ``agent.process_query(images=...)`` expects:
    ``[{"name": ..., "data": bytes}, ...]``. Raises HTTP 400 on malformed
    payloads; size/format validation happens later in the agent.
    """
    import base64
    import binascii

    if not raw:
        return []
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="images must be a list")
    out = []
    for item in raw:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="each image must be an object")
        name = str(item.get("name") or "image")
        b64 = item.get("data_base64") or ""
        if not b64:
            raise HTTPException(status_code=400, detail=f"image {name}: missing data_base64")
        # Tolerate data-URL prefixes from the browser (FileReader.readAsDataURL).
        if "," in b64 and b64.strip().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            data = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail=f"image {name}: invalid base64")
        if not data:
            raise HTTPException(status_code=400, detail=f"image {name}: empty payload")
        out.append({"name": name, "data": data})
    return out


def create_app(runtime: Optional[AgentRuntime] = None) -> FastAPI:
    rt = runtime or AgentRuntime()
    app = FastAPI(title="Context Agent Web", docs_url="/api/docs", openapi_url="/api/openapi.json")

    # ------------------------------------------------------------------ health / config
    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "busy": rt.busy, **rt.public_config()}

    @app.get("/api/config")
    def get_config() -> Dict[str, Any]:
        return rt.public_config()

    @app.get("/api/telemetry")
    def get_telemetry() -> Dict[str, Any]:
        # Context-usage ring + tok/s readout for the top bar.
        return rt.telemetry()

    # ------------------------------------------------------------------ sessions
    @app.get("/api/sessions")
    def sessions() -> Dict[str, Any]:
        return {"sessions": rt.list_sessions(), "active": rt.agent.store.sid}

    @app.post("/api/sessions")
    def create_session() -> Dict[str, Any]:
        return rt.new_session()

    @app.post("/api/sessions/{sid}/open")
    def open_session(sid: str) -> Dict[str, Any]:
        try:
            return rt.open_session(sid)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"no such session: {sid}")

    @app.delete("/api/sessions/{sid}")
    def delete_session(sid: str) -> Dict[str, Any]:
        try:
            return rt.delete_session(sid)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"no such session: {sid}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.patch("/api/sessions/{sid}")
    def rename_session(sid: str, body: RenameRequest) -> Dict[str, Any]:
        try:
            return rt.rename_session(sid, body.title)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"no such session: {sid}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/sessions/{sid}/version")
    def switch_version(sid: str, body: VersionRequest) -> Dict[str, Any]:
        if rt.busy:
            raise HTTPException(status_code=409, detail="agent is busy with another turn")
        try:
            return rt.switch_version(sid, body.turn_index, body.version_index)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409 if "busy" in str(exc) else 400,
                                detail=str(exc))

    @app.get("/api/sessions/{sid}/messages")
    def session_messages(sid: str) -> Dict[str, Any]:
        try:
            msgs = rt.session_messages(sid)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"no such session: {sid}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        # Additive plan snapshot: the UI shows the plan panel on replay only
        # when it still has unfinished milestones. Never breaks message replay.
        try:
            plan = rt.session_plan(sid)
        except Exception:
            plan = {"plan": "", "milestones": []}
        return {"sid": sid, "messages": msgs, "plan": plan}

    # ------------------------------------------------------------------ chat (SSE)
    @app.post("/api/chat")
    def chat(body: ChatRequest) -> StreamingResponse:
        text = (body.message or "").strip()
        images = _decode_images(body.images)  # raises 400 on bad payloads
        if not text and not images:
            raise HTTPException(status_code=400, detail="empty message")
        if images and not pillow_available():
            # Fail fast with a clear message instead of letting the agent
            # pipeline crash mid-turn with "Internal error (RuntimeError)".
            raise HTTPException(
                status_code=400,
                detail=(
                    "Image attachments need Pillow, which is not installed in "
                    "the server's Python environment. Install it with "
                    "`pip install pillow` and restart the web server, or send "
                    "a text-only message."
                ),
            )
        # A prompt sent right after Stop must wait for the cancelled turn's
        # worker to release the busy flag instead of getting a 409.
        if rt.busy:
            rt.wait_for_idle()
        if rt.busy:
            raise HTTPException(status_code=409, detail="agent is busy with another turn")

        def stream():
            result = rt.chat(text, replace_last=bool(body.replace_last), images=images)
            if not result.get("started"):
                yield _sse({"type": "error", "message": result.get("error") or "could not start turn"})
                return
            yield _sse({"type": "start"})
            for event in rt.events():
                yield _sse(event)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                     "Connection": "keep-alive"},
        )

    @app.post("/api/chat/edit")
    def chat_edit(body: ChatEditRequest) -> StreamingResponse:
        text = (body.message or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="empty message")
        # Same just-stopped handoff as /api/chat.
        if rt.busy:
            rt.wait_for_idle()
        if rt.busy:
            raise HTTPException(status_code=409, detail="agent is busy with another turn")

        def stream():
            result = rt.chat_edit(body.turn_index, text)
            if not result.get("started"):
                yield _sse({"type": "error", "message": result.get("error") or "edit failed"})
                return
            yield _sse({"type": "start"})
            for event in rt.events():
                yield _sse(event)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                     "Connection": "keep-alive"},
        )

    @app.post("/api/chat/stop")
    def stop_chat() -> Dict[str, Any]:
        return rt.stop()

    # ------------------------------------------------------------------ settings
    @app.post("/api/settings")
    def save_settings(body: SettingsRequest) -> Dict[str, Any]:
        payload = body.model_dump(exclude_none=True)
        try:
            return rt.apply_settings(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}")

    @app.post("/api/settings/test")
    def test_settings(body: SettingsRequest) -> JSONResponse:
        payload = body.model_dump(exclude_none=True)
        result = rt.test_connection(payload)
        return JSONResponse(result, status_code=200 if result.get("ok") else 400)

    # ------------------------------------------------------------------ static SPA
    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(
            os.path.join(_STATIC_DIR, "index.html"),
            headers={"Cache-Control": "no-cache"},
        )

    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

    # Never let the browser cache the SPA shell or assets: stale JS was the
    # source of "still seeing mojibake" reports after fixes shipped.
    @app.middleware("http")
    async def no_cache_static(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    return app