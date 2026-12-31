"""Application settings loaded from the environment (and the repository-root .env file)."""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BeforeValidator,
    DirectoryPath,
    Field,
    FilePath,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

from clinic.shared.messaging.queue import MAX_WAIT_SECONDS
from clinic.shared.messaging.queue_table import queue_spec

REPO_ROOT_ENV = Path(__file__).resolve().parents[4] / ".env"
LOCAL_MAIL_DIR = REPO_ROOT_ENV.with_name(".local-mail")  # ignored by git


type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _upper(value: object) -> object:
    return value.upper() if isinstance(value, str) else value


def _blank_is_unset(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


def _comma_separated(value: object) -> object:
    """Comma-separated values from the environment, trimmed; an empty or blank value means none."""
    if not isinstance(value, str):
        return value
    return tuple(part.strip() for part in value.split(",")) if value.strip() else ()


def _proxy_address(value: str) -> str:
    """An IP address, a network without host bits (uvicorn would silently never match 10.0.0.1/8), or *."""
    if value == "*":
        return value
    try:
        ipaddress.ip_network(value) if "/" in value else ipaddress.ip_address(value)
    except ValueError:
        raise ValueError("each value must be an IP address or a network such as 10.0.0.0/16") from None
    return value


# uvicorn's own default (FORWARDED_ALLOW_IPS unset): the dashboard's same-origin proxy on the same host.
LOOPBACK_PROXIES = ("127.0.0.1", "::1")
TrustedProxies = Annotated[
    tuple[Annotated[str, AfterValidator(_proxy_address)], ...], NoDecode, BeforeValidator(_comma_separated)
]


class ProcessSettings(BaseSettings):
    """Fields every process reads (backend LLD 6.11, 11.2 "Every process").

    Each process validates its own subclass at start-up, so a gateway never fails because a variable only the
    API or the bot reads is absent. `Settings` keeps its Phase 1 name and fields until the config split
    (LLD 6.10) moves the single-tenant ones out.
    """

    # hide_input_in_errors: a ValidationError's text would otherwise quote the refused value, which may be a
    # secret, wherever a script lets it reach the console.
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT_ENV, env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    env: Literal["development", "test", "production"] = "development"
    # A level name in any case; an unknown one fails validation (exit 78) instead of a KeyError at start-up.
    log_level: Annotated[LogLevel, BeforeValidator(_upper)] = "INFO"
    # Proxies whose X-Forwarded-For uvicorn may use as the client address in the processes that serve HTTP
    # (api, gateway): the address of the rightmost entry it does not trust. Empty trusts none, so the client
    # address is always the TCP peer. Behind the load balancer, list its subnets.
    forwarded_allow_ips: TrustedProxies = LOOPBACK_PROXIES

    @field_validator("forwarded_allow_ips")
    @classmethod
    def _trust_everyone_only_in_development(
        cls, value: tuple[str, ...], info: ValidationInfo
    ) -> tuple[str, ...]:
        # With *, uvicorn takes the leftmost X-Forwarded-For entry, which any client can write.
        if "*" in value and (len(value) > 1 or info.data.get("env") != "development"):
            raise ValueError(
                "* (trust every address) is allowed only on its own and only when ENV=development"
            )
        return value


MAX_ROTATING_SECRETS = 2
# An HMAC key shorter than the hash output (32 bytes for SHA-256) is "strongly discouraged" (RFC 2104,
# section 3); AUTH_SECRET keys an HMAC too.
MIN_SECRET_CHARS = 32
# Meta's webhook payloads can be up to 3 MB (backend LLD 7.6); a lower cap would refuse real deliveries.
MIN_WEBHOOK_BODY_BYTES = 3 * 1024 * 1024
# Template values from .env.example (replace-with-..., change-me) and the LLD catalogue
# (<from-secrets-manager>, <current>,<previous>). A host started from the template would otherwise accept
# signatures anyone can forge.
_PLACEHOLDER = re.compile(r"replace-with|change-?me|<[^<>]*>", re.IGNORECASE)


def _not_a_placeholder(value: SecretStr) -> SecretStr:
    if _PLACEHOLDER.search(value.get_secret_value()):
        raise ValueError("is a template placeholder, not a secret")
    return value


def _webhook_secret(value: SecretStr) -> SecretStr:
    if len(value.get_secret_value()) < MIN_SECRET_CHARS:
        raise ValueError(f"each value needs at least {MIN_SECRET_CHARS} characters")
    return _not_a_placeholder(value)


def _at_most_two(secrets: tuple[SecretStr, ...]) -> tuple[SecretStr, ...]:
    if len(secrets) > MAX_ROTATING_SECRETS:
        raise ValueError(f"expected at most {MAX_ROTATING_SECRETS} values (current, then previous)")
    return secrets


# Current value first, then the previous one while a rotation is in progress (backend LLD 7.6, 11.2). Every
# element is checked whatever the input type (an environment string or Python values). NoDecode keeps
# pydantic-settings from reading the comma-separated value as JSON.
RotatingSecrets = Annotated[
    tuple[Annotated[SecretStr, AfterValidator(_webhook_secret)], ...],
    NoDecode,
    BeforeValidator(_comma_separated),
    AfterValidator(_at_most_two),
]


# A lowercase PostgreSQL identifier of at most 63 bytes (NAMEDATALEN - 1), used with fullmatch: schema names
# are formatted into SQL (search_path, migrations), where bind parameters cannot go.
_SQL_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")

# A health port (worker, scheduler) or listener (api, gateway): unprivileged, so the process needs no root.
type ListenPort = Annotated[int, Field(ge=1024, le=65535)]


LOCAL_KMS_KEY_BYTES = 32


class LocalKeySettings(ProcessSettings):
    """The key that stands in for the tenants' KMS keys until the cloud work (decision D-69; data LLD 5.5)."""

    # Base64 of 32 random bytes. It wraps every tenant's data keys, so losing it makes their encrypted fields
    # unreadable. Unset: encryption answers 503 until it is set (shared/crypto).
    local_kms_key: SecretStr | None = None

    @field_validator("local_kms_key")
    @classmethod
    def _local_key_is_32_bytes_outside_production(
        cls, value: SecretStr | None, info: ValidationInfo
    ) -> SecretStr | None:
        if value is None:
            return None
        if info.data.get("env") == "production":
            raise ValueError("a local key is refused when ENV=production; tenant keys come from KMS")
        try:
            decoded = base64.b64decode(value.get_secret_value(), validate=True)
        except binascii.Error:
            raise ValueError("must be base64") from None  # from None: the error would quote the value
        if len(decoded) != LOCAL_KMS_KEY_BYTES:
            raise ValueError(f"must be base64 of exactly {LOCAL_KMS_KEY_BYTES} bytes")
        return value


class DatabaseSettings(LocalKeySettings):
    """The database connection every process reads (backend LLD 11.2 "Every process"); each process adds the
    password of the one role it logs in as. Every process that reads tenant rows may open encrypted fields."""

    # Supabase pooler logins are `role.<project_ref>`; leave empty for a plain Postgres server (CI).
    supabase_project_ref: str = ""
    db_host: str
    db_port: int = 5432
    db_name: str = "postgres"
    db_schema: str = "clinic"
    db_test_schema: str = "clinic_test"
    # Tenant catalog and other platform tables (data LLD 2.2); shared cluster only, with a test twin.
    db_platform_schema: str = "platform"
    db_test_platform_schema: str = "platform_test"
    # LangGraph checkpoint tables (data LLD 2.2, 3.8); migrated by the tenant history.
    db_agent_state_schema: str = "agent_state"
    db_test_agent_state_schema: str = "agent_state_test"
    # Roll-up tables of the reports (data LLD 2.2, 3.16); migrated by the tenant history.
    db_analytics_schema: str = "analytics"
    db_test_analytics_schema: str = "analytics_test"
    # Supabase CA (prod-ca-2021.crt from Database Settings > SSL Configuration). Enables verify-full.
    db_ssl_root_cert: FilePath | None = None
    # "disable" exists only for the throwaway CI container; production refuses it.
    db_ssl: Literal["auto", "disable"] = "auto"
    # Prepared statements cached per connection by the tenant unit of work's engine (shared/db). 0 behind a
    # transaction-mode pooler, where a named statement prepared on one server connection is missing on the
    # next; raise it only after a load test on a pooler that supports them (backend LLD 6.4, data LLD 2.6).
    db_statement_cache_size: int = Field(default=0, ge=0, le=1000)

    @model_validator(mode="after")
    def _separate_test_schema(self) -> Self:
        # Test fixtures truncate the test schema; sharing it with the dev schema would wipe real data.
        if self.db_schema == self.db_test_schema:
            raise ValueError("DB_TEST_SCHEMA must differ from DB_SCHEMA")
        schemas = (
            self.db_schema, self.db_test_schema, self.db_platform_schema, self.db_test_platform_schema,
            self.db_agent_state_schema, self.db_test_agent_state_schema,
            self.db_analytics_schema, self.db_test_analytics_schema,
        )  # fmt: skip
        if len(set(schemas)) != len(schemas):
            raise ValueError(
                "DB_SCHEMA, DB_TEST_SCHEMA, DB_PLATFORM_SCHEMA, DB_TEST_PLATFORM_SCHEMA, "
                "DB_AGENT_STATE_SCHEMA, DB_TEST_AGENT_STATE_SCHEMA, DB_ANALYTICS_SCHEMA and "
                "DB_TEST_ANALYTICS_SCHEMA must all differ"
            )
        return self

    @field_validator(
        "db_schema", "db_test_schema", "db_platform_schema", "db_test_platform_schema",
        "db_agent_state_schema", "db_test_agent_state_schema", "db_analytics_schema",
        "db_test_analytics_schema",
    )  # fmt: skip
    @classmethod
    def _schema_is_an_identifier(cls, value: str) -> str:
        if not _SQL_IDENTIFIER.fullmatch(value):
            raise ValueError("must be 1-63 of a-z, 0-9 and _, not starting with a digit")
        return value


class AppRoleSettings(DatabaseSettings):
    """Processes that log in as clinic_app, the runtime role with DML rights only (api, worker, scheduler)."""

    db_app_password: SecretStr
    # WhatsApp Cloud API (E03-S01, backend LLD 10.2): the Meta app tenants' numbers are onboarded to. Until
    # the app id, its secret and the Graph version are all set, WhatsApp shows "not connected", sends nothing.
    meta_app_id: str | None = Field(default=None, pattern=r"^[0-9]{1,32}$")
    meta_app_secrets: RotatingSecrets = ()
    meta_graph_base_url: str = "https://graph.facebook.com"
    # Pinned, never "latest": a new version is adopted on purpose, after its changes are read.
    meta_graph_api_version: str | None = Field(default=None, pattern=r"^v[0-9]{1,3}\.[0-9]{1,2}$")
    # Telegram Bot API (E03-S08, backend LLD 10.3). Bot tokens are stored per tenant, encrypted.
    telegram_api_base_url: str = "https://api.telegram.org"
    # Derives each bot's webhook secret, so the gateway checks it without reading the database. Unset:
    # Telegram cannot be enabled. The gateway needs the same value.
    telegram_webhook_keys: RotatingSecrets = ()
    # The webhook gateway's public address (https://hooks.<domain>), for addresses registered with providers.
    hooks_base_url: str | None = Field(default=None, pattern=r"^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?$")
    # The spaCy model Presidio finds names with (backend LLD 9.8; D-84). A package name only, never a path:
    # the redactor loads installed models and never downloads one, and without it the AI paths fail closed.
    redaction_spacy_model: str = Field(
        default="en_core_web_lg", pattern=r"^[a-z]{2}_core_web_(sm|md|lg|trf)$"
    )
    # Longest text the redactor analyses; longer text makes no model call and goes to a person. Analysis
    # cannot be stopped once it starts, so the cap bounds how long one text holds an analyzer thread (P6-S03).
    redaction_max_chars: int = Field(default=2_000, ge=200, le=4_096)
    # The hospital's own payment gateway (E19; backend LLD 10.9). The Razorpay partner adapter needs a
    # Technology Partner account and its sandbox, so until it is built and certified a process either takes no
    # payments (`not_connected`) or, in development and tests, uses the local gateway, which keeps nothing and
    # charges nobody.
    payments_gateway_adapter: Literal["local", "not_connected"] = "not_connected"
    # Where the gateway sends the browser back after the hospital approves our app
    # (RAZORPAY_OAUTH_REDIRECT_URI, LLD 11.2): the staff console's /api/v1/payment-gateways/razorpay/callback.
    razorpay_oauth_redirect_uri: Annotated[str | None, BeforeValidator(_blank_is_unset)] = Field(
        default=None, pattern=r"^https?://[A-Za-z0-9.:-]+/api/v1/payment-gateways/razorpay/callback$"
    )

    @field_validator("payments_gateway_adapter")
    @classmethod
    def _local_gateway_is_for_development(cls, value: str, info: ValidationInfo) -> str:
        if value == "local" and info.data.get("env") == "production":
            raise ValueError("the local payment gateway is refused when ENV=production: it charges nobody")
        return value


class MailSettings(AppRoleSettings):
    """The platform's transactional mail, for the api (sign-in codes, invitations) and the worker (notices to
    staff, such as a day the payments could not be reconciled)."""

    # The mail server for staff mail. Without SMTP_HOST, development writes each mail to LOCAL_MAIL_DIR
    # instead and every other environment refuses to send (the api requires it in production).
    smtp_host: Annotated[str | None, BeforeValidator(_blank_is_unset)] = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: Annotated[str | None, BeforeValidator(_blank_is_unset)] = None
    smtp_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    smtp_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    platform_email_from: Annotated[str | None, BeforeValidator(_blank_is_unset)] = None
    local_mail_dir: Path = LOCAL_MAIL_DIR

    @field_validator("local_mail_dir")
    @classmethod
    def _mail_folder_is_absolute(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("must be a full path, or each program would look in its own working folder")
        return value

    @field_validator("platform_email_from")
    @classmethod
    def _sender_is_one_address(cls, value: str | None) -> str | None:
        if value is not None and (value.count("@") != 1 or not value.isprintable()):
            raise ValueError("must be one address, such as SlotSense AI <no-reply@example.com>")
        return value

    @field_validator("smtp_password")
    @classmethod
    def _smtp_password_is_not_a_placeholder(cls, value: SecretStr | None) -> SecretStr | None:
        return None if value is None else _not_a_placeholder(value)

    @model_validator(mode="after")
    def _mail_is_consistent(self) -> Self:
        if (self.smtp_username is None) != (self.smtp_password is None):
            raise ValueError("SMTP_USERNAME and SMTP_PASSWORD are set together or not at all")
        if self.smtp_host is not None and self.platform_email_from is None:
            raise ValueError("SMTP_HOST needs PLATFORM_EMAIL_FROM, the sender address")
        if self.env == "production" and self.smtp_security == "none":
            raise ValueError("SMTP_SECURITY=none is refused when ENV=production: codes would travel in clear")
        return self


class GatewaySettings(DatabaseSettings):
    """The webhook gateway on the hooks host (backend LLD 6.8, 7.6, 11.2 "gateway")."""

    gateway_port: ListenPort = 8000
    # clinic_gateway: inserts inbox rows and calls route lookups only (LLD 7.6), never clinic_app.
    db_gateway_password: SecretStr
    # Verifies X-Hub-Signature-256 (HMAC-SHA256 with the Meta App Secret).
    meta_app_secrets: RotatingSecrets = Field(min_length=1)
    # Verifies X-Razorpay-Signature: the partner app's webhook secrets. An account's own secret also verifies
    # once its webhook is registered with it (LLD 10.9). Not verified which of the two Razorpay uses for
    # partner apps; with neither, every Razorpay webhook is refused.
    razorpay_webhook_secrets: RotatingSecrets = ()
    webhook_max_body_bytes: int = Field(default=4_194_304, ge=MIN_WEBHOOK_BODY_BYTES)
    # Answers Meta's one-off check of the webhook address (hub.verify_token). Unset: the check is refused.
    meta_webhook_verify_token: RotatingSecrets = ()
    # Derives each Telegram bot's webhook secret (the api's TELEGRAM_WEBHOOK_KEYS). Unset: every Telegram
    # update is refused.
    telegram_webhook_keys: RotatingSecrets = ()


def _known_queue(value: str) -> str:
    return queue_spec(value).name


class WorkerSettings(MailSettings):
    """The worker: outbox relay and queue consumers (backend LLD 6.8, 8.4, 11.2 "worker")."""

    # The queues this worker consumes; `--queues` replaces the list. Empty: none.
    worker_queues: Annotated[
        tuple[Annotated[str, AfterValidator(_known_queue)], ...], NoDecode, BeforeValidator(_comma_separated)
    ] = ()
    # Messages handled at the same time, shared out among the queues. Each one holds a database connection.
    worker_concurrency: int = Field(default=16, ge=1, le=100)
    # How long a claimed timer may wait for its run before `timers.fire_due` claims it again (revision 0031).
    timer_lease_seconds: int = Field(default=900, ge=60, le=86_400)
    # How long one poll waits for a message. 0 would ask the queue again and again without a pause.
    sqs_wait_time_seconds: int = Field(default=20, ge=1, le=int(MAX_WAIT_SECONDS))
    # /healthz and /readyz on 127.0.0.1 for the container health check; the worker serves no other HTTP.
    worker_health_port: ListenPort = 8082
    # Where the local object store keeps what S3 will hold (decision D-69): the envelopes of events too large
    # for a queue message (LLD 8.1). Unset means no local store.
    local_object_dir: DirectoryPath | None = None
    # clinic_maintenance, for the jobs that run as it (clinic.entrypoints.jobs); required while there are any.
    db_maintenance_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    # The patient chat assistant on agent-turns (E10-S01). Without the model key it serves the menu; without
    # clinic_agent_state's password its checkpoints stay in memory, which production refuses.
    gemini_api_key: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    db_agent_state_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    # Tenant 1's bot, which sends clinic notices (E4-S4, clinic.entrypoints.notices). Unset: none are sent.
    telegram_bot_token: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None

    @field_validator("gemini_api_key")
    @classmethod
    def _no_free_tier_in_production(cls, value: SecretStr | None, info: ValidationInfo) -> SecretStr | None:
        # ADR-213, E10-S03-AC5: patient text never goes to the Developer API's free tier in production.
        if value is not None and info.data.get("env") == "production":
            raise ValueError(
                "GEMINI_API_KEY is refused when ENV=production: patient turns use Vertex AI only"
            )
        return value

    @field_validator("local_object_dir")
    @classmethod
    def _local_objects_are_for_development(cls, value: Path | None, info: ValidationInfo) -> Path | None:
        if value is None:
            return None
        if info.data.get("env") == "production":
            raise ValueError("local disk is not allowed when ENV=production: objects there are not encrypted")
        if not value.is_absolute():
            raise ValueError("must be a full path, or each program would look in its own working folder")
        return value


class SchedulerSettings(AppRoleSettings):
    """The scheduler: leader-elected schedules (backend LLD 6.8, 8.5, 11.2 "scheduler")."""

    # /healthz and /readyz on 127.0.0.1 for the container health check.
    scheduler_health_port: ListenPort = 8083
    # Where the connection that holds the leader lock goes: PostgreSQL itself or a session-mode pooler, never
    # a transaction-mode pooler, which cannot hold a session lock. Unset means DB_HOST and DB_PORT.
    db_direct_host: Annotated[str | None, BeforeValidator(_blank_is_unset)] = None
    db_direct_port: int = Field(default=5432, ge=1, le=65535)
    # The number of the advisory lock. Schedulers that share a database and a schema share it.
    scheduler_lock_key: int = Field(default=4_030_200_801, ge=-(2**63), le=2**63 - 1)
    # Jobs run as often as every minute, so a tick is never further apart than that.
    scheduler_tick_seconds: int = Field(default=30, ge=1, le=60)
    scheduler_lock_retry_seconds: int = Field(default=10, ge=1, le=30)

    @model_validator(mode="after")
    def _lock_has_a_direct_connection(self) -> Self:
        if self.env == "production" and self.db_direct_host is None:
            raise ValueError("DB_DIRECT_HOST is required when ENV=production: DB_HOST may be a pooler")
        return self

    def direct(self) -> Self:
        """These settings with the database address of the leader lock."""
        if self.db_direct_host is None:
            return self
        return self.model_copy(update={"db_host": self.db_direct_host, "db_port": self.db_direct_port})


class Settings(MailSettings):
    db_migrator_password: SecretStr
    db_test_app_password: SecretStr
    # clinic_maintenance and its test twin create a tenant's root rows (scripts/seed.py); the API and the bot
    # never log in with them, so they start without these.
    db_maintenance_password: SecretStr | None = None
    db_test_maintenance_password: SecretStr | None = None
    # The operations API's two roles (D-71): clinic_ops_signin signs operators in, clinic_platform_ops serves
    # the console and resolves its sessions. Until both are set the operations API answers 503.
    db_ops_signin_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    db_platform_ops_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    db_test_ops_signin_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None
    db_test_platform_ops_password: Annotated[SecretStr | None, BeforeValidator(_blank_is_unset)] = None

    telegram_bot_token: SecretStr
    gemini_api_key: SecretStr
    # Keys the hashes of attempted staff usernames (never stored in the database). 32+ random characters.
    auth_secret: SecretStr = Field(min_length=MIN_SECRET_CHARS)
    # Overrides the per-call limits of the model routing table (assistant/prompts/routing.models) while the
    # provider is slower than they expect; unset, the table's apply.
    llm_timeout_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    # A whole turn (several model calls, tools and audit writes) while the provider keeps answering. The bot
    # refuses to start with less than one model call's limit.
    agent_turn_budget_seconds: float = 25.0

    clinic_timezone: str

    # The staff API binds to 127.0.0.1 only; the dashboard reaches it through a same-origin rewrite.
    api_port: ListenPort = 8000

    # Keeps the Phase 1 username sign-in for tenant 1 until every account there has a work email (P3-S03).
    legacy_password_login: bool = True
    # Where staff open the dashboard; the link of an invitation starts with it.
    staff_app_origin: Annotated[str | None, BeforeValidator(_blank_is_unset)] = None
    # A change that takes somebody's access away needs a sign-in with a code this many seconds ago or less.
    step_up_max_age_seconds: int = Field(default=300, ge=60, le=3600)
    # How long a matching profile claim waits for a caregiver's dispute before it moves the person (D-92).
    profile_claim_dispute_hours: int = Field(default=48, ge=1, le=336)

    @field_validator("staff_app_origin")
    @classmethod
    def _staff_app_is_an_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or value != f"{url.scheme}://{url.netloc}":
            raise ValueError("must be a scheme, a host and no path, such as https://staff.example.com")
        if "@" in url.netloc:
            raise ValueError("must not hold a username")
        return value

    @model_validator(mode="after")
    def _mail_is_complete(self) -> Settings:
        if self.env == "production" and self.smtp_host is None:
            raise ValueError("SMTP_HOST is required when ENV=production: staff sign in with an emailed code")
        if self.env == "production" and not (self.staff_app_origin or "").startswith("https://"):
            raise ValueError(
                "STAFF_APP_ORIGIN with https is required when ENV=production: invitations link to it"
            )
        return self

    @field_validator("auth_secret")
    @classmethod
    def _auth_secret_is_not_a_placeholder(cls, value: SecretStr) -> SecretStr:
        return _not_a_placeholder(value)

    @field_validator("clinic_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA time zone: {value!r}") from exc
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


@dataclass(frozen=True)
class SchemaSet:
    """One environment's schemas and the roles that use them (data LLD 2.2, 2.3).

    The dev project holds two sets: `dev` (clinic, platform, agent_state, analytics) for the running app and
    `test` (the `_test` twins) for the tests. Role names are fixed by infrastructure/db/bootstrap*.sql.
    """

    name: Literal["dev", "test"]
    tenant_schema: str
    platform_schema: str
    agent_state_schema: str
    analytics_schema: str
    app_role: str
    gateway_role: str
    platform_ops_role: str
    ops_signin_role: str  # operator sign-in only (D-71)
    maintenance_role: str
    agent_state_role: str
    analytics_ro_role: str

    @classmethod
    def named(cls, settings: Settings, name: str) -> SchemaSet:
        if name == "dev":
            return cls(
                "dev", settings.db_schema, settings.db_platform_schema, settings.db_agent_state_schema,
                settings.db_analytics_schema,
                "clinic_app", "clinic_gateway", "clinic_platform_ops", "clinic_ops_signin",
                "clinic_maintenance", "clinic_agent_state", "clinic_analytics_ro",
            )  # fmt: skip
        if name == "test":
            return cls(
                "test", settings.db_test_schema, settings.db_test_platform_schema,
                settings.db_test_agent_state_schema, settings.db_test_analytics_schema,
                "clinic_test_app", "clinic_test_gateway",
                "clinic_test_platform_ops", "clinic_test_ops_signin", "clinic_test_maintenance",
                "clinic_test_agent_state", "clinic_test_analytics_ro",
            )  # fmt: skip
        raise ValueError(f"schema set {name!r} is not one of ['dev', 'test']")

    @classmethod
    def containing(cls, settings: Settings, schema: str) -> SchemaSet:
        sets = (cls.named(settings, "dev"), cls.named(settings, "test"))
        for schema_set in sets:
            if schema in (schema_set.tenant_schema, schema_set.platform_schema):
                return schema_set
        configured = sorted(s for each in sets for s in (each.tenant_schema, each.platform_schema))
        raise ValueError(f"schema {schema!r} is not one of the configured schemas {configured}")


@dataclass(frozen=True)
class DbTarget:
    """A database login role plus the schema it works in (D-17, D-20)."""

    role: str
    schema: str
    password: SecretStr

    @classmethod
    def app(cls, settings: AppRoleSettings) -> DbTarget:
        return cls("clinic_app", settings.db_schema, settings.db_app_password)

    @classmethod
    def gateway(cls, settings: GatewaySettings) -> DbTarget:
        return cls("clinic_gateway", settings.db_schema, settings.db_gateway_password)

    @classmethod
    def test(cls, settings: Settings) -> DbTarget:
        return cls("clinic_test_app", settings.db_test_schema, settings.db_test_app_password)

    @classmethod
    def migrator(cls, settings: Settings, schema: str) -> DbTarget:
        cls.app_role_for_schema(settings, schema)
        return cls("clinic_migrator", schema, settings.db_migrator_password)

    @classmethod
    def worker_maintenance(cls, settings: WorkerSettings) -> DbTarget:
        if settings.db_maintenance_password is None:
            raise ValueError(
                "DB_MAINTENANCE_PASSWORD is not set: clinic_maintenance cannot log in without it"
            )
        return cls("clinic_maintenance", settings.db_schema, settings.db_maintenance_password)

    @classmethod
    def maintenance(cls, settings: Settings, schema: str) -> DbTarget:
        schema_set = SchemaSet.containing(settings, schema)
        if schema_set.name == "dev":
            variable, password = "DB_MAINTENANCE_PASSWORD", settings.db_maintenance_password
        else:
            variable, password = "DB_TEST_MAINTENANCE_PASSWORD", settings.db_test_maintenance_password
        if not password:
            raise ValueError(f"{variable} is not set: {schema_set.maintenance_role} cannot log in without it")
        return cls(schema_set.maintenance_role, schema, password)

    @classmethod
    def operator_roles(
        cls, settings: Settings, name: Literal["dev", "test"] = "dev"
    ) -> tuple[DbTarget, DbTarget] | None:
        """The sign-in and ops roles on the platform schema (D-71); None until both passwords are set."""
        roles = SchemaSet.named(settings, name)
        if name == "dev":
            signin, ops = settings.db_ops_signin_password, settings.db_platform_ops_password
        else:
            signin, ops = settings.db_test_ops_signin_password, settings.db_test_platform_ops_password
        if signin is None or ops is None:
            return None
        return (
            cls(roles.ops_signin_role, roles.platform_schema, signin),
            cls(roles.platform_ops_role, roles.platform_schema, ops),
        )

    @staticmethod
    def app_role_for_schema(settings: Settings, schema: str) -> str:
        return SchemaSet.containing(settings, schema).app_role

    def url(self, settings: DatabaseSettings) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=f"{self.role}.{settings.supabase_project_ref}"
            if settings.supabase_project_ref
            else self.role,
            password=self.password.get_secret_value(),
            host=settings.db_host,
            port=settings.db_port,
            database=settings.db_name,
        )
