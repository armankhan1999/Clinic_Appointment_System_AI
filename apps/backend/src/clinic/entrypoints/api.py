"""`python -m clinic.entrypoints.api` (and `uv run clinic-api`): the staff API on the Phase 1 app factory.

After backend changes during development, restart it with `pwsh scripts/restart.ps1 -Part api`
(uvicorn's auto-reload stopped restarting its worker after the first reload on the dev PC).
"""

from typing import Any

import structlog

from clinic.config import Settings, get_settings
from clinic.entrypoints.lifecycle import serve_http
from clinic.entrypoints.startup import HOST, KEEP_ALIVE_SECONDS, load_settings, proxy_options

log = structlog.get_logger(__name__)

APP_FACTORY = "clinic.api.app:create_app"


def serve_options(settings: Settings) -> dict[str, Any]:
    return {
        "factory": True,
        "host": HOST,
        "port": settings.api_port,
        # access_log is off: the request middleware logs method, path, status and latency, no query strings.
        "access_log": False,
        "log_config": None,
        "timeout_keep_alive": KEEP_ALIVE_SECONDS,
        **proxy_options(settings),
    }


def main() -> None:
    settings = load_settings("api", get_settings)
    log.info("process_started", process="api", port=settings.api_port)
    serve_http("api", APP_FACTORY, **serve_options(settings))


if __name__ == "__main__":
    main()
