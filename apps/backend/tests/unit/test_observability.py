import json
import logging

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
