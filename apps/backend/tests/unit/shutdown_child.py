"""A process for test_graceful_shutdown.py (P1-S03-AC5): a real serving path with one request or unit of work
in flight for HOLD_SECONDS, and SIGTERM delivered while it runs.

    python shutdown_child.py <api|gateway|worker> <port> <self|parent>

api and gateway serve their real apps through `serve_http` (uvicorn), with a readiness probe that holds the
request; worker runs `run_service` with one unit that holds. `self` raises SIGTERM inside this process as the
request or unit starts: one process cannot send another a POSIX signal on Windows, where Popen.send_signal and
terminate() call TerminateProcess. `parent` leaves the signal to the test (POSIX only).

No database is reached: the probes never query one, and the api's engine is created but never connected.
"""

import asyncio
import signal
import sys

import structlog
from pydantic import SecretStr

from clinic.api.app import create_app
from clinic.config import Settings
from clinic.entrypoints import api, gateway
from clinic.entrypoints.lifecycle import Drain, run_service, serve_http
from clinic.observability import configure_logging

log = structlog.get_logger("shutdown_child")

# Longer than Windows takes to refuse a connection to a closed local port (about 2 s), so the test can see new
# connections refused while this one is still in flight; shorter than the 5 s readiness budget around it.
HOLD_SECONDS = 4.0


def made_up_settings() -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        supabase_project_ref="",
        db_host="127.0.0.1",
        db_ssl="disable",
        db_ssl_root_cert=None,
        db_migrator_password=SecretStr("made-up-migrator-password"),
        db_app_password=SecretStr("made-up-app-password"),
        db_test_app_password=SecretStr("made-up-test-app-password"),
        telegram_bot_token=SecretStr("0:made-up-bot-token"),
        gemini_api_key=SecretStr("made-up-gemini-key"),
        gemini_model="gemini-3.5-flash-lite",
        clinic_timezone="Asia/Kolkata",
        auth_secret=SecretStr("made-up-auth-secret-of-at-least-32-characters"),
    )


async def hold(signal_from: str, what: str) -> None:
    log.info("child_work_started", what=what)
    if signal_from == "self":
        signal.raise_signal(signal.SIGTERM)
    await asyncio.sleep(HOLD_SECONDS)
    log.info("child_work_finished", what=what)


def main() -> int:
    kind, port, signal_from = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    configure_logging("INFO")

    async def held_readiness() -> bool:
        await hold(signal_from, "request")
        return True

    if kind == "api":
        settings = made_up_settings()
        options = api.serve_options(settings) | {"port": port}
        del options["factory"]
        serve_http("api", create_app(settings, readiness=held_readiness), **options)
        return 0
    if kind == "gateway":
        app = gateway.create_gateway_app(readiness=held_readiness)
        serve_http("gateway", app, host="127.0.0.1", port=port, access_log=False, log_config=None)
        return 0

    async def ready() -> bool:
        return True

    async def one_unit_at_a_time(drain: Drain) -> None:
        while not drain.requested:
            with drain.unit():
                await hold(signal_from, "unit")

    return asyncio.run(run_service("worker", port=port, probe=ready, work=one_unit_at_a_time))


if __name__ == "__main__":
    sys.exit(main())
