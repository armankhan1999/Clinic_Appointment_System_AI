import importlib
import json
import logging
import threading

import pytest
import structlog

from clinic.observability import bind_request_id, configure_logging, new_request_id, request_id_var


def _last_json_line(captured: str) -> dict[str, object]:
    lines = [line for line in captured.splitlines() if line.strip()]
    parsed: dict[str, object] = json.loads(lines[-1])
    return parsed


def test_log_lines_are_json_with_request_id(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    with bind_request_id("req-12345678"):
        structlog.get_logger("test").info("tool_called", tool="list_doctors", latency_ms=12)
    event = _last_json_line(capsys.readouterr().out)
    assert event["event"] == "tool_called"
    assert event["request_id"] == "req-12345678"
    assert event["tool"] == "list_doctors"
    assert event["level"] == "info"
    assert "timestamp" in event


def test_request_id_is_unbound_after_context(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    with bind_request_id("req-abcdefgh"):
        assert request_id_var.get() == "req-abcdefgh"
    assert request_id_var.get() is None
    structlog.get_logger("test").info("after")
    assert "request_id" not in _last_json_line(capsys.readouterr().out)


def test_sensitive_keys_are_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    structlog.get_logger("test").info("oops", phone="+919876543210", text="I have chest pain", token="abc")
    event = _last_json_line(capsys.readouterr().out)
    assert event["phone"] == "[redacted]"
    assert event["text"] == "[redacted]"
    assert event["token"] == "[redacted]"


def _is_secret(annotation: object) -> bool:
    from typing import get_args

    from pydantic import SecretStr

    return annotation is SecretStr or any(_is_secret(argument) for argument in get_args(annotation))


def test_every_secret_setting_name_is_a_redacted_log_key(capsys: pytest.CaptureFixture[str]) -> None:
    """LLD 6.11 and 11.2: the redaction list is extended with the name of every secret setting."""
    from clinic.config import (
        DatabaseSettings,
        GatewaySettings,
        ProcessSettings,
        SchedulerSettings,
        Settings,
        WorkerSettings,
    )
    from clinic.observability import SENSITIVE_KEYS

    names = {
        name
        for cls in (
            ProcessSettings,
            DatabaseSettings,
            Settings,
            GatewaySettings,
            WorkerSettings,
            SchedulerSettings,
        )
        for name, field in cls.model_fields.items()
        if _is_secret(field.annotation)
    }
    assert {"auth_secret", "meta_app_secrets", "razorpay_webhook_secrets", "db_gateway_password"} <= names
    assert names - SENSITIVE_KEYS == set()
    configure_logging("INFO")
    structlog.get_logger("test").info("oops", meta_app_secrets="made-up-meta-secret-in-a-log-line")
    event = _last_json_line(capsys.readouterr().out)
    assert event["meta_app_secrets"] == "[redacted]"


def test_http_client_loggers_cannot_leak_bot_token_urls() -> None:
    configure_logging("DEBUG")
    for name in ("httpx", "httpcore"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


def test_new_request_ids_are_unique_and_header_safe() -> None:
    ids = {new_request_id() for _ in range(100)}
    assert len(ids) == 100
    assert all(len(i) == 32 and i.isalnum() for i in ids)


def _raise_with_personal_data() -> None:
    raise ValueError("patient +12025550150 Asha Rao said: chest pain")


def test_safe_exception_fields_keep_location_but_drop_the_message() -> None:
    from clinic.observability import safe_exception_fields

    try:
        _raise_with_personal_data()
    except ValueError as exc:
        fields = safe_exception_fields(exc)
    rendered = repr(fields)
    assert fields["error"] == "ValueError"
    assert any("_raise_with_personal_data" in frame for frame in fields["where"])
    for leaked in ("2025550150", "Asha", "chest pain"):
        assert leaked not in rendered


def test_engine_hides_sql_parameters_in_errors() -> None:
    from clinic.config import DbTarget
    from clinic.db.session import make_engine

    from .test_config import make_settings

    settings = make_settings(db_ssl="disable")
    engine = make_engine(DbTarget.test(settings), settings, null_pool=True)
    assert engine.sync_engine.hide_parameters is True


def _database_error() -> BaseException:
    """A CHECK violation as asyncpg raises it inside a definer function, wrapped by SQLAlchemy."""
    from sqlalchemy.exc import IntegrityError

    # asyncpg ships no type information; the module is a dependency of the engine.
    postgres_error = importlib.import_module("asyncpg").PostgresError
    fields = {
        "C": "23514",
        "M": 'new row for relation "staff_sessions" violates check constraint "ck_staff_sessions_revoked"',
        "D": "Failing row contains (sub-asha-rao, 203.0.113.7, Mozilla/5.0 secret-row-value).",
        "n": "ck_staff_sessions_revoked",
    }
    statement = "UPDATE staff_sessions SET revoke_reason = $1"
    try:
        try:
            raise postgres_error.new(fields)
        except postgres_error as error:
            raise IntegrityError(statement, None, error) from error
    except IntegrityError as wrapped:
        return wrapped


def test_database_error_detail_never_reaches_a_log_line(capsys: pytest.CaptureFixture[str]) -> None:
    """A database error's DETAIL can quote a stored row (review M3); logs keep its code and constraint."""
    configure_logging("INFO")
    error = _database_error()
    structlog.get_logger("test").error("database_failed", exc_info=error)
    from_structlog = capsys.readouterr().out
    logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=error)
    from_stdlib = capsys.readouterr().out
    for out in (from_structlog, from_stdlib):
        for leaked in (
            "Failing row",
            "sub-asha-rao",
            "203.0.113.7",
            "secret-row-value",
            "revoke_reason = $1",
        ):
            assert leaked not in out
        assert "sqlstate=23514 constraint=ck_staff_sessions_revoked" in out
        assert "test_observability.py" in out
    assert json.loads(from_structlog)["event"] == "database_failed"


def _fail_warm_up() -> None:
    raise RuntimeError("cache warm-up failed")


def test_other_exceptions_keep_their_message_in_logs(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")
    try:
        _fail_warm_up()
    except RuntimeError as error:
        structlog.get_logger("test").error("startup_failed", exc_info=error)
        logging.getLogger("uvicorn.error").error("startup", exc_info=error)
    assert capsys.readouterr().out.count("RuntimeError: cache warm-up failed") == 2


_LEAKS = ("Failing row", "sub-asha-rao", "203.0.113.7", "secret-row-value")
_KEPT = "sqlstate=23514 constraint=ck_staff_sessions_revoked"


def _raised[E: BaseException](error: E, cause: BaseException | None = None) -> E:
    """`error` as an except block receives it: with a traceback and, when given, its cause."""
    try:
        raise error from cause
    except type(error) as caught:
        caught.__suppress_context__ = cause is not None
        return caught


def _postgres_error(cause: BaseException | None = None) -> Exception:
    """asyncpg's error for a CHECK violation, its DETAIL quoting the stored row."""
    postgres_error = importlib.import_module("asyncpg").PostgresError
    fields = {
        "C": "23514",
        "M": 'new row for relation "staff_sessions" violates check constraint "ck_staff_sessions_revoked"',
        "D": "Failing row contains (sub-asha-rao, 203.0.113.7, Mozilla/5.0 secret-row-value).",
        "n": "ck_staff_sessions_revoked",
    }
    error: Exception = _raised(postgres_error.new(fields), cause)
    return error


def _log_both_ways(error: BaseException) -> None:
    structlog.get_logger("test").error("task_group_failed", exc_info=error)
    logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=error)


def _logged_lines(capsys: pytest.CaptureFixture[str], error: BaseException) -> list[str]:
    """The structlog line and the standard-library line; fails, rather than hangs, if logging never ends."""
    configure_logging("INFO")
    worker = threading.Thread(target=_log_both_ways, args=(error,), daemon=True)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive(), "logging the exception did not finish"
    out = capsys.readouterr().out
    structlog_line, stdlib_text = out.split("\n", 1)
    assert json.loads(structlog_line)["event"] == "task_group_failed"
    return [structlog_line, stdlib_text]


def test_a_database_error_inside_an_exception_group_keeps_only_its_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """asyncio.TaskGroup and anyio raise exception groups; a database error in one is redacted too."""
    group = _raised(ExceptionGroup("unhandled errors in a TaskGroup", [_postgres_error()]))
    for out in _logged_lines(capsys, group):
        for leaked in _LEAKS:
            assert leaked not in out
        assert out.count(_KEPT) == 1
        assert "ExceptionGroup: unhandled errors in a TaskGroup (1 sub-exception)" in out


def test_a_database_error_in_a_nested_group_keeps_only_its_code(capsys: pytest.CaptureFixture[str]) -> None:
    """A group inside a group: one database error raised from another exception, one as another's cause."""
    from_other = _postgres_error(cause=_raised(KeyError("slot")))
    gave_up = _raised(RuntimeError("retry gave up"), cause=_database_error())
    inner = _raised(ExceptionGroup("inner", [from_other, gave_up]))
    outer = _raised(BaseExceptionGroup("outer", [_raised(ValueError("validation failed")), inner]))
    for out in _logged_lines(capsys, outer):
        for leaked in (*_LEAKS, "revoke_reason = $1"):
            assert leaked not in out
        # from_other, then the asyncpg error and SQLAlchemy's wrapper behind gave_up.
        assert out.count(_KEPT) == 3
        for kept in ("KeyError: 'slot'", "RuntimeError: retry gave up", "ValueError: validation failed"):
            assert kept in out


def test_cyclic_exception_links_still_end_and_stay_redacted(capsys: pytest.CaptureFixture[str]) -> None:
    """A __context__ loop, directly and through a group's member, ends the walk instead of looping forever."""
    database = _postgres_error()
    reset = _raised(RuntimeError("pool reset"))
    database.__context__, reset.__context__ = reset, database
    member = _postgres_error()
    group = _raised(ExceptionGroup("loop", [member]))
    member.__context__ = group
    for error in (reset, group):
        for out in _logged_lines(capsys, error):
            for leaked in _LEAKS:
                assert leaked not in out
            assert out.count(_KEPT) == 1
    assert "RuntimeError: pool reset" in "".join(_logged_lines(capsys, reset))
