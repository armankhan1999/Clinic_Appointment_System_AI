"""P1-S03-T01 (backend LLD 6.8): one command per process, `python -m clinic.entrypoints.<process>`.

The api keeps the Phase 1 app factory. The gateway serves its health check; its webhook routes come with
P4-S04-T02. The worker and the scheduler start, say plainly that nothing is built for them yet and exit
non-zero (their loops come with P4-S02, P4-S03). migrate upgrades the platform history, then the tenant one.
Nothing here opens a database connection.
"""

import json
import subprocess
import sys
from typing import Any

import httpx
import pytest
from alembic.script import ScriptDirectory

from clinic.entrypoints import api, gateway, migrate, scheduler, worker
from clinic.entrypoints.startup import EXIT_CONFIG, EXIT_UNAVAILABLE, load_settings

from .test_config import make_settings


def log_events(output: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


class ServerCall:
    def __init__(self) -> None:
        self.args: tuple[Any, ...] = ()
        self.kwargs: dict[str, Any] = {}

    def __call__(self, *args: Any, **kwargs: Any) -> None:
        self.args, self.kwargs = args, kwargs


def test_the_api_process_serves_the_phase_1_app_factory(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = ServerCall()
    monkeypatch.setattr("uvicorn.run", server)
    monkeypatch.setattr(
        api, "get_settings", lambda: make_settings(api_port=8091, forwarded_allow_ips="10.0.0.0/16")
    )
    api.main()
    assert server.args == ("clinic.api.app:create_app",)
    assert (server.kwargs["factory"], server.kwargs["host"], server.kwargs["port"]) == (
        True,
        "127.0.0.1",
        8091,
    )
    # Passed explicitly, so uvicorn never falls back to reading FORWARDED_ALLOW_IPS on its own.
    assert (server.kwargs["proxy_headers"], server.kwargs["forwarded_allow_ips"]) == (True, ["10.0.0.0/16"])
    [started] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "process_started"]
    assert (started["process"], started["port"]) == ("api", 8091)


def test_clinic_api_still_starts_the_same_way() -> None:
    from clinic.api import __main__ as phase_1_main

    assert phase_1_main.main is api.main
    assert phase_1_main.serve_options is api.serve_options


async def test_the_gateway_app_answers_its_health_check_and_exposes_no_docs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from clinic.observability import configure_logging

    configure_logging("INFO")
    app = gateway.create_gateway_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hooks.test") as c:
        health = await c.get("/healthz")
        docs = [await c.get(path) for path in ("/openapi.json", "/docs", "/redoc")]
    assert (health.status_code, health.json()) == (200, {"status": "ok"})
    assert [response.status_code for response in docs] == [404, 404, 404]
    [request] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "http_request"][:1]
    assert (request["path"], request["status"]) == ("/healthz", 200)
    assert len(str(request["request_id"])) == 32


async def test_an_unhandled_gateway_error_is_a_bare_500_without_internals(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from clinic.observability import configure_logging

    configure_logging("INFO")
    app = gateway.create_gateway_app()

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret detail +12025550150")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://hooks.test") as c:
        response = await c.get("/boom")
    assert (response.status_code, response.content) == (500, b"")
    output = capsys.readouterr().out
    assert "secret detail" not in output
    assert [e["error"] for e in log_events(output) if e["event"] == "http_unhandled_error"] == [
        "RuntimeError"
    ]


def test_the_gateway_process_listens_on_its_own_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = ServerCall()
    monkeypatch.setattr("uvicorn.run", server)
    monkeypatch.setenv("META_APP_SECRETS", "made-up-meta-secret-for-start-0123456789")
    monkeypatch.setenv("GATEWAY_PORT", "8092")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.0.0.0/16, 10.1.0.0/16")
    gateway.main()
    assert (server.kwargs["host"], server.kwargs["port"]) == ("127.0.0.1", 8092)
    assert (server.kwargs["proxy_headers"], server.kwargs["forwarded_allow_ips"]) == (
        True,
        ["10.0.0.0/16", "10.1.0.0/16"],
    )
    assert server.kwargs["access_log"] is False
    [started] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "process_started"]
    assert (started["process"], started["port"]) == ("gateway", 8092)


def test_a_process_with_invalid_configuration_exits_naming_variables_never_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("META_APP_SECRETS", "first-secret-value,second-secret-value,third-secret-value")
    monkeypatch.setenv("WEBHOOK_MAX_BODY_BYTES", "12")
    with pytest.raises(SystemExit) as exited:
        gateway.main()
    assert exited.value.code == EXIT_CONFIG
    output = capsys.readouterr()
    assert "secret-value" not in output.out + output.err
    [invalid] = [e for e in log_events(output.out) if e["event"] == "process_config_invalid"]
    assert invalid["process"] == "gateway"
    assert {problem["variable"] for problem in invalid["problems"]} == {
        "META_APP_SECRETS",
        "WEBHOOK_MAX_BODY_BYTES",
    }


def test_an_unknown_log_level_exits_with_the_configuration_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from clinic.config import ProcessSettings

    monkeypatch.setenv("LOG_LEVEL", "VERBOSE")
    with pytest.raises(SystemExit) as exited:
        load_settings("worker", ProcessSettings)
    assert exited.value.code == EXIT_CONFIG
    [invalid] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "process_config_invalid"]
    assert invalid["problems"] == [{"variable": "LOG_LEVEL", "type": "literal_error"}]


def test_an_empty_trusted_proxy_list_turns_proxy_headers_off(monkeypatch: pytest.MonkeyPatch) -> None:
    from clinic.config import ProcessSettings
    from clinic.entrypoints.startup import proxy_options

    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "")
    settings = ProcessSettings(_env_file=None, env="production")
    assert proxy_options(settings) == {"proxy_headers": False, "forwarded_allow_ips": []}


def test_load_settings_reconfigures_logging_at_the_configured_level(monkeypatch: pytest.MonkeyPatch) -> None:
    import logging

    from clinic.config import ProcessSettings
    from clinic.observability import configure_logging

    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    try:
        settings = load_settings("worker", ProcessSettings)
        assert settings.log_level == "WARNING"
        assert logging.getLogger().getEffectiveLevel() == logging.WARNING
    finally:
        configure_logging("INFO")


def test_the_worker_starts_reports_it_has_no_consumers_and_exits_non_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert worker.main(["--queues", "inbox-messaging,inbox-payments"]) == EXIT_UNAVAILABLE
    events = log_events(capsys.readouterr().out)
    assert [e["event"] for e in events] == ["process_started", "process_has_no_work"]
    assert events[0]["queues"] == ["inbox-messaging", "inbox-payments"]
    assert events[1]["process"] == "worker"


@pytest.mark.parametrize("queues", ["", "Inbox", "inbox messaging", "inbox-messaging,,x"])
def test_the_worker_refuses_malformed_queue_names(queues: str) -> None:
    with pytest.raises(SystemExit) as exited:
        worker.main(["--queues", queues])
    assert exited.value.code == 2


def test_the_scheduler_starts_reports_it_has_no_schedule_and_exits_non_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert scheduler.main([]) == EXIT_UNAVAILABLE
    events = log_events(capsys.readouterr().out)
    assert [(e["event"], e["process"]) for e in events] == [
        ("process_started", "scheduler"),
        ("process_has_no_work", "scheduler"),
    ]


class UpgradeRecorder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail_on = fail_on

    def __call__(self, history: str, schema_set: str, target: str) -> None:
        self.calls.append((history, schema_set, target))
        if history == self.fail_on:
            raise RuntimeError("relation clinic.patients phone +12025550150")


def test_migrate_upgrades_the_platform_history_then_the_tenant_history(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate, "get_settings", make_settings)
    recorder = UpgradeRecorder()
    assert migrate.main(["--schema-set", "test"], upgrade=recorder) == 0
    assert recorder.calls == [("platform", "test", "head"), ("tenant", "test", "head")]
    events = [e["event"] for e in log_events(capsys.readouterr().out)]
    assert events[0] == "process_started"
    assert events[-1] == "process_finished"


def test_a_failed_migration_exits_non_zero_without_the_error_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate, "get_settings", make_settings)
    recorder = UpgradeRecorder(fail_on="platform")
    assert migrate.main([], upgrade=recorder) == 1
    assert recorder.calls == [("platform", "dev", "head")]
    output = capsys.readouterr().out
    assert "+12025550150" not in output
    [failed] = [e for e in log_events(output) if e["event"] == "migration_failed"]
    assert (failed["history"], failed["error"]) == ("platform", "RuntimeError")


def test_migrate_refuses_an_unknown_schema_set() -> None:
    with pytest.raises(SystemExit) as exited:
        migrate.main(["--schema-set", "prod"], upgrade=UpgradeRecorder())
    assert exited.value.code == 2


MIGRATIONS = migrate.BACKEND_DIR / "migrations"


def heads_in_versions_folder(history: str) -> list[str]:
    """The history's heads read from its own versions folder, without alembic.ini, so a new revision needs
    no edit here."""
    folder = MIGRATIONS / history / "versions"
    return ScriptDirectory(str(MIGRATIONS), version_locations=[str(folder)]).get_heads()


@pytest.mark.parametrize("history", migrate.HISTORIES)
def test_migrate_reads_each_history_from_alembic_ini(history: str) -> None:
    config = migrate.alembic_config(history, "dev")
    assert config.get_main_option("history") == history
    assert config.cmd_opts is not None
    assert config.cmd_opts.x == ["schema_set=dev"]
    expected = heads_in_versions_folder(history)
    assert len(expected) == 1, f"{history} must have one head, not {expected}"
    assert ScriptDirectory.from_config(config).get_heads() == expected


def test_the_platform_and_tenant_histories_are_separate() -> None:
    platform, tenant = (heads_in_versions_folder(history) for history in ("platform", "tenant"))
    assert platform != tenant


@pytest.mark.parametrize(("module", "code"), [("worker", EXIT_UNAVAILABLE), ("scheduler", EXIT_UNAVAILABLE)])
def test_each_process_runs_as_a_module(module: str, code: int) -> None:
    result = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", f"clinic.entrypoints.{module}"], capture_output=True, text=True, check=False
    )
    assert result.returncode == code
    assert next(e["event"] for e in log_events(result.stdout)) == "process_started"


def test_migrate_runs_as_a_module_and_prints_its_usage() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "clinic.entrypoints.migrate", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "--schema-set" in result.stdout
