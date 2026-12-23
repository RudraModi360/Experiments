"""LLM provider selection."""

from __future__ import annotations

import os
from dataclasses import replace
from typing import Any

from ..config import Config
from .errors import LLMError
from .llama_cpp import LlamaCppLLM
from .mirai import MiraiLLM
from .ollama import OllamaLLM

GOOGLE_PROVIDERS = {
    "google",
    "gemini",
    "google-ai-studio",
    "google_ai_studio",
    "aistudio",
}
GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"

# NVIDIA's hosted NIM gateway. It is OpenAI Chat Completions end to end, so it
# reuses the llama.cpp adapter; only the default endpoint and key differ.
NVIDIA_PROVIDERS = {
    "nvidia",
    "nvidia-nim",
    "nvidia_nim",
    "nim",
    "build.nvidia.com",
}
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
# Used only when nobody picked a model by name (--model / AGENT_MODEL); export
# NVIDIA_MODEL to change it without touching the command line.
DEFAULT_NVIDIA_MODEL = "qwen/qwen4-35b-a3b"
# Vision-capable NIM model used for image turns when the configured chat model
# is text-only and no explicit vision model was set (cfg.vision_model /
# AGENT_VISION_MODEL / the web Settings "Vision model" field).
DEFAULT_NVIDIA_VISION_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def google_api_key(cfg: Config) -> str:
    """Return the first configured Google AI Studio key (cfg wins)."""
    if cfg.api_key:
        return cfg.api_key
    for name in (
        "GEMINI_API_KEY",
        "GOOGLE_AI_STUDIO_API_KEY",
        "GOOGLE_API_KEY",
    ):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def nvidia_api_key(cfg: Config) -> str:
    """Return the first configured NVIDIA key (cfg wins)."""
    if cfg.api_key:
        return cfg.api_key
    for name in ("NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _model_is_explicit(cfg: Config) -> bool:
    """Whether the model was chosen on purpose rather than left at the default.

    ``Config`` records the derived fields a caller pinned (num_predict, ctx ...)
    in ``_explicit``; ``model`` joins that set when AGENT_MODEL is exported or
    the CLI is given ``--model``. A provider default may then fill in the gap
    without ever overriding an explicit choice.
    """
    return "model" in getattr(cfg, "_explicit", ()) or ()


def nvidia_model() -> str:
    """Model id for NVIDIA NIM when none was asked for explicitly."""
    from_env = (os.environ.get("NVIDIA_MODEL") or "").strip()
    return from_env or DEFAULT_NVIDIA_MODEL


def create_llm(cfg: Config) -> Any:
    provider = (cfg.provider or "ollama").strip().lower()
    aliases = {
        "llama_cpp": "llama-cpp",
        "llamacpp": "llama-cpp",
        "llama.cpp": "llama-cpp",
        "openai": "llama-cpp",
        "openai-compatible": "llama-cpp",
    }
    provider = aliases.get(provider, provider)
    if provider in GOOGLE_PROVIDERS:
        api_key = google_api_key(cfg)
        if not api_key:
            raise LLMError(
                "Google AI Studio needs GEMINI_API_KEY (or --api-key / AGENT_API_KEY)."
            )
        google_cfg = replace(
            cfg,
            provider="google",
            base_url=cfg.base_url or GOOGLE_BASE_URL,
            api_key=api_key,
        )
        return LlamaCppLLM(google_cfg, google=True)
    if provider in NVIDIA_PROVIDERS:
        api_key = nvidia_api_key(cfg)
        if not api_key:
            raise LLMError(
                "NVIDIA NIM needs NVIDIA_API_KEY (or --api-key / AGENT_API_KEY). "
                "Get one at https://build.nvidia.com/."
            )
        if not _model_is_explicit(cfg):
            # Nobody asked for a model by name: adopt NIM's default on the live
            # config so the banner, /model and the session record all agree
            # with the endpoint that was actually built.
            cfg.model = nvidia_model()
            cfg._explicit.add("model")
        # Record the canonical name, not the alias typed, so the banner and
        # /provider read the same way for "nvidia", "nim" and "nvidia-nim".
        cfg.provider = "nvidia"
        nvidia_cfg = replace(
            cfg,
            provider="nvidia",
            base_url=cfg.base_url or NVIDIA_BASE_URL,
            api_key=api_key,
        )
        return LlamaCppLLM(nvidia_cfg, label="nvidia")
    if provider in {"llama-cpp", "llamacpp"}:
        return LlamaCppLLM(cfg)
    if provider == "ollama":
        return OllamaLLM(cfg)
    if provider in {"mirai", "uzu"}:
        return MiraiLLM(cfg)
    raise LLMError(
        f"Unknown LLM provider '{cfg.provider}'. "
        "Use 'mirai', 'ollama', 'llama-cpp', 'google', or 'nvidia'."
    )
