"""P2-S07-T03 (backend LLD 6.2): every route declares its caller, plan feature, idempotency and rate-limit
class with `@endpoint`, and every Phase 1 endpoint stays in every plan, so tenant 1 keeps all of them.

FastAPI's documentation pages and the health checks are not API endpoints; everything else is.
"""

from fastapi import FastAPI
from fastapi.routing import APIRoute

from clinic.shared.api.endpoint import EndpointSpec, endpoint, spec_of

from ..revisions import platform_revision
from .test_request_route_table import PHASE2_ENDPOINTS, _routes, all_apps

# FastAPI's documentation pages, and the load balancer's health checks, which are not part of the API.
NOT_ENDPOINTS = ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/healthz", "/readyz")
SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
# Phase 1's staff endpoints and their homes (backend LLD 7.8): none is gated by a plan.
PHASE1_MODULES = ("clinic.api.routes_staff", "clinic.api.routes_admin")
# E01-S04 replaced two of them with the roster routes, on the same paths.
PHASE1_MOVED = {"GET /api/v1/doctors/{doctor_id}/schedule", "PUT /api/v1/doctors/{doctor_id}/schedule"}


def declared(app: FastAPI) -> dict[str, tuple[set[str], str, EndpointSpec | None]]:
    """{"<methods> <path>": (methods, module, spec)} for every route of ours."""
    found = {}
    for path, context in _routes(app):
        route = context.original_route
        if not isinstance(route, APIRoute) or path.endswith(NOT_ENDPOINTS):
            continue
        methods = set(route.methods or ())
        found[f"{'/'.join(sorted(methods))} {path}"] = (
            methods,
            route.endpoint.__module__,
            spec_of(route.endpoint),
        )
    return found


def test_every_route_declares_its_endpoint_metadata() -> None:
    missing = [
        f"{name} {key}"
        for name, app in all_apps().items()
        for key, (_, _, spec) in declared(app).items()
        if spec is None
    ]
    assert missing == [], "add @endpoint(...) below the router decorator:\n" + "\n".join(missing)


def test_a_read_has_nothing_to_make_safe() -> None:
    wrong = [
        f"{name} {key}: idempotency {spec.idempotency!r}"
        for name, app in all_apps().items()
        for key, (methods, _, spec) in declared(app).items()
        if spec is not None and methods <= SAFE and spec.idempotency != "none"
    ]
    assert wrong == [], "\n".join(wrong)


def test_declared_features_are_switches_of_the_catalogue() -> None:
    """A gate names a switch of backend LLD 11.3 by its code, never a limit or a meter."""
    p003 = platform_revision("p003_entitlements")
    switches = {code for code, kind, *_ in p003.SEED_FEATURES if kind == "switch"}
    unknown = [
        f"{name} {key}: {spec.entitlement}"
        for name, app in all_apps().items()
        for key, (_, _, spec) in declared(app).items()
        if spec is not None and spec.entitlement is not None and spec.entitlement not in switches
    ]
    assert unknown == [], "\n".join(unknown)


def test_tenant_one_keeps_every_phase1_endpoint() -> None:
    """Tenant 1 is on the Clinic plan (platform revision p009), which grants no switch: a Phase 1 endpoint
    that named a feature would be refused to it."""
    phase1 = {
        key: spec
        for key, (_, module, spec) in declared(all_apps()["api"]).items()
        if (module in PHASE1_MODULES or key in PHASE1_MOVED) and key not in PHASE2_ENDPOINTS
    }
    assert len(phase1) == 32, "the staff and admin endpoints of Phase 1 (backend LLD 7.8)"
    gated = sorted(key for key, spec in phase1.items() if spec is None or spec.entitlement is not None)
    assert gated == []


def test_the_declaration_leaves_the_function_unchanged() -> None:
    async def handler() -> int:
        return 1

    marked = endpoint(auth="staff", entitlement=None, idempotency="none", rate_limit="R")(handler)
    assert marked is handler
    assert spec_of(handler) == EndpointSpec("staff", None, "none", "R")
    assert spec_of(lambda: None) is None
