"""E10-S09-T04 (E10-S09-AC3; CTL-49, CTL-46): no API path sends an AI draft without a staff action.

Read from the code, not kept by hand: the one place that queues a message as staff is `Inbox.reply`, which
records the staff id on the message; over every app's route table the one endpoint that reaches it is the
staff reply endpoint, declared for a staff session with the reply permission. The draft endpoint only
suggests: the drafts module cannot write a message at all.
"""

import ast
import inspect
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import get_type_hints

from fastapi.routing import APIRoute

import clinic
from clinic.channels.api import staff as channel_staff
from clinic.shared.api.endpoint import spec_of

from .test_request_route_table import _routes, all_apps

SRC = Path(clinic.__file__).parent
STAFF_SEND = ("channels/app/inbox.py", "Inbox.reply")
REPLY_ROUTE = "api POST /api/v1/conversations/{conversation_id}/messages"
DRAFTS = SRC / "assistant/app/drafts.py"


def _calls(tree: ast.AST, scope: str = "") -> Iterator[tuple[str, ast.Call]]:
    """Every call with the qualified name of the class and function it sits in."""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            yield from _calls(node, f"{scope}.{node.name}" if scope else node.name)
        else:
            if isinstance(node, ast.Call):
                yield scope, node
            yield from _calls(node, scope)


def _keyword(call: ast.Call, name: str) -> str | None:
    found = next((k.value for k in call.keywords if k.arg == name), None)
    return None if found is None else ast.unparse(found)


def test_only_the_inbox_reply_queues_a_message_as_staff_and_it_records_who() -> None:
    senders = {
        (path.relative_to(SRC).as_posix(), scope): call
        for path in SRC.rglob("*.py")
        for scope, call in _calls(ast.parse(path.read_text(encoding="utf-8")))
        if _keyword(call, "sender_kind") == "'staff'"
    }
    assert set(senders) == {STAFF_SEND}
    assert _keyword(senders[STAFF_SEND], "staff_user_id") == "principal.user_id"


def test_the_staff_reply_endpoint_is_the_only_route_that_reaches_it() -> None:
    reaching = {}
    for name, app in all_apps().items():
        for path, context in _routes(app):
            route = context.original_route
            if not isinstance(route, APIRoute):
                continue
            source = textwrap.dedent(inspect.getsource(inspect.unwrap(route.endpoint)))
            if any(ast.unparse(call.func).endswith("inbox.reply") for _, call in _calls(ast.parse(source))):
                for method in route.methods or ():
                    reaching[f"{name} {method} {path}"] = route.endpoint

    assert list(reaching) == [REPLY_ROUTE]
    endpoint = reaching[REPLY_ROUTE]
    spec = spec_of(endpoint)
    assert spec is not None
    assert spec.auth == "staff"
    principal = get_type_hints(inspect.unwrap(endpoint), include_extras=True)["principal"]
    assert principal == channel_staff.Replier  # requires(Permission.CONVERSATIONS_REPLY)


def test_a_draft_cannot_send_itself() -> None:
    tree = ast.parse(DRAFTS.read_text(encoding="utf-8"))
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names
    }
    assert "Outbound" not in imported
    for scope, call in _calls(tree):
        target = ast.unparse(call.func)
        assert not target.endswith((".reply", "outbound.send")), f"{scope} calls {target}"
        if target == "insert":
            assert ast.unparse(call.args[0]) != "Message", f"{scope} inserts a message"
