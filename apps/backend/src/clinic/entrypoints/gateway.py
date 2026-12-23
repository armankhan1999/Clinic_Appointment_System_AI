"""`python -m clinic.entrypoints.gateway`: the webhook gateway on the hooks host (backend LLD 6.8, 7.6).

The gateway only verifies, stores and acknowledges webhooks; it never runs business processing or model
calls. Today it serves the load balancer's health check and its readiness, the database reached as
clinic_gateway within 5 s (P1-S03-T02), and the channel webhooks (`clinic.channels.api.hooks`,
P4-S04-T02): verify, resolve the tenant, insert into `webhook_inbox`, answer. Answers are plain status codes:
providers read only the status.
"""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from clinic.channels.api.hooks import GatewayHooks, hooks_router
from clinic.channels.app.routing import (
    ChannelRoutes,
    ChannelRoutingUnavailableError,
    InboundChannels,
    UnroutedWebhooks,
)
from clinic.channels.infra.routing import SqlChannelRouteStore
from clinic.config import DbTarget, GatewaySettings
from clinic.db.session import make_engine, make_session_factory
from clinic.entrypoints.lifecycle import serve_http
from clinic.entrypoints.startup import HOST, KEEP_ALIVE_SECONDS, load_settings, proxy_options
from clinic.observability import bind_request_id, new_request_id, safe_exception_fields
from clinic.payments.api.webhooks import PaymentHooks, payment_hooks_router
from clinic.shared.crypto import KeyUnavailableError, build_crypto
from clinic.shared.db.readiness import database_probe
from clinic.shared.health import Readiness, is_ready
from clinic.shared.webhooks.verify import WebhookRejectedError, WebhookVerifier

log = structlog.get_logger(__name__)


def create_gateway_app(
    *,
    readiness: Readiness,
    on_shutdown: Callable[[], Awaitable[None]] | None = None,
    hooks: GatewayHooks | None = None,
    payments: PaymentHooks | None = None,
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

    @app.exception_handler(KeyUnavailableError)
    async def key_unavailable(_: Request, __: KeyUnavailableError) -> Response:
        # The tenant's data key cannot be opened: nothing is stored, and the provider tries again later.
        log.error("webhook_key_unavailable")
        return Response(status_code=503)

    app.add_exception_handler(WebhookRejectedError, WebhookRejectedError.handler)
    if hooks is not None:
        app.include_router(hooks_router(hooks))
    if payments is not None:
        app.include_router(payment_hooks_router(payments))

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
    # No tenant-context guard: the route lookups share this engine and run before the tenant is known
    # (channels/infra/routing.py). A tenant table still refuses a statement without a tenant (42501).
    engine = make_engine(DbTarget.gateway(settings), settings)
    sessions = make_session_factory(engine)
    platform_schema = settings.db_platform_schema
    store = SqlChannelRouteStore(engine, platform_schema)
    unrouted = UnroutedWebhooks(store)
    hooks = GatewayHooks(
        verifier=WebhookVerifier(
            {"meta": settings.meta_app_secrets, "razorpay": settings.razorpay_webhook_secrets},
            max_body_bytes=settings.webhook_max_body_bytes,
        ),
        channels=InboundChannels(ChannelRoutes(store), unrouted, sessions),
        crypto=build_crypto(settings, sessions, platform_schema),
        meta_verify_tokens=settings.meta_webhook_verify_token,
        telegram_keys=settings.telegram_webhook_keys,
    )
    # The payment route's own route caches, so unknown accounts never use the channels' budget.
    payments = PaymentHooks(hooks, ChannelRoutes(store), ChannelRoutes(store), unrouted)
    serve_http(
        "gateway",
        create_gateway_app(
            readiness=database_probe(engine), on_shutdown=engine.dispose, hooks=hooks, payments=payments
        ),
        host=HOST,
        port=settings.gateway_port,
        access_log=False,
        log_config=None,
        timeout_keep_alive=KEEP_ALIVE_SECONDS,
        **proxy_options(settings),
    )


if __name__ == "__main__":
    main()
