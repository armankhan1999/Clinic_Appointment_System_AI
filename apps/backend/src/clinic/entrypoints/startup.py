"""What every process does first: structured logging, then its own settings, validated (backend LLD 6.11)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import structlog
from pydantic import ValidationError

from clinic.config import ProcessSettings
from clinic.observability import configure_logging

log = structlog.get_logger(__name__)

# sysexits.h codes, so an orchestrator's log tells a bad configuration from a process with nothing to run.
EXIT_UNAVAILABLE = 69  # EX_UNAVAILABLE
EXIT_CONFIG = 78  # EX_CONFIG

# Phase 1 serves on localhost only (the dashboard proxies to it); binding the task's interface comes with the
# container image (backend LLD 11.2, API_PORT).
HOST = "127.0.0.1"
# Clients must close idle connections before the server does. The Next.js proxy (Node's global agent) idles
# sockets for 5 s, uvicorn's default; a typical load balancer idles 60 s. 65 s keeps the server last.
KEEP_ALIVE_SECONDS = 65


def proxy_options(settings: ProcessSettings) -> dict[str, Any]:
    """uvicorn's proxy settings, given explicitly so it never reads FORWARDED_ALLOW_IPS on its own."""
    trusted = list(settings.forwarded_allow_ips)
    return {"proxy_headers": bool(trusted), "forwarded_allow_ips": trusted}


def load_settings[S: ProcessSettings](process: str, load: Callable[[], S]) -> S:
    """Validate the process's settings, or exit with EX_CONFIG naming the variables, never their values.

    Pydantic's own message quotes the input, which may be a secret, so it is never printed.
    """
    configure_logging("INFO")
    try:
        settings = load()
    except ValidationError as exc:
        problems = [
            {
                "variable": str(error["loc"][0]).upper() if error["loc"] else "(settings)",
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        log.error("process_config_invalid", process=process, problems=problems)
        raise SystemExit(EXIT_CONFIG) from None
    configure_logging(settings.log_level)
    return settings
