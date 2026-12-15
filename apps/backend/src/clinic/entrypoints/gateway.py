"""`python -m clinic.entrypoints.gateway`: the webhook gateway on the hooks host (backend LLD 6.8, 7.6).

The gateway only verifies, stores and acknowledges webhooks; it never runs business processing or model
calls. Today it serves the load balancer's health check and its readiness, the database reached as
clinic_gateway within 5 s (P1-S03-T02). The provider routes (verify with `clinic.shared.webhooks.verify`,
resolve the tenant and open its unit of work with `clinic.channels.app.routing.InboundChannels`, insert into
`webhook_inbox`, answer) come with P4-S04-T02. Answers are plain status codes: providers read only the status.
"""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from clinic.channels.app.routing import ChannelRoutingUnavailableError
from clinic.config import DbTarget, GatewaySettings
from clinic.db.session import make_engine
from clinic.entrypoints.lifecycle import serve_http
from clinic.entrypoints.startup import HOST, KEEP_ALIVE_SECONDS, load_settings, proxy_options
from clinic.observability import bind_request_id, new_request_id, safe_exception_fields
from clinic.shared.db.readiness import database_probe
from clinic.shared.health import Readiness, is_ready

log = structlog.get_logger(__name__)


def create_gateway_app(
    *, readiness: Readiness, on_shutdown: Callable[[], Awaitable[None]] | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if on_shutdown is not None:
            await on_shutdown()

    # No OpenAPI or docs routes on the internet-facing hooks host.
    app = FastAPI(
        title="SlotSense AI webhook gateway",
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        started = time.perf_counter()
        # Providers send no request id of ours, so every delivery gets a fresh one.
        with bind_request_id(new_request_id()) as request_id:
            try:
                response = await call_next(request)
            except Exception as exc:
                log.error(
                    "http_unhandled_error",
                    method=request.method,
                    path=request.url.path,
                    **safe_exception_fields(exc),
                )
                response = Response(status_code=500)
            response.headers["X-Request-ID"] = request_id
            # Path only: query strings never reach the log.
            log.info(
                "http_request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            return response

    @app.exception_handler(ChannelRoutingUnavailableError)
    async def routing_unavailable(_: Request, __: ChannelRoutingUnavailableError) -> Response:
        # Not 2xx, so the provider sends the event again (P4-S04-AC5); the cause is already logged.
        return Response(status_code=503)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> JSONResponse:
        if await is_ready(readiness):
            return JSONResponse({"status": "ready"})
        return JSONResponse({"status": "unavailable"}, status_code=503)

    return app


def main() -> None:
    settings = load_settings("gateway", GatewaySettings)
    log.info("process_started", process="gateway", port=settings.gateway_port)
    # No tenant-context guard on this engine: until P4-S04-T02 it only runs the readiness probe.
    engine = make_engine(DbTarget.gateway(settings), settings)
    serve_http(
        "gateway",
        create_gateway_app(readiness=database_probe(engine), on_shutdown=engine.dispose),
        host=HOST,
        port=settings.gateway_port,
        access_log=False,
        log_config=None,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        **proxy_options(settings),
    )


if __name__ == "__main__":
    main()
