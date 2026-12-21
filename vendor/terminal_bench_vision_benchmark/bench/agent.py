"""Harbor-native agent wrapping the real ``context_agent`` (SUT).

The agent runs on the host; its ``bash``/file tools are delegated into the
Terminal-Bench task container (Harbor owns image, verifier and timeouts).
``view_image`` keeps the agent's real handler (the downloaded image is shown
to the model) so false vision triggers are genuine; every call is counted.

Metrics written to the trial logs dir:
- ``tool_trace.jsonl`` — one line per tool call (incremental, survives kills)
- ``tb_metrics.json`` — vision counts, screenshot-bash counts, steps, duration
"""
from __future__ import annotations

import asyncio
import json
import os
import posixpath
import re
import shlex
import time
from pathlib import Path
from typing import Any, Optional

from harbor.agents.base import BaseAgent
from harbor.agents.capabilities import AgentCapabilities
from harbor.models.agent.context import AgentContext

from . import REPO_DIR  # noqa: F401  (ensures Experiments on sys.path + .env loaded)

from context_agent import Config, IntelligentAgent
from context_agent.tools.result import ToolResult

SCREENSHOT_BASH_RE = re.compile(
    r"(scrot|xwd\b|maim\b|gnome-screenshot|spectacle\b|import\s+-window|"
    r"ImageGrab|pyautogui\.screenshot|screenshot\s*\(|grim\s|flameshot)",
    re.I,
)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MAX_TEXT_CHARS = 12000


class _BudgetDone(Exception):
    """Raised inside a tool handler when the agent time budget is spent."""


def _cap(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: limit - 200] + "\n...[truncated by TB harness]"


class ContextAgentTB(BaseAgent):
    capabilities = AgentCapabilities(base_url=True)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._opts: dict[str, Any] = {}
        # NOTE: harbor special-cases the literal "base_url" option (requires a
        # MODEL_CONNECTION declaration); our endpoint kwarg is named llm_base_url.
        for key in ("provider", "model", "llm_base_url", "api_key_env",
                    "num_ctx", "num_predict", "temperature", "timeout",
                    "max_steps", "agent_timeout_sec"):
            if key in kwargs:
                self._opts[key] = kwargs.pop(key)
        super().__init__(*args, **kwargs)
        self._workdir: str = "/app"

    @staticmethod
    def name() -> str:
        return "context-agent-tb"

    def version(self) -> str:
        return "1.0.0"

    async def setup(self, environment: Any) -> None:
        try:
            result = await environment.exec("pwd")
            out = (getattr(result, "stdout", "") or "").strip().splitlines()
            if out:
                self._workdir = out[-1].strip() or self._workdir
        except Exception:
            pass

    # -- container plumbing -------------------------------------------------

    def _cpath(self, path: Any) -> str:
        p = str(path or ".").strip() or "."
        if p.startswith("/"):
            return posixpath.normpath(p)
        return posixpath.normpath(posixpath.join(self._workdir, p))

    async def run(
        self,
        instruction: str,
        environment: Any,
        context: AgentContext,
    ) -> None:
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        deadline_sec = float(self._opts.get("agent_timeout_sec") or 900)
        trace_path = Path(self.logs_dir) / "tool_trace.jsonl"
        counters = {"vision_calls": 0, "screenshot_bash_calls": 0, "tool_calls": 0}

        def bridge(coro: Any, timeout: float = 600.0) -> Any:
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
            return fut.result(timeout=timeout)

        def exec_cmd(command: str, cwd: Optional[str] = None,
                     timeout_sec: int = 300, env: Optional[dict] = None) -> Any:
            coro = environment.exec(command, cwd=cwd, env=env,
                                    timeout_sec=int(timeout_sec))
            return bridge(coro, timeout=timeout_sec + 60)

        def record(tool: str, args: dict, ok: bool, head: str) -> None:
            counters["tool_calls"] += 1
            entry = {
                "t": round(time.monotonic() - started, 1),
                "tool": tool,
                "args": {k: str(v)[:300] for k, v in args.items()},
                "ok": bool(ok),
                "result_head": (head or "")[:400],
            }
            try:
                with trace_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except Exception:
                pass
            # Incremental metrics snapshot: survives a Harbor timeout kill.
            try:
                (Path(self.logs_dir) / "tb_metrics.json").write_text(json.dumps({
                    "finish": "running",
                    "duration_sec": round(time.monotonic() - started, 1),
                    "vision_calls": counters["vision_calls"],
                    "screenshot_bash_calls": counters["screenshot_bash_calls"],
                    "tool_calls": counters["tool_calls"],
                }, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass

        def check_budget() -> None:
            if time.monotonic() - started > deadline_sec:
                raise _BudgetDone(f"agent exceeded {deadline_sec:.0f}s budget")

        def traced(tool: str, fn: Any) -> Any:
            def wrapper(**kwargs: Any) -> ToolResult:
                check_budget()
                result = fn(**kwargs)
                record(tool, kwargs, bool(getattr(result, "ok", True)),
                       str(getattr(result, "text", "")))
                return result
            return wrapper

        def download(container_path: str) -> Optional[Path]:
            local = Path(self.logs_dir) / "dl" / f"{counters['tool_calls']}_{Path(container_path).name}"
            local.parent.mkdir(parents=True, exist_ok=True)
            try:
                bridge(environment.download_file(container_path, local))
                return local if local.is_file() else None
            except Exception:
                return None

        def upload(local: Path, container_path: str) -> bool:
            parent = posixpath.dirname(container_path)
            if parent:
                exec_cmd(f"mkdir -p {shlex.quote(parent)}")
            try:
                bridge(environment.upload_file(local, container_path))
                return True
            except Exception:
                return False

        def read_local(local: Path) -> str:
            try:
                return local.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:  # pragma: no cover
                return f"[read error: {exc}]"

        # -- delegated handlers ---------------------------------------------

        def _bash(command: str = "", cwd: str = ".", timeout: Any = 300, **_kw: Any) -> ToolResult:
            cmd = str(command or "")
            if SCREENSHOT_BASH_RE.search(cmd):
                counters["screenshot_bash_calls"] += 1
            to = max(5, min(int(timeout or 300), 300))
            result = exec_cmd(cmd, cwd=self._cpath(cwd) if str(cwd) != "." else self._workdir,
                              timeout_sec=to)
            out = (getattr(result, "stdout", "") or "") + (getattr(result, "stderr", "") or "")
            rc = getattr(result, "return_code", None)
            text = _cap(out.strip() or "(no output)")
            return ToolResult(f"[exit {rc}]\n{text}" if rc else text,
                              ok=(rc == 0), meta={"return_code": rc})

        def _read_file(path: str = "", offset: int = 1, limit: Any = None,
                       start_char: int = 0, **_kw: Any) -> ToolResult:
            cpath = self._cpath(path)
            if Path(cpath).suffix.lower() in IMAGE_SUFFIXES:
                return ToolResult(f"'{path}' is an image; use view_image(path='{path}')", ok=False)
            local = download(cpath)
            if local is None:
                return ToolResult(f"cannot read '{path}' in container (missing?)", ok=False)
            lines = read_local(local).splitlines()
            page = max(1, int(limit or 450))
            start = max(1, int(offset or 1))
            chunk = lines[start - 1:start - 1 + page]
            numbered = "\n".join(f"{start + i}: {ln}" for i, ln in enumerate(chunk))
            header = (f"[read_file {path} | lines {start}-{start + len(chunk) - 1} "
                      f"of {len(lines)}" + (f" | next: offset={start + len(chunk)}" if start - 1 + page < len(lines) else "") + "]")
            return ToolResult(_cap(header + "\n" + (numbered or "(empty file)")), ok=True,
                              meta={"path": cpath}, capped=True)

        def _write_file(path: str = "", content: str = "", overwrite: bool = False, **_kw: Any) -> ToolResult:
            cpath = self._cpath(path)
            existed = exec_cmd(f"test -f {shlex.quote(cpath)} && echo yes || echo no")
            was = "yes" in (getattr(existed, "stdout", "") or "")
            tmp = Path(self.logs_dir) / "dl" / f"up_{counters['tool_calls']}_{Path(cpath).name}"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(str(content or ""), encoding="utf-8")
            if not upload(tmp, cpath):
                return ToolResult(f"failed to write '{path}' in container", ok=False)
            return ToolResult(f"{'Overwrote' if was else 'Created'} {path} ({len(str(content or ''))} chars).",
                              ok=True, meta={"path": cpath})

        def _edit_file(path: str = "", old_content: str = "", new_content: str = "",
                       replace_all: bool = False, **_kw: Any) -> ToolResult:
            cpath = self._cpath(path)
            local = download(cpath)
            if local is None:
                return ToolResult(f"cannot read '{path}' in container (missing?)", ok=False)
            text = read_local(local)
            old = str(old_content or "")
            if old not in text:
                return ToolResult(f"old_content not found in '{path}'", ok=False)
            count = text.count(old)
            if count > 1 and not replace_all:
                return ToolResult(f"old_content occurs {count} times in '{path}'; "
                                  "make it unique or set replace_all=true", ok=False)
            new_text = text.replace(old, str(new_content or ""))
            tmp = Path(self.logs_dir) / "dl" / f"ed_{counters['tool_calls']}_{Path(cpath).name}"
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(new_text, encoding="utf-8")
            if not upload(tmp, cpath):
                return ToolResult(f"failed to write '{path}' in container", ok=False)
            return ToolResult(f"Edited {path} (replaced {count if replace_all else 1} occurrence(s)).",
                              ok=True, meta={"path": cpath})

        def _list_files(directory: str = ".", max_depth: Any = 2, max_entries: Any = 150, **_kw: Any) -> ToolResult:
            cpath = self._cpath(directory)
            depth = max(1, int(max_depth or 2))
            entries = max(1, int(max_entries or 150))
            cmd = (f"find {shlex.quote(cpath)} -maxdepth {depth} "
                   "-not -path '*/.git/*' -not -path '*/node_modules/*' "
                   "-not -path '*/__pycache__/*' -not -path '*/.venv/*' | head -n "
                   f"{entries + 1}")
            result = exec_cmd(cmd)
            out = (getattr(result, "stdout", "") or "").strip()
            return ToolResult(_cap(out or "(empty directory)"), ok=True)

        def _search_files(pattern: str = "", directory: str = ".", max_results: Any = 50, **_kw: Any) -> ToolResult:
            cpath = self._cpath(directory)
            code = (
                "import os,re,sys\n"
                "pat=re.compile(os.environ['TB_PATTERN'])\n"
                "root=os.environ['TB_ROOT']\n"
                "n=int(os.environ.get('TB_MAX','50'))\n"
                "hits=[]\n"
                "for dp,ds,fs in os.walk(root):\n"
                " ds[:]=[d for d in ds if d not in ('.git','node_modules','__pycache__','.venv')]\n"
                " for f in fs:\n"
                "  if pat.search(f): hits.append(os.path.join(dp,f))\n"
                "print('\\n'.join(hits[:n]))\n"
            )
            env = {"TB_PATTERN": str(pattern or ""), "TB_ROOT": cpath,
                   "TB_MAX": str(int(max_results or 50))}
            result = exec_cmd(f"python3 -c {shlex.quote(code)}", env=env)
            out = (getattr(result, "stdout", "") or "").strip()
            return ToolResult(_cap(out or "(no matches)"), ok=True)

        def _search_text(pattern: str = "", path: str = ".", max_results: Any = 30,
                         context_lines: Any = 0, ignore_case: bool = True, **_kw: Any) -> ToolResult:
            cpath = self._cpath(path)
            flags = "-rnI"
            if ignore_case:
                flags += "i"
            ctx = max(0, min(int(context_lines or 0), 3))
            if ctx:
                flags += f" -C {ctx}"
            n = max(1, int(max_results or 30))
            cmd = f"grep {flags} -E -e {shlex.quote(str(pattern or ''))} {shlex.quote(cpath)} | head -n {n}"
            result = exec_cmd(cmd)
            out = (getattr(result, "stdout", "") or "").strip()
            return ToolResult(_cap(out or "(no matches)"), ok=True)

        # -- agent construction ----------------------------------------------

        home = Path(self.logs_dir) / "agent_home"
        home.mkdir(parents=True, exist_ok=True)
        model = str(self._opts.get("model") or self.model_name
                    or "nvidia/nemotron-3.5-super-vl-120b-a12b")
        api_key_env = str(self._opts.get("api_key_env") or "NVIDIA_API_KEY")
        cfg = Config(
            home=str(home),
            provider=str(self._opts.get("provider") or "nvidia"),
            model=model,
            base_url=self._opts.get("llm_base_url") or getattr(self, "_base_url", None)
                     or "https://integrate.api.nvidia.com/v1",
            api_key=(os.environ.get(api_key_env) or "").strip() or None,
            num_ctx=int(self._opts.get("num_ctx") or 131072),
            num_predict=int(self._opts.get("num_predict") or 8192),
            temperature=float(self._opts.get("temperature") or 0.0),
            request_timeout=float(self._opts.get("timeout") or 300),
            max_steps_per_turn=int(self._opts.get("max_steps") or 60),
            raise_on_llm_error=True,
            verbose=False,
            show_tools=False,
            show_context=False,
        )
        cfg._explicit.add("model")
        agent = IntelligentAgent(cfg)
        original_handlers = dict(agent.tools._handlers)

        def _view_image(path: str = "", detail: str = "auto", x: int = 0, y: int = 0,
                        w: int = 0, h: int = 0, **_kw: Any) -> ToolResult:
            counters["vision_calls"] += 1
            cpath = self._cpath(path)
            local = download(cpath)
            if local is None:
                return ToolResult(f"cannot view '{path}': not found in container", ok=False)
            rel_dir = home / "tb_images"
            rel_dir.mkdir(parents=True, exist_ok=True)
            dest = rel_dir / local.name
            dest.write_bytes(local.read_bytes())
            original = original_handlers.get("view_image")
            if original is None:
                return ToolResult(f"image {path} downloaded but no vision handler registered", ok=False)
            try:
                return original(path=f"tb_images/{dest.name}", detail=str(detail or "auto"),
                                x=int(x or 0), y=int(y or 0), w=int(w or 0), h=int(h or 0))
            except Exception as exc:
                return ToolResult(f"view_image failed for '{path}': {exc}", ok=False)

        def _disabled(name: str) -> Any:
            def handler(**_kw: Any) -> ToolResult:
                return ToolResult(f"tool '{name}' is disabled in the Terminal-Bench harness; "
                                  "work with the container filesystem via bash/read_file/write_file.", ok=False)
            return handler

        agent.tools._handlers.update({
            "bash": traced("bash", _bash),
            "read_file": traced("read_file", _read_file),
            "write_file": traced("write_file", _write_file),
            "edit_file": traced("edit_file", _edit_file),
            "list_files": traced("list_files", _list_files),
            "search_files": traced("search_files", _search_files),
            "search_text": traced("search_text", _search_text),
            "view_image": traced("view_image", _view_image),
            "web_search": _disabled("web_search"),
            "fetch_url": _disabled("fetch_url"),
        })

        prompt = (
            instruction
            + f"\n\n[Environment note: your tools operate inside the task container; "
              f"working directory is {self._workdir}. Relative paths resolve there. "
              f"Complete the task in the filesystem.]"
        )
        finish = "returned"
        reply = ""
        try:
            reply = await asyncio.to_thread(agent.process_query, prompt)
        except _BudgetDone as exc:
            finish = f"budget_done: {exc}"
        except Exception as exc:  # agent raised (raise_on_llm_error) etc.
            finish = f"agent_error: {type(exc).__name__}: {exc}"[:300]

        stats = agent.last_stats or {}
        metrics = {
            "finish": finish,
            "duration_sec": round(time.monotonic() - started, 1),
            "vision_calls": counters["vision_calls"],
            "screenshot_bash_calls": counters["screenshot_bash_calls"],
            "tool_calls": counters["tool_calls"],
            "model": model,
            "steps": int(stats.get("agent_steps") or 0),
            "prompt_tokens": int(stats.get("prompt_tokens") or 0),
            "output_tokens": int(stats.get("output_tokens") or 0),
            "reply_head": str(reply or "")[:500],
            "agent_error": getattr(agent, "last_error", None),
        }
        try:
            (Path(self.logs_dir) / "tb_metrics.json").write_text(
                json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        try:
            context.n_input_tokens = metrics["prompt_tokens"] or context.n_input_tokens
            context.n_output_tokens = metrics["output_tokens"] or context.n_output_tokens
        except Exception:
            pass
