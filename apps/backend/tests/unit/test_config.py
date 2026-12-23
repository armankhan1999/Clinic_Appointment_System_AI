from typing import Any

import pytest
from pydantic import ValidationError

from clinic.config import DbTarget, SchemaSet, Settings, WorkerSettings

SECRET_TOKEN = "123456:secret-telegram-token-value"
SECRET_KEY = "gemini-secret-key-value"


# ENV=production refuses to start without a mail server for the sign-in codes.
# What ENV=production needs for staff mail: a server, a sender, and the https origin invitations link to.
PRODUCTION_MAIL = {
    "smtp_host": "smtp.example.com",
    "platform_email_from": "no-reply@example.com",
    "staff_app_origin": "https://staff.example.com",
}


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "supabase_project_ref": "abcdefghijklmnopqrst",
        "db_host": "aws-1-eu-west-3.pooler.supabase.com",
        "db_migrator_password": "migrator-password-value",
        "db_app_password": "app-password-value",
        "db_test_app_password": "test-app-password-value",
        "telegram_bot_token": SECRET_TOKEN,
        "gemini_api_key": SECRET_KEY,
        "clinic_timezone": "Asia/Kolkata",
        "auth_secret": "test-auth-secret-of-at-least-32-characters",
        # Pinned so OS variables (CI sets DB_SSL=disable for its Postgres container) cannot leak in.
        "db_ssl": "auto",
        "db_ssl_root_cert": None,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_secrets_are_hidden_in_repr_and_str() -> None:
    settings = make_settings()
    rendered = repr(settings) + str(settings) + str(settings.gemini_api_key)
    for secret in (SECRET_TOKEN, SECRET_KEY, "app-password-value", "migrator-password-value"):
        assert secret not in rendered
    assert settings.telegram_bot_token.get_secret_value() == SECRET_TOKEN


def test_missing_required_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    values: dict[str, Any] = {
        "env": "test",
        "supabase_project_ref": "abcdefghijklmnopqrst",
        "db_host": "h",
        "db_migrator_password": "x",
        "db_app_password": "x",
        "db_test_app_password": "x",
        "gemini_api_key": "x",
        "clinic_timezone": "Asia/Kolkata",
    }
    with pytest.raises(ValidationError, match="telegram_bot_token"):
        Settings(_env_file=None, **values)


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(ValidationError, match="clinic_timezone"):
        make_settings(clinic_timezone="Mars/Olympus")


def test_valid_timezone_is_accepted() -> None:
    assert make_settings(clinic_timezone="Europe/Paris").clinic_timezone == "Europe/Paris"


def test_defaults() -> None:
    settings = make_settings()
    assert settings.db_port == 5432
    assert settings.db_name == "postgres"
    assert settings.db_schema == "clinic"
    assert settings.db_test_schema == "clinic_test"
    assert settings.llm_timeout_seconds is None
    assert settings.agent_turn_budget_seconds == 25.0


@pytest.mark.parametrize("seconds", [0, -1, float("inf"), float("nan")])
def test_a_model_call_limit_that_is_no_limit_is_rejected(seconds: float) -> None:
    with pytest.raises(ValidationError, match="llm_timeout_seconds"):
        make_settings(llm_timeout_seconds=seconds)


def test_owner_password_key_is_never_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_OWNER_PASSWORD", "owner-secret")
    settings = make_settings()
    assert "owner-secret" not in repr(settings.model_dump())


def test_app_target_url_uses_pooler_role_naming() -> None:
    settings = make_settings()
    target = DbTarget.app(settings)
    url = target.url(settings)
    assert target.role == "clinic_app"
    assert target.schema == "clinic"
    assert url.drivername == "postgresql+asyncpg"
    assert url.username == "clinic_app.abcdefghijklmnopqrst"
    assert url.host == "aws-1-eu-west-3.pooler.supabase.com"
    assert url.port == 5432
    assert url.database == "postgres"
    assert "app-password-value" not in url.render_as_string(hide_password=True)
    assert url.password == "app-password-value"


def test_test_target_uses_test_role_and_schema() -> None:
    settings = make_settings()
    target = DbTarget.test(settings)
    assert (target.role, target.schema) == ("clinic_test_app", "clinic_test")
    assert target.url(settings).password == "test-app-password-value"


def test_migrator_target_accepts_only_configured_schemas() -> None:
    settings = make_settings()
    assert DbTarget.migrator(settings, "clinic_test").schema == "clinic_test"
    assert DbTarget.migrator(settings, "clinic").role == "clinic_migrator"
    with pytest.raises(ValueError, match="public"):
        DbTarget.migrator(settings, "public")


def test_app_role_for_schema() -> None:
    settings = make_settings()
    assert DbTarget.app_role_for_schema(settings, "clinic") == "clinic_app"
    assert DbTarget.app_role_for_schema(settings, "clinic_test") == "clinic_test_app"
    with pytest.raises(ValueError, match="other"):
        DbTarget.app_role_for_schema(settings, "other")


def test_api_port_defaults_to_8000_and_is_validated() -> None:
    assert make_settings().api_port == 8000
    assert make_settings(api_port=8010).api_port == 8010
    with pytest.raises(ValidationError, match="api_port"):
        make_settings(api_port=80)


def test_plain_postgres_uses_the_bare_role_name() -> None:
    settings = make_settings(supabase_project_ref="")
    assert DbTarget.app(settings).url(settings).username == "clinic_app"


def test_test_schema_must_differ_from_the_dev_schema() -> None:
    with pytest.raises(ValidationError, match="must differ"):
        make_settings(db_schema="clinic", db_test_schema="clinic")


def test_auth_secret_is_required_long_and_hidden() -> None:
    settings = make_settings()
    assert len(settings.auth_secret.get_secret_value()) >= 32
    assert settings.auth_secret.get_secret_value() not in repr(settings)
    with pytest.raises(ValidationError, match="auth_secret"):
        make_settings(auth_secret="too-short")


@pytest.mark.parametrize("env", ["development", "test", "production"])
@pytest.mark.parametrize(
    "value",
    [
        "replace-with-at-least-32-random-characters",
        "change-me-change-me-change-me-change-me",
        "<from-secrets-manager-a-placeholder-value>",
    ],
)
def test_auth_secret_template_placeholders_are_refused_in_every_environment(env: str, value: str) -> None:
    with pytest.raises(ValidationError) as caught:
        make_settings(env=env, auth_secret=value)
    assert [error["loc"] for error in caught.value.errors()] == [("auth_secret",)]


def test_the_env_example_auth_secret_is_refused() -> None:
    from .test_process_settings import env_example_value

    with pytest.raises(ValidationError, match="auth_secret"):
        make_settings(auth_secret=env_example_value("AUTH_SECRET"))


def test_env_example_lists_every_setting() -> None:
    """E7-S1-AC2: every setting is documented in .env.example (set, or commented out with its default)."""
    import re
    from pathlib import Path

    from clinic.config import REPO_ROOT_ENV

    example = Path(REPO_ROOT_ENV).with_name(".env.example").read_text(encoding="utf-8")
    listed = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", example, flags=re.MULTILINE))
    missing = sorted(name.upper() for name in Settings.model_fields if name.upper() not in listed)
    assert missing == []


def test_platform_schema_defaults() -> None:
    settings = make_settings()
    assert (settings.db_platform_schema, settings.db_test_platform_schema) == ("platform", "platform_test")


def test_every_configured_schema_must_be_distinct() -> None:
    with pytest.raises(ValidationError, match="must all differ"):
        make_settings(db_platform_schema="clinic")
    with pytest.raises(ValidationError, match="must all differ"):
        make_settings(db_test_platform_schema="platform")
    with pytest.raises(ValidationError, match="must all differ"):
        make_settings(db_test_agent_state_schema="agent_state")
    with pytest.raises(ValidationError, match="must all differ"):
        make_settings(db_test_analytics_schema="analytics")


SCHEMA_FIELDS = (
    "db_schema", "db_test_schema", "db_platform_schema", "db_test_platform_schema",
    "db_agent_state_schema", "db_test_agent_state_schema", "db_analytics_schema", "db_test_analytics_schema",
)  # fmt: skip


@pytest.mark.parametrize("field", SCHEMA_FIELDS)
@pytest.mark.parametrize(
    "value", ["Clinic", "clinic\n", 'clinic"; drop schema x', "1clinic", "clinic-test", "", "a" * 64]
)
def test_schema_names_must_be_lowercase_sql_identifiers(field: str, value: str) -> None:
    """Schema names are formatted into SQL (search_path, migrations), where bind parameters cannot go."""
    with pytest.raises(ValidationError) as caught:
        make_settings(**{field: value})
    assert [error["loc"] for error in caught.value.errors()] == [(field,)]


def test_schema_names_up_to_63_characters_are_accepted() -> None:
    settings = make_settings(db_test_schema="clinic_test_b", db_test_platform_schema="p" * 63)
    assert (settings.db_test_schema, settings.db_test_platform_schema) == ("clinic_test_b", "p" * 63)


def test_schema_sets_pair_each_schema_with_its_twin_and_roles() -> None:
    settings = make_settings()
    dev, test = SchemaSet.named(settings, "dev"), SchemaSet.named(settings, "test")
    assert (dev.tenant_schema, dev.platform_schema, dev.agent_state_schema) == (
        "clinic", "platform", "agent_state",
    )  # fmt: skip
    assert (test.tenant_schema, test.platform_schema, test.agent_state_schema) == (
        "clinic_test", "platform_test", "agent_state_test",
    )  # fmt: skip
    assert (dev.app_role, dev.gateway_role, dev.platform_ops_role, dev.maintenance_role) == (
        "clinic_app", "clinic_gateway", "clinic_platform_ops", "clinic_maintenance",
    )  # fmt: skip
    assert (test.app_role, test.gateway_role, test.platform_ops_role, test.maintenance_role) == (
        "clinic_test_app", "clinic_test_gateway", "clinic_test_platform_ops", "clinic_test_maintenance",
    )  # fmt: skip
    assert (dev.analytics_schema, test.analytics_schema) == ("analytics", "analytics_test")
    assert (dev.agent_state_role, dev.analytics_ro_role) == ("clinic_agent_state", "clinic_analytics_ro")
    assert (test.agent_state_role, test.analytics_ro_role) == (
        "clinic_test_agent_state", "clinic_test_analytics_ro",
    )  # fmt: skip
    with pytest.raises(ValueError, match="staging"):
        SchemaSet.named(settings, "staging")


def test_schema_set_is_found_from_any_of_its_schemas() -> None:
    settings = make_settings()
    assert SchemaSet.containing(settings, "platform_test").name == "test"
    assert SchemaSet.containing(settings, "clinic").name == "dev"
    with pytest.raises(ValueError, match="public"):
        SchemaSet.containing(settings, "public")


def test_migrator_target_accepts_the_platform_schemas() -> None:
    settings = make_settings()
    assert DbTarget.migrator(settings, "platform").schema == "platform"
    assert DbTarget.migrator(settings, "platform_test").role == "clinic_migrator"
    assert DbTarget.app_role_for_schema(settings, "platform_test") == "clinic_test_app"


def test_maintenance_target_uses_the_role_and_password_of_its_schema_set() -> None:
    settings = make_settings(
        db_maintenance_password="maintenance-password-value",
        db_test_maintenance_password="test-maintenance-password-value",
    )
    dev = DbTarget.maintenance(settings, "clinic")
    test = DbTarget.maintenance(settings, "clinic_test")
    assert (dev.role, dev.schema) == ("clinic_maintenance", "clinic")
    assert (test.role, test.schema) == ("clinic_test_maintenance", "clinic_test")
    assert dev.password.get_secret_value() == "maintenance-password-value"
    assert test.password.get_secret_value() == "test-maintenance-password-value"
    with pytest.raises(ValueError, match="public"):
        DbTarget.maintenance(settings, "public")


@pytest.mark.parametrize("missing", [None, ""])
@pytest.mark.parametrize(
    ("schema", "variable"),
    [("clinic", "DB_MAINTENANCE_PASSWORD"), ("clinic_test", "DB_TEST_MAINTENANCE_PASSWORD")],
)
def test_maintenance_target_names_the_variable_that_is_missing(
    schema: str, variable: str, missing: str | None
) -> None:
    """The API and the bot never log in as this role, so its password is optional until a script needs it."""
    settings = make_settings(
        db_maintenance_password=missing if schema == "clinic" else "other-password-value",
        db_test_maintenance_password=missing if schema == "clinic_test" else "other-password-value",
    )
    with pytest.raises(ValueError, match=f"^{variable} is not set") as caught:
        DbTarget.maintenance(settings, schema)
    assert "other-password-value" not in str(caught.value)


def test_production_workers_refuse_the_free_tier_model_key() -> None:
    """E10-S03-AC5 (ADR-213): the worker that runs patient turns never starts with the Developer API key."""
    base = {"db_host": "db.example.test", "db_app_password": "made-up-app-password", "gemini_api_key": "k"}
    with pytest.raises(ValidationError, match="GEMINI_API_KEY is refused"):
        WorkerSettings.model_validate({"env": "production", **base})
    assert WorkerSettings.model_validate({"env": "test", **base}).gemini_api_key is not None
