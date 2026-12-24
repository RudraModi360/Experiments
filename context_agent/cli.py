"""Command-line entry point for the modular Intelligent Agent."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

if __package__ in (None, ""):  # allow: python3 context_agent/cli.py
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from context_agent.cli import main as _main
    _main()
    raise SystemExit

from .agent import IntelligentAgent
from .config import Config
from .llm.errors import LLMError
from .llm.streaming import LiveTokenMeter, StreamPrinter
from .utilities.formatting import dim, format_stats, format_tool_stats, hint
from .tui import TurnRenderer, capture_stdout, make_prompt_session, tui_available

HELP = """Commands
  /help                 show this help
  /attach <path...>     attach image(s) to your next message (/attach clear = drop them)
  /model [NAME]         show the model, or switch to NAME
  /provider [NAME]      show the provider, or switch (mirai/uzu, ollama, llama-cpp, google, nvidia)
  /provider NAME:MODEL  switch provider and model in one step (e.g. /provider nvidia:poolside/laguna-xs-2.1)
  /sessions             list previous sessions grouped by day
  /resume <id|#>        resume a previous session (see /sessions)
  /new                  start a fresh session (/clear, /reset)
  /compact              force context compaction now
  /context              show token usage and context breakdown
  /state                show working memory and ledger
  /stats                show the last turn's telemetry
  /ctx [SIZE]           show the window, or resize it (16k, 32k, 131072, 1m)
  /computer             show live-desktop (computer use) status; enable at launch with --computer
  /quit                 exit (/exit)
"""


def _make_printer(agent: IntelligentAgent, no_stream: bool):
    """Create a stream printer wired to the live telemetry line (TTY only)."""
    if no_stream:
        return None, None
    meter = LiveTokenMeter()
    return StreamPrinter(meter=meter), meter


def _ask(agent: IntelligentAgent, text: str, printer: StreamPrinter | None,
         meter: LiveTokenMeter | None, images: Optional[List[str]] = None) -> str:
    if meter:
        meter.begin()
    answer = agent.process_query(
        text,
        on_token=printer.feed if printer else None,
        on_reply=meter.reset if meter else None,
        on_stats=meter.on_stats if meter else None,
        images=images or None,
    )
    if printer:
        printer.finish()
    if meter:
        meter.finish()
    return answer


def _ask_tui(agent: IntelligentAgent, text: str, renderer: TurnRenderer,
             images: Optional[List[str]] = None, no_stream: bool = False) -> str:
    """Run one turn inside the Rich live region (interactive TTY only).

    Streamed tokens, tool blocks and trace lines all render through
    ``renderer``; stray ``print()`` calls from agent/LLM code are captured
    by ``capture_stdout`` and shown as dim lines instead of corrupting the
    live region. The plain path keeps its old behaviour for pipes/--query.
    """
    printer = None if no_stream else StreamPrinter(write=renderer.feed)
    renderer.begin()
    renderer.start_live()
    try:
        with capture_stdout(renderer):
            answer = agent.process_query(
                text,
                on_token=printer.feed if printer else None,
                on_reply=renderer.on_reply,
                on_stats=renderer.on_stats,
                on_reasoning=renderer.on_reasoning,
                on_tool_start=renderer.on_tool_start,
                on_tool_done=renderer.on_tool_done,
                images=images or None,
            )
        if printer:
            printer.finish()
    finally:
        renderer.stop_live()
    if no_stream or not renderer.saw_text:
        renderer.print_final(answer)
    return answer


def _show_stats(agent: IntelligentAgent) -> None:
    """Print token counts and generation speed when the backend reports them."""
    line = format_stats(agent.last_stats)
    if line:
        print(hint(line))


def _show_tools(agent: IntelligentAgent) -> None:
    """Print the per-turn tool summary (calls / ok / failed / blocked)."""
    line = format_tool_stats(agent.tool_stats)
    if line:
        print(line)


def _show(agent: IntelligentAgent, answer: str, printer: StreamPrinter | None) -> None:
    """Print a reply without duplicating text that was already streamed."""
    streamed = bool(agent.last_streamed and printer and printer.visible)
    if streamed:
        if not (printer.text.endswith("\n") if printer else False):
            print()
        _show_tools(agent)
        _show_stats(agent)
        print()
        return
    if printer and printer.visible:
        print()
    print("\n" + "=" * 60 + "\n" + answer + "\n" + "=" * 60)
    _show_tools(agent)
    _show_stats(agent)


def _day_label(day: date) -> str:
    today = date.today()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return day.strftime("%A, %d %b %Y")


def _print_sessions(sessions: List[Dict[str, Any]]) -> None:
    if not sessions:
        print("No saved sessions yet.")
        return
    print("Previous sessions:")
    day = None
    for index, item in enumerate(sessions, 1):
        label = _day_label(item["started"].date())
        if label != day:
            day = label
            print(f"\n  {hint(label)}")
        when = item["started"].strftime("%H:%M:%S")
        preview = item["preview"] or "(empty)"
        model = f" [{item['model']}]" if item.get("model") else ""
        print(f"  {index:2d}. {when}  {item['sid'][-4:]}{dim(model)}  "
              f"{item['messages']:3d} msg  {preview}")
    print("\nResume with  /resume <number>  or  /resume <session-id>")


def _setup_readline() -> None:
    """Enable Tab completion for slash commands (a lightweight palette)."""
    try:
        import readline
    except ImportError:
        return
    commands = ["/help", "/model", "/provider", "/sessions", "/resume", "/new",
                "/compact", "/context", "/state", "/stats", "/ctx", "/computer", "/quit"]

    def completer(text: str, state: int) -> Optional[str]:
        if not text.startswith("/"):
            return None
        matches = [cmd for cmd in commands if cmd.startswith(text)]
        return matches[state] if state < len(matches) else None

    readline.set_completer(completer)
    try:
        if "libedit" in (getattr(readline, "__doc__", "") or ""):
            readline.parse_and_bind("bind ^I rl_complete")
        else:
            readline.parse_and_bind("tab: complete")
    except Exception:
        pass


def _find_session(sessions: List[Dict[str, Any]], wanted: str) -> Optional[str]:
    wanted = wanted.strip()
    if not wanted:
        return None
    if wanted.isdigit():
        index = int(wanted)
        if 1 <= index <= len(sessions):
            return sessions[index - 1]["sid"]
        return None
    for item in sessions:
        if item["sid"] == wanted:
            return item["sid"]
    matches = [item["sid"] for item in sessions if item["sid"].endswith(wanted)
               or item["sid"].endswith("-" + wanted)]
    return matches[0] if len(matches) == 1 else None


def _handle_command(agent: IntelligentAgent, text: str,
                    sessions: List[Dict[str, Any]]) -> Tuple[bool, bool]:
    """Handle CLI-level slash commands.

    Returns ``(handled, should_exit)``.  Context commands (/new, /compact,
    /state, /context) fall through to the agent.
    """
    cmd, _, arg = text.partition(" ")
    cmd = cmd.lower()
    arg = arg.strip()

    if cmd in ("/quit", "/exit"):
        return True, True
    if cmd == "/help":
        print(HELP)
        return True, False
    if cmd == "/model":
        if not arg:
            print(f"model={agent.cfg.model}  (use /model NAME to switch)")
            return True, False
        try:
            print(agent.switch_model(arg))
        except LLMError as exc:
            print(f"Could not switch model: {exc}")
        return True, False
    if cmd == "/provider":
        if not arg:
            print(f"provider={agent.cfg.provider}  (use /provider NAME[:MODEL] to switch)")
            return True, False
        # Same syntax the eval harness uses for its serving chain: NAME[:MODEL]
        provider, _, model = arg.partition(":")
        try:
            print(agent.switch_provider(provider, model or None))
        except LLMError as exc:
            print(f"Could not switch provider: {exc}")
        return True, False
    if cmd in ("/sessions", "/ls"):
        sessions[:] = agent.store.list_sessions()
        _print_sessions(sessions)
        return True, False
    if cmd in ("/resume", "/open"):
        if not arg:
            print("Usage: /resume <number|session-id>   (list them with /sessions)")
            return True, False
        if not sessions:
            sessions[:] = agent.store.list_sessions()
        sid = _find_session(sessions, arg)
        if not sid:
            print(f"No unique session matches '{arg}'. Run /sessions first.")
            return True, False
        print(agent.resume_session(sid))
        return True, False
    if cmd == "/stats":
        _show_tools(agent)
        line = format_stats(agent.last_stats)
        print(line or "No telemetry yet this session.")
        return True, False
    if cmd == "/computer":
        tools = getattr(agent, "tools", None)
        computer = getattr(tools, "computer", None)
        try:
            status = computer.status() if computer is not None else {}
        except Exception as exc:  # status must never crash the REPL
            status = {"enabled": bool(getattr(agent.cfg, "computer_enabled", False)),
                      "backend_ok": False, "hint": str(exc)}
        enabled = "on" if status.get("enabled") else "off"
        ok = "ok" if status.get("backend_ok") else "NOT ready"
        lines = [f"computer: {enabled} (backend {ok})",
                 f"  {status.get('hint') or ''}".rstrip()]
        last = status.get("last_screenshot") or {}
        if last:
            lines.append(
                f"  last screenshot: id={last.get('id')} shown={last.get('shown')} "
                f"native={last.get('native')} logical={last.get('logical')}")
        if not status.get("enabled"):
            lines.append("  enable with: --computer (or AGENT_COMPUTER=1), then restart; "
                         "also needs vision on (AGENT_VISION=on or a vision provider/model)")
        print("\n".join(lines))
        return True, False
    if cmd == "/ctx":
        if not arg:
            lim = agent.ctx.limits()
            print(f"num_ctx={agent.cfg.num_ctx}  num_predict={agent.cfg.num_predict}  "
                  f"usable={lim.prompt_limit}  trigger={lim.trigger}  "
                  f"max_tool_chars={agent.cfg.max_tool_chars}")
            return True, False
        print(agent.set_context_window(arg))
        return True, False
    return False, False


def _banner(cfg: Config, agent: IntelligentAgent, renderer: Optional[TurnRenderer] = None) -> None:
    provider_detail = f" provider={cfg.provider}"
    if cfg.provider == "llama-cpp":
        provider_detail += f" endpoint={cfg.base_url or 'http://127.0.0.1:8080/v1'}"
    elif cfg.provider == "google":
        provider_detail += f" endpoint={cfg.base_url or 'Google AI Studio'}"
    elif cfg.provider == "nvidia":
        provider_detail += f" endpoint={cfg.base_url or 'https://integrate.api.nvidia.com/v1'}"
    lines = [
        "Intelligent Agent v2 - type /help for commands, /quit to exit.",
        f"model={cfg.model} num_ctx={cfg.num_ctx} num_predict={cfg.num_predict}"
        f"{provider_detail} session={agent.store.sid}"
        f" computer={'on' if getattr(cfg, 'computer_enabled', False) else 'off'}",
        "Enter submits · Esc+Enter = new line · Ctrl-C cancels the line · Ctrl-D exits",
    ]
    if renderer is not None:
        from rich.panel import Panel
        from rich.text import Text

        renderer.console.print(Panel(Text("\n".join(lines)), title="Intelligent Agent v2",
                                     border_style="cyan", expand=False))
        return
    print("\n".join(lines[:2]))
    print("-" * 60)


def main() -> None:
    parser = argparse.ArgumentParser(description="Intelligent Agent v2")
    parser.add_argument("--resume", nargs="?", const="", default=None, metavar="SESSION_ID",
                        help="resume the latest (or a given) session")
    parser.add_argument("--model", help="override the model name")
    parser.add_argument("--num-ctx", type=int, help="override the model context window")
    parser.add_argument("--num-predict", type=int, help="override the reply token budget")
    parser.add_argument("--provider",
                        choices=["mirai", "uzu", "ollama", "llama-cpp", "google", "gemini",
                                 "nvidia", "nvidia-nim", "nim"],
                        help="LLM provider (nvidia = NVIDIA NIM, https://integrate.api.nvidia.com/v1)")
    parser.add_argument("--endpoint",
                        help="base URL for llama.cpp, Google AI Studio, NVIDIA NIM or any "
                             "OpenAI-compatible endpoint")
    parser.add_argument("--api-key",
                        help="API key for llama.cpp, Google AI Studio or NVIDIA NIM "
                             "(defaults to NVIDIA_API_KEY / NVIDIA_NIM_API_KEY on nvidia)")
    parser.add_argument("--quiet", action="store_true",
                        help="hide [ctx:...] trace lines (tool calls and context passes stay visible)")
    parser.add_argument("--no-tools", action="store_true", help="hide tool calls and result previews")
    parser.add_argument("--no-context", action="store_true", help="hide [ctx] compression/masking passes")
    parser.add_argument("--no-stream", action="store_true", help="wait for the full reply before printing it")
    parser.add_argument("--no-tui", action="store_true",
                        help="disable the Rich/prompt_toolkit TUI (plain input() + line streaming)")
    parser.add_argument("--computer", action="store_true",
                        help="enable live-desktop computer use (take_screenshot + batched mouse/keyboard; macOS). "
                             "Needs Screen Recording + Accessibility permission for the launching app")
    parser.add_argument("--query", metavar="TEXT", help="run one query and exit (useful for quick tests)")
    parser.add_argument("--image", action="append", dest="images", metavar="PATH",
                        help="attach an image to the query (repeatable; needs a vision-capable model)")
    args = parser.parse_args()

    cfg = Config()
    if args.model:
        cfg.model = args.model
        # Record it as chosen, so a provider with its own default model
        # (NVIDIA NIM) keeps this one instead of substituting its own.
        cfg._explicit.add("model")
    if args.num_ctx:
        cfg.num_ctx = args.num_ctx
        # Recompute the budgets derived from the window (max_tool_chars,
        # keep_recent_units, summary caps, ...) right away. ``Config`` would
        # otherwise keep the values derived from the old default window until
        # the agent is built, and any consumer that reads `cfg` before then
        # sees an inconsistent policy.
        cfg.apply_context_scale()
    if args.num_predict:
        # Mark it explicit so the agent's own `apply_context_scale()` call does
        # not silently recompute and overwrite this flag.
        cfg.num_predict = args.num_predict
        cfg._explicit.add("num_predict")
    if args.provider:
        cfg.provider = args.provider
    if args.endpoint:
        cfg.base_url = args.endpoint
    if args.api_key:
        cfg.api_key = args.api_key
    if args.computer:
        cfg.computer_enabled = True
    cfg.verbose = not args.quiet
    cfg.show_tools = not args.no_tools
    cfg.show_context = not args.no_context

    try:
        agent = IntelligentAgent(cfg, resume=args.resume)
    except LLMError as exc:
        print(f"Startup error: {exc}")
        sys.exit(1)

    # Interactive TUI (Rich + prompt_toolkit) only for the REPL on a real
    # TTY; --query, pipes and --no-tui keep the plain path untouched.
    use_tui = (not args.no_tui) and args.query is None and tui_available()
    renderer = TurnRenderer() if use_tui else None
    session = make_prompt_session() if renderer is not None else None
    if renderer is not None:
        agent.ctx.trace_log.sink = renderer.on_trace

    _banner(cfg, agent, renderer)
    if session is None:
        _setup_readline()

    if args.query is not None:
        printer, meter = _make_printer(agent, args.no_stream)
        answer = _ask(agent, args.query, printer, meter, images=args.images)
        _show(agent, answer, printer)
        return

    sessions: List[Dict[str, Any]] = []
    pending_images: List[str] = list(args.images or [])
    if pending_images:
        print(f"Attached for your first message: {', '.join(pending_images)}")
    while True:
        try:
            suffix = "" if not pending_images else f" [+{len(pending_images)} image(s)]"
            if session is not None:
                text = session.prompt(f"You{suffix}: ").strip()
            else:
                text = input(f"\nYou{suffix}: ").strip()
        except KeyboardInterrupt:
            if session is not None:
                print("  (line cancelled - Ctrl-D to exit)")
                continue
            print("\nGoodbye!")
            break
        except EOFError:
            print("\nGoodbye!")
            break
        if text.lower() in ("quit", "exit"):
            print("Goodbye!")
            break
        if not text and not pending_images:
            continue
        if text == "/":
            print(HELP)
            continue
        if text == "/attach" or text.startswith("/attach "):
            import shlex
            rest = text[len("/attach"):].strip()
            if rest == "clear":
                pending_images = []
                print("Attachments cleared.")
            elif rest:
                try:
                    pending_images.extend(shlex.split(rest))
                except ValueError as exc:
                    print(f"Could not parse paths: {exc}")
                else:
                    missing = [p for p in pending_images if not os.path.isfile(p)]
                    shown = ", ".join(pending_images) + (f"  (not found yet: {', '.join(missing)})" if missing else "")
                    print(f"Attached for next message: {shown}")
            else:
                print("Attached: " + (", ".join(pending_images) or "(none)") +
                      "\nUsage: /attach <path...>  |  /attach clear")
            continue
        handled, should_exit = _handle_command(agent, text, sessions)
        if should_exit:
            print("Goodbye!")
            break
        if handled:
            continue
        if renderer is not None:
            _ask_tui(agent, text, renderer, images=pending_images or None,
                     no_stream=args.no_stream)
            pending_images = []
            _show_tools(agent)
            _show_stats(agent)
            continue
        printer, meter = _make_printer(agent, args.no_stream)
        answer = _ask(agent, text, printer, meter, images=pending_images or None)
        pending_images = []
        _show(agent, answer, printer)


if __name__ == "__main__":
    main()