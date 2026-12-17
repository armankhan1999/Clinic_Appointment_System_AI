"""Database TLS policy: verify-full when a CA file is configured, never unverified in production."""

import ssl
from pathlib import Path

import pytest

from clinic.db.session import InsecureDatabaseTlsError, database_ssl

from .test_config import PRODUCTION_MAIL, make_settings


@pytest.fixture
def ca_file(tmp_path: Path) -> Path:
    # A syntactically valid self-signed CA, generated once for tests (public, no private key).
    pem = Path(__file__).with_name("fixtures") / "test-ca.pem"
    target = tmp_path / "ca.pem"
    target.write_bytes(pem.read_bytes())
    return target


def test_configured_ca_gives_full_verification(ca_file: Path) -> None:
    context = database_ssl(make_settings(db_ssl_root_cert=ca_file))
    assert isinstance(context, ssl.SSLContext)
    assert context.check_hostname is True
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_development_without_ca_falls_back_to_encrypted_unverified() -> None:
    assert database_ssl(make_settings(env="development")) == "require"


def test_production_without_ca_refuses_to_connect() -> None:
    with pytest.raises(InsecureDatabaseTlsError, match="DB_SSL_ROOT_CERT"):
        database_ssl(make_settings(env="production", **PRODUCTION_MAIL))


def test_missing_ca_file_is_rejected_at_startup(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="db_ssl_root_cert"):
        make_settings(db_ssl_root_cert=tmp_path / "missing.crt")


def test_tls_can_be_disabled_for_a_local_ci_database() -> None:
    assert database_ssl(make_settings(env="test", db_ssl="disable")) is False


def test_disabling_tls_is_refused_in_production(ca_file: Path) -> None:
    with pytest.raises(InsecureDatabaseTlsError, match="DB_SSL=disable"):
        database_ssl(
            make_settings(env="production", db_ssl="disable", db_ssl_root_cert=ca_file, **PRODUCTION_MAIL)
        )


def test_driver_timeouts_bound_every_connection_and_command() -> None:
    from clinic.config import DbTarget
    from clinic.db.session import connect_args

    settings = make_settings(env="test", db_ssl="disable")
    args = connect_args(DbTarget.test(settings), settings)
    assert args["timeout"] == 10
    assert args["command_timeout"] == 15, "longer than the role statement_timeout (10 s)"
    assert args["server_settings"] == {"application_name": "clinic-clinic_test_app"}


def test_migrations_can_lift_the_client_command_timeout() -> None:
    """migrations/env.py passes None: lock_timeout bounds its waits (data LLD 4.1 rules M-3, M-4)."""
    from clinic.config import DbTarget
    from clinic.db.session import connect_args

    settings = make_settings(env="test", db_ssl="disable")
    args = connect_args(DbTarget.migrator(settings, settings.db_test_schema), settings, command_timeout=None)
    assert args["command_timeout"] is None
    assert args["timeout"] == 10, "connecting stays bounded"
