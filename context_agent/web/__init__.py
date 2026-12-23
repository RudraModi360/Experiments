"""Web layer: FastAPI server + static SPA exposing the agent over the LAN."""

from .runtime import AgentRuntime
from .server import create_app

__all__ = ["AgentRuntime", "create_app"]