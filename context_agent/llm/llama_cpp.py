"""OpenAI-compatible adapter for llama.cpp, Google AI Studio and NVIDIA NIM.

The same wire protocol covers llama.cpp's server, the llama.cpp macOS app,
Google AI Studio's OpenAI-compatible endpoint and NVIDIA's NIM gateway
(``https://integrate.api.nvidia.com/v1``). NIM needs no protocol magic of its
own -- just a bearer key and a model id from the ``build.nvidia.com`` catalog
-- but it is strict about the OpenAI schema where llama.cpp is forgiving: check
``_wire_messages``. Google is a different kind of strict: tool calls need ids,
tool results need a matching ``tool_call_id`` and Gemini 3 function calls need
their ``thought_signature`` echoed back on the next turn. When the endpoint is
Google (or ``google=True``), the adapter adds that bookkeeping and never sends
an invalid history. ``label`` names the target in error messages so a failure
reads "nvidia request failed" instead of "llama.cpp request failed".
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

from ..config import Config
from .errors import LLMError
from .reply import LLMReply, completion_reasoning_tokens, message_reasoning
from .streaming import TokenCallback


def _canonical_args(args: Any) -> str:
    if isinstance(args, str):
        return args
    try:
        return json.dumps(args or {}, sort_keys=True, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return str(args)


def _text_of_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p["text"] for p in content
                         if isinstance(p, dict) and isinstance(p.get("text"), str))
    return str(content or "")


def _clean_wire_parts(content: Any) -> Any:
    """Strip private `_`-prefixed keys from content parts before sending."""
    if not isinstance(content, list):
        return content
    cleaned = []
    for part in content:
        if isinstance(part, dict):
            part = {k: v for k, v in part.items() if not k.startswith("_")}
            if isinstance(part.get("image_url"), dict):
                part["image_url"] = {k: v for k, v in part["image_url"].items() if not k.startswith("_")}
        cleaned.append(part)
    return cleaned


class LlamaCppLLM:
    supports_streaming = True
    # OpenAI-compatible endpoints accept image_url parts when the *model* is
    # vision-capable; the agent falls back to text-only if one rejects them.
    supports_vision = True

    def __init__(self, cfg: Config, *, google: bool = False, label: str = ""):
        self.cfg = cfg
        self.label = label or ("google" if google else "llama.cpp")
        self.base_url = self._normalize_base_url(cfg.base_url or "http://127.0.0.1:8080/v1")
        self._google = bool(google or "generativelanguage.googleapis.com" in self.base_url)
        # Gemini needs signatures/ids from the previous reply. Keep them under
        # (name, canonical args) because the agent stores calls without extras.
        self._signatures: Dict[Tuple[str, str], Any] = {}
        self._ids: Dict[Tuple[str, str], str] = {}
        self._next_id = 0
        self._force_flatten = False
        # Retries left for a malformed stream that died before its first token.
        self._stream_retries = 0
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/json"})
        if cfg.api_key:
            self._session.headers["Authorization"] = f"Bearer {cfg.api_key}"

    @staticmethod
    def _normalize_base_url(base_url: str) -> str:
        url = (base_url or "").strip().rstrip("/")
        if not url:
            url = "http://127.0.0.1:8080/v1"
        if url.endswith("/chat/completions"):
            return url[:-len("/chat/completions")]
        # Google AI Studio's OpenAI-compatible base is .../v1beta/openai.
        # A bare host (https://generativelanguage.googleapis.com) or a
        # /v1-style path 404s, so complete it to the compatible endpoint.
        if "generativelanguage.googleapis.com" in url:
            if url.endswith("/v1beta/openai"):
                return url
            # Drop any trailing path (e.g. /v1, /v1beta, /chat/completions
            # already stripped above) and append the compatible suffix.
            host = url.split("generativelanguage.googleapis.com", 1)[0] + \
                "generativelanguage.googleapis.com"
            return f"{host}/v1beta/openai"
        if not url.endswith("/v1"):
            url = f"{url}/v1"
        return url

    @property
    def chat_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    def _payload(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
                 stream: bool, temperature: Optional[float], num_predict: Optional[int],
                 reasoning: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.cfg.model,
            "messages": self._messages(messages) if self._google else self._wire_messages(messages),
            "temperature": self.cfg.temperature if temperature is None else temperature,
            "max_tokens": num_predict or self.cfg.num_predict,
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        # Reasoning effort: an explicit per-call override (retry capping,
        # agent internals) wins; otherwise the user's UI selection applies.
        # Empty string = let the server decide (field omitted).
        effort = (reasoning or getattr(self.cfg, "reasoning_effort", "") or "").strip().lower()
        if effort:
            payload["reasoning_effort"] = effort
        return payload

    @staticmethod
    def _plain(obj: Any) -> Any:
        if obj is None or isinstance(obj, (dict, list, str, int, float, bool)):
            return obj
        dump = getattr(obj, "model_dump", None)
        if callable(dump):
            return dump()
        try:
            return dict(obj)
        except Exception:
            return obj

    def _remember_call(self, name: str, args: Dict[str, Any], call_id: Optional[str],
                       extra: Any) -> None:
        key = (name, _canonical_args(args))
        if extra:
            self._signatures[key] = extra
        if call_id:
            self._ids[key] = call_id

    def _new_id(self) -> str:
        self._next_id += 1
        return f"call_{self._next_id}"

    def _messages(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Convert the agent's history into what Google's endpoint accepts."""
        prepared: List[Dict[str, Any]] = []
        pending_ids: List[str] = []
        flatten_tools = False

        for original in messages:
            message = copy.deepcopy(original or {})
            role = message.get("role")
            message.pop("_meta", None)
            message["content"] = _clean_wire_parts(message.get("content"))
            if role != "tool":
                flatten_tools = False

            if role == "assistant" and message.get("tool_calls"):
                calls = []
                missing_signature = False
                pending_ids = []
                for raw_call in message.get("tool_calls") or []:
                    raw_call = self._plain(raw_call) or {}
                    fn = self._plain(raw_call.get("function")) or {}
                    name = fn.get("name") or ""
                    args = self._plain(fn.get("arguments"))
                    if isinstance(args, str):
                        try:
                            args = json.loads(args) if args.strip() else {}
                        except json.JSONDecodeError:
                            args = {"__invalid_json__": args[:300]}
                    if not isinstance(args, dict):
                        args = {}
                    key = (name, _canonical_args(args))
                    call_id = raw_call.get("id") or self._ids.get(key) or self._new_id()
                    pending_ids.append(call_id)
                    call = {
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": _canonical_args(args),
                        },
                    }
                    extra = raw_call.get("extra_content") or self._signatures.get(key)
                    if self._force_flatten:
                        missing_signature = True
                    elif extra:
                        call["extra_content"] = copy.deepcopy(extra)
                    else:
                        missing_signature = True
                    calls.append(call)

                if missing_signature:
                    # Gemini rejects a function-call history without its
                    # original signature. Replay it as text so a resumed or
                    # compacted session keeps working instead of erroring out.
                    text = _text_of_content(message.get("content") or "")
                    summary = "\n".join(
                        f"{call['function']['name']}({call['function']['arguments']})"
                        for call in calls
                    )
                    message.pop("tool_calls", None)
                    # Keep the reasoning beside the replayed call so a resumed
                    # session still shows why that call was chosen.
                    reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
                    message.pop("reasoning_content", None)
                    message.pop("reasoning", None)
                    message["role"] = "assistant"
                    message["content"] = (
                        (text + "\n" if text else "")
                        + (reasoning.strip() + "\n" if reasoning.strip() else "")
                        + "[Previous tool calls - replayed without signatures]\n"
                        + summary
                    ).strip()
                    flatten_tools = True
                    pending_ids = []
                else:
                    message["tool_calls"] = calls
                    if message.get("content") is None:
                        message["content"] = ""

            elif role == "tool":
                content = message.get("content") or ""
                # Google's OpenAI-compat layer rejects image_url parts on
                # tool-role messages ("Invalid content part type") but accepts
                # the same parts on a user message — flatten those to user.
                has_image_parts = isinstance(content, list) and any(
                    isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p)
                    for p in content)
                if flatten_tools or has_image_parts:
                    name = message.get("tool_name") or "tool"
                    if isinstance(content, list):
                        # Keep image parts as parts: stringifying the list
                        # would bury base64 in text the model cannot see.
                        parts = [{"type": "text",
                                  "text": f"[Tool result: {name}]\n{_text_of_content(content)}"}]
                        parts.extend(p for p in content
                                     if isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p))
                        prepared.append({"role": "user", "content": parts})
                    else:
                        prepared.append({
                            "role": "user",
                            "content": f"[Tool result: {name}]\n{content}",
                        })
                    continue
                call_id = message.get("tool_call_id")
                if not call_id and pending_ids:
                    call_id = pending_ids.pop(0)
                if not call_id:
                    call_id = self._new_id()
                message["tool_call_id"] = call_id
                message.pop("tool_name", None)
                if message.get("content") is None:
                    message["content"] = ""

            elif role == "assistant" and message.get("content") is None:
                message["content"] = ""

            prepared.append(message)
        return prepared

    def _wire_messages(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Put the agent's history on the OpenAI wire for any strict endpoint.

        The agent stores tool exchanges in its own shape: a call as
        ``{"function": {...}}`` with no ``id`` and ``arguments`` as a dict, a
        result as ``{"role": "tool", "tool_name": ...}`` with no
        ``tool_call_id``. llama.cpp accepts that. NVIDIA NIM, vLLM and OpenAI
        itself do not: they need an ``id`` on every tool call, ``arguments`` as
        a JSON *string*, and a matching ``tool_call_id`` on each tool message
        (``tool_name`` is not in the schema either). Without this, the turn
        after the first tool call fails with "missing field ``id``" on NIM.

        Ids are taken from the reply when the endpoint sent one, else from the
        agent's own bookkeeping (``_meta.tool_call_id``), else generated here.
        A tool result is paired with the call it answers by order, exactly like
        Google's path pairs them.
        """
        prepared: List[Dict[str, Any]] = []
        pending_ids: List[str] = []
        # Ids of the most recent assistant tool-call group. A tool message with
        # no id of its own joins that group instead of pointing at a call that
        # never existed, which is what a strict endpoint rejects.
        last_group: List[str] = []
        # Strict OpenAI-compatible gateways (NVIDIA NIM, vLLM, OpenAI) reject
        # image_url parts inside role="tool" messages. Keep the tool result
        # text-only (preserving tool_call_id pairing) and attach its image
        # parts to a user message immediately after the tool-result group.
        deferred_image_parts: List[Dict[str, Any]] = []

        def _flush_deferred_images(target_user_msg: Optional[Dict[str, Any]] = None) -> None:
            if not deferred_image_parts:
                return
            parts = list(deferred_image_parts)
            deferred_image_parts.clear()
            if target_user_msg is not None:
                existing = target_user_msg.get("content")
                if isinstance(existing, list):
                    target_user_msg["content"] = parts + existing
                elif isinstance(existing, str) and existing.strip():
                    target_user_msg["content"] = parts + [{"type": "text", "text": existing}]
                else:
                    target_user_msg["content"] = parts
            else:
                prepared.append({"role": "user", "content": parts})

        for original in messages:
            message = copy.deepcopy(original or {})
            role = message.get("role")
            meta = message.pop("_meta", None) or {}
            message["content"] = _clean_wire_parts(message.get("content"))

            if role != "tool" and deferred_image_parts:
                if role == "user":
                    _flush_deferred_images(message)
                else:
                    _flush_deferred_images(None)

            if role == "assistant" and message.get("tool_calls"):
                calls = []
                pending_ids = []
                for raw_call in message.get("tool_calls") or []:
                    raw_call = self._plain(raw_call) or {}
                    fn = self._plain(raw_call.get("function")) or {}
                    name = fn.get("name") or ""
                    args = self._plain(fn.get("arguments"))
                    if isinstance(args, str):
                        try:
                            args = json.loads(args) if args.strip() else {}
                        except json.JSONDecodeError:
                            args = {"__invalid_json__": args[:300]}
                    if not isinstance(args, dict):
                        args = {}
                    key = (name, _canonical_args(args))
                    call_id = raw_call.get("id") or self._ids.get(key) or self._new_id()
                    pending_ids.append(call_id)
                    last_group.append(call_id)
                    calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": _canonical_args(args),
                        },
                    })
                message["tool_calls"] = calls
                if message.get("content") is None:
                    message["content"] = ""
            elif role == "tool":
                call_id = message.get("tool_call_id") or meta.get("tool_call_id")
                if not call_id and pending_ids:
                    call_id = pending_ids.pop(0)
                if not call_id:
                    # A stubbed or duplicated result: refer to the call it
                    # belongs to rather than to one that never existed.
                    call_id = last_group[-1] if last_group else self._new_id()
                tool_name = message.pop("tool_name", None) or "tool"
                message["tool_call_id"] = call_id
                content = message.get("content")
                if isinstance(content, list):
                    img_parts = [
                        p for p in content
                        if isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p)
                    ]
                    if img_parts:
                        if not deferred_image_parts:
                            deferred_image_parts.append({
                                "type": "text",
                                "text": f"[Image(s) returned by {tool_name} tool above]",
                            })
                        deferred_image_parts.extend(img_parts)
                        message["content"] = _text_of_content(content)
                if message.get("content") is None:
                    message["content"] = ""
            elif role == "assistant" and message.get("content") is None:
                message["content"] = ""

            prepared.append(message)

        _flush_deferred_images(None)
        return prepared

    def _normalize_calls(self, raw_calls: Any) -> List[Dict[str, Any]]:
        calls = []
        for call in self._plain(raw_calls) or []:
            call = self._plain(call) or {}
            fn = self._plain(call.get("function")) or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args = {"__invalid_json__": args[:300]}
            if not isinstance(args, dict):
                args = {}
            name = fn.get("name") or ""
            call_id = call.get("id") or None
            extra = call.get("extra_content")
            if self._google:
                self._remember_call(name, args, call_id, extra)
            # Tool-call ids are part of the OpenAI-compatible protocol, not a
            # Google-only feature: keep them for every endpoint so tool results
            # can be correlated on the next request.
            normalized: Dict[str, Any] = {"function": {"name": name, "arguments": args}}
            if call_id:
                normalized["id"] = call_id
            if self._google and extra:
                normalized["extra_content"] = copy.deepcopy(extra)
            calls.append(normalized)
        return calls

    _RETRYABLE_STATUSES = {429, 500, 502, 503, 504}
    _RETRY_DELAYS = (3.0, 5.0, 7.0, 10.0)  # rolling backoff, capped at 10s
    _MAX_RETRIES = 20
    # A stream that dies before its first token can be re-requested safely.
    # One that has already emitted text cannot: the prefix is on screen.
    _MAX_STREAM_RETRIES = 3

    def _retry_delay(self, attempt: int) -> float:
        if attempt < len(self._RETRY_DELAYS):
            return self._RETRY_DELAYS[attempt]
        return self._RETRY_DELAYS[-1]

    @staticmethod
    def _payload_has_images(payload: Dict[str, Any]) -> bool:
        """True when any message carries OpenAI-style image_url content parts."""
        for msg in payload.get("messages") or []:
            content = msg.get("content")
            if isinstance(content, list) and any(
                isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p)
                for p in content
            ):
                return True
        return False

    @staticmethod
    def _looks_image_rejection(detail: str) -> bool:
        """Whether an error body plausibly means "this endpoint refuses images".

        NVIDIA NIM answers every image request for a non-vision model with
        ``503 content safety screening is temporarily unavailable`` â a
        permanent condition dressed up as a transient one. Retrying it 20
        times stalls the turn for minutes before the agent's strip-and-retry
        fallback can even start.
        """
        text = (detail or "").lower()
        return any(k in text for k in (
            "image", "vision", "multimodal", "safety screening",
            "content part", "unsupported content", "invalid content",
        ))

    def _request(self, payload: Dict[str, Any], stream: bool) -> requests.Response:
        last_exc: Optional[LLMError] = None
        has_images = self._payload_has_images(payload)
        for attempt in range(self._MAX_RETRIES + 1):
            try:
                response = self._session.post(
                    self.chat_url,
                    json=payload,
                    timeout=self.cfg.request_timeout,
                    stream=stream,
                )
            except requests.RequestException as exc:
                last_exc = LLMError(
                    f"{self.label} endpoint unavailable at {self.chat_url}: {exc}"
                )
                if attempt < self._MAX_RETRIES:
                    delay = self._retry_delay(attempt)
                    print(
                        f"[llm] network error ({exc}); "
                        f"retry {attempt + 1}/{self._MAX_RETRIES} in {delay:.0f}s",
                        flush=True,
                    )
                    time.sleep(delay)
                    continue
                raise last_exc

            if response.status_code in self._RETRYABLE_STATUSES:
                detail = ""
                try:
                    detail = response.text[:500]
                except Exception:
                    pass
                if has_images and self._looks_image_rejection(detail):
                    # The endpoint refuses image input (e.g. NVIDIA NIM's
                    # "content safety screening is temporarily unavailable"
                    # for non-vision models). Retrying cannot fix it; fail
                    # immediately so the agent's strip-and-retry fallback
                    # answers the turn as text instead of stalling for
                    # minutes behind the full retry ladder.
                    raise LLMError(
                        f"{self.label} request failed ({response.status_code}) at {self.chat_url}: {detail}"
                    )
                last_exc = LLMError(
                    f"{self.label} request failed ({response.status_code}) at {self.chat_url}: {detail}"
                )
                if attempt < self._MAX_RETRIES:
                    delay = self._retry_delay(attempt)
                    print(
                        f"[llm] HTTP {response.status_code} (transient); "
                        f"retry {attempt + 1}/{self._MAX_RETRIES} in {delay:.0f}s",
                        flush=True,
                    )
                    time.sleep(delay)
                    continue
                raise last_exc

            if response.status_code >= 400:
                detail = ""
                try:
                    detail = response.text[:500]
                except Exception:
                    pass
                raise LLMError(
                    f"{self.label} request failed ({response.status_code}) at {self.chat_url}: {detail}"
                )
            return response

        raise last_exc or LLMError(f"{self.label} request failed at {self.chat_url}")

    @staticmethod
    def _is_signature_error(exc: BaseException) -> bool:
        text = str(exc or "").lower()
        return "400" in text and (
            "thought_signature" in text or "thought signature" in text
            or "invalid content part" in text
        )

    def _send(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]],
              stream: bool, temperature: Optional[float],
              num_predict: Optional[int], reasoning: Optional[str] = None) -> requests.Response:
        payload = self._payload(messages, tools, stream, temperature, num_predict, reasoning)
        try:
            return self._request(payload, stream)
        except LLMError as exc:
            if self._google and not self._force_flatten and self._is_signature_error(exc):
                # Google rejected a replayed signature: fall back to text
                # tool history instead of failing the turn.
                self._force_flatten = True
                payload = self._payload(messages, tools, stream, temperature, num_predict, reasoning)
                return self._request(payload, stream)
            raise

    def chat(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None, *,
             temperature: Optional[float] = None, num_predict: Optional[int] = None,
             reasoning: Optional[str] = None) -> LLMReply:
        response = self._send(messages, tools, False, temperature, num_predict, reasoning)
        try:
            data = response.json()
        except Exception as exc:
            raise LLMError(f"{self.label} returned invalid JSON from {self.chat_url}") from exc
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        return LLMReply(
            {
                "role": message.get("role") or "assistant",
                "content": _text_of_content(message.get("content") or ""),
                "tool_calls": self._normalize_calls(message.get("tool_calls")),
            },
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
            reasoning=message_reasoning(message),
            finish_reason=choice.get("finish_reason"),
            reasoning_tokens=completion_reasoning_tokens(usage),
        )

    @staticmethod
    def _stream_lines(response: requests.Response) -> Iterable[str]:
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            if isinstance(raw_line, bytes):
                raw_line = raw_line.decode("utf-8", "replace")
            line = raw_line.strip()
            # SSE comment lines are part of the protocol and MUST be discarded:
            # a line starting with ":" is a keep-alive, not data. NVIDIA NIM
            # sends a bare ":" roughly every 15s while a long generation is
            # still thinking, and feeding it to json.loads() aborted the whole
            # turn ("invalid streaming JSON: :") exactly when the model was
            # working on something big.
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                line = line[len("data:"):].strip()
            if line:
                yield line

    def chat_stream(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]] = None, *,
                    on_token: TokenCallback, temperature: Optional[float] = None,
                    num_predict: Optional[int] = None, reasoning: Optional[str] = None,
                    on_reasoning: Optional[Any] = None,
                    on_stats: Optional[Any] = None) -> LLMReply:
        started = time.monotonic()
        first_token_at: Optional[float] = None
        approx_out_chars = 0
        last_stats_emit = 0.0
        response = self._send(messages, tools, True, temperature, num_predict, reasoning)
        parts: List[str] = []
        reasoning_parts: List[str] = []
        call_parts: Dict[int, Dict[str, Any]] = {}
        prompt_tokens = output_tokens = reasoning_tokens = None
        finish_reason: Optional[str] = None
        # True once anything has been handed to the caller. A failure after that
        # point must NOT be retried on the same request: replaying would print
        # the prefix twice and corrupt the conversation.
        emitted = False

        def _maybe_emit_stats(force: bool = False) -> None:
            nonlocal last_stats_emit
            if on_stats is None:
                return
            now = time.monotonic()
            if not force and now - last_stats_emit < 0.1:
                return
            elapsed = max(0.01, now - started)
            est_out = output_tokens if output_tokens is not None else (
                max(1, approx_out_chars // 4) if approx_out_chars else None
            )
            gen_window = elapsed - (first_token_at or 0.0)
            tok_s = (
                est_out / gen_window
                if est_out is not None and gen_window > 0.05
                else None
            )
            on_stats({
                "prompt_tokens": prompt_tokens,
                "output_tokens": est_out,
                "tokens_per_second": tok_s,
                "time_to_first_token": first_token_at,
                "duration": elapsed,
            })
            last_stats_emit = now

        try:
            for line in self._stream_lines(response):
                if line == "[DONE]":
                    break
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError as exc:
                    # Nothing had streamed yet, so the request is safe to repeat:
                    # this is a gateway hiccup (truncated chunk, stale keep-alive
                    # we no longer let through), not a lost turn.
                    if not emitted and self._stream_retries < self._MAX_STREAM_RETRIES:
                        self._stream_retries += 1
                        print(
                            f"[llm] malformed stream chunk from {self.label}; "
                            f"retry {self._stream_retries}/{self._MAX_STREAM_RETRIES}",
                            flush=True,
                        )
                        return self.chat_stream(
                            messages, tools, on_token=on_token,
                            temperature=temperature, num_predict=num_predict,
                            reasoning=reasoning, on_reasoning=on_reasoning,
                            on_stats=on_stats,
                        )
                    # Either text was already streamed (a replay would print the
                    # prefix twice) or the budget is spent. Hand the budget back
                    # either way so the next request starts from a clean slate.
                    self._stream_retries = 0
                    raise LLMError(
                        f"{self.label} returned invalid streaming JSON: {line[:200]}"
                    ) from exc
                usage = chunk.get("usage") or {}
                if usage:
                    prompt_tokens = usage.get("prompt_tokens") or prompt_tokens
                    output_tokens = usage.get("completion_tokens") or output_tokens
                    reasoning_tokens = completion_reasoning_tokens(usage) or reasoning_tokens
                choice = (chunk.get("choices") or [{}])[0]
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta") or {}
                content = delta.get("content")
                if content:
                    if first_token_at is None:
                        first_token_at = time.monotonic() - started
                    approx_out_chars += len(content)
                    parts.append(content)
                    emitted = True
                    on_token(content)
                thinking = delta.get("reasoning_content") or delta.get("reasoning")
                if thinking:
                    if first_token_at is None:
                        first_token_at = time.monotonic() - started
                    approx_out_chars += len(thinking)
                    reasoning_parts.append(thinking)
                    if on_reasoning is not None:
                        on_reasoning(thinking)
                for call in delta.get("tool_calls") or []:
                    if first_token_at is None:
                        first_token_at = time.monotonic() - started
                    index = int(call.get("index", 0))
                    current = call_parts.setdefault(index, {"id": "", "function": {"name": "", "arguments": ""}})
                    if call.get("id"):
                        current["id"] = call["id"]
                    function = call.get("function") or {}
                    if function.get("name"):
                        current["function"]["name"] += function["name"]
                        approx_out_chars += len(function["name"])
                    if function.get("arguments"):
                        current["function"]["arguments"] += function["arguments"]
                        approx_out_chars += len(function["arguments"])
                if usage or content or thinking or delta.get("tool_calls"):
                    _maybe_emit_stats(force=bool(usage))
        except requests.RequestException as exc:
            self._stream_retries = 0
            raise LLMError(f"{self.label} stream failed at {self.chat_url}: {exc}") from exc

        self._stream_retries = 0
        elapsed = max(0.0, time.monotonic() - started)
        gen_window = elapsed - (first_token_at or 0.0)
        final_tps = (
            output_tokens / gen_window
            if output_tokens is not None and gen_window > 0.05
            else None
        )

        calls = []
        for index in sorted(call_parts):
            call = call_parts[index]
            args_text = call["function"]["arguments"]
            try:
                args = json.loads(args_text) if args_text.strip() else {}
            except json.JSONDecodeError:
                args = {"__invalid_json__": args_text[:300]}
            # Keep the id: strict endpoints (NIM, vLLM, OpenAI) require it on the
            # next turn's replay, and the agent stores it for the tool result.
            call_id = call.get("id") or None
            normalized = {"function": {"name": call["function"]["name"], "arguments": args}}
            if call_id:
                normalized["id"] = call_id
            calls.append(normalized)
        return LLMReply(
            {"role": "assistant", "content": "".join(parts), "tool_calls": calls},
            prompt_tokens,
            output_tokens,
            tokens_per_second=final_tps,
            time_to_first_token=first_token_at,
            duration=elapsed,
            reasoning="".join(reasoning_parts) or None,
            finish_reason=finish_reason,
            reasoning_tokens=reasoning_tokens,
        )
