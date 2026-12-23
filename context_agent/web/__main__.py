"""Entry point: ``python -m context_agent.web`` serves the UI on the LAN."""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn

    from .server import create_app

    host = os.environ.get("WEB_HOST", "0.0.0.0")
    port = int(os.environ.get("WEB_PORT", "8000"))
    app = create_app()
    # Warn up front if this interpreter lacks Pillow: image attachments would
    # otherwise fail mid-turn with an opaque "Internal error (RuntimeError)".
    import importlib.util

    if importlib.util.find_spec("PIL") is None:
        print(
            "WARNING: Pillow is not installed in this Python environment "
            f"({os.sys.executable}). Image attachments are disabled; "
            "fix with: pip install pillow"
        )
    print(f"Context Agent Web UI on http://{host}:{port}  (LAN: use this machine's IP)")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()