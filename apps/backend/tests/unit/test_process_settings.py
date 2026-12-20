"""Per-process settings (backend LLD 6.11, 11.2): a shared base, the database connection every process reads,
and each process's own class.

The gateway reads its webhook secrets from the environment, two values during rotation (LLD 7.6, 11.2), and
never needs a Phase 1 variable such as TELEGRAM_BOT_TOKEN to start. It reaches the database as clinic_gateway,
never as clinic_app; the worker and the scheduler as clinic_app (LLD 11.2), each with its own health port.
"""

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from clinic.config import (
    DatabaseSettings,
    DbTarget,
    GatewaySettings,
    ProcessSettings,
    SchedulerSettings,
    Settings,
    WorkerSettings,
)

# Made-up values; every webhook secret needs 32+ characters.
META_NEW = "meta-app-secret-new-value-0123456789"
META_OLD = "meta-app-secret-old-value-0123456789"
RZP_NEW = "razorpay-webhook-secret-new-0123456789"
RZP_OLD = "razorpay-webhook-secret-old-0123456789"
GATEWAY_DB_PASSWORD = "made-up-gateway-password"
APP_DB_PASSWORD = "made-up-app-password"


def gateway_settings(**overrides: Any) -> GatewaySettings:
    values: dict[str, Any] = {
        "env": "test",
        "meta_app_secrets": META_NEW,
        "db_host": "db.example.test",
        "db_gateway_password": GATEWAY_DB_PASSWORD,
    }
    values.update(overrides)
    return GatewaySettings(_env_file=None, **values)


def test_every_process_class_shares_the_process_base_and_the_database_connection() -> None:
    assert {"env", "log_level"} <= set(ProcessSettings.model_fields)
    assert {"db_host", "db_port", "db_name", "db_ssl", "db_schema"} <= set(DatabaseSettings.model_fields)
    for cls in (Settings, GatewaySettings, WorkerSettings, SchedulerSettings):
        assert issubclass(cls, DatabaseSettings)


def test_the_gateway_starts_without_phase_1_variables_or_the_app_role(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "CLINIC_TIMEZONE", "AUTH_SECRET", "DB_APP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("META_APP_SECRETS", META_NEW)
    monkeypatch.setenv("DB_HOST", "db.example.test")
    monkeypatch.setenv("DB_GATEWAY_PASSWORD", GATEWAY_DB_PASSWORD)
    settings = GatewaySettings(_env_file=None)
    assert [secret.get_secret_value() for secret in settings.meta_app_secrets] == [META_NEW]
    target = DbTarget.gateway(settings)
    assert (target.role, target.schema, target.password.get_secret_value()) == (
        "clinic_gateway",
        settings.db_schema,
        GATEWAY_DB_PASSWORD,
    )


def test_the_gateway_needs_its_own_database_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DB_GATEWAY_PASSWORD", raising=False)
    with pytest.raises(ValidationError) as caught:
        GatewaySettings(_env_file=None, meta_app_secrets=META_NEW, db_host="db.example.test")
    assert [error["loc"] for error in caught.value.errors()] == [("db_gateway_password",)]


@pytest.mark.parametrize(
    ("cls", "field", "default"),
    [(WorkerSettings, "worker_health_port", 8082), (SchedulerSettings, "scheduler_health_port", 8083)],
)
def test_the_worker_and_the_scheduler_have_their_own_health_ports_as_the_app_role(
    cls: type[WorkerSettings | SchedulerSettings], field: str, default: int
) -> None:
    def made(**port: Any) -> WorkerSettings | SchedulerSettings:
        return cls(_env_file=None, db_host="db.example.test", db_app_password=APP_DB_PASSWORD, **port)

    assert getattr(made(), field) == default
    assert getattr(made(**{field: 9001}), field) == 9001
    for refused in (80, 70000):
        with pytest.raises(ValidationError):
            made(**{field: refused})
    assert DbTarget.app(made()).role == "clinic_app"


def scheduler_settings(**overrides: Any) -> SchedulerSettings:
    values = {"env": "test", "db_host": "pooler.example.test", "db_port": 6543, **overrides}
    return SchedulerSettings(_env_file=None, db_app_password=APP_DB_PASSWORD, **values)


def test_the_leader_lock_has_its_own_database_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """P4-S03-T02: a transaction-mode pooler cannot hold it, so production must name the direct address."""
    for name in ("DB_DIRECT_HOST", "DB_DIRECT_PORT"):
        monkeypatch.delenv(name, raising=False)

    def address(settings: SchedulerSettings) -> tuple[str | None, int | None]:
        url = DbTarget.app(settings).url(settings.direct())
        return url.host, url.port

    assert address(scheduler_settings()) == ("pooler.example.test", 6543)
    assert address(scheduler_settings(db_direct_host="db.example.test")) == ("db.example.test", 5432)
    settings = scheduler_settings()
    assert (settings.scheduler_tick_seconds, settings.scheduler_lock_retry_seconds) == (30, 10)
    with pytest.raises(ValidationError, match="DB_DIRECT_HOST"):
        scheduler_settings(env="production", db_direct_host="")
    for refused in ({"scheduler_tick_seconds": 61}, {"scheduler_lock_retry_seconds": 0}):
        with pytest.raises(ValidationError):
            scheduler_settings(**refused)


def worker_settings(**overrides: Any) -> WorkerSettings:
    values = {"env": "test", "db_host": "db.example.test", "db_app_password": APP_DB_PASSWORD, **overrides}
    return WorkerSettings(_env_file=None, **values)


# --- the worker's queues and poll loops (P4-S03-T01; backend LLD 11.2) ---


def test_the_worker_consumes_no_queue_unless_told_and_polls_as_the_lld_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("WORKER_QUEUES", "WORKER_CONCURRENCY", "SQS_WAIT_TIME_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    settings = worker_settings()
    assert (settings.worker_queues, settings.worker_concurrency, settings.sqs_wait_time_seconds) == (
        (),
        16,
        20,
    )


def test_the_workers_queues_are_names_from_the_queue_table(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORKER_QUEUES", "inbox-messaging, events-ordered")
    assert worker_settings().worker_queues == ("inbox-messaging", "events-ordered")
    monkeypatch.setenv("WORKER_QUEUES", "")
    assert worker_settings().worker_queues == ()
    for refused in ("inbox-messaging,", "unknown", "events-ordered.fifo", "Events"):
        monkeypatch.setenv("WORKER_QUEUES", refused)
        with pytest.raises(ValidationError):
            worker_settings()


@pytest.mark.parametrize(
    ("field", "refused"), [("worker_concurrency", (0, -1, 101)), ("sqs_wait_time_seconds", (0, 21))]
)
def test_the_workers_polling_stays_inside_its_bounds(field: str, refused: tuple[int, ...]) -> None:
    """Without a wait the worker would ask an empty queue without a pause; SQS allows 20 s at most."""
    for value in refused:
        with pytest.raises(ValidationError):
            worker_settings(**{field: value})


# --- the worker's local object store (P4-S02-T03, decision D-69) ---


def test_the_local_object_directory_is_optional_and_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("LOCAL_OBJECT_DIR", raising=False)
    assert worker_settings().local_object_dir is None
    monkeypatch.setenv("LOCAL_OBJECT_DIR", str(tmp_path))
    assert worker_settings(env="development").local_object_dir == tmp_path


def test_the_local_object_directory_must_be_a_full_path_to_a_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "objects").mkdir()
    for value in ("objects", ""):  # "" is the working folder itself
        with pytest.raises(ValidationError, match="full path"):
            worker_settings(local_object_dir=value)
    with pytest.raises(ValidationError, match="local_object_dir"):
        worker_settings(local_object_dir=tmp_path / "missing")


def test_production_refuses_the_local_object_directory(tmp_path: Path) -> None:
    """Its files are not encrypted."""
    with pytest.raises(ValidationError, match="ENV=production"):
        worker_settings(env="production", local_object_dir=tmp_path)
    assert worker_settings(env="production").local_object_dir is None


def test_rotation_accepts_the_current_and_the_previous_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_HOST", "db.example.test")
    monkeypatch.setenv("DB_GATEWAY_PASSWORD", GATEWAY_DB_PASSWORD)
    monkeypatch.setenv("META_APP_SECRETS", f"{META_NEW}, {META_OLD}")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRETS", f"{RZP_NEW},{RZP_OLD}")
    settings = GatewaySettings(_env_file=None)
    assert [s.get_secret_value() for s in settings.meta_app_secrets] == [META_NEW, META_OLD]
    assert [s.get_secret_value() for s in settings.razorpay_webhook_secrets] == [RZP_NEW, RZP_OLD]


def test_the_meta_app_secret_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_HOST", "db.example.test")
    monkeypatch.setenv("DB_GATEWAY_PASSWORD", GATEWAY_DB_PASSWORD)
    monkeypatch.delenv("META_APP_SECRETS", raising=False)
    with pytest.raises(ValidationError) as caught:
        GatewaySettings(_env_file=None)
    assert [error["loc"] for error in caught.value.errors()] == [("meta_app_secrets",)]


@pytest.mark.parametrize("value", ["", " ", "a,,b", "a,", "a,b,c"])
def test_malformed_secret_lists_are_refused(value: str) -> None:
    with pytest.raises(ValidationError):
        gateway_settings(meta_app_secrets=value)


def test_razorpay_secrets_are_optional_and_empty_means_none_configured() -> None:
    # Not verified whether Razorpay partner-app webhooks use one secret per app or per merchant (LLD 10.9);
    # with none configured the verifier refuses every Razorpay webhook.
    assert gateway_settings().razorpay_webhook_secrets == ()
    assert gateway_settings(razorpay_webhook_secrets="").razorpay_webhook_secrets == ()


def test_secrets_never_appear_in_repr_or_str() -> None:
    settings = gateway_settings(meta_app_secrets=f"{META_NEW},{META_OLD}", razorpay_webhook_secrets=RZP_NEW)
    rendered = repr(settings) + str(settings)
    for secret in (META_NEW, META_OLD, RZP_NEW):
        assert secret not in rendered


def test_the_body_cap_defaults_above_metas_3_mb_payloads_and_cannot_go_below() -> None:
    assert gateway_settings().webhook_max_body_bytes == 4_194_304
    with pytest.raises(ValidationError):
        gateway_settings(webhook_max_body_bytes=3_000_000)


def test_the_gateway_port_is_its_own_setting() -> None:
    assert gateway_settings(gateway_port=8092).gateway_port == 8092
    with pytest.raises(ValidationError):
        gateway_settings(gateway_port=80)


# Made-up values of 32+ characters, the length every webhook secret needs (an HMAC-SHA256 key shorter than the
# 32-byte hash output is "strongly discouraged", RFC 2104 section 3).
LONG_NEW = "made-up-webhook-secret-new-0123456789"
LONG_OLD = "made-up-webhook-secret-old-0123456789"
LONG_THIRD = "made-up-webhook-secret-3rd-0123456789"
WEBHOOK_SECRET_FIELDS = ("meta_app_secrets", "razorpay_webhook_secrets")
PLACEHOLDERS = [
    "replace-with-meta-app-secret",
    "replace-with-razorpay-webhook-secret",
    "Replace-With-A-Webhook-Secret-That-Is-Long-Enough",
    "change-me",
    "change-me-to-a-long-enough-webhook-secret-value",
    "changeme-to-a-long-enough-webhook-secret-value",
    "<from-secrets-manager>",
    "<current>,<previous>",
    "<a-placeholder-long-enough-to-pass-the-length-rule>",
    f"{LONG_NEW},replace-with-previous-secret-of-32-characters",
]


@pytest.mark.parametrize("env", ["development", "test", "production"])
@pytest.mark.parametrize("field", WEBHOOK_SECRET_FIELDS)
@pytest.mark.parametrize("value", PLACEHOLDERS)
def test_template_placeholders_are_never_accepted_as_webhook_secrets(
    env: str, field: str, value: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        gateway_settings(env=env, **{field: value})
    assert {error["loc"][0] for error in caught.value.errors()} == {field}


@pytest.mark.parametrize("field", WEBHOOK_SECRET_FIELDS)
@pytest.mark.parametrize("value", ["x", "a" * 31, f"{LONG_NEW},short-previous-secret"])
def test_webhook_secrets_shorter_than_32_characters_are_refused(field: str, value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        gateway_settings(**{field: value})
    assert {error["loc"][0] for error in caught.value.errors()} == {field}


@pytest.mark.parametrize("field", WEBHOOK_SECRET_FIELDS)
@pytest.mark.parametrize(
    "value",
    [
        [""],
        [SecretStr("")],
        ["x"],
        (SecretStr("replace-with-a-long-enough-meta-app-secret"),),
        [LONG_NEW, LONG_OLD, LONG_THIRD],
    ],
    ids=["empty-str", "empty-secretstr", "short", "placeholder", "three-values"],
)
def test_webhook_secrets_given_as_python_values_get_the_same_checks(field: str, value: object) -> None:
    with pytest.raises(ValidationError) as caught:
        gateway_settings(**{field: value})
    assert {error["loc"][0] for error in caught.value.errors()} == {field}


def test_two_real_looking_secrets_of_32_or_more_characters_are_accepted() -> None:
    hex_32 = "0123456789abcdef0123456789abcdef"
    settings = gateway_settings(meta_app_secrets=f"{hex_32},{LONG_OLD}", razorpay_webhook_secrets=[LONG_NEW])
    assert [s.get_secret_value() for s in settings.meta_app_secrets] == [hex_32, LONG_OLD]
    assert [s.get_secret_value() for s in settings.razorpay_webhook_secrets] == [LONG_NEW]


def env_example_value(name: str) -> str:
    """The value a variable has in the repository-root .env.example, commented out or not."""
    from clinic.config import REPO_ROOT_ENV

    lines = REPO_ROOT_ENV.with_name(".env.example").read_text(encoding="utf-8").splitlines()
    [value] = [
        line.lstrip("# ").split("=", 1)[1] for line in lines if line.lstrip("# ").startswith(f"{name}=")
    ]
    return value


@pytest.mark.parametrize("variable", ["META_APP_SECRETS", "RAZORPAY_WEBHOOK_SECRETS"])
def test_the_env_example_values_of_the_webhook_secrets_are_refused(variable: str) -> None:
    with pytest.raises(ValidationError) as caught:
        gateway_settings(**{variable.lower(): env_example_value(variable)})
    assert {error["loc"][0] for error in caught.value.errors()} == {variable.lower()}


def test_a_validation_error_never_quotes_the_value_it_refused() -> None:
    """Scripts call get_settings() directly, and an uncaught ValidationError prints its text (review L2)."""
    short_secret = "made-up-short-secret-value"
    with pytest.raises(ValidationError) as gateway_error:
        gateway_settings(meta_app_secrets=short_secret)
    unknown_env: dict[str, Any] = {"env": "staging-made-up-value"}
    with pytest.raises(ValidationError) as process_error:
        ProcessSettings(_env_file=None, **unknown_env)
    from .test_config import make_settings

    with pytest.raises(ValidationError) as settings_error:
        make_settings(auth_secret="replace-with-at-least-32-random-characters")
    assert short_secret not in str(gateway_error.value)
    assert "staging-made-up-value" not in str(process_error.value)
    assert "replace-with-at-least" not in str(settings_error.value)
    assert [error["loc"] for error in settings_error.value.errors()] == [("auth_secret",)]


@pytest.mark.parametrize("value", ["VERBOSE", "trace", "", "NOTSET"])
def test_an_unknown_log_level_is_refused(value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ProcessSettings(_env_file=None, log_level=value)
    assert [error["loc"] for error in caught.value.errors()] == [("log_level",)]


@pytest.mark.parametrize(("value", "level"), [("info", "INFO"), ("Warning", "WARNING"), ("DEBUG", "DEBUG")])
def test_log_levels_are_read_in_any_case(value: str, level: str) -> None:
    assert ProcessSettings(_env_file=None, log_level=value).log_level == level


def test_trusted_proxies_default_to_loopback_as_uvicorn_does(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    assert ProcessSettings(_env_file=None, env="production").forwarded_allow_ips == ("127.0.0.1", "::1")


@pytest.mark.parametrize(
    ("value", "parsed"),
    [
        ("10.0.0.0/16, 10.1.0.0/16", ("10.0.0.0/16", "10.1.0.0/16")),
        ("192.0.2.10,2001:db8::/32", ("192.0.2.10", "2001:db8::/32")),
        ("", ()),
    ],
)
def test_trusted_proxies_are_ip_addresses_or_networks(
    monkeypatch: pytest.MonkeyPatch, value: str, parsed: tuple[str, ...]
) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", value)
    assert ProcessSettings(_env_file=None, env="production").forwarded_allow_ips == parsed


@pytest.mark.parametrize(
    "value",
    ["proxy.internal", "10.0.0.1/8", "10.0.0.0/33", "10.0.0.1,,10.0.0.2", "*,10.0.0.1", "unix:/run/x"],
)
def test_malformed_trusted_proxies_are_refused(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", value)
    with pytest.raises(ValidationError) as caught:
        ProcessSettings(_env_file=None, env="development")
    assert {error["loc"][0] for error in caught.value.errors()} == {"forwarded_allow_ips"}


@pytest.mark.parametrize("env", ["test", "production"])
def test_trusting_every_address_is_refused_outside_development(
    monkeypatch: pytest.MonkeyPatch, env: str
) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    with pytest.raises(ValidationError) as caught:
        ProcessSettings(_env_file=None, env=env)
    assert [error["loc"] for error in caught.value.errors()] == [("forwarded_allow_ips",)]


def test_trusting_every_address_is_allowed_in_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    assert ProcessSettings(_env_file=None, env="development").forwarded_allow_ips == ("*",)
