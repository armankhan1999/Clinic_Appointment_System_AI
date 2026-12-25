"""P1-S03-T01 (backend LLD 6.8): one command per process, `python -m clinic.entrypoints.<process>`.

The api keeps the Phase 1 app factory. The gateway serves its health and readiness checks; its webhook routes
come with P4-S04-T02. The worker refuses to start for a queue it cannot consume, or when events would be
published where nobody reads them (P4-S03-T01, P4-S01-T03; test_worker_polling.py tests its poll loops,
test_relay_loop.py its relay loop). Without queues it says plainly that it has no work and serves only its
health port (P1-S03-T02). The scheduler starts the runs of this release's jobs (P4-S03-T02; its loop is in
test_scheduler.py). migrate upgrades the platform history, then the tenant one. Nothing here opens a database
connection.
"""

import json
import subprocess
import sys
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.script import ScriptDirectory

from clinic.config import SchedulerSettings, WorkerSettings
from clinic.entrypoints import api, gateway, lifecycle, migrate, scheduler, worker
from clinic.entrypoints.startup import EXIT_CONFIG, load_settings
from clinic.patients.jobs import BackfillCounts
from clinic.shared.db import POOLED_ROUTE, DbRouter, UnitOfWork
from clinic.shared.events import EventSchema
from clinic.shared.jobs import Every, Job
from clinic.shared.messaging.envelope import Envelope
from clinic.shared.messaging.subscriptions import Subscription, subscriptions

from .test_config import make_settings

# Made-up values; no test here reaches a database.
GATEWAY_DB_PASSWORD = "made-up-gateway-password"


def log_events(output: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


async def ready() -> bool:
    return True


async def not_ready() -> bool:
    return False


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
    app = gateway.create_gateway_app(readiness=ready)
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
    app = gateway.create_gateway_app(readiness=ready)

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


@pytest.mark.parametrize(
    ("probe", "status", "body"), [(ready, 200, "ready"), (not_ready, 503, "unavailable")]
)
async def test_the_gateway_readiness_reflects_its_database(
    probe: Callable[[], Awaitable[bool]], status: int, body: str
) -> None:
    app = gateway.create_gateway_app(readiness=probe)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hooks.test") as c:
        response = await c.get("/readyz")
    assert (response.status_code, response.json()) == (status, {"status": body})


def test_the_gateway_process_listens_on_its_own_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server = ServerCall()
    monkeypatch.setattr("uvicorn.run", server)
    monkeypatch.setenv("META_APP_SECRETS", "made-up-meta-secret-for-start-0123456789")
    monkeypatch.setenv("DB_GATEWAY_PASSWORD", GATEWAY_DB_PASSWORD)
    monkeypatch.setenv("GATEWAY_PORT", "8092")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "10.0.0.0/16, 10.1.0.0/16")
    gateway.main()
    assert (server.kwargs["host"], server.kwargs["port"]) == ("127.0.0.1", 8092)
    assert (server.kwargs["proxy_headers"], server.kwargs["forwarded_allow_ips"]) == (
        True,
        ["10.0.0.0/16", "10.1.0.0/16"],
    )
    assert server.kwargs["access_log"] is False
    assert server.kwargs["timeout_graceful_shutdown"] == lifecycle.GRACEFUL_SHUTDOWN_SECONDS
    [started] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "process_started"]
    assert (started["process"], started["port"]) == ("gateway", 8092)


def test_a_process_with_invalid_configuration_exits_naming_variables_never_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("META_APP_SECRETS", "first-secret-value,second-secret-value,third-secret-value")
    monkeypatch.setenv("WEBHOOK_MAX_BODY_BYTES", "12")
    monkeypatch.setenv("DB_GATEWAY_PASSWORD", GATEWAY_DB_PASSWORD)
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


class RunProcess:
    """Stands in for `lifecycle.run_process`, run for real in test_lifecycle and test_graceful_shutdown."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int, object]] = []

    async def __call__(self, process: str, *, settings: object, port: int, work: object) -> int:
        self.calls.append((process, port, work))
        return 0


def test_a_worker_without_queues_says_it_has_no_work_and_serves_only_its_health_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run = RunProcess()
    monkeypatch.setattr(worker, "run_process", run)
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    monkeypatch.setenv("WORKER_HEALTH_PORT", "8093")
    assert worker.main([]) == 0
    assert run.calls == [("worker", 8093, lifecycle.no_work)]
    events = log_events(capsys.readouterr().out)
    assert [(e["event"], e["level"]) for e in events] == [
        ("process_started", "info"),
        ("process_has_no_work", "warning"),
    ]
    assert (events[0]["queues"], events[0]["health_port"]) == ([], 8093)
    assert events[1]["process"] == "worker"


@pytest.mark.parametrize(
    "queues", ["", "Inbox", "inbox messaging", "inbox-messaging,,x", "events,unknown", "events-ordered.fifo"]
)
def test_the_worker_refuses_names_that_are_not_queues(queues: str) -> None:
    with pytest.raises(SystemExit) as exited:
        worker.main(["--queues", queues])
    assert exited.value.code == 2


async def never_called(envelope: Envelope, uow: UnitOfWork) -> None:
    raise AssertionError


def subscribed(*queues: str) -> tuple[Subscription, ...]:
    """One handler on each queue, for an event that travels on all of them."""
    event = EventSchema("thing.happened", 1, "thing", {"thing_id": "id"}, queues, fifo_key="thing_id")
    return subscriptions(*(Subscription(f"tests.{queue}", queue, (event,), never_called) for queue in queues))


class RelayAndConsume:
    """Stands in for `worker.relay_and_consume`, run for real in tests/integration/test_outbox_relay.py."""

    def __init__(self) -> None:
        self.started: list[tuple[list[str], list[str]]] = []
        self.roles: list[str | None] = []
        self.maintenance: list[str | None] = []
        self.closers: list[int] = []

    async def __call__(
        self,
        settings: WorkerSettings,
        queues: Sequence[str],
        handlers: Sequence[Subscription],
        router: DbRouter,
        maintenance: DbRouter | None = None,
        closers: Sequence[Callable[[], Coroutine[Any, Any, None]]] = (),
    ) -> int:
        self.closers.append(len(closers))
        if maintenance is not None:
            self.maintenance.append(maintenance.engine_for(POOLED_ROUTE).url.username)
        self.started.append((list(queues), [each.name for each in handlers]))
        self.roles.append(router.engine_for(POOLED_ROUTE).url.username)
        return 0


@pytest.fixture
def relay_and_consume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> RelayAndConsume:
    monkeypatch.setenv("LOCAL_OBJECT_DIR", str(tmp_path))
    run = RelayAndConsume()
    monkeypatch.setattr(worker, "relay_and_consume", run)
    return run


def start_worker(argv: list[str], handlers: Sequence[Subscription]) -> int:
    """With these handlers only: the jobs of this release would bring their own."""
    return worker.main(argv, handlers=handlers, items=())


def refusals(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    refused = [e for e in log_events(capsys.readouterr().out) if e["event"] == "worker_refused"]
    assert {(e["level"], e["process"]) for e in refused} == {("error", "worker")}
    return refused


@pytest.mark.parametrize(
    ("argv", "variable"),
    [(["--queues", "inbox-messaging,events-ordered"], "jobs"), ([], " inbox-messaging , events-ordered ")],
)
def test_the_worker_refuses_to_start_for_a_queue_without_a_consumer(
    argv: list[str],
    variable: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    relay_and_consume: RelayAndConsume,
) -> None:
    """Started, it would look healthy while nothing consumed the queue. --queues replaces WORKER_QUEUES."""
    monkeypatch.setenv("WORKER_QUEUES", variable)
    assert start_worker(argv, ()) == EXIT_CONFIG
    assert start_worker(argv, subscribed("events-ordered")) == EXIT_CONFIG
    refused = refusals(capsys)
    assert [e["queues"] for e in refused] == [["inbox-messaging", "events-ordered"], ["inbox-messaging"]]
    assert all("no handler" in e["reason"] for e in refused)
    assert relay_and_consume.started == []


def test_the_worker_needs_a_poll_loop_for_every_queue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], relay_and_consume: RelayAndConsume
) -> None:
    monkeypatch.setenv("WORKER_CONCURRENCY", "1")
    queues = ("events", "events-ordered")
    assert start_worker(["--queues", ",".join(queues)], subscribed(*queues)) == EXIT_CONFIG
    [refused] = refusals(capsys)
    assert "WORKER_CONCURRENCY" in refused["reason"]
    assert relay_and_consume.started == []


def test_the_worker_refuses_to_publish_events_into_a_memory_nobody_reads(
    capsys: pytest.CaptureFixture[str], relay_and_consume: RelayAndConsume
) -> None:
    """The relay would mark them published, and the local queue would take them with it when it ends."""
    handlers = subscribed("events", "events-ordered")
    assert start_worker(["--queues", "events"], handlers) == EXIT_CONFIG
    [refused] = refusals(capsys)
    assert refused["queues"] == ["events-ordered"]
    assert "every other queue" in refused["reason"]
    assert relay_and_consume.started == []


def test_the_worker_needs_the_folder_that_stands_in_for_s3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], relay_and_consume: RelayAndConsume
) -> None:
    """Production refuses the setting (test_process_settings.py), and with it the in-memory queue."""
    monkeypatch.setenv("LOCAL_OBJECT_DIR", "")
    monkeypatch.delenv("LOCAL_OBJECT_DIR")
    assert start_worker(["--queues", "events-ordered"], subscribed("events-ordered")) == EXIT_CONFIG
    [refused] = refusals(capsys)
    assert "LOCAL_OBJECT_DIR" in refused["reason"]
    assert relay_and_consume.started == []


@pytest.mark.parametrize("argv", [["--queues", "events-ordered,events,events-ordered"], []])
def test_the_worker_relays_to_every_handler_and_consumes_its_queues_as_the_app_role(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    relay_and_consume: RelayAndConsume,
) -> None:
    """Without a list of queues it reads every queue that has a handler."""
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    handlers = subscribed("events-ordered", "events")
    assert start_worker(argv, handlers) == 0
    queues = ["events-ordered", "events"]
    assert relay_and_consume.started == [(queues, ["tests.events-ordered", "tests.events"])]
    [role] = relay_and_consume.roles
    assert role is not None
    assert role.split(".")[0] == "clinic_app"
    started = log_events(capsys.readouterr().out)[0]
    assert (started["event"], started["queues"]) == ("process_started", queues)


def test_by_default_the_worker_runs_this_release_s_handlers_on_the_queues_it_names_before_building_them(
    monkeypatch: pytest.MonkeyPatch, relay_and_consume: RelayAndConsume
) -> None:
    """The queues are known before any engine is made, so a refusal or an idle worker never builds one. With
    TELEGRAM_BOT_TOKEN set the clinic notices come too, and the runs of this release's jobs and timers always
    do."""
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:made-up-token-for-tests")
    monkeypatch.setenv("DB_MAINTENANCE_PASSWORD", "made-up-maintenance-password")
    assert worker.main([]) == 0
    handlers = [
        "channels.inbox",
        "payments.inbox",
        "channels.deliver",
        "channels.track_status",
        "assistant.turn",
        "assistant.settings_changed",
        "payments.receipt",
        "compliance.rights_export",
        "compliance.erasure",
        "channels.send_clinic_notice",
        "timers.run",
        "jobs.run",
        "jobs.run_maintenance",
    ]
    assert relay_and_consume.started == [([*worker.RELEASE_QUEUES, "jobs"], handlers)]


def test_the_relay_runs_before_the_first_handler_exists(relay_and_consume: RelayAndConsume) -> None:
    """Otherwise every event since the first release would come at once with the first handler."""
    assert start_worker([], ()) == 0
    assert relay_and_consume.started == [([], [])]


async def no_rows(_uow: UnitOfWork, _now: datetime) -> int:
    return 0


PURGE = Job("tests.purge", Every(minutes=1), "compliance", no_rows, role="maintenance")


def test_the_runs_of_jobs_have_their_handlers_and_those_of_maintenance_its_login(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], relay_and_consume: RelayAndConsume
) -> None:
    """Without the password the worker would start and then dead-letter every run of such a job."""
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    monkeypatch.setenv("DB_MAINTENANCE_PASSWORD", "")
    assert worker.main([], handlers=(), items=(PURGE,)) == EXIT_CONFIG
    [refused] = refusals(capsys)
    assert (refused["queues"], "DB_MAINTENANCE_PASSWORD" in refused["reason"]) == (["jobs"], True)
    assert relay_and_consume.started == []

    monkeypatch.setenv("DB_MAINTENANCE_PASSWORD", "made-up-maintenance-password")
    assert worker.main([], handlers=subscribed("events"), items=(PURGE,)) == 0
    assert relay_and_consume.started == [(["events", "jobs"], ["tests.events", "jobs.run_maintenance"])]
    assert [role.split(".")[0] for role in relay_and_consume.maintenance if role] == ["clinic_maintenance"]


def test_the_scheduler_names_its_jobs_and_starts_their_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    started: list[tuple[int, list[str]]] = []

    async def schedule(settings: SchedulerSettings, items: Sequence[Job]) -> int:
        started.append((settings.scheduler_health_port, [each.name for each in items]))
        return 0

    monkeypatch.setattr(scheduler, "schedule", schedule)
    monkeypatch.setenv("SCHEDULER_HEALTH_PORT", "8094")
    assert scheduler.main([], items=(PURGE,)) == 0
    assert started == [(8094, ["tests.purge"])]
    [line] = log_events(capsys.readouterr().out)
    assert (line["event"], line["process"]) == ("process_started", "scheduler")
    assert (line["jobs"], line["health_port"]) == (["tests.purge"], 8094)


@pytest.mark.parametrize(
    ("module", "variable"), [(worker, "WORKER_HEALTH_PORT"), (scheduler, "SCHEDULER_HEALTH_PORT")]
)
def test_a_health_port_below_1024_is_refused(
    module: Any, variable: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(variable, "80")
    with pytest.raises(SystemExit) as exited:
        module.main([])
    assert exited.value.code == EXIT_CONFIG


class UpgradeRecorder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail_on = fail_on

    def __call__(self, history: str, schema_set: str, target: str) -> None:
        self.calls.append((history, schema_set, target))
        if history == self.fail_on:
            raise RuntimeError("relation clinic.patients phone +12025550150")

    def backfill(self, settings: object, schema_set: str) -> BackfillCounts:
        self.calls.append(("backfill_account_holders", schema_set, "-"))
        if self.fail_on == "backfill":
            raise RuntimeError("patients phone +12025550150")
        return BackfillCounts(tenants=1, failed_tenants=["t"] if self.fail_on == "tenant_of_backfill" else [])


def test_migrate_upgrades_the_platform_history_then_the_tenant_history_then_backfills(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(migrate, "get_settings", make_settings)
    recorder = UpgradeRecorder()
    assert migrate.main(["--schema-set", "test"], upgrade=recorder, backfill=recorder.backfill) == 0
    assert recorder.calls == [
        ("platform", "test", "head"),
        ("tenant", "test", "head"),
        ("backfill_account_holders", "test", "-"),
    ]
    events = [e["event"] for e in log_events(capsys.readouterr().out)]
    assert events[0] == "process_started"
    assert events[-1] == "process_finished"


@pytest.mark.parametrize("fail_on", ["backfill", "tenant_of_backfill"])
def test_a_failed_backfill_fails_the_migration_job_without_the_error_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], fail_on: str
) -> None:
    monkeypatch.setattr(migrate, "get_settings", make_settings)
    recorder = UpgradeRecorder(fail_on=fail_on)
    assert migrate.main([], upgrade=recorder, backfill=recorder.backfill) == 1
    output = capsys.readouterr().out
    assert "+12025550150" not in output
    assert [e["event"] for e in log_events(output)][-1] == "backfill_failed"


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


def test_migrate_runs_as_a_module_and_prints_its_usage() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "clinic.entrypoints.migrate", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "--schema-set" in result.stdout


def test_with_a_bot_token_the_worker_also_sends_clinic_notices(
    relay_and_consume: RelayAndConsume, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P4-S01-T05: the notices that the bot sent until now."""
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    monkeypatch.setenv("DB_MAINTENANCE_PASSWORD", "made-up-maintenance-password")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:made-up-token-for-tests")
    monkeypatch.setenv("GEMINI_API_KEY", "")  # no model client: the chat assistant serves the menu
    monkeypatch.setenv("DB_AGENT_STATE_PASSWORD", "")  # checkpoints in memory: no pool to close
    assert worker.main([]) == 0
    [(queues, names)] = relay_and_consume.started
    assert "notifications" in queues
    assert "channels.send_clinic_notice" in names
    assert relay_and_consume.closers == [3]  # the bot's HTTP client and the two channel adapters' clients


def test_without_a_bot_token_clinic_notices_wait_and_the_worker_says_so(
    relay_and_consume: RelayAndConsume, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("WORKER_QUEUES", raising=False)
    monkeypatch.setenv("DB_MAINTENANCE_PASSWORD", "made-up-maintenance-password")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    assert worker.main([]) == 0
    [(queues, names)] = relay_and_consume.started
    # Phase 2 notices still go out through the channel adapters (P4-S07); only Phase 1's wait.
    assert "notifications" in queues
    assert "channels.deliver" in names
    assert "channels.send_clinic_notice" not in names
    [line] = [e for e in log_events(capsys.readouterr().out) if e["event"] == "clinic_notices_not_sent"]
    assert line["level"] == "warning"
