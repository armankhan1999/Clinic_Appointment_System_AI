"""Routes that reject what an endpoint does not declare (P7-S10-AC1).

FastAPI ignores query parameters and bodies that an endpoint declares no model for. `StrictRoute` gives such
an endpoint an empty model, so `?page=2` on an endpoint without pages is a 422 and not a silent surprise. The
empty models are dependencies, so a missing session or role still answers 401 or 403 first.
"""

from collections.abc import Callable, Iterator, Sequence
from typing import Annotated, Any

from fastapi import Body, Depends, Query, params
from fastapi.dependencies.models import Dependant
from fastapi.dependencies.utils import get_dependant, get_parameterless_sub_dependant
from fastapi.routing import APIRoute
from starlette.routing import compile_path

from clinic.shared.api.schemas import QueryParams, RequestBody

METHODS_WITHOUT_BODY = frozenset({"GET", "HEAD", "OPTIONS"})


class NoQuery(QueryParams):
    """The endpoint takes no query parameters."""


class NoBody(RequestBody):
    """The endpoint takes no body fields."""


async def _no_query(query: Annotated[NoQuery, Query()]) -> None: ...


async def _no_body(body: Annotated[NoBody | None, Body()] = None) -> None: ...


def _with_children(dependant: Dependant) -> Iterator[Dependant]:
    yield dependant
    for child in dependant.dependencies:
        yield from _with_children(child)


class StrictRoute(APIRoute):
    """Use as `APIRouter(route_class=StrictRoute)` on every router that staff or patients call."""

    def __init__(
        self,
        path: str,
        endpoint: Callable[..., Any],
        *,
        dependencies: Sequence[params.Depends] | None = None,
        methods: set[str] | list[str] | None = None,
        **options: Any,
    ) -> None:
        own = list(dependencies or ())
        _, template, _ = compile_path(path)
        roots = [get_dependant(path=template, call=endpoint)]
        roots += [get_parameterless_sub_dependant(depends=depends, path=template) for depends in own]
        parts = [part for root in roots for part in _with_children(root)]
        if not any(part.query_params for part in parts):
            own.append(Depends(_no_query))
        if not set(methods or {"GET"}) <= METHODS_WITHOUT_BODY and not any(p.body_params for p in parts):
            own.append(Depends(_no_body))
        super().__init__(path, endpoint, dependencies=own, methods=methods, **options)


class Phase1Route(StrictRoute):
    """An endpoint of Phase 1. Its problem details also carry the `{"error": ...}` envelope, which the
    dashboard reads until it parses problem details (frontend 12.13); an endpoint moves by leaving this class.
    """
