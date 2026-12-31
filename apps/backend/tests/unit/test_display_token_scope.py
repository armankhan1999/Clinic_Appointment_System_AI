"""E13-S04-T06 (CTL-15, E13-S04-AC4): a waiting-hall TV's device token opens nothing but the TV's own calls.

Every route of the real app that is not public or a webhook is called with only the `display_device` cookie
and must refuse it (401, or 403 where the CSRF check of a cookie session comes first) before any service runs;
and no module but the TV's own routes reads that cookie.
"""

import re
from pathlib import Path

from fastapi.routing import APIRoute, iter_route_contexts

from clinic.scheduling.api.displays import DEVICE_COOKIE
from clinic.shared.api.endpoint import spec_of

from .strict_api import ANY_ID, strict_api

SRC = Path(__file__).resolve().parents[2] / "src" / "clinic"
READS_COOKIE = re.compile(r"cookies(?:\.get\(|\[)\s*(?:DEVICE_COOKIE|[\"']display_device[\"'])")
# Liveness and readiness carry no data and take no credentials by design.
OPEN = {"GET /healthz", "GET /readyz"}
TV_ROUTES = {
    "POST /api/v1/display-devices/{device_id}/pairing-codes",
    "GET /api/v1/queue/display",
    "GET /api/v1/queue/display/events",
}


async def test_the_device_cookie_is_refused_by_every_route_that_is_not_public() -> None:
    api = strict_api(signed_in=False)
    api.client.cookies.set(DEVICE_COOKIE, "a-device-token-of-a-paired-screen")
    checked: list[str] = []
    public: set[str] = set()
    for context in iter_route_contexts(api.app.routes):
        route = context.original_route
        if not isinstance(route, APIRoute):
            continue
        spec = spec_of(route.endpoint)
        path = "/".join(ANY_ID if part.startswith("{") else part for part in (context.path or "").split("/"))
        for method in context.methods or ():
            label = f"{method} {context.path}"
            if (spec is not None and spec.auth in ("public", "webhook")) or label in OPEN:
                public.add(label)
                continue
            answer = await api.client.request(method, path, headers={"Idempotency-Key": "device-probe-0001"})
            assert answer.status_code in (401, 403), f"{label}: {answer.status_code} to a device token"
            checked.append(label)
    assert public >= TV_ROUTES, "the TV's own routes are the public ones that read the cookie"
    assert len(checked) > 150, f"only {len(checked)} routes were called"
    assert api.calls == [], "no service ran for a device token"


def test_only_the_tv_routes_read_the_device_cookie() -> None:
    readers = sorted(
        str(path.relative_to(SRC)).replace("\\", "/")
        for path in SRC.rglob("*.py")
        if READS_COOKIE.search(path.read_text(encoding="utf-8"))
    )
    assert readers == ["scheduling/api/displays.py"]
